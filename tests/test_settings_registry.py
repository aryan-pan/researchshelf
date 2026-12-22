import json
import subprocess
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import auth, make_pdf, refresh_inbox, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_related_work import FakeModel, _configure, _keys, _manuscript
from test_tts import seed_text_paper
from test_workflow import seed_library

from researchshelf import (
    citations,
    discovery,
    latex,
    llm,
    ocr,
    resolver,
    server_settings,
    settings_registry,
    sync,
    tts,
    watch,
)
from researchshelf.models import LibrarySync, ServerSetting
from researchshelf.schemas import ServerSettingsModel, ServerSettingsOut
from researchshelf.settings_registry import REGISTRY, SECTION_IDS, SETTINGS, normalize


def put(client: TestClient, token: str, **values):
    return client.put("/api/server-settings", json=values, headers=auth(token))


def db_session(client: TestClient):
    return client.app.state.sessionmaker()


# ---- the registry is the single source --------------------------------------


def test_registry_model_and_defaults_agree():
    keys = [s.key for s in SETTINGS]
    assert len(keys) == len(set(keys))
    assert {s.key: s.default for s in SETTINGS} == server_settings.DEFAULTS
    assert set(ServerSettingsModel.model_fields) == set(keys)
    assert set(ServerSettingsOut.model_fields) == set(keys)
    for setting in SETTINGS:
        assert setting.type in settings_registry.TYPES, setting.key
        assert setting.section in SECTION_IDS, setting.key
        assert setting.help.strip() and setting.label.strip(), setting.key
        # Every default is itself a valid stored value.
        assert normalize(setting, setting.default) == setting.default, setting.key
        if setting.depends_on:
            assert setting.depends_on in REGISTRY, setting.key
        if setting.inherits:
            assert REGISTRY[setting.inherits].type == setting.type, setting.key
        if setting.type == "enum":
            assert setting.default in {c.value for c in setting.choices}
        if setting.secret:
            assert setting.external, f"{setting.key} is a key for an outside service"
        if setting.env:
            assert setting.env_attr and setting.default == "", setting.key


def test_section_ids_the_ui_relies_on():
    for section in (
        "general", "privacy", "integrations", "ocr", "listening", "writing",
        "latex", "sharing", "jobs",
    ):
        assert section in SECTION_IDS
        assert any(s.section == section for s in SETTINGS), section


def test_every_service_switch_is_an_external_setting():
    for service in settings_registry.SERVICES:
        for key in (*service.settings, *service.switches, *service.requires):
            assert key in REGISTRY, (service.id, key)
        for key in service.switches:
            assert REGISTRY[key].type == "bool" and REGISTRY[key].external, key
        for key in service.match:
            assert key.startswith("_") or key in REGISTRY


def test_existing_keys_keep_their_names_and_defaults():
    legacy = {
        "server_name": "", "registration_open": "0", "crossref_enabled": "",
        "discovery_enabled": "1", "research_integrity_enabled": "1", "contact_email": "",
        "grobid_url": "", "elsevier_api_key": "", "springer_api_key": "", "ieee_api_key": "",
        "tts_provider": "", "tts_voice": "", "openai_api_key": "", "elevenlabs_api_key": "",
        "llm_provider": "", "llm_base_url": "", "llm_model": "", "llm_api_key": "",
        "llm_max_tokens": "1200",
    }
    for key, default in legacy.items():
        assert server_settings.DEFAULTS[key] == default, key


