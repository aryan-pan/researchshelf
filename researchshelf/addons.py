"""Optional parts the server installs for itself, so an admin doesn't
need a terminal: Python packages go into a folder of their own under
``data_dir/tools`` (added to the import path, after the server's own
packages), model files beside them, each download checked against a pinned
SHA-256.

- ``kokoro``: local narration (kokoro-onnx, its model and voices, an MP3
  encoder; the CUDA build of onnxruntime where there is an NVIDIA GPU).
- ``ocr``: reading scanned PDFs (RapidOCR with its bundled models, pdfium
  to rasterize pages).
- ``grobid``: a GROBID container, where Docker is installed.
- ``chatterbox``: the Chatterbox voice models, in a Python environment of
  their own (PyTorch), run through ``runners/chatterbox_runner.py``. Their
  weights come from huggingface.co and are kept under the addon's folder.

``_pip``, ``_fetch``, ``_docker``, ``_make_venv`` and ``_run`` are the calls
that leave the process (stubbed in tests).
"""

import hashlib
import importlib
import importlib.util
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

_KOKORO_FILES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
GROBID_IMAGE = "lfoppiano/grobid:0.8.2"
GROBID_CONTAINER = "researchshelf-grobid"
GROBID_URL = "http://127.0.0.1:8070"
# onnxruntime with CUDA, and the NVIDIA libraries it needs as packages.
GPU_RUNTIME = ("onnxruntime-gpu[cuda,cudnn]",)


@dataclass(frozen=True)
class Addon:
    name: str
    label: str
    size: str  # what the admin is told the download weighs
    packages: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    files: tuple[tuple[str, str, str], ...] = ()  # (file name, URL, SHA-256)
    # Packages for an environment of the addon's own, run as a separate
    # program: for models whose dependencies clash with everything else.
    venv_packages: tuple[str, ...] = ()


