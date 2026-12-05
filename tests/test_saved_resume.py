"""Keeping a CV in memory: only its text is stored, it survives other profile saves and can be checked again or removed."""
import io

from app.core.database import db
from app.core.security import create_jwt_access_token, hash_password
from app.models import User

CSRF = "test-csrf-token"
CV = """Jan Kowalski
jan.kowalski@example.com | +48 600 100 200 | github.com/jank
Summary
Python developer building data tools for finance teams.
Experience
Junior Developer, Acme (2022 - 2024)
- Built an invoice parser used by 40 clients
- Reduced report time by 30%
Education
BSc Computer Science, WSIZ (2018 - 2022)
Skills
Python, SQL, Docker
Projects
- Created an open-source budgeting app with 500 users
""" + "Worked across product, data and support teams to ship reliable features on time. " * 25


def _sign_in(client) -> User:
    user = User(email="keep-cv@example.com", username="keep-cv", password_hash=hash_password("Correct-horse-1"))
    db.session.add(user)
    db.session.commit()
    client.set_cookie("access_token", create_jwt_access_token(subject=str(user.id)))
    client.set_cookie("csrf_token", CSRF)
    return user


def _upload(client, name="cv.txt", body=CV.encode()):
    return client.post("/api/workspace/resume/saved", headers={"X-CSRF-Token": CSRF},
                       data={"file": (io.BytesIO(body), name)}, content_type="multipart/form-data")


def test_save_check_again_and_forget(client):
    user = _sign_in(client)
    assert client.get("/api/workspace/resume/saved").get_json() == {"saved": None}

    saved = _upload(client)
    assert saved.status_code == 200, saved.get_json()
    body = saved.get_json()
    assert body["saved"]["filename"] == "cv.txt" and body["saved"]["score"] == body["review"]["score"]
    assert "text" not in body["saved"]
    assert body["review"]["ai"]["status"] == "skipped"  # saving does not call the model again
    assert user.workspace_data["saved_resume"]["text"].startswith("Jan Kowalski")

    # Saving preferences or the profile must not drop the kept CV, and the workspace state never carries its text.
    assert client.patch("/api/workspace/preferences", headers={"X-CSRF-Token": CSRF},
                        json={"language": "English", "currency": "Local", "theme": "Dark"}).status_code == 200
    assert "saved_resume" not in client.get("/api/workspace").get_json()
    assert client.get("/api/workspace/resume/saved").get_json()["saved"]["filename"] == "cv.txt"

    again = client.post("/api/workspace/resume/saved/review", headers={"X-CSRF-Token": CSRF})
    assert again.status_code == 200
    assert again.get_json()["review"]["max_score"] == 100

    assert client.delete("/api/workspace/resume/saved", headers={"X-CSRF-Token": CSRF}).get_json() == {"saved": None}
    assert client.get("/api/workspace/resume/saved").get_json() == {"saved": None}
    assert client.post("/api/workspace/resume/saved/review", headers={"X-CSRF-Token": CSRF}).status_code == 404


def test_unreadable_file_is_not_kept(client):
    _sign_in(client)
    assert _upload(client, "cv.exe", b"x").status_code == 415
    assert client.get("/api/workspace/resume/saved").get_json() == {"saved": None}
