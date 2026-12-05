"""Anonymous trial calculation on the real engine and stored data, without saving anything.

Same inputs the demo seed uses for a full scenario: the validated junior market snapshot for the
role and country, the no-degree baseline and inflation from economic_indicators, salaries growing
with inflation (today's money). Missing data is reported as an error, never filled with a guess.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models import EconomicIndicator, MarketSnapshot
from app.schemas import MarketSnapshotSelection, ProjectionEvidence, SimulationProjectionRequest, TrialProjectionRequest
from app.services.economic_data_service import EconomicDataService
from app.services.market_ingestion_service import SUPPORTED_ROLES
from app.services.market_snapshot_service import MarketSnapshotService
from app.services.official_wage_service import METHODOLOGY_VERSION as OFFICIAL_METHODOLOGY
from app.services.simulation_projection_service import METHODOLOGY_VERSION, DeterministicProjectionEngine

logger = logging.getLogger(__name__)

COUNTRY_CURRENCY = {"Poland": "PLN", "Ukraine": "UAH"}
TRIAL_HORIZON_YEARS = 10
TRIAL_DISCOUNT_RATE = Decimal("5")
TRIAL_SELECTION = {"seniority": "junior", "minimum_confidence": "medium"}

# State-funded places unless a tuition is stated; the 5-year target is an example for the landing.
SHOWCASE_SCENARIOS = (
    ("warsaw-python", "Warsaw Tech · Python", {"country": "Poland", "career_target": "Python Backend Developer", "university": "Warsaw University of Technology", "study_years": Decimal("3.5"), "target_payback_years": 5}),
    ("knu-python", "KNU Kyiv · Python", {"country": "Ukraine", "career_target": "Python Backend Developer", "university": "Taras Shevchenko National University of Kyiv", "study_years": Decimal("4"), "target_payback_years": 5}),
    ("warsaw-law", "Univ. of Warsaw · Law", {"country": "Poland", "career_target": "Lawyer", "university": "University of Warsaw", "study_years": Decimal("5"), "target_payback_years": 5}),
    ("poland-nurse", "Nurse · Poland", {"country": "Poland", "career_target": "Nurse", "study_years": Decimal("3.5"), "target_payback_years": 5}),
    ("ukraine-teacher", "Teacher · Ukraine", {"country": "Ukraine", "career_target": "Teacher", "study_years": Decimal("4"), "target_payback_years": 5}),
)
# The salary-factor orbit compares everything with one reference: a junior in this role and country.
FACTOR_COUNTRY = "Poland"
FACTOR_ROLE = "Python Backend Developer"
FACTOR_ABROAD = "Ukraine"
NO_DATA = "No reliable salary data for this yet, so it is not counted."
# Fixed published figures for factors without a stored salary source (landing illustration only, never
# used by the projection engine). Update them from the next edition of each source.
INTERN_MONTHLY_MEDIAN = Decimal("6390")  # PLN gross per month, median for interns ("stażysta")
INTERN_SOURCE = "Sedlak & Sedlak, Moja Płaca: intern median, PLN gross"
AI_SKILLS_PREMIUM = Decimal("0.56")  # average wage premium for AI skills in the same job, 2024
AI_PREMIUM_SOURCE = "PwC 2025 Global AI Jobs Barometer, global average"
SHOWCASE_GRANT = Decimal("30000")
SHOWCASE_GRANT_REQUEST = {"country": "Poland", "career_target": "Python Backend Developer", "study_years": Decimal("3.5"), "annual_tuition": Decimal("20000"), "target_payback_years": 5}


def _snapshot_source_name(snapshot: MarketSnapshot) -> str:
    """The snapshot's own first source (job board, survey or Eurostat), so the visitor sees where it came from."""
    names = [str(item.get("name")) for item in (snapshot.sources or []) if isinstance(item, dict) and item.get("name")]
    level = "" if snapshot.seniority == "junior" or (names and "all-level" in names[0]) else f", {snapshot.seniority}"
    return (f"{names[0]}{level}" if names else "Dream Study market snapshot")[:255]


