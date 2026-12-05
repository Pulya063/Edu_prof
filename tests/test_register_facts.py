"""University facts copied from the official registers: storing, linking, search by official name, lookup, schedule."""
from app.core.database import db
from app.core.security import create_jwt_access_token, hash_password
from app.models import StudyProgramme, University, UniversityRegisterFacts, User
from app.services import register_facts_service as service
from app.services.university_facts_service import facts_for

RECORD = {
    "name": "Wyższa Szkoła Informatyki i Zarządzania z siedzibą w Rzeszowie", "institutionUuid": "uuid-wsiz", "status": "Działająca",
    "iKindName": "Uczelnia niepubliczna", "www": "http://www.wsiz.edu.pl", "city": "Rzeszów", "postalCd": "35-225", "street": "ul. Sucharskiego", "bNumber": "2",
    "addresses": [{"street": "ul. Sucharskiego", "bNumber": "2"}],
}
COURSES = [
    {"courseName": "Informatyka", "levelName": "pierwszego stopnia", "currentStatusName": "prowadzone", "leadingInstitutionName": RECORD["name"],
     "organizationalUnits": [{"organizationalUnitFullName": "WSIiZ;Wydział Informatyki i Telekomunikacji"}]},
    {"courseName": "Kosmetologia", "levelName": "pierwszego stopnia", "currentStatusName": "wygaszane", "leadingInstitutionName": RECORD["name"]},
]
FEES = [
    {"institutionName": RECORD["name"], "courseName": "Informatyka", "levelName": "pierwszego stopnia",
     "fees": [{"kindCode": 1, "frequency": "Semestralna", "academicYear": "2024/2025", "amount": 4000}, {"kindCode": 1, "frequency": "Semestralna", "academicYear": "2025/2026", "amount": 4500}]},
    {"institutionName": RECORD["name"], "courseName": "Praca socjalna", "levelName": "pierwszego stopnia",
     "fees": [{"kindCode": 2, "frequency": "Jednorazowa", "academicYear": "2025/2026", "amount": 726}]},  # not tuition
]


def _fake_pages(monkeypatch):
    def pages(client, path, params, limit=60):
        if path == "institutions":
            yield from ([RECORD] if not params.get("name") or params["name"].casefold() in RECORD["name"].casefold() else [])
        elif path == "courses":
            yield from COURSES
        else:
            yield from FEES
    monkeypatch.setattr(service, "_pages", pages)


def test_register_payload_has_address_programmes_and_latest_tuition(monkeypatch, app):
    _fake_pages(monkeypatch)
    payload = service.poland_payload(None, RECORD)
    assert payload["address"]["city"] == "Rzeszów" and payload["address"]["street"] == "ul. Sucharskiego 2"
    assert payload["faculties"] == ["Wydział Informatyki i Telekomunikacji"] and payload["programme_count"] == 1
    assert payload["fees"]["min_per_year"] == 9000 and payload["fees"]["academic_year"] == "2025/2026"  # semester x2, latest year only
    assert payload["fees"]["paid_programme_count"] == 1  # the one-off social-work charge is not tuition
    assert payload["domain"] == "wsiz.edu.pl"


def test_store_links_the_directory_row_by_domain_and_search_finds_the_polish_name(monkeypatch, client):
    _fake_pages(monkeypatch)
    directory = University(name="University of Information Technology and Management in Rzeszow", country="Poland", domains=["wsiz.rzeszow.pl", "wsiz.edu.pl"])
    user = User(email="reg@example.com", username="reg", password_hash=hash_password("Correct-horse-1"), plan="Free")
    db.session.add_all([directory, user])
    db.session.commit()

    stored = service.store(db.session, service.poland_payload(None, RECORD))
    assert stored.id == directory.id  # linked, not duplicated
    assert db.session.query(University).count() == 1
    assert facts_for(directory)["address"]["city"] == "Rzeszów"
    assert {row.name for row in db.session.query(StudyProgramme).filter_by(university_id=directory.id)} == {"Informatyka"}

    service.store(db.session, service.poland_payload(None, RECORD))  # the monthly run again: replaced, not doubled
    assert db.session.query(UniversityRegisterFacts).count() == 1
    assert db.session.query(StudyProgramme).filter_by(university_id=directory.id).count() == 1

    client.set_cookie("access_token", create_jwt_access_token(subject=str(user.id)))
    results = client.get("/api/workspace/universities?country=Poland&q=Wyższa Szkoła Informatyki").get_json()
    assert [item["name"] for item in results] == [directory.name]
    assert results[0]["city"] == "Rzeszów" and results[0]["verified_facts"] is True and results[0]["fee_min"] == 9000
    names = [item["value"] for item in client.get("/api/workspace/universities/suggest?field=name&q=Wyższa&country=Poland").get_json()["items"]]
    assert RECORD["name"] in names


