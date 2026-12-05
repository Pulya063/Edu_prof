"""Copy university facts from the official registers into the database.

Poland: RAD-on (POL-on open data) — address, faculties, programmes and the part-time fees each university
reports to the register, languages of instruction and length. Ukraine: the EDEBO register — address,
English name, ownership and contacts (EDEBO publishes no fees and no programmes).

Runs in Celery: once a month for every university of a country, and on demand when someone searches for a
university Dream Study does not know yet. Nothing is estimated: a field the register does not have stays empty.
The reviewed app/data/university_facts.json still wins for the universities it covers.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import UTC, datetime
from typing import Any, Iterator

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.data.university_renames import RENAMED
from app.models import StudyProgramme, University, UniversityRegisterFacts

logger = logging.getLogger(__name__)

USER_AGENT = "FenceUniversityFacts/1.0 (education ROI research)"
RADON = "https://radon.nauka.gov.pl/opendata/polon"
RADON_PAGE = "https://radon.nauka.gov.pl/dane/wykaz-uczelni-i-instytucji-szkolnictwa-wyzszego-i-nauki"
RADON_FEES_PAGE = "https://radon.nauka.gov.pl/dane/oplaty-pobierane-od-studentow"
EDEBO = "https://registry.edbo.gov.ua/api/opendata"
LEVELS = {"pierwszego stopnia": "first cycle", "drugiego stopnia": "second cycle"}
FORMS = {"stacjonarne": "full-time", "niestacjonarne": "part-time"}
LANGUAGES = {"polski": "Polish", "angielski": "English", "ukraiński": "Ukrainian", "niemiecki": "German", "francuski": "French",
             "hiszpański": "Spanish", "rosyjski": "Russian", "włoski": "Italian", "czeski": "Czech"}
OWNERSHIP = {"Uczelnia publiczna": "public", "Uczelnia niepubliczna": "private", "Uczelnia kościelna": "church",
             "Державна": "public", "Комунальна": "municipal", "Приватна": "private"}
# Institutions that are closed, merged or being wound down are not offered to students.
INACTIVE = ("likwidac", "zlikwidowan", "przekształcon", "wykreślon")
PAUSE_SECONDS = 0.2  # be polite to the public registers


def _client() -> httpx.Client:
    return httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def _domain(url: str | None) -> str | None:
    if not url:
        return None
    host = url.strip().split("//")[-1].split("/")[0].lower().removeprefix("http:").removeprefix("www.")
    return host if re.fullmatch(r"[\w-]+(\.[\w-]+)+", host) else None


def _website(url: str | None) -> str | None:
    """The register's address with its path: several universities can share one domain (merito.pl/torun)."""
    domain = _domain(url)
    if not domain:
        return None
    host, _, path = url.strip().split("//")[-1].partition("/")
    return f"https://{host}/{path}" if path else f"https://{domain}"


# ── Poland: RAD-on ───────────────────────────────────────────────────────────────────────────────
def _pages(client: httpx.Client, path: str, params: dict[str, Any], limit: int = 60) -> Iterator[dict[str, Any]]:
    token = None
    for _ in range(limit):
        page = client.get(f"{RADON}/{path}", params={"resultNumbers": 100, **params, **({"token": token} if token else {})}).json()
        yield from page["results"]
        token = page["pagination"].get("token")
        if not token or not page["results"]:
            return
        time.sleep(PAUSE_SECONDS)


def is_active_university(record: dict[str, Any]) -> bool:
    status = f"{record.get('status') or ''} {record.get('name') or ''}".casefold()
    return "uczelnia" in (record.get("iKindName") or "").casefold() and not any(word in status for word in INACTIVE)


def poland_institutions(client: httpx.Client, name: str | None = None) -> list[dict[str, Any]]:
    """Active universities in RAD-on, all of them or those whose name contains `name`."""
    params = {"name": name} if name else {}
    return [record for record in _pages(client, "institutions", params, limit=20) if is_active_university(record)]


