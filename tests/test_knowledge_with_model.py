"""`minka knowledge init --with-model` (core/knowledge/model_draft.py) con modelo simulado, sin red: entrada acotada
y redactada, estimado y --max-usd, confirmación, verificación de citas, marca de generación, permisos 0600/0700 con
umask 022, regresión byte a byte del borrador determinista y modo privado."""

# ruff: noqa: F811  (la fixture `world` se importa de test_knowledge_init y se recibe como parámetro)
from __future__ import annotations

import json
import os
import stat

import pytest

from minka import main as minka_main
from minka.config_loader import config, load_config
from minka.core.knowledge import extractor, model_draft
from minka.core.tools.analysis.citations import RepoIndex
from test_knowledge_init import _draft, _node_repo, _run, world  # noqa: F401  (fixture reutilizada)

AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # construida en runtime


def _mode(p) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


def _fake_draft(*lines: tuple[str, str]) -> model_draft.ModelDraft:
    return model_draft.ModelDraft(sections=[model_draft.DraftSection(title="Flujo principal", lines=[
        model_draft.DraftLine(text=t, cite=c) for t, c in lines])])


@pytest.fixture
def modelo(monkeypatch):
    """Cliente y llamada simulados: registra si se llamó y devuelve el borrador fijado por el test."""
    state = {"calls": 0, "draft": None, "usage": {"input_tokens": 1000, "output_tokens": 300}}

    def fake_call(client, model, inputs, project):
        state["calls"] += 1
        state["inputs"] = inputs
        return state["draft"], None, dict(state["usage"])

    monkeypatch.setattr(model_draft, "call_model", fake_call)
    monkeypatch.setattr(minka_main, "_require_llm_backend", lambda: None)
    import minka.core.agents.base_agent as ba

    monkeypatch.setattr(ba, "build_llm_client", lambda: object())
    monkeypatch.setattr(config, "MODELS", {**getattr(config, "MODELS", {}), "report_agent": "claude-haiku-4-5"}, raising=False)
    monkeypatch.setattr(config, "KNOWLEDGE_MODEL", None, raising=False)
    monkeypatch.setattr(config, "AUTONOMY_LEVEL", 3, raising=False)
    monkeypatch.setattr(config, "AUTO_COMMIT", False, raising=False)
    monkeypatch.setattr(config, "SESSION_MAX_USD", 100.0, raising=False)
    monkeypatch.setattr(config, "BURST_N", 0, raising=False)
    return state


@pytest.fixture
def umask022():
    old = os.umask(0o022)
    yield
    os.umask(old)


def _node_cfg(world):
    return load_config("nodeproj")


def test_entrada_solo_rastreados_sin_secretos_ni_excluidos(world, tmp_path):
    repo = world["node"]
    (repo / ".env").write_text("TOKEN=abc\n")
    (repo / "server.pem").write_text("PEM\n")
    (repo / "src" / "secreto.ts").write_text(f"export const k = '{AWS_KEY}';\n")
    (repo / "src" / "grande.ts").write_text("x\n" * 40000)
    (repo / "src" / "bin.ts").write_bytes(b"\x00\x01binario")
    (repo / "src" / "sin_git.ts").write_text("export const a = 1;\n")  # sin seguimiento: fuera
    import subprocess

    subprocess.run(["git", "-C", str(repo), "add", ".env", "server.pem", "src/secreto.ts", "src/grande.ts", "src/bin.ts"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "mas"], check=True, capture_output=True)
    cfg = _node_cfg(world)
    index = RepoIndex(cfg.REPOS)
    inputs = model_draft.collect_inputs(cfg, index, (".ts", ".js"))
    sent = [f.rel for f in inputs.files]
    assert "package.json" in sent and "src/index.ts" in sent and sent[0] == "package.json"  # prioridad al manifiesto
    for bad in (".env", "server.pem", "src/secreto.ts", "src/grande.ts", "src/bin.ts", "src/sin_git.ts", "node_modules/express/index.js"):
        assert bad not in sent, bad
    assert inputs.skipped_secret == 1 and inputs.skipped_excluded >= 3  # .pem, grande, binario (.env no es del stack: ni se mira)
    joined = "\n".join(f.text for f in inputs.files)
    assert AWS_KEY not in joined and joined.splitlines()[0].startswith("svc-node/package.json:1 ")  # cada línea con su cita
    assert model_draft.estimate_usd(inputs.chars, "claude-haiku-4-5") > 0


def test_sin_apply_solo_borrador_y_knowledge_intacto_con_umask_022(world, modelo, umask022):
    modelo["draft"] = _fake_draft(("El punto de entrada importa el helper a.", "svc-node/src/index.ts:2"))
    extracted = world["projects"] / "nodeproj" / "knowledge" / "extracted"
    before = sorted(p.name for p in extracted.iterdir())
    res = _run(["knowledge", "init", "--project", "nodeproj", "--with-model", "--yes"])
    assert res.exit_code == 0, res.output
    assert modelo["calls"] == 1 and sorted(p.name for p in extracted.iterdir()) == before  # knowledge/ intacto
    out_dir = world["data"] / "output" / "knowledge_draft" / "nodeproj"
    assert _mode(out_dir) == 0o700 and all(_mode(p) == 0o600 for p in out_dir.iterdir())
    text = _draft(world, "nodeproj")
    assert "## Narrativa (generada con modelo)" in text and "generado con modelo claude-haiku" in text
    assert "- El punto de entrada importa el helper a. (svc-node/src/index.ts:2)" in text
    sources = json.loads((out_dir / "_sources.json").read_text())
    assert sources["model"]["lines_ok"] == 1 and sources["model"]["model"].startswith("claude-haiku")
    assert "1 afirmación(es) con cita ok" in " ".join(res.output.split())


