"""The engine: bars, contract specifications and the broker's spread, from MetaTrader 5.

Everything that touches the terminal or the disk lives here, and nothing else does. `cli.py` and
`gui.py` are thin front ends over `export(mt5, Request)`, so a fix reaches both and they cannot
drift apart.

Three things are treated as data rather than as an afterthought:

  1. **the spread.** `symbol_info(sym).spread` points times `point`, per symbol, in the manifest.
     A download without it cannot be costed.
  2. **the clock.** MT5 timestamps bars in server time. The offset is measured from the freshest
     tick, bounded to UTC-12..UTC+14, subtracted from every bar so the CSV is UTC, and recorded.
  3. **the contract.** Contract size, tick size and value, volume limits and stops level, because
     those decide position sizing and a backtest must not invent them.
"""
from __future__ import annotations

from . import APP_NAME, ORG, __version__

import argparse
import gzip
import hashlib
import json
import os

import numpy as np
from dataclasses import dataclass
import platform
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "quarry.export.v1"
BS = chr(92)                      # the Windows path separator, written unambiguously

TF = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
      "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4",
      "D1": "TIMEFRAME_D1", "W1": "TIMEFRAME_W1", "MN1": "TIMEFRAME_MN1"}
TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240,
          "D1": 1440, "W1": 10080, "MN1": 43200}

# Presets are matched against name, description and folder, so they work on any broker.
GROUPS = {
    "lab":        ["XAUUSD", "XAGUSD", "USDJPY", "EURUSD", "GBPUSD", "US30", "US100", "US500"],
    "volatility": ["volatility"],
    "step":       ["step index"],
    "jump":       ["jump"],
    "boomcrash":  ["boom", "crash"],
    "range":      ["range break"],
    "drift":      ["bull market", "bear market"],
    "crypto":     ["btc", "bitcoin", "eth", "ethereum", "crypto"],
    "basket":     ["basket"],
    "forex":      ["forex"],
    "metals":     ["gold", "silver", "xau", "xag"],
    "indices":    ["index", "us30", "us100", "us500"],
}
PERIODS = [("30 days", 30), ("90 days", 90), ("6 months", 182), ("1 year", 365),
           ("2 years", 730), ("5 years", 1825), ("all available", 0)]
PRESET_DAYS = {"30d": 30, "90d": 90, "6m": 182, "1y": 365, "2y": 730, "5y": 1825, "all": 0}


# ------------------------------------------------------------------ small helpers

def iso(epoch) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def top_group(path: str) -> str:
    return path.replace(BS, "/").split("/")[0] if path else ""


def human(n: int) -> str:
    return f"{n:,}"


def parse_picks(raw: str, n: int) -> list[int]:
    """`1,3,5-8` -> 1-based indices. `all`/`a`/`*` selects everything, empty selects nothing."""
    raw = (raw or "").strip().lower()
    if raw in ("", "none", "n", "0"):
        return []
    if raw in ("all", "a", "*"):
        return list(range(1, n + 1))
    out: list[int] = []
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                continue
            if lo > hi:
                lo, hi = hi, lo
            out += list(range(lo, hi + 1))
        else:
            try:
                out.append(int(part))
            except ValueError:
                continue
    return sorted({i for i in out if 1 <= i <= n})


def parse_period_key(key: str) -> int | None:
    return PRESET_DAYS.get((key or "").strip().lower())


def fmt_price(v: float, digits: int) -> str:
    return f"{v:.{digits}f}" if digits >= 0 else repr(v)


# ------------------------------------------------------------------ environment

