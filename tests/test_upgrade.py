import json
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import create_member

from researchshelf import __version__, addons, launcher, upgrade
from researchshelf.models import Notification, SessionInfo

NEXT = "99.0.0"


def _index(*versions: str, **file) -> dict:
    wheel = {"packagetype": "bdist_wheel", "yanked": False, "requires_python": ">=3.11", **file}
    return {"releases": {version: [wheel] for version in versions}}


@pytest.fixture
def installed(client: TestClient, monkeypatch):
    """A server started by the launcher from an installed package, with a
    newer version on offer. Restarts are only counted."""
    monkeypatch.setattr(launcher, "is_checkout", lambda: False)
    monkeypatch.setattr(launcher, "ROOT", Path("/srv/venv/lib/python3/site-packages"))
    monkeypatch.setattr(upgrade, "_index", lambda: _index("0.1.0", __version__, NEXT))
    monkeypatch.setattr(upgrade, "installed_extras", lambda: ["docx"])
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)
    addons._installs.pop(upgrade.JOB, None)
    upgrades = client.app.state.upgrades
    restarted = threading.Event()
    upgrades.restart = restarted.set
    upgrades.restarted = restarted
    monkeypatch.setattr(upgrades, "_restart_soon", restarted.set)
    yield upgrades
    addons._installs.pop(upgrade.JOB, None)


