"""progress — una línea viva en stderr mientras corre un agente.

Muestra agente, herramientas ejecutadas, segundos y, si el REPL lo dejó (`set_session_cost`), el gasto
acumulado de la sesión sin calcular nada nuevo. Solo si stdout y stderr son TTY, hay render activo
(sin PLAIN_ENV / --plain, que apaga config.PROGRESS_ENABLED, ni NO_COLOR) y nadie pidió silencio:
--quiet / QUIET_ENV, --json-out o SOURCE_ENV=bridge. Se borra al terminar (transient) y se pausa
(`pause`/`resume`) mientras una tool de escritura pide aprobación.
"""

import os
import sys
from time import perf_counter

from rich.console import Console
from rich.live import Live
from rich.text import Text

from minka._app import PLAIN_ENV, QUIET_ENV, SOURCE_ENV
from minka.config_loader import config


def enabled() -> bool:
    if os.getenv(QUIET_ENV) or getattr(config, "QUIET", False):
        return False
    if not getattr(config, "PROGRESS_ENABLED", True):
        return False
    if os.getenv(SOURCE_ENV) == "bridge":
        return False
    if os.getenv(PLAIN_ENV, "").strip().lower() in ("1", "true", "yes") or os.getenv("NO_COLOR"):
        return False
    return bool(getattr(sys.stderr, "isatty", lambda: False)()) and bool(getattr(sys.stdout, "isatty", lambda: False)())


_session_usd: float | None = None


def set_session_cost(usd: float | None) -> None:
    """Gasto acumulado de la sesión ya calculado por el orquestador; None = no mostrar."""
    global _session_usd
    _session_usd = float(usd) if usd is not None else None


def format_line(agent: str, tools: int, seconds: float, session_usd: float | None = None) -> str:
    herramientas = f"{tools} herramienta{'s' if tools != 1 else ''}"
    line = f"{agent} · {herramientas} · {seconds:.0f}s"
    return f"{line} · sesión ${session_usd:.2f}" if session_usd is not None else line


class _Noop:
    def update(self, **kwargs) -> None:
        return None

    def pause(self) -> None:
        return None

    def resume(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class Progress:
    def __init__(self, agent: str):
        self.agent = agent
        self.iteration = 0
        self.status = "preparando"
        self.tools = 0
        self.tokens_in: int | None = None
        self.tokens_out: int | None = None
        self.started = perf_counter()
        self._paused = False
        self._live = Live(
            self, console=Console(stderr=True), transient=True, refresh_per_second=4
        )

    def __rich__(self) -> Text:
        return Text(
            format_line(self.agent, self.tools, perf_counter() - self.started, _session_usd),
            style="dim",
        )

    def update(
        self,
        iteration: int | None = None,
        status: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
    ) -> None:
        if iteration is not None:
            self.iteration = iteration
        if status is not None:
            self.status = status
            if status.startswith("tool "):
                self.tools += 1
        if tokens_in is not None:
            self.tokens_in = tokens_in
            self.tokens_out = tokens_out

    def pause(self) -> None:
        """Borra la línea antes de un prompt de entrada (aprobación de una tool de escritura)."""
        if not self._paused:
            self._paused = True
            try:
                self._live.stop()
            except Exception:  # noqa: BLE001 — el progreso nunca rompe la corrida
                pass

    def resume(self) -> None:
        if self._paused:
            self._paused = False
            try:
                self._live.start()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self):
        self._live.__enter__()
        return self

    def __exit__(self, *exc) -> bool:
        if self._paused:
            return False
        self._live.__exit__(*exc)
        return False


def track(agent: str):
    """Context manager con .update(); no-op si el progreso está apagado."""
    return Progress(agent) if enabled() else _Noop()
