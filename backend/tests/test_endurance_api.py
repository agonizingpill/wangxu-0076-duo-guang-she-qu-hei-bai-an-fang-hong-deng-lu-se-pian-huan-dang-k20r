import os

os.environ.setdefault("DATABASE_URL", "postgresql://wangxu@127.0.0.1:15432/wangxu")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "integration-test-jwt-secret-at-least-32-chars")
os.environ.setdefault("PROJECT_ID", "endurance-integration")
os.environ["SEED_DEMO"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from core.access import issue  # noqa: E402
from main import app  # noqa: E402
from tests.db_support import seed_fixtures  # noqa: E402

client = TestClient(app)


def token(conn):
    user = conn.execute("SELECT * FROM users WHERE username='op'").fetchone()
    return {"Authorization": f"Bearer {issue(user)}"}


def test_endurance_api_end_to_end(conn):
    seed_fixtures(conn, pairs=3, gears=(4, 6, 8))
    headers = token(conn)
    conn.commit()

    created = client.post("/paper-endurance", headers=headers, json={
        "code": "API-1", "room": "RED-HALL", "lamp_serial": "R-NEW",
        "paper_batch": "RC-J08", "paper_pairs": 3, "minutes": [4, 6, 8]})
    assert created.status_code == 201, created.text

    fog = client.post("/paper-endurance/API-1/fog-prediction", headers=headers, json={
        "blue": 0.5, "green": 0.5, "red": 2.0, "minutes": 4.0})
    assert fog.status_code == 201, fog.text
    assert len(fog.json()["predictions"]) == 3

    claim = client.post("/paper-endurance/API-1/claims", headers=headers,
                        json={"shift": "day"})
    assert claim.status_code == 201, claim.text
    pair = claim.json()
    assert float(pair["minutes"]) == 8

    result = client.post("/paper-endurance/API-1/results", headers=headers, json={
        "pair_id": pair["id"], "control_ref": "AC-8", "exposed_ref": "AE-8",
        "control_density": 0.1, "exposed_density": 0.13})
    assert result.status_code == 201, result.text
    assert result.json()["result"] == "pass"

    view = client.get("/paper-endurance/API-1", headers=headers)
    assert view.status_code == 200
    body = view.json()
    assert body["qualified_minutes"] == 8.0 and body["verdict"] == "qualified"
    assert body["open_pairs"] == 2


def test_endurance_api_requires_bearer_token(conn):
    seed_fixtures(conn)
    conn.commit()
    denied = client.get("/paper-endurance/ORD-X")
    assert denied.status_code == 401


def test_endurance_api_rejects_unknown_order(conn):
    seed_fixtures(conn)
    headers = token(conn)
    conn.commit()
    missing = client.get("/paper-endurance/NOPE", headers=headers)
    assert missing.status_code == 404
