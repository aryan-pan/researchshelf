"""Starts the server, in the right version.

An upgrade from the web app doesn't touch the installation it was started
from (a container image, a pipx or uv tool, a virtual environment). It puts
the new version in an environment of its own under ``data_dir/app/<version>``
and notes it in ``data_dir/app/state.json``. The ``researchshelf`` command
then hands over to that version when it is newer than its own. A version
that hasn't started successfully yet gets two tries; after that the one
before it runs again.

Kept light: it runs before every start, and imports the server only when it
is this version's turn.
"""

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import get_settings

logger = logging.getLogger("researchshelf.launcher")

MODULE = "researchshelf.launcher"
CHECK_FLAG = "--check"
# How the installation this chain of versions began with is started again.
BASE_ENV = "RESEARCHSHELF_BASE_COMMAND"
MAX_TRIES = 2
ROOT = Path(__file__).resolve().parent.parent


def parse(version: str) -> tuple[int, ...] | None:
    """A released version as numbers; None for anything else."""
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return tuple(int(part) for part in found.groups()) if found else None


def newer(version: str, than: str) -> bool:
    a, b = parse(version), parse(than)
    return a is not None and b is not None and a > b


def is_checkout() -> bool:
    """Whether this code runs from a git checkout. It then stays the code
    that runs: an upgrade updates the checkout itself."""
    return (ROOT / ".git").exists() and (ROOT / "pyproject.toml").is_file()


# ------------------------------------------------------------ installed versions


def app_dir(data_dir: Path) -> Path:
    return data_dir.resolve() / "app"


def python_of(data_dir: Path, version: str) -> Path:
    folder = app_dir(data_dir) / version
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def command_for(python: Path | str, *args: str) -> list[str]:
    # -P: the folder it is started in must not be searched for modules; in
    # the container image that folder holds the image's own version.
    return [str(python), "-P", "-m", MODULE, *args]


