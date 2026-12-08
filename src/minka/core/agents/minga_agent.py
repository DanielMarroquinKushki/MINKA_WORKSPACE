"""minga_agent — agente del modo libre (0.4.0): conversacional, sin perfiles ni secciones obligatorias.

Reusa el bucle de BaseAgent tal cual (redacción de pedido, historial, persona y resultados de tools; caché; tope de
llamadas repetidas). Lo propio vive aparte del modo guiado (core/minga.py): prompt `minga_agent`, herramientas
MINGA_TOOLS sin escritura, modelo MINGA_MODEL y tope de vueltas MINGA_MAX_ITERATIONS.
"""

from minka.core import minga
from minka.core.agents.base_agent import BaseAgent, resolve_model_id
from minka.core.prompt_loader import load_system_prompt


class MingaAgent(BaseAgent):
    def __init__(self):
        super().__init__(minga.FREE_AGENT)
        self.tools = minga.tool_schemas(self.config)
        self.max_iterations = minga.max_iterations(self.config)

    def get_system_prompt(self) -> str:
        return load_system_prompt(minga.FREE_AGENT)

    def _model(self) -> str:
        return resolve_model_id(minga.model_name(self.config))
