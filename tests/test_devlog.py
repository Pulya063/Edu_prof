from datetime import datetime

import pytest

from tools import devlog
from tools.devlog import build_logs, entries, redact, wanted

LOG = """cut off line
2026-12-03 09:00:00 ERROR [app.main] Old failure
2026-12-03 10:00:00 INFO [app.services.x] Function started
2026-12-03 10:00:01 INFO [app.request] Request finished: POST /api/x status=500 duration_ms=5
2026-12-03 10:00:02 ERROR [app.main] New failure
Traceback (most recent call last):
ValueError: boom
"""


def test_entries_keep_tracebacks_together():
    found = entries(LOG)
    assert len(found) == 4
    assert found[-1].endswith("ValueError: boom")


def test_view_modes():
    started, finished, error = entries(LOG)[1:]
    assert [wanted(item, "normal") for item in (started, finished, error)] == [False, True, True]
    assert [wanted(item, "errors") for item in (started, finished, error)] == [False, False, True]
    assert all(wanted(item, "all") for item in (started, finished, error))


def test_report_has_only_recent_logs():
    body = build_logs(LOG, datetime(2026, 12, 3, 10, 5), 30)
    assert "ValueError: boom" in body and "status=500" in body
    assert "Old failure" not in body and "Function started" not in body


def test_secrets_are_hidden():
    text = redact("GET /reset?token=abc123&x=1 user me@example.com eyJhbGci.eyJzdWIi.sig-1 postgresql://app:pw1@db/x password='hunter2' Authorization: Bearer zzz9")
    for secret in ("abc123", "me@example.com", "eyJhbGci", "pw1", "hunter2", "zzz9"):
        assert secret not in text
    assert "x=1" in text
    assert redact("status=500 status_code=422") .startswith("status=500")


def test_reports_are_saved_and_a_dismissed_one_stays_dismissed(tmp_path, monkeypatch):
    monkeypatch.setattr(devlog, "DATABASE", tmp_path / "reports" / "reports.db")
    monkeypatch.setattr(devlog, "find_log", lambda: None)
    devlog.create_report("Не подобається кнопка", 30)
    devlog.create_report("Друга проблема", 30)
    assert [(item["id"], item["status"], item["description"]) for item in devlog.all_reports()] == [
        (2, "new", "Друга проблема"), (1, "new", "Не подобається кнопка"),
    ]
    devlog.finish_report(1)
    devlog.set_status(2, "dismissed")
    with pytest.raises(SystemExit):
        devlog.finish_report(2)
    assert [item["status"] for item in devlog.all_reports()] == ["dismissed", "done"]


def test_screenshots_belong_to_their_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(devlog, "DATABASE", tmp_path / "reports" / "reports.db")
    monkeypatch.setattr(devlog, "find_log", lambda: None)
    image = tmp_path / "pasted.png"
    image.write_bytes(b"png")
    devlog.save_report("Без скріншота")
    number = devlog.save_report("Зі скріншотами", images=[image, image])
    assert devlog.screenshots(1) == [] and len(devlog.screenshots(number)) == 2
    devlog.show_report(number)
    assert str(devlog.screenshots(number)[0]) in capsys.readouterr().out


def test_follower_shows_recent_then_new_lines(tmp_path, monkeypatch):
    log = tmp_path / "app.log"
    log.write_text(LOG, encoding="utf-8")
    monkeypatch.setattr(devlog, "find_log", lambda: log)
    follower = devlog.LogFollower("errors")
    assert [line for _level, line in follower.poll()][-1] == "ValueError: boom"
    assert follower.poll() == []
    log.write_text("2026-12-03 11:00:00 ERROR [app.main] After rotation\n", encoding="utf-8")
    assert follower.poll() == [("ERROR", "2026-12-03 11:00:00 ERROR [app.main] After rotation")]
