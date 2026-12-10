"""0.8.6 — respuesta fija del saludo (ruta small_talk del modo guiado, router.small_talk_reply): lista solo los
agentes alcanzables (meta solo con META_AGENT_ENABLED) y remite a /ayuda. Solo cambia el texto: los patrones que
disparan la ruta y el enrutamiento no. Sin modelo ($0.00)."""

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
SALUDO = (
    "¡Hola! Soy minka. Pídeme una tarea concreta (analizar, revisar, depurar, documentar o desarrollar). "
    "Agentes disponibles: architecture, development, pr_review, debug, report. "
    "Para ver qué puedes hacer en este proyecto usa /ayuda."
)
ALCANZABLES = ("architecture_agent", "development_agent", "pr_review_agent", "debug_agent", "report_agent")
SALUDOS = ("hola", "Hola!", "¡Buenos días!", "Gracias!", "ok")


@pytest.mark.parametrize("texto", SALUDOS)
def test_saludo_en_guiado_devuelve_el_texto_nuevo_sin_agente_y_a_costo_cero(world, texto):  # noqa: F811
    o = world.orch
    assert o.mode == minga.MODE_GUIDED and getattr(config, "META_AGENT_ENABLED", False) is False
    assert o.run(texto) == SALUDO
    assert world.client.requests == []  # no llama al modelo
    assert o.last_router == "small_talk" and o.last_plan == []  # misma ruta de siempre, sin agente
    record = o.last_run_record
    assert record["router"] == "small_talk" and record["plan"] == [] and not record["cost_usd"]
    assert not any((record.get("tokens") or {}).get(k) for k in ("input_tokens", "output_tokens"))
    assert o.session_usd == 0.0


def test_el_saludo_no_menciona_meta_y_cierra_remitiendo_a_ayuda():
    assert router.small_talk_reply("hola", AGENT_NAMES) == SALUDO
    assert "meta" not in SALUDO.lower()
    assert SALUDO.endswith("Para ver qué puedes hacer en este proyecto usa /ayuda.") and "\n" not in SALUDO
    assert set(_COMMAND_RE.findall(SALUDO)) == {"/ayuda"} <= _repl_commands()
    assert "--" not in SALUDO and "`" not in SALUDO


def test_lista_exactamente_los_agentes_alcanzables(world):  # noqa: F811
    listados = SALUDO.split("Agentes disponibles: ")[1].split(". ")[0].split(", ")
    assert tuple(f"{n}_agent" for n in listados) == ALCANZABLES == tuple(n for n in AGENT_NAMES if n != "meta_agent")
    o = world.orch
    for name in ALCANZABLES:  # el registro los crea sin gate
        assert o._get_agent(name).name == name
    with pytest.raises(NotImplementedError):  # meta existe en el registro pero no se puede crear sin el flag
        o._get_agent("meta_agent")


def test_con_el_flag_activo_meta_vuelve_a_la_lista(monkeypatch):
    monkeypatch.setattr(config, "META_AGENT_ENABLED", True)
    reply = router.small_talk_reply("hola", AGENT_NAMES)
    assert "Agentes disponibles: architecture, development, pr_review, debug, report, meta. " in reply
    assert reply.endswith("usa /ayuda.")


def test_el_enrutamiento_no_cambia():
    for texto in SALUDOS:
        decision = router.local_decision(texto, [], AGENT_NAMES, {})
        assert decision.router == "small_talk" and decision.reply == SALUDO and decision.confidence == "alta"
    for pedido in ("hola, analiza X", "¿dónde se resuelve el token?", "analiza el flujo de pagos"):
        assert router.small_talk_reply(pedido, AGENT_NAMES) is None  # lo que no era saludo sigue sin serlo
    meta = router.local_decision("¿qué eres?", [], AGENT_NAMES, {})
    assert meta.router == "meta" and meta.reply != SALUDO  # la ruta meta es otra y no se tocó


def test_huellas_intactas():
    baseline.reset_cache()
    motor = (ROOT / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    assert baseline.compute_minga_hash() == "3fe7f95c1761"


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_085(world, tmp_path, monkeypatch):  # noqa: F811
    # Los escenarios no incluyen un saludo suelto: mismos hashes que 0.8.5, que vienen de 0.6.0.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)