ADDONS = {
    "kokoro": Addon(
        "kokoro", "Kokoro narration", "about 500 MB",
        packages=("kokoro-onnx==0.6.1", "lameenc==1.9.0"),
        modules=("kokoro_onnx",),
        files=(
            ("kokoro-v1.0.onnx", f"{_KOKORO_FILES}/kokoro-v1.0.onnx",
             "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
            ("voices-v1.0.bin", f"{_KOKORO_FILES}/voices-v1.0.bin",
             "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
        ),
    ),
    "ocr": Addon(
        "ocr", "OCR for scanned PDFs", "about 250 MB",
        packages=("rapidocr==3.10.1", "pypdfium2==5.15.2", "onnxruntime>=1.20"),
        modules=("rapidocr", "pypdfium2", "onnxruntime"),
    ),
    "grobid": Addon("grobid", "GROBID", "a container image of a few GB"),
    "chatterbox": Addon(
        "chatterbox", "Chatterbox voices", "up to about 9 GB",
        venv_packages=("chatterbox-tts==0.1.7",),
    ),
}

# Where installs live; set when the app starts.
home: Path | None = None


# What is being installed right now, and how the last attempt ended:
# name → {"job_id", "running", "step", "percent", "error"}.
_installs: dict[str, dict] = {}
_installs_lock = threading.Lock()


def claim(name: str, start) -> tuple[str, bool]:
    """Start an install unless one for ``name`` is already running.
    ``start()`` launches the job and returns its id. Returns (job id,
    whether this call started it)."""
    with _installs_lock:
        current = _installs.get(name)
        if current and current["running"]:
            return current["job_id"], False
        _installs[name] = {"job_id": "", "running": True, "step": "Starting",
                           "percent": None, "error": ""}
        try:
            _installs[name]["job_id"] = start()
        except Exception:
            del _installs[name]
            raise
        return _installs[name]["job_id"], True


def report(name: str, step: str, percent: int | None = None) -> None:
    """Say what a running install is doing, for whoever is watching."""
    with _installs_lock:
        if name in _installs:
            _installs[name].update(step=step, percent=percent)


def finish(name: str, error: str = "") -> None:
    with _installs_lock:
        if name in _installs:
            _installs[name].update(running=False, error=error, step="", percent=None)


def install_state(name: str) -> dict:
    with _installs_lock:
        state = dict(_installs.get(name) or {})
    return {
        "installing": bool(state.get("running")),
        "job_id": state.get("job_id") or None,
        "step": state.get("step") or "",
        "percent": state.get("percent"),
        "error": state.get("error") or "",
    }


class InstallError(Exception):
    """The addon could not be installed; the message says why."""


def packages_dir() -> Path | None:
    """Packages are built for one Python version, so each gets its own folder."""
    if home is None:
        return None
    return home / f"python-{sys.version_info.major}.{sys.version_info.minor}"


def files_dir(name: str) -> Path | None:
    return home / name if home is not None else None


def activate() -> None:
    """Make installed packages importable. The server's own come first."""
    path = packages_dir()
    if path is not None and path.is_dir() and str(path) not in sys.path:
        sys.path.append(str(path))
        importlib.invalidate_caches()


def _importable(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def nvidia_gpu() -> bool:
    return shutil.which("nvidia-smi") is not None


def gpu() -> str | None:
    """The graphics hardware voice models can use here: ``nvidia``,
    ``apple`` (Apple silicon) or None."""
    if nvidia_gpu():
        return "nvidia"
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "apple"
    return None


def venv_python(name: str) -> Path | None:
    if home is None:
        return None
    bin_dir = "Scripts" if os.name == "nt" else "bin"
    return home / name / "venv" / bin_dir / ("python.exe" if os.name == "nt" else "python")


def docker_available() -> bool:
    return shutil.which("docker") is not None


def installable(name: str) -> bool:
    """Whether the server could install this here."""
    if home is None or name not in ADDONS:
        return False
    return docker_available() if name == "grobid" else True


def installed(name: str) -> bool:
    addon = ADDONS.get(name)
    if addon is None or home is None or name == "grobid":
        return False
    if addon.venv_packages:
        return (home / name / "ready").is_file() and venv_python(name).is_file()
    activate()
    folder = files_dir(name)
    return all(_importable(m) for m in addon.modules) and all(
        (folder / file_name).is_file() for file_name, _, _ in addon.files
    )


def frozen() -> bool:
    """Whether this is the packaged desktop app, which has no Python of its
    own to install packages with."""
    return bool(getattr(sys, "frozen", False))


def uv_command() -> str | None:
    """The uv program: the one shipped inside the desktop app, or on PATH."""
    bundled = os.environ.get("RESEARCHSHELF_UV")
    if bundled and Path(bundled).is_file():
        return bundled
    return shutil.which("uv")


def _uv_env() -> dict[str, str]:
    """uv keeps what it downloads under the data directory."""
    env = dict(os.environ)
    if home is not None:
        env.setdefault("UV_PYTHON_INSTALL_DIR", str(home / "python-runtime"))
        env.setdefault("UV_CACHE_DIR", str(home / "uv-cache"))
    return env


def _checked(cmd: list[str], timeout: float, what: str) -> str:
    # uv writes UTF-8 whatever the system's own encoding is, and the paths in
    # it can hold any letter (a Windows user name, say).
    proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=_uv_env())
    if proc.returncode != 0:
        logger.warning("%s failed: %s", what, (proc.stderr or proc.stdout)[-2000:])
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
        raise InstallError(f"{what} failed: {tail[0][:300]}")
    return proc.stdout


def install_python() -> str:
    """The Python that packages are installed for. The desktop app fetches
    one of its own version through uv; otherwise it is this interpreter."""
    if not frozen():
        return sys.executable
    uv = uv_command()
    if uv is None:
        raise InstallError("The app's package installer is missing. Reinstall ResearchShelf.")
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    _checked([uv, "python", "install", version], 1800, "Downloading Python")
    found = _checked([uv, "python", "find", "--managed-python", version], 120,
                     "Finding Python").strip()
    return found.splitlines()[-1]


def _pip(packages: tuple[str, ...], target: Path) -> None:
    """Install packages into ``target`` with pip, or uv where there is no pip."""
    uv = uv_command()
    if not frozen() and _importable("pip"):
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
               "--target", str(target), "--upgrade", *packages]
    elif uv:
        cmd = [uv, "pip", "install", "--python", install_python(),
               "--target", str(target), *packages]
    else:
        raise InstallError(
            "This Python has neither pip nor uv to install packages with."
        )
    _checked(cmd, 1800, "Installing the packages")


def _fetch(url: str, dest: Path, progress=None) -> str:
    """Download ``url`` to ``dest``; returns the SHA-256 of what arrived.
    ``progress(percent)`` is called as it goes, where the size is known."""
    digest = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=600) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length") or 0)
        received, shown = 0, -1
        with dest.open("wb") as out:
            for block in resp.iter_bytes(1 << 20):
                digest.update(block)
                out.write(block)
                received += len(block)
                percent = received * 100 // total if total else None
                if progress and percent is not None and percent != shown:
                    shown = percent
                    progress(percent)
    return digest.hexdigest()


