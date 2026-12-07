"""Profile edits, password change, server-side sign-out, the sign-up limit and review races."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models.dispute import Dispute
from app.models.user import User
from app.schemas.dispute import DisputeReview
from app.services.dispute_service import review_dispute
from app.utils.security import create_access_token

client = TestClient(app)
PASSWORD = "Password123!"


def _register(email: str) -> dict:
    response = client.post("/auth/register", json={"name": "Account Tester", "email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_user_can_change_their_name_but_not_to_blank():
    headers = _register("rename@example.com")
    response = client.patch("/users/me", json={"name": "  Waniya Khan  "}, headers=headers)
    assert response.status_code == 200 and response.json()["name"] == "Waniya Khan"
    assert client.get("/users/me", headers=headers).json()["name"] == "Waniya Khan"
    assert client.patch("/users/me", json={"name": "   "}, headers=headers).status_code == 422
    assert client.patch("/users/me", json={"name": "X", "role": "admin"}, headers=headers).status_code == 422
    assert client.patch("/users/me", json={"name": "Ok Name"}).status_code == 401


def test_logout_ends_every_session_of_the_account():
    first = _register("logout@example.com")
    login = client.post("/auth/login", json={"email": "logout@example.com", "password": PASSWORD})
    second = {"Authorization": f"Bearer {login.json()['access_token']}"}

    assert client.post("/auth/logout", headers=first).status_code == 204
    for headers in (first, second):
        response = client.get("/users/me", headers=headers)
        assert response.status_code == 401 and "session has ended" in response.json()["detail"]

    again = client.post("/auth/login", json={"email": "logout@example.com", "password": PASSWORD})
    assert client.get("/users/me", headers={"Authorization": f"Bearer {again.json()['access_token']}"}).status_code == 200


def test_tokens_from_before_token_versions_still_work_until_sign_out():
    _register("legacy@example.com")
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == "legacy@example.com").one()
        # Signed like the old code did: no "ver" claim.
        legacy = create_access_token(subject=user.id)
    finally:
        db.close()
    assert client.get("/users/me", headers={"Authorization": f"Bearer {legacy}"}).status_code == 200


def test_password_change_checks_the_old_password_and_ends_other_sessions():
    old = _register("password@example.com")
    wrong = client.post("/users/me/password", json={"current_password": "nope", "new_password": "NewPass456"}, headers=old)
    assert wrong.status_code == 400
    short = client.post("/users/me/password", json={"current_password": PASSWORD, "new_password": "123"}, headers=old)
    assert short.status_code == 422

    changed = client.post("/users/me/password", json={"current_password": PASSWORD, "new_password": "NewPass456"}, headers=old)
    assert changed.status_code == 200, changed.text
    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert client.get("/users/me", headers=old).status_code == 401      # the old session ended
    assert client.get("/users/me", headers=fresh).status_code == 200    # this device stays signed in

    assert client.post("/auth/login", json={"email": "password@example.com", "password": PASSWORD}).status_code == 401
    assert client.post("/auth/login", json={"email": "password@example.com", "password": "NewPass456"}).status_code == 200


def test_wrong_current_passwords_are_limited():
    headers = _register("guess@example.com")
    body = {"current_password": "wrong", "new_password": "NewPass456"}
    for _ in range(settings.LOGIN_MAX_FAILURES_PER_ACCOUNT):
        assert client.post("/users/me/password", json=body, headers=headers).status_code == 400
    blocked = client.post("/users/me/password", json={**body, "current_password": PASSWORD}, headers=headers)
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers


def test_sign_ups_per_client_are_limited(monkeypatch):
    monkeypatch.setattr(settings, "REGISTER_RATE_LIMIT_PER_HOUR", 2)
    for index in range(2):
        _register(f"spam{index}@example.com")
    blocked = client.post("/auth/register", json={"name": "Spam", "email": "spam9@example.com", "password": PASSWORD})
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers


def test_second_simultaneous_review_does_not_overwrite_the_first():
    user = _register("race-user@example.com")
    submission = client.post("/submissions/text", json={"text": "Yeh khabar viral ho rahi hai."}, headers=user).json()["id"]
    dispute = client.post(
        "/disputes",
        json={"submission_id": submission, "justification": "The official press release contradicts this result."},
        headers=user,
    )
    assert dispute.status_code == 201, dispute.text
    dispute_id = dispute.json()["id"]

    slow = SessionLocal()   # admin B has read the dispute while it was still pending...
    try:
        assert slow.get(Dispute, dispute_id).status == "pending"
        fast = SessionLocal()   # ...when admin A's review is saved
        try:
            review_dispute(fast, dispute_id, DisputeReview(admin_decision="override", override_label="Real",
                                                           admin_comment="Checked by admin A."))
        finally:
            fast.close()
        with pytest.raises(HTTPException) as refused:
            review_dispute(slow, dispute_id, DisputeReview(admin_decision="override", override_label="Fake",
                                                           admin_comment="Checked by admin B."))
        assert refused.value.status_code == 409
    finally:
        slow.close()

    check = SessionLocal()
    try:
        saved = check.get(Dispute, dispute_id)
        assert saved.override_label == "Real" and saved.admin_comment == "Checked by admin A."
        assert saved.submission.final_label == "Real"
    finally:
        check.close()


def test_admin_password_reset_script(monkeypatch):
    import sys
    from scripts import reset_password

    old = _register("forgot@example.com")
    answers = iter(["Reset-Pass-1", "Reset-Pass-1"])
    monkeypatch.setattr(reset_password.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(sys, "argv", ["reset_password.py", "Forgot@Example.com"])
    reset_password.main()

    assert client.get("/users/me", headers=old).status_code == 401
    assert client.post("/auth/login", json={"email": "forgot@example.com", "password": "Reset-Pass-1"}).status_code == 200
