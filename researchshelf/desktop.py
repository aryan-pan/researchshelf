"""ResearchShelf as a desktop app: no terminal. It runs the server in the
background, opens the browser, and sits in the menu bar or system tray
with Open, Start at login, sharing on the local network, and Quit.

Launching it again while it runs just opens the browser. Its data lives in
the user's own application-data folder unless ``RESEARCHSHELF_DATA_DIR``
says otherwise. The tray icon needs the ``desktop`` extra (pystray, Pillow);
without a tray (some Linux desktops) the server still runs and
``--quit`` stops it.
"""

import argparse
import contextlib
import json
import logging
import os
import plistlib
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx

APP_NAME = "ResearchShelf"
logger = logging.getLogger("researchshelf.desktop")


# ------------------------------------------------------------ where things live


def data_dir() -> Path:
    """The folder the app keeps its library database and files in."""
    if os.environ.get("RESEARCHSHELF_DATA_DIR"):
        return Path(os.environ["RESEARCHSHELF_DATA_DIR"])
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "researchshelf"


def bundle_dir() -> Path | None:
    """Where the packaged app unpacked its files, if this is one."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else None


def bundled_tool(name: str) -> Path | None:
    base = bundle_dir()
    if base is None:
        return None
    path = base / "bin" / (f"{name}.exe" if os.name == "nt" else name)
    return path if path.is_file() else None


def launch_command() -> list[str]:
    """How to start this app again (for start at login)."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "researchshelf.desktop"]


# ------------------------------------------------------------------- settings


def config_path() -> Path:
    return data_dir() / "desktop.json"


def load_config() -> dict:
    defaults = {"network": False, "port": 8340}
    try:
        stored = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    return {**defaults, **{k: stored[k] for k in defaults if k in stored}}


def save_config(config: dict) -> None:
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(config, indent=2), encoding="utf-8")


def local_url(port: int) -> str:
    return f"http://localhost:{port}"


