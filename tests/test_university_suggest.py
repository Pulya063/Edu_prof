"""Type-ahead for the university search bar: names, programmes and cities."""
from app.core.database import db
from app.core.security import create_jwt_access_token, hash_password
from app.models import StudyProgramme, University, User


def _setup(client):
    user = User(email="suggest@example.com", username="suggest", password_hash=hash_password("Correct-horse-1"), plan="Free")
    rzeszow = University(name="Wyższa Szkoła Informatyki i Zarządzania", country="Poland", state_province="Rzeszów")
    warsaw = University(name="Politechnika Warszawska", country="Poland", state_province="Warszawa")
    kyiv = University(name="Kyiv Polytechnic Institute", country="Ukraine", state_province="Kyiv")
    db.session.add_all([user, rzeszow, warsaw, kyiv])
    db.session.flush()
    db.session.add_all([
        StudyProgramme(university_id=rzeszow.id, country="Poland", name="Informatyka"),
        StudyProgramme(university_id=warsaw.id, country="Poland", name="Informatyka"),
        StudyProgramme(university_id=warsaw.id, country="Poland", name="Informatyka Stosowana"),
        StudyProgramme(university_id=kyiv.id, country="Poland", name="informatyka"),
    ])
    db.session.commit()
    client.set_cookie("access_token", create_jwt_access_token(subject=str(user.id)))


def _suggest(client, field, q, country="Poland"):
    response = client.get(f"/api/workspace/universities/suggest?field={field}&q={q}&country={country}")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_suggests_names_programmes_and_cities_within_the_country(client):
    _setup(client)
    names = [item["value"] for item in _suggest(client, "name", "poli")["items"]]
    assert names == ["Politechnika Warszawska"]  # the Ukrainian match is another country

    programmes = _suggest(client, "programme", "inform")["items"]
    assert programmes[0] == {"value": "Informatyka", "count": 3}  # "informatyka" counts with it
    assert {"value": "Informatyka Stosowana", "count": 1} in programmes

    assert [item["value"] for item in _suggest(client, "city", "rze")["items"]] == ["Rzeszów"]
    assert [item["value"] for item in _suggest(client, "city", "rzeszow")["items"]] == ["Rzeszów"]  # typed without Polish letters


def test_short_queries_and_unknown_fields_are_safe(client):
    _setup(client)
    assert _suggest(client, "name", "p")["items"] == []
    assert _suggest(client, "bogus", "poli")["field"] == "name"
    assert client.get("/api/workspace/universities/suggest?q=poli").status_code in (200, 401)


def _names(client, query):
    response = client.get(f"/api/workspace/universities?country=Poland&{query}")
    assert response.status_code == 200, response.get_json()
    return {item["name"] for item in response.get_json()}


def test_several_programme_filters_match_any_of_them(client):
    _setup(client)
    rzeszow = db.session.query(University).filter_by(state_province="Rzeszów").one()
    db.session.add(StudyProgramme(university_id=rzeszow.id, country="Poland", name="Zarządzanie"))
    db.session.commit()

    assert _names(client, "programme=Stosowana") == {"Politechnika Warszawska"}
    assert _names(client, "programme=Zarządzanie") == {"Wyższa Szkoła Informatyki i Zarządzania"}
    assert _names(client, "programme=Stosowana&programme=Zarządzanie") == {"Politechnika Warszawska", "Wyższa Szkoła Informatyki i Zarządzania"}
    assert _names(client, "programme=&programme=Zarządzanie") == {"Wyższa Szkoła Informatyki i Zarządzania"}  # blank values are ignored
