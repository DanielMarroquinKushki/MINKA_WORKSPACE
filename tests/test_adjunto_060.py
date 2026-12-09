"""0.6.0 — /adjuntar en modo libre: un archivo o texto pegado viaja UNA vez en el próximo mensaje user de Minga.
Modelo simulado ($0.00), datos sintéticos, rutas temporales."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minka import main as minka_main
from minka.config_loader import config
from minka.core import adjunto, ayuda, baseline, minga
from minka.core.orchestrator import planner
from test_checkpoint_031 import _open_raw, _open_render
from test_minga_040 import _free, world  # noqa: F401 — fixture compartida

AWS_KEY = "AKIA" + "Z" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24  # cabecera png sintética
# sha256[:16] de los requests del mismo escenario con el árbol de 0.5.0 (git archive 3ba2702) y este conftest.
GOLDEN_GUIDED = ["d35b4d14fa336fcd", "dedd262e0a39bfa9"]
GOLDEN_FREE = ["7f28e2d9566e8ef8", "4e56880ea10dff64"]
MINGA_FRASE_084 = ("- Si te preguntan qué es minka, cuáles son sus modos o qué puede hacer, no lo inventes: remite a /ayuda o a la "
                   "guía docs/minka.md.\n")
GOLDEN_FREE_084 = ["4b9a54c69d12b0ce", "b2c54059b97ca23e"]


def _h(req) -> str:
    return hashlib.sha256(json.dumps(req, sort_keys=True, ensure_ascii=False, default=repr).encode()).hexdigest()[:16]


class _Reader:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self):
        if not self.chunks:
            raise EOFError
        return self.chunks.pop(0)


@pytest.fixture
def screen(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    return buf


def _answer(monkeypatch, value):
    asked: list = []
    monkeypatch.setattr(minka_main.typer, "prompt", lambda *a, **k: asked.append(a) or value)
    return asked


def _template(monkeypatch):
    for key, value in (("PROJECTS_DIR", Path(__file__).parents[1] / "src" / "minka" / "projects"),
                       ("ACTIVE_PROJECT", "_template"), ("LIVE_CONTEXT_ENABLED", False)):
        monkeypatch.setattr(config, key, value, raising=False)


# ---------------------------------------------------------------------------
# sin adjunto, todo igual que 0.5.0
# ---------------------------------------------------------------------------


def test_request_del_guiado_y_del_libre_sin_adjunto_byte_identicos_a_050(world, monkeypatch):  # noqa: F811
    _template(monkeypatch)
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    o = world.orch
    o.run("analiza el flujo de pagos y genera un reporte de riesgos")
    o.run("¿y el reverso?")
    assert [_h(r) for r in world.client.requests] == GOLDEN_GUIDED
    world.client.requests.clear()
    o.mode = minga.MODE_FREE
    o.run("hola minga")
    o.run("¿sigues?")
    # 0.8.4: el prompt de Minga suma una viñeta (autodescripción). Quitando SOLO esa línea del system, los requests de
    # libre siguen siendo los de 0.5.0; con ella, dan la referencia nueva.
    assert all(isinstance(r["system"], str) and r["system"].count(MINGA_FRASE_084) == 1 for r in world.client.requests)
    assert [_h({**r, "system": r["system"].replace(MINGA_FRASE_084, "", 1)}) for r in world.client.requests] == GOLDEN_FREE
    assert [_h(r) for r in world.client.requests] == GOLDEN_FREE_084


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "3fe7f95c1761"


# ---------------------------------------------------------------------------
# imágenes
# ---------------------------------------------------------------------------


def test_imagen_pide_confirmacion_y_solo_con_s_llega_el_bloque(world, tmp_path, monkeypatch, screen):  # noqa: F811
    img = tmp_path / "diagrama.png"
    img.write_bytes(PNG)
    o = _free(world)
    asked = _answer(monkeypatch, "n")
    minka_main._adjuntar(o, _Reader([]), str(img))
    assert asked and o.free_attachment is None and "NO se pueden redactar" in screen.getvalue()
    o.run("¿qué ves?")
    assert "image" not in repr(world.client.requests[-1]["messages"])
    _answer(monkeypatch, "s")
    minka_main._adjuntar(o, _Reader([]), str(img))
    o.run("¿qué ves en el diagrama?")
    content = world.client.requests[-1]["messages"][-1]["content"]
    assert content[0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                      "data": base64.standard_b64encode(PNG).decode()}}
    assert content[-1]["type"] == "text" and content[-1]["text"].endswith("¿qué ves en el diagrama?")
    o.run("¿y ahora?")  # un solo uso: la siguiente vuelta ya no lleva la imagen
    assert "base64" not in repr(world.client.requests[-1])
    assert o.free_memory.turns[-2].request == "¿qué ves en el diagrama?\n\n[adjunto: diagrama.png]"


# ---------------------------------------------------------------------------
# texto
# ---------------------------------------------------------------------------


def test_archivo_de_texto_con_llave_aws_llega_redactado(world, tmp_path, monkeypatch, screen):  # noqa: F811
    notes = tmp_path / "notas.md"
    notes.write_text(f"# Notas\naws_access_key_id={AWS_KEY}\nEl logon renueva la llave cada 24 h.\n")
    o = _free(world)
    minka_main._adjuntar(o, _Reader([]), str(notes))
    o.run("resume el adjunto")
    req = world.client.requests[-1]
    assert AWS_KEY not in repr(req) and "[REDACTED:AWS_ACCESS_KEY]" in req["messages"][-1]["content"][0]["text"]
    assert "1 redacción(es)" in screen.getvalue() and AWS_KEY not in screen.getvalue()


def test_texto_pegado_con_llave_aws_llega_redactado(world, monkeypatch, screen):  # noqa: F811
    o = _free(world)
    minka_main._adjuntar(o, _Reader([f"config:\naws_access_key_id={AWS_KEY}\nregion=us-east-1", "."]), "")
    o.run("¿qué hay en lo pegado?")
    req = world.client.requests[-1]
    assert AWS_KEY not in repr(req) and req["messages"][-1]["content"][0]["text"].startswith("Adjunto «texto pegado»")
    assert AWS_KEY not in repr(o.free_memory.as_messages())


def test_binario_no_utf8_no_se_adjunta(world, tmp_path, screen):  # noqa: F811
    blob = tmp_path / "volcado.bin"
    blob.write_bytes(b"\xff\xfe\x00\x81")
    o = _free(world)
    minka_main._adjuntar(o, _Reader([]), str(blob))
    assert o.free_attachment is None and "no es texto UTF-8" in screen.getvalue()


# ---------------------------------------------------------------------------
# política de exclusión y tope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".env", "servidor.pem"])
def test_env_y_pem_se_rechazan_sin_leerlos(world, tmp_path, monkeypatch, screen, name):  # noqa: F811
    f = tmp_path / name
    f.write_text(f"AWS_ACCESS_KEY_ID={AWS_KEY}\n")

    def boom(*a, **k):
        raise AssertionError("no se debe leer un archivo excluido")

    monkeypatch.setattr(Path, "read_bytes", boom)
    monkeypatch.setattr(Path, "read_text", boom)
    o = _free(world)
    minka_main._adjuntar(o, _Reader([]), str(f))
    assert o.free_attachment is None and "excluido por política de seguridad" in screen.getvalue()


def test_sobre_5_mb_se_rechaza_sin_leerlo(world, tmp_path, monkeypatch, screen):  # noqa: F811
    big = tmp_path / "log.txt"
    with big.open("wb") as fh:
        fh.truncate(adjunto.MAX_BYTES + 1)
    monkeypatch.setattr(Path, "read_bytes", lambda *a, **k: pytest.fail("leyó un archivo sobre el tope"))
    o = _free(world)
    minka_main._adjuntar(o, _Reader([]), str(big))
    assert o.free_attachment is None and "el tope es 5 MB" in screen.getvalue()


def test_nombres_inocentes_no_se_excluyen(tmp_path):
    for name in ("keyboard.png", "monkey.png"):
        (tmp_path / name).write_bytes(PNG)
        assert adjunto.rejection(tmp_path / name, config) is None


# ---------------------------------------------------------------------------
# guiado, costo y descubrimiento
# ---------------------------------------------------------------------------


def test_en_guiado_avisa_y_no_adjunta(world, tmp_path, screen):  # noqa: F811
    notes = tmp_path / "notas.md"
    notes.write_text("texto\n")
    o = world.orch
    minka_main._adjuntar(o, _Reader([]), str(notes))
    assert o.free_attachment is None and "solo aplica en modo libre" in screen.getvalue()


def test_el_adjunto_cuenta_en_el_tope_de_libre(world, tmp_path, monkeypatch, screen):  # noqa: F811
    img = tmp_path / "pantalla.jpg"
    img.write_bytes(b"\xff\xd8\xff" + b"\x00" * 16)
    o = _free(world)
    _answer(monkeypatch, "s")
    minka_main._adjuntar(o, _Reader([]), str(img))
    o.run("describe la pantalla")
    assert world.client.requests[-1]["messages"][-1]["content"][0]["source"]["media_type"] == "image/jpeg"
    assert o.free_budget.session_usd == pytest.approx(0.15) and o.budget.session_usd == 0


def test_adjuntar_en_el_arranque_y_la_ayuda_solo_en_render(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    out = " ".join(_open_render(tmp_path, monkeypatch).split())
    assert "/leer, /importar, /adjuntar, /copiar" in out
    raw = " ".join(_open_raw(monkeypatch).split())
    assert "/adjuntar" not in raw and "/buscar, /grep, /leer, /copiar, /bien, /mal, salir." in raw
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted").mkdir(parents=True)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted" / "architecture.md").write_text("# A\ntexto\n")
    plain, shown = ayuda.build(config, "demo"), ayuda.build(config, "demo", render_mode=True)
    assert "/adjuntar" not in plain[-1]
    assert shown[-1] == ("También: /status, /persona, /modo, /detalle, /tokens, /bien, /mal, /buscar, /grep, /leer (sin modelo), "
                         "/importar, /adjuntar, /copiar, salir.")
