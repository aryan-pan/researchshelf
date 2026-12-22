import json
import logging
import os
import plistlib
import socket
import subprocess
import threading
import types
from pathlib import Path

import pytest

from researchshelf import addons, desktop


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(desktop.Path, "home", lambda: tmp_path)
    for name in ("RESEARCHSHELF_DATA_DIR", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_data_lives_in_the_users_application_folder(home: Path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    assert desktop.data_dir() == home / "Library" / "Application Support" / "ResearchShelf"
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.os, "name", "posix")
    assert desktop.data_dir() == home / ".local" / "share" / "researchshelf"
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "elsewhere"))
    assert desktop.data_dir() == home / "elsewhere"


def test_settings_are_kept_and_unknown_ones_ignored(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    assert desktop.load_config() == {"network": False, "port": 8340}
    desktop.save_config({"network": True, "port": 9000})
    desktop.config_path().write_text('{"network": true, "port": 9000, "other": 1}')
    assert desktop.load_config() == {"network": True, "port": 9000}
    desktop.config_path().write_text("not json")
    assert desktop.load_config() == {"network": False, "port": 8340}


def test_start_at_login_on_a_mac(home: Path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    assert desktop.autostart_enabled() is False
    desktop.set_autostart(True)
    agent = plistlib.loads(desktop._mac_agent().read_bytes())
    assert agent["RunAtLoad"] is True and agent["ProgramArguments"][-1] == "--background"
    assert desktop.autostart_enabled() is True
    desktop.set_autostart(False)
    assert desktop.autostart_enabled() is False


def test_start_at_login_on_linux(home: Path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.os, "name", "posix")
    desktop.set_autostart(True)
    entry = (home / ".config" / "autostart" / "researchshelf.desktop").read_text()
    assert "Type=Application" in entry and '--background"' in entry
    desktop.set_autostart(False)
    assert desktop.autostart_enabled() is False


def test_start_at_login_names_the_appimage_not_its_mount(home: Path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.os, "name", "posix")
    mount = home / ".mount_Resear"
    image = home / 'My "apps" 100%' / "ResearchShelf.AppImage"
    image.parent.mkdir()
    image.write_text("")
    monkeypatch.setattr(desktop.sys, "frozen", True, raising=False)
    monkeypatch.setattr(desktop.sys, "executable", str(mount / "usr" / "lib" / "ResearchShelf"))
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("APPDIR", str(mount))
    desktop.set_autostart(True)
    assert desktop.autostart_program() == str(image)
    assert desktop.autostart_enabled() is True

    # A newer AppImage replaced it: the stale entry is off, then repaired.
    newer = image.with_name("ResearchShelf-2.AppImage")
    image.rename(newer)
    assert desktop.autostart_enabled() is False
    monkeypatch.setenv("APPIMAGE", str(newer))
    desktop.repair_autostart()
    assert desktop.autostart_program() == str(newer)

    # Another program's AppImage started this one: its file isn't ours.
    monkeypatch.setenv("APPDIR", str(home / ".mount_Other"))
    assert desktop.launch_command() == [desktop.sys.executable]


def test_a_mac_app_run_from_a_temporary_copy_is_not_started_at_login(home: Path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop.sys, "frozen", True, raising=False)
    monkeypatch.setattr(desktop.sys, "executable",
                        "/private/var/folders/x/AppTranslocation/1/d/ResearchShelf.app/x")
    said = []
    monkeypatch.setattr(desktop, "alert", said.append)
    desktop.App().set_autostart(True)
    assert "Applications" in said[0] and desktop.autostart_program() is None


def test_other_programs_get_the_systems_libraries(home: Path, monkeypatch):
    bundle = home / "_internal"
    monkeypatch.setattr(desktop, "bundle_dir", lambda: bundle)
    monkeypatch.setattr(desktop, "_set_up_log", lambda folder: None)
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    monkeypatch.setenv("LD_LIBRARY_PATH", str(bundle))
    monkeypatch.setenv("PATH", desktop.os.environ["PATH"])
    monkeypatch.setenv("XDG_DATA_DIRS", f"{bundle}/share:/usr/share")
    monkeypatch.setenv("GTK_PATH", f"{bundle}/lib/gtk")
    monkeypatch.setenv("GDK_PIXBUF_MODULE_FILE", "/tmp/loaders")
    desktop._prepare_environment()
    assert "LD_LIBRARY_PATH" not in desktop.os.environ
    env = desktop.child_env()
    assert env["XDG_DATA_DIRS"] == "/usr/share" and "GTK_PATH" not in env
    assert "GDK_PIXBUF_MODULE_FILE" not in env

    monkeypatch.setenv("LD_LIBRARY_PATH", str(bundle))
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/mine")
    desktop._prepare_environment()
    assert desktop.os.environ["LD_LIBRARY_PATH"] == "/opt/mine"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def server(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    (home / "data").mkdir()
    made = desktop.Server(_free_port())
    yield made
    made.stop()


def _health(port: int) -> dict:
    # The suite refuses httpx's own transports, so ask the server directly.
    with socket.create_connection(("127.0.0.1", port), timeout=5) as link:
        link.sendall(b"GET /api/health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        return json.loads(link.makefile("rb").read().split(b"\r\n\r\n")[1])


def test_sharing_replaces_the_listener_and_nothing_else(server):
    server.start()
    assert server.wait_ready(), server.error
    port = server.port
    workers = sorted(t.name for t in threading.enumerate() if "AnyIO" not in t.name)
    for shared in (True, False, True):
        assert server.set_network(shared) is True
        assert server.port == port and _health(port)["status"] == "ok"
    after = sorted(t.name for t in threading.enumerate() if "AnyIO" not in t.name)
    assert after == workers


def test_a_taken_port_moves_the_app_to_the_next(server):
    with socket.socket() as other:
        other.bind(("127.0.0.1", server.port))
        other.listen()
        taken = server.port
        server.start()
        assert server.wait_ready(), server.error
        assert server.port > taken and _health(server.port)["status"] == "ok"


def test_the_port_can_be_used_again_right_after_quitting(server):
    server.start()
    assert server.wait_ready(), server.error
    link = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    link.sendall(b"GET /api/health HTTP/1.1\r\nHost: x\r\n\r\n")
    link.recv(4096)
    port = server.port
    server.stop()  # the server closes first, which leaves the port waiting
    link.close()
    again = desktop.Server(port)
    again.start()
    try:
        assert again.wait_ready() and again.port == port
    finally:
        again.stop()


@pytest.mark.parametrize("failure", [SystemExit(3), RuntimeError("broken database")])
def test_a_failed_start_is_known_as_one(server, monkeypatch, failure):
    def fail(settings):
        raise failure

    monkeypatch.setattr("researchshelf.main.create_app", fail)
    server.start()
    assert server.wait_ready() is False and server.error


def test_one_copy_per_folder_and_quit_reaches_only_it(tmp_path: Path):
    first, second = desktop.Instance(tmp_path), desktop.Instance(tmp_path)
    assert desktop.quit_running(second) is False
    # Left by a copy that crashed: a stale address must not matter.
    first.state_path.write_text(json.dumps({"port": 1, "key": "old"}))
    assert desktop.quit_running(second) is False

    assert first.acquire() is True
    assert second.acquire() is False
    opened = threading.Event()
    first.listen({"open": opened.set, "quit": first.release})
    assert second.ask("open") is True and opened.wait(5)
    assert second.ask("format the disk") is False
    if os.name != "nt":
        assert first.state_path.stat().st_mode & 0o077 == 0
    state = json.loads(first.state_path.read_text())
    first.state_path.write_text(json.dumps({**state, "key": "wrong"}))
    assert second.ask("quit") is False
    first.state_path.write_text(json.dumps(state))
    assert desktop.quit_running(second, timeout=10) is True
    assert second.acquire() is True
    second.release()


def test_a_second_launch_asks_the_first_to_open(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    (home / "data").mkdir()
    started = []
    monkeypatch.setattr(desktop, "_run_app", lambda *a: started.append(a) or 0)
    running, opened = desktop.Instance(home / "data"), threading.Event()
    assert running.acquire()
    running.listen({"open": opened.set})
    try:
        assert desktop.main([]) == 0 and opened.wait(5)
        opened.clear()
        assert desktop.main(["--background"]) == 0 and not opened.is_set()
        assert started == []
    finally:
        running.release()
    assert desktop.main([]) == 0 and len(started) == 1


def test_a_failed_start_is_told_to_the_person(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    said = []
    monkeypatch.setattr(desktop, "alert", said.append)

    def fail(self):
        raise OSError("no free port near 8340")

    monkeypatch.setattr(desktop.Server, "_first_socket", fail)
    assert desktop.main(["--no-tray"]) == 1
    assert "couldn't start: no free port" in said[0]


def test_an_icon_without_a_menu_is_no_tray(monkeypatch):
    bare = types.SimpleNamespace(Icon=types.SimpleNamespace(HAS_MENU=False, __module__="x"))
    monkeypatch.setitem(desktop.sys.modules, "pystray", bare)
    assert desktop.tray_backend() is None
    assert desktop.run_tray(None) is False


def test_the_log_leaves_out_addresses(home: Path, monkeypatch):
    levels = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    try:
        desktop._set_up_log(home)
        assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    finally:
        for name, level in levels.items():
            logging.getLogger(name).setLevel(level)


def test_the_packaged_app_installs_with_its_own_tools(tmp_path: Path, monkeypatch):
    uv = tmp_path / "uv"
    uv.write_text("")
    monkeypatch.setenv("RESEARCHSHELF_UV", str(uv))
    monkeypatch.setattr(addons, "home", tmp_path / "tools")
    monkeypatch.setattr(addons.sys, "frozen", True, raising=False)
    calls = []

    def checked(cmd, timeout, what):
        calls.append(cmd)
        return "/managed/python3.12\n" if cmd[1:3] == ["python", "find"] else ""

    monkeypatch.setattr(addons, "_checked", checked)
    assert addons.install_python() == "/managed/python3.12"
    assert calls[0][:3] == [str(uv), "python", "install"]
    assert addons._uv_env()["UV_PYTHON_INSTALL_DIR"].endswith("python-runtime")


def test_uv_paths_keep_their_letters(tmp_path: Path, monkeypatch):
    """uv prints UTF-8 even where the system's encoding is another."""
    monkeypatch.setattr(addons, "home", tmp_path)
    seen = {}

    def run(cmd, **kwargs):
        seen.update(kwargs)
        out = "C:\\Users\\Jos\u00e9\\python.exe\n".encode().decode(
            kwargs.get("encoding") or "cp1252", kwargs.get("errors") or "strict")
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(addons.subprocess, "run", run)
    assert addons._checked(["uv"], 5, "Finding Python") == "C:\\Users\\Jos\u00e9\\python.exe\n"
    assert seen["errors"] == "replace"
