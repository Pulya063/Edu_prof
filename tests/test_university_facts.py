import pytest

from app.models import University
from app.services.university_facts_service import ensure_catalogue_rows, facts_for, load_facts

ENTRIES = load_facts()


def test_top_thirty_are_present_with_addresses():
    assert len(ENTRIES) == 30
    assert {entry["country"] for entry in ENTRIES} == {"Poland", "Ukraine"}
    assert all(entry["address"]["street"] and entry["address"]["city"] and entry["address"]["source_url"] for entry in ENTRIES)


@pytest.mark.parametrize("entry", [entry for entry in ENTRIES if entry["fees"]], ids=lambda entry: entry["domain"])
def test_fee_summaries_agree_with_their_rows(entry):
    fees = entry["fees"]
    amounts = [row["amount_per_year"] for row in fees["programmes"]]
    assert fees["min_per_year"] == min(amounts) == fees["cheapest"]["amount_per_year"] and min(amounts) > 0
    assert fees["max_per_year"] == max(amounts) == fees["most_expensive"]["amount_per_year"]
    assert fees["paid_programme_count"] == len(amounts)
    assert fees["currency"] == {"Poland": "PLN", "Ukraine": "UAH"}[entry["country"]]
    assert fees["source_kind"] == {"Poland": "official", "Ukraine": "press"}[entry["country"]]
    assert fees["source_url"].startswith("https://") and fees["max_per_year"] < 400000


def test_a_directory_row_finds_facts_through_its_older_domain():
    row = University(name="Technical University of Gdansk", country="Poland", domains=["pg.gda.pl"])
    assert facts_for(row)["domain"] == "pg.edu.pl"
    assert facts_for(University(name="Other", country="Poland", domains=["example.pl"])) is None
    assert facts_for(University(name="Same domain, other country", country="Ukraine", domains=["pg.gda.pl"])) is None


def test_missing_top_universities_are_added_once(db_session):
    db_session.add(University(name="Warsaw University of Technology", country="Poland", domains=["pw.edu.pl"]))
    db_session.commit()

    assert ensure_catalogue_rows(db_session) == len(ENTRIES) - 1
    assert ensure_catalogue_rows(db_session) == 0


def test_registered_semesters_win_over_the_usual_length():
    from app.services.university_facts_service import programme_length

    entry = {"study_programmes": [
        {"name": "Informatyka", "level": "second cycle", "semesters": {"full-time": 3, "part-time": 4}},
        {"name": "Fizyka", "level": "first cycle", "semesters": {"full-time": 6}},
    ]}
    assert programme_length(entry, "Poland", "Uniwersytet", "Informatyka", "second cycle", None) == {"study_years": 1.5, "duration_source": "register"}
    assert programme_length(entry, "Poland", "Uniwersytet", "informatyka", "second cycle", "part-time")["study_years"] == 2
    # No part-time form in the register: the full-time length is the best official figure.
    assert programme_length(entry, "Poland", "Uniwersytet", "Fizyka", "first cycle", "part-time")["study_years"] == 3
    # Not in the register: the level's usual length, marked as such.
    assert programme_length(entry, "Poland", "Politechnika Gdańska", "Budownictwo", "first cycle", None) == {"study_years": 3.5, "duration_source": "standard"}
    assert programme_length(None, "Poland", "UJ", "Kierunek lekarski", "long-cycle master's", None)["study_years"] == 6
    assert programme_length(None, "Poland", "UJ", "Lekarsko-dentystyczny", "long-cycle master's", None)["study_years"] == 5
    assert programme_length(None, "Poland", "UJ", "Farmacja", "long-cycle master's", None)["study_years"] == 5.5
    assert programme_length(None, "Ukraine", "КПІ", "Комп'ютерні науки", "first cycle", "full-time")["study_years"] == 4
    assert programme_length(None, "Poland", "UJ", "Anything", None, None) == {"study_years": None, "duration_source": None}


def test_most_polish_programmes_have_their_registered_length():
    programmes = [item for entry in ENTRIES if entry["country"] == "Poland" for item in entry["study_programmes"]]
    with_length = [item for item in programmes if item.get("semesters")]
    assert len(with_length) / len(programmes) > .9
    assert all(set(item["semesters"]) <= {"full-time", "part-time"} and all(2 <= value <= 12 for value in item["semesters"].values()) for item in with_length)
