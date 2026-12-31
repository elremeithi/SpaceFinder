"""Space Finder desktop GUI (tkinter - ships with Python, works fully offline)."""
from __future__ import annotations

import json
import os
import queue
import string
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import APP_NAME, __version__
from . import ai, brain, duplicates, junk, organizer, preview, sorter, system_clean
from .utils import (IS_WINDOWS, app_data_dir, delete_path, disk_usage, human_size, is_admin,
                    is_protected)

INK = "#142b42"
ACCENT = "#086b68"
GOOD = "#117451"
WARN = "#965400"
BAD = "#b52c40"
BG = "#f2f6fa"
CARD = "#ffffff"
MUTED = "#52677b"
BORDER = "#d6e1ea"
MINT = "#81e6ce"
CHECK, UNCHECK = "☑", "☐"

SETTINGS_FILE = app_data_dir() / "settings.json"

# Interface size: multiplier on top of the monitor's real DPI scaling.
ZOOM_LEVELS = {"Normal (100%)": 1.0, "Large (125%)": 1.25, "Larger (150%)": 1.5,
               "Huge (175%)": 1.75, "Maximum (200%)": 2.0}
UI_SCALE = 1.0          # set by App: (screen DPI / 96) * zoom


def px(n: float) -> int:
    """Scale a pixel size to the current DPI + interface size."""
    return int(round(n * UI_SCALE))


def enable_dpi_awareness() -> None:
    """Must run BEFORE the Tk window exists, or Tk measures the screen at 96 DPI
    and everything renders tiny on high-resolution displays."""
    if not IS_WINDOWS:
        return
    import ctypes
    for call in (lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
                 lambda: ctypes.windll.user32.SetProcessDPIAware()):
        try:
            call()
            return
        except Exception:
            continue
DEFAULT_SETTINGS = {
    "engine": "builtin",          # builtin | ollama
    "ollama_model": "",            # "" = pick automatically (prefers qwen3.5)
    "ollama_host": "http://127.0.0.1:11434",
    "recycle": True,              # user files go to Recycle Bin (reversible)
    "include_hidden": False,
    "auto_review": True,
    "deep_zip": False,
    "skip_shortcuts": True,
    "ui_zoom": 1.25,
    "org_folders": True,           # organizer: also sort & name sub-folders
    "org_fix_ext": True,
    "org_rename": False,
    "adult_tag": "18p",
    "adult_place": "sub",
    "tag_names": False,            # also add the tag to the end of each tagged file / folder name
    "sensitivity": "Balanced",
}


AUTO_MODEL = "Auto (prefer qwen3.5)"


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if "adult_place" not in s or s.pop("adult_root", None) is not None:   # settings from older versions
        if s.get("adult_root"):
            s["adult_place"] = "root"
        if s.get("adult_tag") == "18+":
            s["adult_tag"] = "18p"
    s.pop("adult_root", None)
    s.pop("org_deep", None)
    if s.get("ollama_model") == "llama3.2:3b":     # old default -> auto (qwen3.5)
        s["ollama_model"] = ""
    s.setdefault("adult_place", "sub")
    return s


def save_settings(s: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(s, indent=1), encoding="utf-8")
    except OSError:
        pass


def open_in_explorer(path: str) -> None:
    try:
        if IS_WINDOWS:
            if os.path.isdir(path):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
    except OSError:
        pass


def open_file(path: str) -> None:
    """Open with the default program (a folder opens in Explorer)."""
    if not os.path.exists(path):
        messagebox.showwarning(APP_NAME, f"This item no longer exists:\n{path}")
        return
    try:
        if IS_WINDOWS:
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError as e:
        messagebox.showerror(APP_NAME, f"Couldn't open it:\n{e}")