def test_older_directory_domain_is_linked_by_label_and_city(monkeypatch, app):
    _fake_pages(monkeypatch)
    directory = University(name="University of Information Technology and Management in Rzeszow", country="Poland", domains=["wsiz.rzeszow.pl"])
    other = University(name="WSIZ Copernicus", country="Poland", domains=["wsiz.wroc.pl"])  # same label, another city
    db.session.add_all([directory, other])
    db.session.commit()
    assert service.store(db.session, service.poland_payload(None, RECORD)).id == directory.id
    assert db.session.query(University).count() == 2


def test_unknown_university_is_created_from_the_register(monkeypatch, app):
    _fake_pages(monkeypatch)
    found = service.lookup(db.session, "Informatyki i Zarządzania", "Poland")
    assert [row.name for row in found] == [RECORD["name"]]
    assert found[0].source == "radon" and found[0].website == "https://wsiz.edu.pl"
    assert service.known_by_name(db.session, "Informatyki i Zarządzania", "Poland")


def test_closed_institutions_are_skipped():
    assert service.is_active_university(RECORD)
    assert not service.is_active_university({**RECORD, "status": "W likwidacji"})
    assert not service.is_active_university({**RECORD, "iKindName": "Instytut badawczy"})


def test_lookup_endpoint_answers_known_and_falls_back_to_running_now(monkeypatch, client):
    _fake_pages(monkeypatch)
    user = User(email="look@example.com", username="look", password_hash=hash_password("Correct-horse-1"), plan="Free")
    db.session.add_all([user, University(name="Politechnika Warszawska", country="Poland")])
    db.session.commit()
    client.set_cookie("access_token", create_jwt_access_token(subject=str(user.id)))
    client.set_cookie("csrf_token", "t")
    post = lambda q: client.post("/api/workspace/universities/lookup", json={"q": q, "country": "Poland"}, headers={"X-CSRF-Token": "t"})  # noqa: E731

    assert post("Politechnika").get_json()["status"] == "known"

    from app.tasks import university_tasks

    def no_queue(*args, **kwargs):
        raise ConnectionError("no broker")
    monkeypatch.setattr(university_tasks.lookup_register_university, "apply_async", no_queue)
    response = post("Informatyki i Zarządzania")
    assert response.status_code == 200 and response.get_json()["status"] == "done"
    assert response.get_json()["found"][0]["name"] == RECORD["name"]


def test_monthly_refresh_is_scheduled_for_both_countries():
    from app.core.celery_app import celery_app

    jobs = [job for job in celery_app.conf.beat_schedule.values() if job["task"] == "app.tasks.university_tasks.refresh_register_country"]
    assert sorted(job["args"][0] for job in jobs) == ["Poland", "Ukraine"]
    assert "app.tasks.university_tasks" in celery_app.conf.include


def test_universities_sharing_a_domain_stay_separate(monkeypatch, app):
    _fake_pages(monkeypatch)
    for name, path in (("Uniwersytet WSB Merito w Toruniu", "torun"), ("Uniwersytet WSB Merito w Gdańsku", "gdansk")):
        record = {**RECORD, "name": name, "institutionUuid": path, "www": f"https://www.merito.pl/{path}"}
        service.store(db.session, service.poland_payload(None, record))
    rows = db.session.query(University).order_by(University.id).all()
    assert [row.website for row in rows] == ["https://www.merito.pl/torun", "https://www.merito.pl/gdansk"]


def test_renamed_university_is_linked_to_its_old_directory_row(monkeypatch, app):
    _fake_pages(monkeypatch)
    directory = University(name="Academy of Economics in Cracow", country="Poland", domains=["ae.krakow.pl"])
    db.session.add(directory)
    db.session.commit()
    record = {**RECORD, "name": "Uniwersytet Ekonomiczny w Krakowie", "institutionUuid": "uek", "www": "http://uek.krakow.pl"}
    assert service.store(db.session, service.poland_payload(None, record)).id == directory.id


def test_programmes_keep_languages_and_newest_length():
    intake = {"formName": "stacjonarne", "statusName": "prowadzone"}
    course = {"courseName": "Informatyka", "levelName": "pierwszego stopnia", "courseInstances": [
        {**intake, "languageName": "polski", "numberOfSemesters": "6", "educationStartDate": "2012-10-01"},
        {**intake, "languageName": "angielski", "numberOfSemesters": "7", "educationStartDate": "2020-10-01"},
    ]}
    assert service.study_programmes([course]) == [{"name": "Informatyka", "level": "first cycle", "semesters": {"full-time": 7}, "languages": ["English", "Polish"]}]


def test_city_districts_become_cities():
    place, code = "Населений пункт (місцезнаходження)", "Код КАТОТТГ (місцезнаходження)"
    rows = [{place: "Галицький район", code: "UA46060250010121390"}, {place: "Львів", code: "UA46060250010015970"}]
    service._name_cities(rows)
    assert [row[place] for row in rows] == ["Львів", "Львів"]
