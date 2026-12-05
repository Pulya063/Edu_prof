import json
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from app.models import EconomicIndicator
from app.schemas import ProjectionEvidence, SimulationProjectionRequest
from app.services.career_ladder_service import BASELINE_PATH, TARGET_PATH, CareerLadderService
from app.services.experience_curve_service import (
    ExperienceCurveService,
    curve_from_band_means,
    extend_ladder,
    ses_years,
)
from app.services.simulation_projection_service import DeterministicProjectionEngine

# Eurostat SES 2022, Poland, mean monthly earnings (PLN): ICT sector J and the whole economy.
IT_POLAND = {"Y_LT30": Decimal("8966"), "Y30-49": Decimal("13124"), "Y_GE50": Decimal("12139")}
ALL_POLAND = {"Y_LT30": Decimal("5591"), "Y30-49": Decimal("6950"), "Y_GE50": Decimal("6367")}


def test_curve_grows_at_the_measured_rate_and_never_falls():
    curve = curve_from_band_means(IT_POLAND, 31)
    assert curve[0] == Decimal("1")
    # 13124 / 8966 over 13.5 years of experience is about 2.86% a year.
    assert curve[1] == Decimal("1.0286")
    assert abs(curve[16] / curve[3] - Decimal("1.4433")) < Decimal("0.001")
    # The 50+ band earns less than 30-49 (older cohorts): pay stays level instead of falling.
    assert curve[17] == curve[30] == max(curve)
    assert all(later >= earlier for earlier, later in zip(curve, curve[1:]))


def test_curve_needs_two_bands():
    assert curve_from_band_means({"Y_LT30": Decimal("8966")}, 10) == []


def test_market_ladder_keeps_climbing_after_senior_at_the_official_rate():
    ladder = [Decimal("1")] * 2 + [Decimal("1.5")] * 3 + [Decimal("2.2")] * 5
    curve = curve_from_band_means(IT_POLAND, 10)
    combined = extend_ladder(ladder, curve, 10)
    assert combined[:6] == ladder[:6]
    assert combined[6] == (Decimal("2.2") * curve[6] / curve[5]).quantize(Decimal("0.0001"))
    assert combined[9] > combined[6] > Decimal("2.2")
    # No market levels: the official curve is the whole answer; no curve: the ladder as it was.
    assert extend_ladder([], curve, 10) == curve
    assert extend_ladder(ladder, [], 10) == ladder


def test_baseline_gains_experience_from_the_first_study_year():
    curve = curve_from_band_means(ALL_POLAND, 10)
    payload = SimulationProjectionRequest(
        annual_start_salary=Decimal("100000"), baseline_annual_salary=Decimal("40000"), horizon_years=3,
        baseline_career_ladder=curve,
    )
    result = DeterministicProjectionEngine.calculate({"study_duration_years": 3, "annual_tuition": 0, "currency": "PLN"}, payload)
    baselines = [Decimal(point["baseline_salary"]) for point in result["salary_trajectory"]]
    # Year 1 after a 3-year degree is the 4th year of work for the person who did not study.
    assert baselines == [(Decimal("40000") * curve[index]).quantize(Decimal("0.01")) for index in (3, 4, 5)]
    foregone = Decimal(result["cost_breakdown"]["baseline_income_during_study"])
    assert foregone == (Decimal("40000") * (curve[0] + curve[1] + curve[2])).quantize(Decimal("0.01"))


def test_survey_editions_newest_first():
    assert ses_years(date(2026, 1, 1)) == [2026, 2022]
    assert ses_years(date(2025, 6, 1)) == [2022]


def _eurostat(values: dict[str, int]):
    order = ["TOTAL", "Y_LT30", "Y30-49", "Y_GE50"]
    body = {
        "id": ["freq", "sex", "indic_se", "age", "sizeclas", "nace_r2", "unit", "geo", "time"],
        "size": [1, 1, 1, len(order), 1, 1, 1, 1, 1],
        "dimension": {"age": {"category": {"index": {code: index for index, code in enumerate(order)}}}},
        "value": {str(order.index(code)): value for code, value in values.items()},
    }
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if "earn_ses26_20" in str(request.url):
            return httpx.Response(404, json={"error": "unknown dataset"})
        return httpx.Response(200, content=json.dumps(body))

    return httpx.Client(transport=httpx.MockTransport(handler)), requested