class TrialProjectionService:
    def __init__(self, db_session: Session) -> None:
        self.db = db_session

    def showcase(self) -> dict:
        """Fixed example scenarios for the public landing, calculated by the same engine."""
        scenarios = []
        for key, label, request in SHOWCASE_SCENARIOS:
            try:
                scenarios.append({"key": key, "label": label, "result": self.preview(TrialProjectionRequest(**request))})
            except AppError as error:
                logger.info("Showcase scenario %s skipped: %s", key, error)
        grant_example = None
        try:
            request = TrialProjectionRequest(**SHOWCASE_GRANT_REQUEST)
            grant_example = {
                "label": "Warsaw · Python backend, 3.5 years",
                "grant": SHOWCASE_GRANT,
                "without_grant": self.preview(request),
                "with_grant": self.preview(request, scholarships=SHOWCASE_GRANT),
            }
        except AppError as error:
            logger.info("Showcase grant example skipped: %s", error)
        return {"careers": self.options(), "scenarios": scenarios, "grant_example": grant_example, "salary_factors": self.salary_factors()}

    def _latest_snapshot(self, role: str, country: str, seniority: str) -> MarketSnapshot | None:
        return self.db.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.validation_status == "validated", MarketSnapshot.role == role, MarketSnapshot.country == country,
                   MarketSnapshot.seniority == seniority, MarketSnapshot.currency == COUNTRY_CURRENCY[country],
                   MarketSnapshot.salary_basis == "gross_annual", MarketSnapshot.confidence.in_(("medium", "high")))
            .order_by(MarketSnapshot.snapshot_date.desc(), MarketSnapshot.id.desc()).limit(1)
        ).scalar_one_or_none()

    def _usd_rate(self, country: str) -> Decimal | None:
        """Stored central-bank rate: units of the country's currency per US dollar."""
        row = self.db.execute(
            select(EconomicIndicator)
            .where(EconomicIndicator.country == country, EconomicIndicator.indicator == "fx_rate",
                   EconomicIndicator.unit == f"{COUNTRY_CURRENCY[country]} per USD")
            .order_by(EconomicIndicator.period.desc()).limit(1)
        ).scalar_one_or_none()
        return row.value if row is not None and row.value > 0 else None

    def salary_factors(self) -> dict | None:
        """Measured differences in yearly median pay around a junior reference; no data means no number.

        Every delta compares two validated market snapshots of the same salary basis. Location converts the
        other country's median at the stored central-bank USD rates. Degree uses the engine's stored no-degree
        baseline. AI impact and internships have no stored source, so they use fixed published figures
        (INTERN_MONTHLY_MEDIAN, AI_SKILLS_PREMIUM) and name that source.
        """
        base = self._latest_snapshot(FACTOR_ROLE, FACTOR_COUNTRY, "junior")
        if base is None:
            return None
        currency = COUNTRY_CURRENCY[FACTOR_COUNTRY]

        def money(value: Decimal) -> Decimal:
            return value.quantize(Decimal("1"))

        def factor(key: str, name: str, detail: str, start: Decimal | None = None, end: Decimal | None = None, source: str | None = None) -> dict:
            """A move from one measured median (start) to another (end); without both there is no number."""
            measured = start is not None and end is not None
            return {"key": key, "name": name, "detail": detail, "from_salary": money(start) if measured else None,
                    "delta": money(end) - money(start) if measured else None, "source_name": source if measured else None}

        location = factor("location", "Location", NO_DATA)
        abroad = self._latest_snapshot(FACTOR_ROLE, FACTOR_ABROAD, "junior")
        home_rate, abroad_rate = self._usd_rate(FACTOR_COUNTRY), self._usd_rate(FACTOR_ABROAD)
        if abroad is not None and home_rate and abroad_rate:
            abroad_in_home = abroad.median_salary * home_rate / abroad_rate
            location = factor("location", "Location", f"{FACTOR_COUNTRY} vs {FACTOR_ABROAD}, same role and level.",
                              abroad_in_home, base.median_salary, _snapshot_source_name(abroad))

        experience = factor("experience", "Experience", NO_DATA)
        mid = self._latest_snapshot(FACTOR_ROLE, FACTOR_COUNTRY, "mid")
        if mid is not None:
            experience = factor("experience", "Experience", "Junior to mid level, same role.", base.median_salary, mid.median_salary, _snapshot_source_name(mid))

        # The skill set is the role: compare with the lowest-paid other junior role we have data for.
        skills = factor("skills", "Skills", NO_DATA)
        others = [snapshot for role in SUPPORTED_ROLES if role != FACTOR_ROLE
                  if (snapshot := self._latest_snapshot(role, FACTOR_COUNTRY, "junior")) is not None]
        if others:
            lowest = min(others, key=lambda snapshot: snapshot.median_salary)
            skills = factor("skills", "Skills", f"Coding skills vs {lowest.role.lower()} work, both junior.",
                            lowest.median_salary, base.median_salary, _snapshot_source_name(lowest))

        # Degree: the engine's own no-degree baseline (official wage statistics) against the junior role.
        degree = factor("degree", "Degree", NO_DATA)
        try:
            economics = EconomicDataService(self.db).profile(FACTOR_COUNTRY)
        except Exception:  # noqa: BLE001 - a missing profile only leaves this factor without a number
            logger.warning("Economic profile unavailable for the degree factor", exc_info=True)
            economics = {}
        monthly_baseline = economics.get("baseline_monthly_wage")
        if monthly_baseline is not None:
            degree = factor("degree", "Degree", "No-degree baseline used by the calculator vs this junior role.",
                            Decimal(str(monthly_baseline)) * 12, base.median_salary,
                            str(economics.get("baseline_wage_source_name") or "Official wage statistics")[:255])

        # No stored salary source covers these two yet: fixed, published figures, labelled with their origin.
        intern_annual = INTERN_MONTHLY_MEDIAN * 12
        internships = factor("internships", "Internships", "From typical intern pay to a junior role.",
                             intern_annual, base.median_salary, INTERN_SOURCE)
        ai_impact = factor("ai_impact", "AI impact", "Same job with AI skills (global average premium).",
                           base.median_salary, base.median_salary * (1 + AI_SKILLS_PREMIUM), AI_PREMIUM_SOURCE)

        return {
            "country": FACTOR_COUNTRY, "currency": currency, "role": FACTOR_ROLE,
            "base_salary": money(base.median_salary), "base_source_name": _snapshot_source_name(base),
            # Order matches the six positions on the landing orbit.
            "factors": [location, degree, experience, ai_impact, skills, internships],
        }

    def options(self) -> list[dict]:
        """Role/country pairs the preview can calculate now: the snapshot it would pick for each pair."""
        rows = self.db.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.validation_status == "validated", MarketSnapshot.country.in_(COUNTRY_CURRENCY),
                   MarketSnapshot.confidence.in_(("medium", "high")))
        ).scalars()
        best: dict[tuple[str, str], MarketSnapshot] = {}
        rank = {"high": 3, "medium": 2}
        for snapshot in rows:
            if snapshot.role not in SUPPORTED_ROLES or snapshot.currency != COUNTRY_CURRENCY[snapshot.country]:
                continue
            # Same order as MarketSnapshotService.resolve_validated: exact junior level, newest, most confident.
            key = (snapshot.country, snapshot.role)
            order = (snapshot.seniority == TRIAL_SELECTION["seniority"], snapshot.snapshot_date, rank[snapshot.confidence], snapshot.sample_size or 0, snapshot.id)
            current = best.get(key)
            if current is None or order > (current.seniority == TRIAL_SELECTION["seniority"], current.snapshot_date, rank[current.confidence], current.sample_size or 0, current.id):
                best[key] = snapshot
        return sorted(({
            "country": snapshot.country,
            "currency": snapshot.currency,
            "career_target": snapshot.role,
            "median_salary": snapshot.median_salary,
            "seniority": snapshot.seniority,
            "salary_source": "official" if snapshot.methodology_version == OFFICIAL_METHODOLOGY else "listings",
        } for snapshot in best.values()), key=lambda item: (item["country"], item["career_target"]))

    def preview(self, payload: TrialProjectionRequest, scholarships: Decimal = Decimal("0")) -> dict:
        role = next((name for name in SUPPORTED_ROLES if name.casefold() == payload.career_target.strip().casefold()), None)
        if role is None:
            raise AppError("There is no salary data for this role yet", status_code=422)
        currency = COUNTRY_CURRENCY[payload.country]
        selection = MarketSnapshotSelection(**TRIAL_SELECTION)
        try:
            snapshot = MarketSnapshotService(self.db).resolve_validated(
                role=role, country=payload.country, currency=currency, seniority=selection.seniority,
                as_of_date=selection.as_of_date, max_age_days=selection.max_age_days,
                minimum_confidence=selection.minimum_confidence,
            )
        except AppError as error:
            raise AppError("Salary data for this role and country is unavailable right now", status_code=422) from error

        economics = EconomicDataService(self.db).profile(payload.country)
        inflation = economics.get("suggested_inflation_percent")
        monthly_baseline = economics.get("baseline_monthly_wage")
        if inflation is None or monthly_baseline is None:
            raise AppError("Economic data for this country is not loaded yet", status_code=422)
        baseline_annual = (Decimal(str(monthly_baseline)) * 12).quantize(Decimal("0.01"))
        inflation = Decimal(str(inflation))

        now = datetime.now(UTC)
        inflation_series = next((series for series in economics.get("series", []) if series.get("indicator") == "cpi_inflation"), {})
        evidence = [
            ProjectionEvidence(
                metric="target_start_salary", source_name=_snapshot_source_name(snapshot), source_reference=f"market_snapshot:{snapshot.id}",
                acquired_at=snapshot.acquired_at, country=snapshot.country, role=snapshot.role, seniority=snapshot.seniority,
                currency=snapshot.currency, sample_size=snapshot.sample_size, confidence=snapshot.confidence,
            ),
            ProjectionEvidence(
                metric="baseline_salary", source_name=str(economics.get("baseline_wage_source_name") or "Official wage statistics")[:255],
                source_reference=economics.get("baseline_wage_source_url") or "economic_indicators:baseline_wage", acquired_at=now, country=payload.country,
                role=role, seniority="junior", currency=currency, confidence="high",
            ),
            ProjectionEvidence(
                metric="inflation", source_name=f"{inflation_series.get('source_name') or 'CPI inflation'} (median {economics.get('inflation_window') or 'recent years'})"[:255],
                source_reference=inflation_series.get("source_url") or "economic_indicators:cpi_inflation",
                acquired_at=now, country=payload.country, role=role, seniority="junior", currency=currency, confidence="high",
            ),
        ]
        request = SimulationProjectionRequest(
            annual_start_salary=snapshot.median_salary,
            baseline_annual_salary=baseline_annual,
            # Growth equal to inflation on both paths: flat salaries in today's money.
            annual_salary_growth_percent=inflation, baseline_salary_growth_percent=inflation,
            foregone_income_percent=Decimal("100"), horizon_years=TRIAL_HORIZON_YEARS,
            discount_rate_percent=TRIAL_DISCOUNT_RATE, inflation_percent=inflation,
            job_search_months=payload.job_search_months, target_payback_years=payload.target_payback_years,
            scholarships_and_grants=scholarships,
            evidence=evidence,
        )
        assumptions = {
            "currency": currency, "country": payload.country, "career_target": role,
            "study_duration_years": payload.study_years, "annual_tuition": payload.annual_tuition,
        }
        result = DeterministicProjectionEngine.calculate(assumptions, request, (snapshot.salary_min, snapshot.salary_max))

        return {
            "methodology_version": METHODOLOGY_VERSION,
            "country": payload.country,
            "career_target": role,
            "university": payload.university or None,
            "currency": currency,
            "study_years": payload.study_years,
            "annual_tuition": payload.annual_tuition,
            "total_direct_cost": result["total_direct_cost"],
            "opportunity_cost": result["opportunity_cost"],
            "total_investment": result["total_investment"],
            "estimated_start_salary": result["estimated_start_salary"],
            "baseline_annual_salary": baseline_annual,
            "inflation_percent": inflation,
            "job_search_months": payload.job_search_months,
            "horizon_years": TRIAL_HORIZON_YEARS,
            "roi_percent": result["roi_percent"],
            "payback_months": result["payback_months"],
            "payback_from_enrollment_months": result["payback_from_enrollment_months"],
            "target_payback_years": result["target_payback_years"],
            "payback_within_target": result["payback_within_target"],
            "payback_target_gap_months": result["payback_target_gap_months"],
            "scenarios": [
                {
                    "scenario": item["scenario"],
                    "start_salary": Decimal(item["start_salary"]),
                    "roi_percent": None if item["roi_percent"] is None else Decimal(item["roi_percent"]),
                    "payback_months": item["payback_months"],
                }
                for item in result["scenario_outcomes"]
            ],
            "trajectory": [
                {
                    "year": point["year"],
                    "target_salary": Decimal(str(point["target_salary"])).quantize(Decimal("0.01")),
                    "baseline_salary": Decimal(str(point["baseline_salary"])).quantize(Decimal("0.01")),
                    "cumulative_incremental_earnings": Decimal(str(point["cumulative_incremental_earnings"])).quantize(Decimal("0.01")),
                }
                for point in result["salary_trajectory"]
            ],
            "sources": [
                {
                    "metric": item.metric, "source_name": item.source_name, "source_reference": item.source_reference,
                    "sample_size": item.sample_size, "confidence": item.confidence,
                }
                for item in evidence
            ],
        }
