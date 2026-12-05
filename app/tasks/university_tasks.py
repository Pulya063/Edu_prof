"""Celery jobs that keep university facts current from the official registers."""

import logging

from app.core.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=300, soft_time_limit=300, time_limit=360)
def refresh_register_university(self, country: str, record: dict) -> dict:
    """Fetch and store one university's facts (Poland: programmes and fees too)."""
    from app.core.database import db
    from app.main import app as flask_app
    from app.services.register_facts_service import refresh_one

    try:
        with flask_app.app_context():
            university = refresh_one(db.session, country, record)
            return {"university_id": university.id, "name": university.name}
    except Exception as error:
        logger.warning("Register refresh failed for %s: %s", record.get("name") or record.get("Назва закладу освіти"), error)
        raise self.retry(exc=error)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=900)
def refresh_register_country(self, country: str = "Poland") -> dict:
    """Monthly: list every active university of the country and queue one refresh job each."""
    from app.services.register_facts_service import _client, poland_institutions, ukraine_institutions

    try:
        with _client() as http:
            records = poland_institutions(http) if country == "Poland" else ukraine_institutions(http)
    except Exception as error:
        logger.warning("Register listing failed for %s: %s", country, error)
        raise self.retry(exc=error)
    for record in records:
        refresh_register_university.delay(country, record)
    return {"country": country, "queued": len(records)}


@celery_app.task(bind=True, max_retries=1, default_retry_delay=60, soft_time_limit=240, time_limit=300)
def lookup_register_university(self, query: str, country: str) -> dict:
    """On demand: a searched name the catalogue did not know is looked up in the register and stored."""
    from app.core.database import db
    from app.main import app as flask_app
    from app.services.register_facts_service import lookup

    try:
        with flask_app.app_context():
            found = lookup(db.session, query, country)
            return {"query": query, "country": country, "found": [{"id": f"db-{row.id}", "name": row.name} for row in found]}
    except Exception as error:
        logger.warning("Register lookup failed for %r in %s: %s", query, country, error)
        raise self.retry(exc=error)
