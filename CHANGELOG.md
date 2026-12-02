# Changelog

All notable changes to Quarry. The format follows [Keep a Changelog](https://keepachangelog.com/),
and the project uses [semantic versioning](https://semver.org/).

## Unreleased

### Fixed

- **The export died with `MemoryError` on a five-year M1 pull.** Bars were held as a dictionary per
  bar, which is a gigabyte for 2.6 million rows. They stay as numpy arrays now, the time formatting
  is written in blocks instead of building 2.6 million strings at once, and the deduplicating copy
  is skipped when the chunks already join cleanly. Peak memory for five years of M1 went from over
  1 GB to 560 MB, in 17 seconds.
- **`initialize failed (-7, 'Unsupported authorization mode')` on every start.** The tool passed the
  login and password even when the terminal was already signed in, and an OTP or certificate account
  refuses them. It attaches without credentials first and only uses them if that fails.

### Added

- **A shortfall is now reported, not hidden.** MT5 clips history at its `Max bars in chart`
  setting, 100,000 by default, so a five-year M1 request arrives as 69 days and every internal check
  still passes: the bars are consistent with each other, they simply do not cover the window. The
  export now measures the bars against the window that was asked for and prints
  `SHORT: 100,000 of about 2,629,440 bars (4%): 69 days of the 1,826 asked for.` The manifest
  carries `bars_expected` and `coverage`. It is reported once per symbol, and it distinguishes an
  instrument that simply listed late, where every frame begins on the same date, from a terminal
  that is clipping, where the frames disagree.

## 1.0.1

### Fixed

- **The exe could not load MetaTrader5.** `numpy._core.multiarray failed to import`: PyInstaller's
  dependency scan does not read a compiled `.pyd`, so numpy arrived without its compiled core and
  its OpenBLAS libraries, and the terminal extension died on import. The window still opened, which
  made it look like a credential problem. numpy is now collected explicitly, data, binaries and
  submodules, filtered to leave out its test tree.
- **Building over a running exe failed** with `Access is denied` deep inside PyInstaller.
  `build_exe.bat` checks first and says `Quarry.exe is running. Close the window, then run this
  again.`

### Added

- **`--smoke`**, on the exe and the command line: imports numpy, numpy's compiled core and
  MetaTrader5 and returns a non-zero exit code if any of them is missing. The release build runs it
  against the frozen binary before publishing, because a broken import cannot be seen by the unit
  tests.

### Changed

- The binary is smaller: 27.6 MB on Windows, down from the 42 MB that an unfiltered numpy
  collection produced.

## 1.0.0

First release as its own product. Quarry began inside Complete Labs as the data transfer for the
venue research, where three questions turned out to be expensive: what time is it, what does the
venue cost, and is this file the file I graded. It now lives on its own.

### Added

- **The engine.** One `export(mt5, Request)` function over `connect()`, a catalogue reader, symbol
  resolution and a month-chunked fetch, with validation, a manifest and a verifier.
- **The window.** tkinter, no extra dependency: login and server fields, the terminal through a file
  browser or a scan of the usual install folders, symbols through presets, the broker's own folders
  and a text filter, frame toggles, a period selector, a folder browser, gzip, overwrite, update-only
  and dry-run, a progress bar with a working cancel, and a log pane. Ctrl+Enter exports.
- **Date and time selectors.** `From` and `To` take a date and an `HH:MM` in UTC, with a calendar
  popup written from scratch, a `Now` button, and an inclusive `To` that means the bar at that
  minute. The resolved window is printed under the row.
- **The clock.** The server offset is measured from the freshest tick, bounded to UTC-12..UTC+14,
  subtracted from every bar and recorded in the manifest. `clock-check` shows bar, tick and UTC side
  by side.
- **The cost.** `spread_price = spread_points * point` per symbol, with contract size, tick size and
  value, volume limits and stops level. `specs` refreshes it at the moment you grade.
- **The evidence.** sha256 per file, row counts, first and last bar, gap and density summary, and
  `verify` to prove a finished export has not changed.
- **The command line.** `export`, `list`, `find`, `preview`, `verify`, `specs`, `clock-check`, with
  flags for anything the window can do, including `--update` to append only the bars that closed.
- **The exe.** A PyInstaller spec, a `build_exe.bat`, and a workflow that builds and smoke-tests
  `Quarry.exe` on Windows and attaches it to a release on a tag.
- **The tests.** 74 end-to-end checks against a fake terminal that hands bars back in server time,
  so the clock path is proven rather than assumed, plus 46 pure checks in the two selftests.
