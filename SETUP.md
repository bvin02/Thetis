# Setup: exact steps

You need **no new logins and no more photos**. The only secret is the Anthropic API key you already
have, and the app works without it (Claude features hide).

## 1. Install the tools (once, about 5 minutes)
| Tool | Mac | Windows (PowerShell) | Check |
|---|---|---|---|
| **uv** (installs Python for you) | `brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh \| sh` | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` | `uv --version` |
| **Node.js 22 or newer** | `brew install node` or the LTS installer from nodejs.org | LTS installer from nodejs.org | `node -v` |
| git, Claude Code | you have these | | `claude --version` |

Open a new terminal after installing, so the commands are found.

## 2. Get the code

The repo already has everything: the app, the example data, the test photos. On a fresh clone, run:
```bash
npm run setup
```

## 3. Check your API key is safe (2 minutes)
1. Open `.env` in your editor. The line must be named exactly `ANTHROPIC_API_KEY=sk-ant-...`.
   Then copy the other two lines from `.env.example` into it (`CLAUDE_MODEL`,
   `CLAUDE_DAILY_LIMIT`).
2. `git check-ignore .env` must print `.env`.
3. `git log --all --oneline -- .env` must print **nothing**.
   - If it prints any commit, the key is in your git history. In the Claude Console, create a new
     key, delete the old one, and put the new one in `.env`.
4. In the Claude Console, go to **Billing** (platform.claude.com/settings/billing), then
   **Spend limits**, and set a low monthly limit such as $25.
5. Don't `export` or `source` the key in the terminal where you run `claude`. If Claude Code ever
   asks whether to use an API key, answer **No**, so it keeps using your Max plan.

## 4. Run it

```bash
npm run seed    # loads the example hatchery (first run renders photos, about 15 s)
npm run dev     # then open http://localhost:5173
```

| Command | What it does |
|---|---|
| `npm run seed` | Demo state: T-03 at Watch, ready for the live upload. Stop `npm run dev` first |
| `npm run seed:full` | The designed state: T-03 already Critical |
| `npm test` | Backend tests |
| `cd backend && uv run python -m app.export_labels --out <dir>` | Exports photos and labels for model training, only those saved while the hatchery's sharing was on (Setup page) |

For a real hatchery, skip the seed: start `npm run dev`, open **Setup** in the sidebar, and add the
hatchery's details, rooms, seawater lines and tanks. Then start a batch in a tank. A database made by an
older version gets its new columns on the next start.

`DEMO.md` is the click-by-click demo script.

## Running it for a pilot hatchery
Skip `npm run seed`, so no example data shows. Until the hatchery's tanks are added, the Floor, Tanks and Advisor say
no tanks are set up yet.

These hatchery settings can be read at `GET /api/settings` and changed with `PATCH /api/settings` (with
`npm run dev` running, http://localhost:8000/api/docs has a form for each):

| Setting | Default | What it does |
|---|---|---|
| `show_doses` | `false` | Buffer doses haven't been tried on real water. Until the hatchery has reviewed them, the buffer step names the product and says dose guidance is off. The example hatchery turns this on |
| `grid_square_um` | `1000` | Side of one counting-grid square in µm (1 mm on a Sedgewick-Rafter) |
| `chamber_depth_mm` | `1` | Depth of the counting chamber, for the volume in each photo |
| `show_pathogen_patterns` | `false` | Photos can't tell a pathogen. Until the hatchery has checked the "dead rising, guts emptying" pattern against its own lab results, it is described by what was seen, with no pathogen named and no Vibrio plating step. The example hatchery turns this on |

Microscope presets (µm per pixel for each objective and camera) are saved with `PUT /api/settings/presets/{name}`,
or on New check: draw a scale on a photo with no grid, then click **Save as preset**. When no grid is in view, New
check offers the presets in a menu, and uses the only one automatically if there's just one. iPhone photos (HEIC)
work as they are.

## Importing a water log
Hatcheries already log water readings, often on paper or in a spreadsheet. **Water log** in the sidebar imports them from a
CSV or an Excel workbook (.xlsx), or takes one reading at a time. Choosing a file shows a preview: the sheet, delimiter and
header row it used, how it read the dates, how each column was read (or why it was ignored), the first rows, and every
problem by row number. Nothing is saved until you press **Import**. Each import can be undone from **Past imports**.

Readings count as soon as they're saved. A line's reading applies to every tank on that line, a tank's only to that tank.
The Floor's line cards and **Use these** show the newest value of each, and each tank's risk uses a log value when it's
newer than the tank's last check, or fills a gap in that check from a reading taken up to 24 hours before it. A saved
check keeps the risk it was saved with.

What the CSV can look like:
```csv
# Lines starting with # are skipped, so a note or a title can go first
Date,Time,Tank,Temp (C),Sal,pH,Omega,DO (mg/L),NH3 (mg/L),By
11/20/26,7:45 AM,T-01,25.1,29.5,7.98,2.9,7.4,0.02,DO
11/21/2026,06:30,Line 2,24.8,28.9,7.61,1.4,,,DO
```

- **Columns** are matched by name, in any order and any case:
  - When: `Date` and `Time`, or one column such as `Timestamp` or `Date/Time`.
  - Where: `Tank`, `Line` or `Intake`. Tanks and lines are matched by id or name, so `T-03`, `t3` and `T03` are the same
    tank, and an intake column can say `2` for line L2. A file kept for one intake can have no place column: pick the
    line or tank on the page.
  - Readings: `Temp`/`Temperature`/`°C`, `Sal`/`Salinity`/`ppt`/`PSU`, `pH`, `Omega`/`Ω`/`Ω ar`/`Aragonite`,
    `DO`/`Dissolved oxygen`/`O2` (mg/L), `Alk`/`Alkalinity`/`TA` (µmol/kg).
  - Any other column of numbers (ammonia, nitrite, nitrate) is kept under its own name, such as `nh3_mgl`, so finfish
    and shrimp logs fit too. Columns of text, such as initials or notes, are ignored and listed as ignored.
- **One column per tank or line** also works: `T1 Temp`, `Tank 3 pH`, `L2 pH`, or tank names on one row over the
  parameters on the next (a merged cell over several columns is fine). Each row becomes one reading per place. A
  `Temp AM` and `Temp PM` pair becomes two readings, saved at 08:00 and 16:00 (`WATER_LOG_AM_TIME`/`_PM_TIME` in
  `config.py`).
- **The header** can sit under title rows, blank rows and notes, and a row of units under it (`°C`, `ppt`) is read as part
  of it, so `Temp` over `°F` is read as Fahrenheit.
- **Dates**: `2026-11-20`, `11/20/2026`, `20/11/2026`, `20.11.2026`, `20-Nov-2026`, `Nov 20`, or a date cell from
  Excel. If any date only works day first (`13/11/2026`), the whole file is read day first; if every date works both
  ways, it's read month first and the preview says so, with a choice to flip it. A date with no year (`Nov 20`) takes
  the one year a title, the sheet name or the file name gives (`2026 season`); with none, the row is skipped and says
  why. **Times**: `14:15`, `2:15 PM`, `2:15pm` or `1415`. A row with no time is saved at 00:00. Dates in the future are
  skipped.
- **Units** are read from the header only, never guessed from the numbers. `Temp (°F)` or `temp_f` is converted to °C.
  `DO (% sat)` and `Alk (mg/L CaCO3)` aren't mg/L or µmol/kg, so they're kept under their own names, not converted. A
  unit typed in a cell (`25.3 C`, `25.3°`) is dropped, unless it contradicts the header (`77 F` under `°C`), which leaves
  that value out.
- **Logger and data-archive files**, such as an intake sensor's export or a hatchery's intake chemistry from an
  ERDDAP server or BCO-DMO:
  - A `time` column holding the whole timestamp (`2018-07-01T00:20:00Z`) is read as the date and time.
  - The date can come from `year`, `month` and `day` columns, or from `year` and a day-of-year column (`julian_day`,
    `doy`), whose fraction gives the time when there's no time column. Times like `1415.5` (hours, minutes, decimal
    minutes) are read too.
  - Times carrying `Z` or an offset, or under a header that says `UTC` or `GMT`, are saved in this computer's time zone,
    and the preview says so.
  - A row of units such as `UTC`, `degree_Celsius`, `microatm` or `1e-3` under the header is read as part of it. Names
    such as `sea_water_ph_reported_on_total_scale`, `pHT`, `AT (µmol/kg)` and `Omega Arg` are read; `Omega Cal`, a
    standard deviation column and `pH mV` aren't taken for Ω aragonite or pH. Latitude, longitude and a station id are
    ignored.
  - `-999`, `-9999` and `-99999` are no reading, as `NaN` and `nd` are, and the preview counts them.
  - A quality-flag column (`temp_qc`, `pH flag`, `..._qc_agg`) next to its readings is used when it holds the flags
    QARTOD and WOCE share: a value flagged 4 (failed) or 9 (missing) is left out, with the reason, and one flagged 3
    (suspect) is kept and counted. A flag column with other codes, such as 0, isn't used.
- **Commas, semicolons or tabs**, UTF-8 with or without a BOM, or Windows-1252 (Excel on Windows). Decimal commas
  (`7,9`) are read in a semicolon or tab file, or in a column that writes all its decimals that way.
- **Cell clutter**: `n/a`, `NA`, `-`, `—`, `?`, `x` and `see note` are no reading. `~25` and `8.1*` are saved as the
  number, and `<0.1` and `>35` as the limit they give, each with a note on its row.
- **Excel**: the first sheet with anything in it is read; the preview lists the others to choose from. An old `.xls`
  file is refused: save it as `.xlsx` or CSV.
- **Checks on each value**: a value outside what seawater can be (the same limits as the check form and the
  `dose_valid_*` settings, such as salinity 5 to 45 ppt or pH 6.5 to 9.5) or that isn't a number is left out, and the
  rest of its row is kept. A row naming a tank or line that isn't in Setup is skipped, with the reason.
- **Duplicates**: a row with the same place, time and values as one already saved is not saved again, so importing the
  same file twice adds nothing.
- Up to 5 MB and 20,000 rows a file (about 1.5 s to preview at 20,000 rows). A sensor logging every few minutes
  fills that in a few months, so split a longer log by season. `fixtures/water/` has five made-up example logs to try, including a wide one typed
  from paper (`example_wide_log_dayfirst.csv`) and a twice-daily one (`example_am_pm_log_tabs.csv`, pick Line 2).

## Past runs and the good-versus-bad comparison
**Runs** in the sidebar keeps one record per larval run: broodstock, algae fed, the water during the run, checks, lab
results and how it went. A past season usually lives in a spreadsheet with one row per run; export it as CSV and import
it the same way as a water log (preview, then **Import**, and **Undo** from Past imports), as CSV or .xlsx. Imported runs
are saved as finished. **Compare good and bad runs** then shows what the bad runs had in common.

What the run sheet can look like (`fixtures/runs/example_past_season.csv` is a made-up season of 30 runs to try):
```csv
Run ID,Tank,Spawned,Brood source,Eggs stocked,Algae,Avg temp (C),Min pH,Outcome,Crash day,End date,Set count,Notes
S26-04,T-05,"Mar 21, 2026",Hood Canal line B,1350000,Iso/Chaet calcitrans,25.3,7.96,dumped,5,3/26/2026,0,aeration failed
S26-05,T11,3/28/26,Hood Canal line B,"1,200,000","Iso, Pav",24.9,7.81,good,,2026-04-18,287000,
```

- **Needed**: a spawn date, a tank and an outcome on every row. A row without one is skipped, with the reason.
- **Columns** are matched by name: `Run`/`Batch`/`Lot`, `Tank`, `Spawn date`/`Spawned`/`Spawn`/`Fert date`,
  `End date`/`Closed`/`Dumped on`,
  `Broodstock`/`Brood source`/`Origin`, `Stocked`/`Eggs`, `Set`/`Set count`/`Eyed`, `Outcome`/`Result`/`Status`,
  `Crash day`, `Algae`/`Feed` (free text, kept as the run's algae) and `Notes`. Any other column is kept under its own
  name: numbers such as `Avg temp (C)` or `Min pH` as numbers, words as text. Both are compared.
- **Optional lab, algae and microscope columns** (`fixtures/runs/example_season_lab_and_signs.csv` is a made-up season
  with all of them):
  - A bacteria count, one column per test, with the test in the header: `Vibrio CFU/mL`, `TCBS count`,
    `Total bacteria`, `Marine agar`. Each becomes a lab result as written (`2.4e3`, `2,400`, `<10`, `>300 colonies`,
    `TNTC`), dated the spawn date because a run sheet gives no sample date. A unit in the header (`CFU/mL`) is used for
    cells that give none. `TNTC` and words such as `high` are saved with no number, with a note on the row.
  - Algae composition: `Lipid %`, `Protein %`, `Carbs %` (or `Carbohydrate %`), shares of dry weight from 0 to 100,
    saved on the run's algae. A share outside 0 to 100, or shares adding up to more than 100, go to the note.
  - Microscope signs staff wrote down: `Stopped feeding`/`Feeding stopped day`/`Empty guts day`, `Stalled`/`Stalled
    development`, `Gutballs`/`Gut balls`. A cell can say `yes`, `y`, `x`, `no`, `n`, a day (`day 4`, `d4`, `4`) or both
    (`yes d4`). Stopped feeding keeps only a day, so a plain yes or no goes to the note. Anything else goes to the note
    as written. A blank means not recorded.
- **Outcome words**: good, ok, fine, set well, set ok, harvested count as good; poor, slow, low set, poor set as poor;
  crash, crashed, dead, failed, dumped, discarded, D/C as crashed. A day in the words (`dumped day 9`, `crash d7`) is the
  crash day when there's no Crash day column. A close typo such as `crahsed` is read as the nearest word, with a note on
  that row. Anything else, including `not good` or `no set`, skips the row. Counts can be written `1,200,000`,
  `12.000.000`, `1.2M`, `12 mil`, `1.2e7` or `900k`.
- **Nothing is dropped**: a cell that can't be read into its field (`lots` for Stocked), or a value marked `<`, `~` or
  `*`, is kept in the run's note as written, and a second column for the same field is kept under its own name.
- **Dates**, headers, encodings and Excel files as the water log reads them. A crashed run with no end date ends on its
  crash day.
- **Tanks** the sheet names that aren't set up are added as plain tanks, with no place on the floor plan, unless you
  untick that option, which skips their rows. Undo removes them again if nothing else uses them.
- **Duplicates**: a run with the same code, tank and spawn date as one already saved isn't saved again.

What the comparison can say, and what it can't:
- It splits finished runs into **good** and **bad** (poor or crashed), using the hatchery's own call, or how the run
  ended when there's no call (crashed or discarded is bad; moved to setting or harvested is good).
- For each number (larvae stocked, the sheet's own number columns, and the water during each run from the water log and
  checks: mean and highest temperature, lowest pH, mean salinity, lowest Ω, mean oxygen) it shows how many runs had a
  value in each group, the two medians, the difference, and an exact two-sided Mann-Whitney p-value. For each category
  (broodstock, algae fed, spawn month, tank, seawater line, the sheet's text columns) it shows good and bad counts per
  value and the share bad, with a permutation p-value from 10,000 shuffles with a fixed seed.
- Factors are ranked by that p-value and worded as "differed" or "bad runs had". It never says what caused a crash:
  something that differed may only travel with the cause, such as the time of year, and with many factors compared a
  few will differ by chance. The page says how many.
- With fewer than 5 good or 5 bad runs it still shows the numbers, but says there are too few runs to call any pattern.
  A factor with a value on fewer than 3 runs in either group is marked "Too little data", never hidden.
- Water factors need water readings during each run; an imported past season usually has none unless its water log is
  imported too. A run that crashed early has fewer days in its averages than one that ran its course.
- Newer records are compared once any run has them, in their own groups: water in the **first 24 h** (the same water
  factors, from readings between midnight on the spawn date and 24 h later, at the run's tank or on its line), **lab
  results** (the highest count in the run for Vibrio, TCBS plates and total bacteria, each as log10, with a count written
  as a limit such as `<10` taken at that limit and said so, a `TNTC` run left out of that factor, and counts in another
  unit left out rather than converted), **algae quality** (the run's mean lipid, protein and carbohydrate %) and
  **microscope signs** (stopped feeding, stalled development and gutballs, as yes or no and as the day). Signs are what
  staff recorded, never read from photos. Lab results, algae shares, the signs, the result and the crash day can all be
  added or changed on a run's page.

## What's in the repo
| Path | What |
|---|---|
| `backend/`, `frontend/` | The app |
| `PROGRESS.md` | What was built, test results and decisions |
| `DEMO.md` | Click-by-click demo script |
| `DEPLOY.md` | Putting it online for a pilot hatchery: hosting options, access code, backups |
| `SPEC.md` | The build spec |
| `CLAUDE.md` | Rules Claude Code follows in every session |
| `design/` | Final UI: screenshots, static HTML with exact CSS, design source, tokens |
| `seed/example_hatchery.json` | The example hatchery (12 tanks, 50 checks), already checked against the rules |
| `tools/gen_slides.py` | Makes synthetic microscope photos with known answers |
| `fixtures/slides/`, `fixtures/demo/` | Synthetic test photos plus their answer files |
| `fixtures/water/` | Made-up example water logs (CSV) for tests and for trying the import |
| `fixtures/runs/` | A made-up example past season of larval runs (CSV) for tests and for trying the run import |
| `fixtures/real/j006/` | 30 real photos for tests only. **No license: never show or post them.** A copy is committed at the owner's request |
| `fixtures/sources/` | Optional: where more real photos come from, their licenses, and a fetch script. Not needed |
| `.claude/settings.json` | Stops Claude Code from reading `.env` |

## If something goes wrong
- **`uv` or `node` not found**: open a new terminal window, then check again.
- **Fresh clone on another computer**: run `npm run setup` once.
- **Port 5173 or 8000 busy**: close the old `npm run dev` (Ctrl+C), or restart the terminal.
- **Claude features don't show**: check the key name in `.env` and restart `npm run dev`.
- **Pages hang at random on a Mac that's been up over 49 days** (check with `uptime`): reboot. It's a macOS bug, and closed
  connections never clear until you do.
- **Want more real photos** (optional): `bash fixtures/sources/fetch_sources.sh`. The ZooCAMNet
  part needs a free Hugging Face account.
