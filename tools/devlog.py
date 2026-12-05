"""Live backend logs, and problem reports that carry the matching logs and screenshots.

    reports.cmd                  the window for all of it (tools/reports_window.py)

The same from CMD:

    logs.cmd                     follow requests, warnings and errors
    logs.cmd --errors            only warnings and errors
    logs.cmd --all               every line
    report.cmd                   ask what is wrong and save it with the last 30 minutes of logs
    report.cmd "what is wrong"   the same, without the question
    report.cmd --list            show the reports and their status
    report.cmd --show 3          print report 3
    report.cmd --done 3          mark report 3 as done

Only the standard library is used. Logs are read, never written. Reports are kept in the SQLite
file reports/reports.db (not in Git), apart from the application's own database.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if ROOT.parent.name == "worktrees":  # a copy in a worktree still works with the main folder
    ROOT = ROOT.parents[2]
DATABASE = ROOT / "reports" / "reports.db"
STATUSES = ("new", "approved", "done", "dismissed")
ENTRY = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([A-Z]+) \[([^\]]+)\] ")
PROBLEM_LEVELS = {"WARNING", "ERROR", "CRITICAL"}
COLOURS = {"WARNING": "\033[33m", "ERROR": "\033[31m", "CRITICAL": "\033[31m"}
TAIL_BYTES = 3 * 1024 * 1024
SECRETS = [
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"), "[token]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"(?i)\b((?:[\w-]*token|code|state|[\w-]*password|[\w-]*secret|[\w-]*api_?key|authorization)[\"']?\s*[=:]\s*[\"']?)(?:bearer\s+)?[^\s&\"',}]+"), r"\1[hidden]"),
    (re.compile(r"(://[^\s:/@]+:)[^\s@/]+@"), r"\1[hidden]@"),
]


def redact(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


def find_log() -> Path | None:
    path = ROOT / "app/logs/app.log"
    return path if path.is_file() else None


def read_from(path: Path, offset: int) -> bytes:
    """Open, read and close: an open handle on Windows would stop the backend from rotating its log."""
    with path.open("rb") as file:
        file.seek(offset)
        return file.read()


def entries(text: str) -> list[str]:
    """Log entries, each with its traceback lines; a cut-off first entry is dropped."""
    result: list[str] = []
    for line in text.splitlines():
        if ENTRY.match(line):
            result.append(line)
        elif result:
            result[-1] += "\n" + line
    return result


def wanted(header: str, mode: str) -> bool:
    match = ENTRY.match(header)
    if mode == "all" or match is None:
        return mode == "all"
    if match[2] in PROBLEM_LEVELS:
        return True
    return mode == "normal" and match[3] == "app.request" and "Request finished" in header


class LogFollower:
    """New log lines that match the mode, starting with the most recent ones."""

    def __init__(self, mode: str) -> None:
        self.mode, self.path, self.pending = mode, find_log(), b""
        self.offset = max(0, self.path.stat().st_size - 200_000) if self.path else 0
        self.show, self.level = False, ""

    def poll(self) -> list[tuple[str, str]]:
        """(level, line) pairs written since the last call."""
        self.path = self.path or find_log()
        if self.path is None:
            return []
        try:
            if self.path.stat().st_size < self.offset:  # the backend started a new file
                self.offset, self.pending = 0, b""
            data = read_from(self.path, self.offset)
        except OSError:
            return []
        self.offset += len(data)
        *lines, self.pending = (self.pending + data).split(b"\n")
        result = []
        for raw in lines:
            line = raw.decode("utf-8", "replace").rstrip("\r")
            match = ENTRY.match(line)
            if match:  # traceback lines follow the choice made for their first line
                self.show, self.level = wanted(line, self.mode), match[2]
            if self.show:
                result.append((self.level, redact(line)))
        return result


def follow(mode: str) -> None:
    follower = LogFollower(mode)
    if follower.path is None:
        sys.exit("No app.log yet. Start the backend first.")
    os.system("")  # turns on colours in CMD
    print(f"Following {follower.path}  (Ctrl+C to stop)")
    lines = follower.poll()[-40:]
    while True:
        for level, line in lines:
            print(f"{COLOURS[level]}{line}\033[0m" if level in COLOURS else line, flush=True)
        time.sleep(0.5)
        lines = follower.poll()


def git(*args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8", timeout=15,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def query(sql: str, values: tuple = ()) -> tuple[list[sqlite3.Row], int]:
    """Run one statement; returns its rows and the new row's number."""
    DATABASE.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(DATABASE, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'new', description TEXT NOT NULL, logs TEXT NOT NULL)"
        )
        cursor = connection.execute(sql, values)
        return cursor.fetchall(), cursor.lastrowid or 0


