from conftest import auth
from fastapi.testclient import TestClient


def test_prefs_roundtrip_and_validation(client: TestClient, admin_token: str):
    prefs = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    assert {k: prefs[k] for k in ("theme", "accent", "density", "default_library_view")} == {
        "theme": "auto",
        "accent": "indigo",
        "density": "comfortable",
        "default_library_view": "list",
    }

    updated = client.put(
        "/api/me/prefs",
        json={"theme": "dark", "accent": "teal", "density": "compact",
              "default_library_view": "graph"},
        headers=auth(admin_token),
    ).json()
    assert updated["accent"] == "teal"
    assert client.get("/api/me/prefs", headers=auth(admin_token)).json() == updated

    resp = client.put(
        "/api/me/prefs",
        json={"theme": "hotpink", "accent": "indigo", "density": "comfortable",
              "default_library_view": "list"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422


def test_server_settings_and_open_registration(client: TestClient, admin_token: str):
    status = client.get("/api/auth/status").json()
    assert status["server_name"] == "ResearchShelf"
    assert status["registration_open"] is False

    # Closed by default: second registration rejected.
    resp = client.post(
        "/api/auth/register",
        json={"email": "walkin@lab.edu", "name": "Walk In", "password": "secret123"},
    )
    assert resp.status_code == 403

    settings = client.put(
        "/api/server-settings",
        json={"server_name": "Atkinson Lab", "registration_open": "1",
              "crossref_enabled": "0", "discovery_enabled": "0"},
        headers=auth(admin_token),
    ).json()
    assert settings["server_name"] == "Atkinson Lab"

    status = client.get("/api/auth/status").json()
    assert status["server_name"] == "Atkinson Lab"
    assert status["registration_open"] is True

    # Open registration creates a non-admin account.
    resp = client.post(
        "/api/auth/register",
        json={"email": "walkin@lab.edu", "name": "Walk In", "password": "secret123"},
    )
    assert resp.status_code == 201
    assert resp.json()["is_admin"] is False


def test_partial_settings_update_keeps_other_keys(client: TestClient, admin_token: str):
    client.put(
        "/api/server-settings",
        json={"server_name": "Atkinson Lab"},
        headers=auth(admin_token),
    )
    settings = client.put(
        "/api/server-settings",
        json={"contact_email": "pi@lab.edu"},
        headers=auth(admin_token),
    ).json()
    assert settings["server_name"] == "Atkinson Lab"
    assert settings["contact_email"] == "pi@lab.edu"


def test_setup_status_reflects_configuration(client: TestClient, admin_token: str):
    status = client.get("/api/setup-status", headers=auth(admin_token)).json()
    items = {i["key"]: i for i in status["items"]}
    # Every capability is represented.
    assert {"crossref", "discovery", "contact_email", "latex", "tts",
            "grobid", "publishers", "agents"} <= set(items)
    # Fresh server: no contact email, no TTS provider, no API keys yet.
    assert items["contact_email"]["ready"] is False
    assert items["tts"]["ready"] is False
    assert items["agents"]["ready"] is False
    # Not-ready items carry a plain-language next step.
    assert items["tts"]["action"]

    # Configuring a capability flips it to ready.
    client.put(
        "/api/server-settings",
        json={"contact_email": "lab@uni.edu"},
        headers=auth(admin_token),
    )
    client.post("/api/keys", json={"name": "agent"}, headers=auth(admin_token))
    status = client.get("/api/setup-status", headers=auth(admin_token)).json()
    items = {i["key"]: i for i in status["items"]}
    assert items["contact_email"]["ready"] is True
    assert items["agents"]["ready"] is True
    assert items["contact_email"]["action"] is None


def test_setup_status_requires_admin(client: TestClient, admin_token: str):
    client.post(
        "/api/users",
        json={"email": "s@lab.edu", "name": "S", "password": "secret123"},
        headers=auth(admin_token),
    )
    member = client.post(
        "/api/auth/login", json={"email": "s@lab.edu", "password": "secret123"}
    ).json()["token"]
    assert client.get("/api/setup-status", headers=auth(member)).status_code == 403


def test_server_settings_require_admin(client: TestClient, admin_token: str):
    client.post(
        "/api/users",
        json={"email": "m@lab.edu", "name": "M", "password": "secret123"},
        headers=auth(admin_token),
    )
    member = client.post(
        "/api/auth/login", json={"email": "m@lab.edu", "password": "secret123"}
    ).json()["token"]
    assert client.get("/api/server-settings", headers=auth(member)).status_code == 403
    assert client.get("/api/server-info", headers=auth(member)).status_code == 403
    assert client.get("/api/jobs", headers=auth(member)).status_code == 403


def test_server_info_and_job_history(client: TestClient, admin_token: str, tmp_path):
    info = client.get("/api/server-info", headers=auth(admin_token)).json()
    assert info["users"] == 1
    assert info["database_bytes"] > 0
    assert "Python" in info["platform"]

    folder = tmp_path / "lib"
    folder.mkdir()
    library = client.post(
        "/api/libraries",
        json={"name": "L", "folder_path": str(folder)},
        headers=auth(admin_token),
    ).json()
    client.post(f"/api/libraries/{library['id']}/scan", headers=auth(admin_token))

    jobs = client.get("/api/jobs", headers=auth(admin_token)).json()
    assert len(jobs) == 1
    assert jobs[0]["kind"] == "scan"


def test_discovery_toggle_gates_refresh(client: TestClient, admin_token: str, monkeypatch):
    from researchshelf import discovery

    monkeypatch.setattr(
        discovery, "fetch_arxiv",
        lambda keywords, **kw: [{"title": "X", "authors": [], "year": 2026, "venue": "arXiv",
                                 "doi": None, "arxiv_id": "2601.00001", "abstract": None,
                                 "url": None, "source": "arxiv", "reason": ""}],
    )
    project = client.post(
        "/api/projects",
        json={"name": "P", "keywords": "attention"},
        headers=auth(admin_token),
    ).json()

    client.put(
        "/api/server-settings",
        json={"server_name": "", "registration_open": "0",
              "crossref_enabled": "", "discovery_enabled": "0"},
        headers=auth(admin_token),
    )
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result == {"added": 0, "duplicates": 0}

    client.put(
        "/api/server-settings",
        json={"server_name": "", "registration_open": "0",
              "crossref_enabled": "", "discovery_enabled": "1"},
        headers=auth(admin_token),
    )
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result["added"] == 1


def test_admin_can_turn_crossref_on_when_the_environment_disables_it(
    client: TestClient, admin_token: str
):
    """The test server runs with Crossref off by environment. The Settings
    toggle shows the effective state and writes an explicit override, so
    switching it on has to actually turn enrichment on."""
    info = client.get("/api/server-info", headers=auth(admin_token)).json()
    assert info["crossref_env_enabled"] is False

    def crossref_ready() -> bool:
        items = client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
        return next(i for i in items if i["key"] == "crossref")["ready"]

    assert crossref_ready() is False
    client.put("/api/server-settings", json={"crossref_enabled": "1"}, headers=auth(admin_token))
    assert crossref_ready() is True
    client.put("/api/server-settings", json={"crossref_enabled": "0"}, headers=auth(admin_token))
    assert crossref_ready() is False


def test_external_search_follows_its_own_switch(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf import discovery

    calls: list[str] = []
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **k: calls.append("arxiv") or [])
    monkeypatch.setattr(
        discovery, "fetch_openalex", lambda *a, **k: calls.append("openalex") or []
    )
    assert client.get("/api/search?q=attention", headers=auth(admin_token)).status_code == 200
    assert sorted(calls) == ["arxiv", "openalex"]

    calls.clear()
    client.put(
        "/api/server-settings", json={"external_search_enabled": "0"}, headers=auth(admin_token)
    )
    resp = client.get("/api/search?q=attention", headers=auth(admin_token))
    assert resp.status_code == 403
    assert "turned off" in resp.json()["detail"]
    assert calls == []
    # The user's own shelf stays searchable.
    assert client.get("/api/search/mine?q=attention", headers=auth(admin_token)).status_code == 200

    # Project discovery off no longer takes Find papers with it.
    client.put(
        "/api/server-settings",
        json={"external_search_enabled": "1", "discovery_enabled": "0"},
        headers=auth(admin_token),
    )
    assert client.get("/api/search?q=attention", headers=auth(admin_token)).status_code == 200
    assert sorted(calls) == ["arxiv", "openalex"]


def test_external_search_upgrades_from_the_discovery_switch(
    client: TestClient, admin_token: str, monkeypatch
):
    """A server whose admin turned discovery off before Find papers had its
    own switch keeps Find papers off until the new switch is saved."""
    from researchshelf import discovery

    calls: list[str] = []
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **k: calls.append("arxiv") or [])
    client.put(
        "/api/server-settings", json={"discovery_enabled": "0"}, headers=auth(admin_token)
    )
    got = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert got["external_search_enabled"] == "0"
    assert client.get("/api/search?q=attention", headers=auth(admin_token)).status_code == 403
    assert calls == []


def test_setup_status_covers_ocr_and_latex_confinement(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf import ocr

    monkeypatch.setattr(ocr, "ocr_available", lambda: (False, "Install tesseract."))
    monkeypatch.setattr("researchshelf.routers.admin.detect_engine", lambda *_: "latexmk")
    items = {
        i["key"]: i
        for i in client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    }
    assert items["ocr"]["ready"] is False
    assert items["ocr"]["action"] == "Install tesseract."
    assert "restricted" in items["latex"]["summary"]

    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))
    monkeypatch.setattr("researchshelf.routers.admin.detect_engine", lambda *_: "tectonic")
    items = {
        i["key"]: i
        for i in client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    }
    assert items["ocr"]["ready"] is True
    assert "bubblewrap" in items["latex"]["summary"]


