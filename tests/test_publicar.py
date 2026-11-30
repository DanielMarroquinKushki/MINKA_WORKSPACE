"""scripts/publicar.sh contra un repositorio temporal llamado motor-nuevo, un remoto bare y un `gh` falso.
Sin red ni modelo: lista permitida, escaneo de secretos (clave construida en runtime), --dry-run, sin TTY,
CI en failure o en curso, release con versión que no coincide. Nunca toca el remoto real."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
GH_FAKE = "#!/usr/bin/env bash\ncat \"$GH_OUT_FILE\"\nexit 0\n"
AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # construida en runtime; sin 16 repeticiones (eso cuenta como ejemplo)
CI_OK = [{"conclusion": "success", "status": "completed"}]
CI_FAIL = [{"conclusion": "failure", "status": "completed"}]
CI_RUNNING = [{"conclusion": "", "status": "in_progress"}]


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def world(tmp_path):
    repo = tmp_path / "motor-nuevo"
    for d in ("src", "tests", "scripts", "docs"):
        (repo / d).mkdir(parents=True)
    (repo / "src" / "a.py").write_text("x = 1\n")
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
    (repo / "docs" / "nota.md").write_text("# nota\n")
    for name in ("publicar.sh", "ci_status.sh", "release.sh"):
        shutil.copy(ROOT / "scripts" / name, repo / "scripts" / name)
    (repo / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "1.2.3"\n')
    (repo / "README.md").write_text("instala: 'demo-pkg @ git+file:///x@v1.2.3'\n")
    (repo / "uv.lock").write_text('[[package]]\nname = "minka-workspace"\nversion = "1.2.3"\n')
    (repo / ".gitignore").write_text("dist/\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t"),
                 ("config", "commit.gpgsign", "false"), ("add", "-A"), ("commit", "-q", "-m", "init")):
        _git(repo, *args)
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-q", "-u", "origin", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(GH_FAKE)
    (bin_dir / "gh").chmod(0o755)
    out_file = tmp_path / "gh.out"
    out_file.write_text(json.dumps(CI_OK))
    base_env = {
        **os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GH_OUT_FILE": str(out_file),
        "PUBLICAR_PYTHON": sys.executable, "MINKA_HOME": str(tmp_path / "home"),
        "CI_TIMEOUT_SECONDS": "1", "CI_POLL_SECONDS": "0", "PUBLICAR_SIN_TTY_OK": "1",
    }

    def run(*args, ci=None, tty_ok=True, **extra_env):
        if ci is not None:
            out_file.write_text(json.dumps(ci))
        env = {**base_env, **extra_env}
        if not tty_ok:
            env.pop("PUBLICAR_SIN_TTY_OK", None)
        proc = subprocess.run(["bash", "scripts/publicar.sh", *args], cwd=repo, capture_output=True, text=True, env=env, timeout=120)
        return proc.returncode, proc.stdout, proc.stderr

    def commits(where=None):
        return int(_git(where or repo, "rev-list", "--count", "main"))

    def staged():
        return _git(repo, "diff", "--cached", "--name-only")

    return SimpleNamespace(repo=repo, bare=bare, run=run, commits=commits, staged=staged)


def test_archivo_fuera_de_la_lista_permitida_detiene_y_lista(world):
    (world.repo / "src" / "a.py").write_text("x = 2\n")
    (world.repo / "notas.txt").write_text("borrador\n")
    code, out, err = world.run("cambio")
    assert code == 1 and "notas.txt" in err and "no se publica nada" in err
    assert world.commits() == 1 and world.staged() == ""  # nada agregado ni commiteado


def test_clave_aws_en_lo_staged_detiene_sin_mostrar_el_valor(world):
    (world.repo / "src" / "b.py").write_text(f"KEY = '{AWS_KEY}'\n")
    code, out, err = world.run("cambio")
    assert code == 1 and "src/b.py:1 (AWS_ACCESS_KEY)" in err and AWS_KEY not in out + err
    assert world.commits() == 1 and world.staged() == ""  # el índice queda como estaba


def test_dry_run_muestra_y_no_publica(world):
    (world.repo / "src" / "a.py").write_text("x = 3\n")
    code, out, err = world.run("cambio", "--dry-run")
    assert code == 0 and "dry-run: nada publicado" in out and "src/a.py" in out and "1 file changed" in out
    assert world.commits() == 1 and world.staged() == "" and world.commits(world.bare) == 1


def test_sin_tty_no_publica(world):
    (world.repo / "docs" / "nota.md").write_text("# nota 2\n")
    code, out, err = world.run("cambio", tty_ok=False)
    assert code == 0 and "sin TTY: no se publica" in out and world.commits() == 1 and world.staged() == ""


def test_ci_failure_detiene_tras_push_con_como_continuar(world):
    (world.repo / "src" / "a.py").write_text("x = 4\n")
    code, out, err = world.run("cambio", ci=CI_FAIL)
    assert code == 1 and "terminó en failure" in err and "Cómo continuar a mano" in err and "ci_status.sh" in err
    assert world.commits() == 2 and world.commits(world.bare) == 2  # el commit sí se publicó; la release no


def test_ci_en_curso_agota_el_tope_y_explica(world):
    (world.repo / "src" / "a.py").write_text("x = 5\n")
    code, out, err = world.run("cambio", ci=CI_RUNNING)
    assert code == 1 and "CI sin concluir tras 1s" in err and "Cómo continuar a mano" in err
    assert world.commits(world.bare) == 2


def test_ci_verde_publica_e_imprime_tabla(world):
    (world.repo / "src" / "a.py").write_text("x = 6\n")
    code, out, err = world.run("cambio ok", ci=CI_OK)
    assert code == 0, err
    assert "en verde" in out and "rama           main" in out and "tag            (sin release)" in out
    assert world.commits(world.bare) == 2 and _git(world.repo, "log", "-1", "--format=%s") == "cambio ok"


def test_release_exige_version_coincidente_y_nunca_fuerza(world):
    (world.repo / "src" / "a.py").write_text("x = 7\n")
    code, out, err = world.run("cambio", "--release", "v9.9.9", ci=CI_OK)
    assert code == 1 and "pyproject.toml declara 1.2.3 y se pide 9.9.9" in err and "release.sh v9.9.9" in err
    assert _git(world.repo, "tag") == "" and world.commits(world.bare) == 2
    body = (ROOT / "scripts" / "publicar.sh").read_text(encoding="utf-8").split("set -euo pipefail", 1)[1]
    assert 'release.sh "$TAG" --forzar' not in body and "--forzar" not in body  # nunca salta el CI
    assert "push --force" not in body and "push -f" not in body and "--force-with-lease" not in body


def test_rama_repo_e_indice(world):
    (world.repo / "src" / "a.py").write_text("x = 8\n")
    code, _, err = world.run("cambio", PUBLICAR_EXPECTED_DIR="otro-repo")
    assert code == 1 and "no en otro-repo" in err
    _git(world.repo, "checkout", "-q", "-b", "feature")
    code, _, err = world.run("cambio")
    assert code == 1 and "solo publica desde main" in err
    _git(world.repo, "checkout", "-q", "main")
    _git(world.repo, "add", "src/a.py")
    code, _, err = world.run("cambio")
    assert code == 1 and "ya hay cambios en el índice" in err
    _git(world.repo, "reset", "-q")
    (world.repo / "src" / "a.py").write_text("x = 1\n")
    code, _, err = world.run("cambio")
    assert code == 0 and "⚠ nada que publicar" in err and "✗" not in err
    assert world.run().__getitem__(0) == 1