def user_folders() -> list[str]:
    home = os.path.expanduser("~")
    return [p for p in (os.path.join(home, n) for n in
                        ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music"))
            if os.path.isdir(p)]


def drives() -> list[str]:
    if IS_WINDOWS:
        return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
    return ["/"]


# ======================================================================================
# Background task runner
# ======================================================================================

class Worker:
    """Runs a function in a thread; marshals progress/results back to the Tk thread."""

    def __init__(self, app: "App"):
        self.app = app
        self.q: queue.Queue = queue.Queue()
        self.cancel_flag = threading.Event()
        self.busy = False
        app.after(80, self._poll)

    def run(self, label: str, fn, on_done, on_error=None):
        if self.busy:
            messagebox.showinfo(APP_NAME, "Please wait - another task is still running.")
            return
        self.busy = True
        self.cancel_flag.clear()
        self.app.set_busy(True, label)

        def target():
            try:
                res = fn()
                self.q.put(("done", on_done, res))
            except Exception as e:  # report to UI
                self.q.put(("error", on_error, e))

        threading.Thread(target=target, daemon=True).start()

    def progress(self, text: str, n: int = 0):
        self.q.put(("progress", None, text))

    def cancelled(self) -> bool:
        return self.cancel_flag.is_set()

    def _poll(self):
        try:
            while True:
                kind, cb, payload = self.q.get_nowait()
                if kind == "progress":
                    self.app.set_status(payload)
                    continue
                self.busy = False
                self.app.set_busy(False)
                if kind == "done":
                    cb(payload)
                else:
                    if cb:
                        cb(payload)
                    else:
                        messagebox.showerror(APP_NAME, f"Something went wrong:\n{payload}")
        except queue.Empty:
            pass
        self.app.after(80, self._poll)


# ======================================================================================
# Reusable widgets
# ======================================================================================

class CheckTree(ttk.Frame):
    """Treeview with a checkbox column, sortable headers and an object per row."""

    def __init__(self, master, columns: list[tuple[str, str, int]], tree_mode=False, **kw):
        super().__init__(master, **kw)
        self.cols = [c[0] for c in columns]
        self.tree = ttk.Treeview(self, columns=self.cols, show="tree headings" if tree_mode else "headings",
                                 selectmode="extended")
        self.tree.column("#0", width=px(28) if not tree_mode else px(260), stretch=False)
        for key, title, width in columns:
            self.tree.heading(key, text=title, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=px(width), anchor="w", stretch=key not in ("chk",))
        vs = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        hs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.objs: dict[str, object] = {}
        self.checked: set[str] = set()
        self.on_toggle = None
        self._sort_rev: dict[str, bool] = {}
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<space>", self._space)
        self.tree.bind("<Button-3>", self._context)
        for key in ("<App>", "<Menu>"):            # the context-menu key (name differs per OS)
            try:
                self.tree.bind(key, lambda e: self._context(e, keyboard=True))
            except tk.TclError:
                pass
        self.tree.bind("<Shift-F10>", lambda e: self._context(e, keyboard=True))
        self.tree.bind("<Return>", lambda e: self._preview_selected())
        self.tree.tag_configure("delete", foreground=BAD)
        self.tree.tag_configure("review", foreground=WARN)
        self.tree.tag_configure("keep", foreground=GOOD)
        self.tree.tag_configure("group", font=("Segoe UI" if IS_WINDOWS else "TkDefaultFont", 10, "bold"))

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.objs.clear()
        self.checked.clear()

    def add(self, values: dict, obj=None, checked=True, parent="", tags=(), text="", open_=True) -> str:
        vals = [values.get(c, "") for c in self.cols]
        iid = self.tree.insert(parent, "end", text=text, values=vals, tags=tags, open=open_)
        if obj is not None:
            self.objs[iid] = obj
            if "chk" in self.cols:
                self.set_checked(iid, checked)
        return iid

    def set_checked(self, iid: str, on: bool):
        if on:
            self.checked.add(iid)
        else:
            self.checked.discard(iid)
        if "chk" in self.cols:
            self.tree.set(iid, "chk", CHECK if on else UNCHECK)

    def toggle(self, iid: str):
        if iid not in self.objs:            # group row: toggle all its children
            kids = [k for k in self.tree.get_children(iid) if k in self.objs]
            if kids:
                on = not all(k in self.checked for k in kids)
                for k in kids:
                    self.set_checked(k, on)
                if self.on_toggle:
                    self.on_toggle(None)
            return
        if iid in self.objs:
            self.set_checked(iid, iid not in self.checked)
            if self.on_toggle:
                self.on_toggle(iid)

    def _click(self, ev):
        if self.tree.identify_region(ev.x, ev.y) != "cell":
            return
        col = self.tree.identify_column(ev.x)
        iid = self.tree.identify_row(ev.y)
        if iid and "chk" in self.cols and (col == f"#{self.cols.index('chk') + 1}" or iid not in self.objs
                                            and self.tree.get_children(iid) and col != "#0"):
            self.toggle(iid)
            return "break"

    # ---------------------------------------------------------- right-click menu
    def _path_of(self, iid: str) -> str:
        obj = self.objs.get(iid)
        for attr in ("src", "path"):
            v = getattr(obj, attr, None)
            if isinstance(v, str) and v:
                return v
        return obj if isinstance(obj, str) else ""

    def _context(self, ev, keyboard=False):
        iid = self.tree.focus() if keyboard else self.tree.identify_row(ev.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.tree.focus(iid)
        path = self._path_of(iid)
        if not path:
            return
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="\U0001F441  Preview", command=lambda: PreviewWindow(self, path))
        m.add_command(label="\u25B6  Open" + (" folder" if os.path.isdir(path) else " file"),
                      command=lambda: open_file(path))
        m.add_command(label="\U0001F4C2  Find file (show in folder)", command=lambda: open_in_explorer(path))
        m.add_separator()
        m.add_command(label="Copy path", command=lambda: (self.clipboard_clear(), self.clipboard_append(path)))
        if keyboard:
            bbox = self.tree.bbox(iid) or (0, 0, 0, 0)
            x, y = self.tree.winfo_rootx() + px(40), self.tree.winfo_rooty() + bbox[1] + bbox[3]
        else:
            x, y = ev.x_root, ev.y_root
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return "break"

    def _preview_selected(self):
        sel = [i for i in self.tree.selection() if self._path_of(i)]
        if sel:
            PreviewWindow(self, self._path_of(sel[0]))

    def _space(self, _ev):
        for iid in self.tree.selection():
            self.toggle(iid)
        return "break"

    def check_all(self, on=True, predicate=None):
        for iid, obj in self.objs.items():
            if predicate is None or predicate(obj):
                self.set_checked(iid, on)
        if self.on_toggle:
            self.on_toggle(None)

    def checked_objs(self):
        return [self.objs[i] for i in self.checked if i in self.objs]

    def selected_objs(self):
        return [self.objs[i] for i in self.tree.selection() if i in self.objs]

    def sort_by(self, col):
        rev = self._sort_rev.get(col, False)
        for parent in [""] + list(self.tree.get_children("")):
            kids = list(self.tree.get_children(parent))
            if not kids:
                continue

            def key(i):
                v = self.tree.set(i, col)
                obj = self.objs.get(i)
                if col == "size" and obj is not None and hasattr(obj, "size"):
                    return obj.size
                return str(v).lower()
            kids.sort(key=key, reverse=rev)
            for n, i in enumerate(kids):
                self.tree.move(i, parent, n)
        self._sort_rev[col] = not rev


class PreviewWindow(tk.Toplevel):
    """Popup preview: pictures, paused & muted video frames, comic pages, text, folder contents."""

    def __init__(self, master, path: str):
        super().__init__(master)
        self.path = path
        self.title(f"Preview - {os.path.basename(path) or path}")
        main = master.winfo_toplevel()               # half the size of the main window, centred on it
        main.update_idletasks()
        mw, mh = main.winfo_width(), main.winfo_height()
        w, h = max(px(420), mw // 2), max(px(340), mh // 2)
        x = main.winfo_rootx() + (mw - w) // 2
        y = main.winfo_rooty() + (mh - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        self.minsize(px(360), px(300))
        self.transient(master.winfo_toplevel())
        self.configure(bg=BG)
        self.frames, self.thumbs, self.photo, self.idx = [], [], None, 0
        top = ttk.Frame(self, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text=os.path.basename(path) or path, style="H2.TLabel").pack(anchor="w")
        self.info = ttk.Label(top, text="Loading preview...", foreground=MUTED)
        self.info.pack(anchor="w")
        ttk.Label(top, text=path, foreground=MUTED).pack(anchor="w")
        bar = ttk.Frame(self, padding=(12, 4, 12, 10))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="\u25B6 Open", style="Accent.TButton", command=lambda: open_file(path)).pack(side="left")
        ttk.Button(bar, text="\U0001F4C2 Find file",
                   command=lambda: open_in_explorer(path)).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        self.body = ttk.Frame(self, padding=(12, 0))
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Left>", lambda e: self.show(self.idx - 1))
        self.bind("<Right>", lambda e: self.show(self.idx + 1))
        self.focus_set()
        self._q: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: self._q.put(self._load()), daemon=True).start()
        self.after(50, self._poll)

    def _load(self):
        try:
            return preview.load(self.path, max_side=max(600, px(900)))
        except Exception as e:  # never crash the app over a preview
            p = preview.Preview(self.path, kind="file", text=f"Couldn't preview: {e}")
            return p

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            p = self._q.get_nowait()
        except queue.Empty:
            self.after(60, self._poll)
            return
        self.render(p)

    def render(self, p):
        from PIL import ImageTk
        self.info.config(text=p.info or p.kind)
        if p.frames:
            self.frames, self.labels = p.frames, p.labels
            self.holder = ttk.Frame(self.body)          # placed child: image never resizes the window
            self.holder.pack(fill="both", expand=True)
            self.big = ttk.Label(self.holder, anchor="center")
            self.big.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.caption = ttk.Label(self.body, text="", foreground=MUTED, anchor="center")
            self.caption.pack(fill="x")
            if len(p.frames) > 1:
                strip = ttk.Frame(self.body)
                strip.pack(pady=(4, 6))
                for i, f in enumerate(p.frames):
                    t = f.copy()
                    t.thumbnail((px(64), px(46)))
                    ph = ImageTk.PhotoImage(t)
                    self.thumbs.append(ph)
                    b = tk.Label(strip, image=ph, bd=2, relief="flat", cursor="hand2", bg=BG)
                    b.pack(side="left", padx=2)
                    b.bind("<Button-1>", lambda e, i=i: self.show(i))
                self.strip = strip
            self.holder.bind("<Configure>", lambda e: self.show(self.idx))
        if p.text and (p.kind in ("text", "folder") or not p.frames):
            box = ttk.Frame(self.body)
            box.pack(fill="both", expand=not p.frames, pady=(4, 0))
            txt = tk.Text(box, wrap="word" if p.kind == "text" else "none", height=12 if p.frames else 30,
                          font=("Consolas" if IS_WINDOWS else "TkFixedFont", 10), relief="flat",
                          bg=CARD, padx=8, pady=6, width=20)
            sb = ttk.Scrollbar(box, command=txt.yview)
            txt.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            txt.pack(side="left", fill="both", expand=True)
            txt.insert("1.0", p.text)
            txt.config(state="disabled")
        if p.kind == "missing" or (not p.frames and not p.text):
            ttk.Label(self.body, text=p.info or "No preview available.", foreground=MUTED).pack(expand=True)
        if p.frames:
            self.after(30, lambda: self.show(0))

    def show(self, i: int):
        if not self.frames or not hasattr(self, "big"):
            return
        from PIL import ImageTk
        self.idx = i % len(self.frames)
        w = max(100, self.holder.winfo_width() - 8)
        h = max(100, self.holder.winfo_height() - 8)
        im = self.frames[self.idx].copy()
        im.thumbnail((w, h))
        self.photo = ImageTk.PhotoImage(im)
        self.big.config(image=self.photo)
        lbl = self.labels[self.idx] if self.idx < len(self.labels) else ""
        n = len(self.frames)
        self.caption.config(text=f"{lbl}   ({self.idx + 1}/{n})  \u2190 \u2192" if n > 1 else lbl)
        if hasattr(self, "strip"):
            for k, b in enumerate(self.strip.winfo_children()):
                b.config(bg=ACCENT if k == self.idx else BG)


class FolderList(ttk.Frame):
    def __init__(self, master, initial: list[str], height=4):
        super().__init__(master)
        self.lb = tk.Listbox(self, height=height, activestyle="none", selectmode="extended",
                             relief="solid", borderwidth=1, highlightthickness=0)
        self.lb.grid(row=0, column=0, rowspan=3, sticky="nsew")
        ttk.Button(self, text="Add folder...", command=self.add).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ttk.Button(self, text="Add drive...", command=self.add_drive).grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=2)
        ttk.Button(self, text="Remove", command=self.remove).grid(row=2, column=1, sticky="new", padx=(6, 0))
        self.columnconfigure(0, weight=1)
        for p in initial:
            self.lb.insert("end", p)

    def add(self):
        d = filedialog.askdirectory()
        if d:
            d = os.path.normpath(d)
            if is_protected(d):
                messagebox.showwarning(APP_NAME, "That's a protected system folder and can't be scanned here.\n"
                                                 "Use the System Cleaner tab for Windows junk.")
                return
            if d not in self.get():
                self.lb.insert("end", d)

    def add_drive(self):
        ds = drives()
        d = simpledialog.askstring(APP_NAME, f"Drive to scan ({', '.join(ds)}):", initialvalue=ds[0])
        if d:
            d = d.strip()
            if len(d) == 1:
                d += ":\\"
            elif len(d) == 2 and d[1] == ":":
                d += "\\"
            if os.path.isdir(d) and d not in self.get():
                self.lb.insert("end", d)

    def remove(self):
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)

    def get(self) -> list[str]:
        return list(self.lb.get(0, "end"))


def toolbar(master) -> ttk.Frame:
    f = ttk.Frame(master)
    f.pack(fill="x", pady=(6, 4))
    return f


# ======================================================================================
# Tabs
# ======================================================================================