def install_root() -> Path:
    """Where the program lives: the executable's folder when frozen, the repo root otherwise."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def config_dir() -> Path:
    """Where settings and state belong: beside the executable when frozen, else ~/.quarry.

    A PyInstaller onefile binary unpacks into a temporary folder, so anything written next to
    `__file__` disappears when it exits. The executable's own directory is the honest answer there,
    and a per-user folder is the honest answer for an installed package.
    """
    d = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
         else Path.home() / ".quarry")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def load_env(explicit: str | None) -> str | None:
    """Fill gaps from a .env. The real environment wins, so a shell override always works."""
    cands = [explicit] if explicit else [".env",
                                        str(config_dir() / ".env"),
                                        str(install_root() / ".env"),
                                        os.path.expanduser("~/.quarry/.env")]
    for c in cands:
        if not c:
            continue
        p = Path(c)
        if not p.exists():
            continue
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
        return str(p)
    return explicit if explicit and Path(explicit).exists() else None


# ------------------------------------------------------------------ prompts

def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        return input(f"{prompt}{suffix}: ").strip() or default
    except EOFError:
        return default


# ------------------------------------------------------------------ catalogue

def catalog(mt5) -> list[dict]:
    rows = []
    for s in mt5.symbols_get() or []:
        path = getattr(s, "path", "") or ""
        rows.append({"name": s.name, "desc": getattr(s, "description", "") or "",
                     "path": path, "group": top_group(path)})
    rows.sort(key=lambda r: (r["group"], r["name"]))
    return rows


def match_groups(cat: list[dict], wanted: list[str]) -> list[dict]:
    """Exact codes first, then preset text, then a plain substring. Nothing is guessed silently."""
    picked: dict[str, dict] = {}
    for w in wanted:
        hit = next((r for r in cat if r["name"].lower() == w.lower()), None)
        if hit:
            picked[hit["name"]] = hit
    for w in wanted:
        needles = GROUPS.get(w.lower(), [w])
        for r in cat:
            blob = f'{r["name"]} {r["desc"]} {r["path"]}'.lower().replace("_", " ")
            if any(nd.lower().replace("_", " ") in blob for nd in needles):
                picked[r["name"]] = r
    return sorted(picked.values(), key=lambda r: r["name"])


def print_symbols(rows: list[dict], start: int = 1) -> None:
    group = None
    for i, r in enumerate(rows, start):
        if r["group"] != group:
            group = r["group"]
            print(f"  [{group or 'other'}]")
        print(f"   {i:3d}) {r['name']:32s} {r['desc'][:44]}")


def choose_symbols(cat: list[dict]) -> list[dict]:
    """Presets and broker folders first, so a catalogue of a thousand symbols stays pickable."""
    presets = []
    for name in sorted(GROUPS):
        members = match_groups(cat, [name])
        if members:
            presets.append((name, members))
    folders: dict[str, list[dict]] = {}
    for r in cat:
        folders.setdefault(r["group"] or "other", []).append(r)

    print(f"\n  {len(cat)} symbols. Pick a preset or a folder, then choose inside it.")
    n = 0
    for name, members in presets:
        n += 1
        print(f"   {n:2d}) {name:14s} {len(members):4d}")
    folder_start = n + 1
    for name in sorted(folders):
        n += 1
        print(f"   {n:2d}) folder: {name:20s} {len(folders[name]):4d}")
    print(f"    f) filter by text      a) all {len(cat)}      q) quit")

    while True:
        raw = ask("  choose", "q").lower()
        if raw in ("q", "quit", ""):
            return []
        if raw in ("a", "all", "*"):
            return cat
        if raw in ("f", "filter"):
            needle = ask("  filter text", "")
            k = needle.lower().replace("_", " ")
            shown = [r for r in cat
                     if k in f'{r["name"]} {r["desc"]} {r["path"]}'.lower().replace("_", " ")]
            if not shown:
                print("  no match")
                continue
            print_symbols(shown)
            idx = parse_picks(ask("  pick", "all"), len(shown))
            return [shown[i - 1] for i in idx]
        try:
            k = int(raw)
        except ValueError:
            continue
        if 1 <= k <= len(presets):
            label, members = presets[k - 1]
        elif folder_start <= k <= n:
            label = sorted(folders)[k - folder_start]
            members = folders[label]
        else:
            print("  out of range")
            continue
        print(f"\n  {label}: {len(members)} symbols")
        print_symbols(members)
        idx = parse_picks(ask("  pick (enter for all)", "all"), len(members))
        return [members[i - 1] for i in idx]


# ------------------------------------------------------------------ resolution and clock

def resolve(mt5, code: str) -> tuple[object | None, list[str]]:
    info = mt5.symbol_info(code)
    if info is not None:
        return info, []
    for part in os.getenv("MT5_SYMBOL_MAP", "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() == code:
                info = mt5.symbol_info(v.strip())
                if info is not None:
                    return info, []
    key = code.lower().replace("_", "")
    cands = sorted({s.name for s in (mt5.symbols_get() or [])
                    if key and key in f"{s.name} {getattr(s, 'description', '')}".lower()
                    .replace("_", "")})
    return None, cands[:15]


def measure_clock(mt5, names: list[str]) -> tuple[int, str]:
    """Server minus UTC in seconds, from the freshest tick.

    A 24/7 instrument always has a fresh tick, so this is reliable on synthetic venues where an
    FX-only measurement would read the weekend. Rounded to a minute; refuses an implausible value.
    """
    now = int(datetime.now(timezone.utc).timestamp())
    freshest = 0
    for n in names:
        t = mt5.symbol_info_tick(n)
        if t and t.time:
            freshest = max(freshest, int(t.time))
    if not freshest:
        return 0, "unmeasured (no tick yet)"
    raw = int(round((freshest - now) / 60.0)) * 60
    if abs(raw) > 14 * 3600:
        return 0, f"refused: {raw}s is outside UTC-12..UTC+14, so no shift is applied"
    if raw == 0:
        return 0, "server is UTC"
    sign = "+" if raw > 0 else "-"
    return raw, f"server is UTC{sign}{abs(raw) // 3600:02d}:{abs(raw) % 3600 // 60:02d}"


def clock_check(mt5, info) -> dict:
    """A visible proof of the offset: the last bar, the last tick, and UTC now, side by side."""
    tfattr = getattr(mt5, TF["M5"])
    bars = mt5.copy_rates_from_pos(info.name, tfattr, 0, 2)
    tick = mt5.symbol_info_tick(info.name)
    now = int(datetime.now(timezone.utc).timestamp())
    last_bar = int(bars[-1]["time"]) if bars is not None and len(bars) else None
    last_tick = int(tick.time) if tick else None
    offset, note = measure_clock(mt5, [info.name])
    return {"symbol": info.name, "last_bar_server": iso(last_bar),
            "last_tick_server": iso(last_tick), "utc_now": iso(now),
            "offset_s": offset, "note": note,
            "bar_to_tick_s": (last_tick - last_bar) if (last_tick and last_bar) else None}


# ------------------------------------------------------------------ data

def earliest(mt5, info, tfattr, wanted_start: datetime, end: datetime) -> datetime:
    """Clamp a requested start to where the series actually begins, so 'all' is not 300 empty calls."""
    if (end - wanted_start).days <= 400:
        return wanted_start
    cur = wanted_start
    while cur < end:
        probe_end = min(cur + timedelta(days=7), end)
        got = mt5.copy_rates_range(info.name, tfattr, cur, probe_end)
        if got is not None and len(got):
            return cur - timedelta(days=1)
        cur += timedelta(days=90)
    return end


def ensure(mt5) -> bool:
    """Reconnect if the terminal dropped. -10004 (no IPC) is a condition, not a failure."""
    try:
        if mt5.terminal_info() is not None:
            return True
        mt5.shutdown()
        time.sleep(1)
        kw = {}
        if os.getenv("MT5_LOGIN"):
            kw = {"login": int(os.environ["MT5_LOGIN"]),
                  "password": os.getenv("MT5_PASSWORD", ""),
                  "server": os.getenv("MT5_SERVER", "")}
        if os.getenv("MT5_TERMINAL_PATH"):
            kw["path"] = os.environ["MT5_TERMINAL_PATH"]
        return bool(mt5.initialize(**kw))
    except Exception:
        return False


BAR_DTYPE = np.dtype([("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
                      ("close", "f8"), ("tick_volume", "i8"), ("spread", "i8")])


def empty_bars() -> "np.ndarray":
    return np.zeros(0, dtype=BAR_DTYPE)


def fetch(mt5, info, tf: str, start: datetime, end: datetime, shift: int,
          quiet: bool = False) -> tuple["np.ndarray", list[str]]:
    """copy_rates_range in month chunks, padded, filtered, deduplicated and returned as an array.

    The pad removes the ambiguity about whether `date_from` is read as UTC or as server time: a
    wrong reading costs a day of extra bars at the edge, never a missing day inside the window.

    It stays an array rather than becoming a list of dicts, because five years of M1 is 2.6 million
    bars: as dicts that is about a gigabyte and the export died of MemoryError on the eleventh
    symbol. The same rows as a structured array are 145 MB.
    """
    tfattr = getattr(mt5, TF[tf])
    parts: list["np.ndarray"] = []
    problems: list[str] = []
    lo = int(start.timestamp()) + shift
    hi = int(end.timestamp()) + shift
    cur = start - timedelta(days=1)
    stop = end + timedelta(days=1)
    total_s = max(1.0, (stop - start).total_seconds())
    kept = 0
    while cur < stop:
        nxt = min(cur + timedelta(days=31), stop)
        got = None
        for attempt in range(4):
            got = mt5.copy_rates_range(info.name, tfattr, cur, nxt)
            if got is not None:
                break
            err = mt5.last_error()
            problems.append(f"{iso(cur.timestamp())} attempt {attempt + 1}: {err}")
            if err and err[0] == -10004:
                ensure(mt5)
            time.sleep(1.0 + attempt)
        if got is not None and len(got):
            a = np.asarray(got)
            keep = (a["time"] >= lo) & (a["time"] <= hi)   # strict at the start, MT5's own rule
            n = int(keep.sum())
            if n:
                sub = np.empty(n, dtype=BAR_DTYPE)
                for field in BAR_DTYPE.names:
                    sub[field] = a[field][keep]
                parts.append(sub)
                kept += n
        if not quiet:
            pct = 100 * min(1.0, (nxt - start).total_seconds() / total_s)
            sys.stdout.write(f"\r      {tf:3s} {pct:5.1f}%  {human(kept)} bars   ")
            sys.stdout.flush()
        cur = nxt
    if not quiet:
        sys.stdout.write("\r" + " " * 48 + "\r")
        sys.stdout.flush()
    if not parts:
        return empty_bars(), problems
    arr = parts[0] if len(parts) == 1 else np.concatenate(parts)
    del parts
    # Chunks usually join cleanly. Sort and deduplicate only when they do not: np.unique returns a
    # full copy of the frame, which on five years of M1 is another 145 MB for nothing.
    if len(arr) > 1 and not bool(np.all(np.diff(arr["time"]) > 0)):
        _, first = np.unique(arr["time"], return_index=True)
        arr = arr[first]
    return arr, problems


def validate(rows: "np.ndarray", tf: str, always_on: bool,
             expected: int | None = None) -> dict:
    """Refuse a series that cannot be what it claims, and say whether it covers the window.

    MN1 is exempt from the span rule, because a month is 28 to 31 days and the ratio would be
    wrong for a perfectly good series.
    """
    if rows is None or not len(rows):
        return {"ok": False, "why": "no bars returned for this range"}
    step = TF_MIN[tf] * 60
    ep = rows["time"]
    n = int(len(ep))
    dup = n - int(len(np.unique(ep)))
    gaps = np.diff(ep)
    span_h = float((ep[-1] - ep[0]) / 3600.0)
    expect_h = (n - 1) * step / 3600.0
    bad = int(np.count_nonzero(
        (rows["high"] < np.maximum(rows["open"], rows["close"]) - 1e-12) |
        (rows["low"] > np.minimum(rows["open"], rows["close"]) + 1e-12)))
    ratio = span_h / expect_h if expect_h else 0.0
    # A hole keeps the span and drops bars, so density rises above 1; truncation lowers it.
    # A 3 percent tolerance still allows a brief venue outage across a multi-year series.
    span_ok = True if tf == "MN1" else (abs(ratio - 1.0) <= 0.03 or not always_on)
    ok = dup == 0 and bad == 0 and span_ok
    out = {"ok": ok, "step_s": step, "span_h": round(span_h, 2),
           "expected_h": round(expect_h, 2), "density": round(ratio, 4),
           "duplicates": dup, "bad_ohlc": bad,
           "gaps_over_step": int(np.count_nonzero(gaps > step)),
           "largest_gap_h": round(float(gaps.max()) / 3600.0, 2) if len(gaps) else 0.0}
    # Density says the bars are self-consistent. It says nothing about whether the series covers
    # the window that was asked for: MT5 clips history at its "Max bars in chart" setting, default
    # 100,000, so a five-year M1 request silently arrives as 69 days and every internal check still
    # passes. Coverage is the number that would have caught it.
    if expected:
        out["bars_expected"] = int(expected)
        out["coverage"] = round(n / expected, 4)
        out["truncated"] = out["coverage"] < 0.98
    return out


def write_csv(path: Path, rows: "np.ndarray", shift: int, digits: int,
              gz: bool = False, append: bool = False) -> None:
    """Write the array. Times are converted in one vectorised pass, prices to the broker's digits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = gzip.open if gz else open
    mode = "at" if append else "wt"
    fmt = "{:." + str(max(0, digits)) + "f}"
    n = len(rows)
    with raw(path, mode, encoding="utf-8", newline="") as fh:
        if not append:
            fh.write("time,open,high,low,close,tick_volume,spread\n")
        # A block at a time: formatting the timestamps for a whole five-year M1 frame builds an
        # array of 2.6 million strings and a second one for the replace, which is 400 MB of
        # transient garbage for a file that is written once.
        for lo_i in range(0, n, 250_000):
            hi_i = min(lo_i + 250_000, n)
            block = rows[lo_i:hi_i]
            stamps = np.datetime_as_string(
                (block["time"] - shift).astype("datetime64[s]"), unit="s")
            for t, o, h, lo, c, v, sp in zip(stamps.tolist(), block["open"].tolist(),
                                             block["high"].tolist(), block["low"].tolist(),
                                             block["close"].tolist(),
                                             block["tick_volume"].tolist(),
                                             block["spread"].tolist()):
                fh.write(f"{t.replace('T', ' ')},{fmt.format(o)},{fmt.format(h)},"
                         f"{fmt.format(lo)},{fmt.format(c)},{int(v)},{int(sp)}\n")