def read_state(data_dir: Path) -> dict:
    try:
        state = json.loads((app_dir(data_dir) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def write_state(data_dir: Path, state: dict) -> None:
    folder = app_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / "state.json.part"
    partial.write_text(json.dumps(state, indent=2), encoding="utf-8")
    partial.replace(folder / "state.json")


def adopt(data_dir: Path, version: str) -> None:
    """Run ``version`` from the next start on."""
    state = read_state(data_dir)
    write_state(data_dir, {
        "version": version,
        "previous": state.get("version") if state.get("started") else None,
        "started": False,
        "tries": 0,
    })


def give_up(data_dir: Path, reason: str) -> None:
    """Go back to the version before the adopted one, and remember why."""
    state = read_state(data_dir)
    logger.error("ResearchShelf %s didn't start (%s); going back", state.get("version"), reason)
    write_state(data_dir, {
        "version": state.get("previous"),
        "previous": None,
        "started": True,
        "tries": 0,
        "failed": {"version": state.get("version"), "reason": reason[:500]},
    })


def unproven(data_dir: Path) -> bool:
    """Whether this process is an adopted version on its first start."""
    state = read_state(data_dir)
    return state.get("version") == __version__ and not state.get("started") and _is_adopted(data_dir)


def _is_adopted(data_dir: Path) -> bool:
    return Path(sys.prefix).resolve() == app_dir(data_dir) / __version__


def confirm(data_dir: Path) -> None:
    """This version is up: keep it, and drop the ones no longer needed."""
    if not _is_adopted(data_dir):
        return
    state = read_state(data_dir)
    if state.get("version") != __version__:
        return
    if not state.get("started"):
        write_state(data_dir, {**state, "started": True, "tries": 0})
    keep = {__version__, state.get("previous")}
    for folder in app_dir(data_dir).iterdir():
        if folder.is_dir() and parse(folder.name) and folder.name not in keep:
            shutil.rmtree(folder, ignore_errors=True)


def _runs(data_dir: Path, version: str) -> bool:
    """Whether that version's environment still works. It stops working
    when the Python it was made with is replaced, as a new image does."""
    python = python_of(data_dir, version)
    if not python.is_file():
        return False
    try:
        proc = subprocess.run(
            [str(python), "-P", "-c", "import researchshelf; print(researchshelf.__version__)"],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == version


def pick(data_dir: Path) -> str | None:
    """The version to hand over to, or None to run this one."""
    if is_checkout():
        return None
    state = read_state(data_dir)
    version = state.get("version")
    if not version or not newer(version, __version__):
        return None
    if not _runs(data_dir, version):
        give_up(data_dir, "its files are missing or made for another Python")
        return pick(data_dir)
    if not state.get("started"):
        if state.get("tries", 0) >= MAX_TRIES:
            give_up(data_dir, "it stopped before it was ready")
            return pick(data_dir)
        write_state(data_dir, {**state, "tries": state.get("tries", 0) + 1})
    return version


# ------------------------------------------------------------------- processes


def _become(command: list[str]) -> None:
    """Replace this process with another program. The process number stays,
    so a container, a service manager or a terminal doesn't notice."""
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name != "nt":
        os.execv(command[0], command)
    # Windows would return to the prompt; wait for the other one instead.
    child = subprocess.Popen(command)
    while True:
        try:
            sys.exit(child.wait())
        except KeyboardInterrupt:
            continue  # it got the same Ctrl+C and is stopping


def _own_command() -> list[str]:
    return [sys.executable, *sys.orig_argv[1:]]


def start_again() -> None:
    """Start over from the installation this began with, which picks the
    version to run."""
    base = json.loads(os.environ.get(BASE_ENV) or "null") or _own_command()
    if not Path(base[0]).is_file():
        base = _own_command()
    _become(base)


class Restart:
    """Asks the running server to stop and start again."""

    def __init__(self, server) -> None:
        self._server = server
        self.requested = False

    def __call__(self) -> None:
        self.requested = True
        # A phone streaming narration would otherwise hold the restart up.
        self._server.config.timeout_graceful_shutdown = 5
        self._server.should_exit = True


def serve(settings) -> None:
    import uvicorn

    from .main import create_app

    app = create_app(settings)

    class Server(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                confirm(settings.data_dir)

    server = Server(uvicorn.Config(app, host=settings.host, port=settings.port))
    restart = app.state.upgrades.restart = Restart(server)
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    if restart.requested:
        start_again()
    if not server.started:
        sys.exit(3)


def check(root: Path) -> int:
    """Try this version out without serving: build the app on the data
    directory given in the environment (a copy), and ask it for its page.
    Prints a JSON line. Every later version must keep answering this, as it
    is how the version before it decides whether to hand over."""
    import asyncio

    import httpx

    from .main import create_app

    if not Path(__file__).resolve().is_relative_to(root.resolve()):
        print(json.dumps({"error": f"the wrong copy was loaded, from {ROOT}"}))
        return 1
    app = create_app(get_settings(), background=False)

    async def ask() -> dict:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://check"
        ) as client:
            health = (await client.get("/api/health")).json()
            accounts = await client.get("/api/auth/status")
            page = await client.get("/")
            script = re.search(r'<script type="module"[^>]*src="([^"]+)"', page.text)
            if accounts.status_code != 200:
                return {"error": "it can't read the database"}
            if not script or (await client.get(script.group(1))).status_code != 200:
                return {"error": "its web app is missing"}
            return {"version": health["version"]}

    answer = asyncio.run(ask())
    print(json.dumps(answer))
    return 1 if "error" in answer else 0


def run() -> None:
    arguments = sys.argv[1:]
    if arguments[:1] == [CHECK_FLAG]:
        sys.exit(check(Path(arguments[1])))
    settings = get_settings()
    version = pick(settings.data_dir)
    if version is not None:
        os.environ.setdefault(BASE_ENV, json.dumps(_own_command()))
        print(f"Starting ResearchShelf {version} (upgraded from {__version__})", file=sys.stderr)
        _become(command_for(python_of(settings.data_dir, version)))
    try:
        serve(settings)
    except Exception as exc:
        if not unproven(settings.data_dir):
            raise
        give_up(settings.data_dir, f"{type(exc).__name__}: {exc}")
        start_again()


if __name__ == "__main__":
    run()