def _fees(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Part-time tuition (kind 1) of the latest academic year the university reported; semester fees doubled."""
    fees = [(row, fee) for row in rows for fee in row.get("fees") or [] if fee.get("kindCode") == 1 and fee.get("frequency") in ("Semestralna", "Roczna") and fee.get("amount")]
    if not fees:
        return None
    year = max(fee["academicYear"] for _, fee in fees)
    latest: dict[tuple, dict[str, Any]] = {}
    for row, fee in fees:
        if fee["academicYear"] != year:
            continue
        name = re.sub(r"\s+", " ", row.get("courseName") or "").strip()
        level = LEVELS.get(row.get("levelName"), "long-cycle master's")
        amount = float(fee["amount"]) * (2 if fee["frequency"] == "Semestralna" else 1)
        latest[(name.casefold(), level)] = {"programme": name, "faculty": None, "level": level, "study_mode": "part-time", "amount_per_year": round(amount, 2)}
    paid = sorted(latest.values(), key=lambda item: (item["amount_per_year"], item["programme"]))
    if not paid:
        return None
    return {
        "academic_year": year, "currency": "PLN", "source_kind": "official", "source_title": f"RAD-on register of student fees, {year}",
        "source_url": RADON_FEES_PAGE, "min_per_year": paid[0]["amount_per_year"], "max_per_year": paid[-1]["amount_per_year"],
        "cheapest": paid[0], "most_expensive": paid[-1], "paid_programme_count": len(paid), "free_programme_count": 0, "programmes": paid,
    }


def study_programmes(courses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Running programmes with their length per form and languages; the newest running intake gives the length."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for row in courses:
        name = re.sub(r"\s+", " ", row.get("courseName") or "").strip()
        if not name:
            continue
        item = found.setdefault((name, LEVELS.get(row.get("levelName"), "long-cycle master's")), {"forms": {}, "languages": set()})
        for instance in row.get("courseInstances") or []:
            if instance.get("statusName") not in (None, "prowadzone"):
                continue
            if instance.get("languageName"):
                item["languages"].add(LANGUAGES.get(instance["languageName"], instance["languageName"]))
            form, semesters = FORMS.get(instance.get("formName") or ""), str(instance.get("numberOfSemesters") or "")
            started = instance.get("educationStartDate") or ""
            if form and semesters.isdigit() and (form not in item["forms"] or started > item["forms"][form][0]):
                item["forms"][form] = (started, int(semesters))
    return [
        {"name": name, "level": level, "semesters": {form: value for form, (_, value) in sorted(item["forms"].items())}, "languages": sorted(item["languages"])}
        for (name, level), item in sorted(found.items())
    ]


def poland_payload(client: httpx.Client, record: dict[str, Any]) -> dict[str, Any]:
    name = record["name"]
    address = next((row for row in record.get("addresses") or [] if row.get("street") == record.get("street")), {})
    street = " ".join(str(part) for part in (record.get("street"), address.get("bNumber") or record.get("bNumber")) if part)
    units: set[str] = set()
    courses: list[dict[str, Any]] = []
    for row in _pages(client, "courses", {"leadingInstitutionName": name}):
        if row.get("currentStatusName") != "prowadzone" or row.get("leadingInstitutionName") != name:
            continue
        courses.append(row)
        for unit in row.get("organizationalUnits") or []:
            units.add((unit.get("organizationalUnitFullName") or "").split(";")[-1].strip())
    fee_rows = list(_pages(client, "courseFees", {"institutionName": name}))
    domain = _domain(record.get("www"))
    return {
        "domain": domain, "directory_domains": [], "country": "Poland", "registry_name": name, "registry_id": record.get("institutionUuid") or record.get("id"),
        "address": {"street": street or None, "postal_code": record.get("postalCd"), "city": record.get("city"), "source": "RAD-on (POL-on)", "source_url": RADON_PAGE},
        "faculties": sorted(unit for unit in units if re.match(r"^(Międzyuczelniany )?Wydział", unit)),
        "faculties_source": "RAD-on (POL-on)" if units else None, "programme_count": len(courses),
        "website": _website(record.get("www")), "ownership": OWNERSHIP.get(record.get("iKindName")), "region": record.get("voivodeship"),
        "phone": record.get("phone") or None, "email": record.get("eMail") or None,
        "fees": _fees([row for row in fee_rows if row.get("institutionName") == name]),
        "study_programmes": study_programmes(courses),
    }


# ── Ukraine: EDEBO ───────────────────────────────────────────────────────────────────────────────
def _name_cities(rows: list[dict[str, Any]]) -> None:
    """EDEBO often gives a city district ("Галицький район"); the city is named by other rows with the same KATOTTG code."""
    place, code = "Населений пункт (місцезнаходження)", "Код КАТОТТГ (місцезнаходження)"
    cities = {row[code][:12]: row[place] for row in rows if row.get(code) and row.get(place) and "район" not in row[place]}
    for row in rows:
        if "район" in (row.get(place) or ""):
            row[place] = cities.get((row.get(code) or "")[:12], row[place])


def ukraine_institutions(client: httpx.Client, name: str | None = None) -> list[dict[str, Any]]:
    """Main higher-education institutions in EDEBO (branches left out), optionally those matching `name`."""
    rows = client.get(f"{EDEBO}/universities/", params={"ut": 1, "exp": "json"}).json()
    _name_cities(rows)
    rows = [row for row in rows if not row.get("Код головного закладу") and not row.get("Дата блокування суб'єкта освітньої діяльності в ЄДЕБО")]
    if name:
        wanted = name.casefold()
        rows = [row for row in rows if wanted in (row.get("Назва закладу освіти") or "").casefold() or wanted in (row.get("Назва закладу освіти (англ.)") or "").casefold()]
    return rows


def ukraine_payload(record: dict[str, Any]) -> dict[str, Any]:
    code = record.get("Код")
    return {
        "domain": _domain(record.get("Веб-сайт")), "directory_domains": [], "country": "Ukraine", "registry_name": record["Назва закладу освіти"],
        "registry_name_en": record.get("Назва закладу освіти (англ.)") or None, "registry_id": str(code),
        "address": {"street": record.get("Адреса (місцезнаходження)") or None, "postal_code": record.get("Поштовий індекс (місцезнаходження)") or None,
                    "city": record.get("Населений пункт (місцезнаходження)") or None, "source": "EDEBO register", "source_url": f"https://registry.edbo.gov.ua/university/{code}/"},
        "founded": (record.get("Рік заснування") or "")[-4:] or None,
        "website": _website(record.get("Веб-сайт")), "ownership": OWNERSHIP.get(record.get("Форма власності")),
        "region": record.get("Регіон (місцезнаходження)") or None, "phone": record.get("Телефон / факс") or None, "email": record.get("Електронна пошта") or None,
        "faculties": [], "faculties_source": None, "programme_count": 0, "fees": None, "study_programmes": [],
    }


# ── Storing ──────────────────────────────────────────────────────────────────────────────────────
def _official(name: str) -> str:
    return re.sub(r"[\W_]+", " ", name).casefold().strip()


def _find_university(session: Session, country: str, payload: dict[str, Any]) -> University | None:
    from app.services.university_facts_service import curated_facts_for

    domain = payload.get("domain")
    existing = session.execute(
        select(University).join(UniversityRegisterFacts).where(UniversityRegisterFacts.registry_id == str(payload["registry_id"]), University.country == country)
    ).scalars().first()
    if existing:
        return existing
    # A row linked to another register record is taken: universities can share a domain.
    taken = select(UniversityRegisterFacts.university_id)
    rows, name = [], _official(payload["registry_name"])
    for row in session.execute(select(University).where(University.country == country, University.id.not_in(taken)).order_by(University.id)).scalars():
        entry = curated_facts_for(row)
        if entry is None:
            rows.append(row)
        elif _official(entry["registry_name"]) == name:
            return row
    domains = {row.id: {item.lower().removeprefix("www.") for item in row.domains or []} | ({_domain(row.website)} - {None}) for row in rows}
    renamed = RENAMED.get(country, {})
    targets = {domain, payload["registry_name"]} - {None}
    # A renamed university belongs to its new record only, even if another one uses a similar domain today.
    rows = [row for row in rows if all(renamed.get(item, domain) in targets | {domain} for item in domains[row.id])]
    tests = [lambda row: any(renamed.get(item) in targets for item in domains[row.id]), lambda row: domain in domains[row.id]]
    if domain:
        # student.agh.edu.pl in the directory for agh.edu.pl, or new.meduniv.lviv.ua in the register for meduniv.lviv.ua.
        tests.append(lambda row: any(item.endswith(f".{domain}") or domain.endswith(f".{item}") for item in domains[row.id]))
    for test in tests:
        match = next((row for row in rows if test(row)), None)
        if match:
            return match
    names = {payload["registry_name"].casefold(), (payload.get("registry_name_en") or "").casefold()} - {""}
    by_name = next((row for row in rows if row.name.casefold() in names), None)
    if by_name or not domain:
        return by_name
    # The directory often keeps an older domain (wsiz.rzeszow.pl for wsiz.edu.pl): same first label and same city.
    label, city = domain.split(".")[0], _fold(payload["address"].get("city") or "")
    if len(label) < 3 or not city:
        return None
    return next((row for row in rows for item in domains[row.id] if item.split(".")[0] == label and (city in _fold(row.name) or city in _fold(item))), None)


def _fold(text: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", text.casefold().replace("ł", "l")).encode("ascii", "ignore").decode()


def store(session: Session, payload: dict[str, Any]) -> University:
    """Create or update the university and its register facts; programmes replace the previous copy."""
    from app.services.university_facts_service import curated_facts_for

    country = payload["country"]
    university = _find_university(session, country, payload)
    if university is None:
        domain = payload.get("domain")
        university = University(
            name=(payload.get("registry_name_en") or payload["registry_name"])[:255], country=country,
            website=payload.get("website") or (f"https://{domain}" if domain else None), domains=[domain] if domain else [],
            source="radon" if country == "Poland" else "edebo",
        )
        session.add(university)
        session.flush()
    facts = university.register_facts or UniversityRegisterFacts(university_id=university.id)
    facts.country, facts.source = country, "radon" if country == "Poland" else "edebo"
    facts.registry_id, facts.registry_name = str(payload["registry_id"])[:80], payload["registry_name"][:500]
    facts.payload, facts.fetched_at = payload, datetime.now(UTC)
    if university.register_facts is None:
        session.add(facts)
        university.register_facts = facts
    if curated_facts_for(university) is None and (payload.get("study_programmes") or payload.get("fees")):
        session.query(StudyProgramme).filter(StudyProgramme.university_id == university.id).delete()
        seen: dict[tuple, StudyProgramme] = {}
        fees = payload.get("fees") or {}
        for item in fees.get("programmes", []):
            key = (item["programme"][:500].casefold(), item.get("level"), item.get("study_mode"))
            seen.setdefault(key, StudyProgramme(university_id=university.id, country=country, name=item["programme"][:500], level=item.get("level"),
                                                study_mode=item.get("study_mode"), annual_fee=item["amount_per_year"], currency=fees.get("currency")))
        priced = {key[0] for key in seen}
        for item in payload.get("study_programmes", []):
            key = (item["name"][:500].casefold(), item.get("level"), None)
            if key[0] not in priced:
                seen.setdefault(key, StudyProgramme(university_id=university.id, country=country, name=item["name"][:500], level=item.get("level")))
        session.add_all(seen.values())
    session.commit()
    return university


def refresh_one(session: Session, country: str, record: dict[str, Any], client: httpx.Client | None = None) -> University:
    with (client or _client()) as http:
        payload = poland_payload(http, record) if country == "Poland" else ukraine_payload(record)
    return store(session, payload)


def refresh_country(session: Session, country: str) -> tuple[int, list[str]]:
    """Every active university of the country, one after another; used where no Celery worker runs."""
    with _client() as http:
        records = poland_institutions(http) if country == "Poland" else ukraine_institutions(http)
    stored, failed = 0, []
    for record in records:
        try:
            refresh_one(session, country, record)
            stored += 1
        except Exception as error:  # One university must not stop the others.
            session.rollback()
            failed.append(f"{record.get('name') or record.get('Назва закладу освіти')}: {type(error).__name__}: {str(error)[:200]}")
    return stored, failed


def lookup(session: Session, query: str, country: str, limit: int = 5) -> list[University]:
    """Search the register for a university by name and store what is found."""
    query = query.strip()
    if len(query) < 3 or country not in ("Poland", "Ukraine"):
        return []
    with _client() as http:
        records = poland_institutions(http, query) if country == "Poland" else ukraine_institutions(http, query)
        stored = []
        for record in records[:limit]:
            payload = poland_payload(http, record) if country == "Poland" else ukraine_payload(record)
            stored.append(store(session, payload))
    return stored


def known_by_name(session: Session, query: str, country: str) -> bool:
    """True when the catalogue already answers this name (by its own or its official name)."""
    pattern = f"%{query.strip()}%"
    return session.execute(
        select(func.count(University.id)).outerjoin(UniversityRegisterFacts)
        .where(func.lower(University.country) == country.casefold(), or_(University.name.ilike(pattern), UniversityRegisterFacts.registry_name.ilike(pattern)))
    ).scalar_one() > 0
