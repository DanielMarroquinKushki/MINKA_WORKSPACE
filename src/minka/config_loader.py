"""
config_loader.py — Carga la configuración efectiva del sistema.

Resuelve el bug del prompt original (`from config.local import *`, que no
funciona porque config.py es un módulo, no un paquete).

Estrategia (Arnés Global — merge en 3 capas):
  1. Toma todas las MAYÚSCULAS de config.py como base (global).
  2. Si hay proyecto activo (parámetro explícito o DEFAULT_PROJECT de
     <DATA_DIR>/config_local.py), sus MAYÚSCULAS de projects/<proyecto>/config.py
     sobreescriben las globales.
  3. Si existe <DATA_DIR>/config_local.py, sus MAYÚSCULAS sobreescriben todo
     (el dev siempre tiene la última palabra: rutas, backend, nivel).
  4. Expone un único objeto `config` con acceso por atributo.

Uso en cualquier módulo:
    from minka.config_loader import config
    print(config.ANTHROPIC_MODEL)

Cambio de proyecto en runtime (main.py --project X):
    from minka.config_loader import set_project
    set_project("mi-proyecto")   # muta `config` in place → todos lo ven
"""

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from minka import config as _base

# Definen dónde vive config_local.py: no se pueden sobreescribir desde él.
_LOCKED = ("DATA_DIR", "DATA_DIR_ENV", "APP_NAME")


