import re
import tomllib
from pathlib import Path

import researchshelf

ROOT = Path(__file__).resolve().parent.parent


def test_the_version_is_declared_once():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"]
    assert project["project"]["dynamic"] == ["version"]
    assert project["tool"]["hatch"]["version"]["path"] == "researchshelf/__init__.py"
    assert re.fullmatch(r"\d+\.\d+\.\d+", researchshelf.__version__)


def test_the_changelog_leads_with_this_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    newest = re.search(r"^## (\S+)", changelog, flags=re.MULTILINE)
    assert newest and newest.group(1) == researchshelf.__version__
