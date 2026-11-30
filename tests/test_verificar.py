"""`minka verificar` (core/verify.py): go build + go vet sobre una foto (stash create o HEAD) en un worktree
temporal. Los tests que compilan crean un módulo Go mínimo y se OMITEN si `go` no está en el PATH; el resto
(sin go, sin go.mod, go.mod vs GOMODCACHE, limpieza ante Ctrl-C, CLI) corre siempre. Sin red: GOPROXY=off."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import verify

GO = shutil.which("go")
needs_go = pytest.mark.skipif(GO is None, reason="go no está en el PATH")

MAIN_OK = 'package main\n\nfunc main() { println("ok") }\n'
MAIN_BROKEN = "package main\n\nfunc main() { undefinedSymbol() }\n"


def _git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)
    return out.stdout


def _go_repo(root: Path, main_src: str = MAIN_OK) -> Path:
    root.mkdir(parents=True)
    (root / "go.mod").write_text("module example.com/demo\n\ngo 1.21\n", encoding="utf-8")
    (root / "main.go").write_text(main_src, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _temp_leftovers() -> set[str]:
    return {p for p in os.listdir(tempfile.gettempdir()) if p.startswith("minka-verificar-")}


@pytest.fixture(scope="module")
def gocache(tmp_path_factory):
    """Un GOCACHE/GOMODCACHE temporal compartido por el módulo: la primera compilación lo calienta."""
    base = tmp_path_factory.mktemp("gocache")
    (base / "build").mkdir()
    (base / "mod").mkdir()
    before = {k: os.environ.get(k) for k in ("GOCACHE", "GOMODCACHE")}
    os.environ["GOCACHE"], os.environ["GOMODCACHE"] = str(base / "build"), str(base / "mod")
    yield base
    for k, v in before.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


# ---------------------------------------------------------------------------------------------------
# con go
# ---------------------------------------------------------------------------------------------------


@needs_go
def test_modulo_valido_ok(tmp_path, gocache):
    repo = _go_repo(tmp_path / "demo")
    leftovers = _temp_leftovers()
    r = verify.verify_repo("demo", repo, GO)
    assert r.status == verify.STATUS_OK, r
    assert r.snapshot == "HEAD" and r.untracked == 0 and r.missing_modules == [] and not r.vendor
    assert r.sandboxed == (sys.platform == "darwin" and shutil.which("sandbox-exec") is not None)
    assert _temp_leftovers() == leftovers
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert not (repo / "demo").exists() and not (repo / "bin").exists()  # nada compilado dentro del repo real


@needs_go
def test_error_de_compilacion_fallo_y_limpieza(tmp_path, gocache):
    repo = _go_repo(tmp_path / "roto", MAIN_BROKEN)
    leftovers = _temp_leftovers()
    r = verify.verify_repo("roto", repo, GO)
    assert r.status == verify.STATUS_FAIL and r.detail == "go build"
    assert r.errors and any("undefinedSymbol" in e for e in r.errors) and len(r.errors) <= verify.MAX_ERROR_LINES
    assert all(str(tmp_path) not in e or "roto/" in e for e in r.errors)  # ruta del worktree → alias
    assert _temp_leftovers() == leftovers
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert verify.exit_code([r]) == 1


@needs_go
def test_stash_create_con_cambios_sin_commitear_y_origen_intacto(tmp_path, gocache):
    repo = _go_repo(tmp_path / "wip")
    (repo / "main.go").write_text(MAIN_BROKEN, encoding="utf-8")  # rastreado, sin commit
    (repo / "notas.txt").write_text("fuera de la foto\n", encoding="utf-8")  # sin seguimiento
    head = _git(repo, "rev-parse", "HEAD")
    status = _git(repo, "status", "--porcelain", "--untracked-files=all")
    r = verify.verify_repo("wip", repo, GO)
    assert r.status == verify.STATUS_FAIL and r.detail == "go build"  # la foto llevó el cambio rastreado
    assert r.snapshot == "stash" and r.untracked == 1
    assert "1 archivo(s) sin seguimiento fuera de la foto" in verify.format_result(r)
    # El repo de origen no cambió: mismo HEAD, mismo status, mismo contenido, sin stash guardado.
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain", "--untracked-files=all") == status
    assert (repo / "main.go").read_text(encoding="utf-8") == MAIN_BROKEN
    assert _git(repo, "stash", "list") == ""
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


@needs_go
def test_sin_vendor_lista_modulos_fuera_del_cache_sin_descargar(tmp_path, gocache):
    repo = _go_repo(tmp_path / "deps")
    (repo / "go.mod").write_text(
        "module example.com/deps\n\ngo 1.21\n\nrequire github.com/Nadie/inexistente v1.2.3\n", encoding="utf-8"
    )
    (repo / "main.go").write_text('package main\n\nimport _ "github.com/Nadie/inexistente"\n\nfunc main() {}\n')
    _git(repo, "commit", "-qam", "dep")
    r = verify.verify_repo("deps", repo, GO)
    assert r.missing_modules == ["github.com/Nadie/inexistente@v1.2.3"]
    assert r.status == verify.STATUS_FAIL  # GOPROXY=off: no hay red que lo resuelva
    assert not list((gocache / "mod").rglob("*inexistente*"))  # no se descargó nada
    assert "pedirían red" in verify.format_result(r)


# ---------------------------------------------------------------------------------------------------
# sin go
# ---------------------------------------------------------------------------------------------------


def test_sin_go_todo_omitido(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "go_binary", lambda: None)
    results = verify.verify({"a": tmp_path, "b": tmp_path})
    assert [r.status for r in results] == [verify.STATUS_SKIPPED] * 2
    assert all(r.detail == verify.NO_GO for r in results)
    assert verify.exit_code(results) == 2 and verify.exit_code([]) == 2


def test_sin_gomod_y_sin_git_se_omiten(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert verify.verify_repo("plain", plain, "go").detail == "sin go.mod"
    (plain / "go.mod").write_text("module x\n")
    assert verify.verify_repo("plain", plain, "go").detail == "no es un repositorio git"
    assert verify.verify_repo("nada", tmp_path / "nada", "go").detail == "la ruta no existe"


def test_gomod_contra_gomodcache(tmp_path):
    gomod = tmp_path / "go.mod"
    gomod.write_text(
        "module m\n\ngo 1.21\n\nrequire github.com/Foo/bar v1.0.0\n\nrequire (\n"
        "\tgolang.org/x/text v0.3.0 // indirect\n\texample.com/zip v2.0.0+incompatible\n)\n"
    )
    cache = tmp_path / "mod"
    (cache / "github.com" / "!foo" / "bar@v1.0.0").mkdir(parents=True)  # extraído (mayúscula → !minúscula)
    (cache / "cache" / "download" / "example.com" / "zip" / "@v").mkdir(parents=True)
    (cache / "cache" / "download" / "example.com" / "zip" / "@v" / "v2.0.0+incompatible.zip").write_bytes(b"")
    assert verify.required_modules(gomod) == [
        ("github.com/Foo/bar", "v1.0.0"), ("golang.org/x/text", "v0.3.0"), ("example.com/zip", "v2.0.0+incompatible"),
    ]
    assert verify.missing_modules(gomod, cache) == ["golang.org/x/text@v0.3.0"]


def test_entorno_minimo_sin_aws_ni_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "y")
    monkeypatch.setenv("GITHUB_TOKEN", "z")
    env = verify.build_env({"GOCACHE": "/c", "GOMODCACHE": "/m"}, tmp_path, vendor=False)
    assert set(env) <= {"PATH", "TMPDIR", "HOME", "GOCACHE", "GOMODCACHE", "CGO_ENABLED", "GOTOOLCHAIN", "GOPROXY"}
    assert env["GOPROXY"] == "off" and env["CGO_ENABLED"] == "0" and env["HOME"] == str(tmp_path)
    assert verify.build_env({"GOCACHE": "/c", "GOMODCACHE": "/m"}, tmp_path, vendor=True)["GOFLAGS"] == "-mod=vendor"


def test_ctrl_c_limpia_worktree_y_temporal(tmp_path, monkeypatch):
    repo = _go_repo(tmp_path / "int")
    leftovers = _temp_leftovers()

    def interrupt(cmd, cwd, env, timeout):
        assert Path(cwd).is_dir() and (Path(cwd) / "main.go").is_file()  # el worktree existía al interrumpir
        raise KeyboardInterrupt

    monkeypatch.setattr(verify, "_run", interrupt)
    genv = {"GOCACHE": str(tmp_path / "c"), "GOMODCACHE": str(tmp_path / "m")}
    with pytest.raises(KeyboardInterrupt):
        verify.verify_repo("int", repo, "go", genv, sandbox=[])
    assert _temp_leftovers() == leftovers
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_timeout_es_fallo(tmp_path, monkeypatch):
    repo = _go_repo(tmp_path / "slow")
    monkeypatch.setattr(verify, "_run", lambda cmd, cwd, env, timeout: (None, "parcial\n"))
    r = verify.verify_repo("slow", repo, "go", {"GOCACHE": "/c", "GOMODCACHE": "/m"}, timeout=7, sandbox=[])
    assert r.status == verify.STATUS_FAIL and r.detail == "timeout (go build, 7 s)" and r.errors == ["parcial"]


def test_errores_redactados_y_acotados(tmp_path):
    wt = tmp_path / "src"
    fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"  # armada en runtime: el escaneo de secretos no debe verla en el fuente
    lines = [f"{wt}/a.go:{i}: error {fake_key}" for i in range(1, 30)]
    out = verify._error_lines("\n".join(lines), wt, "pos")
    assert len(out) == verify.MAX_ERROR_LINES
    assert out[0].startswith("pos/a.go:1:") and "[REDACTED:AWS_ACCESS_KEY]" in out[0] and "AKIA" not in out[0]


# ---------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------


def test_cli_alias_desconocido_y_sin_repos(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPOS", {"pos": str(tmp_path)}, raising=False)
    result = CliRunner().invoke(minka_main.app, ["verificar", "hsm"])
    assert result.exit_code == 2 and "alias desconocido 'hsm'" in result.output and "pos" in result.output
    monkeypatch.setattr(config, "REPOS", {}, raising=False)
    assert CliRunner().invoke(minka_main.app, ["verificar"]).exit_code == 2


def test_cli_recorre_todos_y_exit_1_con_un_fallo(tmp_path, monkeypatch):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(config, "REPOS", {"a": str(tmp_path / "a"), "b": str(tmp_path / "b")}, raising=False)
    seen = []

    def fake_verify_repo(alias, root, go=None, genv=None, timeout=verify.TIMEOUT_SECONDS, sandbox=None):
        seen.append(alias)
        return verify.RepoResult(alias, verify.STATUS_FAIL if alias == "b" else verify.STATUS_OK, detail="go vet" if alias == "b" else "")

    monkeypatch.setattr(verify, "verify_repo", fake_verify_repo)
    monkeypatch.setattr(verify, "go_binary", lambda: "go")
    monkeypatch.setattr(verify, "go_env", lambda go: {"GOCACHE": "/c", "GOMODCACHE": "/m"})
    result = CliRunner().invoke(minka_main.app, ["verificar"])
    assert result.exit_code == 1, result.output
    assert seen == ["a", "b"] and "a: ok" in result.output and "b: fallo (go vet)" in result.output
    seen.clear()
    assert CliRunner().invoke(minka_main.app, ["verificar", "--repo", "a"]).exit_code == 0 and seen == ["a"]
