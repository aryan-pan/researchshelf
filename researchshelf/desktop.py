"""ResearchShelf as a desktop app: no terminal. It runs the server in the
background, opens the browser, and sits in the menu bar or system tray
with Open, Start at login, sharing on the local network, and Quit.

One copy runs per data folder: it holds a lock there and listens on a
private local port, so launching it again asks the running copy to open
the browser, and ``--quit`` asks it to stop. The data lives in the user's
own application-data folder unless ``RESEARCHSHELF_DATA_DIR`` says
otherwise. The tray icon needs the ``desktop`` extra (pystray, Pillow); on
a Linux desktop without a tray the same controls are in a small window
(``desktop_window``).
"""

import argparse
import asyncio
import contextlib
import hmac
import json
import logging
import logging.handlers
import os
import plistlib
import secrets
import shlex
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx

APP_NAME = "ResearchShelf"
DEFAULT_PORT = 8340
# Ports tried after the chosen one when another program holds it.
PORT_TRIES = 20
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
        # Inside an AppImage the program runs from a mount that is gone when
        # it exits; the AppImage file itself is what can be started again.
        # Both variables are inherited, so check they describe this app.
        image, mount = os.environ.get("APPIMAGE"), os.environ.get("APPDIR")
        if image and mount and Path(sys.executable).is_relative_to(mount):
            return [image]
        return [sys.executable]
    return [sys.executable, "-m", "researchshelf.desktop"]


# ------------------------------------------------------------ other programs


def child_env() -> dict[str, str]:
    """The environment for the person's own programs (their browser, file
    manager, dialogs): this one without the packaged app's library and
    data folders, which only fit the packaged app."""
    env = dict(os.environ)
    base = bundle_dir()
    if base is None:
        return env
    # Names a temporary file that lists the packaged app's image loaders.
    env.pop("GDK_PIXBUF_MODULE_FILE", None)
    for name, value in list(env.items()):
        if str(base) not in value:
            continue
        kept = [part for part in value.split(os.pathsep) if str(base) not in part]
        if kept:
            env[name] = os.pathsep.join(kept)
        else:
            del env[name]
    return env