def csv_stats(path: Path) -> tuple[int, str | None, str | None]:
    """Rows (excluding the header) and the first and last timestamps, read from the file."""
    opener = gzip.open if path.suffix == ".gz" else open
    rows, first, last, prev = 0, None, None, None
    with opener(path, "rt", encoding="utf-8") as fh:
        header = fh.readline()
        if not header.startswith("time,"):
            return 0, None, None
        for line in fh:
            if not line.strip():
                continue
            t = line.split(",", 1)[0]
            if first is None:
                first = t
            prev, last = last, t
            rows += 1
    return rows, first, last


def file_path(out_dir: Path, sym: str, tf: str, gz: bool) -> Path:
    return out_dir / (f"{sym}_{tf}.csv" + (".gz" if gz else ""))


def spec_entry(info) -> dict:
    return {
        "broker_name": info.name,
        "description": getattr(info, "description", ""),
        "path": getattr(info, "path", ""),
        "digits": int(info.digits),
        "point": float(info.point),
        "spread_points": int(info.spread),
        "spread_price": round(int(info.spread) * float(info.point), 12),
        "contract_size": float(info.trade_contract_size),
        "tick_size": float(info.trade_tick_size),
        "tick_value": float(info.trade_tick_value),
        "volume_min": float(info.volume_min),
        "volume_max": float(info.volume_max),
        "volume_step": float(info.volume_step),
        "stops_level_points": int(getattr(info, "trade_stops_level", 0) or 0),
        "filling_mode": int(info.filling_mode),
        "trade_mode": int(info.trade_mode),
        "currency_profit": getattr(info, "currency_profit", None),
        "always_on": top_group(getattr(info, "path", "")).lower().startswith(("synthetic", "crypto")),
        "files": {},
    }


