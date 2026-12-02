from datetime import datetime, timedelta, timezone
from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_gaps import seed

from researchshelf.models import ReadingState


def test_reading_goal(client: TestClient, admin_token: str, library_dir: Path):
    h = auth(admin_token)
    first = client.get("/api/me/reading-goal", headers=h).json()
    assert first["goal"] == 0 and first["read_this_week"] == 0 and len(first["weeks"]) == 8
    assert client.put("/api/me/prefs", json={"reading_goal_per_week": 51},
                      headers=h).status_code == 422
    client.put("/api/me/prefs", json={"reading_goal_per_week": 2}, headers=h)

    _, paper = seed(client, admin_token, library_dir)
    client.put(f"/api/papers/{paper['id']}/reading-state", json={"status": "read", "page": 3},
               headers=h)
    goal = client.get("/api/me/reading-goal", headers=h).json()
    assert goal["goal"] == 2 and goal["read_this_week"] == 1 and goal["weeks"][-1]["read"] == 1

    with client.app.state.sessionmaker() as db:
        state = db.query(ReadingState).one()
        state.updated_at = datetime.now(timezone.utc) - timedelta(weeks=2)
        db.commit()
    goal = client.get("/api/me/reading-goal", headers=h).json()
    assert goal["read_this_week"] == 0 and goal["weeks"][-3]["read"] == 1
    monday = datetime.fromisoformat(goal["weeks"][-1]["week_start"])
    assert monday.weekday() == 0
