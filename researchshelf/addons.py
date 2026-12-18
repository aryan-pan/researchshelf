"""Optional parts the server installs for itself, so an admin doesn't
need a terminal: Python packages go into a folder of their own under
``data_dir/tools`` (added to the import path, after the server's own
packages), model files beside them, each download checked against a pinned
SHA-256.

- ``kokoro``: local narration (kokoro-onnx, its model and voices, an MP3
  encoder).
- ``ocr``: reading scanned PDFs (RapidOCR with its bundled models, pdfium
  to rasterize pages).
- ``grobid``: a GROBID container, where Docker is installed.

``_pip``, ``_fetch`` and ``_docker`` are the calls that leave the process
(stubbed in tests).
"""

import hashlib
import importlib
import importlib.util
import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

_KOKORO_FILES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
GROBID_IMAGE = "lfoppiano/grobid:0.8.2"
GROBID_CONTAINER = "researchshelf-grobid"
GROBID_URL = "http://127.0.0.1:8070"


@dataclass(frozen=True)
class Addon:
    name: str
    label: str
    size: str  # what the admin is told the download weighs
    packages: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    files: tuple[tuple[str, str, str], ...] = ()  # (file name, URL, SHA-256)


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
}

# Where installs live; set when the app starts.
home: Path | None = None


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
    activate()
    folder = files_dir(name)
    return all(_importable(m) for m in addon.modules) and all(
        (folder / file_name).is_file() for file_name, _, _ in addon.files
    )


def _pip(packages: tuple[str, ...], target: Path) -> None:
    """Install packages into ``target`` with pip, or uv where there is no pip."""
    if _importable("pip"):
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
               "--target", str(target), "--upgrade", *packages]
    elif shutil.which("uv"):
        cmd = ["uv", "pip", "install", "--python", sys.executable,
               "--target", str(target), *packages]
    else:
        raise InstallError(
            "This Python has neither pip nor uv to install packages with."
        )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        logger.warning("package install failed: %s", (proc.stderr or proc.stdout)[-2000:])
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
        raise InstallError(f"Installing the packages failed: {tail[0][:300]}")


def _fetch(url: str, dest: Path) -> str:
    """Download ``url`` to ``dest``; returns the SHA-256 of what arrived."""
    digest = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=600) as resp:
        resp.raise_for_status()
        with dest.open("wb") as out:
            for block in resp.iter_bytes(1 << 20):
                digest.update(block)
                out.write(block)
    return digest.hexdigest()


def _docker(args: list[str], timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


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
        _start_grobid()
        return
    if addon.packages and not all(_importable(m) for m in addon.modules):
        target = packages_dir()
        target.mkdir(parents=True, exist_ok=True)
        try:
            _pip(addon.packages, target)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InstallError(f"Installing the packages failed: {exc}") from exc
        activate()
        importlib.invalidate_caches()
    folder = files_dir(name)
    for file_name, url, sha256 in addon.files:
        dest = folder / file_name
        if dest.is_file():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".part")
        try:
            got = _fetch(url, partial)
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
