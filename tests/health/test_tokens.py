from tests.conftest import all_settings
from app.auth import sessions
from app.ingest import tokens
from app.models import IngestToken
from app.routers import apple_health
from photo_helpers import other_client


def _session_id(c):
    return sessions.hash_token(c.cookies.get("amide_session"))      # the server keys things by the hash of the cookie token


def test_health_token_works_for_a_non_admin_and_is_shown_once(client, db):
    with other_client("healthmember") as member:
        r = member.post("/settings/apple-health/token", data={"label": "iPhone"})
        assert r.status_code == 303 and r.headers["location"] == "/settings?section=data#integrations"
        token = db.query(IngestToken).one()
        assert token.scope == "health" and token.label == "iPhone"
        shown = apple_health.take_new_token(_session_id(member))
        assert shown is not None and shown[0].startswith(tokens.HEALTH_PREFIX) and shown[1] == "iPhone"
        assert apple_health.take_new_token(_session_id(member)) is None       # gone after the first look
        assert tokens.find_token(db, f"Bearer {shown[0]}", scope="health").id == token.id
        assert shown[0] not in (token.token_hash, token.prefix) and token.token_hash == tokens.hash_secret(shown[0])


def test_watcher_token_is_refused_on_health_scope(db, me):
    _, secret = tokens.create_token(db, me, "w")
    assert tokens.find_token(db, f"Bearer {secret}") is not None
    assert tokens.find_token(db, f"Bearer {secret}", scope="health") is None


def test_health_token_is_refused_on_watcher_scope(db, me):
    _, secret = tokens.create_token(db, me, "h", scope="health")
    assert secret.startswith(tokens.HEALTH_PREFIX)
    assert tokens.find_token(db, f"Bearer {secret}", scope="health") is not None
    assert tokens.find_token(db, f"Bearer {secret}") is None


def test_revoked_token_is_refused(db, me):
    token, secret = tokens.create_token(db, me, "h", scope="health")
    assert tokens.revoke_token(db, token.id) is True
    assert tokens.find_token(db, f"Bearer {secret}", scope="health") is None


def test_one_person_cannot_revoke_anothers_token(client, db, me):
    token, secret = tokens.create_token(db, me, "h", scope="health")
    with other_client("healthintruder") as member:
        assert member.post(f"/settings/apple-health/token/{token.id}/revoke", data={}).status_code in (303, 404)
    db.expire_all()
    assert db.get(IngestToken, token.id).revoked_at is None
    assert tokens.find_token(db, f"Bearer {secret}", scope="health") is not None
    assert client.post(f"/settings/apple-health/token/{token.id}/revoke", data={}).status_code == 200      # the owner's own redirect lands on /settings
    db.expire_all()
    assert db.get(IngestToken, token.id).revoked_at is not None


def test_at_most_ten_live_tokens_per_person(client, db, me):
    for i in range(10):
        tokens.create_token(db, me, f"phone {i}", scope="health")
    revoked, _ = tokens.create_token(db, me, "old", scope="health")
    tokens.revoke_token(db, revoked.id)                            # a revoked one does not count
    r = client.post("/settings/apple-health/token", data={"label": "eleventh"}, follow_redirects=False)
    assert r.status_code == 303
    assert db.query(IngestToken).filter_by(scope="health", revoked_at=None).count() == 10
    assert db.query(IngestToken).filter_by(label="eleventh").count() == 0
    page = all_settings(client).text
    assert "You have 10 tokens, the most allowed" in page and 'action="/settings/apple-health/token"' not in page
    client.post(f"/settings/apple-health/token/{db.query(IngestToken).filter_by(label='phone 0').one().id}/revoke")
    assert 'action="/settings/apple-health/token"' in all_settings(client).text


def test_the_watcher_admin_page_never_lists_or_revokes_health_tokens(client, db, me):
    health, _ = tokens.create_token(db, me, "Zephyr phone", scope="health")
    watcher, _ = tokens.create_token(db, me, "Borealis watcher")
    page = client.get("/settings/ingest").text
    assert "Borealis watcher" in page and "Zephyr phone" not in page
    client.post(f"/settings/ingest/tokens/{health.id}/revoke")
    db.expire_all()
    assert db.get(IngestToken, health.id).revoked_at is None
    client.post(f"/settings/ingest/tokens/{watcher.id}/revoke")
    db.expire_all()
    assert db.get(IngestToken, watcher.id).revoked_at is not None