class TabViewport(ttk.Frame):
    """Keep controls reachable at high DPI without shrinking result columns."""
    def __init__(self, nb, app, page_type):
        super().__init__(nb)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, width=1, height=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical = ttk.Scrollbar(self, command=self.canvas.yview)
        self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vertical.set, xscrollcommand=self.horizontal.set)
        self.page = page_type(self.canvas, app)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.page)
        self.bind("<Configure>", self.layout)
        self.page.bind("<Configure>", self.layout)
        self.after_idle(self.layout)
        self.page.bind("<<ContentChanged>>", lambda _: self.after_idle(self.layout))

    def layout(self, event=None):
        # Measure the outer frame so showing a scrollbar cannot cause a resize loop.
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) <= 1:
            return
        min_width = px(880)
        if isinstance(self.page, (DashboardTab, SettingsTab)):
            min_height = self.page.winfo_reqheight()
        else:
            # The results tree has its own scrollbars.
            min_height = self.page.winfo_reqheight() - self.page.tree.winfo_reqheight() + px(150)
        if height < min_height:
            width -= self.vertical.winfo_reqwidth()
        if width < min_width:
            self.horizontal.grid(row=1, column=0, sticky="ew")
            height -= self.horizontal.winfo_reqheight()
        else:
            self.horizontal.grid_remove()
        if height < min_height:
            self.vertical.grid(row=0, column=1, sticky="ns")
            width = self.winfo_width() - self.vertical.winfo_reqwidth()
        else:
            self.vertical.grid_remove()
        width, height = max(width, min_width), max(height, min_height)
        self.canvas.itemconfigure(self.window, width=width, height=height)
        self.canvas.configure(scrollregion=(0, 0, width, height))


class DashboardTab(ttk.Frame):
    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=px(18))
        self.app = app
        heading = ttk.Frame(self)
        heading.pack(fill="x")
        ttk.Label(heading, text="Storage overview", style="H2.TLabel").pack(side="left")
        ttk.Button(heading, text="Refresh drives", command=self.refresh).pack(side="right")
        self.drive_box = ttk.Frame(self, style="Card.TFrame", padding=px(12))
        self.drive_box.pack(fill="x", pady=(px(8), px(16)))
        self.drive_box.columnconfigure(1, weight=1)

        ttk.Label(self, text="Quick actions", style="H2.TLabel").pack(anchor="w")
        qa = ttk.Frame(self)
        qa.pack(fill="x", pady=px(5))
        actions = [
            ("Quick Clean", "Scan temporary files, caches and the Recycle Bin.", "Scan system", self.quick_clean),
            ("Junk & corrupt files", "Review broken files and unfinished downloads.", "Choose folders", lambda: app.goto(1)),
            ("File Organizer", "Preview a folder plan using your local AI model.", "Plan a sort", lambda: app.goto(2)),
            ("Duplicates", "Compare identical files and keep one copy.", "Compare files", lambda: app.goto(3)),
        ]
        for i, (title, sub, label, cmd) in enumerate(actions):
            col = i % 2
            qa.columnconfigure(col, weight=1, uniform="actions")
            card = ttk.Frame(qa, style="Card.TFrame", padding=px(14))
            card.grid(row=i // 2, column=col, sticky="nsew",
                      padx=(px(5), 0) if col else (0, px(5)), pady=px(5))
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
            ttk.Label(card, text=sub, style="CardSub.TLabel", wraplength=px(365)).pack(
                anchor="w", pady=(px(3), px(10)))
            ttk.Button(card, text=label, style="Accent.TButton" if not i else "TButton",
                       command=cmd).pack(side="bottom", anchor="w")

        if IS_WINDOWS:
            info = ttk.Frame(self)
            info.pack(fill="x", pady=(px(8), 0))
            admin = is_admin()
            ttk.Label(info, text="Administrator access enabled" if admin else
                      "Standard access • Some Windows locations will be skipped.",
                      foreground=GOOD if admin else WARN).pack(side="left")
            if not admin:
                ttk.Button(info, text="Restart as Administrator", command=self.relaunch_admin).pack(side="right")
        self.refresh()

    def refresh(self):
        for w in self.drive_box.winfo_children():
            w.destroy()
        count = 0
        for drive in drives():
            try:
                total, _, free = disk_usage(drive)
            except OSError:
                continue
            if total <= 0:
                continue
            pct = 100 * (total - free) / total
            low = pct >= 90
            box = self.drive_box
            ttk.Label(box, text=drive, style="CardTitle.TLabel").grid(row=count, column=0, sticky="w")
            ttk.Progressbar(box, value=pct, style="Low.Horizontal.TProgressbar" if low
                            else "Horizontal.TProgressbar").grid(
                                row=count, column=1, sticky="ew", padx=px(18), pady=px(10))
            ttk.Label(box, text=f"{human_size(free)} free of {human_size(total)}",
                      style="CardSub.TLabel").grid(row=count, column=2, sticky="e")
            usage = f"{pct:.0f}% used" + (" • Low space" if low else "")
            ttk.Label(box, text=usage, style="CardSub.TLabel", foreground=BAD if low else ACCENT).grid(
                row=count, column=3, sticky="e", padx=(px(16), 0))
            count += 1
        if not count:
            ttk.Label(self.drive_box, text="No readable drives. Connect a drive and refresh.",
                      style="CardSub.TLabel").grid(row=0, column=0)
        self.event_generate("<<ContentChanged>>")

    def quick_clean(self):
        self.app.goto(4)
        self.app.tabs[4].scan(then_clean=True)

    def relaunch_admin(self):
        import ctypes
        params = " ".join(f'"{a}"' for a in sys.argv[1:]) if getattr(sys, "frozen", False) else \
            " ".join(f'"{a}"' for a in sys.argv)
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        if rc > 32:
            self.app.destroy()


