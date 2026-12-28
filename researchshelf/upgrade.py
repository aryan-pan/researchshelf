"""Upgrading the server from its own Settings page.

Two ways, by how the server is installed:

- ``release``: the newest release on PyPI is installed into an environment
  of its own under ``data_dir/app`` (see ``launcher``), whatever the server
  was installed with: a container image, uv, pipx or pip.
- ``checkout``: a git checkout is moved to its branch's newest commit, with
  the web app and any new dependencies built beside it first.

Either way the database is backed up, the new version is tried on a copy of
it, other jobs are waited for, and only then does the server restart. Until
that moment nothing the running server uses has changed.

``_index`` and ``_run`` are the calls that leave the process (stubbed in
tests).
"""

import importlib.metadata
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import func, select

from . import __version__, addons, backup, launcher
from .models import Notification, SessionInfo, User
from .notify import notify
from .server_settings import get_bool

logger = logging.getLogger(__name__)

PACKAGE = "researchshelf"
INDEX_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
RELEASES_URL = "https://github.com/aryan-pan/researchshelf/releases"
JOB = "upgrade"
CHECK_EVERY = timedelta(hours=24)
POLL_SECONDS = 600
QUIET_FOR = timedelta(minutes=15)  # nobody has used the server for this long
WAIT_FOR_JOBS = 30 * 60
NEEDED_BYTES = 500_000_000
# Optional parts that are for working on ResearchShelf, not for running it.
_DEV_EXTRAS = {"dev", "docs"}
# Tells one run of the server from the next.
BOOT = uuid.uuid4().hex


class UpgradeError(Exception):
    """The upgrade can't go on; the message says why. Nothing has changed."""


# --------------------------------------------------------- leaving the process


def _index() -> dict:
    """What PyPI knows about ResearchShelf."""
    resp = httpx.get(INDEX_URL, timeout=20, follow_redirects=True,
                     headers={"User-Agent": PACKAGE})
    resp.raise_for_status()
    return resp.json()


def _run(cmd: list[str], timeout: float, cwd: Path | None = None,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=cwd, env=env)


def _do(what: str, cmd: list[str], timeout: float, cwd: Path | None = None,
        env: dict[str, str] | None = None) -> str:
    """Run a program; its output, or an UpgradeError naming the step."""
    try:
        proc = _run(cmd, timeout, cwd, env)
    except subprocess.TimeoutExpired as exc:
        raise UpgradeError(f"{what} took too long.") from exc
    except OSError as exc:
        raise UpgradeError(f"{what} failed: {exc}") from exc
    if proc.returncode != 0:
        output = (proc.stderr or proc.stdout or "").strip()
        logger.warning("%s failed: %s", what, output[-4000:])
        last = output.splitlines()[-1:] or ["no reason given"]
        raise UpgradeError(f"{what} failed: {last[0][:300]}")
    return proc.stdout


def _git(root: Path, *args: str, timeout: float = 60) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return _do(f"git {args[0]}", ["git", *args], timeout, root, env).strip()


# ----------------------------------------------------------------- what is new


def newest_release(index: dict) -> str | None:
    """The newest version on PyPI that this Python can run: released,
    not withdrawn, and with the built package."""
    found = []
    for version, files in (index.get("releases") or {}).items():
        if launcher.parse(version) and any(
            f.get("packagetype") == "bdist_wheel" and not f.get("yanked")
            and _python_fits(f.get("requires_python") or "")
            for f in files
        ):
            found.append(version)
    return max(found, key=launcher.parse, default=None)


def _python_fits(requires: str) -> bool:
    """Whether this Python meets a ``>=3.11``-style requirement. Anything
    more involved is left to the installer, which refuses what won't work."""
    for minimum in re.findall(r">=\s*(\d+)\.(\d+)", requires):
        if sys.version_info[:2] < tuple(int(part) for part in minimum):
            return False
    return True