def test_schema_endpoint_groups_by_section(client: TestClient, admin_token: str):
    body = client.get("/api/server-settings/schema", headers=auth(admin_token)).json()
    assert [s["id"] for s in body["sections"]] == list(SECTION_IDS)
    listed = [item["key"] for sec in body["sections"] for item in sec["settings"]]
    assert sorted(listed) == sorted(REGISTRY)
    by_key = {item["key"]: item for sec in body["sections"] for item in sec["settings"]}
    assert by_key["llm_max_tokens"]["min"] == 100 and by_key["llm_max_tokens"]["unit"] == "tokens"
    assert by_key["llm_api_key"]["secret"] is True
    assert by_key["tts_provider"]["choices"][0] == {"value": "", "label": "Off"}
    assert by_key["suggest_title_weight"]["advanced"] is True
    assert by_key["drafting_note_chars"]["depends_on"] == "drafting_include_notes"
    # Env-backed settings say what "follow the environment" currently means.
    assert by_key["crossref_enabled"]["env_var"] == "RESEARCHSHELF_CROSSREF"
    assert by_key["crossref_enabled"]["env_value"] == "0"  # the test client's environment
    assert by_key["session_ttl_days"]["env_value"] == "30"


# ---- backward compatibility -------------------------------------------------


def test_old_database_values_read_identically(client: TestClient, admin_token: str):
    with db_session(client) as db:
        for key, value in {
            "server_name": "Atkinson Lab",
            "registration_open": "1",
            "crossref_enabled": "",
            "discovery_enabled": "0",
            "research_integrity_enabled": "1",
            "llm_max_tokens": "1200",
            "tts_provider": "openai",
        }.items():
            db.add(ServerSetting(key=key, value=value))
        db.commit()

        assert server_settings.server_name(db) == "Atkinson Lab"
        assert server_settings.registration_open(db) is True
        assert server_settings.discovery_enabled(db) is False
        assert server_settings.get_bool(db, "research_integrity_enabled") is True
        # "" follows the environment, which the test client turned off.
        settings = client.app.state.settings
        assert server_settings.effective_settings(db, settings).crossref_enabled is False
        db.get(ServerSetting, "crossref_enabled").value = "1"
        db.commit()
        assert server_settings.effective_settings(db, settings).crossref_enabled is True

    got = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert got["crossref_enabled"] == "1"
    assert got["llm_max_tokens"] == "1200"
    assert got["tts_provider"] == "openai"
    # Keys added later read as their defaults.
    assert got["latex_engine"] == "auto"
    assert got["tts_max_chars"] == "150000"


def test_unreadable_stored_values_fall_back_and_clamp(client: TestClient, admin_token: str):
    with db_session(client) as db:
        db.add(ServerSetting(key="llm_max_tokens", value="lots"))
        db.add(ServerSetting(key="ocr_max_pages", value="999999"))
        db.add(ServerSetting(key="tts_provider", value="espeak"))
        db.commit()
        assert server_settings.get_int(db, "llm_max_tokens") == 1200
        assert server_settings.get_int(db, "ocr_max_pages") == 5000
        assert server_settings.get_str(db, "tts_provider") == ""
    # Reading them back over the API never breaks the form.
    assert client.get("/api/server-settings", headers=auth(admin_token)).status_code == 200


def test_partial_put_never_blanks_unsent_keys(client: TestClient, admin_token: str):
    put(client, admin_token, server_name="Lab", latex_compile_timeout="90")
    got = put(client, admin_token, contact_email="pi@lab.edu").json()
    assert got["server_name"] == "Lab"
    assert got["latex_compile_timeout"] == "90"


def test_typed_json_values_are_stored_canonically(client: TestClient, admin_token: str):
    got = put(
        client, admin_token,
        registration_open=True, ocr_max_pages=50, llm_temperature=0.7, external_timeout=20.0,
    ).json()
    assert got["registration_open"] == "1"
    assert got["ocr_max_pages"] == "50"
    assert got["llm_temperature"] == "0.7"
    assert got["external_timeout"] == "20"


# ---- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    "key, value",
    [
        ("llm_max_tokens", "99999"),
        ("llm_max_tokens", "many"),
        ("job_history_size", "15.5"),
        ("registration_open", "maybe"),
        ("tts_provider", "espeak"),
        ("latex_engine", "lualatex"),
        ("contact_email", "not-an-email"),
        ("grobid_url", "ftp://grobid.lab"),
        ("ocr_languages", "eng; rm -rf /"),
        ("tts_openai_model", "gpt 4o"),
        ("openai_api_key", "sk with spaces"),
        ("integrity_title_threshold", "0.2"),
        ("server_name", "x" * 81),
    ],
)
def test_invalid_values_are_422_naming_the_field(
    client: TestClient, admin_token: str, key: str, value: str
):
    resp = put(client, admin_token, **{"server_name": "Should not save", key: value})
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    assert [e["loc"] for e in errors] == [["body", key]]
    assert REGISTRY[key].label in errors[0]["msg"]
    # Nothing in a rejected request is saved.
    got = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert got["server_name"] == ""