class JunkTab(ttk.Frame):
    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=12)
        self.app = app
        self.findings: list[junk.Finding] = []
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Folders to check for junk, corrupt files and incomplete downloads").pack(anchor="w")
        self.folders = FolderList(top, user_folders())
        self.folders.pack(fill="x", pady=4)

        opts = ttk.Frame(self)
        opts.pack(fill="x")
        self.vars = {}
        for i, (key, label) in enumerate([("empty_files", "Empty files"), ("empty_folders", "Empty folders"),
                           ("incomplete", "Unfinished downloads"), ("corrupt", "Corrupt / truncated"),
                           ("leftovers", "Leftover & lock files"), ("broken_shortcuts", "Broken shortcuts"),
                           ("system_junk", "Thumbs.db etc.")]):
            v = tk.BooleanVar(value=True)
            self.vars[key] = v
            ttk.Checkbutton(opts, text=label, variable=v).grid(
                row=i // 4, column=i % 4, sticky="w", padx=(0, px(12)), pady=2)
        self.tagged = tk.BooleanVar(value=False)
        self.tagged_cb = ttk.Checkbutton(opts, variable=self.tagged,
                                         text=f"{app.settings['adult_tag']} tagged folders")
        self.tagged_cb.grid(row=1, column=3, sticky="w")
        self.bind("<Visibility>", lambda _e: self.tagged_cb.config(
            text=f"{self.app.settings['adult_tag']} tagged folders"))

        tb = toolbar(self)
        ttk.Button(tb, text="\U0001F50D Scan", style="Accent.TButton", command=self.scan).pack(side="left")
        ttk.Button(tb, text="Cancel", command=app.cancel).pack(side="left", padx=4)
        ttk.Button(tb, text="\U0001F9E0 Smart Review", command=self.review).pack(side="left", padx=4)
        tb = toolbar(self)
        ttk.Button(tb, text="Select AI-recommended", command=lambda: self.tree.check_all(
            True, lambda f: f.ai_verdict == "delete") or self.tree.check_all(
            False, lambda f: f.ai_verdict != "delete")).pack(side="left")
        ttk.Button(tb, text="All", command=lambda: self.tree.check_all(True)).pack(side="left", padx=2)
        ttk.Button(tb, text="None", command=lambda: self.tree.check_all(False)).pack(side="left", padx=2)
        ttk.Button(tb, text="Open location", command=self.open_loc).pack(side="left", padx=2)
        ttk.Button(tb, text="\U0001F5D1 Delete selected", style="Danger.TButton",
                   command=self.delete).pack(side="right")
        self.summary = ttk.Label(self, text="", foreground=MUTED)
        self.summary.pack(anchor="w", pady=(0, 4))

        self.tree = CheckTree(self, [("chk", "", 34), ("name", "Name", 230), ("category", "Problem", 170),
                                     ("size", "Size", 80), ("verdict", "AI verdict", 80),
                                     ("reason", "Why", 330), ("folder", "Location", 300)])
        self.tree.pack(fill="both", expand=True)
        self.tree.on_toggle = lambda _i: self.update_summary()
        self.tree.tree.bind("<Double-1>", lambda e: self.open_loc())

    def scan(self):
        roots = self.folders.get()
        if not roots:
            messagebox.showinfo(APP_NAME, "Add at least one folder to scan.")
            return
        s = self.app.settings
        o = junk.JunkOptions(**{k: v.get() for k, v in self.vars.items()},
                             deep_zip_check=s["deep_zip"], include_hidden=s["include_hidden"],
                             tagged=s["adult_tag"] if self.tagged.get() else "")
        w = self.app.worker

        def job():
            res = junk.scan_junk(roots, o, progress=lambda p, n: w.progress(f"Scanned {n:,} files - {p}"),
                                 cancelled=w.cancelled)
            if s["auto_review"] and res and not w.cancelled():
                w.progress("Smart review in progress...")
                self.app.engine().review_junk(res, lambda a, b: w.progress(f"Smart review {a}/{b}"))
            return res
        w.run("Scanning for junk...", job, self.show)

    def review(self):
        if not self.findings:
            messagebox.showinfo(APP_NAME, "Run a scan first.")
            return
        w = self.app.worker
        w.run("Smart review...", lambda: self.app.engine().review_junk(
            self.findings, lambda a, b: w.progress(f"Smart review {a}/{b}")) or self.findings, self.show)

    def show(self, findings):
        self.findings = findings
        self.tree.clear()
        order = {"delete": 0, "review": 1, "keep": 2, "": 3}
        for f in sorted(findings, key=lambda f: (order.get(f.ai_verdict, 3), f.category, -f.size)):
            self.tree.add({"name": os.path.basename(f.path) + (os.sep if f.is_dir else ""),
                           "category": f.category, "size": human_size(f.size) if not f.is_dir else "-",
                           "verdict": f.ai_verdict.title() or "-", "reason": f.ai_reason or f.reason,
                           "folder": os.path.dirname(f.path)},
                          obj=f, checked=f.selected, tags=(f.ai_verdict,))
        self.update_summary()
        self.app.set_status(f"Found {len(findings):,} problem items.")

    def update_summary(self):
        objs = self.tree.checked_objs()
        self.summary.config(text=f"{len(objs):,} selected  •  {human_size(sum(f.size for f in objs))}")

    def open_loc(self):
        sel = self.tree.selected_objs()
        if sel:
            open_in_explorer(sel[0].path)

    def delete(self):
        items = self.tree.checked_objs()
        if not items:
            messagebox.showinfo(APP_NAME, "Nothing is selected.")
            return
        risky = sum(1 for f in items if f.ai_verdict in ("review", "keep"))
        where = "the Recycle Bin (you can restore them)" if self.app.settings["recycle"] else "PERMANENTLY"
        msg = f"Delete {len(items):,} items ({human_size(sum(f.size for f in items))}) to {where}?"
        if risky:
            msg += f"\n\n⚠ {risky} of them were marked 'Review' or 'Keep' by the smart review."
        if not messagebox.askyesno(APP_NAME, msg, icon="warning"):
            return
        self.app.run_delete([f.path for f in items], lambda done: self.after_delete(done))

    def after_delete(self, done: set[str]):
        self.show([f for f in self.findings if f.path not in done])


class OrganizerTab(ttk.Frame):
    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=12)
        self.app = app
        s = app.settings
        self.plan: list[organizer.PlanItem] = []
        row = ttk.Frame(self)
        row.pack(fill="x")
        ttk.Label(row, text="Folder to tidy:").pack(side="left")
        self.folder = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Downloads"))
        ttk.Entry(row, textvariable=self.folder).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(row, text="Browse...", command=self.browse).pack(side="left")
        for name in ("Desktop", "Downloads", "Documents", "Pictures", "Videos"):
            ttk.Button(row, text=name, command=lambda n=name: self.folder.set(
                os.path.join(os.path.expanduser("~"), n))).pack(side="left", padx=2)

        box = ttk.LabelFrame(self, text=" How to sort ", padding=(10, 6))
        box.pack(fill="x", pady=(8, 2))
        r1 = ttk.Frame(box)
        r1.pack(fill="x")
        ttk.Label(r1, text="\U0001F9E0 Ollama model:").pack(side="left")
        self.ai_model = tk.StringVar(value=s["ollama_model"] or AUTO_MODEL)
        self.ai_cb = ttk.Combobox(r1, textvariable=self.ai_model, values=[AUTO_MODEL], width=26)
        self.ai_cb.pack(side="left", padx=6)
        self.ai_cb.bind("<<ComboboxSelected>>", lambda _e: self.save_opts())
        self.ai_cb.bind("<FocusOut>", lambda _e: self.save_opts())
        ttk.Button(r1, text="Detect / load on GPU", command=self.detect_models).pack(side="left")
        r2 = ttk.Frame(box)
        r2.pack(fill="x", pady=(4, 0))
        self.folders_v = tk.BooleanVar(value=s["org_folders"])
        self.fix_ext = tk.BooleanVar(value=s["org_fix_ext"])
        self.rename = tk.BooleanVar(value=s["org_rename"])
        for text, var in [("Sort subfolders", self.folders_v),
                          ("Add missing file extensions", self.fix_ext),
                          ("Rename unclear files and folders", self.rename)]:
            ttk.Checkbutton(r2, text=text, variable=var, command=self.save_opts).pack(side="left", padx=(0, 14))
        r3 = ttk.Frame(box)
        r3.pack(fill="x", pady=(4, 0))
        ttk.Label(r3, text="Adult content tag:").pack(side="left")
        self.tag = tk.StringVar(value=s["adult_tag"])
        e = ttk.Entry(r3, textvariable=self.tag, width=6)
        e.pack(side="left", padx=(4, 12))
        e.bind("<FocusOut>", lambda _e: self.save_opts())
        self.tag.trace_add("write", lambda *_: self.tag_names_cb.config(
            text=f"Add tag to file names (clip.mp4 \u2192 clip {self.tag.get().strip() or '18p'}.mp4)")
            if hasattr(self, "tag_names_cb") else None)
        ttk.Label(r3, text="Put tagged folders:").pack(side="left")
        rev = {v: k for k, v in sorter.PLACEMENTS.items()}
        self.place = tk.StringVar(value=rev.get(s["adult_place"], next(iter(sorter.PLACEMENTS))))
        pc = ttk.Combobox(r3, textvariable=self.place, values=list(sorter.PLACEMENTS), state="readonly", width=40)
        pc.pack(side="left", padx=(4, 14))
        pc.bind("<<ComboboxSelected>>", lambda _e: self.save_opts())
        r4 = ttk.Frame(box)
        r4.pack(fill="x", pady=(4, 0))
        self.tag_names = tk.BooleanVar(value=s["tag_names"])
        self.tag_names_cb = ttk.Checkbutton(
            r4, text=f"Add tag to file names (clip.mp4 \u2192 clip {s['adult_tag']}.mp4)",
            variable=self.tag_names, command=self.save_opts)
        self.tag_names_cb.pack(side="left", padx=(0, 14))
        ttk.Label(r4, text="Sensitivity:").pack(side="left")
        self.sens = tk.StringVar(value=s["sensitivity"])
        cb = ttk.Combobox(r4, textvariable=self.sens, values=list(sorter.SENSITIVITY), state="readonly", width=20)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.save_opts())
        self.model_lbl = ttk.Label(r1, text="Not loaded yet", foreground=MUTED)
        self.model_lbl.pack(side="left", padx=10)

        tb = toolbar(self)
        ttk.Button(tb, text="\U0001F50D Preview plan", style="Accent.TButton", command=self.preview).pack(side="left")
        ttk.Button(tb, text="Cancel", command=app.cancel).pack(side="left", padx=4)
        ttk.Button(tb, text="Undo last sort", command=self.undo).pack(side="left", padx=8)
        tb = toolbar(self)
        ttk.Button(tb, text="Change folder...", command=self.recategorize).pack(side="left", padx=4)
        ttk.Button(tb, text="Rename...", command=self.rename_item).pack(side="left", padx=2)
        ttk.Button(tb, text="All", command=lambda: self.tree.check_all(True)).pack(side="left", padx=2)
        ttk.Button(tb, text="None", command=lambda: self.tree.check_all(False)).pack(side="left", padx=2)
        ttk.Button(tb, text="\U0001F4C1 Organize now", style="Accent.TButton", command=self.apply).pack(side="right")
        ttk.Button(tb, text="\U0001F5D1 Delete tagged items", style="Danger.TButton",
                   command=self.delete_tagged).pack(side="right", padx=(0, 6))
        self.summary = ttk.Label(self, text="", foreground=MUTED)
        self.summary.pack(anchor="w", pady=(0, 4))

        self.tree = CheckTree(self, [("chk", "", 34), ("newname", "New name", 220), ("size", "Size", 80),
                                     ("why", "Why", 380), ("from", "Current name", 260)], tree_mode=True)
        self.tree.pack(fill="both", expand=True)
        self.tree.tree.heading("#0", text="Destination  /  item")
        self.tree.tree.column("#0", width=px(330))
        self.tree.tree.tag_configure("adult", foreground="#9333ea")
        self.tree.tree.tag_configure("off", foreground=MUTED)
        self.tree.tree.bind("<Double-1>", lambda e: self.recategorize())
        self.tree.on_toggle = lambda _i: self.update_summary()

    def save_opts(self):
        s = self.app.settings
        m = self.ai_model.get().strip()
        s.update(ollama_model="" if m in ("", AUTO_MODEL) else m, org_folders=self.folders_v.get(), org_fix_ext=self.fix_ext.get(),
                 org_rename=self.rename.get(), adult_tag=self.tag.get().strip() or "18p",
                 adult_place=sorter.PLACEMENTS.get(self.place.get(), "sub"), sensitivity=self.sens.get(),
                 tag_names=self.tag_names.get())
        save_settings(s)

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.folder.get())
        if d:
            self.folder.set(os.path.normpath(d))

    def preview(self):
        folder = self.folder.get().strip()
        if not os.path.isdir(folder):
            messagebox.showerror(APP_NAME, "That folder doesn't exist.")
            return
        if is_protected(folder):
            messagebox.showerror(APP_NAME, "That's a protected system folder.")
            return
        self.save_opts()
        s = self.app.settings
        w = self.app.worker

        def job():
            plan = organizer.build_plan(folder, skip_shortcuts=s["skip_shortcuts"],
                                        include_folders=s["org_folders"])
            if not plan:
                return plan, ""
            w.progress("Connecting to the local AI (Ollama)...")
            b = brain.OllamaBrain(s["ollama_model"], s.get("ollama_host", brain.DEFAULT_HOST))
            ds = sorter.AISorter(b, tag=s["adult_tag"], place=s["adult_place"], tag_names=s["tag_names"],
                                 sensitivity=s["sensitivity"], fix_extensions=s["org_fix_ext"],
                                 rename_meaningless=s["org_rename"])
            ds.run(plan, progress=lambda t, n: w.progress(t), cancelled=w.cancelled)
            return plan, ds.model_status

        def failed(e):
            self.model_lbl.config(text="Local AI not available", foreground=BAD)
            messagebox.showerror(APP_NAME, f"{e}\n\nThe organizer uses only your local AI model - nothing is "
                                           "sorted without it.\n\nSetup (one time):\n"
                                           "1. Install Ollama (ollama.com)\n"
                                           "2. In a terminal:  ollama pull qwen3.5\n"
                                           "3. Click 'Detect / load on GPU'.")
        w.run("Building plan...", job, self.show_result, failed)

    def detect_models(self):
        s = self.app.settings
        self.save_opts()

        def job():
            b = brain.OllamaBrain(s["ollama_model"], s.get("ollama_host", brain.DEFAULT_HOST))
            names = b.models()
            b.load()
            return names, b

        def done(res):
            names, b = res
            self.ai_cb["values"] = [AUTO_MODEL] + names
            self.model_lbl.config(text=b.status, foreground=GOOD if b.gpu_share >= 0.99 else WARN)
            self.app.set_status(f"Local AI ready: {b.status}")

        def failed(e):
            self.model_lbl.config(text=str(e)[:90], foreground=BAD)
            messagebox.showerror(APP_NAME, str(e))
        self.app.worker.run("Loading the local AI model on the GPU...", job, done, failed)

    def show_result(self, res):
        plan, status = res
        if status:
            self.model_lbl.config(text=status, foreground=GOOD if " on GPU " in status else WARN)
        self.show(plan)

    @staticmethod
    def pretty(cat: str) -> str:
        return "  ›  ".join(organizer.category_parts(cat))

    def show(self, plan):
        self.plan = plan
        self.tree.clear()
        by_cat: dict[str, list] = {}
        for p in plan:
            by_cat.setdefault("/".join(organizer.category_parts(p.category)), []).append(p)
        tag = self.app.settings["adult_tag"]
        def twin_key(c: str):
            # "Videos/Anime" sorts directly before "Videos/Anime 18p" (and "Videos" before "Videos 18p")
            parts = []
            for part in c.split("/"):
                tagged = part == tag or part.endswith(" " + tag)
                parts.append((part[: -len(tag)].strip().lower() if tagged else part.lower(), tagged))
            return (not any(i.include for i in by_cat[c]), c.startswith("Other"), parts)
        for cat in sorted(by_cat, key=twin_key):
            items = by_cat[cat]
            exists = os.path.isdir(os.path.join(self.folder.get(), *cat.split("/")))
            g = self.tree.add({"size": human_size(sum(i.size for i in items)),
                               "why": f"{len(items)} item{'s' if len(items) != 1 else ''} • "
                                      f"{'existing folder' if exists else 'new folder'}"},
                              text=f"\U0001F4C1 {self.pretty(cat)}",
                              tags=("group", "adult") if any(i.adult for i in items) else ("group",))
            for i in sorted(items, key=lambda i: (not i.is_dir, i.name.lower())):
                tags = ("adult",) if i.adult else ("off",) if not i.include else ()
                self.tree.add({"newname": i.new_name or "", "size": human_size(i.size),
                               "why": i.reason or {"ai": "Smart engine", "user": "You"}.get(i.source, "File type"),
                               "from": i.name}, obj=i, checked=i.include, parent=g,
                              text=("\U0001F4C2 " if i.is_dir else "") + (i.new_name or i.name), tags=tags)
        self.update_summary()
        if not plan:
            self.app.set_status("Nothing to organize here - it's already tidy!")

    def update_summary(self):
        for iid, obj in self.tree.objs.items():
            obj.include = iid in self.tree.checked
        sel = [p for p in self.plan if p.include]
        cats = {p.category for p in sel}
        adult = sum(1 for p in sel if p.adult)
        self.summary.config(text=f"{len(sel):,} items → {len(cats)} folders" +
                            (f" • {adult} tagged {self.app.settings['adult_tag']}" if adult else ""))

    def delete_tagged(self):
        tag = self.app.settings["adult_tag"]
        items = [p for p in self.plan if p.adult and p.include]
        if not items:
            messagebox.showinfo(APP_NAME, f"No {tag} items in this plan. Run Preview plan first.")
            return
        size = sum(p.size for p in items)
        ans = messagebox.askyesnocancel(
            APP_NAME, f"Delete {len(items):,} items tagged {tag} ({human_size(size)})?\n\n"
                      "Yes = move to the Recycle Bin (you can still restore them)\n"
                      "No = delete permanently (cannot be undone)\nCancel = keep them", icon="warning")
        if ans is None:
            return
        if ans is False and not messagebox.askyesno(APP_NAME, f"Permanently delete {len(items):,} items? "
                                                              "This cannot be undone.", icon="warning"):
            return

        def after(done: set[str]):
            self.show([p for p in self.plan if p.src not in done])
        self.app.run_delete([p.src for p in items], after, permanent=not ans)

    def recategorize(self):
        items = self.tree.selected_objs()
        if not items:
            messagebox.showinfo(APP_NAME, "Select one or more items first (Ctrl+click for several).")
            return
        cats = sorted({p.category for p in self.plan})
        new = simpledialog.askstring(APP_NAME, "Move selected items to folder.\nUse / for sub-folders, e.g. "
                                     "Videos/Movies\n\nIn this plan: " + ", ".join(cats[:10]) +
                                     ("..." if len(cats) > 10 else ""), initialvalue=items[0].category)
        if new and new.strip():
            tag = self.app.settings["adult_tag"]
            for i in items:
                i.category, i.source = new.strip(), "user"
                i.adult = i.adult if tag in new else ""
            self.show(self.plan)

    def rename_item(self):
        items = self.tree.selected_objs()
        if len(items) != 1:
            messagebox.showinfo(APP_NAME, "Select exactly one item to rename.")
            return
        it = items[0]
        new = simpledialog.askstring(APP_NAME, f"New name for:\n{it.name}\n\n(leave empty to keep the current name)",
                                     initialvalue=it.new_name or it.name)
        if new is not None:
            new = new.strip()
            it.new_name = "" if not new or new == it.name else new
            it.source = "user"
            self.show(self.plan)

    def apply(self):
        sel = [p for p in self.plan if p.include]
        if not sel:
            messagebox.showinfo(APP_NAME, "Preview a plan first.")
            return
        cats = {p.category for p in sel}
        renames = sum(1 for p in sel if p.new_name)
        dirs = sum(1 for p in sel if p.is_dir)
        if not messagebox.askyesno(APP_NAME, f"Move {len(sel) - dirs:,} files" +
                                   (f" and {dirs} folders" if dirs else "") + f" into {len(cats)} folders" +
                                   (f", renaming {renames}" if renames else "") +
                                   "?\n\nYou can undo this afterwards."):
            return
        folder = self.folder.get()
        w = self.app.worker

        def done(res):
            moved, errors, _log = res
            msg = f"Organized {moved:,} items."
            if errors:
                msg += f"\n\n{len(errors)} could not be moved (in use?):\n" + "\n".join(errors[:10])
            messagebox.showinfo(APP_NAME, msg)
            self.show([])
        w.run("Organizing...", lambda: organizer.apply_plan(
            folder, sel, lambda n, i: w.progress(f"Moving {i}/{len(sel)}: {n}")), done)

    def undo(self):
        logs = organizer.list_undo_logs()
        if not logs:
            messagebox.showinfo(APP_NAME, "Nothing to undo.")
            return
        data = json.loads(logs[0].read_text(encoding="utf-8"))
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(data["time"]))
        if not messagebox.askyesno(APP_NAME, f"Undo organizing '{data['folder']}' from {when}?\n"
                                             f"{len(data['moves'])} items will be moved back."):
            return
        restored, errors = organizer.undo(logs[0])
        messagebox.showinfo(APP_NAME, f"Restored {restored:,} items." +
                            (f"\n{len(errors)} errors." if errors else ""))


