"""minga — modo libre (0.4.0): constantes y piezas del agente conversacional, aparte de las del modo guiado.

El modo guiado no cambia: su `prompt_hash` lee `PROMPT_NAMES`, `AGENT_TOOLS` y `MODELS`, y nada de Minga vive ahí. El
modelo (`MINGA_MODEL`), las herramientas (`MINGA_TOOLS`) y los topes (`MINGA_MAX_ITERATIONS`, `MINGA_SESSION_MAX_USD`)
son claves propias de config; la huella de Minga (`baseline.compute_minga_hash`) se guarda en `minga_hash` del registro
de las corridas libres. Herramientas solo de lectura y búsqueda: las de escritura se descartan aunque se listen.
"""

from __future__ import annotations

from minka.config_loader import config

FREE_AGENT = "minga_agent"
FREE_SOURCE = "libre"  # fuente de las corridas libres: fuera de las medianas del estimado
FREE_ROUTER = "libre"
MODE_GUIDED = "guiado"
MODE_FREE = "libre"
MODES = (MODE_GUIDED, MODE_FREE)


def tool_names(cfg=None) -> list[str]:
    """MINGA_TOOLS sin herramientas de escritura (nunca, aunque la config las liste)."""
    from minka.core.tools.registry import write_tool_names

    cfg = cfg or config
    blocked = write_tool_names() | {"create_pr_description"}
    return [n for n in (getattr(cfg, "MINGA_TOOLS", []) or []) if n not in blocked]


def tool_schemas(cfg=None) -> list[dict]:
    from minka.core.tools.registry import ToolRegistry

    return ToolRegistry.schemas_for(tool_names(cfg))


def model_name(cfg=None) -> str:
    cfg = cfg or config
    return getattr(cfg, "MINGA_MODEL", None) or getattr(cfg, "DEFAULT_MODEL", None) or cfg.ANTHROPIC_MODEL


def max_iterations(cfg=None) -> int:
    return max(1, int(getattr(cfg or config, "MINGA_MAX_ITERATIONS", 12) or 12))


def session_max_usd(cfg=None) -> float:
    return float(getattr(cfg or config, "MINGA_SESSION_MAX_USD", 10.0) or 0)