# ------------------------------------------------------------------ modes

def mode_preview(mt5, codes: list[str], tf: str, n: int, shift: int, log=print) -> int:
    """Show the last N bars of each symbol, UTC, with the spread beside them.

    The cheapest way to answer "is this the instrument I think it is, on the clock I think it is".
    """
    rc = 0
    for code in codes:
        info, cands = resolve(mt5, code)
        if info is None:
            log(f"\n{code}: not in this terminal"
                  + (f" (candidates: {', '.join(cands)})" if cands else ""))
            rc = 1
            continue
        mt5.symbol_select(info.name, True)
        got = mt5.copy_rates_from_pos(info.name, getattr(mt5, TF[tf]), 0, max(1, n))
        if got is None or not len(got):
            log(f"\n{info.name}: no {tf} bars")
            rc = 1
            continue
        digits = int(info.digits)
        log(f"\n{info.name}  {getattr(info, 'description', '')}  {tf}  "
              f"digits {digits}  spread {int(info.spread)} pts = "
              f"{int(info.spread) * float(info.point):g} price")
        log(f"  {'time (UTC)':19s} {'open':>12s} {'high':>12s} {'low':>12s} "
              f"{'close':>12s} {'vol':>8s} {'spr':>5s}")
        for r in got:
            t = datetime.fromtimestamp(int(r["time"]) - shift, tz=timezone.utc)
            log(f"  {t:%Y-%m-%d %H:%M:%S} {fmt_price(float(r['open']), digits):>12s} "
                  f"{fmt_price(float(r['high']), digits):>12s} "
                  f"{fmt_price(float(r['low']), digits):>12s} "
                  f"{fmt_price(float(r['close']), digits):>12s} "
                  f"{int(r['tick_volume']):>8d} {int(r['spread']):>5d}")
    return rc


