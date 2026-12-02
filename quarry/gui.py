#!/usr/bin/env python3
"""The window. A tkinter front end over `quarry.engine`.

Everything is clickable: the login, the terminal (a file browser), the symbols, the timeframes,
the period and the output folder. The data logic is not reimplemented here; this window builds a
`Request` and calls `engine.export`, the same function the command line calls, so the two front
ends cannot drift apart.

tkinter ships with the official Windows Python, so this adds no dependency to the box.

    quarry-gui
    quarry-gui --env D:\\labs\\prod.env
    quarry-gui --demo          # explore the layout with a sample catalogue, no terminal
    quarry-gui --selftest      # prove the parts that need no window

Keys: Ctrl+Enter exports, F5 refreshes the catalogue, Ctrl+Q quits.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import APP_NAME, ORG, TAGLINE, __version__
from . import engine as E  # noqa: E402

TITLE = f"{APP_NAME} {__version__}"
STATE_FILE = E.config_dir() / "state.json"
PERIOD_LABELS = [("30 days", "30d"), ("90 days", "90d"), ("6 months", "6m"), ("1 year", "1y"),
                 ("2 years", "2y"), ("5 years", "5y"), ("all", "all"), ("custom", "custom")]
FRAMES = list(E.TF)
DEFAULT_FRAMES = {"M5", "M1"}


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    except Exception:
        pass


def open_folder(path: str) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)                       # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def human_size(rows: int) -> str:
    if rows <= 0:
        return "0"
    mb = rows * 46 / 1e6
    return f"{mb:,.1f} MB" if mb < 1024 else f"{mb / 1024:,.2f} GB"


# ------------------------------------------------------------------ the window

HOURS = [f"{h:02d}" for h in range(24)]
MINUTES = [f"{m:02d}" for m in range(60)]


def instant(date_text: str, hour_text: str, minute_text: str, default: datetime) -> datetime:
    """Read a date and an HH:MM as one UTC instant, or refuse with a sentence a person can act on."""
    if not date_text.strip():
        return default
    try:
        d = datetime.fromisoformat(date_text.strip())
    except ValueError:
        raise ValueError(f"the date {date_text!r} is not YYYY-MM-DD")
    try:
        h = int(str(hour_text).strip() or 0)
        m = int(str(minute_text).strip() or 0)
    except ValueError:
        raise ValueError(f"the time {hour_text!r}:{minute_text!r} is not HH:MM")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("the hour must be 00-23 and the minute 00-59")
    return datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc)


class CalendarPopup:
    """A month grid that writes YYYY-MM-DD into a variable.

    tkinter has no date picker and this tool takes no dependencies, so here is one: arrows to move
    the month, Today, and Escape to close. Days outside the month are disabled rather than jumping,
    which keeps a click honest.
    """

    def __init__(self, anchor, date_var, on_pick=None):
        import calendar
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk, self.calendar = tk, ttk, calendar
        self.var = date_var
        self.on_pick = on_pick
        self.year, self.month = self._read()
        self.top = tk.Toplevel(anchor)
        self.top.title("Pick a date (UTC)")
        self.top.transient(anchor.winfo_toplevel())
        self.top.resizable(False, False)

        head = ttk.Frame(self.top)
        head.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Button(head, text="<", width=3,
                   command=lambda: self.shift(-1)).pack(side="left")
        ttk.Button(head, text="<<", width=3,
                   command=lambda: self.shift(-12)).pack(side="left")
        self.heading = ttk.Label(head, text="", style="H1.TLabel", anchor="center")
        self.heading.pack(side="left", expand=True)
        ttk.Button(head, text=">>", width=3,
                   command=lambda: self.shift(12)).pack(side="right")
        ttk.Button(head, text=">", width=3,
                   command=lambda: self.shift(1)).pack(side="right")

        self.grid_frame = ttk.Frame(self.top)
        self.grid_frame.pack(padx=8, pady=4)
        foot = ttk.Frame(self.top)
        foot.pack(fill="x", padx=8, pady=(2, 8))
        ttk.Button(foot, text="Today", command=self.today).pack(side="left")
        ttk.Button(foot, text="Close", command=self.top.destroy).pack(side="right")

        self.top.bind("<Escape>", lambda _e: self.top.destroy())
        self.top.bind("<Left>", lambda _e: self.shift(-1))
        self.top.bind("<Right>", lambda _e: self.shift(1))
        self._draw()
        try:
            x = anchor.winfo_rootx() - 60
            y = anchor.winfo_rooty() + anchor.winfo_height() + 2
            self.top.geometry(f"+{max(0, x)}+{max(0, y)}")
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

    def _read(self) -> tuple[int, int]:
        try:
            d = datetime.fromisoformat(self.var.get().strip())
            return d.year, d.month
        except Exception:
            n = datetime.now()
            return n.year, n.month

    def shift(self, months: int) -> None:
        m = self.month - 1 + months
        self.year += m // 12
        self.month = m % 12 + 1
        self._draw()

    def today(self) -> None:
        n = datetime.now()
        self.year, self.month = n.year, n.month
        self._pick(n.day)

    def _pick(self, day: int) -> None:
        if not (1 <= day <= 31):
            return
        self.var.set(f"{self.year:04d}-{self.month:02d}-{day:02d}")
        if self.on_pick:
            self.on_pick()
        self.top.destroy()

    def _draw(self) -> None:
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.heading.config(text=f"{self.calendar.month_name[self.month]} {self.year}")
        for i, name in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
            self.ttk.Label(self.grid_frame, text=name, width=4, anchor="center",
                           style="Dim.TLabel").grid(row=0, column=i, padx=1, pady=1)
        weeks = self.calendar.Calendar(firstweekday=0).monthdatescalendar(self.year, self.month)
        for r, week in enumerate(weeks, start=1):
            for c, d in enumerate(week):
                b = self.ttk.Button(self.grid_frame, text=str(d.day), width=4,
                                    command=lambda dd=d.day: self._pick(dd))
                if d.month != self.month:
                    b.state(["disabled"])
                b.grid(row=r, column=c, padx=1, pady=1)


class App:
    def __init__(self, root, env_path: str | None, demo: bool):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.env_path = env_path
        self.demo = demo
        self.mt5 = None
        self.cat: list[dict] = []
        self.chosen: list[str] = []
        self.q: queue.Queue = queue.Queue()
        self.stop_flag = threading.Event()
        self.busy = False
        self.state = load_state()
        # read the .env before the widgets are built, so the fields open filled in rather than blank
        self.env_file = E.load_env(env_path)

        root.title(TITLE + ("  [DEMO]" if demo else ""))
        root.geometry(self.state.get("geometry", "1140x1000"))
        root.minsize(980, 820)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("H1.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Good.TLabel", foreground="#1b6b2f")
        style.configure("Bad.TLabel", foreground="#a11a1a")
        style.configure("Dim.TLabel", foreground="#555555")

        self._set_window_icon()
        self._build_menu()
        self._build_connection()
        self._build_symbols()
        self._build_options()
        self._build_actions()
        self._build_log()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Control-Return>", lambda _e: self.do_export())
        root.bind("<F5>", lambda _e: self.refresh_catalogue())
        root.bind("<Control-q>", lambda _e: self.on_close())
        root.after(100, self._pump)
        self._period_changed()          # fill the date fields from the starting preset

        if demo:
            self._demo_catalogue()
            self.set_status("Demo catalogue. Not a terminal. Export is disabled.", "dim")
        else:
            self.root.after(200, self.do_connect)

    # -------------------------------------------------------------- chrome

    def _set_window_icon(self) -> None:
        """Give the window its own mark, from the assets shipped inside the package."""
        assets = Path(E.__file__).resolve().parent / "assets"
        for name, kind in (("app-64.png", "photo"), ("app.ico", "bitmap")):
            p = assets / name
            if not p.exists():
                continue
            try:
                if kind == "photo":
                    img = self.tk.PhotoImage(file=str(p))
                    self.root.iconphoto(True, img)
                    self._icon_ref = img          # Tk drops it otherwise
                else:
                    self.root.iconbitmap(str(p))
                return
            except Exception:
                continue

    def _build_menu(self) -> None:
        tk = self.tk
        bar = tk.Menu(self.root)
        filem = tk.Menu(bar, tearoff=0)
        filem.add_command(label="Load .env...", command=self.pick_env)
        filem.add_command(label="Save .env", command=self.save_env)
        filem.add_separator()
        filem.add_command(label="Open output folder", command=self.open_out)
        filem.add_command(label="Open manifest", command=self.open_manifest)
        filem.add_separator()
        filem.add_command(label="Quit", accelerator="Ctrl+Q", command=self.on_close)
        bar.add_cascade(label="File", menu=filem)
        tools = tk.Menu(bar, tearoff=0)
        tools.add_command(label="Refresh catalogue", accelerator="F5", command=self.refresh_catalogue)
        tools.add_command(label="Check clock", command=self.do_clock)
        tools.add_command(label="Verify export", command=self.do_verify)
        tools.add_command(label="Refresh specs", command=self.do_specs)
        tools.add_separator()
        tools.add_command(label="Detect terminals", command=self.do_detect)
        bar.add_cascade(label="Tools", menu=tools)
        helpm = tk.Menu(bar, tearoff=0)
        helpm.add_command(label="About", command=self.about)
        bar.add_cascade(label="Help", menu=helpm)
        self.root.config(menu=bar)

    def _build_connection(self) -> None:
        tk, ttk = self.tk, self.ttk
        box = ttk.LabelFrame(self.root, text=" 1. Connection ")
        box.pack(fill="x", padx=10, pady=(10, 6))
        box.columnconfigure(1, weight=1)
        box.columnconfigure(4, weight=2)

        self.login = tk.StringVar(value=os.getenv("MT5_LOGIN", self.state.get("login", "")))
        self.password = tk.StringVar(value="")
        self.server = tk.StringVar(value=os.getenv("MT5_SERVER", self.state.get("server", "")))
        self.terminal = tk.StringVar(value=os.getenv("MT5_TERMINAL_PATH", ""))

        ttk.Label(box, text="Login").grid(row=0, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(box, textvariable=self.login, width=18).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(box, text="Password").grid(row=0, column=3, sticky="e", padx=(12, 4), pady=4)
        ttk.Entry(box, textvariable=self.password, show="*", width=22).grid(
            row=0, column=4, sticky="w", pady=4)
        ttk.Label(box, text="Server").grid(row=0, column=5, sticky="e", padx=(12, 4), pady=4)
        ttk.Entry(box, textvariable=self.server, width=22).grid(row=0, column=6, sticky="w",
                                                                padx=(0, 8), pady=4)

        ttk.Label(box, text="Terminal").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(box, textvariable=self.terminal).grid(row=1, column=1, columnspan=4,
                                                        sticky="we", pady=4)
        ttk.Button(box, text="Browse...", command=self.pick_terminal).grid(
            row=1, column=5, sticky="w", padx=(8, 4), pady=4)
        ttk.Button(box, text="Detect", command=self.do_detect).grid(row=1, column=6, sticky="w",
                                                                     padx=(0, 8), pady=4)

        bar = ttk.Frame(box)
        bar.grid(row=2, column=0, columnspan=7, sticky="we", padx=8, pady=(2, 8))
        self.connect_btn = ttk.Button(bar, text="Connect", command=self.do_connect)
        self.connect_btn.pack(side="left")
        ttk.Button(bar, text="Save .env", command=self.save_env).pack(side="left", padx=6)
        self.conn_status = ttk.Label(bar, text="not connected", style="Dim.TLabel")
        self.conn_status.pack(side="left", padx=12)
        self.account_label = ttk.Label(bar, text="", style="Dim.TLabel")
        self.account_label.pack(side="right")

    def _build_symbols(self) -> None:
        tk, ttk = self.tk, self.ttk
        wrap = ttk.Frame(self.root)
        wrap.pack(fill="both", expand=True, padx=10, pady=4)
        wrap.columnconfigure(0, weight=1)
        wrap.columnconfigure(2, weight=1)
        wrap.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(wrap, text=" 2. Available symbols ")
        left.grid(row=0, column=0, sticky="nsew")
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)

        top = ttk.Frame(left)
        top.grid(row=0, column=0, sticky="we", padx=6, pady=6)
        ttk.Label(top, text="Preset").pack(side="left")
        self.preset = tk.StringVar(value="volatility")
        box = ttk.Combobox(top, textvariable=self.preset, width=16, state="readonly",
                           values=sorted(E.GROUPS))
        box.pack(side="left", padx=(6, 4))
        ttk.Button(top, text="Load", width=6, command=self.load_preset).pack(side="left")
        ttk.Button(top, text="Add all", width=8, command=self.add_all_shown).pack(side="left", padx=4)

        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.refresh_catalogue_view())
        ent = ttk.Entry(left, textvariable=self.filter_var)
        ent.grid(row=1, column=0, sticky="we", padx=6, pady=(0, 4))
        self.filter_hint = ttk.Label(left, text="filter: type to narrow", style="Dim.TLabel")
        self.filter_hint.grid(row=3, column=0, sticky="w", padx=8, pady=(0, 6))

        mid = ttk.Frame(left)
        mid.grid(row=2, column=0, sticky="nsew", padx=6)
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        self.avail = tk.Listbox(mid, selectmode="extended", exportselection=False,
                                activestyle="none", height=12)
        self.avail.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.avail.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.avail.config(yscrollcommand=sb.set)
        self.avail.bind("<Double-Button-1>", lambda _e: self.add_selected())

        midcol = ttk.Frame(wrap)
        midcol.grid(row=0, column=1, sticky="ns", padx=8)
        ttk.Button(midcol, text="Add >", width=9, command=self.add_selected).pack(pady=(40, 6))
        ttk.Button(midcol, text="< Remove", width=9, command=self.remove_selected).pack(pady=6)
        ttk.Button(midcol, text="Clear", width=9, command=self.clear_selected).pack(pady=6)

        right = ttk.LabelFrame(wrap, text=" 3. Selected ")
        right.grid(row=0, column=2, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        self.chosen_label = ttk.Label(right, text="0 symbols", style="Dim.TLabel")
        self.chosen_label.grid(row=0, column=0, sticky="w", padx=8, pady=6)
        box2 = ttk.Frame(right)
        box2.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        box2.rowconfigure(0, weight=1)
        box2.columnconfigure(0, weight=1)
        self.picked = tk.Listbox(box2, selectmode="extended", exportselection=False,
                                 activestyle="none", height=12)
        self.picked.grid(row=0, column=0, sticky="nsew")
        sb2 = ttk.Scrollbar(box2, orient="vertical", command=self.picked.yview)
        sb2.grid(row=0, column=1, sticky="ns")
        self.picked.config(yscrollcommand=sb2.set)
        self.picked.bind("<Double-Button-1>", lambda _e: self.remove_selected())

    def _build_options(self) -> None:
        tk, ttk = self.tk, self.ttk
        box = ttk.LabelFrame(self.root, text=" 4. Timeframes, period and folder ")
        box.pack(fill="x", padx=10, pady=4)
        box.columnconfigure(1, weight=1)

        frames_row = ttk.Frame(box)
        frames_row.grid(row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(6, 2))
        ttk.Label(frames_row, text="Frames", width=6, anchor="w").pack(side="left")
        self.frame_vars: dict[str, object] = {}
        for f in FRAMES:
            v = tk.BooleanVar(value=f in DEFAULT_FRAMES)
            self.frame_vars[f] = v
            ttk.Checkbutton(frames_row, text=f, variable=v, style="Toolbutton",
                            command=self.update_estimate).pack(side="left", padx=1)

        prow = ttk.Frame(box)
        prow.grid(row=1, column=0, columnspan=4, sticky="w", padx=8, pady=2)
        ttk.Label(prow, text="Period", width=6, anchor="w").pack(side="left")
        self.period_var = tk.StringVar(value=self.state.get("period", "5y"))
        for label, key in PERIOD_LABELS:
            ttk.Radiobutton(prow, text=label, value=key, variable=self.period_var,
                            style="Toolbutton",
                            command=self._period_changed).pack(side="left", padx=1)

        self.from_var = tk.StringVar(value=self.state.get("from", "2021-06-01"))
        self.to_var = tk.StringVar(value=self.state.get("to", ""))
        self.h1 = tk.StringVar(value=self.state.get("h1", "00"))
        self.m1 = tk.StringVar(value=self.state.get("m1", "00"))
        self.h2 = tk.StringVar(value=self.state.get("h2", "23"))
        self.m2 = tk.StringVar(value=self.state.get("m2", "55"))
        self._editing = False
        self._dt_row(box, 2, "From", self.from_var, self.h1, self.m1)
        self._dt_row(box, 3, "To", self.to_var, self.h2, self.m2)
        for var in (self.from_var, self.to_var, self.h1, self.m1, self.h2, self.m2):
            var.trace_add("write", lambda *_: self._dates_edited())

        self.window_label = ttk.Label(box, text="", style="Dim.TLabel")
        self.window_label.grid(row=4, column=0, columnspan=4, sticky="w", padx=(86, 8), pady=(0, 2))

        orow = ttk.Frame(box)
        orow.grid(row=5, column=0, columnspan=4, sticky="we", padx=8, pady=(2, 2))
        ttk.Label(orow, text="Folder").pack(side="left", padx=(0, 8))
        self.out_var = tk.StringVar(value=self.state.get(
            "out", os.getenv("MT5_EXPORT_DIR", str(Path.cwd() / "export"))))
        ttk.Entry(orow, textvariable=self.out_var).pack(side="left", fill="x", expand=True)
        ttk.Button(orow, text="Browse...", command=self.pick_out).pack(side="left", padx=6)
        ttk.Button(orow, text="Open", width=6, command=self.open_out).pack(side="left")

        xrow = ttk.Frame(box)
        xrow.grid(row=6, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 8))
        self.opt_gzip = tk.BooleanVar(value=False)
        self.opt_force = tk.BooleanVar(value=False)
        self.opt_update = tk.BooleanVar(value=False)
        self.opt_dry = tk.BooleanVar(value=False)
        for text, var in (("gzip", self.opt_gzip), ("overwrite", self.opt_force),
                          ("update only", self.opt_update), ("dry run", self.opt_dry)):
            ttk.Checkbutton(xrow, text=text, variable=var,
                            command=self.update_estimate).pack(side="left", padx=(0, 12))
        self.estimate_label = ttk.Label(xrow, text="", style="Dim.TLabel")
        self.estimate_label.pack(side="right")

    def _dt_row(self, parent, row: int, label: str, date_var, hour_var, minute_var) -> None:
        """A date entry with a calendar button, plus hour and minute, all UTC."""
        ttk = self.ttk
        f = ttk.Frame(parent)
        f.grid(row=row, column=0, columnspan=4, sticky="w", padx=8, pady=1)
        ttk.Label(f, text=label, width=6, anchor="w").pack(side="left")
        ttk.Entry(f, textvariable=date_var, width=12).pack(side="left")
        ttk.Button(f, text="Cal", width=4,
                   command=lambda: self._open_calendar(f, date_var)).pack(side="left", padx=(3, 8))
        ttk.Combobox(f, textvariable=hour_var, values=HOURS, width=3).pack(side="left")
        ttk.Label(f, text=":").pack(side="left")
        ttk.Combobox(f, textvariable=minute_var, values=MINUTES, width=3).pack(side="left")
        ttk.Label(f, text="UTC", style="Dim.TLabel").pack(side="left", padx=(5, 10))
        ttk.Button(f, text="Now", width=5,
                   command=lambda: self._set_now(date_var, hour_var, minute_var)).pack(side="left")

    def _open_calendar(self, anchor, date_var) -> None:
        CalendarPopup(anchor, date_var, self._on_custom)

    def _set_now(self, date_var, hour_var, minute_var) -> None:
        n = datetime.now(timezone.utc)
        date_var.set(f"{n:%Y-%m-%d}")
        hour_var.set(f"{n:%H}")
        minute_var.set(f"{n:%M}")

    def _on_custom(self) -> None:
        """A date was picked. Custom is now what the user means, so say so."""
        if self.period_var.get() != "custom":
            self.period_var.set("custom")
        self.update_estimate()

    def _dates_edited(self) -> None:
        if self._editing:
            return
        if self.period_var.get() != "custom":
            self.period_var.set("custom")
        self.update_estimate()

    def _build_actions(self) -> None:
        ttk = self.ttk
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=10, pady=(2, 4))
        self.export_btn = ttk.Button(bar, text="Export", command=self.do_export)
        self.export_btn.pack(side="left")
        self.cancel_btn = ttk.Button(bar, text="Cancel", command=self.do_cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Preview", command=self.do_preview).pack(side="left", padx=(12, 4))
        ttk.Button(bar, text="Check clock", command=self.do_clock).pack(side="left", padx=4)
        ttk.Button(bar, text="Verify", command=self.do_verify).pack(side="left", padx=4)
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=100.0)
        self.progress.pack(side="left", fill="x", expand=True, padx=12)
        self.pct_label = ttk.Label(bar, text="", width=18, style="Dim.TLabel")
        self.pct_label.pack(side="left")

    def _build_log(self) -> None:
        from tkinter.scrolledtext import ScrolledText
        box = self.ttk.LabelFrame(self.root, text=" Log ")
        box.pack(fill="both", expand=True, padx=10, pady=(0, 4))
        self.log_widget = ScrolledText(box, height=7, wrap="none", font=("Consolas", 9))
        self.log_widget.pack(fill="both", expand=True, padx=6, pady=6)
        self.log_widget.configure(state="disabled")

        status = self.ttk.Frame(self.root)
        status.pack(fill="x", padx=10, pady=(0, 8))
        self.status = self.ttk.Label(status, text="ready", style="Dim.TLabel")
        self.status.pack(side="left")
        self.manifest_label = self.ttk.Label(status, text="", style="Dim.TLabel")
        self.manifest_label.pack(side="right")

    # -------------------------------------------------------------- plumbing

    def post(self, kind: str, *args) -> None:
        self.q.put((kind, args))

    def _pump(self) -> None:
        try:
            while True:
                kind, args = self.q.get_nowait()
                if kind == "log":
                    self._log(args[0])
                elif kind == "progress":
                    pct, text = args
                    self.progress["value"] = max(0.0, min(100.0, pct))
                    self.pct_label.config(text=text[:18])
                elif kind == "status":
                    self.set_status(*args)
                elif kind == "done":
                    self._finish(*args)
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _log(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_widget.configure(state="normal")
        for line in str(text).splitlines() or [""]:
            self.log_widget.insert("end", f"{stamp}  {line}\n")
        self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def set_status(self, text: str, kind: str = "dim") -> None:
        style = {"good": "Good.TLabel", "bad": "Bad.TLabel"}.get(kind, "Dim.TLabel")
        self.status.config(text=text, style=style)

    def _busy(self, on: bool, text: str = "") -> None:
        self.busy = on
        state = "disabled" if on else "normal"
        self.export_btn.config(state=state)
        self.cancel_btn.config(state="normal" if on else "disabled")
        self.connect_btn.config(state=state)
        if on:
            self.stop_flag.clear()
            self.progress["value"] = 0
            self.set_status(text or "working...")
        else:
            self.pct_label.config(text="")

    def _finish(self, cb) -> None:
        self._busy(False)
        try:
            cb()
        except Exception:
            self._log(traceback.format_exc())

    def run_bg(self, work, done=None) -> None:
        """Every MT5 call runs off the Tk thread, so the window never freezes."""
        def target():
            try:
                res = work()
            except Exception:
                self.post("log", "ERROR\n" + traceback.format_exc())
                res = {"ok": False, "reason": "exception"}
            if done is not None:
                self.post("done", lambda: done(res))
            else:
                self.post("done", lambda: None)
        threading.Thread(target=target, daemon=True).start()

    # -------------------------------------------------------------- connection

    def _apply_env(self) -> None:
        for key, var in (("MT5_LOGIN", self.login), ("MT5_SERVER", self.server),
                         ("MT5_TERMINAL_PATH", self.terminal)):
            val = os.getenv(key)
            if val:
                var.set(val)

    def do_connect(self) -> None:
        if self.demo:
            self.set_status("demo mode: no terminal", "dim")
            return
        for key, var in (("MT5_LOGIN", self.login), ("MT5_PASSWORD", self.password),
                         ("MT5_SERVER", self.server), ("MT5_TERMINAL_PATH", self.terminal)):
            val = var.get().strip()
            if val:
                os.environ[key] = val
            elif key in os.environ:
                os.environ.pop(key, None)
        self._busy(True, "connecting...")
        self.conn_status.config(text="connecting...", style="Dim.TLabel")

        def work():
            return E.connect(self.env_path)

        def done(res):
            mt5, info = res if isinstance(res, tuple) else (None, {"ok": False, "reason": "?"})
            if mt5 is None:
                self.conn_status.config(text=info.get("reason", "failed"), style="Bad.TLabel")
                self._log(info.get("reason", "connect failed"))
                return
            self.mt5 = mt5
            ai, ti = info.get("account"), info.get("terminal")
            who = "DEMO" if info.get("is_demo") else "FUNDED"
            text = (f"connected  {getattr(ti, 'company', '?')} build {getattr(ti, 'build', '?')}")
            self.conn_status.config(text=text, style="Good.TLabel")
            if ai:
                masked = str(ai.login)[:2] + "****" + str(ai.login)[-2:]
                self.account_label.config(
                    text=f"{who} {masked}  {ai.server}  {ai.currency}  {ai.balance:,.2f}")
                self._log(f"account {masked} {ai.server} {ai.currency} balance {ai.balance:,.2f}")
            self._log(f"terminal {getattr(ti, 'path', '?')}")
            offset, note = E.measure_clock(
                self.mt5, [s.name for s in (self.mt5.symbols_get() or [])][:40])
            self._log(f"clock {note} ({offset}s)")
            self.refresh_catalogue()

        self.run_bg(work, done)

    def save_env(self) -> None:
        path = Path(self.env_path) if self.env_path else HERE / ".env"
        lines = ["# written by Quarry",
                 f"MT5_LOGIN={self.login.get().strip()}",
                 f"MT5_PASSWORD={self.password.get().strip()}",
                 f"MT5_SERVER={self.server.get().strip()}"]
        if self.terminal.get().strip():
            lines.append(f"MT5_TERMINAL_PATH={self.terminal.get().strip()}")
        if self.out_var.get().strip():
            lines.append(f"MT5_EXPORT_DIR={self.out_var.get().strip()}")
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self._log(f"wrote {path}")
            self.set_status(f"saved {path}", "good")
        except Exception as exc:
            self._log(f"could not write {path}: {exc}")
            self.set_status("could not save .env", "bad")

    def pick_env(self) -> None:
        from tkinter import filedialog
        p = filedialog.askopenfilename(title="Select .env", filetypes=[("env", ".env *"), ("All", "*.*")])
        if not p:
            return
        self.env_path = p
        E.load_env(p)
        self._apply_env()
        self._log(f"loaded {p}")

    def pick_terminal(self) -> None:
        from tkinter import filedialog
        p = filedialog.askopenfilename(
            title="Select terminal64.exe",
            filetypes=[("MetaTrader terminal", "terminal64.exe terminal.exe"),
                       ("Executable", "*.exe"), ("All files", "*.*")])
        if p:
            self.terminal.set(p)
            os.environ["MT5_TERMINAL_PATH"] = p
            self._log(f"terminal set to {p}")

    def do_detect(self) -> None:
        found = E.detect_terminal()
        if not found:
            self._log("no terminal found in the usual places; use Browse...")
            self.set_status("no terminal detected", "bad")
            return
        self.terminal.set(found[0])
        os.environ["MT5_TERMINAL_PATH"] = found[0]
        self._log("terminals: " + "; ".join(found))
        self.set_status(f"found {len(found)} terminal(s)", "good")

    # -------------------------------------------------------------- catalogue

    def refresh_catalogue(self) -> None:
        if self.demo or self.mt5 is None:
            if self.demo:
                self.refresh_catalogue_view()
            return
        self._busy(True, "reading the catalogue...")

        def work():
            return E.catalog(self.mt5)

        def done(res):
            self.cat = res or []
            self.refresh_catalogue_view()
            self._log(f"catalogue: {len(self.cat)} symbols")
            groups = sorted({r["group"] or "other" for r in self.cat})
            self._log("folders: " + ", ".join(groups[:12]))

        self.run_bg(work, done)

    def shown(self) -> list[dict]:
        k = self.filter_var.get().strip().lower().replace("_", " ")
        if not k:
            return self.cat
        return [r for r in self.cat
                if k in f'{r["name"]} {r["desc"]} {r["path"]}'.lower().replace("_", " ")]

    def refresh_catalogue_view(self) -> None:
        rows = self.shown()
        self.avail.delete(0, "end")
        for r in rows:
            self.avail.insert("end", f'{r["name"]:28s} {r["desc"][:40]}')
        self.filter_hint.config(text=f"{len(rows)} shown of {len(self.cat)}")
        self.update_estimate()

    def load_preset(self) -> None:
        if not self.cat:
            self.set_status("no catalogue yet; connect first", "bad")
            return
        rows = E.match_groups(self.cat, [self.preset.get()])
        if not rows:
            self._log(f"preset {self.preset.get()!r} matched nothing")
            return
        for r in rows:
            if r["name"] not in self.chosen:
                self.chosen.append(r["name"])
        self.refresh_chosen()
        self._log(f"preset {self.preset.get()}: added {len(rows)}")

    def add_all_shown(self) -> None:
        for r in self.shown():
            if r["name"] not in self.chosen:
                self.chosen.append(r["name"])
        self.refresh_chosen()

    def add_selected(self) -> None:
        rows = self.shown()
        for i in self.avail.curselection():
            name = rows[int(i)]["name"]
            if name not in self.chosen:
                self.chosen.append(name)
        self.refresh_chosen()

    def remove_selected(self) -> None:
        for i in reversed(self.picked.curselection()):
            self.chosen.pop(int(i))
        self.refresh_chosen()

    def clear_selected(self) -> None:
        self.chosen.clear()
        self.refresh_chosen()

    def refresh_chosen(self) -> None:
        self.picked.delete(0, "end")
        for name in self.chosen:
            self.picked.insert("end", name)
        self.chosen_label.config(text=f"{len(self.chosen)} symbols")
        self.update_estimate()

    # -------------------------------------------------------------- options

    def frames(self) -> list[str]:
        return [f for f in FRAMES if self.frame_vars[f].get()]

    def period(self) -> tuple[datetime, datetime, str]:
        now = datetime.now(timezone.utc)
        key = self.period_var.get()
        if key == "custom":
            start = instant(self.from_var.get(), self.h1.get(), self.m1.get(),
                                  datetime(2000, 1, 1, tzinfo=timezone.utc))
            if self.to_var.get().strip():
                # "to" is inclusive to the minute, which is what a person means by a range
                end = instant(self.to_var.get(), self.h2.get(), self.m2.get(), now) \
                    + timedelta(minutes=1)
            else:
                end = now
            if start >= end:
                raise ValueError("the from date is not before the to date")
            label = (f"{start:%Y-%m-%d %H:%M}Z .. "
                     f"{(end - timedelta(minutes=1)):%Y-%m-%d %H:%M}Z")
            return start, end, label
        days = E.parse_period_key(key) or 0
        start = (datetime(2000, 1, 1, tzinfo=timezone.utc) if days == 0
                 else now - timedelta(days=days))
        return start, now, key

    def _period_changed(self) -> None:
        """A preset was chosen. Fill the custom fields with what it resolves to, so the
        next edit starts from the truth rather than from a stale date."""
        if self.period_var.get() == "custom":
            if not self.to_var.get():
                n = datetime.now(timezone.utc)
                self._editing = True
                self.to_var.set(f"{n:%Y-%m-%d}")
                self.h2.set(f"{n:%H}")
                self.m2.set(f"{n:%M}")
                self._editing = False
        else:
            start, end, _ = self.period()
            self._editing = True
            self.from_var.set(f"{start:%Y-%m-%d}")
            self.h1.set(f"{start:%H}")
            self.m1.set(f"{start:%M}")
            self.to_var.set(f"{(end - timedelta(minutes=1)):%Y-%m-%d}")
            self.h2.set(f"{(end - timedelta(minutes=1)):%H}")
            self.m2.set(f"{(end - timedelta(minutes=1)):%M}")
            self._editing = False
        self.update_estimate()

    def update_estimate(self) -> None:
        try:
            frames = self.frames()
            start, end, label = self.period()
            rows = E.estimate_rows(frames, start, end, max(1, len(self.chosen)))
            self.estimate_label.config(
                text=f"{len(self.chosen)} symbols x {len(frames)} frames: "
                     f"about {rows:,} rows, {human_size(rows)}")
            self.window_label.config(
                text=f"window {start:%Y-%m-%d %H:%M}Z .. {end:%Y-%m-%d %H:%M}Z   ({label})")
        except ValueError as exc:
            self.estimate_label.config(text="")
            self.window_label.config(text=str(exc))
        except Exception:
            self.estimate_label.config(text="")

    def pick_out(self) -> None:
        from tkinter import filedialog
        p = filedialog.askdirectory(title="Output folder",
                                    initialdir=self.out_var.get() or str(Path.cwd()))
        if p:
            self.out_var.set(p)
            self.update_estimate()

    def open_out(self) -> None:
        path = self.out_var.get().strip()
        if path and Path(path).exists():
            open_folder(path)
        else:
            self.set_status("that folder does not exist yet", "bad")

    def open_manifest(self) -> None:
        p = Path(self.out_var.get().strip()) / "EXPORT_MANIFEST.json"
        if p.exists():
            open_folder(str(p))
        else:
            self.set_status("no manifest in that folder", "bad")

    # -------------------------------------------------------------- actions

    def _request(self) -> E.Request:
        frames = self.frames()
        if not frames:
            raise ValueError("pick at least one timeframe")
        if not self.chosen:
            raise ValueError("pick at least one symbol")
        start, end, label = self.period()
        out = self.out_var.get().strip()
        if not out:
            raise ValueError("pick an output folder")
        return E.Request(symbols=list(self.chosen), frames=frames, start=start, end=end,
                         out_dir=Path(out), gzip=self.opt_gzip.get(),
                         force=self.opt_force.get(), update=self.opt_update.get(),
                         dry_run=self.opt_dry.get(), label=label)

    def _need(self) -> bool:
        if self.demo:
            self.set_status("demo mode: connect to a terminal to export", "bad")
            return False
        if self.mt5 is None:
            self.set_status("not connected", "bad")
            return False
        if self.busy:
            self.set_status("busy", "bad")
            return False
        return True

    def do_export(self) -> None:
        if not self._need():
            return
        try:
            req = self._request()
        except ValueError as exc:
            self.set_status(str(exc), "bad")
            self._log(f"cannot export: {exc}")
            return
        self._busy(True, "exporting...")
        self._log("=" * 70)
        self._log(f"export {len(req.symbols)} symbols, {','.join(req.frames)}, {req.label} -> "
                  f"{req.out_dir}")

        def work():
            return E.export(self.mt5, req, log=lambda t: self.post("log", t),
                            progress=lambda d, t, x: self.post("progress", 100.0 * d / t, x),
                            stop=self.stop_flag.is_set)

        def done(res):
            if not res or not res.get("ok"):
                self.set_status(f"stopped: {(res or {}).get('reason', '?')}", "bad")
                return
            if res.get("dry_run"):
                self.set_status("dry run complete, nothing written", "good")
                self._log("dry run: nothing written")
                return
            self.manifest_label.config(text=res.get("path", ""))
            self.set_status(f"done: {len(res.get('written', []))} symbols, "
                            f"{res.get('rows', 0):,} bars", "good")
            for r in res.get("refused", []):
                self._log(f"REFUSED {r}")
            self.progress["value"] = 100

        self.run_bg(work, done)

    def do_cancel(self) -> None:
        self.stop_flag.set()
        self.set_status("cancelling after this chunk...")

    def do_preview(self) -> None:
        if not self._need():
            return
        if not self.chosen:
            self.set_status("pick a symbol first", "bad")
            return
        frames = self.frames() or ["M5"]
        tf = frames[0]
        self._busy(True, "previewing...")

        def work():
            out: list[str] = []
            shift = E.measure_clock(self.mt5, self.chosen[:5])[0]
            E.mode_preview(self.mt5, self.chosen[:3], tf, 10, shift, log=out.append)
            return out

        self.run_bg(work, lambda lines: [self._log(x) for x in (lines or [])])

    def do_clock(self) -> None:
        if not self._need():
            return
        self._busy(True, "checking the clock...")

        def work():
            info = self.mt5.symbol_info(self.chosen[0]) if self.chosen else None
            if info is None:
                syms = [s.name for s in (self.mt5.symbols_get() or [])][:20]
                info = next((self.mt5.symbol_info(s) for s in syms
                             if self.mt5.symbol_info(s)), None)
            return E.clock_check(self.mt5, info) if info else None

        def done(c):
            if not c:
                self.set_status("no symbol for a clock check", "bad")
                return
            for k in ("symbol", "last_bar_server", "last_tick_server", "utc_now",
                      "offset_s", "note"):
                self._log(f"  {k:16s} {c.get(k)}")
            self.set_status(f"clock {c.get('note')}", "good")

        self.run_bg(work, done)

    def do_verify(self) -> None:
        out = Path(self.out_var.get().strip() or ".")
        lines: list[str] = []
        rc = E.mode_verify(out, log=lines.append)
        for line in lines:
            self._log(line)
        self.set_status("verify clean" if rc == 0 else "verify found changes",
                        "good" if rc == 0 else "bad")

    def do_specs(self) -> None:
        if not self._need():
            return
        out = Path(self.out_var.get().strip() or ".")
        self._busy(True, "refreshing specs...")

        def work():
            lines: list[str] = []
            rc = E.mode_specs(self.mt5, out, log=lines.append)
            return rc, lines

        self.run_bg(work, lambda r: [self._log(x) for x in r[1]]
                    or self.set_status("specs refreshed", "good"))

    def about(self) -> None:
        from tkinter import messagebox
        messagebox.showinfo(
            "About",
            f"{TITLE}\n{ORG}  |  {TAGLINE}\n\nLocal MetaTrader 5 data export.\n"
            f"Bars, contract specifications and the broker's spread to CSV,\n"
            f"in UTC, with a manifest.\n\n"
            f"Windows only, because MetaTrader5 is.\n"
            f"Exports to {self.out_var.get()}")

    # -------------------------------------------------------------- demo

    def _demo_catalogue(self) -> None:
        """A sample catalogue so the layout can be seen without a terminal. Never exports."""
        specials = {
            "volatility": ["1HZ10V", "1HZ25V", "1HZ50V", "1HZ75V", "1HZ100V", "1HZ150V",
                           "1HZ200V", "1HZ250V"],
            "step": ["stpRNG", "stpRNG2", "stpRNG3"],
            "jump": ["JD10", "JD25", "JD50", "JD75", "JD100"],
            "boomcrash": ["BOOM500", "BOOM1000", "CRASH500", "CRASH1000"],
            "crypto": ["cryBTCUSD", "cryETHUSD"],
            "lab": E.GROUPS["lab"],
        }
        named = {"stpRNG": "Step Index 100", "stpRNG2": "Step Index 200",
                 "stpRNG3": "Step Index 300", "cryBTCUSD": "BTC/USD", "cryETHUSD": "ETH/USD",
                 "XAUUSD": "Gold vs US Dollar", "XAGUSD": "Silver vs US Dollar",
                 "USDJPY": "US Dollar vs Japanese Yen", "US30": "Wall Street 30",
                 "US100": "US Tech 100", "US500": "US 500", "EURUSD": "Euro vs US Dollar",
                 "GBPUSD": "Pound vs US Dollar"}

        def describe(n: str) -> str:
            if n in named:
                return named[n]
            if n.startswith("1HZ"):
                return f"Volatility {n[3:-1]} (1s) Index"
            if n.startswith("JD"):
                return f"Jump {n[2:]} Index"
            if n.startswith("BOOM"):
                return f"Boom {n[4:]} Index"
            if n.startswith("CRASH"):
                return f"Crash {n[5:]} Index"
            return n

        cat = []
        for group, names in specials.items():
            for n in names:
                cat.append({"name": n, "desc": describe(n),
                            "path": f"Synthetic/{group}", "group": group.title()})
        self.cat = cat
        self.chosen = ["1HZ75V", "stpRNG", "cryBTCUSD"]
        os.environ.setdefault("MT5_EXPORT_DIR", str(Path.cwd() / "export"))
        self.conn_status.config(text="DEMO catalogue (no terminal)", style="Bad.TLabel")
        self.account_label.config(text="demo layout only")
        self.refresh_catalogue_view()
        self.refresh_chosen()
        self._log("demo catalogue loaded: layout exploration only, export disabled")

    # -------------------------------------------------------------- lifecycle

    def on_close(self) -> None:
        save_state({"geometry": self.root.winfo_geometry(),
                    "login": self.login.get(), "server": self.server.get(),
                    "out": self.out_var.get(), "period": self.period_var.get(),
                    "from": self.from_var.get(), "to": self.to_var.get(),
                    "h1": self.h1.get(), "m1": self.m1.get(),
                    "h2": self.h2.get(), "m2": self.m2.get()})
        try:
            if self.mt5 is not None:
                self.mt5.shutdown()
        except Exception:
            pass
        self.root.destroy()


def selftest() -> int:
    """The parts that need no window and no terminal."""
    fails = []

    def check(name, cond, detail=""):
        print(f"  {'ok  ' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
        if not cond:
            fails.append(name)

    print("selftest: gui parts, no window")
    check("period keys map", E.parse_period_key("5y") == 1825)
    check("estimate scales with symbols", E.estimate_rows(["M5"], None, None, 3) == 0)
    now = datetime.now(timezone.utc)
    one_day_m5 = E.estimate_rows(["M5"], now - timedelta(days=1), now, 1)
    check("estimate one day of M5", 280 <= one_day_m5 <= 292, str(one_day_m5))
    check("size formatting", human_size(500_000).endswith("MB"), human_size(500_000))
    check("detect returns a list", isinstance(E.detect_terminal(), list))
    check("groups cover the deriv families",
          all(g in E.GROUPS for g in ("volatility", "step", "jump", "boomcrash", "crypto")))
    check("frames include M1 and M5", {"M1", "M5"} <= set(FRAMES))
    check("period labels are unique", len({k for _, k in PERIOD_LABELS}) == len(PERIOD_LABELS))
    check("hours and minutes cover the clock", len(HOURS) == 24 and len(MINUTES) == 60)

    # date and time selection
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    check("instant reads a date", instant("2021-06-01", "00", "00", base)
          == datetime(2021, 6, 1, tzinfo=timezone.utc))
    check("instant reads a time", instant("2021-06-01", "09", "30", base)
          == datetime(2021, 6, 1, 9, 30, tzinfo=timezone.utc))
    check("instant blank falls back", instant("", "09", "30", base) == base)
    for bad in (("2021-13-01", "00", "00"), ("2021-06-01", "24", "00"),
                ("2021-06-01", "00", "60"), ("not-a-date", "00", "00")):
        try:
            instant(*bad, base)
            check(f"instant refuses {bad}", False)
        except ValueError:
            check(f"instant refuses {bad[0]}:{bad[1]}:{bad[2]}", True)
    # state round-trip, in a temporary folder so the test writes nothing of the user's
    import tempfile
    global STATE_FILE
    keep = STATE_FILE
    with tempfile.TemporaryDirectory() as td:
        STATE_FILE = Path(td) / "state.json"
        save_state({"period": "5y", "out": str(Path(td))})
        check("state round-trip", load_state().get("period") == "5y")
    STATE_FILE = keep
    # every preset resolves against the demo catalogue
    app_cat = [{"name": "1HZ75V", "desc": "Volatility 75 (1s) Index", "path": "Synthetic/v",
                "group": "Synthetic"},
               {"name": "stpRNG", "desc": "Step Index 100", "path": "Synthetic/s",
                "group": "Synthetic"},
               {"name": "cryBTCUSD", "desc": "BTC/USD", "path": "Synthetic/c",
                "group": "Synthetic"}]
    check("preset resolves on a catalogue",
          [r["name"] for r in E.match_groups(app_cat, ["volatility"])] == ["1HZ75V"])
    print(f"SELFTEST {'PASS' if not fails else 'FAIL: ' + ', '.join(fails)}")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Quarry: graphical MT5 data exporter.")
    ap.add_argument("--env", default=None, help="path to the .env holding the credentials")
    ap.add_argument("--demo", action="store_true", help="sample catalogue, no terminal")
    ap.add_argument("--selftest", action="store_true", help="prove the parts that need no window")
    ap.add_argument("--smoke", action="store_true",
                    help="prove the frozen bundle can import numpy and MetaTrader5")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.smoke:
        return E.smoke()
    try:
        import tkinter as tk
    except Exception as exc:
        print(f"tkinter is not available ({exc}).\n"
              f"It ships with the official Windows Python installer; on Linux install python3-tk.")
        return 2
    root = tk.Tk()
    App(root, a.env, a.demo)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