def all_reports() -> list[sqlite3.Row]:
    return query("SELECT * FROM reports ORDER BY id DESC")[0]


def get_report(number: int) -> sqlite3.Row | None:
    return next(iter(query("SELECT * FROM reports WHERE id = ?", (number,))[0]), None)


def set_status(number: int, status: str) -> None:
    assert status in STATUSES
    query("UPDATE reports SET status = ? WHERE id = ?", (status, number))


def build_logs(log: str, now: datetime, minutes: int) -> str:
    since = (now - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    recent = [item for item in entries(log) if item[:19] >= since]
    errors = [item for item in recent if ENTRY.match(item)[2] in {"ERROR", "CRITICAL"}][-10:]
    # The end of a traceback names the error, so long ones lose their start.
    errors = ["\n".join([item.split("\n")[0], *item.split("\n")[1:][-40:]]) for item in errors]
    timeline = [item.split("\n")[0][:400] for item in recent if wanted(item, "normal")][-150:]
    empty = f"(nothing in the last {minutes} minutes)"
    return (
        f"## Errors\n\n~~~~text\n{redact(chr(10).join(errors)) or empty}\n~~~~\n\n"
        f"## Requests and warnings\n\n~~~~text\n{redact(chr(10).join(timeline)) or empty}\n~~~~\n"
    )


def screenshots(number: int) -> list[Path]:
    return sorted(DATABASE.parent.glob(f"{number:03d}-*.png"))


def save_report(text: str, minutes: int = 30, images: Sequence[Path] = ()) -> int:
    path, now = find_log(), datetime.now()
    log = read_from(path, max(0, path.stat().st_size - TAIL_BYTES)).decode("utf-8", "replace") if path else ""
    logs = build_logs(log, now, minutes) + f"\nLog file: {path or 'none'}\nCommit: {git('log', '-1', '--oneline') or 'unknown'}\n"
    number = query("INSERT INTO reports (created, description, logs) VALUES (?, ?, ?)", (f"{now:%Y-%m-%d %H:%M}", text, logs))[1]
    for index, image in enumerate(images, 1):
        shutil.copyfile(image, DATABASE.parent / f"{number:03d}-{index:02d}.png")
    return number


def create_report(text: str, minutes: int) -> None:
    text = text.strip() or input("What is wrong? ").strip()
    if not text:
        sys.exit("Nothing saved: the description is empty.")
    print(f"Saved report {save_report(text, minutes)}. Open reports.cmd to approve it.")


def list_reports() -> None:
    for report in all_reports():
        print(f"{report['id']:>3}  {report['status']:<9} {report['description'].splitlines()[0][:90]}")
    if not all_reports():
        print("No reports yet.")


def required(number: int) -> sqlite3.Row:
    report = get_report(number)
    if report is None:
        sys.exit(f"There is no report {number}.")
    return report


def show_report(number: int) -> None:
    report = required(number)
    images = "".join(f"{path}\n" for path in screenshots(number))
    print(f"# Report {number}\n\nStatus: {report['status']}\nCreated: {report['created']}\n\n## Description\n\n{report['description']}\n")
    if images:
        print(f"## Screenshots\n\n{images}")
    print(report["logs"])


def finish_report(number: int) -> None:
    if required(number)["status"] == "dismissed":
        sys.exit(f"Report {number} was dismissed by the user, so it stays dismissed.")
    set_status(number, "done")
    print(f"Report {number} is done.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Backend logs and problem reports")
    commands = parser.add_subparsers(dest="command", required=True)
    logs = commands.add_parser("logs", help="follow the backend log")
    mode = logs.add_mutually_exclusive_group()
    mode.add_argument("--errors", dest="mode", action="store_const", const="errors", help="only warnings and errors")
    mode.add_argument("--all", dest="mode", action="store_const", const="all", help="every line")
    logs.set_defaults(mode="normal")
    report = commands.add_parser("report", help="save a report with recent logs")
    report.add_argument("text", nargs="*", help="what went wrong")
    report.add_argument("--minutes", type=int, default=30, help="how far back the logs go (default 30)")
    report.add_argument("--list", action="store_true", help="show all reports")
    report.add_argument("--show", type=int, metavar="N", help="print report N")
    report.add_argument("--done", type=int, metavar="N", help="mark report N as done")
    args = parser.parse_args()
    if args.command == "logs":
        try:
            follow(args.mode)
        except KeyboardInterrupt:
            print("\nStopped.")
    elif args.list:
        list_reports()
    elif args.show is not None:
        show_report(args.show)
    elif args.done is not None:
        finish_report(args.done)
    else:
        create_report(" ".join(args.text), args.minutes)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    main()
