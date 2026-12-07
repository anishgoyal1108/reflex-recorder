# reflex-recorder

Records what NVIDIA Reflex is doing to a Proton game's frame pacing, in the background, until the game misbehaves.

I had a game (Stellar Blade, D3D12 through vkd3d-proton, on an NVIDIA card) that ran smoothly and then, at some point I could not predict, dropped to about 10 fps in bursts. It only happened with Reflex or DLSS Frame Generation on, and it could take anywhere from 13 minutes to more than two hours to show up, so sitting there with a profiler was not going to work. I wanted something that was already recording when it happened.

This is that recorder. It waits for the game's process, puts perf uprobes on the low-latency calls as they cross Wine's `winevulkan.so`, and writes one line every 10 seconds per game session: how many frames, how long the game sat in the Reflex sleep, how the sleeps were distributed, what the presents and queue submissions carried. When a stall starts it also keeps every raw event from that minute and the one before it. With it I could show that the game's main thread was being held in the Reflex sleep for 100 ms at a time, in runs of four or five frames, by the driver and not by the game. I posted what it showed on [vkd3d-proton issue #2935](https://github.com/HansKristian-Work/vkd3d-proton/issues/2935).

Nothing in it is specific to that game. It follows whichever process name you give it.

<!-- screenshot: a terminal showing `python3 tools/episodes.py` run on a session log that contains a stall: the summary line and one episode line -->

## What you need

- Linux on x86-64, with `perf` and uprobe support in the kernel. The recorder runs as root.
- Python 3, `flock`, `pgrep`, `gzip`.
- A game running under Proton or Wine that uses Reflex through `VK_NV_low_latency2` (in practice: dxvk-nvapi with vkd3d-proton or DXVK, on the NVIDIA driver).
- A `winevulkan.so` that still has its symbols. The probes are set by name on Wine's 64-bit unix thunks (`thunk64_vkLatencySleepNV` and so on) and read their arguments through the thunk's parameter block, so they depend on how Wine lays those out. I used a Proton build based on Wine 11. If your build names or lays them out differently, `perf probe` fails and the recorder says which probe it could not set.
- For `tools/capture-timings.sh` only: `gdb` and `nm`.

It finds `winevulkan.so` from the game's own memory map, so it follows whichever Proton build the game loaded, including one inside a Flatpak or the Steam runtime container.

## Running it

By hand, to try it:

```sh
sudo ./reflex-recorder.sh MyGame-Win64-Sh
```

The argument is the name of the game's main thread, matched exactly. The kernel cuts these at 15 characters, so `MyGame-Win64-Shipping.exe` runs as `MyGame-Win64-Sh`. With the game running, `ps -o comm= -p <pid>` prints it.

As a service, so it is there whenever the game starts:

```sh
sudo install -D -t /usr/local/lib/reflex-recorder reflex-recorder.sh summarize.py
sudo install -m 644 -t /etc/systemd/system systemd/reflex-recorder@.service
sudo systemctl daemon-reload
sudo systemctl enable --now reflex-recorder@MyGame-Win64-Sh.service
journalctl -u reflex-recorder@MyGame-Win64-Sh -f
```

Settings are environment variables, listed at the top of `reflex-recorder.sh`. For the service they go in `/etc/reflex-recorder/<instance>.conf`; `systemd/example.conf` has every one of them commented out. The two you are most likely to want:

- `REFLEX_RECORDER_DIR`: where the logs go. The default is `/var/log/reflex-recorder`.
- `REFLEX_RECORDER_OWNER`: who owns the logs. Left unset they belong to root. `process` gives them to the user the game runs as; anything else is passed to `chown`.

The probes live in one perf group for the whole machine, so only one recorder records at a time. A second instance waits for the first to exit.

I did not measure what it costs while playing. My estimate was a couple of percent of one core.

## What it writes

`reflex-onset-<launch time>.tsv`, one per game session, one line per 10 seconds. A recorder that is restarted while the game is running appends to the same file.

| Column | Meaning |
|---|---|
| `wall`, `age_s` | Local time of the line, and seconds since the game started |
| `frames`, `frame_id` | Simulation-start markers (`vkSetLatencyMarkerNV`) in the 10 s, and the last frame id seen |
| `sleeps`, `pct_asleep` | Reflex sleeps completed, and the share of the 10 s spent in them |
| `lt1ms` `1-12` `12-40` `40-60` `60-110` `gt110` | The sleeps by length in milliseconds |
| `presents`, `gaps_ge40ms` | `vkQueuePresentKHR` calls, and how many came 40 ms or more after the one before |
| `present_pNext_chain` | The structures chained on the present, as `sType` minus 1000000000, with counts (294000 is `VkPresentIdKHR`) |
| `present_ids`, `presentid_minus_frameid` | Presents that carried a present id, and how far that id was from the current frame id |
| `sleepmode_calls` | Each distinct `vkSetLatencySleepModeNV` call as `lowLatencyMode/lowLatencyBoost/minimumIntervalUs` |
| `submits`, `submit_id0`, `submit_id_current`, `submit_id_other` | `vkQueueSubmit2` calls, split by the present id attached to them: none or zero, the current frame's (within -3..+1), or something else |
| `per_queue_id0_of_total` | The same split per submitting thread, as `tid:id0/total` |

A Reflex sleep here means a `vkLatencySleepNV` call followed within half a millisecond by a `vkWaitSemaphores` on the game's main thread; its length is the time until that wait returns. A healthy game has every sleep under a millisecond. Sleeps of 60 ms or more count as long.

When a 60-second chunk has five or more long sleeps and the chunk before it did not, the recorder saves both chunks' raw `perf script` output as `reflex-onset-<launch time>-raw-<time>.txt.gz` next to the TSV. It keeps the newest 20 of these.

## Reading the logs

The scripts in `tools/` are the ones I used on the output:

- `episodes.py <tsv>...` lists the stall episodes in one or more session logs, and labels what the game was doing in the minute before each. The labels (idle, hidden, menu, play with or without frame generation) are guesses from the frame, present and sleep-mode counts, tuned on one game.
- `raw-timeline.py <raw.txt.gz> [episode] [detail]` rebuilds the frame-by-frame timeline leading up to a stall from one of the raw captures.
- `capture-timings.sh <pid> <prefix> [count]` copies the driver's own latency report out of a running game: it uses gdb to break on the `vkGetLatencyTimingsNV` thunk, lets the call return, and dumps the array of `VkLatencyTimingsFrameReportNV`. The game has to be one that asks for that report itself (it waits for a call requesting 64 frames).
- `decode-timings.py <label> <dump.bin>...` turns those dumps into per-stage timings: simulation, render submit, present, driver, OS queue and GPU.

`summarize.py` is the piece the recorder runs on each chunk. It reads `perf script -F comm,tid,time,event,trace` output on stdin, so it can also be run by hand on a capture.

One thing to know if you add probes of your own: a gdb breakpoint on an address that has a uprobe on it never fires, because the kernel takes the trap first. `capture-timings.sh` works because the recorder sets no probe on `vkGetLatencyTimingsNV`.

## What it does not do

It records and summarises. It does not change anything about the game or the driver, and it does not fix the stall. The workarounds people have found are in the issue linked above.

## Licence

MIT
