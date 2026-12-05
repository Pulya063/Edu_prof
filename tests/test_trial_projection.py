from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.models import EconomicIndicator, MarketSnapshot


def _seed_ukraine_python(db_session) -> None:
    """KNU Python reference: median 546 450 UAH, baseline 15 000 UAH a month, CPI 12.73 %."""
    now = datetime.now(UTC)
    db_session.add(MarketSnapshot(
        role="Python Backend Developer", country="Ukraine", seniority="junior", snapshot_date=date.today() - timedelta(days=3),
        currency="UAH", salary_basis="gross_annual", salary_min=Decimal("430603.00"), median_salary=Decimal("546450.00"),
        salary_max=Decimal("710385.00"), vacancy_count=40, sources=[{"name": "test", "reference": "test:1"}], acquired_at=now,
        sample_size=40, confidence="high", methodology_version="market-normalization-v1", validation_status="validated",
        fingerprint="a" * 64,
    ))
    common = {"country": "Ukraine", "source_name": "test", "source_url": "https://example.org", "acquired_at": now}
    for year in range(2021, 2026):
        db_session.add(EconomicIndicator(indicator="cpi_inflation", period=date(year, 12, 31), value=Decimal("12.73"), unit="percent", **common))
    db_session.add(EconomicIndicator(indicator="median_vacancy_wage", period=date(2026, 11, 4), value=Decimal("15000"), unit="UAH per month", **common))
    db_session.commit()


def test_trial_preview_matches_hand_calculated_reference(client, db_session):
    _seed_ukraine_python(db_session)
    response = client.post("/api/roi/preview", json={
        "country": "Ukraine", "career_target": "python backend developer", "university": "KNU",
        "study_years": 4, "annual_tuition": 0, "job_search_months": 3, "target_payback_years": 3,
    })

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    # Investment = 4 years × 180 000 UAH of baseline income given up, no tuition.
    assert body["total_investment"] == 720000.0
    assert body["currency"] == "UAH" and body["career_target"] == "Python Backend Developer"
    # Year 1: 546 450 × 9/12 − 180 000 = 229 837.5; then 366 450 a year -> 12 + ceil(16.05) = 29 months.
    assert body["payback_months"] == 29
    assert body["payback_from_enrollment_months"] == 48 + 29
    assert body["payback_within_target"] is True
    assert [item["scenario"] for item in body["scenarios"]] == ["pessimistic", "base", "optimistic"]
    assert len(body["trajectory"]) == 10
    assert {item["metric"] for item in body["sources"]} == {"target_start_salary", "baseline_salary", "inflation"}
    assert body["sources"][0]["source_name"] == "test"


def test_trial_preview_saves_nothing(client, db_session):
    from app.models import SimulationProjection

    _seed_ukraine_python(db_session)
    client.post("/api/roi/preview", json={"country": "Ukraine", "career_target": "Python Backend Developer"})

    assert db_session.query(SimulationProjection).count() == 0


def test_trial_preview_reports_missing_data_instead_of_guessing(client, db_session):
    response = client.post("/api/roi/preview", json={"country": "Poland", "career_target": "Lawyer"})

    assert response.status_code == 422


def test_trial_preview_rejects_unknown_country(client):
    response = client.post("/api/roi/preview", json={"country": "Germany", "career_target": "Lawyer"})

    assert response.status_code == 422


def test_trial_options_list_only_roles_with_data(client, db_session):
    _seed_ukraine_python(db_session)

    options = client.get("/api/roi/preview/options").get_json()

    assert options == [{"country": "Ukraine", "currency": "UAH", "career_target": "Python Backend Developer", "median_salary": 546450.0,
                        "seniority": "junior", "salary_source": "listings"}]


def test_showcase_contains_only_cases_with_data_and_can_be_cached(client, db_session):
    _seed_ukraine_python(db_session)

    response = client.get("/api/roi/preview/showcase")

    assert response.status_code == 200 and "max-age=600" in response.headers["Cache-Control"]
    body = response.get_json()
    assert [item["key"] for item in body["scenarios"]] == ["knu-python"]
    assert body["scenarios"][0]["result"]["payback_months"] == 29
    assert body["grant_example"] is None and len(body["careers"]) == 1


def test_showcase_grant_lowers_investment_by_the_grant(client, db_session):
    now = datetime.now(UTC)
    db_session.add(MarketSnapshot(
        role="Python Backend Developer", country="Poland", seniority="junior", snapshot_date=date.today(), currency="PLN",
        salary_basis="gross_annual", salary_min=Decimal("104400"), median_salary=Decimal("114000"), salary_max=Decimal("146340"), vacancy_count=11,
        sources=[{"name": "test", "reference": "test:1"}], acquired_at=now, sample_size=11, confidence="medium",
        methodology_version="listing-quartiles-v2", validation_status="validated", fingerprint="b" * 64,
    ))
    common = {"country": "Poland", "source_name": "test", "source_url": "https://example.org", "acquired_at": now}
    for year in range(2021, 2026):
        db_session.add(EconomicIndicator(indicator="cpi_inflation", period=date(year, 12, 31), value=Decimal("5.06"), unit="percent", **common))
    db_session.add(EconomicIndicator(indicator="minimum_wage", period=date(2026, 7, 1), value=Decimal("4806"), unit="PLN per month", **common))
    db_session.commit()

    example = client.get("/api/roi/preview/showcase").get_json()["grant_example"]

    assert example["without_grant"]["total_investment"] - example["with_grant"]["total_investment"] == 30000.0
    assert example["with_grant"]["payback_months"] < example["without_grant"]["payback_months"]