def test_empty_resets_to_default(client: TestClient, admin_token: str):
    put(client, admin_token, latex_compile_timeout="60")
    got = put(client, admin_token, latex_compile_timeout="").json()
    assert got["latex_compile_timeout"] == ""
    with db_session(client) as db:
        assert server_settings.get_int(db, "latex_compile_timeout") == 180


# ---- secrets ----------------------------------------------------------------


@pytest.mark.parametrize("key", settings_registry.SECRET_KEYS)
def test_every_secret_is_masked_and_round_trips(client: TestClient, admin_token: str, key):
    secret = "sk-live-abcdefgh1234"
    saved = put(client, admin_token, **{key: secret}).json()
    assert saved[key] != secret and saved[key].endswith("1234")
    assert settings_registry.is_masked(saved[key])
    got = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert secret not in json.dumps(got)

    # Saving the whole form as-is sends the mask back; the key survives.
    assert client.put("/api/server-settings", json=got, headers=auth(admin_token)).status_code == 200
    with db_session(client) as db:
        assert server_settings.get_setting(db, key) == secret

    put(client, admin_token, **{key: ""})
    with db_session(client) as db:
        assert server_settings.get_setting(db, key) == ""
    assert client.get("/api/server-settings", headers=auth(admin_token)).json()[key] == ""


def test_llm_module_keeps_its_masking_helpers():
    assert llm.mask_secret("abcdefghijkl") == settings_registry.SECRET_MASK + "ijkl"
    assert llm.is_masked(llm.mask_secret("abcdefghijkl"))


# ---- admin-only -------------------------------------------------------------


def test_new_endpoints_are_admin_only(client: TestClient, admin_token: str):
    member = create_member(client, admin_token, "m@lab.edu")
    for path in (
        "/api/server-settings/schema",
        "/api/admin/external-services",
        "/api/admin/shares",
        "/api/admin/automation",
    ):
        assert client.get(path, headers=auth(member)).status_code == 403, path
        assert client.get(path, headers=auth(admin_token)).status_code == 200, path
    assert client.delete("/api/admin/shares/1", headers=auth(member)).status_code == 403


# ---- switches gate their behavior -------------------------------------------


def test_semantic_scholar_switch(client, admin_token, library_dir: Path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        citations, "fetch_references_s2", lambda *a, **kw: calls.append(a) or None
    )
    library_id = create_library(client, admin_token, library_dir)
    make_pdf(library_dir / "a.pdf", "A Paper")
    scan(client, admin_token, library_id)
    paper = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    client.patch(
        f"/api/papers/{paper[0]['id']}", json={"doi": "10.1/x"}, headers=auth(admin_token)
    )
    put(client, admin_token, semantic_scholar_enabled="0", semantic_scholar_pause="0")
    job = client.post(f"/api/libraries/{library_id}/citations/refresh", headers=auth(admin_token))
    wait_job(client, admin_token, job.json())
    assert calls == []

    put(client, admin_token, semantic_scholar_enabled="1")
    job = client.post(f"/api/libraries/{library_id}/citations/refresh", headers=auth(admin_token))
    wait_job(client, admin_token, job.json())
    assert len(calls) == 1