def network_url(port: int) -> str | None:
    """The address other devices on the same network would open."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 80))  # no packet is sent
            address = probe.getsockname()[0]
    except OSError:
        return None
    return None if address.startswith("127.") else f"http://{address}:{port}"


# ------------------------------------------------------------- start at login


def _mac_agent() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "app.researchshelf.desktop.plist"


def _linux_autostart() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / "researchshelf.desktop"


_WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled() -> bool:
    if sys.platform == "darwin":
        return _mac_agent().is_file()
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_NAME)
            return True
        except OSError:
            return False
    return _linux_autostart().is_file()


def set_autostart(enabled: bool) -> None:
    """Start the app when the user signs in to the computer, or stop doing so."""
    command = [*launch_command(), "--background"]
    if sys.platform == "darwin":
        path = _mac_agent()
        if not enabled:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps({
            "Label": "app.researchshelf.desktop",
            "ProgramArguments": command,
            "RunAtLoad": True,
        }))
    elif os.name == "nt":
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
            else:
                with contextlib.suppress(OSError):
                    winreg.DeleteValue(key, APP_NAME)
    else:
        path = _linux_autostart()
        if not enabled:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        quoted = " ".join(f'"{part}"' for part in command)
        path.write_text(
            f"[Desktop Entry]\nType=Application\nName={APP_NAME}\nExec={quoted}\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )


# --------------------------------------------------------------------- server


def running_version(port: int) -> str | None:
    """The version of a ResearchShelf already answering on this port."""
    try:
        resp = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1.5)
        return resp.json().get("version") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


class Server:
    """The ResearchShelf server on a background thread."""

    def __init__(self, port: int, network: bool) -> None:
        self.port = port
        self.network = network
        self._server = None
        self._thread: threading.Thread | None = None
        self.error = ""

    def start(self) -> None:
        import uvicorn

        from .config import Settings, get_settings
        from .main import create_app

        host = "0.0.0.0" if self.network else "127.0.0.1"
        # Anything that reads the settings from the environment agrees.
        os.environ["RESEARCHSHELF_HOST"] = host
        os.environ["RESEARCHSHELF_PORT"] = str(self.port)
        get_settings.cache_clear()
        settings = Settings(data_dir=data_dir(), port=self.port, host=host)
        config = uvicorn.Config(create_app(settings), host=settings.host, port=self.port,
                                log_config=None)
        self._server = uvicorn.Server(config)

        def serve() -> None:
            try:
                self._server.run()
            except Exception as exc:  # the tray must outlive a failed start
                logger.exception("the server stopped")
                self.error = str(exc)

        self._thread = threading.Thread(target=serve, name="researchshelf-server", daemon=True)
        self._thread.start()

    def wait_ready(self, timeout: float = 60) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if running_version(self.port):
                return True
            if self._thread is not None and not self._thread.is_alive():
                return False
            time.sleep(0.2)
        return False

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=15)


def pid_path() -> Path:
    return data_dir() / "desktop.pid"


def stop_running() -> bool:
    """Stop the app that is running in the background; whether one was."""
    try:
        pid = int(pid_path().read_text().strip())
    except (OSError, ValueError):
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, 15)
    except OSError:
        return False
    return True


# ----------------------------------------------------------------------- tray


def _icon_image():
    from PIL import Image

    base = bundle_dir() or Path(__file__).parent
    for candidate in (base / "researchshelf" / "static" / "icon-192.png",
                      base / "static" / "icon-192.png"):
        if candidate.is_file():
            return Image.open(candidate)
    return Image.new("RGBA", (64, 64), (61, 90, 254, 255))


def run_tray(app: "App") -> bool:
    """Show the menu-bar / tray icon and block until Quit. False when this
    desktop has no tray to show one in."""
    try:
        import pystray
    except Exception as exc:
        logger.info("no tray available: %s", exc)
        return False

    def toggle_network(icon, item) -> None:
        app.set_network(not app.config["network"])
        icon.update_menu()

    def toggle_autostart(icon, item) -> None:
        set_autostart(not autostart_enabled())
        icon.update_menu()

    def open_shared(icon, item) -> None:
        webbrowser.open(app.share_url() or app.url())

    menu = pystray.Menu(
        pystray.MenuItem("Open ResearchShelf", lambda icon, item: app.open(), default=True),
        pystray.MenuItem(lambda item: app.status_line(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Share on this network", toggle_network,
                         checked=lambda item: app.config["network"]),
        pystray.MenuItem(lambda item: app.share_url() or "", open_shared,
                         visible=lambda item: bool(app.share_url())),
        pystray.MenuItem("Start at login", toggle_autostart,
                         checked=lambda item: autostart_enabled()),
        pystray.MenuItem("Open data folder", lambda icon, item: app.open_data_folder()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit ResearchShelf", lambda icon, item: icon.stop()),
    )
    try:
        icon = pystray.Icon("researchshelf", _icon_image(), APP_NAME, menu)
        icon.run()
    except Exception as exc:
        logger.info("the tray could not start: %s", exc)
        return False
    return True


class App:
    def __init__(self) -> None:
        self.config = load_config()
        self.server = Server(self.config["port"], self.config["network"])

    def url(self) -> str:
        return local_url(self.config["port"])

    def share_url(self) -> str | None:
        return network_url(self.config["port"]) if self.config["network"] else None

    def status_line(self) -> str:
        if self.server.error:
            return "Couldn't start. See the log in the data folder."
        return f"Running at {self.url().removeprefix('http://')}"

    def open(self) -> None:
        webbrowser.open(self.url())

    def open_data_folder(self) -> None:
        folder = str(data_dir())
        if sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        elif os.name == "nt":
            os.startfile(folder)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", folder])

    def set_network(self, enabled: bool) -> None:
        """Other devices can reach the server only while this is on."""
        self.config["network"] = enabled
        save_config(self.config)
        self.server.stop()
        self.server = Server(self.config["port"], enabled)
        self.server.start()
        self.server.wait_ready()


# ----------------------------------------------------------------------- main


def _prepare_environment() -> None:
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("RESEARCHSHELF_DATA_DIR", str(folder))
    # An app opened from the Dock or a launcher gets a bare PATH; add where
    # people's own tools (a LaTeX engine, Docker) are usually installed.
    extra = {
        "darwin": ["/opt/homebrew/bin", "/usr/local/bin", "/Library/TeX/texbin"],
        "linux": [str(Path.home() / ".local" / "bin"), "/usr/local/bin"],
    }.get(sys.platform, [])
    known = os.environ.get("PATH", "").split(os.pathsep)
    missing = [p for p in extra if p not in known and Path(p).is_dir()]
    if missing:
        os.environ["PATH"] = os.pathsep.join([*known, *missing])
    uv = bundled_tool("uv")
    if uv is not None:
        os.environ.setdefault("RESEARCHSHELF_UV", str(uv))
    if getattr(sys, "frozen", False):
        # A windowed app has nowhere to print; keep a log beside the data.
        logging.basicConfig(filename=folder / "desktop.log", level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        for stream in ("stdout", "stderr"):
            if getattr(sys, stream) is None:
                setattr(sys, stream, open(os.devnull, "w"))  # noqa: SIM115
    else:
        logging.basicConfig(level=logging.INFO)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="researchshelf-desktop", description=__doc__)
    parser.add_argument("--background", action="store_true",
                        help="start without opening the browser (used at login)")
    parser.add_argument("--no-tray", action="store_true", help="run without a tray icon")
    parser.add_argument("--quit", action="store_true", help="stop the app running in the background")
    parser.add_argument("--smoke", action="store_true",
                        help="start, check the server answers, and exit (for build checks)")
    args = parser.parse_args(argv)
    _prepare_environment()

    if args.quit:
        return 0 if stop_running() else 1

    app = App()
    port = app.config["port"]
    if running_version(port):
        # Already running: a second launch only brings the browser forward.
        if not args.background and not args.smoke:
            app.open()
        return 0
    if not port_free(port):
        logger.error("port %s is in use by another program", port)
        return 2

    app.server.start()
    ready = app.server.wait_ready()
    if args.smoke:
        version = running_version(port)
        page = httpx.get(local_url(port), timeout=5).status_code if ready else 0
        app.server.stop()
        print(json.dumps({"ready": ready, "version": version, "page": page}))
        return 0 if ready and page == 200 else 1
    if not ready:
        logger.error("the server did not start: %s", app.server.error)

    pid_path().write_text(str(os.getpid()), encoding="utf-8")
    try:
        if ready and not args.background:
            app.open()
        if args.no_tray or not run_tray(app):
            # No tray on this desktop: keep serving until told to quit.
            try:
                while app.server._thread is not None and app.server._thread.is_alive():
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
    finally:
        app.server.stop()
        pid_path().unlink(missing_ok=True)
    return 0


def run() -> None:
    sys.exit(main())


if __name__ == "__main__":
    run()
