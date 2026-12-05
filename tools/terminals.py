"""A real Windows console shown inside a Tk tab."""
from __future__ import annotations

import ctypes
import os
import subprocess
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from tkinter.font import families

user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetConsoleWindow.restype = kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetCurrentConsoleFontEx.argtypes = kernel32.SetCurrentConsoleFontEx.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p]
user32.SetParent.argtypes, user32.SetParent.restype = [wintypes.HWND, wintypes.HWND], wintypes.HWND
user32.MoveWindow.argtypes = [wintypes.HWND, *[ctypes.c_int] * 4, wintypes.BOOL]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
user32.SetFocus.argtypes = user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
SHOW_INACTIVE, ROOT_WINDOW, TYPED_CHARACTER, REDRAW_ALL = 8, 2, 0x102, 0x185
STYLE, CHILD, FRAME_AND_POPUP = -16, 0x40000000, 0x80000000 | 0x00C00000 | 0x00040000 | 0x00080000 | 0x00030000


class ConsoleFont(ctypes.Structure):
    _fields_ = [("size", wintypes.ULONG), ("index", wintypes.DWORD), ("width", wintypes.SHORT), ("height", wintypes.SHORT),
                ("family", wintypes.UINT), ("weight", wintypes.UINT), ("name", wintypes.WCHAR * 32)]


def use_full_font() -> None:
    """Give the attached console a font that has the symbols Claude draws with."""
    output = kernel32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    font = ConsoleFont(size=ctypes.sizeof(ConsoleFont))
    if kernel32.GetCurrentConsoleFontEx(output, False, ctypes.byref(font)):
        font.name, font.index = "Cascadia Mono", 0
        kernel32.SetCurrentConsoleFontEx(output, False, ctypes.byref(font))
    kernel32.CloseHandle(output)


class Terminal(tk.Frame):
    def __init__(self, parent: tk.Misc, command: str, folder: Path, variables: dict[str, str]) -> None:
        super().__init__(parent, background="black")
        # Started hidden: Windows then uses its classic console, which can be placed in another window.
        startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
        self.process = subprocess.Popen(command, cwd=folder, env={**os.environ, **variables}, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup)
        self.window = None
        self.bind("<Configure>", lambda _event: self.fit())
        # The console does not draw what it printed while its tab was hidden.
        self.bind("<Map>", lambda _event: self.window and self.after(50, user32.RedrawWindow, self.window, None, None, REDRAW_ALL))
        self.timer = self.after(150, self.embed, 40)

    def embed(self, tries: int) -> None:
        kernel32.FreeConsole()
        window = kernel32.GetConsoleWindow() if kernel32.AttachConsole(self.process.pid) else None
        if window and "Cascadia Mono" in families(self):
            use_full_font()
        kernel32.FreeConsole()
        if not window:
            if tries and self.running():
                self.timer = self.after(150, self.embed, tries - 1)
            return
        style = user32.GetWindowLongW(window, STYLE)
        user32.SetWindowLongW(window, STYLE, ctypes.c_long((style & ~FRAME_AND_POPUP) | CHILD).value)
        user32.SetParent(window, self.winfo_id())
        self.window = window
        self.fit()
        user32.ShowWindow(window, SHOW_INACTIVE)
        self.keep_focus()

    def fit(self) -> None:
        if self.window and self.winfo_width() > 1:  # a tab that was never opened has no size yet
            user32.MoveWindow(self.window, 0, 0, self.winfo_width(), self.winfo_height(), True)

    def keep_focus(self) -> None:
        """A console inside another window does not take the keyboard when clicked, so the open tab's one is given it."""
        if self.winfo_ismapped() and user32.GetForegroundWindow() == user32.GetAncestor(self.winfo_id(), ROOT_WINDOW):
            user32.SetFocus(self.window)
        self.timer = self.after(150, self.keep_focus)

    def send(self, text: str) -> None:
        """Type a line into the terminal. Enter comes later, or Claude takes it for a part of pasted text."""
        for character in text:
            user32.PostMessageW(self.window, TYPED_CHARACTER, ord(character), 1)
        self.after(700, user32.PostMessageW, self.window, TYPED_CHARACTER, 13, 1)

    def running(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        if self.running():
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)

    def destroy(self) -> None:
        self.after_cancel(self.timer)
        self.stop()
        super().destroy()


class Agent(Terminal):
    """Claude in a terminal. Its hooks (agent_settings.json) write whether it is working."""

    def __init__(self, parent: tk.Misc, claude: str, folder: Path, state: Path, report: int | None) -> None:
        self.state_file, self.report = state, report
        state.write_text("busy", encoding="ascii")  # until Claude has started
        settings = Path(__file__).with_name("agent_settings.json")
        prompt = f' "/report {report}"' if report else ""
        # The tab closes together with Claude, and stays open when Claude failed, so that the error can be read.
        command = f'cmd /c ""{claude}" --settings "{settings}"{prompt} || pause"'
        super().__init__(parent, command, folder, {"REPORT_AGENT_STATE": str(state)})

    def idle(self) -> bool:
        return self.running() and self.window is not None and self.state_file.read_text(encoding="ascii", errors="replace").strip() == "idle"

    def take(self, report: int) -> None:
        self.report = report
        self.state_file.write_text("busy", encoding="ascii")
        self.send(f"/report {report}")
