# Fixtures

| Folder | What | Use |
|---|---|---|
| `slides/` | 5 synthetic counting-slide photos (1600×1200, 1.6 µm/px, 22–54 larvae each) with `*.json` ground truth: every larva's outline polygon, class (`live`, `abnormal`, `dead`), length and gut. Regenerate with `npm run slides` | Engine tests, and "Use a sample slide" in the app |
| `demo/t03-today.*` | The demo photo for T-03: 43 live, 5 abnormal, 15 dead, mean 128 µm. Identical to the seed's T-03 "today" check | The live demo upload |
| `real/j006/` | 30 real bright-field photos (1–2 larvae each) and `labels.json` | Tests only. **No license**: gitignored; never shown in the app, video or repo |
| `runs/example_past_season.csv` | **Example data, made up**: 30 larval runs across 6 tanks over one season, written messily on purpose (mixed date formats, a blank row, an outcome typo, `T1` for `T-01`). Bad runs were made a little warmer on average and nothing else | Run-import and comparison tests, and trying the import |
| `runs/example_runs_dayfirst_semicolon.csv` | **Example data, made up**: 9 runs as a European spreadsheet saves them: title rows over the header, semicolons, day-first dates, `Fert date`, outcomes such as `D/C` and `dumped day 9`, counts such as `12 mil` and `1,2M`, and one row (`not good`) that can't be read | Run-import tests |
| `water/` | **Example data, made up**: five water logs: the plain one, a °F intake sheet, a semicolon export, a wide log typed from paper (Windows-1252, a two-row header with a units row, day-first dates, `~7,9` and `>35`), and a tab-separated AM/PM sheet whose dates have no year | Water-log import tests, and trying the import |
| `sources/` | Where other larvae photos come from, their licenses, and an optional fetch script | Optional |

Synthetic photos are drawn by `tools/gen_slides.py`, not photographed. Show the "Synthetic sample"
badge whenever one appears in the app or the video.

## Stress evaluation

`npm run stress` (`tools/stress_eval.py`) renders about 100 harder photos into `data/stress/` (gitignored) and
writes a table to `data/stress/stress.md`: count error, dead and abnormal precision/recall, shell-length MAE,
whether the grid scale was right, and unsure calls, per group. The groups are crowded slides (40–130 larvae),
touching pairs, D-stage with 30% abnormal, the five slide recipes above with new seeds, and the six committed
photos as they are, blurred, JPEG 50 with noise, unevenly lit, dim with a green cast, and as a phone photo
through the eyepiece (a round lit field in a dark surround). Scoring is the engine tests' (SPEC §13). In the
eyepiece group larvae the rim cuts are left out on both sides: truth keeps larvae drawn wholly inside the fully
lit disc, and the engine keeps detections that don't touch the edge of the view.

It is synthetic: the photos come from the same generator as the fixtures, so it shows how the engine copes
with crowding, clumps and poor photos of drawn larvae. It is not proof of accuracy on real photos.