def mode_verify(out_dir: Path, log=print) -> int:
    man_path = out_dir / "EXPORT_MANIFEST.json"
    if not man_path.exists():
        log(f"no EXPORT_MANIFEST.json in {out_dir}")
        return 2
    man = json.loads(man_path.read_text(encoding="utf-8"))
    log(f"verifying {out_dir}  (exported {man.get('generated')})")
    bad = 0
    for sym, e in sorted(man.get("symbols", {}).items()):
        for tf, f in sorted(e.get("files", {}).items()):
            if not f.get("written"):
                continue
            p = out_dir / f["file"]
            if not p.exists():
                log(f"  {sym:22s} {tf:3s} MISSING {p.name}")
                bad += 1
                continue
            ok_hash = sha256(p) == f.get("sha256")
            rows, first, last = csv_stats(p)
            ok_rows = rows == f.get("rows")
            ok_first = (first or "").replace(" ", "T") + "Z" == f.get("first", "")
            ok_last = (last or "").replace(" ", "T") + "Z" == f.get("last", "")
            if ok_hash and ok_rows and ok_first and ok_last:
                log(f"  {sym:22s} {tf:3s} ok  {human(rows)} rows  {first} .. {last}")
            else:
                bad += 1
                log(f"  {sym:22s} {tf:3s} CHANGED  hash {ok_hash} rows {ok_rows} "
                      f"first {ok_first} last {ok_last}")
    log("VERIFY " + ("CLEAN" if not bad else f"{bad} file(s) changed or missing"))
    return 0 if not bad else 1


def mode_specs(mt5, out_dir: Path, log=print) -> int:
    """Refresh spread and contract specs without re-downloading a bar."""
    man_path = out_dir / "EXPORT_MANIFEST.json"
    if not man_path.exists():
        log(f"no EXPORT_MANIFEST.json in {out_dir}")
        return 2
    man = json.loads(man_path.read_text(encoding="utf-8"))
    changed = []
    for sym, e in man.get("symbols", {}).items():
        info = mt5.symbol_info(e.get("broker_name") or sym)
        if info is None:
            log(f"  {sym:22s} no longer in the terminal")
            continue
        was = e.get("spread_price")
        fresh = spec_entry(info)
        fresh["files"] = e.get("files", {})
        man["symbols"][sym] = fresh
        if fresh["spread_price"] != was:
            changed.append((sym, was, fresh["spread_price"]))
    man["specs_refreshed"] = iso(datetime.now(timezone.utc).timestamp())
    man_path.write_text(json.dumps(man, indent=1), encoding="utf-8")
    for sym, was, now in changed:
        log(f"  {sym:22s} spread {was} -> {now}")
    log(f"refreshed {len(man.get('symbols', {}))} symbol(s), {len(changed)} spread change(s)")
    return 0


