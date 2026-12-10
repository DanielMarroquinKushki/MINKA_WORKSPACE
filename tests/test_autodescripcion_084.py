"""0.8.4 — autodescripción: docs/minka.md (guía de la herramienta, fuera del knowledge de los proyectos) y una frase en
el prompt de Minga para que no invente qué es minka y remita a /ayuda o a la guía. El prompt_hash del guiado no se
mueve; la huella de Minga cambia a propósito (3fe7f95c1761). Modelo simulado ($0.00)."""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from pathlib import Path

from minka import config as defaults
from minka import main as minka_main
from minka.config_loader import config
from minka.core import baseline, minga, shell, sin_modelo
from minka.core.prompts.minga_prompt import MINGA_SYSTEM_PROMPT
from test_minga_040 import _free, world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

ROOT = Path(__file__).parents[1]
GUIA = ROOT / "docs" / "minka.md"
FRASE = ("- Si te preguntan qué es minka, cuáles son sus modos o qué puede hacer, no lo inventes: remite a /ayuda o a la "
         "guía docs/minka.md.")
MINGA_HASH, MINGA_HASH_ANTERIOR = "3fe7f95c1761", "1326b8d6cd35"
RESPUESTA = "Soy Minga, el modo libre de minka. Para ver qué puede hacer minka usa /ayuda; la guía completa está en docs/minka.md."
_COMMAND_RE = re.compile(r"(?<![\w.>/])/[a-zñ]+\b")


def _repl_commands() -> set[str]:
    """Comandos que el REPL atiende de verdad: las ramas `low == "/x"` del bucle más los de coste cero."""
    source = inspect.getsource(minka_main)
    return set(re.findall(r'low == "(/[a-zñ]+)"', source)) | set(sin_modelo.COMMANDS)


def test_que_eres_en_modo_libre_remite_a_ayuda_y_a_la_guia_sin_inventar(world):  # noqa: F811
    world.client.text = RESPUESTA
    o = _free(world)
    assert o.run("¿qué eres?") == RESPUESTA  # corta y sin alterar: nada la reescribe ni le añade secciones
    (req,) = world.client.requests  # una sola llamada, sin router ni planner
    assert req["model"] == minga.model_name() and req["system"].startswith(MINGA_SYSTEM_PROMPT)
    assert FRASE in req["system"].splitlines()  # el system es el prompt de Minga (más el knowledge del proyecto)
    assert o.last_plan == [minga.FREE_AGENT] and o.last_run_record.get("minga_hash") == MINGA_HASH
    assert len(RESPUESTA) < 160 and RESPUESTA.index("/ayuda") < RESPUESTA.index("docs/minka.md")


def test_la_frase_es_una_sola_y_manda_primero_a_ayuda():
    lines = MINGA_SYSTEM_PROMPT.splitlines()
    assert lines.count(FRASE) == 1 and MINGA_SYSTEM_PROMPT.count("docs/minka.md") == 1
    assert FRASE.index("/ayuda") < FRASE.index("docs/minka.md")  # /ayuda funciona siempre; la guía está en el repo
    como = lines[lines.index("## Cómo trabajas") + 1:lines.index("## Lo que nunca haces")]
    assert [ln for ln in como if ln][-1] == FRASE  # última viñeta de "Cómo trabajas"
    sin_frase = [ln for ln in lines if ln != FRASE]
    assert len(sin_frase) == len(lines) - 1 and sin_frase[0].startswith("Eres Minga")  # el resto del prompt, intacto


def test_la_guia_existe_y_lista_exactamente_los_comandos_del_repl():
    text = GUIA.read_text(encoding="utf-8")
    documentados = set(_COMMAND_RE.findall(text))
    assert documentados == _repl_commands()  # ni falta uno ni se inventa otro
    assert len(documentados) == 16 and documentados == set(shell.SHORTCUTS.split()) | {"/buscar", "/grep", "/leer"}
    for seccion in ("## Qué es", "## Dos modos", "## Topes blandos", "## Comandos del REPL", "## Persona",
                    "## Memoria y retomar", "## Seguridad"):
        assert seccion in text, seccion
    for texto in ("/modo libre", "/modo guiado", "MINKA_PRIVATE=1", "minka memoria revisar", "↩ Retomando la sesión del"):
        assert texto in text, texto
    assert "minga:" not in text.lower() and len(text.splitlines()) < 120  # breve


def test_la_guia_es_fiel_a_los_valores_por_defecto_y_al_changelog():
    text = GUIA.read_text(encoding="utf-8")
    for nombre, mostrado in (("SESSION_MAX_USD", "5.00 USD"), ("MINGA_SESSION_MAX_USD", "10.00 USD"), ("BURST_N", "3"),
                             ("BURST_GAP_SECONDS", "5 s"), ("ESTIMATE_CONFIRM_USD", "0.50 USD"),
                             ("DAILY_MAX_USD", "20.00 USD"), ("MEMORIA_MAX_PROPUESTAS", "5"), ("MEMORIA_KEEP_DAYS", "30")):
        valor = getattr(defaults, nombre)
        assert f"`{nombre}` ({mostrado}" in text, nombre
        assert float(mostrado.split()[0]) == float(valor), nombre  # el número de la guía es el de config.py
    for campo, valores in (("TONO", ("directo", "neutral")), ("PROFUNDIDAD", ("breve", "normal", "detallado")),
                           ("RIESGO", ("conservador", "equilibrado", "atrevido"))):
        assert f"`{campo}`" in text and all(v in text for v in valores)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.MULTILINE).group(1)
    # Sin literal: la guía y el changelog deben nombrar la versión vigente de pyproject.toml en cada versión nueva.
    assert re.fullmatch(r"\d+\.\d+\.\d+", version) and re.findall(r"\(versión (\d+\.\d+\.\d+)\)", text) == [version]
    assert changelog.splitlines()[2].startswith(f"## {version} ")
    for hito in ("/tokens", "/adjuntar", "/importar", "/persona", "/modo"):  # cada comando tardío está en el changelog
        assert hito in changelog and hito in text


def test_la_guia_no_entra_al_knowledge_de_ningun_proyecto(tmp_path):
    assert GUIA.parent == ROOT / "docs" and "knowledge" not in GUIA.relative_to(ROOT).parts
    assert not list((ROOT / "src").rglob("minka.md"))  # tampoco viaja en el paquete ni en su knowledge
    projects = Path(config.PROJECTS_DIR)
    assert not (projects.is_dir() and list(projects.rglob("minka.md")))
    assert "no forma parte del knowledge" in GUIA.read_text(encoding="utf-8")


def test_hash_del_guiado_intacto_y_huella_nueva_de_minga_estable():
    baseline.reset_cache()
    motor = (ROOT / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    nueva = baseline.compute_minga_hash()
    assert nueva == MINGA_HASH != MINGA_HASH_ANTERIOR
    baseline.reset_cache()
    assert baseline.compute_minga_hash() == nueva and baseline.minga_hash() == nueva  # estable entre cálculos
    assert f"motor: {MINGA_HASH}" in (ROOT / "CLAUDE.md").read_text(encoding="utf-8")  # registrada
    assert f"{MINGA_HASH_ANTERIOR} a {MINGA_HASH}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_083(world, tmp_path, monkeypatch):  # noqa: F811
    # 0.8.3 (git archive 26b5f7f) da estos mismos hashes, que vienen de 0.6.0: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)
