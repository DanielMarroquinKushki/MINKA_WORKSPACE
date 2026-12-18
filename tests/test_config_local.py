"""config_local.py se carga por ruta desde DATA_DIR (sin sys.path ni sys.modules)."""

import os
import subprocess
import sys

import pytest

from minka import config_loader
from minka.core.prompt_loader import load_system_prompt


def test_config_local_desde_data_dir(tmp_path, monkeypatch):
    assert config_loader._load_local_vars(tmp_path) == {}

    (tmp_path / "config_local.py").write_text(
        'AUTONOMY_LEVEL = 4\nREPOS = {"demo": "/ruta/demo"}\n', encoding="utf-8"
    )
    path_antes = list(sys.path)
    assert config_loader._load_local_vars(tmp_path) == {
        "AUTONOMY_LEVEL": 4,
        "REPOS": {"demo": "/ruta/demo"},
    }
    monkeypatch.setattr(config_loader._base, "DATA_DIR", tmp_path)
    cfg = config_loader.load_config()
    assert cfg.AUTONOMY_LEVEL == 4
    assert cfg.REPOS == {"demo": "/ruta/demo"}
    assert "_config_local" not in sys.modules
    assert "config_local" not in sys.modules
    assert sys.path == path_antes


def test_config_local_ignora_claves_bloqueadas(tmp_path, capsys):
    (tmp_path / "config_local.py").write_text(
        'DATA_DIR = "/otro"\nDATA_DIR_ENV = "X"\nAPP_NAME = "y"\nAUTONOMY_LEVEL = 3\n',
        encoding="utf-8",
    )
    values = config_loader._load_local_vars(tmp_path)
    assert values == {"AUTONOMY_LEVEL": 3}
    err = capsys.readouterr().err
    for key in ("DATA_DIR", "DATA_DIR_ENV", "APP_NAME"):
        assert f"se ignora {key};" in err


def test_carga_por_ruta_no_deja_pycache(tmp_path, monkeypatch, demo_global):
    # Forzar escritura de bytecode (pytest puede correr con -B) para probar que no se genera.
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    (tmp_path / "config_local.py").write_text("AUTONOMY_LEVEL = 4\n", encoding="utf-8")
    config_loader._load_local_vars(tmp_path)
    config_loader.load_config("demo", projects_dir=demo_global.PROJECTS_DIR)
    load_system_prompt("pr_review_agent")

    raiz = demo_global.PROJECTS_DIR.parent
    assert not list(tmp_path.rglob("__pycache__"))
    assert not list(raiz.rglob("__pycache__"))
    assert sys.dont_write_bytecode is False  # se restaura el valor previo


def test_default_project_inexistente_no_rompe_el_arranque(tmp_path, monkeypatch):
    """0.10.1: DEFAULT_PROJECT que apunta a un proyecto borrado. La carga al importar sigue sin proyecto
    (así arrancan --help, init y new) y pedir ese proyecto da el mensaje claro, no la ruta del config.py."""
    (tmp_path / "config_local.py").write_text('DEFAULT_PROJECT = "fantasma"\n', encoding="utf-8")
    monkeypatch.setattr(config_loader._base, "DATA_DIR", tmp_path)
    proyectos = tmp_path / "projects"

    cfg = config_loader.load_config(projects_dir=proyectos, tolerate_missing_default=True)
    assert cfg.ACTIVE_PROJECT is None and cfg.DEFAULT_PROJECT == "fantasma"

    for pedido in (None, "fantasma"):
        with pytest.raises(FileNotFoundError) as exc:
            config_loader.load_config(pedido, projects_dir=proyectos)
        mensaje = str(exc.value)
        assert mensaje.startswith("DEFAULT_PROJECT='fantasma' no existe")
        assert "minka new fantasma" in mensaje and "config_local.py" in mensaje

    # Un proyecto pedido por nombre que no es el default conserva el error de siempre, tolerante o no.
    for tolerante in (False, True):
        with pytest.raises(FileNotFoundError, match="No existe la config del proyecto 'otro'"):
            config_loader.load_config("otro", projects_dir=proyectos, tolerate_missing_default=tolerante)


def test_default_project_inexistente_sin_traceback_en_el_cli(tmp_path):
    (tmp_path / "config_local.py").write_text('DEFAULT_PROJECT = "fantasma"\n', encoding="utf-8")
    env = {**os.environ, "MINKA_HOME": str(tmp_path)}

    def minka(*args):
        return subprocess.run(
            [sys.executable, "-m", "minka.main", *args], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
        )

    ayuda = minka("--help")
    assert ayuda.returncode == 0 and "Traceback" not in ayuda.stderr and " new " in ayuda.stdout
    pedido = minka("hola")
    salida = " ".join((pedido.stdout + pedido.stderr).split())
    assert pedido.returncode == 2 and "Traceback" not in salida
    assert "DEFAULT_PROJECT='fantasma' no existe" in salida and "corrige config_local.py" in salida
