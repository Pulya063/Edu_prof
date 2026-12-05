"""One window for problem reports, live logs and Claude agents. Started by reports.cmd.

Write a report (Ctrl+V adds a screenshot), approve it for Claude to fix, or dismiss it.
Approved reports go through the queue (tools/report_queue_docker) to a free agent, or to a new one when all are working.
Every agent gets its own terminal tab and works in the main folder.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import struct
import tempfile
import tkinter as tk
import zlib
from pathlib import Path
from tkinter import messagebox, ttk

import devlog
import report_queue
from terminals import Agent

TITLE = "Репорти, логи й агенти"
LABELS = {"new": "Новий", "approved": "В роботі", "done": "Виправлено", "dismissed": "Не потрібно"}
LOG_MODES = {"Запити й помилки": "normal", "Лише помилки": "errors", "Усе": "all"}
LOG_LINES = 5000
CLIPBOARD_TEXT, CLIPBOARD_IMAGE = 13, 8  # CF_UNICODETEXT, CF_DIB
# Tk matches shortcuts by letter, so on a Ukrainian layout Ctrl+V is Ctrl+М and does nothing. Key codes do not change.
SHORTCUTS = {65: "<<SelectAll>>", 67: "<<Copy>>", 86: "<<Paste>>", 88: "<<Cut>>"}


def clipboard_image() -> bytes | None:
    """The copied picture as Windows keeps it (CF_DIB)."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.GetClipboardData.restype = kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalSize.restype = ctypes.c_size_t
    for function in (kernel32.GlobalLock, kernel32.GlobalUnlock, kernel32.GlobalSize):
        function.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        raise OSError("Буфер обміну зайнятий іншою програмою. Спробуй ще раз.")
    try:
        handle = user32.GetClipboardData(CLIPBOARD_IMAGE)
        if not handle:
            return None
        try:
            return ctypes.string_at(kernel32.GlobalLock(handle), kernel32.GlobalSize(handle))
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def png(bitmap: bytes) -> bytes:
    """PNG file made from a 24 or 32-bit Windows bitmap."""
    header, width, height, _planes, bits, compression = struct.unpack_from("<IiiHHI", bitmap)
    if bits not in (24, 32) or compression not in (0, 3):
        raise ValueError("Цей формат картинки не підтримується. Зроби скріншот через Win+Shift+S.")
    start = header + (12 if compression == 3 and header == 40 else 0) + 4 * struct.unpack_from("<I", bitmap, 32)[0]
    step, stride = bits // 8, (width * bits + 31) // 32 * 4
    pixels = bytearray()
    rows = range(abs(height))
    for row in reversed(rows) if height > 0 else rows:  # a positive height means the bottom row comes first
        first = start + row * stride
        line, rgb = bitmap[first:first + width * step], bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = line[2::step], line[1::step], line[0::step]
        pixels += bytes(1) + rgb

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", struct.pack(">IIBBBBB", width, abs(height), 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels, 3)) + chunk(b"IEND", b""))