def test_max_usd_aborta_sin_llamar(world, modelo):
    modelo["draft"] = _fake_draft(("x", "svc-node/src/index.ts:2"))
    res = _run(["knowledge", "init", "--project", "nodeproj", "--with-model", "--yes", "--max-usd", "0.000001"])
    assert res.exit_code == 3 and "supera --max-usd" in res.output and modelo["calls"] == 0
    assert not (world["data"] / "output" / "knowledge_draft").exists()


def test_sin_confirmacion_no_llama_y_el_borrador_queda_determinista(world, modelo, monkeypatch):
    from minka.core.orchestrator.approval_gate import ApprovalGate

    monkeypatch.setattr(ApprovalGate, "request", lambda self, *a, **k: False)
    res = _run(["knowledge", "init", "--project", "nodeproj", "--with-model"])
    assert res.exit_code == 0 and "Sin llamada al modelo" in " ".join(res.output.split()) and modelo["calls"] == 0
    assert "Narrativa" not in _draft(world, "nodeproj")


def test_afirmaciones_sin_cita_verificable_se_descartan_o_marcan(world, modelo):
    modelo["draft"] = _fake_draft(
        ("Cita correcta.", "svc-node/src/index.ts:2"),
        ("Línea fuera de rango.", "svc-node/src/index.ts:999"),
        ("Archivo inventado.", "svc-node/src/inventado.ts:3"),
        ("Sin cita.", ""),
        ("Endpoint inventado en /pagos.", "https://x"),
        ("Con juicio: esto es un riesgo crítico.", "svc-node/src/index.ts:2"),
        ("Con secreto " + AWS_KEY + ".", "svc-node/src/index.ts:2"),
    )
    res = _run(["knowledge", "init", "--project", "nodeproj", "--with-model", "--yes"])
    assert res.exit_code == 0, res.output
    text = _draft(world, "nodeproj")
    assert "- Cita correcta. (svc-node/src/index.ts:2)" in text
    assert "- Línea fuera de rango. (svc-node/src/index.ts:999) [revisar]" in text
    for gone in ("Archivo inventado", "Sin cita", "Endpoint inventado", "riesgo crítico", AWS_KEY):
        assert gone not in text, gone
    assert "1 afirmación(es) con cita ok, 1 [revisar], 5 descartada(s)" in " ".join(res.output.split())


def test_python_y_go_sin_with_model_identicos_al_determinista(world):
    for name in ("pyproj", "goproj"):
        cfg = load_config(name)
        expected = extractor.build_draft(cfg, name)
        res = _run(["knowledge", "init", "--project", name])
        assert res.exit_code == 0, res.output
        out_dir = world["data"] / "output" / "knowledge_draft" / name
        assert (out_dir / "architecture.md").read_text(encoding="utf-8") == expected.architecture
        assert json.loads((out_dir / "_sources.json").read_text()) == expected.sources and "model" not in expected.sources
        assert "Narrativa" not in expected.architecture


def test_stack_sin_extractor_aplicable_sin_gasto(world, modelo, monkeypatch):
    (world["projects"] / "otro" / "knowledge").mkdir(parents=True)
    (world["projects"] / "otro" / "config.py").write_text('STACK = "rust"\nREPOS = {}\n', encoding="utf-8")
    res = _run(["knowledge", "init", "--project", "otro", "--with-model", "--yes"])
    assert res.exit_code == 2 and "sin gasto" in res.output and modelo["calls"] == 0


def test_privado_no_registra_contenido(world, modelo, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    modelo["draft"] = _fake_draft(("El punto de entrada importa el helper a.", "svc-node/src/index.ts:2"))
    res = _run(["knowledge", "init", "--project", "nodeproj", "--with-model"], input="y\n")
    assert res.exit_code == 0, res.output
    out = world["data"] / "output"
    assert not (out / "trace").exists() and not (out / "metrics").exists()
    receipts = list((out / "receipts").glob("*.md")) if (out / "receipts").exists() else []
    assert all("src/index.ts" not in r.read_text(encoding="utf-8") for r in receipts)  # el plan privado no lista archivos
    assert modelo["calls"] == 1 and "Narrativa" in _draft(world, "nodeproj")


def test_prompt_del_borrador_fuera_del_hash():
    from minka.core.baseline import compute_prompt_hash
    from minka.core.prompt_registry import PROMPT_NAMES

    assert "model_draft" not in PROMPT_NAMES and compute_prompt_hash() == compute_prompt_hash()
    assert "Prohibido inventar" in model_draft.SYSTEM_PROMPT