def smoke() -> int:
    """Prove the built binary can import what the terminal needs.

    The exe once shipped with numpy's compiled core missing, so it opened, looked right and then
    said "MetaTrader5 unavailable (numpy._core.multiarray failed to import)". Nothing in the unit
    tests could see that: the failure only exists in a frozen bundle. This runs in the frozen
    binary, so a build that cannot import its own dependencies fails its own check.
    """
    ok = True
    try:
        import numpy
        import numpy._core.multiarray  # noqa: F401   the exact module that went missing
        print(f"numpy            {numpy.__version__}")
        print(f"numpy core       sum {int(numpy.arange(5).sum())}")
    except Exception as exc:
        print(f"numpy FAILED     {type(exc).__name__}: {exc}")
        ok = False
    try:
        import MetaTrader5 as mt5  # noqa: N813
        print(f"MetaTrader5      {getattr(mt5, '__version__', 'unknown')}")
        started = bool(mt5.initialize())
        print(f"initialize       {started}" + ("" if started else " (no terminal, expected on a runner)"))
        if started:
            mt5.shutdown()
    except Exception as exc:
        print(f"MetaTrader5 FAILED  {type(exc).__name__}: {exc}")
        ok = False
    print("SMOKE " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def selftest() -> int:
    """The parts that need no terminal. Run this before trusting the tool on a box."""
    import tempfile

    fails = []

    def check(name, cond, detail=""):
        print(f"  {'ok  ' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
        if not cond:
            fails.append(name)

    print("selftest: pure parts")
    check("parse_picks list", parse_picks("1,3", 5) == [1, 3])
    check("parse_picks range", parse_picks("2-4", 5) == [2, 3, 4])
    check("parse_picks clamp", parse_picks("0,6,9", 5) == [])
    check("parse_picks all", parse_picks("all", 3) == [1, 2, 3])
    check("parse_picks empty", parse_picks("", 5) == [])
    check("parse_period 5y", parse_period_key("5Y") == 1825)
    check("parse_period bad", parse_period_key("nope") is None)

    cat = [{"name": "1HZ75V", "desc": "Volatility 75 (1s) Index", "path": "Synthetics/V", "group": "Synthetics"},
           {"name": "stpRNG", "desc": "Step Index 100", "path": "Synthetics/S", "group": "Synthetics"},
           {"name": "cryBTCUSD", "desc": "BTC/USD", "path": "Crypto/BTC", "group": "Crypto"},
           {"name": "XAUUSD", "desc": "Gold vs US Dollar", "path": "Forex/Metals", "group": "Forex"}]
    check("match exact code", [r["name"] for r in match_groups(cat, ["1HZ75V"])] == ["1HZ75V"])
    check("match preset volatility", [r["name"] for r in match_groups(cat, ["volatility"])] == ["1HZ75V"])
    check("match preset step", [r["name"] for r in match_groups(cat, ["step"])] == ["stpRNG"])
    check("match preset crypto", [r["name"] for r in match_groups(cat, ["crypto"])] == ["cryBTCUSD"])
    check("match dedupe", len(match_groups(cat, ["metals", "XAUUSD"])) == 1)

    step = 300
    # a realistic epoch: Windows cannot represent a pre-1970 timestamp, and the test must not
    # depend on the platform's epoch support to pass
    base = 1_600_000_000
    good = np.zeros(100, dtype=BAR_DTYPE)
    good["time"] = base + np.arange(100) * step
    good["open"] = 1.0
    good["high"] = 1.2
    good["low"] = 0.9
    good["close"] = 1.1
    good["tick_volume"] = 5
    good["spread"] = 2
    v = validate(good, "M5", always_on=True)
    check("validate good series", v["ok"], f"density {v['density']}")
    holed = np.concatenate([good[:50], good[60:]])        # a 10-bar hole on a 24/7 venue
    v = validate(holed, "M5", always_on=True)
    check("validate refuses a hole on 24/7", not v["ok"], f"density {v['density']}")
    v = validate(holed, "M5", always_on=False)
    check("validate allows a hole with sessions", v["ok"])
    check("validate empty", not validate(empty_bars(), "M5", True)["ok"])
    v = validate(good, "M5", always_on=True, expected=100)
    check("coverage is 1 when the window is fully served",
          v["coverage"] == 1.0 and v["truncated"] is False, str(v["coverage"]))
    v = validate(good[:50], "M5", always_on=True, expected=100)
    check("coverage catches a clipped series",
          v["coverage"] == 0.5 and v["truncated"] is True, str(v["coverage"]))

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "X_M5.csv"
        write_csv(p, good, shift=7200, digits=2)
        rows, first, last = csv_stats(p)
        check("csv rows", rows == 100, str(rows))
        want_first = datetime.fromtimestamp(base - 7200, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        check("csv shift applied", first == want_first, f"{first}")
        check("csv digits", open(p).readline().count(",") == 6)
        check("csv hash stable", len(sha256(p)) == 64)
        gz = Path(td) / "X_M5.csv.gz"
        write_csv(gz, good, shift=0, digits=2, gz=True)
        check("gzip rows", csv_stats(gz)[0] == 100)
        write_csv(p, good[:5], shift=7200, digits=2, append=True)
        check("append adds rows", csv_stats(p)[0] == 105, str(csv_stats(p)[0]))

    class FakeInfo:
        name = "1HZ75V"
        description = "Volatility 75 (1s) Index"
        path = "Synthetics/Volatility"
        digits = 2
        point = 0.01
        spread = 7
        trade_contract_size = 1.0
        trade_tick_size = 0.01
        trade_tick_value = 0.01
        volume_min = 0.2
        volume_max = 50.0
        volume_step = 0.2
        trade_stops_level = 0
        filling_mode = 1
        trade_mode = 4
        currency_profit = "USD"

    e = spec_entry(FakeInfo())
    check("spread_price = points * point", abs(e["spread_price"] - 0.07) < 1e-12, str(e["spread_price"]))
    check("always_on from the folder", e["always_on"] is True)

    with tempfile.TemporaryDirectory() as td:
        envp = Path(td) / ".env"
        envp.write_text("MT5_LOGIN=12345678\n# comment\nMT5_SERVER=\"Deriv-Demo\"\nBADLINE\n",
                        encoding="utf-8")
        for k in ("MT5_LOGIN", "MT5_SERVER"):
            os.environ.pop(k, None)
        got = load_env(str(envp))
        check("env loaded", got == str(envp) and os.environ.get("MT5_LOGIN") == "12345678")
        check("env strips quotes", os.environ.get("MT5_SERVER") == "Deriv-Demo")
        os.environ["MT5_LOGIN"] = "override"
        load_env(str(envp))
        check("env does not override the shell", os.environ["MT5_LOGIN"] == "override")
        for k in ("MT5_LOGIN", "MT5_SERVER"):
            os.environ.pop(k, None)

    print(f"SELFTEST {'PASS' if not fails else 'FAIL: ' + ', '.join(fails)}")
    return 0 if not fails else 1


# ------------------------------------------------------------------ main

# ------------------------------------------------------------------ the API both front ends use

@dataclass
class Request:
    """Everything an export needs. Built by the command line, or by the GUI's widgets."""
    symbols: list[str]
    frames: list[str]
    start: datetime | None          # None with update=True: decided per symbol from the manifest
    end: datetime
    out_dir: Path
    gzip: bool = False
    force: bool = False
    update: bool = False
    dry_run: bool = False
    shift: int | None = None        # None measures the clock; an int declares it
    no_shift: bool = False
    label: str = ""
    quiet: bool = False


def connect(env_path: str | None = None) -> tuple[object | None, dict]:
    """Load the .env, import MetaTrader5, attach to the terminal. Returns (module, summary)."""
    envfile = load_env(env_path)
    try:
        import MetaTrader5 as mt5  # noqa: N813
    except Exception as exc:
        return None, {"ok": False, "env": envfile,
                      "reason": f"MetaTrader5 unavailable ({exc}). Windows only."}
    # Attach to the running terminal first, with no credentials. A terminal that is already logged
    # in does not need them, and an account using OTP or a certificate answers -7
    # ("Unsupported authorization mode") when they are supplied anyway, which is what happened on
    # every start on the Deriv box. Credentials are only used when the bare attach fails.
    path = os.getenv("MT5_TERMINAL_PATH")
    attached = mt5.initialize(path=path) if path else mt5.initialize()
    if attached:
        ai, ti = mt5.account_info(), mt5.terminal_info()
        return mt5, {"ok": True, "env": envfile, "account": ai, "terminal": ti,
                     "is_demo": (ai.trade_mode == 0) if ai else None}
    first_error = mt5.last_error()
    kw = {}
    if os.getenv("MT5_LOGIN"):
        kw = {"login": int(os.environ["MT5_LOGIN"]),
              "password": os.getenv("MT5_PASSWORD", ""),
              "server": os.getenv("MT5_SERVER", "")}
    if path:
        kw["path"] = path
    if not mt5.initialize(**kw):
        return None, {"ok": False, "env": envfile,
                      "reason": f"initialize failed: {mt5.last_error()} (bare attach said "
                                f"{first_error})"}
    ai, ti = mt5.account_info(), mt5.terminal_info()
    return mt5, {"ok": True, "env": envfile, "account": ai, "terminal": ti,
                 "is_demo": (ai.trade_mode == 0) if ai else None}


def detect_terminal() -> list[str]:
    """Terminal executables this machine carries. Empty off Windows, which is not an error."""
    import glob
    found: list[str] = []
    env = os.getenv("MT5_TERMINAL_PATH")
    if env and Path(env).exists():
        found.append(env)
    roots = [os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
             os.environ.get("LOCALAPPDATA", "") and
             os.path.join(os.environ["LOCALAPPDATA"], "Programs")]
    for root in roots:
        if not root:
            continue
        for pat in ("*/terminal64.exe", "*/terminal.exe"):
            found += sorted(glob.glob(os.path.join(root, pat)))
    return list(dict.fromkeys(found))


def estimate_rows(frames: list[str], start: datetime | None, end: datetime,
                  n_symbols: int) -> int:
    if not start or not frames:
        return 0
    minutes = max(0.0, (end - start).total_seconds() / 60.0)
    return int(sum(minutes / TF_MIN[tf] for tf in frames) * n_symbols)


def export(mt5, req: Request, log=print, progress=None, stop=None) -> dict:
    """Run one export. This is the only implementation; the CLI and the GUI both call it.

    `log(text)` receives human lines, `progress(done, total, text)` receives coarse progress,
    `stop()` returns True to cancel between chunks.
    """
    now = datetime.now(timezone.utc)
    end = now if req.update else min(req.end, now)

    resolved, missing = [], []
    for code in req.symbols:
        info, cands = resolve(mt5, code)
        if info is None:
            missing.append((code, cands))
            continue
        mt5.symbol_select(info.name, True)
        resolved.append(info)
    if missing:
        log("unresolved: " + ", ".join(f"{c} ({'no match' if not cd else 'try ' + ', '.join(cd[:4])})"
                                       for c, cd in missing))
    if not resolved:
        return {"ok": False, "reason": "no symbol resolved", "missing": missing}

    if req.no_shift:
        shift, note = 0, "raw server time"
    elif req.shift is not None:
        shift, note = int(req.shift), f"declared offset {int(req.shift)}s"
    else:
        shift, note = measure_clock(mt5, [i.name for i in resolved])
    log(f"clock: {note} (bar_time_utc = bar_time_server - {shift}s)")

    prev_man = {}
    if req.update:
        mp = req.out_dir / "EXPORT_MANIFEST.json"
        if not mp.exists():
            return {"ok": False, "reason": f"--update needs a manifest in {req.out_dir}"}
        prev_man = json.loads(mp.read_text(encoding="utf-8"))
        log(f"updating the export of {prev_man.get('generated')}")

    ai = mt5.account_info()
    ti = mt5.terminal_info()
    manifest = {
        "schema": SCHEMA,
        "tool": f"quarry {__version__}",
        "generated": iso(now.timestamp()),
        "platform": {"system": platform.system(), "python": platform.python_version()},
        "terminal": {"company": getattr(ti, "company", None), "name": getattr(ti, "name", None),
                     "build": getattr(ti, "build", None), "path": getattr(ti, "path", None)},
        "account": ({"login_masked": str(ai.login)[:2] + "****" + str(ai.login)[-2:],
                     "server": ai.server, "company": ai.company, "currency": ai.currency,
                     "leverage": ai.leverage, "is_demo": ai.trade_mode == 0} if ai else None),
        "clock": {"offset_s": shift, "note": note,
                  "rule": "bar_time_utc = bar_time_server - offset_s"},
        "period": {"from": f"{req.start:%Y-%m-%d}" if req.start else None,
                   "to": f"{end:%Y-%m-%d}", "label": req.label},
        "frames": req.frames,
        "gzip": bool(req.gzip),
        "symbols": {},
        "unresolved": [{"code": c, "candidates": cd} for c, cd in missing],
    }
    if prev_man:
        for k in ("terminal", "account", "period", "frames", "gzip"):
            if k in prev_man:
                manifest[k] = prev_man[k]
        manifest["period"] = {"from": prev_man.get("period", {}).get("from"),
                              "to": f"{end:%Y-%m-%d}",
                              "label": f"{prev_man.get('period', {}).get('label')} + update"}

    total = max(1, len(resolved) * len(req.frames))
    done = 0
    total_rows = 0
    refused: list[str] = []
    skipped: list[str] = []

    for info in resolved:
        entry = spec_entry(info)
        trunc: list[tuple] = []
        rows = None                     # a symbol whose frames are all skipped never fetches
        old = prev_man.get("symbols", {}).get(info.name, {})
        if old:
            entry["files"] = dict(old.get("files", {}))
        for tf in req.frames:
            if stop and stop():
                return {"ok": False, "reason": "cancelled", "manifest": manifest,
                        "rows": total_rows}
            tfattr = getattr(mt5, TF[tf])
            sym_start = req.start
            append = False
            dest = file_path(req.out_dir, info.name, tf, req.gzip or old.get("gzip", False))

            if req.update:
                prev = old.get("files", {}).get(tf, {})
                if not prev.get("written") or not prev.get("last"):
                    done += 1
                    continue
                dest = req.out_dir / prev["file"]
                sym_start = (datetime.fromisoformat(prev["last"].replace("Z", "+00:00"))
                             + timedelta(minutes=TF_MIN[tf]))
                append = True
                if sym_start >= end:
                    log(f"  {info.name:22s} {tf:3s} already current at {prev['last']}")
                    done += 1
                    continue
            elif sym_start is not None:
                sym_start = earliest(mt5, info, tfattr, sym_start, end)

            if dest.exists() and not append and not req.force and not req.dry_run:
                log(f"  {info.name:22s} {tf:3s} exists, skipped")
                skipped.append(f"{info.name} {tf}")
                entry["files"][tf] = {"written": False, "skipped": "exists"}
                done += 1
                if progress:
                    progress(done, total, f"{info.name} {tf}")
                continue

            # measure against the window that was asked for, not the one `earliest` narrowed it
            # to: a terminal whose history stops early is exactly what this number is for
            asked = req.start
            base = asked if (asked and not req.update) else sym_start
            expected = (int((end - base).total_seconds() / (TF_MIN[tf] * 60))
                        if base else None)
            rows, problems = fetch(mt5, info, tf, sym_start, end, shift, quiet=True)
            v = validate(rows, tf, entry["always_on"], expected)
            pct = f"  [{v['coverage'] * 100:.0f}%]" if v.get("truncated") else ""
            log(f"  {info.name:22s} {tf:3s} n={human(len(rows)):>10s} "
                f"span={v.get('span_h', 0):9.1f}h density={v.get('density', 0):.4f} "
                f"gaps={v.get('gaps_over_step', 0):5d} maxgap={v.get('largest_gap_h', 0):7.1f}h"
                f"  {'ok' if v.get('ok') else 'REFUSED'}{pct}")
            if problems:
                log(f"      {len(problems)} chunk error(s), first: {problems[0][:70]}")
            if v.get("truncated"):
                trunc.append((tf, v["coverage"], v["span_h"] / 24.0,
                              (iso(int(rows[0]["time"]) - shift) or "")[:10],
                              (end - base).days if base else 0))

            if not v.get("ok"):
                refused.append(f"{info.name} {tf}: {v.get('why') or 'density ' + str(v.get('density'))}")
                entry["files"][tf] = {"written": False, "validation": v,
                                      "chunk_errors": problems[:5]}
            elif req.dry_run:
                entry["files"][tf] = {"written": False, "dry_run": True, "rows": len(rows),
                                      "first": iso(rows[0]["time"] - shift),
                                      "last": iso(rows[-1]["time"] - shift), "validation": v}
            else:
                write_csv(dest, rows, shift, entry["digits"], gz=req.gzip, append=append)
                n_rows, first, last = csv_stats(dest)
                total_rows += len(rows)
                entry["files"][tf] = {
                    "written": True, "file": dest.name, "sha256": sha256(dest),
                    "rows": n_rows, "appended": len(rows) if append else None,
                    "first": (first or "").replace(" ", "T") + "Z",
                    "last": (last or "").replace(" ", "T") + "Z",
                    "validation": v,
                }
            done += 1
            if progress:
                progress(done, total, f"{info.name} {tf}")
        # One line per symbol, not one per frame. Nine identical warnings bury the signal, and the
        # two causes are different: an instrument listed late begins everywhere at once, while a
        # clipped terminal begins at a different place per frame.
        if trunc:
            firsts = {t[3] for t in trunc}
            worst = min(trunc, key=lambda x: x[1])
            if len(firsts) == 1:
                log(f"      covers {worst[1] * 100:.0f}% of the window and every frame begins "
                    f"{firsts.pop()}: the instrument's own history, not a clip")
            else:
                log(f"      SHORT: {worst[0]} is {worst[1] * 100:.0f}% of the window and the frames "
                    f"disagree on where history starts, so something is clipping. In the terminal, "
                    f"Tools > Options > Charts > Max bars in chart is the first thing to raise.")
        manifest["symbols"][info.name] = entry
        rows = None                     # free the frame before the next symbol allocates

    if req.dry_run:
        return {"ok": True, "dry_run": True, "manifest": manifest, "rows": 0,
                "refused": refused, "missing": missing, "skipped": skipped}

    req.out_dir.mkdir(parents=True, exist_ok=True)
    man_path = req.out_dir / "EXPORT_MANIFEST.json"
    man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (req.out_dir / "EXPORT_COMMAND.txt").write_text(
        f"quarry export --symbols {','.join(i.name for i in resolved)}"
        f" --tf {','.join(req.frames)}"
        + (f" --from {req.start:%Y-%m-%d}" if req.start else "")
        + f" --to {end:%Y-%m-%d} --out {req.out_dir}\n", encoding="utf-8")

    written = [s for s, e in manifest["symbols"].items()
               if any(f.get("written") for f in e["files"].values())]
    if not any(e["spread_price"] for e in manifest["symbols"].values()):
        log("WARNING: every spread_price is 0. The venue is probably closed.")
    return {"ok": True, "manifest": manifest, "path": str(man_path), "rows": total_rows,
            "written": written, "refused": refused, "missing": missing,
            "skipped": skipped, "shift": shift, "note": note, "end": end}