class DuplicatesTab(ttk.Frame):
    TYPES = {"All files": None,
             "Images": organizer.CATEGORIES["Images"],
             "Videos": organizer.CATEGORIES["Videos"],
             "Music": organizer.CATEGORIES["Music"],
             "Documents": organizer.CATEGORIES["Documents"] | organizer.CATEGORIES["PDFs"] |
             organizer.CATEGORIES["Spreadsheets"] | organizer.CATEGORIES["Presentations"],
             "Archives & installers": organizer.CATEGORIES["Archives"] | organizer.CATEGORIES["Installers"] |
             organizer.CATEGORIES["Disk Images"]}
    SIZES = {"Any size": 1, "> 100 KB": 100 * 1024, "> 1 MB": 1024 ** 2, "> 10 MB": 10 * 1024 ** 2,
             "> 100 MB": 100 * 1024 ** 2}
    RULES = {"Smart (keep the original)": "smart", "Keep oldest": "oldest", "Keep newest": "newest",
             "Keep shortest path": "shortest"}

    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=12)
        self.app = app
        self.groups: list[duplicates.DupGroup] = []
        ttk.Label(self, text="Folders to search for duplicates:").pack(anchor="w")
        self.folders = FolderList(self, user_folders())
        self.folders.pack(fill="x", pady=4)
        opt = ttk.Frame(self)
        opt.pack(fill="x")
        self.type_var = tk.StringVar(value="All files")
        self.size_var = tk.StringVar(value="> 100 KB")
        self.rule_var = tk.StringVar(value="Smart (keep the original)")
        for lbl, var, vals in [("Type:", self.type_var, self.TYPES), ("Size:", self.size_var, self.SIZES),
                               ("Keep:", self.rule_var, self.RULES)]:
            ttk.Label(opt, text=lbl).pack(side="left", padx=(0, 4))
            cb = ttk.Combobox(opt, textvariable=var, values=list(vals), state="readonly", width=15 if var is self.size_var else 24)
            cb.pack(side="left", padx=(0, 12))
        self.rule_var.trace_add("write", lambda *_: self.reapply_rule())

        tb = toolbar(self)
        ttk.Button(tb, text="\U0001F50D Find duplicates", style="Accent.TButton", command=self.scan).pack(side="left")
        ttk.Button(tb, text="Cancel", command=app.cancel).pack(side="left", padx=4)
        ttk.Button(tb, text="Open location", command=self.open_loc).pack(side="left", padx=4)
        ttk.Button(tb, text="\U0001F5D1 Delete checked copies", style="Danger.TButton",
                   command=self.delete).pack(side="right")
        self.summary = ttk.Label(self, text="", foreground=MUTED)
        self.summary.pack(anchor="w", pady=(0, 4))
        ttk.Label(self, text="Checked = will be deleted.  Unchecked (green) = the copy that is kept. "
                             "At least one copy of every file is always kept.", foreground=MUTED).pack(anchor="w")
        self.tree = CheckTree(self, [("chk", "", 34), ("size", "Size", 90), ("modified", "Modified", 130),
                                     ("path", "Path", 600)], tree_mode=True)
        self.tree.tree.heading("#0", text="Group / file")
        self.tree.pack(fill="both", expand=True)
        self.tree.on_toggle = lambda _i: self.refresh_marks()
        self.tree.tree.bind("<Double-1>", lambda e: self.open_loc())

    def scan(self):
        roots = self.folders.get()
        if not roots:
            messagebox.showinfo(APP_NAME, "Add at least one folder.")
            return
        exts = self.TYPES[self.type_var.get()]
        min_size = self.SIZES[self.size_var.get()]
        w = self.app.worker

        def job():
            g = duplicates.find_duplicates(roots, min_size=min_size, extensions=exts,
                                           include_hidden=self.app.settings["include_hidden"],
                                           progress=lambda t, n: w.progress(t), cancelled=w.cancelled)
            duplicates.choose_keepers(g, self.RULES[self.rule_var.get()])
            return g
        w.run("Finding duplicates...", job, self.show)

    def reapply_rule(self):
        if self.groups:
            duplicates.choose_keepers(self.groups, self.RULES[self.rule_var.get()])
            self.show(self.groups)

    def show(self, groups):
        self.groups = groups
        self.tree.clear()
        for g in groups:
            gid = self.tree.add({"size": human_size(g.size),
                                 "path": f"{len(g.files)} identical copies • {human_size(g.wasted)} wasted"},
                                text=os.path.basename(g.files[0].path), tags=("group",))
            for f in g.files:
                self.tree.add({"size": human_size(f.size),
                               "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.mtime)),
                               "path": f.path}, obj=f, checked=not f.keep, parent=gid,
                              text="KEEP" if f.keep else "copy", tags=("keep",) if f.keep else ("delete",))
        self.refresh_marks()
        total = sum(g.wasted for g in groups)
        self.app.set_status(f"{len(groups):,} duplicate groups • {human_size(total)} can be freed.")

    def refresh_marks(self):
        for iid, f in self.tree.objs.items():
            on = iid in self.tree.checked
            self.tree.tree.item(iid, text="copy" if on else "KEEP", tags=("delete",) if on else ("keep",))
        objs = self.tree.checked_objs()
        self.summary.config(text=f"{len(objs):,} copies • {human_size(sum(f.size for f in objs))}")

    def open_loc(self):
        sel = self.tree.selected_objs()
        if sel:
            open_in_explorer(sel[0].path)

    def delete(self):
        checked = {id(f) for f in self.tree.checked_objs()}
        to_delete, blocked = [], 0
        for g in self.groups:
            dels = [f for f in g.files if id(f) in checked]
            if len(dels) == len(g.files):   # safety: never delete every copy
                blocked += 1
                dels = dels[1:]
            to_delete += dels
        if not to_delete:
            messagebox.showinfo(APP_NAME, "Nothing is checked.")
            return
        where = "the Recycle Bin" if self.app.settings["recycle"] else "PERMANENTLY"
        msg = f"Delete {len(to_delete):,} duplicate copies ({human_size(sum(f.size for f in to_delete))}) to {where}?"
        if blocked:
            msg += f"\n\n{blocked} group(s) had every copy checked - one copy of each will be kept."
        if messagebox.askyesno(APP_NAME, msg, icon="warning"):
            self.app.run_delete([f.path for f in to_delete], self.after_delete)

    def after_delete(self, done: set[str]):
        groups = []
        for g in self.groups:
            g.files = [f for f in g.files if f.path not in done]
            if len(g.files) > 1:
                groups.append(g)
        self.show(groups)


