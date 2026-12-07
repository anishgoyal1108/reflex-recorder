#!/bin/sh
# usage: capture-timings.sh PID OUTPREFIX [COUNT]  -> OUTPREFIX-<n>.bin (64 x VkLatencyTimingsFrameReportNV each)
# Copies the latency report out of a running game with gdb: it breaks on winevulkan's vkGetLatencyTimingsNV thunk when the
# game asks for 64 frames, lets the call return, and dumps the array the driver filled in. Run as root, or as the game's user
# if ptrace allows it.
# Writes a scratch file g2.gdb in the current directory.
P=$1; OUT=$2; N=${3:-3}
BASE=$(awk '/\/x86_64-unix\/winevulkan\.so$/ && $3=="00000000"{split($1,a,"-"); print a[1]; exit}' /proc/$P/maps)
SO=$(awk '/\/x86_64-unix\/winevulkan\.so$/{print $NF; exit}' /proc/$P/maps)
OFF=$(nm "$SO" | awk '$3=="thunk64_vkGetLatencyTimingsNV"{print $1}')
ADDR=$(python3 -I -c "print(hex(0x$BASE+0x$OFF))")
i=1
while [ $i -le $N ]; do
cat > g2.gdb <<G
set pagination off
set confirm off
set auto-solib-add off
set print thread-events off
handle all nostop noprint pass
attach $P
break *$ADDR if *(unsigned int*)(*(unsigned long*)(\$rdi+16)+16) == 64
continue
set \$args = \$rdi
set \$ret = *(unsigned long*)\$rsp
delete
eval "tbreak *0x%lx thread %d", \$ret, \$_thread
continue
set \$info = *(unsigned long*)(\$args+16)
set \$t = *(unsigned long*)(\$info+24)
printf "capture $i: timingCount=%u\n", *(unsigned int*)(\$info+16)
dump binary memory $OUT-$i.bin \$t (\$t+64*128)
detach
quit
G
  timeout -s TERM 45 gdb -q -batch -x g2.gdb 2>&1 | grep -E '^capture|Error' 
  [ -d /proc/$P ] || { echo "process gone"; exit 1; }
  i=$((i+1)); sleep 1.5
done
