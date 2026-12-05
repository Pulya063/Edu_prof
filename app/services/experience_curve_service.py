"""How pay grows with years of work experience, from official earnings statistics.

Source: Eurostat Structure of Earnings Survey (SES), table earn_ses{yy}_20, "mean monthly earnings by
sex, age and economic activity". The survey runs every four years (2018, 2022, 2026…); the refresh tries
the newest edition first, so a new survey replaces the old figures as soon as Eurostat publishes it.

Age bands become years of experience for someone who starts working at about 23, after a degree:

    under 30  → about 3 years of experience  (ages 23-29, midpoint 26)
    30-49     → about 16.5 years             (midpoint 39.5)
    50+       → about 34 years               (ages 50-64, midpoint 57)

Between those points pay grows at a constant yearly rate (log-linear interpolation). Before the first
point the first segment's rate applies; after the last point pay stays level. A later band that pays less
than an earlier one (older cohorts, not lost skill) keeps the earlier pay, so experience never cuts pay.

The curve is a ratio, so the currency of the survey does not matter. A country the survey does not cover
(Ukraine) uses the EU-27 average and is marked "low" confidence.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EconomicIndicator

logger = logging.getLogger(__name__)

EUROSTAT_URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}"
EUROSTAT_VIEW = "https://ec.europa.eu/eurostat/databrowser/view/{dataset}/default/table"
FIRST_SES_YEAR = 2022
SES_EVERY_YEARS = 4
# Experience years each published age band stands for (see the module docstring).
BAND_EXPERIENCE: dict[str, Decimal] = {"Y_LT30": Decimal("3"), "Y30-49": Decimal("16.5"), "Y_GE50": Decimal("34")}
ALL_SECTORS = "B-S_X_O"  # the whole economy except public administration
EU_AVERAGE = ("European Union", "EU27_2020")
# Countries the survey covers, by the names scenarios use.
SES_GEO = {"Poland": "PL", "Germany": "DE", "Czechia": "CZ", "Czech Republic": "CZ", "Lithuania": "LT", "Slovakia": "SK",
           "Austria": "AT", "France": "FR", "Italy": "IT", "Spain": "ES", "Netherlands": "NL", "Romania": "RO", "Hungary": "HU"}
INDICATOR_PREFIX = "ses_pay"
MULTIPLIER = Decimal("0.0001")
TIMEOUT = httpx.Timeout(30.0)


class ExperienceCurveError(RuntimeError):
    """Eurostat has no usable age profile for this sector and country."""


def curve_from_band_means(means: dict[str, Decimal], length: int) -> list[Decimal]:
    """Pay at 0, 1, 2… years of experience as a multiple of the pay at 0 years; empty without two bands."""
    points = sorted((BAND_EXPERIENCE[band], float(value)) for band, value in means.items() if band in BAND_EXPERIENCE and value and value > 0)
    if len(points) < 2 or length < 1:
        return []
    anchors: list[tuple[float, float]] = []
    for experience, pay in points:
        # Never lower than an earlier band.
        anchors.append((float(experience), math.log(max(pay, math.exp(anchors[-1][1])) if anchors else pay)))

    def log_pay(years: float) -> float:
        if years <= anchors[0][0]:
            (x0, y0), (x1, y1) = anchors[0], anchors[1]
            return y0 + (y1 - y0) / (x1 - x0) * (years - x0)
        for (x0, y0), (x1, y1) in zip(anchors, anchors[1:]):
            if years <= x1:
                return y0 + (y1 - y0) / (x1 - x0) * (years - x0)
        return anchors[-1][1]

    start = log_pay(0.0)
    return [Decimal(str(math.exp(log_pay(float(years)) - start))).quantize(MULTIPLIER, rounding=ROUND_HALF_UP) for years in range(length)]


def extend_ladder(ladder: list[Decimal], curve: list[Decimal], horizon_years: int) -> list[Decimal]:
    """Yearly pay multipliers: the market ladder while it climbs, then the official experience curve.

    Without a ladder the curve is the whole answer. With one, the last level's pay keeps growing from the
    year that level starts at the curve's rate for those years of experience, instead of staying flat.
    """
    if not curve:
        return ladder[:horizon_years]
    if not ladder:
        return curve[:horizon_years]
    top = ladder[-1]
    reached = ladder.index(top)  # year index (0-based) where the last known level starts
    result = list(ladder[: reached + 1])
    for year in range(reached + 1, horizon_years):
        if year >= len(curve):
            result.append(result[-1])
            continue
        result.append((top * curve[year] / curve[reached]).quantize(MULTIPLIER, rounding=ROUND_HALF_UP))
    return result[:horizon_years]


def ses_years(today: date | None = None) -> list[int]:
    """Survey editions that may be published by now, newest first."""
    year = (today or date.today()).year
    return list(range(FIRST_SES_YEAR, year + 1, SES_EVERY_YEARS))[::-1]


class ExperienceCurveService:
    def __init__(self, db_session: Session, client: httpx.Client | None = None) -> None:
        self.db = db_session
        self.client = client

    @staticmethod
    def geo(country: str) -> tuple[str, str, bool]:
        """(stored country name, Eurostat geo code, is the country's own data)."""
        name = next((key for key in SES_GEO if key.casefold() == country.strip().casefold()), None)
        if name is None:
            return EU_AVERAGE[0], EU_AVERAGE[1], False
        return name, SES_GEO[name], True

    def _get(self, url: str, params: dict) -> httpx.Response:
        if self.client is not None:
            return self.client.get(url, params=params)
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            return client.get(url, params=params)

    def fetch_bands(self, geo: str, sector: str, year: int) -> dict[str, Decimal]:
        """Mean monthly earnings per age band for one sector, country and survey edition."""
        dataset = f"earn_ses{year % 100:02d}_20"
        response = self._get(EUROSTAT_URL.format(dataset=dataset),
                             {"format": "JSON", "lang": "en", "geo": geo, "sex": "T", "unit": "NAC", "indic_se": "ERN", "nace_r2": sector})
        if response.status_code in (400, 404):
            return {}
        response.raise_for_status()
        data = response.json()
        ids, sizes = data.get("id") or [], data.get("size") or []
        if "age" not in ids:
            return {}
        position = ids.index("age")
        stride = math.prod(sizes[position + 1:])
        labels = {index: code for code, index in data["dimension"]["age"]["category"]["index"].items()}
        bands: dict[str, Decimal] = {}
        for key, value in (data.get("value") or {}).items():
            code = labels.get((int(key) // stride) % sizes[position])
            if code in BAND_EXPERIENCE and value is not None:
                bands[code] = Decimal(str(value))
        return bands

    def refresh(self, country: str, sectors: list[str], today: date | None = None) -> dict:
        """Store the newest survey's age profile for each sector; existing rows of that edition are updated."""
        name, geo, _own = self.geo(country)
        stored: dict[str, int] = {}
        for sector in dict.fromkeys(sectors):
            for year in ses_years(today):
                bands = self.fetch_bands(geo, sector, year)
                if len(bands) < 2:
                    continue
                self._store(name, geo, sector, year, bands)
                stored[sector] = year
                break
        self.db.commit()
        return {"country": name, "geo": geo, "sectors": stored}

    def _store(self, name: str, geo: str, sector: str, year: int, bands: dict[str, Decimal]) -> None:
        period = date(year, 10, 1)  # SES reference month is October
        now = datetime.now(UTC)
        dataset = f"earn_ses{year % 100:02d}_20"
        for band, value in bands.items():
            indicator = f"{INDICATOR_PREFIX}:{sector}:{band}"
            unit = "national currency per month"
            row = self.db.execute(select(EconomicIndicator).where(
                EconomicIndicator.country == name, EconomicIndicator.indicator == indicator,
                EconomicIndicator.period == period, EconomicIndicator.unit == unit,
            )).scalar_one_or_none()
            if row is None:
                row = EconomicIndicator(country=name, indicator=indicator, period=period, unit=unit, value=value,
                                        source_name=f"Eurostat SES {year} ({geo}), mean monthly earnings by age, NACE {sector}"[:255],
                                        source_url=EUROSTAT_VIEW.format(dataset=dataset), acquired_at=now)
                self.db.add(row)
            elif Decimal(row.value) != value:
                # Unchanged figures keep their date, so a saved forecast's sources stay the same.
                row.value, row.acquired_at = value, now

    def stored_bands(self, country_name: str, sector: str, year: int | None = None) -> tuple[int, dict[str, Decimal], datetime] | None:
        """The newest stored edition (or the given one) for this sector: (survey year, band means, acquired at)."""
        rows = self.db.execute(select(EconomicIndicator).where(
            EconomicIndicator.country == country_name,
            EconomicIndicator.indicator.like(f"{INDICATOR_PREFIX}:{sector}:%"),
        )).scalars().all()
        by_year: dict[int, dict[str, Decimal]] = {}
        acquired: dict[int, datetime] = {}
        for row in rows:
            by_year.setdefault(row.period.year, {})[row.indicator.rsplit(":", 1)[1]] = Decimal(row.value)
            acquired[row.period.year] = max(acquired.get(row.period.year, row.acquired_at), row.acquired_at)
        usable = {edition: bands for edition, bands in by_year.items() if len(bands) >= 2}
        if not usable:
            return None
        chosen = year if year is not None else max(usable)
        return (chosen, usable[chosen], acquired[chosen]) if chosen in usable else None

    def curve(self, country: str, sector: str, length: int, fetch: bool, year: int | None = None) -> dict | None:
        """{"multipliers", "year", "country", "sector", "own_country", "reference"} or None without data.

        A sector with no published profile falls back to the whole economy for that country.
        """
        name, _geo, own = self.geo(country)
        for candidate in dict.fromkeys([sector, ALL_SECTORS]):
            found = self.stored_bands(name, candidate, year)
            if found is None and fetch and year is None:
                try:
                    self.refresh(country, [candidate])
                except (httpx.HTTPError, ValueError, KeyError) as error:
                    logger.info("No SES age profile for %s in %s: %s", candidate, name, error)
                    self.db.rollback()
                found = self.stored_bands(name, candidate)
            if found is None:
                continue
            edition, bands, acquired_at = found
            multipliers = curve_from_band_means(bands, length)
            if multipliers:
                return {"multipliers": multipliers, "year": edition, "acquired_at": acquired_at, "country": name, "sector": candidate, "own_country": own,
                        "reference": f"economic_indicators:{INDICATOR_PREFIX}:{name}:{candidate}:{edition}"}
        return None

    @staticmethod
    def parse_reference(reference: str) -> tuple[str, str, int] | None:
        """(country, sector, survey year) from an evidence reference written by curve()."""
        prefix = f"economic_indicators:{INDICATOR_PREFIX}:"
        if not reference.startswith(prefix):
            return None
        parts = reference.removeprefix(prefix).rsplit(":", 2)
        if len(parts) != 3 or not parts[2].isdigit():
            return None
        return parts[0], parts[1], int(parts[2])


def refresh_all(db_session: Session, today: date | None = None) -> list[dict]:
    """Every modelled country and every sector a catalogue role uses, plus the whole economy."""
    from app.services.economic_data_service import COUNTRIES
    from app.services.market_ingestion_service import ROLE_CATALOG

    sectors = [ALL_SECTORS, *sorted({spec["ses"][1] for spec in ROLE_CATALOG.values() if "ses" in spec})]
    results = []
    for country in COUNTRIES:
        try:
            results.append(ExperienceCurveService(db_session).refresh(country, sectors, today))
        except (httpx.HTTPError, ValueError, KeyError) as error:  # one country failing must not stop the rest
            db_session.rollback()
            results.append({"country": country, "error": f"{type(error).__name__}: {error}"})
    return results
