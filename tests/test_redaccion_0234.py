"""0.2.34 — el pedido y el historial se redactan antes de viajar al modelo; en modo render la respuesta pasa por
`redact_for_screen`; `memoria proponer` lee los turnos de la sesión viva. Cliente falso que captura cada request,
modelo simulado ($0.00), datos sintéticos construidos en runtime."""

from __future__ import annotations

import copy
import io
from types import SimpleNamespace

from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka._app import SOURCE_ENV
from minka.config_loader import config
from minka.core import baseline, render, security
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.memory.conversation_memory import ConversationMemory
from minka.core.memory.session_memory import SessionMemory

AWS_KEY = "AKIA" + "Q" * 16
PAN = "4111" + "1111" * 3  # Luhn válido (tarjeta de prueba pública)
SERIAL = "ZX9QW" + "8ER7TY6U"  # 13 alfanuméricos: forma de serial de datáfono, valor inventado
CODE = f'package terminal\n\nconst terminalID = "{SERIAL}"\n'


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return "SYSTEM"


class _noop_ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def update(self, **k):
        return None


class _Client:
    """Una sola vuelta end_turn con texto fijo; guarda cada request tal cual (lo que vería el modelo)."""

    def __init__(self, text="respuesta final"):
        self.requests, self.text, self.messages = [], text, self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
                                cache_read_input_tokens=0, cache_creation=None)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.text)],
                               usage=usage, model="m")


def _agent(monkeypatch) -> _Agent:
    agent = _Agent.__new__(_Agent)
    agent.name = "architecture_agent"
    agent.config = config
    agent.client = _Client()
    agent.memory = SessionMemory(agent_name=agent.name)
    agent.vector_memory = SimpleNamespace(search=lambda *a, **k: [], add=lambda *a, **k: None)
    agent.tools = []
    agent.knowledge = SimpleNamespace(get_relevant_context=lambda: "KB")
    agent.iteration_count, agent.max_iterations = 0, 20
    agent.last_usage = agent._empty_usage()
    monkeypatch.setattr(config, "PROMPT_CACHE_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", True, raising=False)
    monkeypatch.setattr(base_agent, "trace", lambda *a, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    monkeypatch.setattr(agent, "_log", lambda *a, **k: None)
    security.drain_stats()
    return agent


def _history_with_secrets() -> list[dict]:
    mem = ConversationMemory(max_turns=5, result_chars=1500)
    mem.add(f"revisa la llave {AWS_KEY} y la tarjeta {PAN}", ["architecture_agent"], "Revisado sin hallazgos.", True)
    return mem.as_messages()


# ---------------------------------------------------------------------------
# Hueco 1: pedido e historial
# ---------------------------------------------------------------------------


def test_pedido_e_historial_con_secretos_no_llegan_al_cliente(monkeypatch):
    agent = _agent(monkeypatch)
    history = _history_with_secrets()
    original = copy.deepcopy(history)
    agent.conversation = history
    agent.run(f"pegué este chat: key={AWS_KEY} pan {PAN}")
    (req,) = agent.client.requests
    todo = repr(req)
    assert AWS_KEY not in todo and PAN not in todo
    assert todo.count("[REDACTED:AWS_ACCESS_KEY]") == 2 and todo.count("[REDACTED:PAN]") == 2
    msgs = req["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"] == "Revisado sin hallazgos."  # el assistant no se toca
    sec = agent.last_usage["security"]
    assert sec["input_redacted"] == 4 and sec["redacted"] == {"AWS_ACCESS_KEY": 2, "PAN": 2}
    assert agent.conversation == original  # el historial compartido no se muta


def test_sin_secretos_los_mensajes_son_los_de_siempre(monkeypatch):
    agent = _agent(monkeypatch)
    mem = ConversationMemory()
    mem.add("¿dónde se resuelve el token?", ["architecture_agent"], "En el gateway.", True)
    agent.conversation = mem.as_messages()
    agent.run("¿y el reintento?")
    (req,) = agent.client.requests
    assert req["messages"] == [*mem.as_messages(), {"role": "user", "content": "¿y el reintento?"}]
    assert req["system"] == "SYSTEM\n\n---\n\nKB"
    assert agent.last_usage["security"]["input_redacted"] == 0


def test_bloques_no_texto_del_historial_quedan_intactos(monkeypatch):
    agent = _agent(monkeypatch)
    block = [{"type": "tool_result", "tool_use_id": "t1", "content": "ya redactado"}]
    assert agent._redact_history_message({"role": "user", "content": block}) == {"role": "user", "content": block}
    msg = {"role": "assistant", "content": f"eco {AWS_KEY}"}
    assert agent._redact_history_message(msg) == msg


def test_prompt_hash_calculable_y_estable():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == baseline.compute_prompt_hash()


# ---------------------------------------------------------------------------
# Hueco 2: pantalla en modo render
# ---------------------------------------------------------------------------


def _answer_from_code(tmp_path) -> str:
    f = tmp_path / "svc-api" / "terminal" / "id.go"
    f.parent.mkdir(parents=True)
    f.write_text(CODE, encoding="utf-8")
    line = f.read_text(encoding="utf-8").splitlines()[2]
    return f"## Conclusión\nEl terminal se fija en svc-api/terminal/id.go:3: `{line.strip()}`.\n"


def _printed(text: str, *, render_mode: bool) -> str:
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=render_mode, width=120, color_system=None)
    render.print_response(text, console, render=render_mode)
    return buf.getvalue()


