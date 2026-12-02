"""The command line: `quarry`, and `python -m quarry`.

Every flag maps to one field of `engine.Request`, so the terminal and the window do the same work.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .engine import (GROUPS, PERIODS, PRESET_DAYS, TF, Request, ask, catalog, choose_symbols,
                     clock_check, connect, export, human, match_groups, measure_clock,
                     mode_preview, mode_specs, mode_verify, parse_period_key, parse_picks,
                     print_symbols, resolve, selftest, smoke)
def _choose_period_cli() -> tuple[datetime, datetime, str]:
    now = datetime.now(timezone.utc)
    print("\n3) Period")
    for i, (lab, _) in enumerate(PERIODS, 1):
        print(f"   {i}) {lab}")
    print(f"   {len(PERIODS) + 1}) custom from/to")
    pick = ask("   choose", "6")
    try:
        k = int(pick)
    except ValueError:
        k = 6
    if 1 <= k <= len(PERIODS):
        lab, days = PERIODS[k - 1]
        start = (datetime(2000, 1, 1, tzinfo=timezone.utc) if days == 0
                 else now - timedelta(days=days))
        return start, now, lab
    f = ask("   from (YYYY-MM-DD)", "2021-06-01")
    t = ask("   to   (YYYY-MM-DD)", now.strftime("%Y-%m-%d"))
    try:
        return (datetime.fromisoformat(f).replace(tzinfo=timezone.utc),
                datetime.fromisoformat(t).replace(tzinfo=timezone.utc) + timedelta(days=1),
                f"{f} .. {t}")
    except ValueError:
        print("   could not read those dates; using 2 years")
        return now - timedelta(days=730), now, "2 years"


VERBS = {
    "export": [],
    "list": ["--list"],
    "find": ["--find"],
    "verify": ["--verify"],
    "specs": ["--specs"],
    "preview": ["--preview"],
    "clock-check": ["--clock-check"],
    "clock": ["--clock-check"],
}


def expand_verb(argv: list[str]) -> list[str]:
    """`quarry verify --out X` becomes `quarry --verify --out X`.

    Verbs are sugar over one parser, not a second one, so there is one set of flags and one help
    text. `export` is the default, which is why it expands to nothing.
    """
    if argv and argv[0] in VERBS:
        return VERBS[argv[0]] + argv[1:]
    return argv


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Quarry: export MT5 bars, contract specifications and spread to CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="verbs: " + ", ".join(sorted(VERBS)) + "\ngroups: " + ", ".join(sorted(GROUPS)))
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--env", default=None, help="path to the .env holding the credentials")
    ap.add_argument("--symbols", default="", help="comma list of broker codes")
    ap.add_argument("--group", default="", help="preset(s): " + ", ".join(sorted(GROUPS)))
    ap.add_argument("--find", default="", help="filter the terminal's catalogue and exit")
    ap.add_argument("--list", action="store_true", help="print every available symbol and exit")
    ap.add_argument("--tf", "--frames", dest="tf", default=None, help="e.g. M5,M1 (default)")
    ap.add_argument("--from", dest="date_from", default="")
    ap.add_argument("--to", dest="date_to", default="")
    ap.add_argument("--last", default="", help="preset: " + ", ".join(PRESET_DAYS))
    ap.add_argument("--out", default="", help="output folder")
    ap.add_argument("--utc-offset-hours", type=float, default=None,
                    help="override the measured server offset")
    ap.add_argument("--no-shift", action="store_true", help="keep raw server time")
    ap.add_argument("--gzip", action="store_true", help="write .csv.gz")
    ap.add_argument("--update", action="store_true", help="append only bars newer than the manifest")
    ap.add_argument("--verify", action="store_true", help="re-hash a finished export and exit")
    ap.add_argument("--specs", action="store_true", help="refresh spread and specs only, no bars")
    ap.add_argument("--clock-check", action="store_true", help="show bar, tick and UTC side by side")
    ap.add_argument("--preview", nargs="?", const=10, type=int, default=0, metavar="N",
                    help="print the last N bars (default 10) of the selected symbols and exit")
    ap.add_argument("--bars", dest="preview", type=int, default=0, metavar="N",
                    help=argparse.SUPPRESS)
    ap.add_argument("--force", action="store_true", help="overwrite existing files")
    ap.add_argument("--dry-run", action="store_true", help="resolve and validate, write nothing")
    ap.add_argument("--quiet", action="store_true", help="no progress lines")
    ap.add_argument("--selftest", action="store_true", help="prove the pure parts, no terminal")
    ap.add_argument("--smoke", action="store_true",
                    help="prove the bundle can import numpy and MetaTrader5")
    a = ap.parse_args(expand_verb(sys.argv[1:]))

    if a.selftest:
        return selftest()
    if a.smoke:
        return smoke()

    out_dir = Path(a.out or os.getenv("MT5_EXPORT_DIR", "export"))
    if not out_dir.is_absolute():
        out_dir = Path.cwd() / out_dir

    if a.verify:                     # reading a manifest needs no terminal at all
        return mode_verify(out_dir)

    mt5, conn = connect(a.env)
    if mt5 is None:
        print(conn["reason"])
        if "MetaTrader5 unavailable" in conn.get("reason", ""):
            print("The CSV this tool writes is platform neutral: run it on the box, then copy the "
                  "output folder.")
        else:
            print(f"check MT5_LOGIN / MT5_PASSWORD / MT5_SERVER / MT5_TERMINAL_PATH in "
                  f"{conn.get('env') or '.env'}, and that the terminal is running.")
        return 2

    try:
        ai, ti = conn["account"], conn["terminal"]
        print("=" * 78)
        print(f"QUARRY {__version__}  by Complete Traders")
        print("=" * 78)
        print(f"  terminal  {getattr(ti, 'company', '?')} build {getattr(ti, 'build', '?')}")
        print(f"  path      {getattr(ti, 'path', '?')}")
        if ai:
            masked = str(ai.login)[:2] + "****" + str(ai.login)[-2:]
            print(f"  account   {'DEMO' if ai.trade_mode == 0 else 'FUNDED'} {masked}  "
                  f"{ai.server}  {ai.currency}  balance {ai.balance:,.2f}  leverage 1:{ai.leverage}")

        if a.specs:
            return mode_specs(mt5, out_dir)

        cat = catalog(mt5)
        if a.list or a.find:
            rows = cat
            if a.find:
                k = a.find.lower().replace("_", " ")
                rows = [r for r in rows
                        if k in f'{r["name"]} {r["desc"]} {r["path"]}'.lower().replace("_", " ")]
            print_symbols(rows)
            print(f"\n  {len(rows)} symbol(s)")
            return 0
        if a.clock_check:
            info = next((mt5.symbol_info(r["name"]) for r in cat[:40]
                         if mt5.symbol_info(r["name"])), None)
            if info is None:
                print("  no symbol available for a clock check")
                return 2
            c = clock_check(mt5, info)
            print(f"\n  symbol        {c['symbol']}")
            print(f"  last bar      {c['last_bar_server']}  (server)")
            print(f"  last tick     {c['last_tick_server']}  (server)")
            print(f"  utc now       {c['utc_now']}")
            print(f"  offset        {c['note']}  ({c['offset_s']}s)")
            return 0
        if a.preview:
            codes = [s.strip() for s in a.symbols.split(",") if s.strip()]
            if not codes:
                print("\n--preview needs --symbols")
                return 2
            tf = (a.tf or "M5,M1").split(",")[0].strip().upper()
            if tf not in TF:
                print(f"unknown timeframe {tf!r}; known: {', '.join(TF)}")
                return 2
            if a.no_shift:
                shift = 0
            elif a.utc_offset_hours is not None:
                shift = int(a.utc_offset_hours * 3600)
            else:
                names = [i.name for i in (resolve(mt5, c)[0] for c in codes) if i is not None]
                shift = measure_clock(mt5, names)[0] if names else 0
            return mode_preview(mt5, codes, tf, a.preview, shift)

        interactive = not (a.symbols or a.group)
        if interactive and not sys.stdin.isatty():
            print("\nnothing selected: pass --symbols or --group (see --list)")
            return 2
        if interactive:
            print("\n1) Symbols")
            names = [r["name"] for r in choose_symbols(cat)]
        else:
            wanted = [s.strip() for s in a.symbols.split(",") if s.strip()]
            wanted += [s.strip() for s in a.group.split(",") if s.strip()]
            names = [r["name"] for r in match_groups(cat, wanted)]
        if not names:
            print("  nothing selected")
            return 2

        if interactive and not a.tf:
            print("\n2) Timeframes")
            frames = list(TF)
            for i, t in enumerate(frames, 1):
                print(f"   {i}) {t}")
            idx = parse_picks(ask("   choose (default 2,1 = M5,M1)", "2,1"), len(frames))
            tfs = [frames[i - 1] for i in idx] or ["M5", "M1"]
        else:
            tfs = [t.strip().upper() for t in (a.tf or "M5,M1").split(",") if t.strip()]
        bad = [t for t in tfs if t not in TF]
        if bad:
            print(f"  unknown timeframe(s) {bad}; known: {', '.join(TF)}")
            return 2

        now = datetime.now(timezone.utc)
        if a.update:
            start, end, label = None, now, "update to now"
        elif a.date_from or a.date_to or a.last:
            if a.last:
                days = parse_period_key(a.last)
                if days is None:
                    print(f"  unknown --last {a.last!r}; use {', '.join(PRESET_DAYS)}")
                    return 2
                start = (datetime(2000, 1, 1, tzinfo=timezone.utc) if days == 0
                         else now - timedelta(days=days))
                label = a.last
            else:
                start = (datetime.fromisoformat(a.date_from).replace(tzinfo=timezone.utc)
                         if a.date_from else datetime(2000, 1, 1, tzinfo=timezone.utc))
                label = a.date_from or "start"
            end = (datetime.fromisoformat(a.date_to).replace(tzinfo=timezone.utc)
                   if a.date_to else now)
        elif interactive:
            start, end, label = _choose_period_cli()
        else:
            start, end, label = now - timedelta(days=730), now, "2 years (default)"

        if start and start >= min(end, now):
            print(f"  empty period: from {start:%Y-%m-%d} to {end:%Y-%m-%d}")
            return 2

        if not a.out and interactive:
            out_dir = Path(ask("\n4) Output folder", os.getenv("MT5_EXPORT_DIR", "export")))
            if not out_dir.is_absolute():
                out_dir = Path.cwd() / out_dir

        if interactive and not a.update and ask("  start the export? (y/n)", "y").lower() \
                not in ("y", "yes", ""):
            print("  cancelled")
            return 0

        req = Request(symbols=names, frames=tfs, start=start, end=end, out_dir=out_dir,
                      gzip=a.gzip, force=a.force, update=a.update, dry_run=a.dry_run,
                      shift=(int(a.utc_offset_hours * 3600) if a.utc_offset_hours is not None
                             else None),
                      no_shift=a.no_shift, label=label, quiet=a.quiet)
        print(f"\n  {len(names)} symbol(s), frames {','.join(tfs)}, "
              f"period {label}, folder {out_dir}")
        res = export(mt5, req, log=print)
        if not res.get("ok"):
            print(f"  {res.get('reason')}")
            return 2
        if res.get("dry_run"):
            print("\ndry run: nothing written")
            return 0
        print(f"\nwrote {len(res.get('written', []))} symbol(s), "
              f"{human(res.get('rows', 0))} new bars -> {out_dir}")
        print(f"  {res.get('path')}")
        for r in res.get("refused", []):
            print(f"  REFUSED {r}")
        return 0
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
