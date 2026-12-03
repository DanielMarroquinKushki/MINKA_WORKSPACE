"""0.2.32 — reglas locales nuevas de router.py: fallo descrito con palabras (6+) → debug directo; logs de AWS/CloudWatch
sin código citado → respuesta fija a $0. Catorce frases sintéticas (sin nombres reales) con la tabla esperada. El planner
LLM queda interceptado: cualquier llamada falla la prueba."""

from __future__ import annotations

import os
import subprocess

import pytest

from minka.config_loader import config
from minka.core.orchestrator import planner, router
from minka.core.orchestrator import response_profile as rp

AG = ("architecture_agent", "development_agent", "debug_agent", "pr_review_agent", "report_agent")
ESPERADO = [  # frase → (ruta, agente, perfil)
    ("hola", "small_talk", "sin agente", "—"),
    ("¿dónde se resuelve el token del comercio en el gateway?", "info_direct", "architecture", "breve"),
    ("el servicio de pagos falla con nil pointer al construir la respuesta", "failure_direct", "debug", "completo"),
    ("implementa un reintento en gateway/sender.go cuando el host responde 408", "keyword", "development", "completo"),
    ("revisa el diff de la rama feature/reintentos", "keyword", "pr_review", "completo"),
    ("genera un reporte del flujo de compra", "keyword", "architecture", "decision"),
    ("¿qué hicimos?", "state", "sin agente", "—"),
    ("arregla eso", "ambiguous", "sin agente", "—"),
    ("¿qué hace sender.go?", "info_direct", "architecture", "breve"),
    ("necesito entender cómo funciona el flujo completo de anulación desde que llega el request hasta que se persiste "
     "la respuesta en la tabla de transacciones", "info_direct", "architecture", "breve"),
    ("cómo funciona el cifrado del PIN", "info_direct", "architecture", "breve"),
    ("revísalo", "ambiguous", "sin agente", "—"),
    ("validar los logs desde aws", "aws_logs", "sin agente", "—"),
    ("el servicio falla con timeout al confirmar la compra", "failure_direct", "debug", "completo"),
]


@pytest.fixture
def repos(tmp_path, monkeypatch):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    out = {}
    for alias in ("pos", "hsm"):
        path = tmp_path / alias
        path.mkdir()
        (path / "a.go").write_text("package a\n")
        subprocess.run(["git", "init", "-q", str(path)], check=True, env=env)
        subprocess.run(["git", "-C", str(path), "add", "."], check=True, env=env)
        subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True, env=env)
        out[alias] = str(path)
    monkeypatch.setattr(config, "REPOS", out, raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    monkeypatch.setattr(config, "RENDER_ACTIVE", False, raising=False)
    monkeypatch.setattr(config, "REPORT_VIA_AGENT", False, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda *a, **k: pytest.fail("el planner LLM no debe llamarse"))
    return out


def _decide(frase: str, repos: dict, turns: list | None = None):
    d = router.local_decision(frase, turns or [], AG, repos)
    if d is None:
        d = router.plan_decision(frase, "", False, turns or [], repos)
    agent = d.agents[0] if d.agents else None
    perfil = "—" if agent is None else ((d.steps[0].get("profile") if d.steps else None) or rp.profile_for(d.router, agent, plan_agents=d.agents))
    return d, (agent or "sin agente").removesuffix("_agent"), perfil


def test_tabla_de_14_frases_sin_llamar_al_modelo(repos):
    for frase, ruta, agente, perfil in ESPERADO:
        d, got_agent, got_perfil = _decide(frase, repos)
        assert (d.router, got_agent, got_perfil) == (ruta, agente, perfil), frase
        assert d.usage is None, frase  # $0.00: sin planner LLM


def test_fallo_descrito_limites(repos):
    d, agente, _ = _decide("el servicio falla con timeout al confirmar la compra", repos)
    assert d.router == "failure_direct" and agente == "debug" and d.reply is None
    assert _decide("la compra falla con timeout", repos)[0].router == "ambiguous"  # 5 palabras: como hoy
    assert _decide("la compra falla con timeout hoy", repos)[0].router == "failure_direct"  # 6 palabras
    assert _decide("corrige la compra que falla con timeout al confirmar", repos)[0].router == "ambiguous"  # verbo de escritura: como hoy
    d2, agente2, _ = _decide("falla el reintento en gateway/sender.go al confirmar la compra", repos)
    assert d2.router == "keyword" and agente2 == "debug"  # con código: ruta de hoy (planner → debug)
    assert _decide("configura el timeout del servicio de pagos del gateway", repos)[0].router != "failure_direct"
    assert not router.is_ambiguous("el servicio de pagos falla con nil pointer al construir la respuesta", repos)
    assert router.is_ambiguous("la compra falla con timeout", repos)


def test_logs_de_aws_respuesta_fija_salvo_codigo_citado(repos):
    for frase in ("validar los logs desde aws", "revisa el log group del servicio de pagos",
                  "¿qué dicen los logs de aws del gateway?", "lee cloudwatch del último despliegue"):
        d, agente, _ = _decide(frase, repos)
        assert d.router == "aws_logs" and agente == "sin agente" and d.reply == router.AWS_LOGS_REPLY, frase
        assert d.usage is None and d.agents == []
    assert router.AWS_LOGS_REPLY.count("\n") == 2  # tres líneas
    for texto in ("no accede a AWS ni a CloudWatch", "enmascara los datos de tarjeta", "citando el archivo o la función"):
        assert texto in router.AWS_LOGS_REPLY
    # Con archivo o función citados sigue su ruta de hoy.
    con_codigo = _decide("¿qué escribe gateway/sender.go en cloudwatch?", repos)[0]
    assert con_codigo.router != "aws_logs"
    assert _decide("desde aws despliega el servicio", repos)[0].router != "aws_logs"  # "desde aws" sin logs no activa
    assert router.LOCAL_RULES.index("aws_logs") < router.LOCAL_RULES.index("failure_direct") < router.LOCAL_RULES.index("ambiguous")
    assert "debug_agent" in AG and "meta_agent" not in router.LOCAL_RULES
