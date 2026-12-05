"""Pay grows with inflation plus the economy's real wage growth (Eurostat average salary), on both salary lines."""
from datetime import UTC, date, datetime
from decimal import Decimal

from app.models import EconomicIndicator
from app.schemas import SimulationProjectionRequest
from app.services.economic_data_service import EconomicDataService
from app.services.projection_assumptions import ProjectionAssumptions


def _seed(db_session, wages):
    common = {"country": "Poland", "source_name": "test", "source_url": "https://example.org", "acquired_at": datetime.now(UTC)}
    for year in range(2019, 2026):
        db_session.add(EconomicIndicator(indicator="cpi_inflation", period=date(year, 12, 31), value=Decimal("5"), unit="percent", **common))
    for year, value in wages.items():
        db_session.add(EconomicIndicator(indicator="average_wage", period=date(year, 12, 31), value=Decimal(value), unit="PLN per year",
                                         **{**common, "source_name": "Eurostat, average full-time adjusted salary per employee (nama_10_fte)"}))
    db_session.commit()


def test_real_wage_growth_is_the_median_growth_above_inflation(db_session):
    # Nominal +8.15% with 5% inflation is +3% real each year.
    wage, wages = Decimal("50000"), {}
    for year in range(2018, 2026):
        wages[year] = str(wage.quantize(Decimal("0.01")))
        wage *= Decimal("1.0815")
    _seed(db_session, wages)
    profile = EconomicDataService(db_session).profile("Poland")
    assert profile["real_wage_growth_percent"] == Decimal("3.00")
    assert profile["real_wage_growth_window"] == "2019–2025"


def test_too_short_a_series_gives_no_real_growth(db_session):
    _seed(db_session, {2024: "90000", 2025: "95000"})
    assert EconomicDataService(db_session).profile("Poland")["real_wage_growth_percent"] is None


def test_auto_assumptions_add_real_growth_to_inflation_for_both_lines(db_session):
    wage, wages = Decimal("50000"), {}
    for year in range(2018, 2026):
        wages[year] = str(wage.quantize(Decimal("0.01")))
        wage *= Decimal("1.0815")
    _seed(db_session, wages)
    payload = SimulationProjectionRequest(annual_start_salary=Decimal("60000"), baseline_annual_salary=Decimal("40000"), horizon_years=10)
    result = ProjectionAssumptions(db_session).apply_auto({"country": "Poland", "career_target": "Accountant", "currency": "PLN"}, payload)
    # (1.05 × 1.03 − 1) = 8.15 % nominal, the same on both paths.
    assert result.annual_salary_growth_percent == Decimal("8.15") == result.baseline_salary_growth_percent
    growth = next(item for item in result.evidence if item.metric == "salary_growth")
    assert "+3.00%" in growth.source_name and "Eurostat" in growth.source_name
