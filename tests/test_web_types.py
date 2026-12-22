import mimetypes
from pathlib import Path

from fastapi.testclient import TestClient

from researchshelf import main
from researchshelf.config import Settings


def test_scripts_are_scripts_whatever_the_system_says(tmp_path: Path, monkeypatch):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<p>app</p>")
    for name in ("app.js", "worker.mjs"):
        (static / "assets" / name).write_text("export {}")
    (static / "sw.js").write_text("")
    monkeypatch.setattr(main, "STATIC_DIR", static.resolve())
    before = dict(mimetypes.types_map)
    try:
        mimetypes.add_type("text/plain", ".js")  # as a Windows registry may have it
        mimetypes.add_type("text/plain", ".mjs")
        app = main.create_app(Settings(data_dir=tmp_path / "data"))
        with TestClient(app) as client:
            for path in ("/assets/app.js", "/assets/worker.mjs", "/sw.js"):
                assert client.get(path).headers["content-type"].startswith("text/javascript"), path
    finally:
        mimetypes.types_map.clear()
        mimetypes.types_map.update(before)
