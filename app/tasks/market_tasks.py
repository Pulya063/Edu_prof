import logging

from app.core.celery_app import celery_app

logger = logging.getLogger(__name__)

@celery_app.task(bind=True, max_retries=3, default_retry_delay=120)
def refresh_market_snapshot(self, role: str, country: str, currency: str) -> dict:
    """Fetch live salary listings for a supported role/country pair and store a snapshot."""
    from app.core.database import db
    from app.main import app as flask_app
    from app.services.official_wage_service import refresh_salary_snapshot

    try:
        with flask_app.app_context():
            result = refresh_salary_snapshot(db.session, role, country, currency)
            if result:
                snapshot, created, origin = result
                return {"role": role, "snapshot_id": snapshot.id, "created": created, "origin": origin}
            return {"role": role, "snapshot_id": None, "created": False, "reason": "no live provider for this role and country"}
    except Exception as error:
        logger.warning("Market snapshot refresh failed for %s: %s", role, error)
        raise self.retry(exc=error)

@celery_app.task(bind=True, max_retries=2, default_retry_delay=300)
def refresh_market_snapshot_batch(self, roles: list[dict] | None = None) -> dict:
    """Batch refresh market snapshots. roles = [{"role": "SE", "country": "US", "currency": "USD"}]"""
    if not roles:
        # Example default list for scheduled runs
        from app.services.market_ingestion_service import SUPPORTED_ROLES
        roles = [
            {"role": role, "country": country, "currency": currency}
            for role in SUPPORTED_ROLES
            for country, currency in (("Poland", "PLN"), ("Ukraine", "UAH"))
        ]
        
    results = {"total": len(roles), "attempted": 0}
    for item in roles:
        refresh_market_snapshot.delay(item["role"], item.get("country", "United States"), item.get("currency", "USD"))
        results["attempted"] += 1
        
    return results


@celery_app.task(bind=True, max_retries=3, default_retry_delay=600)
def refresh_experience_curves(self) -> list[dict]:
    """Official pay-by-experience profiles (Eurostat SES); picks up a new survey edition when it appears."""
    from app.core.database import db
    from app.main import app as flask_app
    from app.services.experience_curve_service import refresh_all

    try:
        with flask_app.app_context():
            return refresh_all(db.session)
    except Exception as error:
        logger.warning("Experience curve refresh failed: %s", error)
        raise self.retry(exc=error)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=600)
def refresh_career_levels(self) -> dict:
    """Mid and senior pay for every catalogue role, so the market part of the ladder stays current."""
    from app.core.database import db
    from app.main import app as flask_app
    from app.services.economic_data_service import COUNTRIES
    from app.services.market_ingestion_service import ROLE_CATALOG, MarketIngestionService

    stored, failed = 0, 0
    with flask_app.app_context():
        ingestion = MarketIngestionService(db.session)
        for role in ROLE_CATALOG:
            for country, meta in COUNTRIES.items():
                for level in ("mid", "senior"):
                    try:
                        ingestion.fetch_level(role, country, level, meta["currency"])
                        stored += 1
                    except Exception as error:  # a role without a level source is normal, not a failure of the batch
                        db.session.rollback()
                        failed += 1
                        logger.info("No %s pay for %s in %s: %s", level, role, country, error)
    return {"stored": stored, "skipped": failed}