def test_search_sources_and_result_count(client, admin_token, monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        discovery, "fetch_arxiv", lambda *a, **kw: calls.append(("arxiv", kw)) or []
    )
    monkeypatch.setattr(
        discovery, "fetch_openalex", lambda *a, **kw: calls.append(("openalex", kw)) or []
    )
    put(client, admin_token, discovery_arxiv_enabled="0", search_max_results="5")
    assert client.get("/api/search?q=attention", headers=auth(admin_token)).status_code == 200
    assert [name for name, _ in calls] == ["openalex"]
    assert calls[0][1]["max_results"] == 5

    calls.clear()
    put(client, admin_token, discovery_openalex_enabled="0")
    resp = client.get("/api/search?q=attention", headers=auth(admin_token))
    assert resp.status_code == 403 and "sources" in resp.json()["detail"]
    assert calls == []


def test_discovery_sources_limits_and_staleness(client, admin_token, monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        discovery, "fetch_arxiv", lambda *a, **kw: calls.append(("arxiv", kw)) or []
    )
    monkeypatch.setattr(
        discovery, "fetch_openalex", lambda *a, **kw: calls.append(("openalex", kw)) or []
    )
    project = client.post(
        "/api/projects", json={"name": "P", "keywords": "attention"}, headers=auth(admin_token)
    ).json()
    assert project["discovery_stale_seconds"] == 6 * 3600
    put(
        client, admin_token,
        discovery_openalex_enabled="0", discovery_max_results="3", discovery_stale_hours="24",
    )
    refresh_inbox(client, admin_token, project)
    assert [name for name, _ in calls] == ["arxiv"]
    assert calls[0][1]["max_results"] == 3
    fetched = client.get(f"/api/projects/{project['id']}", headers=auth(admin_token)).json()
    assert fetched["discovery_stale_seconds"] == 24 * 3600
    listed = client.get("/api/projects", headers=auth(admin_token)).json()
    assert listed[0]["discovery_stale_seconds"] == 24 * 3600