def exec_file_module(name: str, path: Path):
    """Ejecuta un .py por ruta (sin sys.path ni sys.modules) y SIN escribir __pycache__
    junto a él: config_local.py y los proyectos viven en los datos del usuario."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    previo = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previo
    return module


def _uppercase_vars(module) -> dict:
    """Extrae solo las constantes (MAYÚSCULAS) de un módulo."""
    return {
        key: getattr(module, key)
        for key in dir(module)
        if key.isupper() and not key.startswith("_")
    }


def _load_project_vars(project: str, projects_dir: Path) -> dict:
    """Carga las MAYÚSCULAS de projects/<project>/config.py (por ruta, con
    importlib: los proyectos no son paquetes Python)."""
    cfg_file = projects_dir / project / "config.py"
    if not cfg_file.is_file():
        raise FileNotFoundError(f"No existe la config del proyecto '{project}': {cfg_file}")
    return _uppercase_vars(exec_file_module(f"_project_{project}", cfg_file))


def _load_persona_vars(data_dir: Path) -> dict | None:
    """MAYÚSCULAS de <data_dir>/persona.py (core/persona.py las valida). None si no existe."""
    f = Path(data_dir) / getattr(_base, "PERSONA_FILENAME", "persona.py")
    if not f.is_file():
        return None
    try:
        return _uppercase_vars(exec_file_module("_persona", f))
    except Exception as exc:  # noqa: BLE001 — una persona rota no impide arrancar: se ignora con aviso
        print(f"⚠️ {f}: no se pudo leer ({type(exc).__name__}); se sigue sin persona.", file=sys.stderr)
        return None


def _load_local_vars(data_dir: Path) -> dict:
    """MAYÚSCULAS de <data_dir>/config_local.py, cargado por ruta (sin tocar
    sys.path ni sys.modules). {} si no existe."""
    f = Path(data_dir) / "config_local.py"
    if not f.is_file():
        return {}
    values = _uppercase_vars(exec_file_module("_config_local", f))
    for key in _LOCKED:
        if key in values:
            del values[key]
            print(
                f"⚠️ {f}: se ignora {key}; se cambia con la variable de entorno, no aquí.",
                file=sys.stderr,
            )
    return values


def resolve_repos(project_values: dict, local_values: dict) -> tuple[dict[str, str], str]:
    """Funde los repos del proyecto con la máquina del dev.

    - REPOS del proyecto (`projects/<p>/config.py`): {alias: ruta}. Las rutas relativas se
      resuelven contra REPOS_ROOT (config_local gana sobre el proyecto); `~` se expande.
    - REPOS_OVERRIDES de config_local: {alias: ruta} pisa rutas puntuales del proyecto.
    - Compatibilidad: si el proyecto no define REPOS y config_local sí, se usa el esquema
      viejo tal cual (REPOS_SOURCE="local"; `minka doctor` avisa la deprecación).

    Devuelve (REPOS resuelto, origen) con origen en {"project", "local", "none"}. Los 11
    consumidores siguen leyendo `config.REPOS`: aquí termina la resolución.
    """
    project_repos = dict(project_values.get("REPOS") or {})
    local_repos = dict(local_values.get("REPOS") or {})
    root = local_values.get("REPOS_ROOT") or project_values.get("REPOS_ROOT")
    overrides = dict(local_values.get("REPOS_OVERRIDES") or {})

    if project_repos:
        base, source = project_repos, "project"
    elif local_repos:
        base, source = local_repos, "local"
    else:
        return {}, "none"

    resolved: dict[str, str] = {}
    for alias, path in base.items():
        raw = overrides.get(alias, path)
        if not raw:
            resolved[alias] = ""
            continue
        p = Path(str(raw)).expanduser()
        if not p.is_absolute() and root:
            p = Path(str(root)).expanduser() / p
        resolved[alias] = str(p)
    return resolved, source


def load_config(
    project: str | None = None, projects_dir: Path | None = None, *, tolerate_missing_default: bool = False
) -> SimpleNamespace:
    """`tolerate_missing_default`: si DEFAULT_PROJECT apunta a un proyecto que no existe, carga sin
    proyecto en vez de fallar. Solo lo usa la carga al importar, para que `--help`, `init` y `new`
    arranquen; quien después pide ese proyecto recibe el FileNotFoundError con el mensaje claro."""
    values = _uppercase_vars(_base)

    # Overrides locales del dev (opcional, no versionado). Se leen primero
    # para conocer DEFAULT_PROJECT, pero se aplican al final (última palabra).
    # Sin config_local.py se usan los defaults. Es válido para --help.
    local_values = _load_local_vars(_base.DATA_DIR)

    # Ruta de proyectos: argumento > config_local > config.py. Se resuelve en cada
    # llamada (set_project incluido), nunca al importar.
    projects_dir = Path(projects_dir or local_values.get("PROJECTS_DIR", _base.PROJECTS_DIR))

    # Capa proyecto: explícito > DEFAULT_PROJECT local > ninguno (solo global).
    default = local_values.get("DEFAULT_PROJECT")
    if project is None:
        project = default
    project_values: dict = {}
    if project:
        try:
            project_values = _load_project_vars(project, projects_dir)
        except FileNotFoundError:
            if project != default:
                raise
            if not tolerate_missing_default:
                raise FileNotFoundError(
                    f"DEFAULT_PROJECT='{project}' no existe en {projects_dir}; usa `{_base.APP_NAME} new {project}` "
                    "o corrige config_local.py."
                ) from None
            project = None
        values.update(project_values)

    values.update(local_values)
    values["PROJECTS_DIR"] = projects_dir
    # Persona: solo la capa del usuario (<DATA_DIR>/persona.py); ni el proyecto ni config_local la pisan.
    values["PERSONA"] = _load_persona_vars(_base.DATA_DIR)
    # REPOS vive en el proyecto; config_local solo aporta la raíz y overrides por alias.
    values["REPOS"], values["REPOS_SOURCE"] = resolve_repos(project_values, local_values)

    # USE_BEDROCK se deriva de LLM_BACKEND DESPUÉS del merge: si config_local
    # fija el backend, deja de depender de variables del shell. Sin LLM_BACKEND,
    # se infiere Bedrock si hay AWS_PROFILE (config_local o entorno) y se marca
    # BACKEND_INFERRED para que build_llm_client lo avise.
    backend = (values.get("LLM_BACKEND") or "").strip().lower()
    if backend:
        values["USE_BEDROCK"] = backend == "bedrock"
        values["BACKEND_INFERRED"] = False
    else:
        inferred = bool(local_values.get("AWS_PROFILE") or os.getenv("AWS_PROFILE"))
        values["USE_BEDROCK"] = inferred
        values["BACKEND_INFERRED"] = inferred

    ns = SimpleNamespace(**values)
    ns.ACTIVE_PROJECT = project  # None = sin proyecto (defaults globales)

    # Adjunta helpers (funciones, no constantes) que los módulos necesitan a
    # través de `config`. _uppercase_vars solo copia MAYÚSCULAS, así que las
    # funciones del módulo base se exponen aquí explícitamente.
    if hasattr(_base, "get_aws_session"):
        ns.get_aws_session = _base.get_aws_session

    return ns


# Objeto de configuración compartido por todo el sistema.
config = load_config(tolerate_missing_default=True)


def set_project(project: str) -> None:
    """Recarga la config con otro proyecto, mutando `config` IN PLACE para
    que todos los módulos que ya hicieron `from config_loader import config`
    vean los valores nuevos (comparten la referencia al namespace)."""
    new = load_config(project)
    config.__dict__.clear()
    config.__dict__.update(new.__dict__)