class SystemTab(ttk.Frame):
    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=12)
        self.app = app
        self.locs = system_clean.default_locations() if IS_WINDOWS else \
            [l for l in system_clean.default_locations() if l.key == "user_temp"]
        self.rb_size = self.rb_count = 0
        ttk.Label(self, text="Cleaning permanently deletes selected items, including any selected Recycle Bin contents. "
                             "Files in use are skipped.", foreground=BAD, wraplength=px(810)).pack(anchor="w")
        tb = toolbar(self)
        ttk.Button(tb, text="\U0001F50D Scan", style="Accent.TButton", command=self.scan).pack(side="left")
        ttk.Button(tb, text="Defaults", command=self.defaults).pack(side="left", padx=4)
        ttk.Button(tb, text="All", command=lambda: self.tree.check_all(True)).pack(side="left", padx=2)
        ttk.Button(tb, text="None", command=lambda: self.tree.check_all(False)).pack(side="left", padx=2)
        ttk.Button(tb, text="\U0001F9F9 Clean selected", style="Danger.TButton", command=self.clean).pack(side="right")
        self.summary = ttk.Label(self, text="", foreground=MUTED)
        self.summary.pack(anchor="w", pady=(0, 4))
        self.tree = CheckTree(self, [("chk", "", 34), ("name", "Item", 260), ("size", "Size", 90),
                                     ("count", "Files", 70), ("admin", "Needs admin", 90),
                                     ("desc", "Details", 420)])
        self.tree.pack(fill="both", expand=True)
        self.tree.on_toggle = lambda _i: self.update_summary()
        self.RB = object()
        self.show()

    def defaults(self):
        for iid, obj in self.tree.objs.items():
            self.tree.set_checked(iid, obj is self.RB or obj.default)
        self.update_summary()

    def show(self):
        prev = {id(o): (iid in self.tree.checked) for iid, o in self.tree.objs.items()}
        self.tree.clear()
        admin = is_admin()
        if IS_WINDOWS:
            self.tree.add({"name": "\U0001F5D1 Recycle Bin", "size": human_size(self.rb_size),
                           "count": f"{self.rb_count:,}", "admin": "No", "desc": "Everything you already deleted"},
                          obj=self.RB, checked=prev.get(id(self.RB), True))
        for loc in self.locs:
            need = loc.admin and not admin
            self.tree.add({"name": loc.name, "size": human_size(loc.size), "count": f"{len(loc.files):,}",
                           "admin": ("Yes ⚠" if need else "Yes") if loc.admin else "No",
                           "desc": loc.description}, obj=loc,
                          checked=prev.get(id(loc), loc.default), tags=("review",) if need else ())
        self.update_summary()

    def update_summary(self):
        total = 0
        for o in self.tree.checked_objs():
            total += self.rb_size if o is self.RB else o.size
        self.summary.config(text=f"Selected: {human_size(total)}")

    def scan(self, then_clean=False):
        w = self.app.worker

        def job():
            system_clean.scan_locations(self.locs, progress=lambda t, n: w.progress(t), cancelled=w.cancelled)
            self.rb_size, self.rb_count = system_clean.recycle_bin_info()

        def done(_):
            self.show()
            total = sum(l.size for l in self.locs) + self.rb_size
            self.app.set_status(f"Found {human_size(total)} of system junk.")
            if then_clean:
                self.clean()
        w.run("Scanning system junk...", job, done)

    def clean(self):
        sel = self.tree.checked_objs()
        if not sel:
            messagebox.showinfo(APP_NAME, "Nothing selected.")
            return
        if all(o is not self.RB and not o.files for o in sel) and not (self.RB in sel and self.rb_count):
            messagebox.showinfo(APP_NAME, "Nothing to clean - run a scan first (or it's already clean).")
            return
        total = sum(self.rb_size if o is self.RB else o.size for o in sel)
        if not messagebox.askyesno(APP_NAME, f"Permanently clean {human_size(total)} of junk?\n\n"
                                             "Tip: close your browsers first so their caches can be cleared."):
            return
        w = self.app.worker

        def job():
            freed = deleted = skipped = 0
            for o in sel:
                if o is self.RB:
                    w.progress("Emptying Recycle Bin...")
                    if system_clean.empty_recycle_bin():
                        freed += self.rb_size
                    continue
                d, f, s = system_clean.clean_location(o, progress=lambda t, n: w.progress(t))
                deleted, freed, skipped = deleted + d, freed + f, skipped + s
            self.rb_size, self.rb_count = system_clean.recycle_bin_info()
            return deleted, freed, skipped

        def done(res):
            deleted, freed, skipped = res
            self.show()
            self.app.tabs[0].refresh()
            messagebox.showinfo(APP_NAME, f"Freed {human_size(freed)}  ({deleted:,} files removed)." +
                                (f"\n{skipped:,} files were in use and skipped - that's normal." if skipped else ""))
        w.run("Cleaning...", job, done)