def test_shares_switch_refuses_minting_and_suspends_links(
    client, admin_token, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    share = client.post(
        "/api/shares", json={"scope": "library", "target_id": library_id},
        headers=auth(admin_token),
    ).json()
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 200

    put(client, admin_token, shares_enabled="0")
    resp = client.post(
        "/api/shares", json={"scope": "library", "target_id": library_id},
        headers=auth(admin_token),
    )
    assert resp.status_code == 403 and "turned off" in resp.json()["detail"]
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 404
    assert client.get(f"/api/public/shares/{share['token']}/export.bib").status_code == 404
    listed = client.get("/api/admin/shares", headers=auth(admin_token)).json()
    assert [s["status"] for s in listed] == ["disabled"]

    put(client, admin_token, shares_enabled="1")
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 200


def test_share_downloads_switch_and_default_expiry(client, admin_token, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id, paper_id = papers[0]["library_id"], papers[0]["id"]
    share = client.post(
        "/api/shares",
        json={"scope": "library", "target_id": library_id, "allow_downloads": True},
        headers=auth(admin_token),
    ).json()
    file_url = f"/api/public/shares/{share['token']}/papers/{paper_id}/file"
    assert client.get(file_url).status_code == 200

    put(client, admin_token, shares_allow_downloads="0", share_default_expiry_days="7")
    assert client.get(file_url).status_code == 404
    assert client.get(f"/api/public/shares/{share['token']}").json()["allow_downloads"] is False
    refused = client.post(
        "/api/shares",
        json={"scope": "library", "target_id": library_id, "allow_downloads": True},
        headers=auth(admin_token),
    )
    assert refused.status_code == 422

    dated = client.post(
        "/api/shares", json={"scope": "library", "target_id": library_id},
        headers=auth(admin_token),
    ).json()
    expires = datetime.fromisoformat(dated["expires_at"]).replace(tzinfo=timezone.utc)
    assert timedelta(days=6) < expires - datetime.now(timezone.utc) <= timedelta(days=7)
    never = client.post(
        "/api/shares", json={"scope": "library", "target_id": library_id, "expires_in_days": 0},
        headers=auth(admin_token),
    ).json()
    assert never["expires_at"] is None


def test_admin_share_overview_and_revoke(client, admin_token, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    share = client.post(
        "/api/shares", json={"scope": "library", "target_id": library_id, "label": "Reading"},
        headers=auth(admin_token),
    ).json()
    client.get(f"/api/public/shares/{share['token']}")
    listed = client.get("/api/admin/shares", headers=auth(admin_token)).json()
    assert len(listed) == 1
    row = listed[0]
    assert row["target_name"] == "Lab Library" and row["label"] == "Reading"
    assert row["created_by"]["email"] == "admin@lab.edu"
    assert row["view_count"] == 1 and row["status"] == "active"
    assert "token" not in row and "token_hash" not in row

    assert client.delete(f"/api/admin/shares/{row['id']}", headers=auth(admin_token)).status_code == 204
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 404
    assert client.get("/api/admin/shares", headers=auth(admin_token)).json() == []


def test_open_access_download_switch(client, admin_token, library_dir: Path, monkeypatch):
    library_id = create_library(client, admin_token, library_dir)
    calls: list = []
    monkeypatch.setattr(
        resolver, "_arxiv_metadata",
        lambda arxiv_id, timeout: calls.append("meta") or {
            "title": "Attention", "authors": [], "year": 2017, "venue": "arXiv",
            "doi": None, "arxiv_id": arxiv_id, "abstract": None,
        },
    )
    monkeypatch.setattr(resolver, "_download_pdf", lambda *a, **kw: calls.append("pdf"))
    put(client, admin_token, open_access_download_enabled="0")
    resp = client.post(
        f"/api/libraries/{library_id}/resolve", json={"query": "arXiv:1706.03762"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 404 and "turned off" in resp.json()["detail"]
    assert calls == ["meta"]
    kept = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "arXiv:1706.03762", "allow_fileless": True},
        headers=auth(admin_token),
    )
    assert kept.status_code == 201 and kept.json()["file_path"] == ""
    assert "pdf" not in calls


def test_arxiv_metadata_switch(client, admin_token, library_dir: Path, monkeypatch):
    library_id = create_library(client, admin_token, library_dir)
    calls: list = []
    monkeypatch.setattr(resolver, "_arxiv_metadata", lambda *a: calls.append(a))
    put(client, admin_token, arxiv_metadata_enabled="0")
    resp = client.post(
        f"/api/libraries/{library_id}/resolve", json={"query": "arXiv:1706.03762"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 404
    assert calls == []


def test_integrity_sub_switches(client, admin_token, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    put(client, admin_token, integrity_retractions_enabled="0")
    resp = client.post(f"/api/libraries/{library_id}/retractions/check", headers=auth(admin_token))
    assert resp.status_code == 422 and "Retraction" in resp.json()["detail"]
    ok = client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
    assert ok.status_code == 202
    wait_job(client, admin_token, ok.json())
    put(client, admin_token, research_integrity_enabled="0")
    assert (
        client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
        .status_code == 422
    )


def test_ocr_switch(client, admin_token, library_dir: Path, monkeypatch):
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))
    papers = seed_library(client, admin_token, library_dir, ["Scanned"])
    paper_id = papers[0]["id"]
    put(client, admin_token, ocr_enabled="0")
    resp = client.post(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token))
    assert resp.status_code == 422 and "turned off" in resp.json()["detail"]
    status = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert status["available"] is False
    items = {
        i["key"]: i for i in client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    }
    assert items["ocr"]["ready"] is False


def test_ocr_options_reach_tesseract(client, admin_token, library_dir: Path, monkeypatch):
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))
    seen: dict = {}

    def fake_ocr(pdf_path, **options):
        seen.update(options)
        return "Recognized text " * 10

    monkeypatch.setattr(ocr, "_ocr_pdf_text", fake_ocr)
    papers = seed_library(client, admin_token, library_dir, ["Scanned"])
    put(client, admin_token, ocr_max_pages="3", ocr_languages="eng+deu", ocr_dpi="300")
    job = client.post(f"/api/papers/{papers[0]['id']}/ocr", headers=auth(admin_token))
    wait_job(client, admin_token, job.json())
    assert seen == {"languages": "eng+deu", "max_pages": 3, "dpi": 300}


def test_ocr_page_cap_limits_rasterized_pages(tmp_path: Path, monkeypatch):
    rendered: dict = {}
    recognized: list = []

    def convert_from_path(path, dpi, first_page, last_page):
        rendered.update(dpi=dpi, last_page=last_page)
        return [f"page{i}" for i in range(1, 10)]  # a converter ignoring last_page

    monkeypatch.setitem(
        sys.modules, "pdf2image", types.SimpleNamespace(convert_from_path=convert_from_path)
    )
    monkeypatch.setitem(
        sys.modules,
        "pytesseract",
        types.SimpleNamespace(
            image_to_string=lambda image, lang: recognized.append((image, lang)) or image
        ),
    )
    text = ocr._ocr_pdf_text(tmp_path / "x.pdf", languages="deu", max_pages=3, dpi=150)
    assert rendered == {"dpi": 150, "last_page": 3}
    assert recognized == [("page1", "deu"), ("page2", "deu"), ("page3", "deu")]
    assert text == "page1\npage2\npage3"


def test_drafting_privacy_switches(client, admin_token, library_dir: Path, monkeypatch):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    paper_id = papers[0]["id"]
    client.put(
        f"/api/papers/{paper_id}/note", json={"content_md": "PRIVATE-NOTE-TEXT"},
        headers=auth(admin_token),
    )
    client.post(
        f"/api/papers/{paper_id}/annotations",
        json={"page": 1, "quote": "PRIVATE-HIGHLIGHT", "rects": [[0.1, 0.1, 0.2, 0.2]]},
        headers=auth(admin_token),
    )
    key = _keys(client, admin_token)[paper_id]
    manuscript = _manuscript(client, admin_token, f"\\cite{{{key}}}")
    model = FakeModel(reply=f"Related \\cite{{{key}}}.")
    monkeypatch.setattr(llm, "_post_json", model)

    _configure(client, admin_token, drafting_instruction="Write one terse paragraph.")
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", json={},
        headers=auth(admin_token),
    )
    wait_job(client, admin_token, job.json())
    assert "PRIVATE-NOTE-TEXT" in model.prompt
    assert "PRIVATE-HIGHLIGHT" in model.prompt
    assert "Write one terse paragraph." in model.prompt

    _configure(
        client, admin_token,
        drafting_include_notes="0", drafting_include_highlights="0",
        llm_temperature="0.9", llm_context_tokens="16384", llm_timeout="42",
    )
    status = client.get(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", headers=auth(admin_token)
    ).json()
    assert status["includes_notes"] is False and status["includes_highlights"] is False
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", json={},
        headers=auth(admin_token),
    )
    wait_job(client, admin_token, job.json())
    assert "PRIVATE-NOTE-TEXT" not in model.prompt
    assert "PRIVATE-HIGHLIGHT" not in model.prompt
    options = model.calls[-1]["payload"]["options"]
    assert options["temperature"] == 0.9 and options["num_ctx"] == 16384