def _docker(args: list[str], timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def _make_venv(path: Path) -> None:
    uv = uv_command()
    if uv:
        cmd = [uv, "venv", "--python", install_python(), str(path)]
    else:
        cmd = [sys.executable, "-m", "venv", str(path)]
    _checked(cmd, 600, "Creating the model's environment")


def _pip_venv(python: Path, packages: tuple[str, ...]) -> None:
    uv = uv_command()
    if uv:
        cmd = [uv, "pip", "install", "--python", str(python), *packages]
    else:
        cmd = [str(python), "-m", "pip", "install", "--disable-pip-version-check", *packages]
    _checked(cmd, 3600, "Installing the packages")


def _run(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def run_model(name: str, args: list[str], timeout: float = 6 * 3600) -> dict:
    """Run the addon's program in its own environment; its answer as a
    dict (``{"error": ...}`` when it failed)."""
    python = venv_python(name)
    runner = Path(__file__).parent / "runners" / f"{name}_runner.py"
    env = {**os.environ, "HF_HOME": str(home / name / "models"), "PYTHONUNBUFFERED": "1"}
    try:
        proc = _run([str(python), str(runner), *args], env, timeout)
    except subprocess.TimeoutExpired:
        return {"error": "The model took too long and was stopped."}
    except OSError as exc:
        return {"error": f"The model couldn't be started: {exc}"}
    for line in reversed((proc.stdout or "").strip().splitlines()):
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if isinstance(answer, dict):
            return answer
    tail = (proc.stderr or "").strip().splitlines()[-1:] or ["no output"]
    return {"error": f"The model stopped without an answer: {tail[0][:300]}"}


def _install_venv(addon: Addon) -> None:
    folder = home / addon.name
    python = venv_python(addon.name)
    try:
        if not python.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            _make_venv(folder / "venv")
        report(addon.name, "Installing packages (several GB)")
        _pip_venv(python, addon.venv_packages)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"Installing the packages failed: {exc}") from exc
    report(addon.name, "Downloading the voice model")
    answer = run_model(addon.name, ["prepare", addon.name], timeout=3600)
    if "error" in answer:
        raise InstallError(f"The model's files couldn't be downloaded: {answer['error']}")
    (folder / "ready").write_text("ok", encoding="utf-8")


def _start_grobid() -> None:
    if not docker_available():
        raise InstallError("GROBID runs in Docker, which isn't installed on this server.")
    try:
        if _docker(["start", GROBID_CONTAINER], timeout=120).returncode == 0:
            return
        proc = _docker([
            "run", "-d", "--name", GROBID_CONTAINER, "--restart", "unless-stopped",
            "-p", "127.0.0.1:8070:8070", GROBID_IMAGE,
        ])
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"Docker didn't answer: {exc}") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
        raise InstallError(f"Docker couldn't start GROBID: {tail[0][:300]}")


def install(name: str) -> None:
    """Install one addon. Raises InstallError with a message for the admin."""
    addon = ADDONS.get(name)
    if addon is None or home is None:
        raise InstallError("Unknown addon.")
    if name == "grobid":
        report(name, "Downloading and starting the container")
        _start_grobid()
        return
    if addon.venv_packages:
        _install_venv(addon)
        return
    if addon.packages and not all(_importable(m) for m in addon.modules):
        target = packages_dir()
        target.mkdir(parents=True, exist_ok=True)
        report(name, "Installing packages")
        try:
            _pip(addon.packages, target)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InstallError(f"Installing the packages failed: {exc}") from exc
        activate()
        importlib.invalidate_caches()
        if name == "kokoro" and nvidia_gpu():
            # The GPU build replaces the processor-only one; without working
            # NVIDIA libraries it still runs on the processor.
            try:
                _pip(GPU_RUNTIME, target)
            except (InstallError, OSError, subprocess.TimeoutExpired) as exc:
                logger.warning("GPU runtime for Kokoro not installed: %s", exc)
    folder = files_dir(name)
    for file_name, url, sha256 in addon.files:
        dest = folder / file_name
        if dest.is_file():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".part")
        report(name, f"Downloading {file_name}", 0)
        try:
            got = _fetch(url, partial,
                         lambda percent, label=file_name: report(
                             name, f"Downloading {label}", percent))
        except Exception as exc:
            partial.unlink(missing_ok=True)
            logger.info("download of %s failed: %s", file_name, exc)
            raise InstallError(f"Couldn't download {file_name}.") from exc
        if got != sha256:
            partial.unlink(missing_ok=True)
            raise InstallError(f"{file_name} didn't match the expected checksum.")
        partial.replace(dest)
    if not installed(name):
        raise InstallError("The install finished but the packages can't be loaded.")
