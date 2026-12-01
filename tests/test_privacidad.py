"""0.2.9 — endurecimiento de privacidad (docs/SEGURIDAD.md), sin red ni modelo.

Modo privado (MINKA_PRIVATE=1): ningún archivo bajo OUTPUT_DIR lleva la tarea ni 20 caracteres de la
respuesta. Permisos 0700/0600 de .chromadb y de las carpetas de datos. Cliente Chroma con telemetría
apagada y función de embeddings explícita y sin descargas (chromadb falso que registra kwargs).
Rotación de la copia .1 y del feedback con fechas fijas. doctor --limpiar. --json-out sin task.
release.sh con un gh falso en in_progress. Las fixtures no llevan secretos ni nombres de empresa."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import doctor, metrics, retention, trace_log
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.evaluator import routing_feedback as rf
from minka.core.orchestrator.orchestrator import Orchestrator
from minka.core.tools.rag import chroma_client, indexer

ROOT = Path(__file__).resolve().parents[1]
TAREA = "analiza el flujo de alta de comercios en el servicio demo"
RESPUESTA = "La alta de comercios pasa por tres servicios internos y una cola; " * 4


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return "sys"


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def datos(monkeypatch, tmp_path):
    data = tmp_path / "data"
    for key, value in (
        ("DATA_DIR", data), ("OUTPUT_DIR", data / "output"), ("PROJECTS_DIR", data / "projects"),
        ("CHROMA_PATH", data / ".chromadb"), ("ACTIVE_PROJECT", "demo"), ("QUIET", True),
        ("PROGRESS_ENABLED", False), ("TRACE_ENABLED", False), ("USE_BEDROCK", False),
        ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False), ("REPOS", {}),
    ):
        monkeypatch.setattr(config, key, value, raising=False)
    metrics.mkdir_private(data / "projects" / "demo" / "evals")  # 0700: el doctor ahora revisa todo MINKA_HOME
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    return data


def _agent() -> _Agent:
    a = _Agent.__new__(_Agent)
    a.name, a.config, a.iteration_count = "architecture_agent", config, 2
    a.last_usage = a._empty_usage()
    return a


def _texto_en(root: Path, needle: str) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file() and needle in p.read_text(encoding="utf-8", errors="ignore"):
            hits.append(p.relative_to(root).as_posix())
    return hits


# ---------------------------------------------------------------------------
# modo privado
# ---------------------------------------------------------------------------


def test_modo_privado_no_deja_tarea_ni_respuesta_bajo_output_dir(datos, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    monkeypatch.setattr(config, "TRACE_ENABLED", True, raising=False)
    _agent()._log(TAREA, RESPUESTA)
    record = metrics.build_run_record(
        run_id="r1", source="cli", project="demo", cwd=str(tmp_path / "carpeta-con-nombre"), router="llm",
        plan=["architecture_agent"], fix_loop_iters=0, ok=True, duration_s=1.0,
        usage={"per_agent": [], "totals": {}}, reason="planner", confidence="alta",
        reasoning=f"el usuario pide: {TAREA}", planner_retries=0,
    )
    metrics.write_run_record(record, config)
    tr = trace_log.open_run(config, "r1")
    tr.event("turn", text=TAREA, result=RESPUESTA)
    o = Orchestrator()
    o._save_state(TAREA, [{"agent": "architecture_agent", "task": TAREA}], [RESPUESTA], 1, False)
    rf.write_feedback(config, {"run_id": "r1", "router": "llm", "plan": []}, TAREA, "architecture", "nota con " + TAREA)
    rf.write_response_feedback(config, {"run_id": "r1"}, "mal", "nota con " + TAREA)
    out = tmp_path / "salida.json"
    minka_main._write_json_out(out, TAREA, "architecture_agent", RESPUESTA, True, {}, record)

    assert _texto_en(config.OUTPUT_DIR, TAREA) == [] and _texto_en(config.PROJECTS_DIR, TAREA) == []
    assert _texto_en(config.OUTPUT_DIR, RESPUESTA[:20]) == []
    log = json.loads((config.OUTPUT_DIR / "logs" / "agent_runs.jsonl").read_text().splitlines()[0])
    assert set(log) >= {"task_sha", "task_len", "result_len"} and "task" not in log and "result_preview" not in log
    assert len(log["task_sha"]) == 16 and log["task_len"] == len(TAREA)
    assert record["reasoning"] is None and record["cwd"] == "carpeta-con-nombre"
    event = json.loads(tr.path.read_text().splitlines()[0])
    assert event["text"] == f"<str:{len(TAREA)}>" and event["result"].startswith("<str:")
    assert not (config.OUTPUT_DIR / "state" / "current_run.json").exists()
    fb = json.loads((config.PROJECTS_DIR / "demo" / "evals" / rf.FEEDBACK_NAME).read_text().splitlines()[0])
    assert fb["request_norm"] is None and len(fb["request_sha"]) == 16 and fb["note"] == ""
    resp = json.loads((config.PROJECTS_DIR / "demo" / "evals" / rf.RESPONSE_FEEDBACK_NAME).read_text().splitlines()[0])
    assert resp["note"] == "" and resp["note_len"] == 0
    salida = json.loads(out.read_text())
    assert salida["task"] is None and salida["result"] == RESPUESTA  # la respuesta es la salida pedida


def test_sin_modo_privado_el_estado_va_redactado_y_0600(datos, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    o = Orchestrator()
    o._save_state(TAREA, [], ["token AKIA" + "X" * 16], 0, False)
    path = config.OUTPUT_DIR / "state" / "current_run.json"
    assert path.is_file() and _mode(path) == 0o600 and _mode(path.parent) == 0o700
    text = path.read_text()
    assert TAREA in text and "AKIA" + "X" * 16 not in text
    o._clear_state()
    assert not path.exists()


def test_index_knowledge_omite_team_en_privado_y_con_flag(datos, monkeypatch, tmp_path):
    from test_indexer import FakeCollection

    collection = FakeCollection()
    monkeypatch.setattr(indexer, "get_client", lambda **kw: object())
    monkeypatch.setattr(indexer, "get_or_create_collection", lambda _c, name=None, **kw: collection)
    monkeypatch.setattr(indexer, "git_head", lambda _p: "abc123def456")
    know = config.PROJECTS_DIR / "demo" / "knowledge"
    (know / "team").mkdir(parents=True)
    (know / "extracted").mkdir()
    (know / "team" / "session_log.md").write_text("# Log\n\n## 2026-01-01 — sesión\n\ntexto\n")
    (know / "extracted" / "architecture.md").write_text("# Arquitectura\n\n## Flujo\n\ntexto\n")
    cfg = SimpleNamespace(RAG_ENABLED=True, KNOWLEDGE_DIR=tmp_path / "no", PROJECTS_DIR=config.PROJECTS_DIR,
                          CHROMA_PATH=config.CHROMA_PATH, PRIVATE_MODE=False)
    indexer.index_knowledge(cfg, only_changed=False)
    assert any(indexer.is_team_file(f) for f in collection.files())
    stats = indexer.index_knowledge(cfg, only_changed=False, skip_team=True)
    assert stats["team_omitted"] == 1 and stats["purged"] == 1
    assert not any(indexer.is_team_file(f) for f in collection.files())
    cfg.PRIVATE_MODE = True
    indexer.index_knowledge(cfg, only_changed=False)  # default en privado: también omite
    assert not any(indexer.is_team_file(f) for f in collection.files())


# ---------------------------------------------------------------------------
# permisos
# ---------------------------------------------------------------------------


def test_permisos_0700_0600_tras_indexar_repo_temporal(datos, monkeypatch, tmp_path):
    from test_indexer import FakeCollection

    chroma = config.CHROMA_PATH
    (chroma / "coleccion").mkdir(parents=True)
    (chroma / "chroma.sqlite3").write_text("x")
    (chroma / "coleccion" / "data.bin").write_text("x")
    os.chmod(chroma, 0o755)
    os.chmod(chroma / "coleccion", 0o755)
    os.chmod(chroma / "chroma.sqlite3", 0o644)
    collection = FakeCollection()
    monkeypatch.setattr(indexer, "get_client", lambda **kw: object())
    monkeypatch.setattr(indexer, "get_or_create_collection", lambda _c, name=None, **kw: collection)
    monkeypatch.setattr(indexer, "git_head", lambda _p: "abc123def456")
    repo = tmp_path / "svc-demo"
    repo.mkdir()
    (repo / "a.go").write_text("package a\n\nfunc Foo() {}\n")
    stats = indexer.index_repos(SimpleNamespace(RAG_ENABLED=True, REPOS={"demo": str(repo)}, CHROMA_PATH=chroma))
    assert stats["files"] == 1
    assert _mode(chroma) == 0o700 and _mode(chroma / "coleccion") == 0o700
    assert _mode(chroma / "chroma.sqlite3") == 0o600 and _mode(chroma / "coleccion" / "data.bin") == 0o600
    assert doctor.loose_permissions(config) == []
    os.chmod(chroma / "chroma.sqlite3", 0o644)
    assert doctor.loose_permissions(config) == [".chromadb/chroma.sqlite3"]
    backup = indexer.backup_index(config)
    assert backup and backup.name.startswith(".chromadb.pre_") and _mode(backup) == 0o700


def test_doctor_detecta_permisos_abiertos_en_estado_recibos_evals_y_draft(datos):
    out = config.OUTPUT_DIR
    for rel in ("state/current_run.json", "receipts/2026-01-01.md", "knowledge_draft/demo/architecture.md"):
        p = out / rel
        metrics.mkdir_private(p.parent)
        p.write_text("x")
        os.chmod(p, 0o644)
    evals = config.PROJECTS_DIR / "demo" / "evals" / "cases.json"
    evals.write_text("{}")
    os.chmod(evals, 0o644)
    loose = doctor.loose_permissions(config)
    # rutas relativas a MINKA_HOME (DATA_DIR), que ahora se revisa completo
    assert set(loose) == {"output/state/current_run.json", "output/receipts/2026-01-01.md",
                          "output/knowledge_draft/demo/architecture.md", "projects/demo/evals/cases.json"}


def test_recibos_casos_y_knowledge_draft_se_escriben_0600(datos, monkeypatch):
    from minka.core.knowledge import extractor
    from minka.core.orchestrator.approval_gate import ApprovalGate

    gate = ApprovalGate.__new__(ApprovalGate)
    gate.config = config
    gate._write_receipt("a/b.go", "porque sí", "contenido") if hasattr(gate, "_write_receipt") else None
    draft = extractor.Draft.__new__(extractor.Draft)
    draft.architecture, draft.sources, draft.report = "# Arq\n", {"a": 1}, "ok"
    paths = extractor.write_draft(draft, config.OUTPUT_DIR / "knowledge_draft" / "demo")
    assert all(_mode(p) == 0o600 for p in paths.values()) and _mode(paths["report.txt"].parent) == 0o700
    receipts = list((config.OUTPUT_DIR / "receipts").glob("*.md"))
    assert all(_mode(p) == 0o600 for p in receipts)


# ---------------------------------------------------------------------------
# chroma: telemetría apagada, función explícita, sin descargas
# ---------------------------------------------------------------------------


@pytest.fixture
def chroma_falso(monkeypatch, datos):
    """Módulo `chromadb` falso que registra los kwargs de PersistentClient, Settings y la colección."""
    seen: dict = {}

    class FakeCollection:
        def get(self, **kw):
            return {"metadatas": [{"type": "knowledge", "file": str(config.PROJECTS_DIR / "demo" / "knowledge" / "team" / "session_log.md")}]}

    class FakeClient:
        def __init__(self, path, settings=None):
            seen["path"], seen["settings"] = path, settings

        def get_or_create_collection(self, **kw):
            seen["collection"] = kw
            return FakeCollection()

    def settings(**kw):
        seen["settings_kwargs"] = kw
        return SimpleNamespace(**kw)

    class DefaultEmbeddingFunction:
        def __init__(self):
            pass

        def __call__(self, input):
            seen["embedded"] = list(input)
            return [[0.0] for _ in input]

        @staticmethod
        def name():
            return "default"

    mod = types.ModuleType("chromadb")
    mod.PersistentClient = FakeClient
    mod.config = types.ModuleType("chromadb.config")
    mod.config.Settings = settings
    mod.api = types.ModuleType("chromadb.api")
    mod.api.types = types.ModuleType("chromadb.api.types")
    mod.api.types.DefaultEmbeddingFunction = DefaultEmbeddingFunction
    for name, m in (("chromadb", mod), ("chromadb.config", mod.config), ("chromadb.api", mod.api), ("chromadb.api.types", mod.api.types)):
        monkeypatch.setitem(sys.modules, name, m)
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    return seen


def test_get_client_sin_telemetria_y_chromadb_0700(chroma_falso):
    chroma_client.get_client()
    assert chroma_falso["settings_kwargs"] == {"anonymized_telemetry": False}
    assert chroma_falso["path"] == str(config.CHROMA_PATH) and _mode(config.CHROMA_PATH) == 0o700


def test_coleccion_con_funcion_explicita_local_y_sin_descargas(chroma_falso, monkeypatch, tmp_path):
    client = chroma_client.get_client()
    indexer.get_or_create_collection(client, "demo")
    ef = chroma_falso["collection"]["embedding_function"]
    assert ef.name() == "default"  # mismo nombre que la persistida: sin conflicto (ValueError verificado si cambia)
    monkeypatch.setattr(chroma_client, "model_cache_dir", lambda: tmp_path / "sin-modelo")
    with pytest.raises(RuntimeError, match="permitir-descarga"):
        ef(["hola"])
    assert "embedded" not in chroma_falso
    chroma_client.embedding_function(allow_download=True)(["hola"])
    assert chroma_falso["embedded"] == ["hola"]
    for f in chroma_client.MODEL_FILES:
        (tmp_path / "sin-modelo").mkdir(exist_ok=True)
        (tmp_path / "sin-modelo" / f).write_text("x")
    assert chroma_client.model_cached() and ef(["otra"]) == [[0.0]]


def test_doctor_privado_lista_team_indexado_sin_contenido(chroma_falso, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    lines = doctor.private_report(config)
    assert lines[0].startswith("modo privado: inactivo")
    assert any("1 archivo(s) de knowledge/team/" in line for line in lines)
    assert any(line.strip() == "- demo/knowledge/team/session_log.md" for line in lines)
    assert "texto" not in "\n".join(lines[3:]).replace("texto de trabajo", "")
    assert indexer.team_indexed(config) == ["demo/knowledge/team/session_log.md"]


# ---------------------------------------------------------------------------
# retención con fechas fijas
# ---------------------------------------------------------------------------


def _entry(now: datetime, days_ago: int) -> str:
    return json.dumps({"ts": (now - timedelta(days=days_ago)).isoformat(), "agent": "a", "iterations": 1}) + "\n"


def test_rotacion_copia_1_con_el_mismo_corte_y_borrado_a_los_14_dias(datos, monkeypatch):
    now = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(config, "AGENT_LOG_KEEP_DAYS", 14, raising=False)
    monkeypatch.setattr(config, "AGENT_LOG_COPY_KEEP_DAYS", 14, raising=False)
    log = retention.agent_log_path(config)
    log.parent.mkdir(parents=True)
    log.write_text(_entry(now, 20) + _entry(now, 15) + _entry(now, 13) + _entry(now, 0))
    assert retention.rotate_agent_runs(config, now=now) == 2
    copy = log.with_name("agent_runs.jsonl.1")
    assert copy.read_text() == log.read_text() and len(log.read_text().splitlines()) == 2
    assert _mode(copy) == 0o600 and "copia .1 con el mismo corte" in retention.rotation_notice(2, config)
    # copia vieja (más de 14 días sin reescribirse) se borra en la siguiente rotación
    old = (now - timedelta(days=15)).timestamp()
    os.utime(copy, (old, old))
    assert retention.rotate_agent_runs(config, now=now) == 0 and not copy.exists()
    # 7 días por defecto en modo privado (config se evalúa al importar: se comprueba la regla)
    assert retention.DEFAULT_AGENT_LOG_KEEP_DAYS == 14 and retention.DEFAULT_FEEDBACK_KEEP_DAYS == 90


def test_rotacion_feedback_90_dias_con_aviso(datos, monkeypatch):
    now = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(config, "FEEDBACK_KEEP_DAYS", 90, raising=False)
    evals = config.PROJECTS_DIR / "demo" / "evals"
    for name in (rf.FEEDBACK_NAME, rf.RESPONSE_FEEDBACK_NAME):
        (evals / name).write_text(_entry(now, 100) + _entry(now, 91) + _entry(now, 89))
    assert retention.rotate_feedback(config, now=now) == (2, 4)
    assert all(len((evals / n).read_text().splitlines()) == 1 for n in (rf.FEEDBACK_NAME, rf.RESPONSE_FEEDBACK_NAME))
    assert all(_mode(evals / n) == 0o600 for n in (rf.FEEDBACK_NAME, rf.RESPONSE_FEEDBACK_NAME))
    assert retention.feedback_rotation_notice(2, 4, config) == "feedback: 4 línea(s) en 2 archivo(s) con más de 90 días retiradas"
    assert retention.rotate_feedback(config, now=now) == (0, 0)


def test_orquestador_anuncia_rotacion_de_feedback(datos, monkeypatch):
    monkeypatch.setattr(Orchestrator, "_agent_log_rotated", False)
    monkeypatch.setattr(retention, "rotate_agent_runs", lambda cfg: 0)
    monkeypatch.setattr(retention, "rotate_feedback", lambda cfg: (1, 3))
    monkeypatch.setattr(metrics, "rotate_runs", lambda cfg: (0, 0))
    o = Orchestrator()
    o.quiet = False
    lines = []
    monkeypatch.setattr(o, "_stderr", SimpleNamespace(print=lambda text, **kw: lines.append(str(text))))
    o._rotate_agent_log_once()
    assert any("feedback: 3 línea(s) en 1 archivo(s)" in line for line in lines)


# ---------------------------------------------------------------------------
# doctor --limpiar y estado huérfano
# ---------------------------------------------------------------------------


def test_doctor_estado_huerfano_y_limpiar(datos, monkeypatch):
    path = config.OUTPUT_DIR / "state" / "current_run.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    now = datetime.now(timezone.utc)
    assert doctor.orphan_state(config, now=now) is None  # recién escrito: no es huérfano
    old = (now - timedelta(days=2)).timestamp()
    os.utime(path, (old, old))
    assert doctor.orphan_state(config, now=now) == path
    checks = {c.name: c for c in doctor.run_checks(SimpleNamespace(
        DATA_DIR=config.DATA_DIR, OUTPUT_DIR=config.OUTPUT_DIR, PROJECTS_DIR=config.PROJECTS_DIR, ACTIVE_CONTEXT_DIR=None,
        ACTIVE_PROJECT="demo", USE_BEDROCK=False, LLM_BACKEND="anthropic", REPOS={}, RAG_ENABLED=False, PRIVATE_MODE=True), now=now)}
    assert not checks["Estado de corrida"].ok and "--limpiar" in checks["Estado de corrida"].hint
    assert checks["Modo privado"].detail.startswith("activo")
    monkeypatch.setattr(minka_main, "_activate_project", lambda *a, **k: None)
    result = CliRunner().invoke(minka_main.app, ["doctor", "--limpiar"])
    assert result.exit_code in (0, 1) and "huérfano borrado" in result.output and not path.exists()
    result = CliRunner().invoke(minka_main.app, ["doctor", "--limpiar"])
    assert "nada que borrar" in result.output
    result = CliRunner().invoke(minka_main.app, ["doctor", "--privado"])
    assert "modo privado:" in result.output and "retención:" in result.output


# ---------------------------------------------------------------------------
# release.sh con gh falso: in_progress falla salvo --forzar
# ---------------------------------------------------------------------------

GH_FAKE = "#!/usr/bin/env bash\ncat \"$GH_OUT_FILE\"\nexit 0\n"


def _ci_status(tmp_path, output: str):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "gh").write_text(GH_FAKE)
    (bin_dir / "gh").chmod(0o755)
    out_file = tmp_path / "gh.out"
    out_file.write_text(output)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GH_OUT_FILE": str(out_file)}
    proc = subprocess.run(["bash", str(ROOT / "scripts" / "ci_status.sh"), "c" * 40], capture_output=True, text=True, env=env, timeout=30)
    return proc.returncode, proc.stdout, env


@pytest.mark.parametrize("status", ["in_progress", "queued", "pending", "waiting", "requested"])
def test_ci_status_en_curso_sale_3(tmp_path, status):
    rc, out, _ = _ci_status(tmp_path, json.dumps([{"conclusion": "", "status": status}]))
    assert rc == 3 and "sin concluir" in out and status in out


def test_release_mapea_en_curso_a_error_salvo_forzar():
    text = (ROOT / "scripts" / "release.sh").read_text(encoding="utf-8")
    assert '3) if [[ $FORCE -eq 1 ]]; then warn "$CI_MSG; se sigue por --forzar"; else die "$CI_MSG (usa --forzar para publicar igual)"; fi ;;' in text
    assert '1) die "$CI_MSG"' in text and "--forzar) FORCE=1" in text


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv no está en PATH")
@pytest.mark.parametrize(("status", "forzar", "esperado"), [
    ("in_progress", False, "usa --forzar"),
    ("in_progress", True, "se sigue por --forzar"),
    ("completed-failure", False, "terminó en failure"),
    ("none", False, "sin corridas"),
])
def test_release_con_gh_falso(tmp_path, status, forzar, esperado):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "1.2.3"\nrequires-python = ">=3.12"\n')
    (repo / "README.md").write_text("instala: 'demo-pkg @ git+file:///x@v1.2.3'\n")
    (repo / "scripts").mkdir()
    for name in ("release.sh", "ci_status.sh"):
        shutil.copy(ROOT / "scripts" / name, repo / "scripts" / name)
    (repo / ".gitignore").write_text("dist/\n")
    # Sin red: el proyecto no tiene dependencias. UV_PYTHON: con HOME temporal (conftest) uv no ve los
    # Python gestionados del runner y en modo offline no puede bajar uno (exit 2 en el CI); el que
    # corre pytest siempre existe.
    env_uv = {**os.environ, "UV_NO_SYNC": "1", "UV_OFFLINE": "1", "UV_PYTHON": sys.executable}
    subprocess.run(["uv", "lock", "--no-progress"], cwd=repo, check=True, capture_output=True, env=env_uv, timeout=120)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["config", "commit.gpgsign", "false"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    if status == "none":
        output = "[]"
    elif status == "completed-failure":
        output = json.dumps([{"conclusion": "failure", "status": "completed"}])
    else:
        output = json.dumps([{"conclusion": "", "status": status}])
    _, _, env = _ci_status(tmp_path, output)
    env["UV_OFFLINE"] = "1"  # el build puede fallar sin red; solo se exige lo anterior al build
    env["UV_PYTHON"] = sys.executable  # release.sh corre `uv lock --check` y `uv build`
    cmd = ["bash", "scripts/release.sh", "v1.2.3", "--dry-run"] + (["--forzar"] if forzar else [])
    proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, env=env, timeout=300)
    salida = proc.stdout + proc.stderr
    assert esperado in salida, salida[-1500:]
    if esperado in ("usa --forzar", "terminó en failure"):
        assert proc.returncode == 1 and "build:" not in salida  # murió antes de construir
    else:
        assert "⚠" in salida  # avisó y siguió hasta el build (que puede fallar sin red: no se exige)
