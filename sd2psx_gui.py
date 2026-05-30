#!/usr/bin/env python3
"""
sd2psx_gui.py
Graphical interface for the SD2PSX USB live data bridge.
Requires: pip install pyserial tkinter (tkinter is stdlib on most platforms)
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import time
import os
import queue

from sd2psx_bridge import (
    SD2PSXBridge, BridgeError, BridgeBusy,
    PS1_CARD_SIZE, PS2_CARD_SIZE, find_device
)


# ── Theme ─────────────────────────────────────────────────────────────────────

BG          = "#0D0D0F"
BG_PANEL    = "#141417"
BG_INPUT    = "#1C1C20"
ACCENT      = "#00D4FF"
ACCENT_DIM  = "#006680"
SUCCESS     = "#00FF8C"
WARNING     = "#FFB800"
ERROR       = "#FF3B3B"
TEXT        = "#E8E8EC"
TEXT_DIM    = "#5A5A6A"
BORDER      = "#2A2A32"

FONT_MONO   = ("JetBrains Mono", 10) if os.name != "nt" else ("Consolas", 10)
FONT_LABEL  = ("JetBrains Mono", 9)  if os.name != "nt" else ("Consolas", 9)
FONT_TITLE  = ("JetBrains Mono", 13, "bold") if os.name != "nt" else ("Consolas", 13, "bold")
FONT_SMALL  = ("JetBrains Mono", 8)  if os.name != "nt" else ("Consolas", 8)


# ── Log widget ────────────────────────────────────────────────────────────────

class LogView(tk.Text):
    def __init__(self, parent, **kwargs):
        super().__init__(
            parent,
            bg=BG, fg=TEXT,
            font=FONT_SMALL,
            relief="flat",
            bd=0,
            state="disabled",
            wrap="word",
            insertbackground=ACCENT,
            selectbackground=ACCENT_DIM,
            **kwargs,
        )
        self.tag_config("ok",      foreground=SUCCESS)
        self.tag_config("err",     foreground=ERROR)
        self.tag_config("warn",    foreground=WARNING)
        self.tag_config("info",    foreground=ACCENT)
        self.tag_config("dim",     foreground=TEXT_DIM)

    def append(self, msg: str, tag: str = ""):
        self.config(state="normal")
        ts = time.strftime("%H:%M:%S")
        self.insert("end", f"[{ts}] ", "dim")
        self.insert("end", msg + "\n", tag or "")
        self.see("end")
        self.config(state="disabled")


# ── Status indicator ──────────────────────────────────────────────────────────

class StatusDot(tk.Canvas):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, width=10, height=10,
                         bg=BG_PANEL, highlightthickness=0, **kwargs)
        self._dot = self.create_oval(1, 1, 9, 9, fill=TEXT_DIM, outline="")

    def set(self, color: str):
        self.itemconfig(self._dot, fill=color)


# ── Main application ──────────────────────────────────────────────────────────

class SD2PSXApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("SD2PSX USB Bridge")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(680, 520)

        self._bridge: SD2PSXBridge | None = None
        self._connected = False
        self._watching  = False
        self._watch_thread: threading.Thread | None = None
        self._queue: queue.Queue = queue.Queue()

        self._build_ui()
        self._poll_queue()
        self._auto_detect()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Header ────────────────────────────────────────────────────────────
        header = tk.Frame(self, bg=BG, pady=16, padx=20)
        header.pack(fill="x")

        tk.Label(header, text="SD2PSX", font=FONT_TITLE,
                 bg=BG, fg=ACCENT).pack(side="left")
        tk.Label(header, text=" USB BRIDGE", font=FONT_TITLE,
                 bg=BG, fg=TEXT).pack(side="left")

        # Connection status right side
        status_frame = tk.Frame(header, bg=BG)
        status_frame.pack(side="right", padx=4)

        self._status_dot = StatusDot(status_frame)
        self._status_dot.pack(side="left", padx=(0, 6))
        self._status_label = tk.Label(status_frame, text="disconnected",
                                       font=FONT_LABEL, bg=BG, fg=TEXT_DIM)
        self._status_label.pack(side="left")

        # ── Separator ─────────────────────────────────────────────────────────
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # ── Body ──────────────────────────────────────────────────────────────
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=16)

        # Left column — controls
        left = tk.Frame(body, bg=BG, width=280)
        left.pack(side="left", fill="y", padx=(0, 16))
        left.pack_propagate(False)

        self._build_connection_panel(left)
        self._build_card_ops_panel(left)
        self._build_watch_panel(left)

        # Right column — log
        right = tk.Frame(body, bg=BG_PANEL, bd=0,
                          highlightthickness=1,
                          highlightbackground=BORDER)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(right, text="LOG", font=FONT_SMALL,
                 bg=BG_PANEL, fg=TEXT_DIM,
                 padx=10, pady=6).pack(anchor="w")

        tk.Frame(right, bg=BORDER, height=1).pack(fill="x")

        self._log = LogView(right)
        self._log.pack(fill="both", expand=True, padx=1, pady=1)

        scroll = tk.Scrollbar(right, command=self._log.yview,
                               bg=BG_PANEL, troughcolor=BG,
                               activebackground=ACCENT_DIM)
        self._log.config(yscrollcommand=scroll.set)

    def _section(self, parent: tk.Frame, title: str) -> tk.Frame:
        tk.Label(parent, text=title, font=FONT_SMALL,
                 bg=BG, fg=TEXT_DIM).pack(anchor="w", pady=(12, 4))
        frame = tk.Frame(parent, bg=BG_PANEL, padx=12, pady=10,
                          highlightthickness=1,
                          highlightbackground=BORDER)
        frame.pack(fill="x")
        return frame

    def _btn(self, parent, text: str, cmd, accent=False) -> tk.Button:
        fg   = BG if accent else TEXT
        bg   = ACCENT if accent else BG_INPUT
        abg  = "#00AACC" if accent else BORDER
        b = tk.Button(
            parent, text=text, command=cmd,
            font=FONT_LABEL,
            bg=bg, fg=fg,
            activebackground=abg, activeforeground=fg,
            relief="flat", bd=0,
            padx=12, pady=6,
            cursor="hand2",
        )
        return b

    def _build_connection_panel(self, parent):
        f = self._section(parent, "CONNECTION")

        row = tk.Frame(f, bg=BG_PANEL)
        row.pack(fill="x")

        self._port_var = tk.StringVar(value="auto")
        port_entry = tk.Entry(row, textvariable=self._port_var,
                               font=FONT_MONO, bg=BG_INPUT, fg=TEXT,
                               insertbackground=ACCENT,
                               relief="flat", bd=0)
        port_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))

        self._connect_btn = self._btn(row, "CONNECT", self._on_connect, accent=True)
        self._connect_btn.pack(side="right")

        tk.Frame(f, bg=BG, height=4).pack()

        self._card_busy_var = tk.BooleanVar(value=False)
        self._busy_label = tk.Label(f, text="● card idle",
                                     font=FONT_SMALL, bg=BG_PANEL, fg=SUCCESS)
        self._busy_label.pack(anchor="w")

    def _build_card_ops_panel(self, parent):
        f = self._section(parent, "CARD OPERATIONS")

        # Card size selector
        size_row = tk.Frame(f, bg=BG_PANEL)
        size_row.pack(fill="x", pady=(0, 8))
        tk.Label(size_row, text="SIZE", font=FONT_SMALL,
                 bg=BG_PANEL, fg=TEXT_DIM, width=6, anchor="w").pack(side="left")
        self._size_var = tk.StringVar(value="PS1 (128 KB)")
        size_menu = ttk.Combobox(size_row, textvariable=self._size_var,
                                  values=["PS1 (128 KB)", "PS2 (8 MB)"],
                                  state="readonly", width=16,
                                  font=FONT_LABEL)
        size_menu.pack(side="left")

        # Push button
        push_row = tk.Frame(f, bg=BG_PANEL)
        push_row.pack(fill="x", pady=3)
        self._push_btn = self._btn(push_row, "▲  PUSH FILE TO CARD", self._on_push)
        self._push_btn.pack(fill="x")

        # Pull button
        pull_row = tk.Frame(f, bg=BG_PANEL)
        pull_row.pack(fill="x", pady=3)
        self._pull_btn = self._btn(pull_row, "▼  PULL CARD TO FILE", self._on_pull)
        self._pull_btn.pack(fill="x")

        # Progress
        self._progress_var = tk.DoubleVar(value=0)
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Bridge.Horizontal.TProgressbar",
                         troughcolor=BG_INPUT, background=ACCENT,
                         bordercolor=BG_INPUT, lightcolor=ACCENT,
                         darkcolor=ACCENT, thickness=4)
        self._progress = ttk.Progressbar(f, variable=self._progress_var,
                                          maximum=100,
                                          style="Bridge.Horizontal.TProgressbar")
        self._progress.pack(fill="x", pady=(8, 0))

        self._progress_label = tk.Label(f, text="", font=FONT_SMALL,
                                         bg=BG_PANEL, fg=TEXT_DIM)
        self._progress_label.pack(anchor="w")

    def _build_watch_panel(self, parent):
        f = self._section(parent, "LIVE WATCH")

        tk.Label(f, text="Auto-push .mcr/.ps2 on file change",
                 font=FONT_SMALL, bg=BG_PANEL, fg=TEXT_DIM,
                 wraplength=240, justify="left").pack(anchor="w", pady=(0, 6))

        dir_row = tk.Frame(f, bg=BG_PANEL)
        dir_row.pack(fill="x", pady=(0, 6))
        self._watch_dir_var = tk.StringVar(value="")
        dir_entry = tk.Entry(dir_row, textvariable=self._watch_dir_var,
                              font=FONT_MONO, bg=BG_INPUT, fg=TEXT,
                              insertbackground=ACCENT,
                              relief="flat", bd=0)
        dir_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
        self._btn(dir_row, "…", self._on_browse_dir).pack(side="right")

        self._watch_btn = self._btn(f, "▶  START WATCHING", self._on_watch_toggle)
        self._watch_btn.pack(fill="x")

    # ── Event handlers ────────────────────────────────────────────────────────

    def _on_connect(self):
        if self._connected:
            self._disconnect()
            return

        port = self._port_var.get().strip()
        if port.lower() == "auto":
            port = None

        self._log.append("Connecting...", "info")
        threading.Thread(target=self._connect_worker,
                         args=(port,), daemon=True).start()

    def _connect_worker(self, port):
        try:
            bridge = SD2PSXBridge(port=port)
            actual_port = bridge.connect()
            self._bridge = bridge
            st = bridge.status()
            self._queue.put(("connected", actual_port, st))
        except BridgeError as e:
            self._queue.put(("connect_err", str(e)))

    def _disconnect(self):
        if self._bridge:
            self._bridge.disconnect()
            self._bridge = None
        self._connected = False
        self._status_dot.set(TEXT_DIM)
        self._status_label.config(text="disconnected", fg=TEXT_DIM)
        self._connect_btn.config(text="CONNECT", bg=ACCENT, fg=BG)
        self._log.append("Disconnected.", "warn")

    def _on_push(self):
        if not self._connected:
            messagebox.showwarning("Not connected", "Connect to a device first.")
            return
        path = filedialog.askopenfilename(
            title="Select card image",
            filetypes=[("Memory card files", "*.mcr *.ps2 *.bin"), ("All files", "*.*")],
        )
        if not path:
            return
        self._log.append(f"Pushing: {os.path.basename(path)}", "info")
        threading.Thread(target=self._push_worker, args=(path,), daemon=True).start()

    def _push_worker(self, path):
        try:
            def progress(done, total):
                pct = done / total * 100
                self._queue.put(("progress", pct, done, total))
            self._bridge.write_file(path, progress=progress)
            self._queue.put(("push_ok", os.path.basename(path)))
        except BridgeBusy:
            self._queue.put(("push_busy",))
        except BridgeError as e:
            self._queue.put(("err", str(e)))

    def _on_pull(self):
        if not self._connected:
            messagebox.showwarning("Not connected", "Connect to a device first.")
            return
        size = PS2_CARD_SIZE if "PS2" in self._size_var.get() else PS1_CARD_SIZE
        path = filedialog.asksaveasfilename(
            title="Save card image",
            defaultextension=".mcr",
            filetypes=[("Memory card files", "*.mcr *.ps2"), ("All files", "*.*")],
        )
        if not path:
            return
        self._log.append(f"Pulling {size // 1024} KB → {os.path.basename(path)}", "info")
        threading.Thread(target=self._pull_worker,
                         args=(path, size), daemon=True).start()

    def _pull_worker(self, path, size):
        try:
            def progress(done, total):
                pct = done / total * 100
                self._queue.put(("progress", pct, done, total))
            self._bridge.read_to_file(path, size=size, progress=progress)
            self._queue.put(("pull_ok", os.path.basename(path)))
        except BridgeError as e:
            self._queue.put(("err", str(e)))

    def _on_browse_dir(self):
        d = filedialog.askdirectory(title="Select watch directory")
        if d:
            self._watch_dir_var.set(d)

    def _on_watch_toggle(self):
        if self._watching:
            self._watching = False
            self._watch_btn.config(text="▶  START WATCHING", bg=BG_INPUT, fg=TEXT)
            self._log.append("Watch stopped.", "warn")
        else:
            if not self._connected:
                messagebox.showwarning("Not connected", "Connect to a device first.")
                return
            d = self._watch_dir_var.get().strip()
            if not d or not os.path.isdir(d):
                messagebox.showwarning("Invalid directory", "Select a valid directory to watch.")
                return
            self._watching = True
            self._watch_btn.config(text="■  STOP WATCHING", bg=ERROR, fg=TEXT)
            self._log.append(f"Watching: {d}", "info")
            self._watch_thread = threading.Thread(
                target=self._watch_worker, args=(d,), daemon=True
            )
            self._watch_thread.start()

    def _watch_worker(self, directory):
        seen = {}
        while self._watching:
            try:
                for fname in os.listdir(directory):
                    if not (fname.endswith(".mcr") or fname.endswith(".ps2")):
                        continue
                    fpath = os.path.join(directory, fname)
                    mtime = os.path.getmtime(fpath)
                    prev  = seen.get(fpath)
                    seen[fpath] = mtime
                    if prev is not None and prev != mtime:
                        self._queue.put(("watch_push", fpath, fname))
                        try:
                            self._bridge.write_file(fpath)
                            self._queue.put(("push_ok", fname))
                        except BridgeBusy:
                            self._queue.put(("push_busy",))
                        except BridgeError as e:
                            self._queue.put(("err", str(e)))
            except Exception as e:
                self._queue.put(("err", str(e)))
            time.sleep(0.5)

    # ── Queue processor (runs on main thread) ─────────────────────────────────

    def _poll_queue(self):
        try:
            while True:
                msg = self._queue.get_nowait()
                self._handle_msg(msg)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _handle_msg(self, msg):
        kind = msg[0]

        if kind == "connected":
            _, port, st = msg
            self._connected = True
            self._status_dot.set(SUCCESS)
            self._status_label.config(text=f"connected  {port}", fg=SUCCESS)
            self._connect_btn.config(text="DISCONNECT", bg=ERROR, fg=TEXT)
            self._log.append(f"Connected on {port}  |  firmware v{st['version']}", "ok")

        elif kind == "connect_err":
            self._log.append(f"Connection failed: {msg[1]}", "err")

        elif kind == "progress":
            _, pct, done, total = msg
            self._progress_var.set(pct)
            self._progress_label.config(
                text=f"{done // 1024} / {total // 1024} KB  ({pct:.0f}%)"
            )

        elif kind == "push_ok":
            self._progress_var.set(100)
            self._log.append(f"✓ Pushed: {msg[1]}", "ok")
            self.after(1500, lambda: self._progress_var.set(0))
            self.after(1500, lambda: self._progress_label.config(text=""))

        elif kind == "pull_ok":
            self._progress_var.set(100)
            self._log.append(f"✓ Pulled: {msg[1]}", "ok")
            self.after(1500, lambda: self._progress_var.set(0))
            self.after(1500, lambda: self._progress_label.config(text=""))

        elif kind == "push_busy":
            self._log.append("✗ Card busy — console is active. Try again.", "warn")

        elif kind == "watch_push":
            self._log.append(f"↑ Change detected: {msg[2]}", "info")

        elif kind == "err":
            self._log.append(f"✗ {msg[1]}", "err")

    # ── Auto-detect on launch ─────────────────────────────────────────────────

    def _auto_detect(self):
        port = find_device()
        if port:
            self._port_var.set(port)
            self._log.append(f"SD2PSX detected on {port} — click CONNECT", "info")
        else:
            self._log.append("No device found. Plug in SD2PSX via USB-C.", "dim")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = SD2PSXApp()
    app.mainloop()
