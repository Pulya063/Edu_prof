"""Verified facts for the top universities, read from app/data/university_facts.json.

Built by app.scripts.build_university_facts and reviewed before it is committed. Nothing here is
fetched at request time and nothing is estimated: a university not in the file simply has no facts.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import StudyProgramme, University

FACTS_FILE = Path(__file__).resolve().parents[1] / "data" / "university_facts.json"
FACTS_SOURCE = "university-facts"


@lru_cache(maxsize=1)
def load_facts() -> list[dict[str, Any]]:
    if not FACTS_FILE.exists():
        return []
    return json.loads(FACTS_FILE.read_text(encoding="utf-8"))["universities"]


def _entry_domains(entry: dict[str, Any]) -> set[str]:
    return {entry["domain"], *entry.get("directory_domains", [])}


def _matches(domain: str, wanted: set[str]) -> bool:
    domain = domain.lower().removeprefix("www.")
    return any(domain == item or domain.endswith(f".{item}") for item in wanted)


def curated_facts_for(university: University) -> dict[str, Any] | None:
    """The reviewed entry of app/data/university_facts.json for this university, if any."""
    domains = list(university.domains or [])
    if university.website:
        domains.append(university.website.split("//")[-1].split("/")[0])
    return next((entry for entry in load_facts() if entry["country"] == university.country and any(_matches(item, _entry_domains(entry)) for item in domains)), None)


def facts_for(university: University) -> dict[str, Any] | None:
    """Reviewed facts first, completed with what the monthly Celery job copied from the official register."""
    entry = curated_facts_for(university)
    register = university.register_facts.payload if university.register_facts is not None else None
    if entry is None or not register:
        return entry or register or None
    merged = {**register, **{key: value for key, value in entry.items() if value not in (None, [], {})}}
    # The register's programme list is newer than the reviewed file and knows the languages.
    merged["study_programmes"] = register.get("study_programmes") or entry.get("study_programmes", [])
    return merged


def ensure_catalogue_rows(db_session: Session) -> int:
    """The open directory misses some top universities; add those so their pages exist."""
    rows = list(db_session.execute(select(University)).scalars())
    added = 0
    for entry in load_facts():
        if any(university.country == entry["country"] and curated_facts_for(university) is entry for university in rows):
            continue
        db_session.add(University(
            name=entry.get("registry_name_en") or entry["registry_name"], country=entry["country"], website=f"https://{entry['domain']}",
            source=FACTS_SOURCE, domains=[entry["domain"]],
        ))
        added += 1
    if added:
        db_session.commit()
    return added


def sync_programmes(db_session: Session) -> int:
    """Copy the reviewed programmes into the database. Safe to repeat: rows are replaced per university."""
    ensure_catalogue_rows(db_session)
    universities = list(db_session.execute(select(University)).scalars())
    stored = 0
    for entry in load_facts():
        row = next((item for item in universities if curated_facts_for(item) is entry), None)
        if row is None:
            continue
        db_session.query(StudyProgramme).filter(StudyProgramme.university_id == row.id).delete()
        fees = entry.get("fees") or {}
        seen: dict[tuple, StudyProgramme] = {}
        def add(name: str, level: str | None, mode: str | None, fee: Any) -> None:
            key = (name[:500].casefold(), level, mode)
            if key not in seen:
                seen[key] = StudyProgramme(university_id=row.id, country=entry["country"], name=name[:500], level=level, study_mode=mode, annual_fee=fee, currency=fees.get("currency") if fee else None)
        for item in fees.get("programmes", []):
            add(item["programme"], item.get("level"), item.get("study_mode"), item["amount_per_year"])
        priced = {key[0] for key in seen}
        for item in entry.get("study_programmes", []):
            if item["name"].casefold() not in priced:
                add(item["name"], item.get("level"), None, None)
        db_session.add_all(seen.values())
        stored += len(seen)
    db_session.commit()
    return stored


TECHNICAL_UNIVERSITY = re.compile(r"technolog|politechn|polytechn|\bagh\b|górniczo", re.I)


def standard_semesters(country: str, level: str | None, name: str, university: str = "") -> int | None:
    """Usual length of a programme by its level, used only when the register gives none.

    Poland (Law on Higher Education): first cycle 6 semesters, 7 for engineering degrees; second cycle 4
    (3 after an engineering degree is common, which the register states when it applies); long-cycle 10,
    medicine 12, pharmacy 11. Ukraine: a bachelor's degree after secondary school is 4 academic years.
    """
    lowered = name.lower()
    if country == "Ukraine":
        return {"first cycle": 8, "second cycle": 3}.get(level or "")
    if level == "first cycle":
        return 7 if "inżynier" in lowered or TECHNICAL_UNIVERSITY.search(university) else 6
    if level == "second cycle":
        return 4
    if level == "long-cycle master's":
        if re.search(r"lekarski(?!.{0,4}dent)", lowered) and "dentyst" not in lowered:
            return 12
        return 11 if "farmac" in lowered else 10
    return None


def _form(study_mode: str | None) -> str:
    return "part-time" if study_mode and "part-time" in study_mode else "full-time"


def programme_length(entry: dict[str, Any] | None, country: str, university: str, name: str, level: str | None, study_mode: str | None) -> dict[str, Any]:
    """Years of study and where they come from: the register's semesters for this form, else the usual length."""
    registered: dict[str, int] = {}
    if entry:
        wanted = name.casefold()
        same_name = [item for item in entry.get("study_programmes", []) if item["name"].casefold() == wanted and item.get("semesters")]
        match = next((item for item in same_name if item.get("level") == level), None) or (same_name[0] if len(same_name) == 1 else None)
        registered = match["semesters"] if match else {}
    form = _form(study_mode)
    semesters = registered.get(form) or (registered.get("full-time") if form == "part-time" and not registered.get("part-time") else None)
    if semesters:
        return {"study_years": semesters / 2, "duration_source": "register"}
    standard = standard_semesters(country, level, name, university)
    return {"study_years": standard / 2 if standard else None, "duration_source": "standard" if standard else None}


def specializations(db_session: Session, country: str, university: str, query: str) -> dict[str, Any]:
    if db_session.query(StudyProgramme.id).first() is None:
        sync_programmes(db_session)
    row = None
    if university:
        row = db_session.execute(select(University).where(University.name == university, University.country == country)).scalars().first()
    statement = select(StudyProgramme)
    statement = statement.where(StudyProgramme.university_id == row.id) if row else statement.where(StudyProgramme.country == country)
    if query:
        statement = statement.where(StudyProgramme.name.ilike(f"%{query}%"))
    rows = db_session.execute(statement.order_by(StudyProgramme.name).limit(400)).scalars().all()
    if row:
        entry = facts_for(row)
        items = [{"name": item.name, "level": item.level, "annual_fee": item.annual_fee, "study_mode": item.study_mode,
                  **programme_length(entry, row.country, row.name, item.name, item.level, item.study_mode)} for item in rows]
    else:
        names = {item.name.casefold(): item.name for item in rows}
        items = [{"name": name} for name in names.values()]
    result: dict[str, Any] = {"items": items[:60], "fee_range": None, "address": None}
    facts = facts_for(row) if row else None
    if facts:
        address = facts["address"]
        result["address"] = ", ".join(part for part in (address.get("street"), " ".join(filter(None, (address.get("postal_code"), address.get("city"))))) if part)
        if facts.get("fees"):
            fees = facts["fees"]
            result["fee_range"] = {key: fees[key] for key in ("min_per_year", "max_per_year", "currency", "academic_year", "source_title", "source_url")}
    return result