class SettingsTab(ttk.Frame):
    def __init__(self, nb, app: "App"):
        super().__init__(nb, padding=16)
        self.app = app
        s = app.settings
        ttk.Label(self, text="Interface size", style="H2.TLabel").pack(anchor="w")
        zrow = ttk.Frame(self)
        zrow.pack(anchor="w", pady=(4, 16))
        cur = min(ZOOM_LEVELS, key=lambda k: abs(ZOOM_LEVELS[k] - float(s.get("ui_zoom", 1.25))))
        self.zoom = tk.StringVar(value=cur)
        ttk.Combobox(zrow, textvariable=self.zoom, values=list(ZOOM_LEVELS), state="readonly",
                     width=18).pack(side="left")
        ttk.Button(zrow, text="Apply (restarts app)", command=self.apply_zoom).pack(side="left", padx=8)
        ttk.Label(zrow, text="Text, buttons and lists get bigger. Shortcut: Ctrl + / Ctrl -",
                  foreground=MUTED).pack(side="left")

        ttk.Label(self, text="Local AI (Ollama on this PC's GPU)", style="H2.TLabel").pack(anchor="w")
        ttk.Label(self, text="The organizer is sorted 100% by this local model (e.g. Qwen 3.5). "
                             "Install once:  ollama pull qwen3.5", foreground=MUTED).pack(anchor="w", padx=24)
        row = ttk.Frame(self)
        row.pack(anchor="w", padx=24, pady=4)
        ttk.Label(row, text="Ollama address:").pack(side="left")
        self.host = tk.StringVar(value=s.get("ollama_host", brain.DEFAULT_HOST))
        he = ttk.Entry(row, textvariable=self.host, width=28)
        he.pack(side="left", padx=6)
        he.bind("<FocusOut>", lambda e: self.save())
        row = ttk.Frame(self)
        row.pack(anchor="w", padx=24, pady=4)
        ttk.Label(row, text="Model:").pack(side="left", padx=(10, 0))
        self.model = tk.StringVar(value=s["ollama_model"] or AUTO_MODEL)
        self.model_cb = ttk.Combobox(row, textvariable=self.model, values=[AUTO_MODEL], width=26)
        self.model_cb.pack(side="left", padx=6)
        self.model_cb.bind("<<ComboboxSelected>>", lambda e: self.save())
        self.model_cb.bind("<FocusOut>", lambda e: self.save())
        ttk.Button(row, text="Detect local models", command=self.detect).pack(side="left")
        ttk.Label(self, text="Only this PC or your home network is allowed - no data ever goes to the internet.",
                  foreground=MUTED).pack(anchor="w", padx=24)
        self.engine = tk.StringVar(value=s["engine"])
        ttk.Label(self, text="Junk Finder review:").pack(anchor="w", padx=24, pady=(8, 0))
        ttk.Radiobutton(self, text="Built-in safety rules (instant)", variable=self.engine, value="builtin",
                        command=self.save).pack(anchor="w", padx=40)
        ttk.Radiobutton(self, text="Also ask the local AI model", variable=self.engine, value="ollama",
                        command=self.save).pack(anchor="w", padx=40)

        ttk.Label(self, text="Safety", style="H2.TLabel").pack(anchor="w", pady=(18, 0))
        self.bools = {}
        for key, label in [
            ("recycle", "Send deleted user files to the Recycle Bin (recommended - lets you restore mistakes)"),
            ("auto_review", "Run the smart review automatically after every junk scan"),
            ("include_hidden", "Include hidden files and folders in scans"),
            ("deep_zip", "Deep-check archives and Office files (slower, finds more corruption)"),
            ("skip_shortcuts", "Organizer: leave shortcuts (.lnk/.url) where they are"),
        ]:
            v = tk.BooleanVar(value=s[key])
            self.bools[key] = v
            ttk.Checkbutton(self, text=label, variable=v, command=self.save).pack(anchor="w", pady=2)
        ttk.Label(self, text=f"\n{APP_NAME} {__version__}  •  Settings: {SETTINGS_FILE}", wraplength=px(810),
                  foreground=MUTED).pack(anchor="w")

    def apply_zoom(self):
        self.app.settings["ui_zoom"] = ZOOM_LEVELS[self.zoom.get()]
        save_settings(self.app.settings)
        if self.app.worker.busy:
            messagebox.showinfo(APP_NAME, "Saved - the new size applies next time you open Space Finder.")
            return
        self.app.restart()

    def detect(self):
        self.save()
        try:
            models = brain.OllamaBrain(host=self.host.get()).models()
        except brain.BrainError as e:
            messagebox.showwarning(APP_NAME, f"{e}\n\nInstall Ollama, then (one time) run:  ollama pull qwen3.5")
            return
        self.model_cb["values"] = [AUTO_MODEL] + models
        messagebox.showinfo(APP_NAME, f"Found {len(models)} local model(s):\n" + "\n".join(models) if models else
                            "Ollama is running but has no models. Run:  ollama pull qwen3.5")

    def save(self):
        s = self.app.settings
        s["engine"] = self.engine.get()
        try:
            s["ollama_host"] = brain.check_host(self.host.get())
        except brain.BrainError as e:
            messagebox.showerror(APP_NAME, str(e))
            self.host.set(s.get("ollama_host", brain.DEFAULT_HOST))
        m = self.model.get().strip()
        s["ollama_model"] = "" if m in ("", AUTO_MODEL) else m
        for k, v in self.bools.items():
            s[k] = v.get()
        save_settings(s)


# ======================================================================================
# Main window
# ======================================================================================