def _snapshot(role, country, seniority, median, fingerprint, currency=None, confidence="high"):
    now = datetime.now(UTC)
    return MarketSnapshot(
        role=role, country=country, seniority=seniority, snapshot_date=date.today(), currency=currency or {"Poland": "PLN", "Ukraine": "UAH"}[country],
        salary_basis="gross_annual", salary_min=Decimal(median) * Decimal("0.8"), median_salary=Decimal(median), salary_max=Decimal(median) * Decimal("1.3"),
        vacancy_count=30, sources=[{"name": f"Board, {seniority} {role}", "reference": "test:1"}], acquired_at=now, sample_size=30,
        confidence=confidence, methodology_version="listing-quartiles-v2", validation_status="validated", fingerprint=fingerprint * 64,
    )


def test_salary_factors_are_measured_differences_and_no_data_has_no_number(client, db_session):
    db_session.add_all([
        _snapshot("Python Backend Developer", "Poland", "junior", "112452", "c"),
        _snapshot("Python Backend Developer", "Poland", "mid", "206496", "d"),
        _snapshot("Lawyer", "Poland", "junior", "76200", "e"),
        _snapshot("Accountant", "Poland", "junior", "78000", "f"),
        _snapshot("Python Backend Developer", "Ukraine", "junior", "546450", "g"),
        # Low confidence is not evidence: it must not become the "lowest-paid role".
        _snapshot("Teacher", "Poland", "junior", "40000", "h", confidence="low"),
    ])
    common = {"source_name": "central bank", "source_url": "https://example.org", "acquired_at": datetime.now(UTC), "indicator": "fx_rate", "period": date.today()}
    db_session.add_all([
        EconomicIndicator(country="Poland", value=Decimal("4"), unit="PLN per USD", **common),
        EconomicIndicator(country="Ukraine", value=Decimal("40"), unit="UAH per USD", **common),
    ])
    db_session.commit()

    factors = client.get("/api/roi/preview/showcase").get_json()["salary_factors"]

    assert factors["base_salary"] == 112452.0 and factors["currency"] == "PLN"
    by_key = {item["key"]: item for item in factors["factors"]}
    assert [item["key"] for item in factors["factors"]] == ["location", "degree", "experience", "ai_impact", "skills", "internships"]
    # Each factor is a move between two measured medians: from_salary + delta is where it leads.
    assert (by_key["experience"]["from_salary"], by_key["experience"]["delta"]) == (112452.0, 94044.0)
    assert (by_key["skills"]["from_salary"], by_key["skills"]["delta"]) == (76200.0, 36252.0) and "lawyer" in by_key["skills"]["detail"]
    # 546 450 UAH at 40 UAH and 4 PLN per USD is 54 645 PLN; Poland pays the reference 112 452.
    assert (by_key["location"]["from_salary"], by_key["location"]["delta"]) == (54645.0, 57807.0)
    # Without a stored no-degree baseline the degree factor has no number.
    assert by_key["degree"]["delta"] is None and by_key["degree"]["from_salary"] is None and by_key["degree"]["source_name"] is None
    # No stored source covers these two: fixed published figures, always labelled with their origin.
    assert (by_key["ai_impact"]["from_salary"], by_key["ai_impact"]["delta"]) == (112452.0, 62973.0) and "PwC" in by_key["ai_impact"]["source_name"]
    assert (by_key["internships"]["from_salary"], by_key["internships"]["delta"]) == (76680.0, 35772.0) and "Moja" in by_key["internships"]["source_name"]


def test_salary_factor_degree_uses_the_calculator_no_degree_baseline(client, db_session):
    db_session.add(_snapshot("Python Backend Developer", "Poland", "junior", "112452", "j"))
    common = {"country": "Poland", "source_name": "minimum wage source", "source_url": "https://example.org", "acquired_at": datetime.now(UTC)}
    for year in range(2021, 2026):
        db_session.add(EconomicIndicator(indicator="cpi_inflation", period=date(year, 12, 31), value=Decimal("5.06"), unit="percent", **common))
    db_session.add(EconomicIndicator(indicator="minimum_wage", period=date(2026, 7, 1), value=Decimal("4806"), unit="PLN per month", **common))
    db_session.commit()

    factors = client.get("/api/roi/preview/showcase").get_json()["salary_factors"]
    degree = next(item for item in factors["factors"] if item["key"] == "degree")

    # 4 806 PLN a month is 57 672 a year; the junior reference is 112 452.
    assert (degree["from_salary"], degree["delta"]) == (57672.0, 54780.0) and degree["source_name"]


def test_salary_factors_are_left_out_without_the_reference_salary(client, db_session):
    db_session.add(_snapshot("Lawyer", "Poland", "junior", "76200", "i"))
    db_session.commit()

    assert client.get("/api/roi/preview/showcase").get_json()["salary_factors"] is None