def test_modo_render_redacta_el_serial_que_viene_del_codigo(tmp_path):
    answer = _answer_from_code(tmp_path)
    assert SERIAL in answer
    out = _printed(answer, render_mode=True)
    assert SERIAL not in out and "[REDACTED:SERIAL]" in out


def test_modo_crudo_byte_identico_a_print_result(tmp_path):
    answer = _answer_from_code(tmp_path)
    buf = io.StringIO()
    render.print_result(answer, Console(file=buf, width=120, color_system=None), render=False)
    out = _printed(answer, render_mode=False)
    assert out == buf.getvalue() and SERIAL in out


class _FakeOrch:
    def __init__(self, text):
        self.text = text
        self.memory = []
        self.last_run_record = {}
        self.last_run_ok = True

    def run(self, task, **kwargs):
        return self.text


def _cli(monkeypatch, tmp_path, answer, *args):
    monkeypatch.setattr(minka_main, "_require_llm_backend", lambda: None)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: _FakeOrch(answer))
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return CliRunner().invoke(minka_main.app, ["analiza el terminal", *args])


def test_cli_crudo_quiet_y_bridge_sin_capa_de_pantalla(monkeypatch, tmp_path):
    answer = _answer_from_code(tmp_path)
    outputs = []
    for args in ((), ("--quiet",), ("--plain",)):
        result = _cli(monkeypatch, tmp_path, answer, *args)
        assert result.exit_code == 0, result.output
        outputs.append(result.output)
    monkeypatch.setenv(SOURCE_ENV, "bridge")
    result = _cli(monkeypatch, tmp_path, answer, "--quiet")
    assert result.exit_code == 0, result.output
    outputs.append(result.output)
    flat_answer = " ".join(answer.split())
    for out in outputs:  # la consola de la CLI corta a 80 columnas: se compara con espacios normalizados
        assert flat_answer in " ".join(out.split()) and SERIAL in out and "[REDACTED" not in out


# ---------------------------------------------------------------------------
# Bug de memoria: `memoria proponer` lee la sesión viva
# ---------------------------------------------------------------------------


