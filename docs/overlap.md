# What happens when two birds call?

One loud, continuous song can hide a second bird. Checking shorter moments helps when the louder singer pauses. The station does not split a mixed recording into separate audio tracks.

With `--overlap`, the audio model scores three inputs per three seconds. First it sees the full recording. Then it sees the same samples with the second half silenced, and once more with the first half silenced. Each species keeps its highest score. All three passes together still count as just one window. A human score above 0.2 in any pass rejects the whole window. A retained bird needs a seasonal score of at least 0.1 for the station's location. The display and recording rules are in the [README](../README.md).

Without `--overlap` the station runs one pass and keeps every local bird that reaches the match score in it. The BirdNET+ V3.0 model scores each species on its own, so one pass can already report two birds. Three passes take three times the processing. The station skips the extra passes when they would not finish before the next window is ready. If a window still takes more than two seconds, it drops them for the next minute. On the one Raspberry Pi 4 measured so far, that happened on most windows with the default two threads. See [the measurements](birdnet3.md#measured-on-a-raspberry-pi-4).

## Controlled comparison with the earlier model

These counts were measured with BirdNET 2.4, which this project used through v0.1.1. They have not been repeated with BirdNET+ V3.0 and say nothing about it. With the earlier model the baseline kept only the top label of each window.

We mixed one reference recording each of a Northern Cardinal, Blue Jay and Carolina Wren. Each ordered pair used two start offsets per recording and three relative volume levels. The resulting 72 trials each covered 18 seconds. The baseline used the top label from each full window. Both methods used the same regional and display thresholds.

| Relative level of second recording | Both species detected with baseline | Both with extra passes |
| --- | ---: | ---: |
| Equal | 0 of 24 | 8 of 24 |
| 6 dB quieter | 0 of 24 | 7 of 24 |
| 12 dB quieter | 0 of 24 | 3 of 24 |

These are repeated mixes of just three sources. Some equal-level combinations are equivalent. Neither method admitted a third species here. That says little about false positives on a windy street or accuracy with unfamiliar calls. The useful next measurement is comparison against time-stamped listening notes in a real yard.

## Run a comparison

Use local reference files that you have permission to analyze, at least 19 seconds each. Select a location and a model week (1 to 48, four bins per month) where all your species are expected. Install the listening dependencies and download the models first. Example paths and coordinates are placeholders.

```sh
python -m tools.compare --latitude 40 --longitude -75 --week 48 \
  'Cardinalis cardinalis=cardinal.wav' 'Cyanocitta cristata=jay.wav' \
  'Thryothorus ludovicianus=wren.wav'
```

FFmpeg decodes the files locally. The script prints counts, including unexpected species. No reference audio is bundled.
