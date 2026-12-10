"""0.8.5 — respuesta fija de "¿qué eres?" (ruta meta del modo guiado, router.meta_reply): al día, breve, sin listar
agentes y remitiendo a /ayuda y a docs/minka.md. Solo cambia el texto: las frases que disparan la ruta y el
enrutamiento no. Sin modelo ($0.00)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from minka.config_loader import config
from minka.core import baseline, minga
from minka.core.orchestrator import router
from minka.core.orchestrator.orchestrator import AGENT_NAMES
from test_autodescripcion_084 import _COMMAND_RE, _repl_commands
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

ROOT = Path(__file__).parents[1]
RESPUESTA = (
    "Soy minka: respondo sobre tu código con citas archivo:línea comprobadas contra los repos del proyecto. "
    "Tengo dos modos: guiado (por defecto; un router elige el agente que atiende cada pedido) y libre "
    "(conversación directa con Minga, que solo lee y busca). En el REPL se cambia con /modo libre o /modo guiado. "
    "Para ver qué puedes hacer en este proyecto usa /ayuda; la guía completa está en docs/minka.md."
)
PREGUNTAS = ("¿qué eres?", "¿Quién eres?", "¿qué puedes hacer?", "¿para qué sirves?", "¿cómo funcionas?",
             "¿qué agentes tienes?", "¿qué comandos hay?", "ayuda", "¿qué es minka?")


@pytest.mark.parametrize("pregunta", PREGUNTAS)
def test_que_eres_en_guiado_devuelve_la_respuesta_nueva_sin_agente_y_a_costo_cero(world, pregunta):  # noqa: F811
    o = world.orch
    assert o.mode == minga.MODE_GUIDED
    assert o.run(pregunta) == RESPUESTA
    assert world.client.requests == []  # no llama al modelo
    assert o.last_router == "meta" and o.last_plan == []  # misma ruta de siempre, sin agente
    record = o.last_run_record
    assert record["router"] == "meta" and record["plan"] == [] and not record["cost_usd"]
    assert not any((record.get("tokens") or {}).get(k) for k in ("input_tokens", "output_tokens"))
    assert o.session_usd == 0.0


def test_la_respuesta_dice_que_es_los_dos_modos_y_remite_primero_a_ayuda():
    assert router.meta_reply("¿qué eres?", AGENT_NAMES) == RESPUESTA
    assert RESPUESTA.startswith("Soy minka: ") and "guiado" in RESPUESTA and "libre" in RESPUESTA
    assert "/modo libre" in RESPUESTA and "/modo guiado" in RESPUESTA
    assert RESPUESTA.index("/ayuda") < RESPUESTA.index("docs/minka.md") and (ROOT / "docs" / "minka.md").is_file()
    assert len(RESPUESTA) < 450 and "\n" not in RESPUESTA  # breve, un solo párrafo


def test_no_menciona_agentes_ni_comandos_o_flags_que_no_existan():
    lower = RESPUESTA.lower()
    for agente in AGENT_NAMES:  # ninguno listado; en particular meta, que no es alcanzable por defecto
        corto = agente.removesuffix("_agent")
        assert corto not in lower.replace("minka", ""), corto
    assert getattr(config, "META_AGENT_ENABLED", False) is False and "agentes:" not in lower
    assert set(_COMMAND_RE.findall(RESPUESTA)) == {"/modo", "/ayuda"} <= _repl_commands()
    assert "--" not in RESPUESTA and "`" not in RESPUESTA  # ni flags ni subcomandos
    assert router.meta_reply("¿qué eres?", ()) == RESPUESTA  # no depende de la lista de agentes


def test_el_enrutamiento_no_cambia():
    assert router._META_PHRASES == (
        r"^(que|quien) eres", r"que (puedes|sabes) hacer", r"como (funcionas|te uso|se usa)",
        r"que agentes (tienes|hay)", r"para que sirves", r"^(ayuda|help)$", r"que comandos",
        r"(que es|como funciona) minka",
    )
    decision = router.local_decision("hola, ¿qué puedes hacer?", [], AGENT_NAMES, {"pos": "/tmp/pos"})
    assert decision.router == "meta" and decision.reply == RESPUESTA and decision.confidence == "alta"
    for pedido in ("¿dónde se resuelve el token?", "analiza el flujo de pagos"):
        assert router.meta_reply(pedido, AGENT_NAMES) is None  # lo que no era meta sigue sin serlo
    saludo = router.local_decision("hola", [], AGENT_NAMES, {})
    assert saludo.router == "small_talk" and saludo.reply != RESPUESTA  # el saludo es otra ruta y no se tocó


def test_en_modo_libre_la_pregunta_sigue_yendo_a_minga(world):  # noqa: F811
    world.orch.mode = minga.MODE_FREE
    assert world.orch.run("¿qué eres?") == world.client.text != RESPUESTA
    assert len(world.client.requests) == 1  # libre no pasa por la ruta meta


def test_huellas_intactas():
    baseline.reset_cache()
    motor = (ROOT / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    assert baseline.compute_minga_hash() == "3fe7f95c1761"


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_084(world, tmp_path, monkeypatch):  # noqa: F811
    # 0.8.4 (git archive 46fe8ef) da estos mismos hashes, que vienen de 0.6.0: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)