NEW_PREF_DEFAULTS = {
    "reader_zoom": "fit_width",
    "reader_reopen_last_page": True,
    "reader_citation_markers": True,
    "reader_highlight_color": "yellow",
    "reader_show_others_highlights": True,
    "editor_default_mode": "rich",
    "editor_font_size": "default",
    "editor_line_wrap": True,
    "editor_autosave_seconds": 0.9,
    "cite_panel_open": True,
    "cite_auto_suggest": True,
    "narration_speed": 1.0,
    "narration_skip_back_seconds": 15,
    "narration_skip_forward_seconds": 30,
    "search_include_external": True,
    "library_sort": "added_desc",
    "library_default_filter": "all",
}

NEW_PREF_VALUES = {
    "reader_zoom": "fit_page",
    "reader_reopen_last_page": False,
    "reader_citation_markers": False,
    "reader_highlight_color": "blue",
    "reader_show_others_highlights": False,
    "editor_default_mode": "latex",
    "editor_font_size": "x-large",
    "editor_line_wrap": False,
    "editor_autosave_seconds": 2.5,
    "cite_panel_open": False,
    "cite_auto_suggest": False,
    "narration_speed": 1.5,
    "narration_skip_back_seconds": 10,
    "narration_skip_forward_seconds": 45,
    "search_include_external": False,
    "library_sort": "year_desc",
    "library_default_filter": "unread",
}


