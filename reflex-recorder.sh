#!/bin/bash
# Records how the NVIDIA driver paces a Proton game under Reflex: one TSV per game session, one line per 10 s.
# Runs as root (perf uprobes). Output: <dir>/reflex-onset-<launch time>.tsv
#
#   reflex-recorder.sh <process name>
#
# The process name is the game's main-thread name, matched exactly (pgrep -x). The kernel cuts it at 15 characters:
# MyGame-Win64-Shipping.exe runs as "MyGame-Win64-Sh". `ps -o comm= -p <pid>` shows it for a running game.
#
# Environment:
#   REFLEX_RECORDER_COMM       the process name, when it is not given as the argument
#   REFLEX_RECORDER_DIR        where the logs go (default /var/log/reflex-recorder)
#   REFLEX_RECORDER_OWNER      who owns the logs: unset leaves them root's, "process" gives them to the user the game runs
#                              as, anything else is handed to chown (user or user:group)
#   REFLEX_RECORDER_CHUNK      seconds recorded before each flush to the TSV (default 60)
#   REFLEX_RECORDER_ONSET_MIN  long sleeps in one chunk that count as a stall starting (default 5)
#   REFLEX_RECORDER_RUN        scratch directory (default /run/reflex-recorder)
set -u
LIB=$(dirname "$(readlink -f "$0")")
RUN=${REFLEX_RECORDER_RUN:-/run/reflex-recorder}
COMM=${REFLEX_RECORDER_COMM:-${1:-}}
DIR=${REFLEX_RECORDER_DIR:-/var/log/reflex-recorder}
OWNER=${REFLEX_RECORDER_OWNER:-}
CHUNK=${REFLEX_RECORDER_CHUNK:-60}     # seconds recorded before each flush to the TSV
ONSET_MIN=${REFLEX_RECORDER_ONSET_MIN:-5}  # long sleeps in one chunk that count as a stall starting
if [ -z "$COMM" ]; then
    echo "usage: reflex-recorder.sh <process name>   (or set REFLEX_RECORDER_COMM; see the top of this file)" >&2
    exit 2
fi
HEADER='wall\tage_s\tframes\tframe_id\tsleeps\tpct_asleep\tlt1ms\t1-12\t12-40\t40-60\t60-110\tgt110\tpresents\tgaps_ge40ms\tpresent_pNext_chain\tpresent_ids\tpresentid_minus_frameid\tsleepmode_calls\tsubmits\tsubmit_id0\tsubmit_id_current\tsubmit_id_other\tper_queue_id0_of_total\n'
mkdir -p "$RUN" || exit 1
NEWDIR=
if [ ! -d "$DIR" ]; then
    mkdir -p "$DIR" || exit 1
    NEWDIR=1
fi
# The probe group is shared by the whole machine, so one recorder runs at a time; a second one waits here.
exec 9> "$RUN/lock"
flock -n 9 || { echo "another recorder holds the probes; waiting for it to exit"; flock 9; }

own() {  # $1 = the game's user, $2 = path
    case "$OWNER" in
        '') ;;
        process) chown "$1": "$2" ;;
        *) chown "$OWNER" "$2" ;;
    esac
}

add_probe() {  # $1 = binary, $2 = probe definition; says why on failure
    local out
    out=$(perf probe -x "$1" "$2" 2>&1) && return 0
    echo "perf probe failed for ${2%%=*}: $(printf '%s' "$out" | grep -v '^$' | tail -2 | tr '\n' ' ')"
    return 1
}

