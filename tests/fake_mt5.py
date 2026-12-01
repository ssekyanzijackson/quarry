"""A fake MetaTrader5, so the exporter can be tested end to end without Windows or a terminal.

It emulates the parts the exporter actually touches, and it emulates the one thing that is easiest to
get wrong: **server time**. Every bar is stored in UTC and handed back with a +2h offset, exactly as
a broker on UTC+2 does, so a test can prove the tool subtracts the offset rather than assuming it.

Deterministic: each symbol's series comes from a seeded generator keyed by the symbol name, so two
runs produce identical bars and a test can assert an exact timestamp.

Limits, stated rather than hidden: M1 keeps 400 days and the other frames start in 2021-01-01. That
is enough to exercise a chunked fetch, an append, and a 90-day export, and it stays cheap.

    import sys, fake_mt5
    sys.modules["MetaTrader5"] = fake_mt5
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import numpy as np

SERVER_OFFSET_S = 7200          # the broker is on UTC+2, so server = utc + 7200
ORIGIN = datetime(2021, 1, 1, tzinfo=timezone.utc)
M1_DAYS = 400

# the real MetaTrader5 constants, so a mix-up is visible rather than silently working
TIMEFRAME_M1 = 1
TIMEFRAME_M5 = 5
TIMEFRAME_M15 = 15
TIMEFRAME_M30 = 30
TIMEFRAME_H1 = 16385
TIMEFRAME_H4 = 16388
TIMEFRAME_D1 = 16408
TIMEFRAME_W1 = 32769
TIMEFRAME_MN1 = 49153

_TF_MINUTES = {TIMEFRAME_M1: 1, TIMEFRAME_M5: 5, TIMEFRAME_M15: 15, TIMEFRAME_M30: 30,
               TIMEFRAME_H1: 60, TIMEFRAME_H4: 240, TIMEFRAME_D1: 1440,
               TIMEFRAME_W1: 10080, TIMEFRAME_MN1: 43200}

CATALOGUE = [
    # name, description, folder, digits, point, spread points, start price, vol
    ("1HZ10V", "Volatility 10 (1s) Index", "Synthetic/Volatility 1s", 2, 0.01, 6, 9000.0, 10),
    ("1HZ25V", "Volatility 25 (1s) Index", "Synthetic/Volatility 1s", 2, 0.01, 6, 4200.0, 25),
    ("1HZ50V", "Volatility 50 (1s) Index", "Synthetic/Volatility 1s", 2, 0.01, 6, 3100.0, 50),
    ("1HZ75V", "Volatility 75 (1s) Index", "Synthetic/Volatility 1s", 2, 0.01, 6, 2980.0, 75),
    ("1HZ100V", "Volatility 100 (1s) Index", "Synthetic/Volatility 1s", 2, 0.01, 6, 1400.0, 100),
    ("stpRNG", "Step Index 100", "Synthetic/Step", 1, 0.1, 12, 7300.0, 40),
    ("stpRNG2", "Step Index 200", "Synthetic/Step", 1, 0.1, 12, 4100.0, 40),
    ("JD10", "Jump 10 Index", "Synthetic/Jump", 2, 0.01, 5, 8100.0, 10),
    ("JD100", "Jump 100 Index", "Synthetic/Jump", 2, 0.01, 5, 30.0, 100),
    ("BOOM500", "Boom 500 Index", "Synthetic/Boom and Crash", 3, 0.001, 8, 5900.0, 60),
    ("CRASH500", "Crash 500 Index", "Synthetic/Boom and Crash", 3, 0.001, 8, 6100.0, 60),
    ("cryBTCUSD", "BTC/USD", "Crypto/BTC", 3, 0.001, 40, 60000.0, 30),
    ("cryETHUSD", "ETH/USD", "Crypto/ETH", 5, 0.00001, 30, 1700.0, 40),
    ("XAUUSD", "Gold vs US Dollar", "Forex/Metals", 2, 0.01, 25, 1830.0, 8),
    ("XAGUSD", "Silver vs US Dollar", "Forex/Metals", 3, 0.001, 20, 23.0, 12),
    ("USDJPY", "US Dollar vs Japanese Yen", "Forex/Majors", 3, 0.001, 12, 115.0, 4),
    ("EURUSD", "Euro vs US Dollar", "Forex/Majors", 5, 0.00001, 8, 1.10, 3),
    ("GBPUSD", "Pound vs US Dollar", "Forex/Majors", 5, 0.00001, 10, 1.27, 3),
    ("US30", "Wall Street 30", "Indices", 1, 0.1, 30, 34000.0, 9),
    ("US100", "US Tech 100", "Indices", 1, 0.1, 20, 15000.0, 11),
    ("US500", "US 500", "Indices", 2, 0.01, 15, 4400.0, 7),
]

_series: dict[tuple[str, int], np.ndarray] = {}
_info: dict[str, "Sym"] = {}


class Sym:
    def __init__(self, row):
        (self.name, self.description, self.path, self.digits, self.point,
         spread, self._start, self._vol) = row
        self.spread = spread
        self.trade_contract_size = 100.0 if self.name == "XAUUSD" else 1.0
        self.trade_tick_size = self.point
        self.trade_tick_value = self.point * self.trade_contract_size
        self.volume_min = 0.01
        self.volume_max = 100.0
        self.volume_step = 0.01
        self.trade_stops_level = 0
        self.filling_mode = 1
        self.trade_mode = 4
        self.currency_profit = "USD"


for _row in CATALOGUE:
    _info[_row[0]] = Sym(_row)


class _Terminal:
    company = "Fake Deriv MT5"
    name = "FakeDeriv"
    build = 4560
    path = "C:/Program Files/Fake MT5/terminal64.exe"
    trade_allowed = True


class _Account:
    login = 12345678
    server = "Deriv-Demo"
    company = "Fake Deriv"
    currency = "USD"
    leverage = 1000
    balance = 100000.0
    equity = 100000.0
    margin = 0.0
    margin_free = 100000.0
    trade_mode = 0


class _Tick:
    def __init__(self, epoch: float, price: float):
        self.time = int(epoch)
        self.bid = float(price)
        self.ask = float(price)


_last_error: tuple = (0, "ok")


def _bounds(tf: int) -> tuple[int, int]:
    now = int(datetime.now(timezone.utc).timestamp())
    step = _TF_MINUTES[tf] * 60
    if tf == TIMEFRAME_M1:
        start = max(int((datetime.now(timezone.utc) - timedelta(days=M1_DAYS)).timestamp()),
                    int(ORIGIN.timestamp()))
    else:
        start = int(ORIGIN.timestamp())
    start -= start % step
    now -= now % step
    return start, now


def series(name: str, tf: int) -> np.ndarray:
    """A deterministic random walk for (symbol, frame), cached. Times are UTC epochs."""
    key = (name, tf)
    if key in _series:
        return _series[key]
    sym = _info[name]
    start, now = _bounds(tf)
    step_s = _TF_MINUTES[tf] * 60
    n = (now - start) // step_s + 1
    seed = int(hashlib.sha256(f"{name}:{tf}".encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    # a step scaled by the square root of the frame, so a 4-hour bar is bigger than a 1-minute one
    sigma = sym._start * (sym._vol / 10000.0) * np.sqrt(step_s / 60.0) * 0.6
    inc = rng.normal(0.0, sigma, n)
    close = sym._start + np.cumsum(inc)
    open_ = np.empty(n)
    open_[0] = sym._start
    open_[1:] = close[:-1]
    span = np.abs(rng.normal(0.0, sigma, n)) + sigma * 0.25
    high = np.maximum(open_, close) + span * 0.6
    low = np.minimum(open_, close) - span * 0.6
    low = np.minimum(low, np.minimum(open_, close))
    high = np.maximum(high, np.maximum(open_, close))
    arr = np.zeros(n, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
                             ("close", "f8"), ("tick_volume", "i8"), ("spread", "i8")])
    arr["time"] = start + np.arange(n) * step_s
    arr["open"], arr["high"], arr["low"], arr["close"] = open_, high, low, close
    arr["tick_volume"] = 100 + (np.arange(n) % 900)
    arr["spread"] = sym.spread
    _series[key] = arr
    return arr


def _as_server(arr: np.ndarray) -> np.ndarray:
    out = arr.copy()
    out["time"] = out["time"] + SERVER_OFFSET_S
    return out


def initialize(*_a, **_k) -> bool:
    return True


def shutdown() -> None:
    return None


def last_error() -> tuple:
    return _last_error


def terminal_info():
    return _Terminal()


def account_info():
    return _Account()


def symbols_get(*_a, **_k):
    return [_info[row[0]] for row in CATALOGUE]


def symbol_info(name: str):
    return _info.get(name)


def symbol_select(name: str, _enable: bool = True) -> bool:
    return name in _info


def symbol_info_tick(name: str):
    if name not in _info:
        return None
    arr = series(name, TIMEFRAME_M5)
    now = datetime.now(timezone.utc).timestamp()
    return _Tick(now + SERVER_OFFSET_S, float(arr["close"][-1]))


def _naive_epoch(dt) -> int:
    """MT5 reads a datetime as server time, so a naive value is utc + offset."""
    if dt is None:
        return 0
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.replace(tzinfo=None)
    return int(dt.timestamp()) - SERVER_OFFSET_S


def copy_rates_range(name: str, tf: int, date_from, date_to):
    if name not in _info or tf not in _TF_MINUTES:
        return None
    arr = series(name, tf)
    lo, hi = _naive_epoch(date_from), _naive_epoch(date_to)
    keep = (arr["time"] >= lo) & (arr["time"] <= hi)
    return _as_server(arr[keep])


def copy_rates_from_pos(name: str, tf: int, start: int = 0, count: int = 100):
    if name not in _info or tf not in _TF_MINUTES:
        return None
    arr = series(name, tf)
    end = len(arr) - int(start)
    if end <= 0:
        return _as_server(arr[:0])
    return _as_server(arr[max(0, end - int(count)):end])


def copy_rates_from(name: str, tf: int, date_from, count: int = 100):
    if name not in _info or tf not in _TF_MINUTES:
        return None
    arr = series(name, tf)
    lo = _naive_epoch(date_from)
    keep = arr["time"] >= lo
    return _as_server(arr[keep][:int(count)])