# ---- numeric levers change behavior -----------------------------------------


def test_tts_spend_cap_limits_narrated_text(client, admin_token, library_dir, monkeypatch):
    paper = seed_text_paper(client, admin_token, library_dir)
    sent: list = []
    monkeypatch.setattr(
        tts, "_openai_chunk",
        lambda text, voice, key, **kw: sent.append((text, kw)) or b"MP3|",
    )
    put(
        client, admin_token,
        tts_provider="openai", openai_api_key="sk-test", tts_max_chars="1000",
        tts_chunk_chars="400", tts_openai_model="tts-1-hd",
    )
    job = client.post(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report["text_chars"] == 1000
    assert sum(len(text) for text, _ in sent) <= 1000
    assert all(len(text) <= 400 for text, _ in sent)
    assert {kw["model"] for _, kw in sent} == {"tts-1-hd"}


def test_compile_timeout_reaches_the_subprocess(client, admin_token, monkeypatch):
    from researchshelf.routers import manuscripts as router_module

    seen: list = []

    def fake_subprocess_run(cmd, **kwargs):
        seen.append(kwargs["timeout"])
        (Path(kwargs["cwd"]) / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(latex, "usable", lambda engine: engine == "pdflatex")
    monkeypatch.setattr(latex, "is_miktex", lambda: False)
    monkeypatch.setattr(latex.subprocess, "run", fake_subprocess_run)
    assert router_module.detect_engine is latex.detect_engine
    put(client, admin_token, latex_compile_timeout="42", latex_log_tail_chars="1000")
    manuscript = client.post(
        "/api/manuscripts", json={"name": "M"}, headers=auth(admin_token)
    ).json()
    job = client.post(f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report["ok"] is True and report["engine"] == "pdflatex"
    assert seen and set(seen) == {42}


def test_preferred_engine_falls_back_with_a_note(client, admin_token, monkeypatch):
    monkeypatch.setattr(latex, "usable", lambda engine: engine == "latexmk")
    assert latex.detect_engine("pdflatex") == "latexmk"
    assert latex.detect_engine("latexmk") == "latexmk"
    put(client, admin_token, latex_engine="pdflatex")
    items = {
        i["key"]: i for i in client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    }
    assert "compiles use latexmk" in items["latex"]["summary"]


def test_manuscript_file_limits(client, admin_token):
    put(client, admin_token, latex_max_files="1", latex_max_file_mb="1")
    manuscript = client.post(
        "/api/manuscripts", json={"name": "M"}, headers=auth(admin_token)
    ).json()
    url = f"/api/manuscripts/{manuscript['id']}/files"
    big = client.post(
        url, files=[("files", ("fig.png", b"x" * (1024 * 1024 + 1), "image/png"))],
        headers=auth(admin_token),
    )
    assert big.status_code == 422 and "1 MB" in big.json()["detail"]
    ok = client.post(url, files=[("files", ("a.sty", b"%", "text/plain"))], headers=auth(admin_token))
    assert ok.status_code == 200
    second = client.post(
        url, files=[("files", ("b.sty", b"%", "text/plain"))], headers=auth(admin_token)
    )
    assert second.status_code == 422 and "at most 1 files" in second.json()["detail"]


def test_job_history_size(client, admin_token):
    put(client, admin_token, job_history_size="10")
    jobs = client.app.state.jobs
    for _ in range(15):
        job = jobs.start("test", 1, lambda db: {})
        for _ in range(200):
            if jobs.get(job["id"])["status"] != "running":
                break
            time.sleep(0.005)
    assert len(jobs.recent(limit=1000)) == 10


def test_session_length_setting(client, admin_token):
    put(client, admin_token, session_ttl_days="2")
    resp = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "secret123"}
    ).json()
    expires = datetime.fromisoformat(resp["expires_at"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    assert timedelta(days=1.9) < expires - datetime.now(timezone.utc) <= timedelta(days=2)


def test_upload_size_limit(client, admin_token, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    put(client, admin_token, upload_max_mb="1")
    big = b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 10)
    resp = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("big.pdf", big, "application/pdf"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 413 and "1 MB" in resp.json()["detail"]
    assert not any(library_dir.rglob("big*.pdf"))


def test_poll_intervals_are_read_live(client, admin_token):
    sessionmaker = client.app.state.sessionmaker
    assert watch.poll_seconds(sessionmaker) == 60
    put(client, admin_token, watch_poll_seconds="15", sync_poll_seconds="600")
    assert watch.poll_seconds(sessionmaker) == 15
    assert sync.poll_seconds(sessionmaker) == 600


def test_suggestion_tuning_is_read_from_settings(client, admin_token):
    from researchshelf import suggest

    with db_session(client) as db:
        assert suggest.tuning(db) == suggest.DEFAULT_TUNING
    put(client, admin_token, suggest_title_weight="7.5", suggest_max_terms="3")
    with db_session(client) as db:
        knobs = suggest.tuning(db)
    assert knobs["title_weight"] == 7.5 and knobs["max_terms"] == 3
    assert len(suggest.salient_terms("alpha beta gamma delta epsilon zeta", 3, 0)) == 3


# ---- overviews --------------------------------------------------------------


def test_external_services_overview(client, admin_token):
    services = {
        s["id"]: s
        for s in client.get("/api/admin/external-services", headers=auth(admin_token)).json()
    }
    assert services["semantic_scholar"]["enabled"] is True
    assert services["semantic_scholar"]["hosts"] == ["api.semanticscholar.org"]
    assert services["crossref_metadata"]["enabled"] is False  # env off in tests
    assert services["grobid"]["configured"] is False
    assert services["tts_openai"]["enabled"] is False

    put(
        client, admin_token,
        semantic_scholar_enabled="0", grobid_url="http://grobid.example.org:8070",
        tts_provider="openai", openai_api_key="sk-test-key-123",
        llm_provider="openai_compatible", llm_base_url="https://api.example.com/v1",
        llm_model="m",
    )
    services = {
        s["id"]: s
        for s in client.get("/api/admin/external-services", headers=auth(admin_token)).json()
    }
    assert services["semantic_scholar"]["enabled"] is False
    assert services["grobid"]["enabled"] is True
    assert services["grobid"]["hosts"] == ["grobid.example.org"]
    assert services["grobid"]["remote"] is True
    assert services["tts_openai"]["enabled"] is True
    assert services["writing_model"]["hosts"] == ["api.example.com"]
    assert services["writing_model"]["remote"] is True
    for service in services.values():
        assert service["sends"] and service["used_for"] and service["settings"]
        assert set(service["switches"]) <= set(service["settings"])
        assert all(REGISTRY[key].type == "bool" for key in service["switches"])
    assert services["discovery_arxiv"]["switches"] == [
        "discovery_enabled", "discovery_arxiv_enabled",
    ]
    assert services["writing_model"]["switches"] == []


def test_automation_overview(client, admin_token, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    client.put(
        f"/api/libraries/{library_id}/watch", json={"enabled": True, "interval_minutes": 5},
        headers=auth(admin_token),
    )
    with db_session(client) as db:
        db.add(
            LibrarySync(
                library_id=library_id, zotero_dir="/srv/zotero", interval_minutes=60,
                created_by=1, last_synced_at=datetime.now(timezone.utc),
                last_report=json.dumps({"error": "No zotero.sqlite"}),
            )
        )
        db.commit()
    body = client.get("/api/admin/automation", headers=auth(admin_token)).json()
    assert body["watch_poll_seconds"] == 60
    [watched] = body["watches"]
    assert watched["library_name"] == "Lab Library" and watched["interval_minutes"] == 5
    assert watched["last_run_at"] is None and watched["enabled"] is True
    [synced] = body["syncs"]
    assert synced["zotero_dir"] == "/srv/zotero"
    assert synced["last_error"] == "No zotero.sqlite"
    assert synced["next_run_at"] is not None


def test_setup_status_reflects_search_and_sharing(client, admin_token):
    def items():
        return {
            i["key"]: i
            for i in client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
        }

    assert items()["search"]["ready"] is True
    assert items()["sharing"]["ready"] is True
    put(client, admin_token, external_search_enabled="0", shares_enabled="0")
    assert items()["search"]["ready"] is False
    assert items()["sharing"]["ready"] is False
    put(client, admin_token, external_search_enabled="1", discovery_arxiv_enabled="0",
        discovery_openalex_enabled="0")
    assert items()["search"]["ready"] is False
    assert items()["discovery"]["ready"] is False


def test_setup_items_point_at_the_settings_page_that_fixes_them(client, admin_token):
    put(client, admin_token, crossref_enabled="0", discovery_enabled="0",
        external_search_enabled="0", shares_enabled="0")
    items = client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    assert items
    for item in items:
        assert item["section"] in (*SECTION_IDS, "api-keys"), item["key"]
        if item["setting"] is not None:
            assert REGISTRY[item["setting"]].section == item["section"], item["key"]
        # The checklist lives on its own page now, so nothing is "below" it.
        assert "below" not in (item["action"] or ""), item["key"]