# The probes sit on winevulkan's unix thunks, so they follow whichever Proton build the game loaded.
ensure_probes() {
    local pid=$1 so="" key i
    for i in $(seq 60); do
        so=$(awk '$NF ~ /\/x86_64-unix\/winevulkan\.so$/ {print $NF; exit}' "/proc/$pid/maps" 2>/dev/null)
        [ -n "$so" ] && break
        [ -d "/proc/$pid" ] || return 1
        sleep 1
    done
    [ -n "$so" ] || return 1
    [ -e "$so" ] || so="/proc/$pid/root$so"
    [ -e "$so" ] || return 1
    key="$(readlink -f "$so") $(stat -L -c '%i %Y %s' "$so")"
    if [ "$(cat "$RUN/probed" 2>/dev/null)" = "$key" ] &&
       [ "$(perf probe -l 2>/dev/null | grep -c 'probe_winevulkan:')" -ge 8 ]; then
        return 0
    fi
    perf probe -q -d 'probe_winevulkan:*' >/dev/null 2>&1
    add_probe "$so" 'sleepmode=thunk64_vkSetLatencySleepModeNV mode=+16(+16(%di)):u32 boost=+20(+16(%di)):u32 minint=+24(+16(%di)):u32' &&
    add_probe "$so" 'lsleep=thunk64_vkLatencySleepNV sem=+16(+16(%di)):x64 val=+24(+16(%di)):u64' &&
    add_probe "$so" 'marker=thunk64_vkSetLatencyMarkerNV pid=+16(+16(%di)):u64 m=+24(+16(%di)):u32' &&
    add_probe "$so" 'wsem=thunk64_vkWaitSemaphores timeout=+16(%di):u64' &&
    add_probe "$so" 'wsemret=thunk64_vkWaitSemaphores%return' &&
    add_probe "$so" 'presentid=thunk64_vkQueuePresentKHR s1=+0(+8(+8(%di))):u32 id1=+0(+24(+8(+8(%di)))):u64 s2=+0(+8(+8(+8(%di)))):u32 id2=+0(+24(+8(+8(+8(%di))))):u64 s3=+0(+8(+8(+8(+8(%di))))):u32 id3=+0(+24(+8(+8(+8(+8(%di)))))):u64' &&
    add_probe "$so" 'submit2=thunk64_vkQueueSubmit2 n=+8(%di):u32 s1=+0(+8(+16(%di))):u32 id1=+16(+8(+16(%di))):u64' &&
    add_probe "$so" 'submit2khr=thunk64_vkQueueSubmit2KHR n=+8(%di):u32 s1=+0(+8(+16(%di))):u32 id1=+16(+8(+16(%di))):u64' ||
        { rm -f "$RUN/probed"; return 1; }
    echo "$key" > "$RUN/probed"
    echo "probes set on $so"
}

record_session() {
    local pid=$1 start user dir out t0 long prev_long raw
    start=$(date -d "$(ps -o lstart= -p "$pid")" +%s) || return
    user=$(stat -c %U "/proc/$pid") || return
    dir=$DIR
    if [ -n "$NEWDIR" ]; then  # a directory this run created gets the logs' owner
        own "$user" "$dir"
        NEWDIR=
    fi
    out="$dir/reflex-onset-$(date -d "@$start" +%Y%m%d-%H%M%S).tsv"
    # A session that was already being recorded keeps its file; a restart of this service appends to it.
    if [ ! -s "$out" ]; then
        printf "$HEADER" > "$out"
        own "$user" "$out"
    fi
    echo "recording pid $pid to $out"
    prev_long=0
    rm -f "$RUN/chunk.prev.txt"
    while [ -d "/proc/$pid" ]; do
        t0=$SECONDS
        perf record -q -k CLOCK_MONOTONIC -p "$pid" \
            -e probe_winevulkan:sleepmode -e probe_winevulkan:lsleep -e probe_winevulkan:presentid \
            -e probe_winevulkan:submit2 -e probe_winevulkan:submit2khr \
            -e probe_winevulkan:marker \
            -e probe_winevulkan:wsem --filter "common_pid==$pid" \
            -e probe_winevulkan:wsemret__return --filter "common_pid==$pid" \
            -o "$RUN/chunk.data" -- sleep "$CHUNK" >/dev/null 2>&1
        perf script -i "$RUN/chunk.data" -F comm,tid,time,event,trace 2>/dev/null > "$RUN/chunk.txt"
        rm -f "$RUN/chunk.data" "$RUN/long"
        REFLEX_LONG_FILE="$RUN/long" python3 -I "$LIB/summarize.py" "$pid" "$start" < "$RUN/chunk.txt" >> "$out"
        # When a stall starts, keep every event of this minute and the one before it, not only the 10 s summaries.
        long=$(cat "$RUN/long" 2>/dev/null || echo 0)
        if [ "$long" -ge "$ONSET_MIN" ] && [ "$prev_long" -lt "$ONSET_MIN" ]; then
            raw="${out%.tsv}-raw-$(date +%H%M%S).txt.gz"
            cat "$RUN/chunk.prev.txt" "$RUN/chunk.txt" 2>/dev/null | gzip -1 > "$raw"
            own "$user" "$raw"
            echo "stall onset ($long long sleeps this minute): raw events saved to $raw"
            ls -t "$dir"/reflex-onset-*-raw-*.txt.gz 2>/dev/null | tail -n +21 | xargs -r rm -f
        fi
        prev_long=$long
        mv -f "$RUN/chunk.txt" "$RUN/chunk.prev.txt"
        # perf returning at once means it could not attach; don't spin.
        [ $((SECONDS - t0)) -lt 2 ] && sleep 5
    done
    echo "session ended: $out"
}

while :; do
    pid=$(pgrep -o -x "$COMM")
    if [ -z "$pid" ]; then
        sleep 5
        continue
    fi
    if ensure_probes "$pid"; then
        record_session "$pid"
    else
        echo "could not set probes for pid $pid; waiting for it to exit"
        while [ -d "/proc/$pid" ]; do sleep 10; done
    fi
done
