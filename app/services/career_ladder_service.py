"""How pay grows with experience after the first job, from career-level market data.

Deterministic and sourced: the median pay of junior, mid and senior listings (or survey answers) for the
same role, country and currency. The first year after graduating is paid at the starting level, year 3 at
the mid level and year 6 at the senior level; in between, pay rises evenly from one level to the next (yearly
raises, not one jump at a promotion), and after the last known level it stays there. A level with no data
ends the ladder, so nothing is estimated. A level that pays less than the one before it (a sampling artefact
between different listings) keeps the previous level's pay.

Experience: after the last market level, or for every year when no level data exists, pay follows the
official pay-by-experience curve of the role's sector (Eurostat SES, see ExperienceCurveService) instead of
staying flat. The pay without the degree follows the whole economy's curve from the first study year,
because that person keeps working and gaining experience while the student studies.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MarketSnapshot
from app.schemas import ProjectionEvidence, SimulationProjectionRequest
from app.services.experience_curve_service import ALL_SECTORS, ExperienceCurveService, extend_ladder

logger = logging.getLogger(__name__)

LEVELS = ("junior", "mid", "senior")
# Years after graduating spent at each level before the next one.
YEARS_AT_LEVEL = {"junior": 2, "mid": 3}
MAX_AGE_DAYS = 365
# The evidence "seniority" field tells which path an experience_curve record belongs to.
TARGET_PATH = "with the degree"
BASELINE_PATH = "without the degree"


def ladder_from_medians(start_level: str, start_pay: Decimal, medians: dict[str, Decimal], horizon_years: int) -> list[Decimal]:
    """Multiplier of the starting pay for each year after graduating; empty when no later level is known."""
    if start_level not in LEVELS or start_pay <= 0:
        return []
    order = LEVELS[LEVELS.index(start_level):]
    known: list[tuple[str, Decimal]] = [(start_level, Decimal("1"))]
    for level in order[1:]:
        median = medians.get(level)
        if median is None or median <= 0:
            break
        known.append((level, max(known[-1][1], (median / start_pay).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))))
    if len(known) == 1:
        return []
    # The year each known level is reached: the start in year 1, then after the years spent at each level.
    anchors: list[tuple[int, Decimal]] = []
    year = 1
    for level, multiplier in known:
        anchors.append((year, multiplier))
        year += YEARS_AT_LEVEL.get(level, 0)
    ladder: list[Decimal] = []
    for current in range(1, horizon_years + 1):
        before = max((anchor for anchor in anchors if anchor[0] <= current), key=lambda anchor: anchor[0])
        after = next((anchor for anchor in anchors if anchor[0] > current), None)
        if after is None:
            ladder.append(before[1])
        else:
            share = Decimal(current - before[0]) / Decimal(after[0] - before[0])
            ladder.append((before[1] + (after[1] - before[1]) * share).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
    return ladder


def _role_sector(role: str) -> str:
    """NACE section of a catalogue role (its Eurostat SES cell); the whole economy otherwise."""
    from app.services.market_ingestion_service import ROLE_CATALOG

    spec = next((value for name, value in ROLE_CATALOG.items() if name.casefold() == role.strip().casefold()), None)
    return spec["ses"][1] if spec and "ses" in spec else ALL_SECTORS


class CareerLadderService:
    def __init__(self, db_session: Session) -> None:
        self.db = db_session

    def _latest(self, role: str, country: str, currency: str, level: str) -> MarketSnapshot | None:
        cutoff = date.today() - timedelta(days=MAX_AGE_DAYS)
        return self.db.execute(
            select(MarketSnapshot).where(
                MarketSnapshot.validation_status == "validated",
                func.lower(MarketSnapshot.role) == role.strip().lower(),
                func.lower(MarketSnapshot.country) == country.strip().lower(),
                func.lower(MarketSnapshot.seniority) == level,
                MarketSnapshot.currency == currency.upper(),
                MarketSnapshot.salary_basis == "gross_annual",
                MarketSnapshot.snapshot_date >= cutoff,
            ).order_by(MarketSnapshot.snapshot_date.desc(), MarketSnapshot.id.desc()).limit(1)
        ).scalar_one_or_none()

    def _fetch(self, role: str, country: str, currency: str, level: str) -> MarketSnapshot | None:
        """Read current listings at this level for a catalogue role; None when no source has enough."""
        from flask import current_app, has_app_context

        from app.services.market_ingestion_service import ROLE_CATALOG, MarketIngestionService, MarketProviderError

        # Tests never reach live job boards; stored snapshots are enough for them.
        if has_app_context() and current_app.config.get("TESTING"):
            return None
        if not any(name.casefold() == role.strip().casefold() for name in ROLE_CATALOG):
            return None
        try:
            return MarketIngestionService(self.db).fetch_level(role, country, level, currency)
        except (MarketProviderError, httpx.HTTPError, ValueError, KeyError) as error:
            logger.info("No %s salary data for %s in %s: %s", level, role, country, error)
            return None

    def _market_ladder(self, assumptions: dict, payload: SimulationProjectionRequest, fetch: bool, recalculation: bool) -> tuple[list[Decimal], list[MarketSnapshot]]:
        """Junior → mid → senior multipliers from market medians, and the snapshots they came from."""
        start = next((item for item in payload.evidence if item.metric == "target_start_salary"), None)
        start_level = (start.seniority if start else "").strip().casefold()
        if start_level not in LEVELS:
            return [], []
        role, country, currency = assumptions["career_target"], assumptions["country"], assumptions["currency"]
        stored = [item for item in payload.evidence if item.metric == "career_level"]
        snapshots: dict[str, MarketSnapshot] = {}
        if recalculation:
            # A recalculation reuses exactly the snapshots the saved forecast used.
            for item in stored:
                reference = item.source_reference.removeprefix("market_snapshot:")
                snapshot = self.db.get(MarketSnapshot, int(reference)) if reference.isdigit() else None
                if snapshot is not None:
                    snapshots[snapshot.seniority.casefold()] = snapshot
        else:
            for level in LEVELS[LEVELS.index(start_level) + 1:]:
                snapshot = self._latest(role, country, currency, level) or (self._fetch(role, country, currency, level) if fetch else None)
                if snapshot is None:
                    break
                snapshots[level] = snapshot

        # Ratios compare market medians with each other. A start salary from the market is that median;
        # a salary the person typed grows by the market's level-to-level ratios.
        if start is not None and start.source_reference.startswith("market_snapshot:"):
            start_pay = payload.annual_start_salary
        else:
            base = self._latest(role, country, currency, start_level)
            if base is None:
                return [], []
            start_pay = base.median_salary
        ladder = ladder_from_medians(start_level, start_pay, {level: item.median_salary for level, item in snapshots.items()}, payload.horizon_years)
        if not ladder:
            return [], []
        used: list[MarketSnapshot] = []
        for level in LEVELS[LEVELS.index(start_level) + 1:]:
            if level not in snapshots:
                break
            used.append(snapshots[level])
        return ladder, used

    def _curve(self, assumptions: dict, payload: SimulationProjectionRequest, path: str, sector: str, length: int,
               fetch: bool, recalculation: bool) -> dict | None:
        """A new forecast reads the newest survey edition; a recalculation the edition its forecast cited."""
        from flask import current_app, has_app_context

        service = ExperienceCurveService(self.db)
        if not recalculation:
            # Tests never reach Eurostat; stored figures are enough for them.
            live = fetch and not (has_app_context() and current_app.config.get("TESTING"))
            return service.curve(assumptions["country"], sector, length, fetch=live)
        cited = next((item for item in payload.evidence if item.metric == "experience_curve" and item.seniority == path), None)
        parsed = ExperienceCurveService.parse_reference(cited.source_reference) if cited else None
        if parsed is None:
            return None
        return service.curve(assumptions["country"], parsed[1], length, fetch=False, year=parsed[2])

    def attach(self, assumptions: dict, payload: SimulationProjectionRequest, fetch: bool) -> SimulationProjectionRequest:
        """The payload with yearly pay multipliers for both paths and one evidence record per source used."""
        if payload.career_ladder is not None or payload.annual_start_salary is None:
            return payload
        role, country, currency = assumptions["career_target"], assumptions["country"], assumptions["currency"]
        horizon = payload.horizon_years
        # A saved forecast carries its ladder sources as evidence; a new one has none yet.
        recalculation = any(item.metric in {"career_level", "experience_curve"} for item in payload.evidence)
        ladder, used = self._market_ladder(assumptions, payload, fetch, recalculation)

        study_years = int(Decimal(str(assumptions.get("study_duration_years") or 0)))
        target_curve = self._curve(assumptions, payload, TARGET_PATH, _role_sector(role), horizon, fetch, recalculation)
        baseline_curve = self._curve(assumptions, payload, BASELINE_PATH, ALL_SECTORS, study_years + horizon, fetch, recalculation)
        target = extend_ladder(ladder, target_curve["multipliers"] if target_curve else [], horizon)

        evidence = [item for item in payload.evidence if item.metric not in {"career_level", "experience_curve"}]
        now = datetime.now(UTC)
        for snapshot in used:
            level = snapshot.seniority.casefold()
            evidence.append(ProjectionEvidence(
                metric="career_level", source_name=f"Dream Study market snapshot, {level} pay"[:255], source_reference=f"market_snapshot:{snapshot.id}",
                acquired_at=snapshot.acquired_at or now, country=snapshot.country, role=snapshot.role, seniority=level,
                currency=snapshot.currency, sample_size=snapshot.sample_size, confidence=snapshot.confidence,
            ))
        for curve, path in ((target_curve, TARGET_PATH), (baseline_curve, BASELINE_PATH)):
            if not curve:
                continue
            area = "all sectors" if curve["sector"] == ALL_SECTORS else f"NACE {curve['sector']}"
            place = curve["country"] if curve["own_country"] else f"EU-27 average; no {country} data"
            evidence.append(ProjectionEvidence(
                metric="experience_curve",
                source_name=f"Eurostat SES {curve['year']}, pay by age in {area} ({place}): pay {path} grows with experience"[:255],
                source_reference=curve["reference"], acquired_at=curve["acquired_at"] or now, country=country, role=role, seniority=path,
                currency=currency, sample_size=None, confidence="medium" if curve["own_country"] else "low",
            ))

        update: dict = {"evidence": evidence[:20]}
        if target:
            update["career_ladder"] = target
        if baseline_curve:
            update["baseline_career_ladder"] = baseline_curve["multipliers"]
        if len(update) == 1:
            return payload
        return payload.model_copy(update=update)
