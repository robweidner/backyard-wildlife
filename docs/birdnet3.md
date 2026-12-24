# Listening with BirdNET+ V3.0

Through v0.1.1 the station listened with BirdNET 2.4, whose weights are licensed for non-commercial use. It now uses the BirdNET+ V3.0 audio model and the BirdNET+ Geomodel V4.0. The BirdNET team publishes both under the Apache License 2.0 with an acceptable use policy. The links are in the [README](../README.md#credits-and-terms).

Speed and memory were measured on a desktop processor and on one 2 GB Raspberry Pi 4, with generated sound. Nothing here has listened through a microphone on a Raspberry Pi or been checked against labeled yard recordings yet. This page says what changed, what is still provisional, what was measured and how to measure your own board.

## What changed

| | BirdNET 2.4 | BirdNET+ V3.0 |
| --- | --- | --- |
| Audio input | 48 kHz, three seconds | 32 kHz. The station still captures 48 kHz and converts each three-second window. |
| Audio model output | Logits. The station applied a sigmoid. | Scores from 0 to 1. The station uses them as they are. |
| Classes | 6,522, with separate human and dog sound classes | 11,725. Birds, other animals and 16 sounds such as engines. People and dogs are the species classes `Homo sapiens` and `Canis familiaris`. |
| Labels | A text file of names | A CSV file with a BirdNET ID, scientific name and group for each class. The station keeps scientific names, and only the group `Aves` can be a bird match. |
| Location filter | Same labels as the audio model, lowest score 0.03 | A separate label file, joined by BirdNET ID. Its authors suggest a lowest score of 0.1, which the station uses. A bird without a geo class is never matched. |
| Model download | 3 files, about 40 MB | 4 files, about 390 MB |
| Runtime | LiteRT | LiteRT, the same pinned packages |

The station uses the FP32 files. The FP16 files are half the size, but LiteRT can run them in half precision on processors that support it, so a Pi 4 and a Pi 5 could score the same sound differently. `backyard/models.py` pins each file's source, size and SHA-256 digest.

## What is provisional

`backyard/overlap.py` holds every threshold: the speech line (0.2), the hint score (0.5), the dog and squirrel score (0.6), the repeat score (0.7), the single-window score (0.9) and the seasonal score (0.1). The earlier values were chosen for BirdNET 2.4 and do not carry over. On one 120-second example recording the two models scored the same windows very differently: the best local bird per window had a median score of 0.25 with BirdNET 2.4 and 0.72 with BirdNET+ V3.0, and neither model scored anything above 0.9.

The current values rest on that one recording and on generated wind, water, hum, voice-like and music-like sound, where no local bird scored above 0.15. The generated voice-like windows are rejected as speech before any bird rule applies, so they show nothing about birds. They are synthetic and are not a test with a real voice. Generated sound is not a yard. Treat the values as a starting point.

To set them properly, collect audio with listening notes:

1. Record at least a few hours per station across dawn, midday and evening, in more than one season and yard, with the station's own microphone. Keep the recordings private and outside this repository.
2. Have a person who knows the local birds mark each three-second window with the species heard, or mark it as having no bird.
3. Include the sounds that cause trouble: wind, rain, running water, traffic, lawn tools, a dog, a television or radio through a window, and people talking.
4. Score every window once and store the scores. For each candidate rule, count shown species that were right, shown species that were wrong and marked species that never appeared. Choose the rule from those counts. Check the speech line the same way against the windows with voices.
5. Repeat the counts on recordings that were not used to choose the rule.

Until such a comparison exists, do not describe this model as more accurate in a yard than the earlier one. The BirdNET team reports results on annotated soundscapes, which are not yard microphones.

The two-bird comparison in [overlap.md](overlap.md) was measured with BirdNET 2.4 and needs the same treatment before the extra passes are recommended for this model.

## Measured on a Raspberry Pi 4

One board was timed with the benchmark described under [Measure a board](#measure-a-board): a 2 GB Raspberry Pi 4 in a case with a fan (Model B Rev 1.5, 1,847 MB usable), with Debian 13 and Python 3.13.5, at commit `d65a541`. Each run scored 60 generated three-second windows back to back.

| Run | Median per window | 95% under | Slowest | Peak memory of the benchmark | Processor temperature |
| --- | --- | --- | --- | --- | --- |
| 2 threads, one pass | 0.76 s | 0.79 s | 0.80 s | 845 MB | 37 to 49 °C |
| 2 threads, `--overlap` | 2.29 s | 2.33 s | 2.36 s | 856 MB | up to 52 °C |
| 4 threads, one pass | 0.63 s | 0.68 s | 0.69 s | 856 MB | up to 56 °C |
| 4 threads, `--overlap` | 1.87 s | 1.92 s | 1.95 s | 856 MB | up to 58 °C |

The board did not throttle. Other software on the board used 505 MB before the first run. The lowest free memory on the whole board during the runs was 917 MB. The full-screen bird page was closed and no station was listening during these runs.

What this shows, read against the listener's timing rules:

- One pass at the default two threads took about a quarter of the three seconds a window lasts. That keeps up with a lot of room.
- With `--overlap` at two threads, 53 of the 60 windows took more than two seconds. The live listener would still start the extra passes, because three passes of about 0.76 s should finish before the next window is ready. The window would then cross the two-second line, and the listener would drop the extra passes for the next 20 windows. On this board that leaves about one window in 21 with the extra passes. No audio is lost, but `--overlap` does little there.
- With `--overlap` and `--threads 4`, every window finished under two seconds, by 0.05 to 0.13 s. That is little headroom. A warmer board, a busier board or one slower window could cross the line.

What this does not show:

- It does not cover a station that shows its bird page on a 2 GB board. The memory figures above were taken with that page closed.
- It does not cover live listening with a microphone, a full day of listening, a case without a fan, a Pi 5 or a 4 GB board.
- The benchmark ran at a lower priority than the other software on the board, so its times can be slower than a listener at normal priority would see.
- The sound was generated, so these runs say nothing about accuracy.
- It is one board and 60 windows per run. Treat the times as a first reading.

## Measure a board

`tools/bench.py` runs the real models on generated sound. It opens no microphone and needs no network after the models are fetched.

```sh
python -m backyard --fetch-models
python -m tools.bench --windows 100
python -m tools.bench --windows 100 --overlap
python -m tools.bench --windows 100 --overlap --threads 4
```

On a slow board add `--seconds 300` to stop a run early and report the windows that finished.

Each run prints the time per three-second window, memory and the processor temperature where the board reports one. A window must finish well inside three seconds. The live listener stops when analysis falls 2.8 seconds behind, it starts an extra pass only if the remaining passes should finish before the next window is ready, and it drops the extra passes for a minute after any window above two seconds. The benchmark has no such deadline and always runs every pass, so its `--overlap` times show the full cost. A run also lists the windows it rejected as speech, which were not scored for birds.

For heat and power, pace the windows as live listening does and run for an hour with the display on. Read power from an inline USB meter.

```sh
python -m tools.bench --windows 1200 --overlap --pace
```

Then run a full day of real listening, after household consent, and keep the timing lines:

```sh
python -m backyard --listen --device plughw:CARD=Device,DEV=0 \
  --latitude 40 --longitude -75 --timing 2> "$HOME/timing.log"
grep -c '^timing' "$HOME/timing.log"
```

A day has 28,800 windows, so close to 288 timing lines. Windows skipped for playback or clipping are not timed. Windows rejected as speech are timed, and they end at the pass that heard the voice, so with `--overlap` a talkative day makes the median look faster than a full three passes. If the listener stopped, its last message says why. With `--weather`, disconnect the network for ten minutes during the run and confirm that listening continues and the weather returns afterwards.

## Move an existing station

A station that already listens with v0.1.1 needs the new model files. Stop the listener, switch to the new version, then run `--fetch-models` once. Start listening only after the four files verify. The earlier model files stay in `~/.local/share/backyard-wildlife/models` until you remove them. Keep them for as long as you may roll back: v0.1.1 cannot listen without them, and a rollback does not download them again. The saved log and sound choices are kept.

The Python packages are unchanged, so the [optional updater](updates.md) would treat a patch release with this change as installable. It does not download models. A station updated that way would stop listening with a missing model message until someone runs `--fetch-models`.
