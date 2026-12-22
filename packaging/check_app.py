"""Try a packaged app the way a person would, on the system it is for:

    python packaging/check_app.py <path to the program>

Starts it, checks that everything is in it (``--smoke``), opens it twice,
quits it, starts it again at once, and switches start at login on and off.
Needs the package installed beside it; run by the Desktop workflow.
"""

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from uv import find_uv_bin

from researchshelf import addons, desktop

PORT = 8340


def step(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)
    if not ok:
        raise SystemExit(1)


def wait_for(what, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if what():
            return True
        time.sleep(0.25)
    return False


def make_js_plain_text() -> None:
    """What some programs do to a Windows computer's registry."""
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.js") as key:
        winreg.SetValueEx(key, "Content Type", 0, winreg.REG_SZ, "text/plain")


def check(program: str, folder: Path) -> None:
    env = {**os.environ, "RESEARCHSHELF_DATA_DIR": str(folder), "RESEARCHSHELF_CROSSREF": "0"}

    def run(*args: str) -> int:
        return subprocess.run([program, *args], env=env, timeout=180).returncode

    def start() -> subprocess.Popen:
        app = subprocess.Popen([program, "--no-tray", "--background"], env=env)
        step("starts", wait_for(lambda: desktop.running_version(PORT), 120))
        return app

    if os.name == "nt":
        make_js_plain_text()
    code = run("--smoke")
    step("has everything it needs", code == 0, code)

    app = start()
    second = subprocess.Popen([program, "--no-tray", "--background"], env=env)
    step("a second launch gives way", wait_for(lambda: second.poll() is not None, 60)
         and second.returncode == 0 and app.poll() is None, second.returncode)
    # A browser's open connection, which the app closes when it quits.
    link = socket.create_connection(("127.0.0.1", PORT))
    link.sendall(b"GET /api/health HTTP/1.1\r\nHost: x\r\n\r\n")
    link.recv(4096)
    step("quits when asked", run("--quit") == 0)
    step("is gone", wait_for(lambda: app.poll() is not None, 30), app.poll())
    app = start()
    step("starts again at once", app.poll() is None)
    app.kill()
    app.wait()
    step("nothing to quit after a crash", run("--quit") == 1)

    desktop.set_autostart(True)
    step("start at login on", desktop.autostart_enabled(), desktop.autostart_program())
    desktop.set_autostart(False)
    step("start at login off", desktop.autostart_program() is None)

    addons.home = folder / "Jos\u00e9 \u0141\u00f3d\u017a"
    addons.home.mkdir()
    printed = addons._checked([find_uv_bin(), "python", "dir"], 60, "Asking uv").strip()
    step("reads a path with accents", Path(printed) == addons.home / "python-runtime", ascii(printed))


def main() -> None:
    folder = Path(tempfile.mkdtemp(prefix="researchshelf-check-"))
    try:
        check(sys.argv[1], folder)
    except BaseException:
        log = folder / "desktop.log"
        if log.is_file():
            print(log.read_text(encoding="utf-8", errors="replace")[-6000:])
        raise


if __name__ == "__main__":
    main()
