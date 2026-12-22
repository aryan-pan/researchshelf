import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_gaps import seed

from researchshelf import latex as latex_module
from researchshelf.latex import detect_engine

needs_engine = pytest.mark.skipif(
    detect_engine() is None, reason="no LaTeX engine installed"
)


def test_manuscript_crud_and_citekeys(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Attention Survey"}, headers=auth(admin_token)
    ).json()
    assert "\\bibliography{references}" in manuscript["content"]
    assert manuscript["has_pdf"] is False

    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    assert "vaswani2017attention" in keys.values()
    bib = client.get("/api/manuscripts/bibliography.bib", headers=auth(admin_token)).text
    assert "@article{vaswani2017attention," in bib

    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"name": "Renamed", "content": "x"},
        headers=auth(admin_token),
    )
    listed = client.get("/api/manuscripts", headers=auth(admin_token)).json()
    assert [m["name"] for m in listed] == ["Renamed"]
    client.delete(f"/api/manuscripts/{manuscript['id']}", headers=auth(admin_token))
    assert client.get("/api/manuscripts", headers=auth(admin_token)).json() == []


def test_compile_without_engine_is_friendly(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf.routers import manuscripts as router_module

    manuscript = client.post(
        "/api/manuscripts", json={"name": "M"}, headers=auth(admin_token)
    ).json()
    monkeypatch.setattr(router_module, "detect_engine", lambda *_: None)
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    )
    assert resp.status_code == 422
    assert "tectonic" in resp.json()["detail"]


@needs_engine
def test_real_compile_with_citation(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Cited"}, headers=auth(admin_token)
    ).json()
    content = manuscript["content"].replace(
        "\\section{Introduction}",
        "\\section{Introduction}\nTransformers~\\cite{vaswani2017attention} changed everything.",
    )
    client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json(), timeout=120)
    assert report["ok"] is True, report["log_tail"]

    pdf = client.get(f"/api/manuscripts/{manuscript['id']}/pdf", headers=auth(admin_token))
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")
    detail = client.get(
        f"/api/manuscripts/{manuscript['id']}", headers=auth(admin_token)
    ).json()
    assert detail["has_pdf"] is True
    assert detail["compiled_at"] is not None