def _memoria_world(tmp_path, monkeypatch):
    for key, value in (("PROJECTS_DIR", tmp_path / "projects"), ("ACTIVE_PROJECT", "demo"),
                       ("MEMORIA_ENABLED", True), ("PRIVATE_MODE", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    seen: dict = {}

    def fake_propose(cfg, project, turns, index):
        seen.update(project=project, turns=list(turns), index=index)
        return []

    monkeypatch.setattr("minka.core.memory.memoria.propose_from_turns", fake_propose)
    return seen


def test_proponer_ve_los_turnos_de_la_sesion_viva(tmp_path, monkeypatch):
    seen = _memoria_world(tmp_path, monkeypatch)
    turns = [SimpleNamespace(request=f"p{i}", agents=["architecture_agent"], result="r", useful=True) for i in range(3)]
    orch = SimpleNamespace(memory=SimpleNamespace(turns=turns), _citation_index=lambda: "IDX")
    monkeypatch.setitem(minka_main._LIVE_SESSION, "orchestrator", orch)
    result = CliRunner().invoke(minka_main.app, ["memoria", "proponer"])
    assert result.exit_code == 0, result.output
    assert "(3 turno(s) revisados)" in result.output
    assert seen["turns"] == turns and seen["index"] == "IDX" and seen["project"] == "demo"


def test_proponer_sin_sesion_viva_lo_dice_y_no_genera(tmp_path, monkeypatch):
    seen = _memoria_world(tmp_path, monkeypatch)
    monkeypatch.setattr(minka_main, "_LIVE_SESSION", {})
    result = CliRunner().invoke(minka_main.app, ["memoria", "proponer"])
    assert result.exit_code == 0, result.output
    assert minka_main.NO_LIVE_SESSION_MSG in " ".join(result.output.split()) and seen == {}


def test_el_repl_registra_su_orquestador_y_lo_suelta_al_cerrar(tmp_path, monkeypatch):
    monkeypatch.setattr(minka_main, "_LIVE_SESSION", {})
    fake = _FakeOrch("ok")
    at_exit: list = []
    monkeypatch.setattr(minka_main, "_require_llm_backend", lambda: None)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: fake)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(minka_main, "_propose_memory_on_exit",
                        lambda o: at_exit.append(minka_main._LIVE_SESSION.get("orchestrator")))
    result = CliRunner().invoke(minka_main.app, [], input="salir\n")
    assert result.exit_code == 0, result.output
    assert at_exit == [fake] and minka_main._LIVE_SESSION == {}


# ---------------------------------------------------------------------------
# Planner y memoria vectorial: misma redacción hacia el modelo
# ---------------------------------------------------------------------------


class _PlannerClient:
    """Cliente del planner: guarda cada request y devuelve un plan de un paso por tool_use."""

    def __init__(self):
        self.requests, self.messages = [], self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        block = SimpleNamespace(type="tool_use", name="submit_plan",
                                input={"steps": [{"agent": "architecture_agent", "task": "revisar el flujo"}]})
        return SimpleNamespace(content=[block], stop_reason="tool_use", usage=None)


class _PlanAgent:
    def __init__(self, name):
        self.name, self.tasks = name, []
        self.last_usage = {"agent": name, "requests": 0}

    def run(self, task):
        self.tasks.append(task)
        return "Revisado en internal/x.go:1."


def test_pedido_e_historial_que_pasan_por_el_planner_llegan_redactados(tmp_path, monkeypatch):
    from minka.core.orchestrator import planner
    from minka.core.orchestrator.orchestrator import Orchestrator

    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("CITATION_CHECK_ENABLED", False), ("REPOS", {}),
                       ("SESSION_MAX_USD", 100.0), ("SECRET_REDACTION_ENABLED", True), ("PLANNER_SKIP_INFO", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    client = _PlannerClient()
    monkeypatch.setattr(base_agent, "build_llm_client", lambda: client)
    monkeypatch.setattr(base_agent, "resolve_model_id", lambda m: m)
    monkeypatch.setattr(planner, "load_system_prompt", lambda name: "prompt")
    orch = Orchestrator()
    orch.route_medians_fn = lambda: {}
    agents: dict = {}
    monkeypatch.setattr(orch, "_get_agent", lambda name: agents.setdefault(name, _PlanAgent(name)))
    monkeypatch.setattr(orch, "_stderr", SimpleNamespace(print=lambda *a, **k: None))
    orch.memory.add(f"antes pegué la llave {AWS_KEY}", ["architecture_agent"], "Revisado en internal/x.go:1.", True)
    orch.run(f"analiza el flujo de pagos y genera un reporte de riesgos con pan {PAN} y llave {AWS_KEY}")
    assert orch.last_router == "llm" and len(client.requests) == 1
    todo = repr(client.requests[0]["messages"])
    assert AWS_KEY not in todo and PAN not in todo
    assert "[REDACTED:PAN]" in todo and todo.count("[REDACTED:AWS_ACCESS_KEY]") == 2  # pedido + historial


def test_planner_sin_secretos_mensajes_de_siempre():
    from minka.core.orchestrator.planner import CONTEXT_LABEL, _planner_messages

    assert _planner_messages("analiza X", "") == [{"role": "user", "content": "analiza X"}]
    assert _planner_messages("analiza X", "[Turno 1] Dev: algo")[0]["content"][0]["text"] == f"{CONTEXT_LABEL}\n[Turno 1] Dev: algo"


def test_memoria_vectorial_recibe_el_pedido_redactado(monkeypatch):
    agent = _agent(monkeypatch)
    seen: list = []
    agent.vector_memory = SimpleNamespace(search=lambda q, **k: seen.append(q) or [],
                                          add=lambda text, **k: seen.append(text))
    monkeypatch.setattr(config, "VECTOR_MEMORY_ENABLED", True, raising=False)
    agent.run(f"revisa {AWS_KEY} y {PAN}")
    assert len(seen) == 2 and all(AWS_KEY not in s and PAN not in s for s in seen)