def _pretend(monkeypatch, answer: dict | None = None, fail: str = ""):
    """Stand in for the programs an upgrade runs; returns what was asked."""
    ran = []

    def run(cmd, timeout, cwd=None, env=None):
        ran.append((cmd, env))
        if "venv" in cmd:
            python = Path(cmd[-1]) / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text("")
        if fail and fail in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "warning\nno space left on device\n")
        if launcher.CHECK_FLAG in cmd:
            assert (Path(env["RESEARCHSHELF_DATA_DIR"]) / "researchshelf.db").is_file()
            reply = answer or {"version": NEXT}
            return subprocess.CompletedProcess(cmd, "error" in reply, json.dumps(reply) + "\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(upgrade, "_run", run)
    return ran


def test_newest_release_is_one_that_can_be_installed():
    assert upgrade.newest_release(_index("0.9.0", "0.10.0", "0.2.0")) == "0.10.0"
    assert upgrade.newest_release(_index("1.0.0rc1", "0.10.0")) == "0.10.0"
    assert upgrade.newest_release(_index("2.0.0", yanked=True)) is None
    assert upgrade.newest_release(_index("2.0.0", packagetype="sdist")) is None
    assert upgrade.newest_release(_index("2.0.0", requires_python=">=9.1")) is None
    assert upgrade.newest_release({}) is None


def test_upgrade_installs_beside_tries_on_a_copy_and_restarts(
    client: TestClient, admin_token: str, installed, monkeypatch
):
    ran = _pretend(monkeypatch)
    status = client.get("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert status["latest"] is None and status["checked_at"] is None
    early = client.post("/api/admin/upgrade", headers=auth(admin_token))
    assert early.status_code == 409

    status = client.post("/api/admin/upgrade/check", headers=auth(admin_token)).json()
    assert status["latest"] == NEXT and status["unsupported"] == ""
    assert status["notes_url"].endswith(f"/v{NEXT}")
    job = client.post("/api/admin/upgrade", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    assert wait_job(client, admin_token, job.json()) == {"upgraded": True, "version": NEXT}
    assert installed.restarted.is_set()

    data = client.app.state.settings.data_dir
    assert f"researchshelf[docx]=={NEXT}" in ran[1][0]
    assert ran[2][0][1] == "-P"  # never the code in the folder it starts in
    assert Path(ran[2][1]["RESEARCHSHELF_DATA_DIR"]) != data
    assert launcher.read_state(data)["version"] == NEXT
    assert len(list((data / "backups").glob("*.zip"))) == 1
    assert not (data / "app" / "check").exists()


@pytest.mark.parametrize(("how", "says"), [
    ({"answer": {"error": "its web app is missing"}}, "its web app is missing"),
    ({"answer": {"version": "98.0.0"}}, "98.0.0"),
    ({"fail": "install"}, "no space left"),
])
def test_a_version_that_fails_changes_nothing(
    client: TestClient, admin_token: str, installed, monkeypatch, how, says
):
    _pretend(monkeypatch, **how)
    client.post("/api/admin/upgrade/check", headers=auth(admin_token))
    job = client.post("/api/admin/upgrade", headers=auth(admin_token)).json()
    report = wait_job(client, admin_token, job)
    assert report["upgraded"] is False and says in report["error"]
    status = client.get("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert says in status["error"] and status["upgrading"] is False
    data = client.app.state.settings.data_dir
    assert launcher.read_state(data) == {} and not (data / "app" / NEXT).exists()
    assert not installed.restarted.is_set()
    # The next version is another matter.
    monkeypatch.setattr(upgrade, "_index", lambda: _index("99.1.0"))
    status = client.post("/api/admin/upgrade/check", headers=auth(admin_token)).json()
    assert status["latest"] == "99.1.0" and status["error"] == ""


def test_it_waits_for_other_jobs_before_restarting(
    client: TestClient, admin_token: str, installed, monkeypatch
):
    _pretend(monkeypatch)
    waited, done = [], threading.Event()
    client.app.state.jobs.start("tts", 0, lambda db: done.wait(10) and {} or {})

    def sleep(_seconds):
        waited.append(addons.install_state(upgrade.JOB)["step"])
        assert not installed.restarted.is_set()
        done.set()

    monkeypatch.setattr(upgrade.time, "sleep", sleep)
    client.post("/api/admin/upgrade/check", headers=auth(admin_token))
    job = client.post("/api/admin/upgrade", headers=auth(admin_token)).json()
    again = client.post("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert again["id"] == job["id"]
    for _ in range(200):
        if installed.restarted.wait(0.05):
            break
    assert installed.restarted.is_set() and "1 other job to finish" in waited[0]


def test_restart_needs_force_while_jobs_run(client: TestClient, admin_token: str, installed):
    done = threading.Event()
    client.app.state.jobs.start("tts", 0, lambda db: done.wait(10) and {} or {})
    try:
        busy = client.post("/api/admin/restart", headers=auth(admin_token))
        assert busy.status_code == 409 and not installed.restarted.is_set()
        assert client.post("/api/admin/restart?force=true",
                           headers=auth(admin_token)).status_code == 202
        assert installed.restarted.is_set()
    finally:
        done.set()


def test_only_admins_and_only_where_it_can_work(
    client: TestClient, admin_token: str, installed, monkeypatch
):
    member = create_member(client, admin_token, "ed@example.com")
    for method, path in (("get", ""), ("post", ""), ("post", "/check")):
        assert getattr(client, method)(f"/api/admin/upgrade{path}",
                                       headers=auth(member)).status_code == 403
    assert client.post("/api/admin/restart", headers=auth(member)).status_code == 403

    client.post("/api/admin/upgrade/check", headers=auth(admin_token))
    installed._allowed = False
    status = client.get("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert "RESEARCHSHELF_SELF_UPGRADE" in status["unsupported"] and not status["can_restart"]
    assert client.post("/api/admin/upgrade", headers=auth(admin_token)).status_code == 409
    assert client.post("/api/admin/restart", headers=auth(admin_token)).status_code == 409
    installed._allowed, installed.restart = True, None
    status = client.get("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert "researchshelf command" in status["unsupported"]


def test_admins_hear_of_a_version_once_and_can_leave_it_to_the_server(
    client: TestClient, admin_token: str, installed, monkeypatch
):
    create_member(client, admin_token, "ed@example.com")
    started = []
    monkeypatch.setattr(installed, "start", started.append)
    installed.tick()
    installed.checked_at -= timedelta(days=2)
    installed.tick()
    with client.app.state.sessionmaker() as db:
        notes = db.scalars(select(Notification).where(Notification.kind == "server")).all()
        assert len(notes) == 1 and NEXT in notes[0].title
    assert started == []

    client.put("/api/server-settings", json={"auto_upgrade_enabled": True},
               headers=auth(admin_token))
    installed.tick()
    assert started == []  # someone is using it
    with client.app.state.sessionmaker() as db:
        for info in db.scalars(select(SessionInfo)):
            info.last_used_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    installed.tick()
    assert started == [None]

    # One that was undone isn't tried again by itself.
    launcher.write_state(client.app.state.settings.data_dir,
                         {"version": None, "failed": {"version": NEXT, "reason": "x"}})
    installed.tick()
    assert started == [None]

    client.put("/api/server-settings", json={"update_check_enabled": False},
               headers=auth(admin_token))
    monkeypatch.setattr(installed, "check", lambda: pytest.fail("looked while turned off"))
    installed.checked_at = None
    installed.tick()


# --------------------------------------------------------------------- launcher


@pytest.fixture
def adopted(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(launcher, "is_checkout", lambda: False)
    monkeypatch.setattr(launcher, "_runs", lambda data, version: True)
    launcher.adopt(tmp_path, NEXT)
    return tmp_path


def test_a_newer_adopted_version_runs_and_an_older_one_does_not(adopted: Path, monkeypatch):
    assert launcher.pick(adopted) == NEXT
    monkeypatch.setattr(launcher, "__version__", "100.0.0")  # a newer image was deployed
    assert launcher.pick(adopted) is None
    monkeypatch.setattr(launcher, "__version__", __version__)
    monkeypatch.setattr(launcher, "is_checkout", lambda: True)
    assert launcher.pick(adopted) is None


def test_a_version_that_keeps_dying_is_undone(adopted: Path):
    assert [launcher.pick(adopted) for _ in range(launcher.MAX_TRIES)] == [NEXT, NEXT]
    assert launcher.pick(adopted) is None
    assert launcher.read_state(adopted)["failed"]["version"] == NEXT


def test_undoing_goes_back_to_the_version_that_worked(adopted: Path, monkeypatch):
    launcher.write_state(adopted, {**launcher.read_state(adopted), "started": True})
    launcher.adopt(adopted, "99.1.0")
    monkeypatch.setattr(launcher, "_runs", lambda data, version: version == NEXT)
    assert launcher.pick(adopted) == NEXT
    state = launcher.read_state(adopted)
    assert state["version"] == NEXT and state["failed"]["version"] == "99.1.0"


def test_a_started_version_is_kept_and_older_ones_are_removed(adopted: Path, monkeypatch):
    apps = launcher.app_dir(adopted)
    for version in ("98.0.0", "98.5.0", NEXT):
        (apps / version).mkdir()
    launcher.write_state(adopted, {**launcher.read_state(adopted), "previous": "98.5.0"})
    monkeypatch.setattr(launcher, "__version__", NEXT)
    launcher.confirm(adopted)
    assert (apps / "98.0.0").is_dir()  # this process isn't the adopted one
    monkeypatch.setattr(launcher.sys, "prefix", str(apps / NEXT))
    launcher.confirm(adopted)
    assert launcher.read_state(adopted)["started"] is True
    assert sorted(p.name for p in apps.iterdir() if p.is_dir()) == ["98.5.0", NEXT]


def test_a_broken_state_file_means_this_version(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(launcher, "is_checkout", lambda: False)
    launcher.app_dir(tmp_path).mkdir()
    (launcher.app_dir(tmp_path) / "state.json").write_text("[not json")
    assert launcher.pick(tmp_path) is None


@pytest.mark.skipif(
    not (launcher.ROOT / "researchshelf" / "static" / "index.html").is_file(),
    reason="the web app isn't built",
)
def test_the_check_answers_for_the_version_after_this_one(tmp_path: Path):
    """The contract between versions: `--check <root>` prints its version."""
    proc = subprocess.run(
        [sys.executable, "-m", launcher.MODULE, launcher.CHECK_FLAG, str(launcher.ROOT)],
        capture_output=True, text=True, timeout=120, cwd=launcher.ROOT,
        env={**launcher.os.environ, "RESEARCHSHELF_DATA_DIR": str(tmp_path)},
    )
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"version": __version__}, proc.stderr


# --------------------------------------------------------------------- checkout


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch, installed):
    """A clone that is two commits behind its origin."""
    def git(*args: str, cwd: Path) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
            cwd=cwd, check=True, capture_output=True, text=True,
        ).stdout

    origin, work = tmp_path / "origin", tmp_path / "work"
    (origin / "researchshelf").mkdir(parents=True)
    (origin / "pyproject.toml").write_text('[project]\ndependencies = ["fastapi"]\n')
    (origin / "researchshelf" / "__init__.py").write_text(f'__version__ = "{__version__}"\n')
    (origin / ".gitignore").write_text("static/\n.static-new/\n")
    git("init", "-q", "-b", "main", cwd=origin)
    git("add", "-A", cwd=origin)
    git("commit", "-qm", "base", cwd=origin)
    git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    (work / "researchshelf" / "static").mkdir()
    (work / "researchshelf" / "static" / "index.html").write_text("old page")
    (origin / "researchshelf" / "__init__.py").write_text(f'__version__ = "{NEXT}"\n')
    git("commit", "-qam", "New version", cwd=origin)
    (origin / "pyproject.toml").write_text('[project]\ndependencies = ["fastapi", "extra-dep"]\n')
    git("commit", "-qam", "Need a package", cwd=origin)
    monkeypatch.setattr(launcher, "ROOT", work)
    monkeypatch.setattr(launcher, "is_checkout", lambda: True)
    asked = []

    def run(cmd, timeout, cwd=None, env=None):
        if cmd[0] == "git":
            return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"version": NEXT}), "")

    monkeypatch.setattr(upgrade, "_run", run)
    return work, asked, git


def test_a_checkout_moves_to_its_branch(client: TestClient, admin_token: str, checkout, installed):
    work, asked, git = checkout
    status = client.post("/api/admin/upgrade/check", headers=auth(admin_token)).json()
    assert status["method"] == "checkout" and status["latest"] == NEXT
    assert status["changes"] == ["Need a package", "New version"]
    job = client.post("/api/admin/upgrade", headers=auth(admin_token)).json()
    assert wait_job(client, admin_token, job)["upgraded"] is True
    assert NEXT in (work / "researchshelf" / "__init__.py").read_text()
    assert (work / "researchshelf" / "static" / "index.html").read_text() == "old page"
    assert asked[0][-1] == "extra-dep" and launcher.CHECK_FLAG in asked[1]
    assert len(git("worktree", "list", cwd=work).splitlines()) == 1
    assert installed.restarted.is_set()


def test_a_checkout_with_work_in_it_is_left_alone(
    client: TestClient, admin_token: str, checkout, installed
):
    work, _, git = checkout
    (work / "pyproject.toml").write_text("# mine\n")
    status = client.post("/api/admin/upgrade/check", headers=auth(admin_token)).json()
    assert "pyproject.toml" in status["unsupported"]
    assert client.post("/api/admin/upgrade", headers=auth(admin_token)).status_code == 409
    git("commit", "-qam", "mine", cwd=work)
    status = client.post("/api/admin/upgrade/check", headers=auth(admin_token)).json()
    assert "Merge them by hand" in status["unsupported"]
    assert (work / "pyproject.toml").read_text() == "# mine\n"
