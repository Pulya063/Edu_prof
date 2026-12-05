"""The program's side of the report queue in tools/report_queue_docker."""
from __future__ import annotations

import queue
import threading
import time

import redis
from celery import Celery
from kombu.exceptions import OperationalError

URL = "redis://127.0.0.1:6390/0"
READY = "reports:ready"


def send(number: int) -> bool:
    """Put a report in the queue; False when the queue is not running."""
    try:
        redis.Redis.from_url(URL, socket_connect_timeout=1, socket_timeout=3).ping()
        Celery("reports", broker=URL).send_task("reports.assign", args=[number], retry=False)
    except (redis.RedisError, OperationalError):
        return False
    return True


def listen() -> queue.Queue[int]:
    """Reports handed out by the worker, read in the background so that the window never waits."""
    reports: queue.Queue[int] = queue.Queue()

    def receive() -> None:
        client = redis.Redis.from_url(URL, socket_connect_timeout=3, socket_timeout=15)
        while True:
            try:
                item = client.blpop([READY], timeout=5)
            except redis.RedisError:  # Docker is not running yet
                time.sleep(5)
                continue
            if item:
                reports.put(int(item[1]))

    threading.Thread(target=receive, daemon=True).start()
    return reports
