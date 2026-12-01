"""End-to-end tests for Quarry, against a fake terminal. No Windows, no MetaTrader5.

The fake hands bars back in **server time** (UTC+2), so these tests prove the clock path rather
than assuming it: the first row of the CSV must land within one bar of the requested UTC start, and
the manifest must record the 7200-second offset. If the tool ever stopped subtracting the offset,
that assertion fails.

    python tests/run_tests.py            # engine, then the window if a display is available
    python tests/run_tests.py --quick    # engine only
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import fake_mt5                                            # noqa: E402
sys.modules["MetaTrader5"] = fake_mt5                      # the engine imports this name
import quarry.engine as E                                  # noqa: E402
import quarry.cli as C                                     # noqa: E402

FAILS: list[str] = []
PASSES = 0


def check(name: str, cond, detail: str = "") -> bool:
    global PASSES
    if cond:
        PASSES += 1
        print(f"  ok    {name}" + (f"   {detail}" if detail else ""))
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}" + (f"   {detail}" if detail else ""))
    return bool(cond)


def section(title: str) -> None:
    print(f"\n{title}\n" + "-" * 72)


def read_csv(path: Path):
    import gzip
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        header = fh.readline().strip().split(",")
        rows = [line.rstrip("\n").split(",") for line in fh if line.strip()]
    return header, rows


def epoch(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
               .replace(tzinfo=timezone.utc).timestamp())


# ------------------------------------------------------------------ engine

def engine_tests(tmp: Path) -> None:
    os.environ.update(MT5_LOGIN="12345678", MT5_PASSWORD="secret",
                      MT5_SERVER="Deriv-Demo", MT5_TERMINAL_PATH="C:/x/terminal64.exe")
    for k in ("MT5_SYMBOL_MAP",):
        os.environ.pop(k, None)

    section("cli: verbs")
    check("verify verb becomes a flag", C.expand_verb(["verify", "--out", "X"]) == ["--verify", "--out", "X"])
    check("find verb takes its argument", C.expand_verb(["find", "Gold"]) == ["--find", "Gold"])
    check("export is the default", C.expand_verb(["export", "--last", "5y"]) == ["--last", "5y"])
    check("no verb is left alone", C.expand_verb(["--help"]) == ["--help"])
    check("an unknown word is not a verb", C.expand_verb(["nonsense"]) == ["nonsense"])

    section("engine: connection and catalogue")
    mt5, info = E.connect()
    check("connect returns the module", mt5 is not None, str(info.get("reason", "")))
    check("connect reports ok", bool(info.get("ok")))
    check("account is demo", info.get("is_demo") is True)
    offset, note = E.measure_clock(mt5, ["1HZ75V"])
    check("clock measured at the broker offset", offset == fake_mt5.SERVER_OFFSET_S,
          f"{offset}s {note}")

    cat = E.catalog(mt5)
    check("catalogue read", len(cat) == len(fake_mt5.CATALOGUE), f"{len(cat)} symbols")
    check("catalogue carries folders",
          all(r["group"] for r in cat), sorted({r["group"] for r in cat})[0])
    vol = E.match_groups(cat, ["volatility"])
    check("preset volatility", [r["name"] for r in vol][:3] == ["1HZ100V", "1HZ10V", "1HZ25V"]
          or len(vol) == 5, f"{len(vol)} matched")
    step = E.match_groups(cat, ["step"])
    check("preset step", {r["name"] for r in step} == {"stpRNG", "stpRNG2"}, str(len(step)))
    info75, _ = E.resolve(mt5, "1HZ75V")
    check("resolve a code", info75 is not None and info75.name == "1HZ75V")
    missing, cands = E.resolve(mt5, "NOPE")
    check("unresolved reports candidates or nothing", missing is None, str(cands[:2]))

    section("engine: export")
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=30)
    out = tmp / "run1"
    req = E.Request(symbols=["1HZ75V", "stpRNG"], frames=["M5", "M1"], start=start, end=end,
                    out_dir=out, label="30 days")
    lines: list[str] = []
    res = E.export(mt5, req, log=lines.append)
    check("export ok", res.get("ok") is True, str(res.get("reason", "")))
    check("two symbols written", sorted(res.get("written", [])) == ["1HZ75V", "stpRNG"])
    man = res["manifest"]
    check("manifest offset recorded", man["clock"]["offset_s"] == fake_mt5.SERVER_OFFSET_S)
    check("manifest schema", man["schema"] == E.SCHEMA)

    m5 = out / "1HZ75V_M5.csv"
    m1 = out / "1HZ75V_M1.csv"
    check("M5 file exists", m5.exists())
    check("M1 file exists", m1.exists())
    header, rows = read_csv(m5)
    check("csv header", header == ["time", "open", "high", "low", "close", "tick_volume", "spread"],
          ",".join(header))
    check("M5 rows present", len(rows) > 8000, f"{len(rows)} rows")

    first, last = epoch(rows[0][0]), epoch(rows[-1][0])
    check("first bar is at or after the requested UTC start", first >= int(start.timestamp()),
          rows[0][0])
    check("first bar is within one bar of the start", first - int(start.timestamp()) < 300,
          f"+{first - int(start.timestamp())}s")
    check("last bar is at or before the requested UTC end", last <= int(end.timestamp()),
          rows[-1][0])
    check("the UTC shift was applied (not server time)",
          abs((last - int(end.timestamp()))) < 300, f"{last - int(end.timestamp())}s from end")

    stamps = [epoch(r[0]) for r in rows]
    check("timestamps strictly increase", all(b > a for a, b in zip(stamps, stamps[1:])))
    check("bar spacing is one M5", all(b - a == 300 for a, b in zip(stamps[:50], stamps[1:51])))

    entry = man["symbols"]["1HZ75V"]
    check("spread captured in points", entry["spread_points"] == 6, str(entry["spread_points"]))
    check("spread_price = points x point", abs(entry["spread_price"] - 0.06) < 1e-12,
          str(entry["spread_price"]))
    check("contract specs captured", entry["contract_size"] > 0 and entry["tick_size"] > 0,
          f"contract {entry['contract_size']:g} tick {entry['tick_size']:g}")
    check("validation density is 1", abs(entry["files"]["M5"]["validation"]["density"] - 1) < 0.01,
          str(entry["files"]["M5"]["validation"]["density"]))
    check("manifest rows match the file", entry["files"]["M5"]["rows"] == len(rows),
          f"{entry['files']['M5']['rows']} vs {len(rows)}")
    check("manifest hash matches the file",
          entry["files"]["M5"]["sha256"] == E.sha256(m5))

    m1_rows = read_csv(m1)[1]
    check("M1 is five times denser than M5", 4.9 * len(rows) <= len(m1_rows) <= 5.1 * len(rows),
          f"{len(m1_rows)} vs {len(rows)}")

    section("engine: verify, specs, preview")
    lines = []
    rc = E.mode_verify(out, log=lines.append)
    check("verify a clean export", rc == 0, lines[-1] if lines else "")
    bad = tmp / "run1" / "1HZ75V_M5.csv"
    with open(bad, "a", encoding="utf-8") as fh:
        fh.write("2020-01-01 00:00:00,1,1,1,1,1,1\n")
    lines = []
    rc = E.mode_verify(out, log=lines.append)
    check("verify catches a changed file", rc == 1, lines[-1] if lines else "")
    with open(bad, "r", encoding="utf-8") as fh:
        text = fh.read().splitlines(keepends=True)
    with open(bad, "w", encoding="utf-8") as fh:
        fh.writelines(text[:-1])

    lines = []
    rc = E.mode_specs(mt5, out, log=lines.append)
    check("specs refresh", rc == 0, lines[-1] if lines else "")

    lines = []
    rc = E.mode_preview(mt5, ["1HZ75V"], "M5", 6, fake_mt5.SERVER_OFFSET_S, log=lines.append)
    joined = "\n".join(lines)
    check("preview returns bars", rc == 0 and "1HZ75V" in joined and "close" in joined,
          f"{len(lines)} lines")

    section("engine: dry run and update")
    dry = tmp / "dry"
    res = E.export(mt5, E.Request(symbols=["1HZ75V"], frames=["M5"], start=start, end=end,
                                  out_dir=dry, dry_run=True), log=lambda *_: None)
    check("dry run ok", res.get("ok") is True)
    check("dry run writes nothing", not (dry / "1HZ75V_M5.csv").exists())

    # update: export to a fixed end, then ask for the bars that closed since
    updir = tmp / "upd"
    now = datetime.now(timezone.utc)
    first_end = now - timedelta(minutes=15)
    E.export(mt5, E.Request(symbols=["1HZ75V"], frames=["M5"],
                            start=first_end - timedelta(days=2), end=first_end,
                            out_dir=updir), log=lambda *_: None)
    before = read_csv(updir / "1HZ75V_M5.csv")[1]
    res = E.export(mt5, E.Request(symbols=["1HZ75V"], frames=["M5"], start=None,
                                  end=datetime.now(timezone.utc), out_dir=updir, update=True,
                                  force=False), log=lambda *_: None)
    check("update ok", res.get("ok") is True, str(res.get("reason", "")))
    after = read_csv(updir / "1HZ75V_M5.csv")[1]
    check("update appended the bars that closed", len(after) > len(before),
          f"{len(before)} -> {len(after)}")
    check("update did not rewrite the history",
          [r[0] for r in after[:len(before)]] == [r[0] for r in before])
    stamps2 = [epoch(r[0]) for r in after]
    check("no duplicate timestamps after update",
          len(stamps2) == len(set(stamps2)), str(len(stamps2) - len(set(stamps2))))
    check("appended bars are strictly newer", stamps2 == sorted(stamps2))

    section("engine: force and skip")
    res = E.export(mt5, E.Request(symbols=["1HZ75V"], frames=["M5"], start=start, end=end,
                                  out_dir=out), log=lambda *_: None)
    check("existing file is skipped without force",
          "1HZ75V M5" in res.get("skipped", []), str(res.get("skipped")))
    res = E.export(mt5, E.Request(symbols=["1HZ75V"], frames=["M5"], start=start, end=end,
                                  out_dir=out, force=True), log=lambda *_: None)
    check("force rewrites", res.get("ok") is True and "1HZ75V" in res.get("written", []))

    section("engine: gzip")
    gzdir = tmp / "gz"
    res = E.export(mt5, E.Request(symbols=["stpRNG"], frames=["M5"], start=start, end=end,
                                  out_dir=gzdir, gzip=True), log=lambda *_: None)
    gz = gzdir / "stpRNG_M5.csv.gz"
    check("gzip written", gz.exists())
    check("gzip reads back", len(read_csv(gz)[1]) > 100)


# ------------------------------------------------------------------ gui

def gui_tests(tmp: Path) -> None:
    section("gui: window")
    try:
        import tkinter as tk
    except Exception as exc:
        print(f"  skip  tkinter is not available ({exc})")
        return
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as exc:
        print(f"  skip  no display ({exc})")
        return

    import quarry.gui as G

    def pump(cond, timeout=40.0):
        end = time.time() + timeout
        while time.time() < end:
            root.update()
            time.sleep(0.02)
            if cond():
                return True
        return False

    # the window must open with the .env already in the fields, not blank
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER", "MT5_TERMINAL_PATH"):
        os.environ.pop(k, None)
    envp = tmp / "gui.env"
    envp.write_text("MT5_LOGIN=99999999\nMT5_PASSWORD=pw\nMT5_SERVER=Deriv-Demo\n",
                    encoding="utf-8")
    app = G.App(root, str(envp), True)
    root.update()
    check("window built", app.root is root)
    check("env prefills the login field", app.login.get() == "99999999", app.login.get())
    check("env prefills the server field", app.server.get() == "Deriv-Demo", app.server.get())
    check("demo catalogue loaded", len(app.cat) >= 20, f"{len(app.cat)} symbols")
    check("default frames are M1 and M5", app.frames() == ["M1", "M5"], str(app.frames()))
    check("estimate is shown", "rows" in app.estimate_label.cget("text"),
          app.estimate_label.cget("text"))
    check("window label resolves", "window" in app.window_label.cget("text"),
          app.window_label.cget("text"))

    # date and time selectors
    check("instant combines date and time",
          G.instant("2024-03-05", "14", "45", None)
          == datetime(2024, 3, 5, 14, 45, tzinfo=timezone.utc))
    try:
        G.instant("2024-02-30", "00", "00", None)
        invalid_caught = False
    except ValueError:
        invalid_caught = True
    check("instant refuses an impossible date", invalid_caught)

    pop = G.CalendarPopup(app.root, app.from_var, app._on_custom)
    root.update()
    start_month = pop.month
    pop.shift(1)
    check("calendar steps a month", pop.month == (start_month % 12) + 1)
    pop.shift(-1)
    pop._pick(15)
    check("calendar writes the date", app.from_var.get().endswith("-15"), app.from_var.get())
    check("picking a date switches to custom", app.period_var.get() == "custom")

    # a real export through the window, against the fake terminal
    app.demo = False
    app.out_var.set(str(tmp / "gui"))
    app.chosen = ["1HZ75V", "stpRNG"]
    app.refresh_chosen()
    app.period_var.set("custom")
    now = datetime.now(timezone.utc)
    app.from_var.set(f"{(now - timedelta(days=20)):%Y-%m-%d}")
    app.h1.set("00")
    app.m1.set("00")
    app.to_var.set(f"{now:%Y-%m-%d}")
    app.h2.set(f"{now:%H}")
    app.m2.set(f"{now:%M}")
    app.frame_vars["M1"].set(False)
    app.update_estimate()

    app.do_connect()
    check("window connected", pump(lambda: app.mt5 is not None), "")
    check("account shown after connect", "DEMO" in app.account_label.cget("text"),
          app.account_label.cget("text"))
    app.refresh_catalogue()
    check("catalogue refreshed through the window",
          pump(lambda: (not app.busy) and len(app.cat) >= 20), f"{len(app.cat)}")
    app.chosen = ["1HZ75V", "stpRNG"]
    app.refresh_chosen()

    app.do_export()
    done = pump(lambda: (not app.busy) and app.progress["value"] >= 99)
    check("export finished", done)
    out = tmp / "gui"
    check("window wrote the CSVs", (out / "1HZ75V_M5.csv").exists()
          and (out / "stpRNG_M5.csv").exists())
    check("window wrote the manifest", (out / "EXPORT_MANIFEST.json").exists())
    if (out / "EXPORT_MANIFEST.json").exists():
        import json
        man = json.loads((out / "EXPORT_MANIFEST.json").read_text(encoding="utf-8"))
        check("window manifest has the spread", man["symbols"]["1HZ75V"]["spread_price"] > 0,
              str(man["symbols"]["1HZ75V"]["spread_price"]))
        check("window manifest has one frame", man["frames"] == ["M5"], str(man["frames"]))
    check("progress reached the end", app.progress["value"] >= 99, str(app.progress["value"]))
    check("status says done", "done" in app.status.cget("text").lower()
          or "wrote" in app.status.cget("text").lower(), app.status.cget("text"))

    # an invalid period is refused with a sentence, not a traceback
    app.period_var.set("custom")
    app.from_var.set("2026-01-01")
    app.to_var.set("2025-01-01")
    try:
        app._request()
        refused = False
    except ValueError as exc:
        refused = "not before" in str(exc)
    check("an inverted range is refused", refused)
    app.period_var.set("5y")
    app._period_changed()

    root.destroy()


def main() -> int:
    quick = "--quick" in sys.argv
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="mt5export_"))
    try:
        engine_tests(tmp)
        if not quick:
            gui_tests(tmp)
    except Exception:
        print("\nUNEXPECTED ERROR\n" + traceback.format_exc())
        FAILS.append("unexpected error")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    total = PASSES + len(FAILS)
    print("\n" + "=" * 72)
    print(f"{PASSES}/{total} checks passed in {time.time() - t0:.1f}s")
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
        print("RESULT FAIL")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