def test_project_file_crud_and_guards(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Files"}, headers=auth(admin_token)
    ).json()
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[("files", ("../evil.sty", b"\\evil", "text/plain")),
               ("files", ("fig one.png", b"pngbytes", "image/png"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    names = [f["name"] for f in resp.json()]
    assert names == ["evil.sty", "fig one.png"]  # traversal stripped

    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[("files", ("main.tex", b"x", "text/plain"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 422

    # Rename: happy path, main.tex guard, and collision.
    renamed = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/evil.sty",
        json={"new_name": "styles.sty"},
        headers=auth(admin_token),
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "styles.sty"

    blocked = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty",
        json={"new_name": "main.tex"},
        headers=auth(admin_token),
    )
    assert blocked.status_code == 422

    collision = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty",
        json={"new_name": "fig one.png"},
        headers=auth(admin_token),
    )
    assert collision.status_code == 409

    client.delete(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty", headers=auth(admin_token)
    )
    remaining = client.get(
        f"/api/manuscripts/{manuscript['id']}/files", headers=auth(admin_token)
    ).json()
    assert [f["name"] for f in remaining] == ["fig one.png"]


@needs_engine
def test_compile_uses_uploaded_sty_and_custom_bib(
    client: TestClient, admin_token: str
):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Extended"}, headers=auth(admin_token)
    ).json()
    client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[
            ("files", ("shelfstyle.sty", b"\\newcommand{\\shelfword}{extensions work}",
                       "text/plain")),
            ("files", ("references.bib",
                       b"@article{custombib2026, title={Custom Bib Entry}, "
                       b"author={A. Author}, year={2026}}", "text/plain")),
        ],
        headers=auth(admin_token),
    )
    content = (
        "\\documentclass{article}\\usepackage{shelfstyle}\\usepackage{natbib}"
        "\\begin{document}\\shelfword~\\cite{custombib2026}"
        "\\bibliographystyle{plainnat}\\bibliography{references}\\end{document}"
    )
    client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is True, report["log_tail"]
    assert report["missing_files"] == []


@needs_engine
def test_missing_package_is_reported(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Missing"}, headers=auth(admin_token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": "\\documentclass{article}\\usepackage{definitelynotreal}"
                         "\\begin{document}x\\end{document}"},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is False
    assert "definitelynotreal.sty" in report["missing_files"]


@needs_engine
def test_broken_tex_reports_log_not_failure(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Broken"}, headers=auth(admin_token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": "\\documentclass{article}\\begin{document}\\undefinedmacro\\end{document}"},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is False
    assert "undefinedmacro" in report["log_tail"].lower()
    log = client.get(
        f"/api/manuscripts/{manuscript['id']}/log", headers=auth(admin_token)
    )
    assert log.status_code == 200


def _compile_source(client: TestClient, token: str, content: str) -> dict:
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Probe"}, headers=auth(token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content},
        headers=auth(token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(token)
    ).json()
    return wait_job(client, token, job, timeout=120)


def _read_probe(path: str) -> str:
    """LaTeX that reads the first line of ``path`` and echoes it to the log."""
    return (
        "\\documentclass{article}\\begin{document}"
        "\\newread\\probe\\openin\\probe=" + path + " "
        "\\ifeof\\probe\\typeout{PROBE-BLOCKED}\\else"
        "\\read\\probe to\\line\\typeout{PROBE:\\line}\\closein\\probe\\fi"
        " x\\end{document}"
    )


@needs_engine
def test_compile_cannot_read_server_files(
    client: TestClient, admin_token: str, tmp_path: Path
):
    secret = tmp_path / "server-secret.txt"
    secret.write_text("TOPSECRETVALUE\n", encoding="utf-8")
    # Absolute, and relative from the scratch directory (a child of the
    # system temp dir) back up to the same file.
    relative = "../" + os.path.relpath(secret, tempfile.gettempdir())
    for path in (str(secret), relative):
        report = _compile_source(client, admin_token, _read_probe(path))
        assert "PROBE" in report["log_tail"] or report["ok"] is False
        assert "TOPSECRETVALUE" not in report["log_tail"], path
        for produced in (tmp_path / "data" / "manuscripts").glob("ms-*"):
            assert b"TOPSECRETVALUE" not in produced.read_bytes(), path


@pytest.mark.skipif(shutil.which("latexmk") is None, reason="latexmk not installed")
def test_uploaded_latexmkrc_never_runs(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    from researchshelf.routers import manuscripts as router_module

    monkeypatch.setattr(latex_module, "detect_engine", lambda *_: "latexmk")
    monkeypatch.setattr(router_module, "detect_engine", lambda *_: "latexmk")
    marker = tmp_path / "latexmkrc-ran"
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Rc"}, headers=auth(admin_token)
    ).json()
    client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[("files", ("latexmkrc", f"system('touch {marker}');".encode(),
                          "text/plain"))],
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    wait_job(client, admin_token, job, timeout=120)
    assert not marker.exists()


def _capture_runs(monkeypatch, engine: str) -> list[tuple[list[str], dict]]:
    from researchshelf.routers import manuscripts as router_module

    calls: list[tuple[list[str], dict]] = []

    def fake_run(cmd, cwd, env, timeout=None):
        calls.append((cmd, env))
        (Path(cwd) / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(latex_module, "detect_engine", lambda *_: engine)
    monkeypatch.setattr(router_module, "detect_engine", lambda *_: engine)
    monkeypatch.setattr(latex_module, "_run", fake_run)
    return calls


def _start_compile(client: TestClient, token: str) -> dict:
    manuscript = client.post(
        "/api/manuscripts", json={"name": "M"}, headers=auth(token)
    ).json()
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(token)
    ).json()
    return wait_job(client, token, job)


@pytest.mark.parametrize("engine", ["pdflatex", "latexmk"])
def test_texlive_runs_are_paranoid(
    client: TestClient, admin_token: str, monkeypatch, engine: str
):
    calls = _capture_runs(monkeypatch, engine)
    assert _start_compile(client, admin_token)["ok"] is True

    programs = [cmd[0] for cmd, _ in calls]
    assert programs[0] == engine
    if engine == "pdflatex":
        assert "bibtex" in programs
    else:
        assert "-norc" in calls[0][0]
    for cmd, env in calls:
        assert env["openin_any"] == "p", cmd
        assert env["openout_any"] == "p", cmd
        if cmd[0] != "bibtex":
            assert "-no-shell-escape" in cmd


def test_tectonic_runs_untrusted_in_a_sandbox(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    cache = tmp_path / "tectonic-cache"
    monkeypatch.setenv("TECTONIC_CACHE_DIR", str(cache))
    monkeypatch.setenv("RESEARCHSHELF_TEST_SECRET", "hunter2")
    for name in latex_module._CA_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(latex_module, "sandbox", lambda: "bwrap")
    calls = _capture_runs(monkeypatch, "tectonic")
    assert _start_compile(client, admin_token)["ok"] is True

    [(cmd, env)] = calls
    assert cmd[0] == "bwrap"
    assert "--clearenv" in cmd and "--unshare-all" in cmd
    engine_args = cmd[cmd.index("--untrusted") - 1:]
    assert Path(engine_args[0]).name == "tectonic"
    assert engine_args[1:] == ["--untrusted", "--keep-logs", "main.tex"]
    assert env["TECTONIC_UNTRUSTED_MODE"] == "1"
    assert "RESEARCHSHELF_TEST_SECRET" not in env
    assert "hunter2" not in " ".join(cmd)

    # Only system paths, the tectonic binary, its cache and the scratch
    # directory are mounted: never the data dir, home or all of /etc.
    workdir = cmd[cmd.index("--chdir") + 1]
    mounts = [
        (arg, cmd[i + 2]) for i, arg in enumerate(cmd)
        if arg in ("--bind", "--ro-bind", "--ro-bind-try", "--bind-try")
    ]
    mounted = {target for _, target in mounts}
    allowed = set(latex_module._SANDBOX_RO_PATHS) | {workdir, str(cache), engine_args[0]}
    assert mounted <= allowed, mounted - allowed
    assert {"/", "/etc", str(tmp_path / "data"), str(Path.home())}.isdisjoint(mounted)
    writable = {target for kind, target in mounts if kind in ("--bind", "--bind-try")}
    assert writable == {workdir, str(cache)}


def test_tectonic_is_not_used_without_a_sandbox(monkeypatch):
    present = {"tectonic"}
    monkeypatch.setattr(latex_module, "_on_macos", lambda: False)
    monkeypatch.setattr(
        latex_module.shutil, "which",
        lambda name: f"/usr/bin/{name}" if name in present else None,
    )
    assert latex_module.detect_engine() is None
    assert "bubblewrap" in latex_module.missing_engine_message()
    present.add("pdflatex")
    assert latex_module.detect_engine() == "pdflatex"
    present.add("bwrap")
    assert latex_module.detect_engine() == "tectonic"


def test_tectonic_runs_in_the_macos_sandbox(tmp_path: Path, monkeypatch):
    present = {"tectonic": "/opt/homebrew/bin/tectonic"}
    monkeypatch.setattr(latex_module, "_on_macos", lambda: True)
    monkeypatch.setattr(latex_module.shutil, "which", present.get)
    monkeypatch.setenv("TECTONIC_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("RESEARCHSHELF_TEST_SECRET", "hunter2")
    assert latex_module.detect_engine() is None
    assert "MacTeX" in latex_module.missing_engine_message()
    assert "apt install" not in latex_module.missing_engine_message()

    present["sandbox-exec"] = "/usr/bin/sandbox-exec"
    assert latex_module.detect_engine() == "tectonic"
    work = tmp_path / "work"
    work.mkdir()
    cmd, env = latex_module.tectonic_command(str(work))
    assert cmd[:2] == ["sandbox-exec", "-p"]
    assert cmd[3:] == ["/opt/homebrew/bin/tectonic", "--untrusted", "--keep-logs", "main.tex"]
    assert env["TECTONIC_UNTRUSTED_MODE"] == "1"
    assert env["TMPDIR"] == env["HOME"] == str(work.resolve())
    assert "RESEARCHSHELF_TEST_SECRET" not in env and "hunter2" not in " ".join(cmd)

    # Home folders, other disks, temporary files and the data directory are
    # closed; the compile's two directories and tectonic are opened after.
    profile = cmd[2].splitlines()
    assert profile[1] == "(allow default)"
    assert profile[2].startswith("(deny file-read-data file-write* ")
    for closed in ("/Users", "/Volumes", os.path.realpath(tempfile.gettempdir())):
        assert f'(subpath "{closed}")' in profile[2]
    own = f'(subpath "{work.resolve()}") (subpath "{(tmp_path / "cache").resolve()}")'
    assert profile[4] == f"(allow file-read* file-write* {own})"
    assert profile[3] == ('(allow file-read-data (literal "/opt/homebrew/bin/tectonic") '
                          '(subpath "/opt/homebrew/lib"))')
    assert len(profile) == 5

    cmd, _ = latex_module.tectonic_command(str(work), (str(tmp_path / "data"),))
    assert f'(subpath "{(tmp_path / "data").resolve()}")' in cmd[2].splitlines()[2]


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap not installed")
def test_tectonic_sandbox_hides_server_files(tmp_path: Path, monkeypatch):
    """The real sandbox around a stand-in 'tectonic' that tries to read
    files outside its scratch directory and the server's environment."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    secret = tmp_path / "server-secret.txt"
    secret.write_text("TOPSECRETVALUE", encoding="utf-8")
    fake = fake_bin / "tectonic"
    fake.write_text(
        f"#!/bin/sh\ncat {secret} 2>/dev/null\n"
        "echo \"env:$RESEARCHSHELF_TEST_SECRET\"\ncat main.tex\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ['PATH']}")
    monkeypatch.setenv("TECTONIC_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("RESEARCHSHELF_TEST_SECRET", "hunter2")
    work = tmp_path / "work"
    work.mkdir()
    (work / "main.tex").write_text("SCRATCH-VISIBLE", encoding="utf-8")

    cmd, env = latex_module.tectonic_command(str(work))
    proc = latex_module._run(cmd, str(work), env, 60)
    assert "SCRATCH-VISIBLE" in proc.stdout, proc.stderr
    assert "TOPSECRETVALUE" not in proc.stdout
    assert "hunter2" not in proc.stdout


def _fake_pdflatex(folder: Path, monkeypatch, reads: str) -> None:
    """A stand-in for MiKTeX's pdflatex whose log says what it could read."""
    program = folder / "pdflatex"
    program.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = --version ]; then echo "MiKTeX-pdfTeX 4.19 (MiKTeX 24.4)"; exit 0; fi\n'
        f'printf "{reads}" > probe.log\n'
        'env | grep MIKTEX_ > "$(dirname "$0")/env"\n'
    )
    program.chmod(0o755)
    monkeypatch.setattr(latex_module.shutil, "which",
                        lambda name: str(program) if name == "pdflatex" else None)


@pytest.mark.skipif(os.name == "nt", reason="uses a shell script")
@pytest.mark.parametrize(("reads", "kept"), [
    ("PROBE-INSIDE\\n", True),
    ("PROBE-INSIDE\\nPROBE-OUTSIDE\\n", False),
    ("", False),  # it didn't run properly, which proves nothing
])
def test_miktex_is_used_only_once_it_keeps_to_its_folder(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch, reads: str, kept: bool
):
    _fake_pdflatex(tmp_path, monkeypatch, reads)
    assert latex_module.is_miktex() is True
    assert latex_module.stays_in_folder() is kept
    env = (tmp_path / "env").read_text()
    assert "MIKTEX_PDFLATEX_CORE_ALLOWUNSAFEINPUTFILES=0" in env
    if kept:
        return
    made = client.post("/api/manuscripts", json={"name": "M"}, headers=auth(admin_token)).json()
    job = client.post(f"/api/manuscripts/{made['id']}/compile", headers=auth(admin_token)).json()
    while job["status"] == "running":
        job = client.get(f"/api/jobs/{job['id']}", headers=auth(admin_token)).json()
    assert job["status"] == "failed" and "MiKTeX" in job["error"]


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="needs pdflatex")
def test_the_probe_tells_a_confined_pdflatex_from_an_open_one(monkeypatch):
    monkeypatch.setattr(latex_module, "_confined", set())
    assert latex_module.stays_in_folder() is True
    monkeypatch.setattr(latex_module, "_confined", set())
    monkeypatch.setattr(latex_module, "texlive_env", lambda: {**os.environ, "openin_any": "a"})
    assert latex_module.stays_in_folder() is False
