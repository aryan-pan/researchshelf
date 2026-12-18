"""A LaTeX engine the server fetches for itself: the official tectonic
release for this computer, checked against a pinned SHA-256 and kept under
``data_dir/tools``. A tectonic already on PATH is used first.

``_download`` is the network call (stubbed in tests).
"""

import hashlib
import io
import logging
import os
import platform
import stat
import sys
import tarfile
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

VERSION = "0.16.0"
_RELEASE = "https://github.com/tectonic-typesetting/tectonic/releases/download"
# (system, machine) → (release target, SHA-256 of its .tar.gz)
_BUILDS = {
    ("darwin", "arm64"): (
        "aarch64-apple-darwin",
        "5678e29cd13eb2b6d98566ad9a428e9e3ffa7d5c68b3928e944cbd363d33ac36",
    ),
    ("darwin", "x86_64"): (
        "x86_64-apple-darwin",
        "0731bf54591dbb2dcb06eb24cc4226cf3356cc69ed3bdfafba5f7bb2af7ec126",
    ),
    ("linux", "x86_64"): (
        "x86_64-unknown-linux-musl",
        "bbb77298b9d1a2b911e725cb044c5d9249dc6743f0cd489f4d0cf348a4a18491",
    ),
    ("linux", "aarch64"): (
        "aarch64-unknown-linux-musl",
        "60f8421c1da3050cc766e25ab0701531e9583ccfa06d6a184fd4ed9021c6b427",
    ),
}
_MACHINES = {"amd64": "x86_64", "arm64": "arm64", "aarch64": "aarch64"}

# Where installs live; set when the app starts.
home: Path | None = None


class InstallError(Exception):
    """The engine could not be installed; the message says why."""


def _platform() -> tuple[str, str]:
    system = "darwin" if sys.platform == "darwin" else sys.platform
    machine = platform.machine().lower()
    machine = _MACHINES.get(machine, machine)
    if system == "linux" and machine == "arm64":
        machine = "aarch64"
    return system, machine


def available() -> bool:
    """Whether there is a build for this computer."""
    return home is not None and _platform() in _BUILDS


def binary_path() -> Path | None:
    return home / f"tectonic-{VERSION}" / "tectonic" if home is not None else None


def installed() -> str | None:
    """The fetched tectonic, if it is there."""
    path = binary_path()
    return str(path) if path is not None and os.access(path, os.X_OK) else None


def _download(url: str) -> bytes:
    resp = httpx.get(url, follow_redirects=True, timeout=300)
    resp.raise_for_status()
    return resp.content


def install() -> str:
    """Fetch, check and unpack tectonic; returns the binary's path."""
    if home is None or _platform() not in _BUILDS:
        raise InstallError("There is no ready-made tectonic for this kind of computer.")
    existing = installed()
    if existing:
        return existing
    target, sha256 = _BUILDS[_platform()]
    name = f"tectonic-{VERSION}-{target}.tar.gz"
    try:
        archive = _download(f"{_RELEASE}/tectonic%40{VERSION}/{name}")
    except Exception as exc:
        logger.info("tectonic download failed: %s", exc)
        raise InstallError("Couldn't download tectonic from github.com.") from exc
    if not archive or hashlib.sha256(archive).hexdigest() != sha256:
        raise InstallError("The downloaded file didn't match the expected checksum.")
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            member = tar.extractfile("tectonic")
            program = member.read() if member is not None else b""
    except (tarfile.TarError, KeyError) as exc:
        raise InstallError("The downloaded file couldn't be unpacked.") from exc
    path = binary_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    partial.write_bytes(program)
    partial.chmod(partial.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    partial.replace(path)
    return str(path)
