"""Celery worker of the reports program.

Claude runs in the program's own terminals, which a container cannot reach. So the worker takes reports
in order and passes each to the program, which gives it to a free agent or starts a new one.
"""
import os

import redis
from celery import Celery

URL = os.environ["REPORTS_QUEUE"]
app = Celery("reports", broker=URL)
app.conf.update(task_acks_late=True, broker_connection_retry_on_startup=True)


@app.task(name="reports.assign", autoretry_for=(redis.RedisError,), retry_backoff=True, max_retries=None)
def assign(number: int) -> None:
    redis.Redis.from_url(URL).rpush("reports:ready", number)
