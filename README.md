# Quarry

<img src="images/app-64.png" width="72" align="right" alt="Quarry">

**Market data from MetaTrader 5.** Historical bars, the broker's contract specifications and its
spread, as plain CSV with a manifest.

By [Complete Traders](https://github.com/complete-traders).

![The Quarry window](images/gui.png)

One dependency (`MetaTrader5`). A command line for scripts and a window for everything else, both
over the same engine. An optional single-file `.exe` with no Python on the target machine.

---

## Why another MT5 downloader

Most MT5 exporters share five defects, and each one quietly corrupts a backtest:

| defect | what it costs | what Quarry does |
|---|---|---|
| **Server time treated as UTC** | MT5 timestamps bars in the broker's time, often UTC+2 or UTC+3. A backtest built on it is shifted by hours, which moves the session open, the daily anchor and every clock rule. | measures the offset from the freshest tick, bounds it to UTC-12..UTC+14, subtracts it from every bar, records it in the manifest |
| **No spread** | a download with no spread cannot be costed, and grading a series at zero cost is not a result | writes `spread_price = spread_points * point` per symbol, plus contract size, tick size and value, volume limits and stops level |
| **One unchunked call** | `copy_rates_range` over a long span silently returns fewer bars than asked for | fetches in month chunks, pads and then filters to the exact window, dedupes, and validates the density |
| **The `to` date truncates at midnight** | the last day you selected is excluded | `to` is inclusive, to the minute |
| **No manifest** | a file with no hash and no row count is not evidence | sha256, rows, first and last bar, gaps, and `--verify` to prove it later |

---

## Install

**The exe.** Download `Quarry.exe` from the releases page and run it. Nothing else is needed.

**From PyPI.**

```
pip install quarry-mt5
quarry-gui
```

**From source.**

```
git clone https://github.com/complete-traders/quarry
cd quarry
pip install -e .
quarry-gui
```

Windows is required at run time, because `MetaTrader5` is Windows only. The engine's tests do not
need it.

---

## Configure

Put a `.env` beside the exe, in `~/.quarry/.env`, or in the folder you run from:

```
MT5_LOGIN=12345678
MT5_PASSWORD=your-password
MT5_SERVER=Deriv-Demo
MT5_TERMINAL_PATH=C:\Program Files\Deriv MT5\terminal64.exe
MT5_EXPORT_DIR=D:\data
```

| variable | needed | what it does |
|---|---|---|
| `MT5_LOGIN` | yes | account number |
| `MT5_PASSWORD` | yes | account password |
| `MT5_SERVER` | yes | the server name exactly as the terminal shows it |
| `MT5_TERMINAL_PATH` | optional | the `terminal64.exe` to attach to when several are installed |
| `MT5_EXPORT_DIR` | optional | default output folder |
| `MT5_SYMBOL_MAP` | optional | `1HZ75V=Volatility 75 (1s) Index` when a code differs from the broker's name |

The real environment wins over `.env`, so a shell override always works. Credentials are never read
from the command line, because a command line ends up in a shell history.

---

## Use it

### The window

    quarry-gui

It prints the terminal, the account and the measured clock, then everything is clickable:

| panel | what it does |
|---|---|
| **Connection** | login, password, server, and the terminal through a file browser or **Detect**; Save `.env`; Connect |
| **Symbols** | presets and the broker's own folders, a text filter, add and remove |
| **Timeframes** | M1 to MN1, as pressed toggles |
| **Period** | presets, or a custom date **and time**, UTC |
| **Folder** | a directory browser, and Open |
| **Options** | gzip, overwrite, update-only, dry run, with a live size estimate |
| **Actions** | Export, Cancel, Preview, Check clock, Verify, progress |

Ctrl+Enter exports, F5 refreshes the catalogue, and the geometry and last selection persist.

#### The date and time selectors

`From` and `To` take a date **and** an `HH:MM`, both UTC. `Cal` opens a month grid written from
scratch, because tkinter has no date picker and Quarry takes no dependencies. `Now` fills the current
instant. Editing any field switches the period to `custom` and the resolved window is printed
underneath:

```
window 2021-06-01 00:00Z .. 2026-12-01 17:45Z
```

`To` is inclusive to the minute: 17:45 means the bar at 17:45.

![The calendar](images/gui-calendar.png)

### The command line

    quarry --list                          # every symbol this terminal carries
    quarry --find volatility               # filter the catalogue
    quarry export --group volatility --last 5y --out D:\data\deriv
    quarry export --symbols 1HZ75V,stpRNG,cryBTCUSD --tf M5,M1 --from 2021-06-01
    quarry export --group volatility --update --out D:\data\deriv   # only the new bars
    quarry verify --out D:\data\deriv      # re-hash a finished export
    quarry specs  --out D:\data\deriv      # refresh the spread at the moment you grade
    quarry preview --symbols 1HZ75V --bars 12
    quarry                      # interactive, the same questions the window asks

Presets: `lab`, `volatility`, `step`, `jump`, `boomcrash`, `range`, `drift`, `crypto`, `basket`,
`forex`, `metals`, `indices`. They match the symbol name, description and folder, so they work on
any broker.

---

## What it writes

    <SYM>_<TF>.csv          time,open,high,low,close,tick_volume,spread   (UTC, sorted, no dupes)
    EXPORT_MANIFEST.json    terminal, account, clock, specs, hashes
    EXPORT_COMMAND.txt      the exact selection, so a download is reproducible

The CSV is UTC, sorted, and free of duplicate stamps. Prices are formatted to the broker's own
`digits`.

```json
{
  "schema": "quarry.export.v1",
  "generated": "2026-12-01T15:40:00Z",
  "clock": { "offset_s": 7200, "note": "server is UTC+02:00",
             "rule": "bar_time_utc = bar_time_server - offset_s" },
  "period": { "from": "2021-06-01", "to": "2026-12-01", "label": "5y" },
  "symbols": {
    "1HZ75V": {
      "description": "Volatility 75 (1s) Index",
      "digits": 2, "point": 0.01,
      "spread_points": 7, "spread_price": 0.07,
      "contract_size": 1.0, "tick_size": 0.01, "tick_value": 0.01,
      "volume_min": 0.2, "volume_step": 0.2, "stops_level_points": 0,
      "always_on": true,
      "files": {
        "M5": { "written": true, "file": "1HZ75V_M5.csv",
                "sha256": "…", "rows": 578112,
                "first": "2021-06-01T00:00:00Z", "last": "2026-12-01T15:35:00Z",
                "validation": { "density": 0.9997, "duplicates": 0, "gaps_over_step": 2 } }
      }
    }
  }
}
```

`spread_price` is the broker's live spread at export time, measured rather than assumed. Cost in R
is the spread divided by the stop distance. Re-read it with `quarry specs` at the moment you grade,
because a venue reprices.

`validation.density` is the span divided by the span the bar count implies. On a 24/7 venue it
should be 1.000 within a small tolerance; above 1 means a hole, below 1 means truncation. A series
outside 3 percent is written as `written: false` with the reason, never silently kept.

---

## The clock

MT5 timestamps bars in server time. Quarry measures the offset from the freshest tick, rounds it to
the minute, refuses anything outside UTC-12..UTC+14, subtracts it from every bar, and records it. A
24/7 instrument always has a fresh tick, so the measurement is reliable on synthetic and crypto
venues where an FX-only measurement would read the weekend.

    quarry clock-check

    symbol        1HZ75V
    last bar      2026-12-01T15:35:00Z  (server)
    last tick     2026-12-01T15:35:52Z  (server)
    utc now       2026-12-01T13:35:54Z
    offset        server is UTC+02:00  (7200s)

If you know better, `--utc-offset-hours 2` declares it, and `--no-shift` keeps raw server time.

---

## Pitfalls

| symptom | cause | fix |
|---|---|---|
| `spread_price` is 0 on every symbol | the venue is closed | run with it open, or `quarry specs` later. A zero spread is not a measurement |
| a weekend-shaped hole on an FX pair | the session closes | expected; `always_on` is false for those and the density rule is relaxed |
| fewer bars than expected | the broker's history depth | `--last all` starts where the series begins; `preview` shows what exists |
| a symbol does not resolve | the broker uses another name | `quarry --find <text>`, then `MT5_SYMBOL_MAP` |
| the export is huge | M1 is 1,440 bars a day | export M5 for a wide set, M1 only for what you will grade, or `--gzip` |

---

## Test it

    python -m quarry --selftest          # 26 checks of the engine's pure parts
    python -m quarry.gui --selftest      # 20 checks of the window's pure parts
    python tests/run_tests.py            # 69 checks end to end, against a fake terminal

None of them needs Windows or MetaTrader5. `tests/fake_mt5.py` hands bars back in **server time
(UTC+2)**, the way a broker on UTC+2 does, and then the suite drives the whole tool: connect,
catalogue, presets, a real export to disk, the manifest, verify, specs, update, force, gzip, and a
complete export through the window. It proves the clock path rather than assuming it: the first CSV
row has to land within one bar of the requested **UTC** start, and the manifest has to record the
7200-second offset.

`--quick` skips the window, for a machine without Tk.

---

## Build the exe

On Windows:

    build_exe.bat

or by hand:

    pip install -e ".[dev]"
    pyinstaller --noconfirm --clean packaging/quarry.spec

Output: `dist/Quarry.exe`, one file, no console, no Python on the target. CI does the same on
`windows-latest`, runs the exe's own `--selftest` before accepting it, and attaches it to a release
when you push a tag like `v1.0.0`.

PyInstaller is not a cross-compiler, so a `.exe` has to be built on Windows.

---

## Part of the Complete Traders toolkit

Quarry is the data layer: it is what the research and the agents read. It holds no strategy, no
opinion about markets and no capital. It was built inside Complete Labs, where the clock and the
spread questions were expensive to learn, and it now lives on its own.

---

## License

MIT. See `LICENSE`.
