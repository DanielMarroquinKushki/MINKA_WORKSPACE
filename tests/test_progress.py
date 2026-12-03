"""Indicador de progreso: solo con stdout y stderr TTY, sin --quiet / QUIET_ENV / --json-out / bridge, sin PLAIN_ENV
ni NO_COLOR (0.2.30)."""

import sys

from minka._app import PLAIN_ENV, QUIET_ENV, SOURCE_ENV
from minka.config_loader import config
from minka.core import progress


def _tty(monkeypatch, value, stdout=None):
    fake = lambda v: type("S", (), {"isatty": lambda self: v, "write": lambda *a: None, "flush": lambda *a: None})()  # noqa: E731
    monkeypatch.setattr(sys, "stderr", fake(value))
    monkeypatch.setattr(sys, "stdout", fake(value if stdout is None else stdout))


def _base(monkeypatch):
    monkeypatch.delenv(QUIET_ENV, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    monkeypatch.delenv(PLAIN_ENV, raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(config, "QUIET", False, raising=False)
    monkeypatch.setattr(config, "PROGRESS_ENABLED", True, raising=False)


def test_enabled_solo_con_tty(monkeypatch):
    _base(monkeypatch)
    _tty(monkeypatch, False)
    assert progress.enabled() is False
    _tty(monkeypatch, True)
    assert progress.enabled() is True
    _tty(monkeypatch, True, stdout=False)  # stdout en tubería: nada, aunque stderr sea TTY
    assert progress.enabled() is False


def test_apagado_por_plain_y_no_color(monkeypatch):
    _base(monkeypatch)
    _tty(monkeypatch, True)
    monkeypatch.setenv(PLAIN_ENV, "1")
    assert progress.enabled() is False
    monkeypatch.delenv(PLAIN_ENV)
    monkeypatch.setenv("NO_COLOR", "1")
    assert progress.enabled() is False


def test_apagado_por_quiet_json_out_y_bridge(monkeypatch):
    _base(monkeypatch)
    _tty(monkeypatch, True)
    monkeypatch.setenv(QUIET_ENV, "1")
    assert progress.enabled() is False
    monkeypatch.delenv(QUIET_ENV)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    assert progress.enabled() is False
    monkeypatch.setattr(config, "QUIET", False, raising=False)
    monkeypatch.setattr(config, "PROGRESS_ENABLED", False, raising=False)  # main: --json-out
    assert progress.enabled() is False
    monkeypatch.setattr(config, "PROGRESS_ENABLED", True, raising=False)
    monkeypatch.setenv(SOURCE_ENV, "bridge")
    assert progress.enabled() is False


def test_track_es_noop_sin_tty(monkeypatch):
    _base(monkeypatch)
    _tty(monkeypatch, False)
    with progress.track("x") as p:
        p.update(iteration=1, status="tool read_file", tokens_in=10, tokens_out=2)
    assert isinstance(p, progress._Noop)


def test_format_line():
    assert progress.format_line("architecture_agent", 3, 12.4, 0.61) == "architecture_agent · 3 herramientas · 12s · sesión $0.61"
    assert progress.format_line("a", 1, 0.2, None) == "a · 1 herramienta · 0s"  # sin costo disponible: no se inventa
    assert progress.format_line("a", 0, 5, 0.0) == "a · 0 herramientas · 5s · sesión $0.00"


def test_progress_cuenta_tools_pausa_y_reanuda_sin_live(monkeypatch):
    p = progress.Progress.__new__(progress.Progress)
    p.agent, p.iteration, p.status, p.tools, p.tokens_in, p.tokens_out, p.started, p._paused = "a", 0, "preparando", 0, None, None, 0.0, False
    calls = []
    p._live = type("L", (), {"stop": lambda self: calls.append("stop"), "start": lambda self: calls.append("start")})()
    p.update(iteration=2, status="tool read_file", tokens_in=5, tokens_out=1)
    p.update(status="esperando al modelo")
    p.update(status="tool grep_code")
    monkeypatch.setattr(progress, "_session_usd", 1.5)
    text = p.__rich__().plain
    assert text.startswith("a · 2 herramientas · ") and text.endswith(" · sesión $1.50")
    for action in (p.pause, p.pause, p.resume, p.resume):  # idempotentes
        action()
    assert calls == ["stop", "start"]
    progress.set_session_cost(None)
    assert p.__rich__().plain.count("sesión") == 0
    with progress.track("x") as noop:  # sin TTY: no-op con pause/resume
        noop.pause()
        noop.resume()
    assert isinstance(noop, progress._Noop)