def installed_extras() -> list[str]:
    """The optional parts (``[docx]``, ``[tts]``…) this installation has, so
    that the new version gets them too."""
    try:
        requires = importlib.metadata.requires(PACKAGE) or []
    except importlib.metadata.PackageNotFoundError:
        return []
    needs: dict[str, list[str]] = {}
    for line in requires:
        extra = re.search(r"extra\s*==\s*['\"]([\w-]+)['\"]", line)
        if extra:
            needs.setdefault(extra.group(1), []).append(re.match(r"[\w.-]+", line).group(0))

    def present(name: str) -> bool:
        try:
            importlib.metadata.version(name)
            return True
        except importlib.metadata.PackageNotFoundError:
            return False

    return sorted(extra for extra, names in needs.items()
                  if extra not in _DEV_EXTRAS and all(present(name) for name in names))


# --------------------------------------------------------------------- upgrades


class Upgrades:
    """What this server knows about newer versions, and the way to them."""

    def __init__(self, sessionmaker, jobs, settings) -> None:
        self._sessionmaker = sessionmaker
        self._jobs = jobs
        self._data_dir = settings.data_dir
        self._allowed = settings.self_upgrade
        self.restart = None  # set by the launcher, which can start it again
        self.latest: str | None = None  # newer than the running one
        self.changes: list[str] = []  # a checkout's new commits
        self.change_count = 0
        self.checked_at: datetime | None = None
        self.check_error = ""
        self._blocked = ""  # why a checkout can't be moved forward
        self._tried: tuple | None = None  # what the last attempt was for

    # ---------------------------------------------------------------- about

    def method(self) -> str:
        return "checkout" if launcher.is_checkout() else "release"

    def unsupported(self) -> str:
        """Why this server can't upgrade itself, if it can't."""
        if getattr(sys, "frozen", False):
            return "Download the new version of the app from the release page."
        if not self._allowed:
            return ("Upgrading from here is turned off for this server "
                    "(RESEARCHSHELF_SELF_UPGRADE=0).")
        if self.restart is None:
            return ("The server wasn't started with the researchshelf command, so it "
                    "can't restart itself.")
        if self.method() == "release" and launcher.ROOT.name not in (
            "site-packages", "dist-packages"
        ):
            return "This server runs from a source folder. Update that folder instead."
        return self._blocked

    def status(self) -> dict:
        state = addons.install_state(JOB)
        failed = launcher.read_state(self._data_dir).get("failed")
        with self._sessionmaker() as db:
            auto_check = get_bool(db, "update_check_enabled")
        return {
            "version": __version__,
            "boot": BOOT,
            "method": self.method(),
            "latest": self.latest,
            "changes": self.changes,
            "change_count": self.change_count,
            "notes_url": f"{RELEASES_URL}/tag/v{self.latest}"
            if self.latest and self.method() == "release" else RELEASES_URL,
            "unsupported": self.unsupported(),
            "auto_check": auto_check,
            "checked_at": self.checked_at,
            "check_error": self.check_error,
            "upgrading": state["installing"],
            "step": state["step"],
            "error": state["error"] if self._tried == self._offer() else "",
            "failed": failed
            if failed and self.latest in (None, failed.get("version")) else None,
            "can_restart": self.restart is not None and self._allowed,
            "running_jobs": len(self._other_jobs()),
        }

    def _offer(self) -> tuple:
        return self.latest, self.change_count

    def _other_jobs(self) -> list[dict]:
        return [job for job in self._jobs.running() if job["kind"] != JOB]

    # ---------------------------------------------------------------- check

    def check(self) -> None:
        """Look for a newer version. Never raises: the reason it couldn't
        is part of the status."""
        self.check_error = ""
        try:
            if self.method() == "checkout":
                self._check_checkout()
            else:
                version = newest_release(_index())
                self.latest = version if version and launcher.newer(version, __version__) else None
        except UpgradeError as exc:
            self.check_error = str(exc)
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as exc:
            logger.info("looking for a new version failed: %s", exc)
            self.check_error = "Couldn't reach pypi.org to look for a new version."
        self.checked_at = datetime.now(timezone.utc)

    def _check_checkout(self) -> None:
        root = launcher.ROOT
        self.latest, self.changes, self.change_count, self._blocked = None, [], 0, ""
        try:
            upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        except UpgradeError:
            self._blocked = "This checkout isn't on a branch that follows a remote one."
            return
        _git(root, "fetch", "--quiet", upstream.split("/", 1)[0], timeout=120)
        self.change_count = int(_git(root, "rev-list", "--count", "HEAD..@{u}"))
        if not self.change_count:
            return
        self.changes = _git(root, "log", "--no-merges", "--format=%s", "-n", "20",
                            "HEAD..@{u}").splitlines()
        found = re.search(r'__version__ = "([^"]+)"',
                          _git(root, "show", "@{u}:researchshelf/__init__.py"))
        self.latest = found.group(1) if found else _git(root, "rev-parse", "--short", "@{u}")
        self._blocked = self._checkout_problem(root)

    @staticmethod
    def _checkout_problem(root: Path) -> str:
        changed = _git(root, "status", "--porcelain", "--untracked-files=no").splitlines()
        if changed:
            names = ", ".join(line[2:].strip() for line in changed[:3])
            more = f" and {len(changed) - 3} more" if len(changed) > 3 else ""
            return f"This checkout has changes that aren't committed: {names}{more}."
        if int(_git(root, "rev-list", "--count", "@{u}..HEAD")):
            return "This checkout has commits its remote branch doesn't. Merge them by hand."
        return ""

    # -------------------------------------------------------------- upgrade

    def start(self, user_id: int | None) -> dict:
        """The job upgrading to the newest version: the running one, or a
        new one."""
        problem = self.unsupported()
        if problem:
            raise UpgradeError(problem)
        if self.latest is None:
            raise UpgradeError("There is no newer version to upgrade to.")
        version = self.latest
        self._tried = self._offer()

        def work(db) -> dict:
            error = "The upgrade stopped unexpectedly. Nothing has changed."
            try:
                addons.report(JOB, "Backing up the database")
                backup.create_backup(db, self._data_dir, include_files=False)
                if self.method() == "checkout":
                    self._upgrade_checkout()
                else:
                    self._upgrade_release(version)
                error = ""
            except UpgradeError as exc:
                error = str(exc)
                return {"upgraded": False, "error": error}
            finally:
                if error:
                    addons.finish(JOB, error)
            addons.report(JOB, "Restarting")
            self._restart_soon()
            return {"upgraded": True, "version": version}

        job_id, _started = addons.claim(
            JOB, lambda: self._jobs.start(JOB, 0, work, user_id=user_id)["id"]
        )
        return self._jobs.get(job_id)

    def _restart_soon(self) -> None:
        # Lets the request or poll that is being answered finish first.
        timer = threading.Timer(1.5, self.restart)
        timer.daemon = True
        timer.start()

    def request_restart(self) -> None:
        if self.restart is None or not self._allowed:
            raise UpgradeError("This server can't restart itself.")
        if addons.install_state(JOB)["installing"]:
            raise UpgradeError("An upgrade is running. It restarts the server when it is done.")
        self._restart_soon()

    def _wait_for_jobs(self) -> None:
        """A restart ends whatever is running, so let it finish."""
        deadline = time.monotonic() + WAIT_FOR_JOBS
        while jobs := self._other_jobs():
            if time.monotonic() > deadline:
                raise UpgradeError("Other jobs were still running after 30 minutes. Nothing "
                                   "has changed; try again when they are done.")
            count = len(jobs)
            addons.report(JOB, f"Waiting for {count} other job{'s' if count > 1 else ''} to finish")
            time.sleep(2)

    def _try_out(self, command: list[str], root: Path, env: dict[str, str]) -> str:
        """Run the new version's own check on a copy of the database.
        Returns its version."""
        addons.report(JOB, "Trying the new version")
        folder = launcher.app_dir(self._data_dir) / "check"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        try:
            backup.snapshot_database(self._data_dir / "researchshelf.db",
                                     folder / "researchshelf.db")
            env = {**os.environ, **env, "RESEARCHSHELF_DATA_DIR": str(folder)}
            try:
                proc = _run([*command, launcher.CHECK_FLAG, str(root)], 600, None, env)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise UpgradeError(f"The new version doesn't run here: {exc}") from exc
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        answer: dict = {}
        for line in reversed(proc.stdout.strip().splitlines()):
            try:
                answer = json.loads(line)
                break
            except ValueError:
                continue
        if proc.returncode != 0 or not isinstance(answer, dict) or not answer.get("version"):
            logger.warning("the new version's check failed: %s", proc.stderr[-4000:])
            last = proc.stderr.strip().splitlines()[-1:] or ["no reason given"]
            reason = isinstance(answer, dict) and answer.get("error") or last[0]
            raise UpgradeError(f"The new version doesn't work here, so nothing was changed: "
                               f"{str(reason)[:300]}")
        return answer["version"]

    # -------------------------------------------------------------- release

    def _upgrade_release(self, version: str) -> None:
        apps = launcher.app_dir(self._data_dir)
        apps.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(apps).free < NEEDED_BYTES:
            raise UpgradeError("There isn't enough free disk space for another version (500 MB).")
        folder = apps / version
        python = launcher.python_of(self._data_dir, version)
        extras = ",".join(installed_extras())
        wanted = f"{PACKAGE}[{extras}]=={version}" if extras else f"{PACKAGE}=={version}"
        shutil.rmtree(folder, ignore_errors=True)  # an earlier attempt's
        addons.report(JOB, f"Installing ResearchShelf {version}")
        try:
            uv = shutil.which("uv")
            _do("Making room for the new version",
                [uv, "venv", "--python", sys.executable, str(folder)] if uv
                else [sys.executable, "-m", "venv", str(folder)], 600)
            _do("Installing the new version",
                [uv, "pip", "install", "--python", str(python), wanted] if uv
                else [str(python), "-m", "pip", "install", "--disable-pip-version-check",
                      wanted], 3600)
            seen = self._try_out(launcher.command_for(python), folder, {})
            if seen != version:
                raise UpgradeError(f"The installed version is {seen}, not {version}.")
            self._wait_for_jobs()
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        launcher.adopt(self._data_dir, version)

    # ------------------------------------------------------------- checkout

    def _upgrade_checkout(self) -> None:
        root = launcher.ROOT
        problem = self._checkout_problem(root)
        if problem:
            raise UpgradeError(problem)
        target = _git(root, "rev-parse", "@{u}")
        source = launcher.app_dir(self._data_dir) / "source"
        static, fresh = root / "researchshelf" / "static", root / "researchshelf" / ".static-new"
        self._drop_worktree(root, source)
        addons.report(JOB, "Getting the new code")
        source.parent.mkdir(parents=True, exist_ok=True)
        try:
            _git(root, "worktree", "add", "--quiet", "--detach", str(source), target, timeout=300)
            self._build_web(root, source, static, target)
            self._install_dependencies(root, source)
            self._try_out([sys.executable, "-P", "-m", launcher.MODULE], source,
                          {"PYTHONPATH": str(source)})
            shutil.rmtree(fresh, ignore_errors=True)
            shutil.copytree(source / "researchshelf" / "static", fresh)
            self._wait_for_jobs()
            problem = self._checkout_problem(root)
            if problem:
                raise UpgradeError(problem)
            _git(root, "merge", "--ff-only", "--quiet", target, timeout=300)
            shutil.rmtree(static, ignore_errors=True)
            fresh.rename(static)
        finally:
            shutil.rmtree(fresh, ignore_errors=True)
            self._drop_worktree(root, source)

    @staticmethod
    def _drop_worktree(root: Path, source: Path) -> None:
        if source.exists():
            shutil.rmtree(source, ignore_errors=True)
        _git(root, "worktree", "prune")

    @staticmethod
    def _build_web(root: Path, source: Path, static: Path, target: str) -> None:
        """The new web app, built beside the new code; the present one when
        nothing in it changed."""
        changed = _git(root, "diff", "--name-only", "HEAD", target, "--", "web")
        if not changed and (static / "index.html").is_file():
            shutil.copytree(static, source / "researchshelf" / "static")
            return
        npm = shutil.which("npm")
        if npm is None:
            raise UpgradeError("The web app has to be built, and npm (Node.js) wasn't found.")
        addons.report(JOB, "Building the web app")
        _do("Installing the web app's packages",
            [npm, "ci", "--no-fund", "--no-audit"], 1800, source / "web")
        _do("Building the web app", [npm, "run", "build"], 1800, source / "web")

    @staticmethod
    def _install_dependencies(root: Path, source: Path) -> None:
        """Packages the new code needs and the present code doesn't."""
        extras = installed_extras()

        def needs(folder: Path) -> set[str]:
            project = tomllib.loads((folder / "pyproject.toml").read_text("utf-8"))["project"]
            optional = project.get("optional-dependencies", {})
            return {*project["dependencies"], *(n for e in extras for n in optional.get(e, []))}

        missing = sorted(needs(source) - needs(root))
        if not missing:
            return
        addons.report(JOB, "Installing new packages")
        uv = shutil.which("uv")
        _do("Installing new packages",
            [uv, "pip", "install", "--python", sys.executable, *missing] if uv
            else [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                  *missing], 3600)

    # ------------------------------------------------------------ on its own

    def tick(self) -> None:
        """What the scheduler does: look once a day, tell the admins, and
        upgrade when nobody is around if the admin asked for that."""
        with self._sessionmaker() as db:
            if not get_bool(db, "update_check_enabled"):
                return
            due = self.checked_at is None or (
                datetime.now(timezone.utc) - self.checked_at >= CHECK_EVERY
            )
            if due:
                self.check()
                if self.latest and self.method() == "release":
                    self._tell_admins(db)
            if self._should_upgrade_itself(db):
                logger.info("upgrading to ResearchShelf %s", self.latest)
                self.start(None)

    def _tell_admins(self, db) -> None:
        key = f"upgrade-{self.latest}"
        if db.scalar(select(Notification.id).where(Notification.key == key)) is not None:
            return
        admins = [u.id for u in db.scalars(select(User).where(User.is_admin)) if u.active]
        notify(db, admins, "server", f"ResearchShelf {self.latest} is available",
               f"This server runs {__version__}. You can upgrade it from Settings.",
               "/settings/overview", key=key)
        db.commit()

    def _should_upgrade_itself(self, db) -> bool:
        if not (self.latest and self.method() == "release"
                and get_bool(db, "auto_upgrade_enabled")):
            return False
        state = self.status()
        if state["unsupported"] or state["upgrading"] or state["error"] or state["failed"]:
            return False
        if state["running_jobs"]:
            return False
        used = db.scalar(select(func.max(SessionInfo.last_used_at)))
        if used is not None and used.tzinfo is None:
            used = used.replace(tzinfo=timezone.utc)
        return used is None or datetime.now(timezone.utc) - used > QUIET_FOR


def start_scheduler(upgrades: Upgrades) -> threading.Thread:
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(POLL_SECONDS if upgrades.checked_at else 60):
            try:
                upgrades.tick()
            except Exception:
                logger.exception("looking for a new version failed")

    thread = threading.Thread(target=loop, name="upgrade-check", daemon=True)
    thread.stop = stop  # type: ignore[attr-defined]
    thread.start()
    return thread
