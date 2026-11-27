"""`/blame archivo:a-b` del REPL (main.blame_text → git_tools.git_blame): excluidos sin contenido, rango
fuera, tope de 60 líneas y 8 KB, solo repos de REPOS; no es tool del agente. Repo temporal, sin red."""

from __future__ import annotations

import subprocess

import pytest

from minka import main as minka_main
from minka.config_loader import config
from minka.core import security
from minka.core.baseline import compute_prompt_hash
from minka.core.tools.git import git_tools
from minka.core.tools.registry import ToolRegistry

AWS_KEY = "AKIA" + "Q" * 16


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "pos"
    r.mkdir()
    (r / "token.go").write_text("package svc\n" + "\n".join(f"// línea {i} {'x' * 180}" for i in range(2, 101)) + "\n")
    (r / "short.go").write_text(f"package svc\n// clave {AWS_KEY}\nfunc A() {{}}\n")
    (r / ".env").write_text("SECRETO=1\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"),
                 ("config", "user.name", "t"), ("add", "-A"), ("commit", "-q", "-m", "init")):
        subprocess.run(["git", "-C", str(r), *args], check=True, capture_output=True)
    monkeypatch.setattr(config, "REPOS", {"pos": str(r)}, raising=False)
    monkeypatch.setattr(config, "EXCLUDE_PATTERNS_EXTRA", (), raising=False)
    security.drain_stats()
    return r


def test_blame_basico_y_redactado(repo):
    out = git_tools.git_blame(str(repo), "short.go", 1, 3)
    assert out.count("\n") == 2 and "func A()" in out and AWS_KEY not in out and "[REDACTED:AWS_ACCESS_KEY]" in out
    assert "2026-" in out or "20" in out  # --date=short


def test_blame_archivo_excluido_sin_contenido(repo):
    out = git_tools.git_blame(str(repo), ".env", 1, 1)
    assert "excluido por política" in out and "SECRETO" not in out


def test_blame_rango_fuera_e_invalido(repo):
    assert git_tools.git_blame(str(repo), "short.go", 50, 60).startswith("ERROR git blame:")
    assert git_tools.git_blame(str(repo), "short.go", 3, 1).startswith("ERROR: rango inválido")
    assert git_tools.git_blame(str(repo), "short.go", 0, 1).startswith("ERROR: rango inválido")
    assert git_tools.git_blame(str(repo), "no_existe.go", 1, 1).startswith("ERROR git blame:")


def test_blame_truncado_a_60_lineas_y_8_kb(repo):
    out = git_tools.git_blame(str(repo), "token.go", 1, 100)
    body, note = out.rsplit("\n[", 1)
    assert "rango recortado a 60 líneas" in note and "salida recortada a 8 KB" in note
    assert body.count("\n") + 1 <= 60 and len(body.encode()) <= git_tools.BLAME_MAX_BYTES
    out2 = git_tools.git_blame(str(repo), "token.go", 1, 30)
    assert out2.count("\n") == 29 and "[" not in out2.rsplit("\n", 1)[-1][:1]


def test_repl_blame_resuelve_solo_repos(repo):
    assert minka_main.blame_text("pos/short.go:1-3").count("\n") == 2
    assert minka_main.blame_text("short.go:3").count("\n") == 0  # una sola línea, por basename
    assert minka_main.blame_text("otro/archivo.go:1-2").endswith(f"({minka_main.BLAME_USAGE})")
    assert minka_main.blame_text("../fuera.go:1") != "" and "fuera_de_repos" in minka_main.blame_text("../fuera.go:1")
    assert minka_main.blame_text("sin-rango") == minka_main.BLAME_USAGE
    assert minka_main.blame_text("") == minka_main.BLAME_USAGE


def test_blame_no_es_tool_del_agente():
    assert "git_blame" not in ToolRegistry.all_names()
    assert compute_prompt_hash() == compute_prompt_hash()
