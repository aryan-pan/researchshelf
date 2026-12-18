import plistlib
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


def test_a_second_launch_only_opens_the_browser(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    opened, started = [], []
    monkeypatch.setattr(desktop, "running_version", lambda port: "0.11.0")
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    monkeypatch.setattr(desktop.Server, "start", lambda self: started.append(self))
    assert desktop.main([]) == 0
    assert opened == ["http://localhost:8340"] and started == []
    assert desktop.main(["--background"]) == 0
    assert len(opened) == 1


def test_a_busy_port_is_reported_not_fought_over(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    monkeypatch.setattr(desktop, "running_version", lambda port: None)
    monkeypatch.setattr(desktop, "port_free", lambda port: False)
    assert desktop.main(["--no-tray"]) == 2


def test_quit_without_a_running_app_says_so(home: Path, monkeypatch):
    monkeypatch.setenv("RESEARCHSHELF_DATA_DIR", str(home / "data"))
    assert desktop.main(["--quit"]) == 1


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