def open_url(url: str) -> None:
    opener = shutil.which("xdg-open") if sys.platform.startswith("linux") else None
    if opener:
        subprocess.Popen([opener, url], env=child_env(), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


def _has_display() -> bool:
    if not sys.platform.startswith("linux"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def alert(message: str) -> None:
    """Tell the person something in a dialog, since a windowed app has no
    other way to. Always logged; never raises."""
    logger.warning("%s", message)
    try:
        if sys.platform == "darwin":
            subprocess.Popen([
                "osascript", "-e", "on run argv",
                "-e", "display alert (item 1 of argv) message (item 2 of argv)",
                "-e", "end run", APP_NAME, message,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif os.name == "nt":
            import ctypes

            # MB_ICONINFORMATION | MB_SETFOREGROUND
            ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x40 | 0x10000)
        elif _has_display():
            for command in (
                ["zenity", "--info", "--no-markup", f"--title={APP_NAME}", f"--text={message}"],
                ["kdialog", "--title", APP_NAME, "--msgbox", message],
                ["notify-send", APP_NAME, message],
            ):
                if shutil.which(command[0]):
                    subprocess.Popen(command, env=child_env(), start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
            # GTK may only be used from one thread.
            if threading.current_thread() is threading.main_thread():
                from . import desktop_window

                desktop_window.show_message(APP_NAME, message)
    except Exception as exc:
        logger.info("no dialog could be shown: %s", exc)


# ------------------------------------------------------------------- settings


def config_path() -> Path:
    return data_dir() / "desktop.json"


def load_config() -> dict:
    defaults = {"network": False, "port": DEFAULT_PORT}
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


def _desktop_quote(part: str) -> str:
    """One argument of a .desktop file's Exec line."""
    for char in ("\\", '"', "`", "$"):
        part = part.replace(char, "\\" + char)
    return '"' + part.replace("%", "%%") + '"'


def autostart_program() -> str | None:
    """The program the start-at-login entry runs, or None without one."""
    try:
        if sys.platform == "darwin":
            return plistlib.loads(_mac_agent().read_bytes())["ProgramArguments"][0]
        if os.name == "nt":
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY) as key:
                command = winreg.QueryValueEx(key, APP_NAME)[0]
            return command[1:].split('"')[0] if command.startswith('"') else command.split()[0]
        for line in _linux_autostart().read_text(encoding="utf-8").splitlines():
            if line.startswith("Exec="):
                return shlex.split(line.removeprefix("Exec="))[0].replace("%%", "%")
    except (OSError, ValueError, KeyError, IndexError):
        pass
    return None


def autostart_enabled() -> bool:
    """Whether the app will start at login: an entry pointing at a program
    that is no longer there doesn't count."""
    program = autostart_program()
    return program is not None and Path(program).is_file()


def autostart_problem() -> str:
    """Why this copy of the app can't be started at login, if it can't."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return ""
    path = sys.executable
    on_disk_image = False
    if path.startswith("/Volumes/"):
        with contextlib.suppress(OSError):
            on_disk_image = bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    # macOS runs a downloaded app from a temporary copy until it is moved.
    if on_disk_image or "/AppTranslocation/" in path:
        return (
            "Move ResearchShelf to your Applications folder and open it from "
            "there first. Then it can start at login."
        )
    return ""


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
        path.write_text(
            f"[Desktop Entry]\nType=Application\nName={APP_NAME}\n"
            f"Exec={' '.join(_desktop_quote(part) for part in command)}\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )


def repair_autostart() -> None:
    """Point a start-at-login entry at this copy when the one it names is
    gone: the app was moved, or a newer AppImage replaced it."""
    program = autostart_program()
    if program and not Path(program).is_file() and not autostart_problem():
        set_autostart(True)


# ------------------------------------------------------- one copy per folder


class Instance:
    """This copy's hold on the data folder. The lock belongs to the process,
    so it is released however the process ends; the state file says where to
    reach the copy that holds it, and carries the key it answers to."""

    def __init__(self, folder: Path) -> None:
        self.lock_path = folder / "desktop.lock"
        self.state_path = folder / "desktop-run.json"
        self._lock = None
        self._listener: socketserver.BaseServer | None = None

    def acquire(self) -> bool:
        """Take the folder; False when another copy has it."""
        handle = self.lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            handle.close()
            return False
        except OSError as exc:  # a file system without locks
            logger.warning("the data folder can't be locked: %s", exc)
        self._lock = handle
        return True

    def listen(self, commands: dict) -> None:
        """Answer later launches: ``commands`` maps a word to what it does."""
        key = secrets.token_hex(32)

        class Handler(socketserver.StreamRequestHandler):
            timeout = 5

            def handle(self) -> None:
                try:
                    asked = json.loads(self.rfile.readline(4096))
                    known = hmac.compare_digest(str(asked["key"]), key)
                    run = commands.get(asked["command"]) if known else None
                except (OSError, ValueError, KeyError, TypeError):
                    return
                self.wfile.write(json.dumps({"ok": run is not None}).encode() + b"\n")
                self.wfile.flush()
                if run is not None:
                    run()

        self._listener = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._listener.daemon_threads = True
        threading.Thread(target=self._listener.serve_forever, name="desktop-control",
                         daemon=True).start()
        self.state_path.unlink(missing_ok=True)
        descriptor = os.open(self.state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as out:
            json.dump({"port": self._listener.server_address[1], "key": key}, out)

    def release(self) -> None:
        if self._listener is not None:
            self._listener.shutdown()
            self._listener.server_close()
            self._listener = None
            self.state_path.unlink(missing_ok=True)
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def ask(self, command: str) -> bool:
        """Ask the copy that holds the folder to do something."""
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            with socket.create_connection(("127.0.0.1", state["port"]), timeout=5) as link:
                link.sendall(json.dumps({"key": state["key"], "command": command}).encode() + b"\n")
                answer = link.makefile("rb").readline(4096)
            return bool(json.loads(answer)["ok"])
        except (OSError, ValueError, KeyError, TypeError):
            return False


def ask_running(instance: Instance, command: str, timeout: float = 20) -> bool:
    """`Instance.ask`, waiting for a copy that is still starting."""
    deadline = time.monotonic() + timeout
    while True:
        if instance.ask(command):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def quit_running(instance: Instance, timeout: float = 40) -> bool:
    """Ask the running copy to stop and wait until it has. False when none
    was running or it didn't stop."""
    if instance.acquire():
        instance.release()
        return False
    if not ask_running(instance, "quit"):
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if instance.acquire():
            instance.release()
            return True
        time.sleep(0.2)
    return False


# --------------------------------------------------------------------- server


def running_version(port: int) -> str | None:
    """The version of a ResearchShelf answering on this port."""
    try:
        resp = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1.5)
        return resp.json().get("version") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def _answers(port: int) -> bool:
    """Whether some program already accepts connections on this port here."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
        return True
    except OSError:
        return False


def _bind(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            # Connections of the last run may still be closing; they don't
            # stand in the way. On Windows the option means something else.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


class Server:
    """The ResearchShelf server on a background thread.

    The app, with its background workers and jobs, is created once and
    lives until `stop`. Sharing on the network only replaces the listener
    in front of it."""

    def __init__(self, port: int, network: bool = False) -> None:
        self.port = port
        self.network = network
        self.error = ""
        self._uvicorn = None
        self._thread: threading.Thread | None = None
        self._settled = threading.Event()  # listening, or failed to
        self._stopping = False

    @staticmethod
    def _host(network: bool) -> str:
        return "0.0.0.0" if network else "127.0.0.1"

    def _first_socket(self) -> socket.socket:
        """Listen on the chosen port, or the next free one after it."""
        for port in range(self.port, min(self.port + PORT_TRIES, 65535) + 1):
            if _answers(port):
                continue
            try:
                sock = _bind(self._host(self.network), port)
            except OSError as exc:
                logger.info("port %s can't be used: %s", port, exc)
                continue
            self.port = port
            return sock
        raise OSError(f"no free port near {self.port}")

    async def _serve(self) -> None:
        import uvicorn

        from .config import Settings
        from .main import create_app

        sock = self._first_socket()
        settings = Settings(data_dir=data_dir(), port=self.port, host=self._host(self.network))
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            while True:
                # The access log would write sign-in tokens carried in audio
                # addresses to a file.
                self._uvicorn = uvicorn.Server(uvicorn.Config(
                    app, lifespan="off", log_config=None, access_log=False,
                    timeout_graceful_shutdown=3,
                ))
                serving = asyncio.ensure_future(self._uvicorn.serve(sockets=[sock]))
                while not self._uvicorn.started and not serving.done():
                    await asyncio.sleep(0.05)
                if self._stopping:
                    self._uvicorn.should_exit = True
                self._settled.set()
                await serving
                if self._stopping:
                    return
                try:
                    sock = _bind(self._host(self.network), self.port)
                except OSError as exc:
                    if not self.network:
                        raise
                    logger.warning("sharing on the network failed: %s", exc)
                    self.network = False
                    sock = _bind(self._host(False), self.port)

    def start(self) -> None:
        def run() -> None:
            try:
                asyncio.run(self._serve())
            except BaseException as exc:  # uvicorn exits with SystemExit
                logger.exception("the server stopped")
                self.error = str(exc) or type(exc).__name__
            finally:
                self._settled.set()

        self._thread = threading.Thread(target=run, name="researchshelf-server", daemon=True)
        self._thread.start()

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait_ready(self, timeout: float = 120) -> bool:
        """Wait until it is listening; False when it failed to start."""
        if not self._settled.wait(timeout) and not self.error:
            self.error = "it took too long to start"
        return not self.error and self.alive()

    def set_network(self, enabled: bool) -> bool:
        """Listen for other devices, or only for this computer. Returns
        whether that is now the case."""
        if self.network != enabled and self.alive():
            self._settled.clear()
            self.network = enabled
            self._uvicorn.should_exit = True
            self._settled.wait(20)
        return self.network == enabled and not self.error

    def stop(self) -> None:
        self._stopping = True
        if self._uvicorn is not None:
            self._uvicorn.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=15)


# ----------------------------------------------------------------------- tray


def _icon_image():
    from PIL import Image

    base = bundle_dir() or Path(__file__).parent
    for candidate in (base / "researchshelf" / "static" / "icon-192.png",
                      base / "static" / "icon-192.png"):
        if candidate.is_file():
            return Image.open(candidate)
    return Image.new("RGBA", (64, 64), (61, 90, 254, 255))


def tray_backend():
    """pystray, if it can show an icon with a menu on this system. Its last
    resort on Linux shows a bare icon, which leaves no way to quit."""
    try:
        import pystray
    except Exception as exc:
        logger.info("no tray available: %s", exc)
        return None
    if not pystray.Icon.HAS_MENU:
        logger.info("no tray available: %s has no menus", pystray.Icon.__module__)
        return None
    return pystray


def tray_present(wait: float = 0) -> bool:
    """Whether this desktop shows tray icons. Always so on macOS and
    Windows; on Linux it depends on the desktop, and just after login the
    tray may still be on its way (``wait`` seconds)."""
    if not sys.platform.startswith("linux"):
        return True
    from . import desktop_window

    deadline = time.monotonic() + wait
    while not desktop_window.tray_host():
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)
    return True


def run_tray(app: "App", wait: float = 0) -> bool:
    """Show the menu-bar / tray icon and block until Quit. False when this
    desktop has no tray to show one in."""
    pystray = tray_backend()
    if pystray is None or not tray_present(wait):
        return False

    menu = pystray.Menu(
        pystray.MenuItem("Open ResearchShelf", lambda icon, item: app.open(), default=True),
        pystray.MenuItem(lambda item: app.status_line(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Share on this network",
                         lambda icon, item: app.set_network(not app.config["network"]),
                         checked=lambda item: app.config["network"]),
        pystray.MenuItem(lambda item: app.share_url() or "",
                         lambda icon, item: open_url(app.share_url() or app.url()),
                         visible=lambda item: bool(app.share_url())),
        pystray.MenuItem("Start at login",
                         lambda icon, item: app.set_autostart(not autostart_enabled()),
                         checked=lambda item: autostart_enabled()),
        pystray.MenuItem("Open data folder", lambda icon, item: app.open_data_folder()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit ResearchShelf", lambda icon, item: app.quit()),
    )

    def shown(icon) -> None:
        icon.visible = True
        app.attach(icon.stop)

    try:
        pystray.Icon("researchshelf", _icon_image(), APP_NAME, menu).run(shown)
    except Exception as exc:
        if app.quitting.is_set():  # it was up, and tripped while closing
            return True
        logger.info("the tray could not start: %s", exc)
        return False
    return True


class App:
    """What the tray menu, the window and later launches can do."""

    def __init__(self) -> None:
        self.config = load_config()
        self.server = Server(self.config["port"], self.config["network"])
        self.ready = False
        self.open_requested = False
        self.show = None  # brings the window forward, where there is one
        self.quitting = threading.Event()
        self._stop_ui = None

    def url(self) -> str:
        return local_url(self.server.port)

    def share_url(self) -> str | None:
        return network_url(self.server.port) if self.config["network"] else None

    def status_line(self) -> str:
        return f"Running at {self.url().removeprefix('http://')}"

    def open(self) -> None:
        open_url(self.url())

    def launched_again(self) -> None:
        """Someone opened the app while it runs."""
        if not self.ready:
            self.open_requested = True
            return
        if self.show is not None:
            self.show()
        self.open()

    def open_data_folder(self) -> None:
        folder = str(data_dir())
        if sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        elif os.name == "nt":
            os.startfile(folder)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", folder], env=child_env(), start_new_session=True)

    def set_network(self, enabled: bool) -> None:
        """Other devices can reach the server only while this is on."""
        worked = self.server.set_network(enabled)
        self.config["network"] = self.server.network
        save_config(self.config)
        if not worked and self.server.alive():
            alert("ResearchShelf couldn't be shared on this network. Another program may "
                  f"be using port {self.server.port}.")

    def set_autostart(self, enabled: bool) -> None:
        problem = autostart_problem() if enabled else ""
        if problem:
            alert(problem)
        else:
            set_autostart(enabled)

    def attach(self, stop_ui) -> None:
        """The tray or window is up; ``stop_ui`` takes it down."""
        self._stop_ui = stop_ui
        if self.quitting.is_set():
            stop_ui()

    def quit(self) -> None:
        if self.quitting.is_set():
            return
        self.quitting.set()
        # The process must end even if the desktop doesn't let go of the icon.
        last_resort = threading.Timer(30, os._exit, args=(0,))
        last_resort.daemon = True
        last_resort.start()
        if self._stop_ui is not None:
            self._stop_ui()

    def watch_server(self) -> None:
        """Say so and quit if the server stops on its own, rather than leave
        an icon with nothing behind it."""
        def watch() -> None:
            self.server._thread.join()
            if not self.quitting.is_set():
                alert(f"ResearchShelf stopped: {self.server.error or 'unknown reason'}. "
                      f"There is more in desktop.log in {data_dir()}.")
                self.quit()

        threading.Thread(target=watch, name="desktop-watch", daemon=True).start()


# ----------------------------------------------------------------------- main


def _set_up_log(folder: Path) -> None:
    if getattr(sys, "frozen", False):
        # A windowed app has nowhere to print; keep a log beside the data.
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            handlers=[logging.handlers.RotatingFileHandler(
                folder / "desktop.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8"
            )],
        )
        for stream in ("stdout", "stderr"):
            if getattr(sys, stream) is None:
                setattr(sys, stream, open(os.devnull, "w"))  # noqa: SIM115
    else:
        logging.basicConfig(level=logging.INFO)
    # These log whole addresses, which can carry an email address or a key.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _prepare_environment() -> None:
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("RESEARCHSHELF_DATA_DIR", str(folder))
    base = bundle_dir()
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        # The packaged app points this at its own libraries before it starts.
        # They have been found by now, and other programs (LaTeX, Docker, a
        # voice model's Python) must use the system's.
        if base is not None and str(base) in os.environ.get(name, ""):
            original = os.environ.pop(f"{name}_ORIG", "")
            if original:
                os.environ[name] = original
            else:
                del os.environ[name]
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
    _set_up_log(folder)


def smoke(app: App) -> int:
    """Start, look at what a person would need to work, and stop: the check
    each packaged build has to pass."""
    import re

    from .richtext import docx_available

    app.server.start()
    ready = app.server.wait_ready()
    found = {"ready": ready, "error": app.server.error}
    if ready:
        page = httpx.get(app.url(), timeout=10)
        script = re.search(r'<script type="module"[^>]*src="([^"]+)"', page.text)
        found["version"] = running_version(app.server.port)
        found["page"] = page.status_code
        found["script"] = script and httpx.get(
            app.url() + script.group(1), timeout=10).headers["content-type"].split(";")[0]
    app.server.stop()
    found["word_export"] = docx_available()
    found["tray_menu"] = tray_backend() is not None
    ok = ready and found["page"] == 200 and found["script"] == "text/javascript"
    if getattr(sys, "frozen", False):
        found["installer"] = bundled_tool("uv") is not None
        ok = ok and found["installer"] and found["word_export"] and found["tray_menu"]
    logger.info("smoke check: %s", found)
    print(json.dumps(found))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="researchshelf-desktop", description=__doc__)
    parser.add_argument("--background", action="store_true",
                        help="start without opening the browser (used at login)")
    parser.add_argument("--no-tray", action="store_true", help="run without a tray icon")
    parser.add_argument("--quit", action="store_true", help="stop the app running in the background")
    parser.add_argument("--smoke", action="store_true",
                        help="start, check that everything is there, and exit (for build checks)")
    args = parser.parse_args(argv)
    _prepare_environment()

    instance = Instance(data_dir())
    if args.quit:
        return 0 if quit_running(instance) else 1
    if not instance.acquire():
        if args.smoke:
            logger.error("another copy is using this data folder")
            return 1
        if args.background or ask_running(instance, "open"):
            return 0
        alert("ResearchShelf is already running but isn't answering. Quit it, or restart "
              "the computer, and open it again.")
        return 1
    try:
        app = App()
        if args.smoke:
            return smoke(app)
        return _run_app(app, instance, args)
    finally:
        instance.release()


def _run_app(app: App, instance: Instance, args: argparse.Namespace) -> int:
    instance.listen({"open": app.launched_again, "quit": app.quit})
    wanted = app.server.port
    app.server.start()
    if not app.server.wait_ready():
        alert(f"ResearchShelf couldn't start: {app.server.error}. There is more in "
              f"desktop.log in {data_dir()}.")
        app.server.stop()
        return 1
    try:
        if app.quitting.is_set():
            return 0
        app.config["network"] = app.server.network
        app.watch_server()
        repair_autostart()
        app.ready = True
        if not args.background or app.open_requested:
            app.open()
        if app.server.port != wanted:
            logger.info("port %s is taken; using %s", wanted, app.server.port)
            if not args.background and running_version(wanted):
                threading.Thread(target=alert, daemon=True, args=(
                    f"Another ResearchShelf server is already running at localhost:{wanted}, "
                    "with its own library. This app keeps a separate library and is running "
                    f"at localhost:{app.server.port}.",
                )).start()
        if args.no_tray or not (run_tray(app, wait=20 if args.background else 0)
                                or run_window(app, minimized=args.background)):
            logger.info("running without an icon; stop it with --quit")
            with contextlib.suppress(KeyboardInterrupt):
                while not app.quitting.wait(1):
                    pass
    finally:
        app.quitting.set()
        app.server.stop()
    return 0


def run_window(app: App, minimized: bool = False) -> bool:
    """The controls in a small window, for a Linux desktop without a tray.
    Blocks until Quit; False when no window can be shown."""
    if not sys.platform.startswith("linux") or not _has_display():
        return False
    from . import desktop_window

    try:
        return desktop_window.run(app, minimized)
    except Exception as exc:
        logger.info("no window could be shown: %s", exc)
        return False


def run() -> None:
    sys.exit(main())


if __name__ == "__main__":
    run()