def thumbnail(path: Path, width: int) -> tk.PhotoImage:
    image = tk.PhotoImage(file=path)
    return image.subsample(max(1, -(-image.width() // width)))


def scrolled(frame: ttk.Frame, widget: ttk.Treeview | tk.Text) -> None:
    bar = ttk.Scrollbar(frame, command=widget.yview)
    widget.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    widget.pack(side="left", fill="both", expand=True)


class ReportsWindow(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(TITLE)
        self.geometry(f"1000x{min(860, self.winfo_screenheight() - 120)}")
        self.minsize(640, 560)
        self.bind_class("Text", "<Control-KeyPress>", self.shortcut)
        self.drafts = tempfile.TemporaryDirectory(prefix="reports-", ignore_cleanup_errors=True)
        self.pasted: dict[str, tuple[Path, tk.PhotoImage]] = {}
        self.pasted_total = 0
        self.shown: list[tuple] = []

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(8, 0))
        ttk.Button(bar, text="+ Новий агент", command=self.new_agent).pack(side="left", ipadx=8, ipady=2)
        self.close_button = ttk.Button(bar, text="Закрити агента", command=self.close_agent)
        self.close_button.pack(side="left", padx=8, ipadx=8, ipady=2)
        self.agents_total = 0
        self.tabs = tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, padx=8, pady=8)
        tabs.bind("<<NotebookTabChanged>>", lambda _event: self.close_button.state(["!disabled" if self.current_agent() else "disabled"]))
        self.protocol("WM_DELETE_WINDOW", self.close_window)
        reports, logs = ttk.Frame(tabs, padding=12), ttk.Frame(tabs, padding=12)
        tabs.add(reports, text="Репорти", padding=4)
        tabs.add(logs, text="Логи", padding=4)
        self.build_new_report(reports)
        self.build_reports(reports)
        self.build_logs(logs)
        self.refresh()
        self.ready = report_queue.listen()
        self.take_from_queue()
        self.restart_logs()
        self.follow_logs()
        self.draft.focus_set()

    def report_callback_exception(self, _kind, error, _traceback) -> None:
        # There is no console, so an error would otherwise be invisible.
        messagebox.showerror("Помилка", str(error))

    @staticmethod
    def shortcut(event: tk.Event) -> str | None:
        if event.keycode not in SHORTCUTS:
            return None
        event.widget.event_generate(SHORTCUTS[event.keycode])
        return "break"

    # Agents

    def agents(self) -> list[Agent]:
        return [widget for widget in map(self.nametowidget, self.tabs.tabs()) if isinstance(widget, Agent)]

    def current_agent(self) -> Agent | None:
        return next((agent for agent in self.agents() if str(agent) == self.tabs.select()), None)

    def new_agent(self, report: int | None = None) -> Agent | None:
        """Open Claude in a new tab, with its usual permission questions."""
        claude = shutil.which("claude")
        if claude is None:
            messagebox.showerror("Claude не знайдено", "Не вдалося знайти команду claude.")
            return None
        self.agents_total += 1
        agent = Agent(self.tabs, claude, devlog.ROOT, Path(self.drafts.name) / f"agent{self.agents_total}.txt", report)
        self.tabs.add(agent, text=f"Репорт {report}" if report else f"Агент {self.agents_total}", padding=0)
        if report is None:
            self.tabs.select(agent)
        return agent

    def is_free(self, agent: Agent) -> bool:
        """Doing nothing, and not waiting for an answer about its report. The open tab may hold text being typed."""
        report = devlog.get_report(agent.report) if agent.report else None
        return agent.idle() and not agent.winfo_ismapped() and (report is None or report["status"] in ("done", "dismissed"))

    def assign(self, number: int) -> None:
        """Give a report to a free agent, or to a new one."""
        report = devlog.get_report(number)
        if report is None or report["status"] != "approved" or any(agent.report == number for agent in self.agents()):
            return
        agent = next(filter(self.is_free, self.agents()), None)
        if agent:
            agent.take(number)
            self.tabs.tab(agent, text=f"Репорт {number}")
        else:
            self.new_agent(number)

    def take_from_queue(self) -> None:
        while not self.ready.empty():
            self.assign(self.ready.get())
        self.after(500, self.take_from_queue)

    def close_agent(self) -> None:
        agent = self.current_agent()
        if agent and (agent.idle() or messagebox.askyesno("Закрити агента", "Агент ще працює. Зупинити його і закрити вкладку?")):
            agent.destroy()

    def close_window(self) -> None:
        agents = self.agents()
        if agents and not messagebox.askyesno("Закрити програму", f"Відкрито агентів: {len(agents)}. Вони зупиняться. Закрити?"):
            return
        self.destroy()

    # New report

    def build_new_report(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="Що не так? Скріншот додай через Ctrl+V.").pack(anchor="w", pady=(0, 6))
        frame = ttk.Frame(parent)
        frame.pack(fill="x")
        self.draft = tk.Text(frame, wrap="word", font=("Segoe UI", 10), padx=10, pady=8, height=8)
        scrolled(frame, self.draft)
        self.draft.bind("<<Paste>>", self.paste)
        ttk.Button(parent, text="Створити репорт", command=self.create).pack(anchor="w", pady=(8, 16), ipadx=12, ipady=4)

    def paste(self, _event: tk.Event) -> str | None:
        available = ctypes.windll.user32.IsClipboardFormatAvailable
        if available(CLIPBOARD_TEXT) or not available(CLIPBOARD_IMAGE):
            return None  # not a picture: Tk pastes it as text
        bitmap = clipboard_image()
        if bitmap:
            self.pasted_total += 1
            name = f"screenshot{self.pasted_total}"
            path = Path(self.drafts.name) / f"{name}.png"
            path.write_bytes(png(bitmap))
            image = thumbnail(path, 240)
            self.pasted[name] = path, image
            self.draft.image_create("insert", image=image, name=name, padx=4, pady=4)
        self.draft.see("insert")
        return "break"

    def create(self) -> None:
        text = self.draft.get("1.0", "end").strip()
        # Only screenshots still in the text: one removed with Backspace is not sent.
        images = [self.pasted[name][0] for _kind, name, _index in self.draft.dump("1.0", "end", image=True)]
        if not text and not images:
            messagebox.showinfo("Порожній репорт", "Напиши, що не так, або встав скріншот.")
            return
        number = devlog.save_report(text or "Дивись скріншот", images=images)
        self.draft.delete("1.0", "end")
        self.pasted.clear()
        self.load()
        self.table.selection_set(str(number))
        self.table.see(str(number))

    # Saved reports

    def build_reports(self, parent: ttk.Frame) -> None:
        buttons = ttk.Frame(parent)
        buttons.pack(side="bottom", fill="x", pady=(12, 0))
        self.approve_button = ttk.Button(buttons, text="Виправити", command=self.approve)
        self.approve_button.pack(side="left", ipadx=12, ipady=4)
        self.dismiss_button = ttk.Button(buttons, text="Вже не потрібно", command=self.dismiss)
        self.dismiss_button.pack(side="left", padx=8, ipadx=12, ipady=4)

        panes = ttk.PanedWindow(parent, orient="vertical")
        panes.pack(fill="both", expand=True)
        top, bottom = ttk.Frame(panes), ttk.Frame(panes)
        self.table = ttk.Treeview(top, columns=("id", "status", "created", "text"), show="headings", selectmode="browse", height=6)
        for column, title, width in (("id", "№", 50), ("status", "Стан", 120), ("created", "Створено", 150), ("text", "Що не так", 600)):
            self.table.heading(column, text=title, anchor="w")
            self.table.column(column, width=width, stretch=column == "text")
        ttk.Style(self).configure("Treeview", rowheight=int(self.winfo_fpixels("18p")))
        scrolled(top, self.table)
        self.details = tk.Text(bottom, wrap="word", state="disabled", font=("Segoe UI", 10), padx=10, pady=8, height=8)
        scrolled(bottom, self.details)
        panes.add(top, weight=1)
        panes.add(bottom, weight=1)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.show_selected())

    def refresh(self) -> None:
        """Status changes made by Claude appear on their own."""
        self.load()
        for agent in self.agents():
            if not agent.running():
                agent.destroy()  # Claude was closed
        self.after(2000, self.refresh)

    def load(self) -> None:
        rows = [(item["id"], LABELS[item["status"]], item["created"], " ".join(item["description"].split())) for item in devlog.all_reports()]
        if rows == self.shown and rows:
            return
        selected = self.table.selection()
        self.shown = rows
        self.table.delete(*self.table.get_children())
        for row in rows:
            self.table.insert("", "end", iid=str(row[0]), values=row)
        if rows:
            keep = selected[0] if selected and self.table.exists(selected[0]) else str(rows[0][0])
            self.table.selection_set(keep)
        self.show_selected()

    def selected(self):
        selection = self.table.selection()
        return devlog.get_report(int(selection[0])) if selection else None

    def show_selected(self) -> None:
        report = self.selected()
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.detail_images = []  # Tk shows an image only while something refers to it
        if report:
            self.details.insert("end", f"{report['description']}\n\n")
            for path in devlog.screenshots(report["id"]):
                image = thumbnail(path, 360)
                self.detail_images.append(image)
                self.details.image_create("end", image=image, padx=4, pady=4)
                self.details.tag_add(path.name, "end-2c")
                self.details.tag_bind(path.name, "<Button-1>", lambda _event, path=path: os.startfile(path))
            self.details.insert("end", f"\n\n{report['logs']}")
        else:
            self.details.insert("end", "Репортів ще немає. Напиши вгорі, що не подобається.")
        self.details.configure(state="disabled")
        self.approve_button.state(["!disabled" if report else "disabled"])
        self.dismiss_button.state(["!disabled" if report and report["status"] in ("new", "approved") else "disabled"])

    def approve(self) -> None:
        report = self.selected()
        if report is None:
            return
        working = next((agent for agent in self.agents() if agent.report == report["id"]), None)
        if working and report["status"] == "approved":
            self.tabs.select(working)
            return
        if working:
            working.report = None  # it finished this report before, so it may be given again
        devlog.set_status(report["id"], "approved")
        self.load()
        if not report_queue.send(report["id"]):
            self.assign(report["id"])  # Docker is not running: hand it out directly

    def dismiss(self) -> None:
        report = self.selected()
        if report is None:
            return
        devlog.set_status(report["id"], "dismissed")
        if report["status"] == "approved":
            messagebox.showinfo("Claude ще може працювати", "Репорт знято. Якщо Claude уже почав виправлення, закрий його вкладку.")
        self.load()

    # Logs

    def build_logs(self, parent: ttk.Frame) -> None:
        self.log_mode = ttk.Combobox(parent, values=list(LOG_MODES), state="readonly", width=22)
        self.log_mode.current(0)
        self.log_mode.pack(anchor="w", pady=(0, 8))
        self.log_mode.bind("<<ComboboxSelected>>", lambda _event: self.restart_logs())
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        self.log = tk.Text(frame, wrap="word", state="disabled", font=("Consolas", 10), padx=10, pady=8)
        self.log.tag_configure("WARNING", foreground="#8a5a00")
        for level in ("ERROR", "CRITICAL"):
            self.log.tag_configure(level, foreground="#b3261e")
        scrolled(frame, self.log)
        # Lines are added before the tab is first opened, when Tk cannot scroll to them yet.
        self.log.bind("<Map>", lambda _event: self.after_idle(self.log.see, "end"))

    def restart_logs(self) -> None:
        self.follower = devlog.LogFollower(LOG_MODES[self.log_mode.get()])
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.add_log_lines()

    def add_log_lines(self) -> None:
        lines = self.follower.poll()[-LOG_LINES:]
        if not lines:
            return
        at_end = self.log.yview()[1] >= 0.999  # do not move the view while older lines are being read
        self.log.configure(state="normal")
        for level, line in lines:
            self.log.insert("end", f"{line}\n", level)
        extra = int(self.log.index("end-1c").split(".")[0]) - LOG_LINES
        if extra > 0:
            self.log.delete("1.0", f"{extra}.0")
        self.log.configure(state="disabled")
        if at_end:
            self.log.see("end")

    def follow_logs(self) -> None:
        self.add_log_lines()
        self.after(500, self.follow_logs)


if __name__ == "__main__":
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.ShowWindow.argtypes, user32.SetForegroundWindow.argtypes = [ctypes.c_void_p, ctypes.c_int], [ctypes.c_void_p]
    opened = user32.FindWindowW(None, TITLE)
    if opened:  # a second window would take reports from the same queue
        user32.ShowWindow(opened, 9)
        user32.SetForegroundWindow(opened)
    else:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled screens
        ReportsWindow().mainloop()