def _store_raw_prefs(client: TestClient, prefs_json: str) -> None:
    from researchshelf.models import UserPref

    with client.app.state.sessionmaker() as db:
        db.add(UserPref(user_id=1, prefs_json=prefs_json))
        db.commit()


def test_new_prefs_default_for_existing_users(client: TestClient, admin_token: str):
    # Prefs saved before these fields existed.
    _store_raw_prefs(client, '{"theme": "dark", "accent": "teal"}')
    prefs = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    assert prefs["theme"] == "dark"
    assert prefs["accent"] == "teal"
    for key, default in NEW_PREF_DEFAULTS.items():
        assert prefs[key] == default, key


def test_stale_stored_pref_drops_alone(client: TestClient, admin_token: str):
    _store_raw_prefs(
        client, '{"theme": "dark", "reader_zoom": "gigantic", "retired_key": 1}'
    )
    prefs = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    assert prefs["theme"] == "dark"
    assert prefs["reader_zoom"] == "fit_width"
    assert "retired_key" not in prefs
    resp = client.put("/api/me/prefs", json={"density": "compact"}, headers=auth(admin_token))
    assert resp.status_code == 200
    assert resp.json()["theme"] == "dark"


def test_prefs_partial_update_keeps_other_keys(client: TestClient, admin_token: str):
    client.put(
        "/api/me/prefs", json={"theme": "dark", "library_sort": "title"},
        headers=auth(admin_token),
    )
    updated = client.put(
        "/api/me/prefs", json={"narration_speed": 1.25}, headers=auth(admin_token)
    ).json()
    assert updated["theme"] == "dark"
    assert updated["library_sort"] == "title"
    assert updated["narration_speed"] == 1.25
    assert client.get("/api/me/prefs", headers=auth(admin_token)).json() == updated


def test_every_new_pref_round_trips(client: TestClient, admin_token: str):
    saved = client.put("/api/me/prefs", json=NEW_PREF_VALUES, headers=auth(admin_token))
    assert saved.status_code == 200, saved.text
    fetched = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    for key, value in NEW_PREF_VALUES.items():
        assert saved.json()[key] == value, key
        assert fetched[key] == value, key


def test_new_prefs_validation(client: TestClient, admin_token: str):
    bad = [
        {"reader_zoom": "400"},
        {"reader_highlight_color": "orange"},
        {"editor_default_mode": "word"},
        {"editor_font_size": "huge"},
        {"editor_autosave_seconds": 0.1},
        {"editor_autosave_seconds": 6},
        {"narration_speed": 0.25},
        {"narration_speed": 4},
        {"narration_skip_back_seconds": 2},
        {"narration_skip_forward_seconds": 600},
        {"library_sort": "random"},
        {"library_default_filter": "archived"},
        {"cite_panel_open": "sometimes"},
    ]
    for body in bad:
        resp = client.put("/api/me/prefs", json=body, headers=auth(admin_token))
        assert resp.status_code == 422, body
    prefs = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    for key, default in NEW_PREF_DEFAULTS.items():
        assert prefs[key] == default, key


def test_prefs_are_per_user(client: TestClient, admin_token: str):
    client.post(
        "/api/users",
        json={"email": "bo@lab.edu", "name": "Bo", "password": "secret123"},
        headers=auth(admin_token),
    )
    bo = client.post(
        "/api/auth/login", json={"email": "bo@lab.edu", "password": "secret123"}
    ).json()["token"]
    client.put("/api/me/prefs", json={"library_sort": "title"}, headers=auth(admin_token))
    assert client.get("/api/me/prefs", headers=auth(bo)).json()["library_sort"] == "added_desc"