def test_refresh_stores_the_newest_published_edition(db_session):
    client, requested = _eurostat({"TOTAL": 11887, "Y_LT30": 8966, "Y30-49": 13124, "Y_GE50": 12139})
    service = ExperienceCurveService(db_session, client=client)
    result = service.refresh("Poland", ["J"], today=date(2027, 3, 1))
    assert result == {"country": "Poland", "geo": "PL", "sectors": {"J": 2022}}
    assert "earn_ses26_20" in requested[0] and "earn_ses22_20" in requested[1]
    year, bands, _acquired = service.stored_bands("Poland", "J")
    assert year == 2022 and bands == IT_POLAND
    # A second refresh with the same figures updates nothing.
    service.refresh("Poland", ["J"], today=date(2027, 3, 1))
    assert db_session.query(EconomicIndicator).filter(EconomicIndicator.indicator.like("ses_pay:J:%")).count() == 3


def _store(db_session, country: str, sector: str, bands: dict[str, Decimal], year: int = 2022) -> None:
    for band, value in bands.items():
        db_session.add(EconomicIndicator(
            country=country, indicator=f"ses_pay:{sector}:{band}", period=date(year, 10, 1), value=value,
            unit="national currency per month", source_name="Eurostat SES 2022", source_url="https://ec.europa.eu/eurostat",
            acquired_at=datetime(2026, 11, 1, tzinfo=UTC),
        ))
    db_session.commit()


def _payload(country: str = "Poland", currency: str = "PLN", **extra) -> SimulationProjectionRequest:
    evidence = ProjectionEvidence(
        metric="target_start_salary", source_name="Typed by the user", source_reference="manual", acquired_at=datetime.now(UTC),
        country=country, role="Python Backend Developer", seniority="junior", currency=currency, confidence="medium",
    )
    return SimulationProjectionRequest(annual_start_salary=Decimal("90000"), baseline_annual_salary=Decimal("50000"),
                                       horizon_years=8, evidence=[evidence], auto_assumptions=True, **extra)


ASSUMPTIONS = {"career_target": "Python Backend Developer", "country": "Poland", "currency": "PLN", "study_duration_years": 3}


def test_attach_uses_the_official_curve_when_the_market_has_no_level_data(db_session):
    _store(db_session, "Poland", "J", IT_POLAND)
    _store(db_session, "Poland", "B-S_X_O", ALL_POLAND)
    resolved = CareerLadderService(db_session).attach(ASSUMPTIONS, _payload(), fetch=False)
    assert resolved.career_ladder == curve_from_band_means(IT_POLAND, 8)
    assert resolved.baseline_career_ladder == curve_from_band_means(ALL_POLAND, 11)
    curves = {item.seniority: item for item in resolved.evidence if item.metric == "experience_curve"}
    assert set(curves) == {TARGET_PATH, BASELINE_PATH}
    assert curves[TARGET_PATH].source_reference == "economic_indicators:ses_pay:Poland:J:2022"
    assert curves[TARGET_PATH].confidence == "medium"

    # A recalculation reads the edition the saved forecast cited, even after a newer one is stored.
    _store(db_session, "Poland", "J", {band: value * 2 for band, value in reversed(list(IT_POLAND.items()))}, year=2026)
    saved = _payload().model_copy(update={"evidence": resolved.evidence})
    again = CareerLadderService(db_session).attach(ASSUMPTIONS, saved, fetch=False)
    assert again.career_ladder == resolved.career_ladder
    # A new forecast takes the newest edition.
    fresh = CareerLadderService(db_session).attach(ASSUMPTIONS, _payload(), fetch=False)
    assert next(item for item in fresh.evidence if item.seniority == TARGET_PATH).source_reference.endswith(":J:2026")


def test_attach_falls_back_to_the_eu_average_with_low_confidence(db_session):
    _store(db_session, "European Union", "J", IT_POLAND)
    assumptions = {**ASSUMPTIONS, "country": "Ukraine", "currency": "UAH"}
    resolved = CareerLadderService(db_session).attach(assumptions, _payload("Ukraine", "UAH"), fetch=False)
    assert resolved.career_ladder == curve_from_band_means(IT_POLAND, 8)
    record = next(item for item in resolved.evidence if item.metric == "experience_curve")
    assert record.confidence == "low" and "EU-27 average" in record.source_name and record.country == "Ukraine"


def test_attach_without_any_data_changes_nothing(db_session):
    payload = _payload()
    assert CareerLadderService(db_session).attach(ASSUMPTIONS, payload, fetch=False) is payload