class App(tk.Tk):
    def __init__(self):
        enable_dpi_awareness()
        super().__init__()
        self.settings = load_settings()
        self._apply_scale()
        self.title(f"{APP_NAME} {__version__} - offline disk cleaner & organizer")
        self._size_window()
        self.configure(bg=BG)
        self._style()

        header = tk.Frame(self, bg=INK)
        header.pack(fill="x")
        logo = tk.Canvas(header, width=px(30), height=px(30), bg=INK, highlightthickness=0)
        logo.pack(side="left", padx=(px(18), px(8)))
        logo.create_oval(px(2), px(2), px(21), px(21), outline=MINT, width=px(3))
        logo.create_line(px(19), px(19), px(27), px(27), fill=MINT, width=px(4), capstyle="round")
        tk.Label(header, text=APP_NAME, bg=INK, fg=CARD,
                 font=("Segoe UI", 15, "bold")).pack(side="left", pady=px(9))
        tk.Label(header, text="Offline  •  " + __version__, bg=INK, fg=MINT,
                 font=("Segoe UI", 10, "bold")).pack(side="right", padx=px(18))

        status = ttk.Frame(self, padding=(px(14), px(5)))
        status.pack(fill="x", side="bottom")
        self.pbar = ttk.Progressbar(status, mode="indeterminate", length=px(180))
        self.pbar.pack(side="right")
        self.status = ttk.Label(status, text="Ready", foreground=MUTED)
        self.status.pack(side="left", fill="x", expand=True)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.worker = Worker(self)
        self.tabs = []
        for title, cls in [("Dashboard", DashboardTab), ("Junk Finder", JunkTab),
                           ("File Organizer", OrganizerTab), ("Duplicates", DuplicatesTab),
                           ("System Cleaner", SystemTab), ("Settings", SettingsTab)]:
            viewport = TabViewport(self.nb, self, cls)
            self.nb.add(viewport, text=title)
            self.tabs.append(viewport.page)
        self.tab_titles = [self.nb.tab(i, "text") for i in range(len(self.tabs))]
        self.compact_tabs = False
        self.nb.bind("<Configure>", self._resize_tabs)
        self.bind("<MouseWheel>", self._scroll_page, add="+")
        for seq, step in (("<Control-plus>", 1), ("<Control-equal>", 1), ("<Control-KP_Add>", 1),
                          ("<Control-minus>", -1), ("<Control-KP_Subtract>", -1)):
            self.bind_all(seq, lambda e, d=step: self.change_zoom(d))

    def _resize_tabs(self, event):
        compact = event.width < px(700)
        if compact != self.compact_tabs:
            self.compact_tabs = compact
            short = ("Home", "Junk", "Sort", "Copies", "Clean", "Settings")
            for i, label in enumerate(short if compact else self.tab_titles):
                self.nb.tab(i, text=label)

    def _scroll_page(self, event):
        if isinstance(event.widget, (tk.Listbox, ttk.Treeview, ttk.Combobox, tk.Text)):
            return
        viewport = self.nametowidget(self.nb.select())
        if viewport.vertical.winfo_ismapped():
            viewport.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def change_zoom(self, direction: int):
        levels = sorted(ZOOM_LEVELS.values())
        cur = float(self.settings.get("ui_zoom", 1.25))
        idx = min(range(len(levels)), key=lambda i: abs(levels[i] - cur))
        new = levels[max(0, min(len(levels) - 1, idx + direction))]
        if new == cur:
            return
        name = next(k for k, v in ZOOM_LEVELS.items() if v == new)
        if self.worker.busy:
            return
        if messagebox.askyesno(APP_NAME, f"Change interface size to {name}?\nThe app will restart."):
            self.settings["ui_zoom"] = new
            save_settings(self.settings)
            self.restart()

    def _apply_scale(self):
        global UI_SCALE
        try:
            zoom = float(self.settings.get("ui_zoom", 1.25))
        except (TypeError, ValueError):
            zoom = 1.25
        zoom = min(max(zoom, 0.75), 2.5)
        dpi = self.winfo_fpixels("1i") or 96.0
        UI_SCALE = dpi / 96.0 * zoom
        # point-sized fonts follow tk scaling (pixels per point)
        self.tk.call("tk", "scaling", dpi * zoom / 72.0)
        family = "Segoe UI" if IS_WINDOWS else None
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont",
                     "TkCaptionFont", "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont"):
            try:
                f = tkfont.nametofont(name)
                f.configure(size=10, **({"family": family} if family else {}))
            except tk.TclError:
                pass
        self.option_add("*TCombobox*Listbox.font", "TkDefaultFont")

    def _size_window(self):
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = px(1180), px(760)
        self.minsize(min(px(900), sw - 40), min(px(560), sh - 80))
        if w > sw * 0.95 or h > sh * 0.9:
            w, h = int(sw * 0.95), int(sh * 0.88)
            self.geometry(f"{w}x{h}+{(sw - w) // 2}+10")
            if IS_WINDOWS:
                self.after(50, lambda: self.state("zoomed"))
        else:
            self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(10, (sh - h) // 3)}")

    def restart(self):
        """Relaunch the app (keeps admin rights) - used after changing the interface size."""
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + sys.argv[1:]
        else:
            cmd = [sys.executable] + sys.argv
        try:
            subprocess.Popen(cmd, close_fds=True)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Couldn't restart automatically: {e}\nPlease reopen the app.")
            return
        self.destroy()

    def _style(self):
        st = ttk.Style(self)
        if "clam" in st.theme_names():
            st.theme_use("clam")
        family = tkfont.nametofont("TkDefaultFont").actual("family")
        bold = (family, 10, "bold")
        st.configure(".", font=(family, 10), foreground=INK, background=BG, bordercolor=BORDER)
        for name in ("TFrame", "TLabel", "TCheckbutton", "TRadiobutton", "TLabelframe"):
            st.configure(name, background=BG)
        st.configure("TLabelframe.Label", background=BG, font=bold)
        st.configure("H2.TLabel", font=(family, 14, "bold"))
        st.configure("Bold.TLabel", font=bold)
        st.configure("Card.TFrame", background=CARD, relief="solid", borderwidth=1,
                     bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD)
        st.configure("CardTitle.TLabel", background=CARD, font=(family, 12, "bold"))
        st.configure("CardSub.TLabel", background=CARD, foreground=MUTED)
        st.configure("TNotebook", background=INK, borderwidth=0, tabmargins=(px(10), 0, 0, 0))
        st.configure("TNotebook.Tab", font=bold, padding=(px(10), px(7)),
                     background=INK, foreground="#d7e4ed", bordercolor=INK, lightcolor=INK, darkcolor=INK)
        st.map("TNotebook.Tab", background=[("selected", BG), ("active", "#28455e")],
               foreground=[("selected", ACCENT), ("active", CARD)],
               lightcolor=[("selected", BG)], darkcolor=[("selected", BG)])
        st.configure("TButton", padding=(px(8), px(5)), width=0, anchor="center")
        for name, fill, fg, hover, edge in [
            ("TButton", CARD, INK, "#e2eff5", BORDER),
            ("Accent.TButton", ACCENT, CARD, "#045552", ACCENT),
            ("Danger.TButton", "#fff2f3", BAD, "#ffdee3", "#efb9c0"),
        ]:
            st.configure(name, background=fill, foreground=fg, bordercolor=edge,
                         lightcolor=fill, darkcolor=fill, relief="flat")
            st.map(name, foreground=[("disabled", MUTED)],
                   background=[("disabled", BG), ("pressed", hover), ("active", hover)],
                   bordercolor=[("focus", "#398ad6"), ("active", fg if fill != ACCENT else MINT)])
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        st.configure("Treeview", rowheight=line + px(10), fieldbackground=CARD, background=CARD)
        st.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", CARD)])
        st.configure("Treeview.Heading", font=bold, padding=(px(2), px(5)), background="#e4edf4")
        for name, color in [("Horizontal.TProgressbar", ACCENT), ("Low.Horizontal.TProgressbar", BAD)]:
            st.configure(name, background=color, lightcolor=color, darkcolor=color,
                         troughcolor="#e3ebf2", borderwidth=0, thickness=px(9))

    # ---- helpers used by tabs ----
    def engine(self):
        if self.settings["engine"] == "ollama":
            return ai.LocalLLM(self.settings["ollama_model"], self.settings.get("ollama_host", brain.DEFAULT_HOST))
        return ai.SmartEngine()

    def goto(self, idx: int):
        self.nb.select(idx)

    def cancel(self):
        self.worker.cancel_flag.set()
        self.set_status("Cancelling...")

    def set_status(self, text: str):
        self.status.config(text=text if len(text) < 160 else text[:157] + "...")

    def set_busy(self, busy: bool, label: str = ""):
        if busy:
            self.pbar.start(12)
            self.set_status(label)
            self.config(cursor="watch")
        else:
            self.pbar.stop()
            self.config(cursor="")

    def run_delete(self, paths: list[str], on_done, permanent: bool | None = None):
        if permanent is None:
            permanent = not self.settings["recycle"]
        w = self.worker

        def job():
            done, errors = set(), []
            for i, p in enumerate(paths, 1):
                if w.cancelled():
                    break
                try:
                    delete_path(p, permanent=permanent)
                    done.add(p)
                except Exception as e:
                    errors.append(f"{os.path.basename(p)}: {e}")
                if i % 20 == 0:
                    w.progress(f"Deleting {i:,}/{len(paths):,}...")
            return done, errors

        def finished(res):
            done, errors = res
            msg = f"Deleted {len(done):,} items."
            if errors:
                msg += f"\n\n{len(errors)} could not be deleted:\n" + "\n".join(errors[:8])
            messagebox.showinfo(APP_NAME, msg)
            self.tabs[0].refresh()
            on_done(done)
        w.run("Deleting...", job, finished)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
