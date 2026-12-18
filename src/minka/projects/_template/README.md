# Plantilla de proyecto — minka (dev-agent)

Guía para crear un proyecto nuevo en 6 pasos.
Al terminar tendrás el agente funcionando con tus repos.

> Los prompts genéricos de esta plantilla funcionan desde el día 1.
> Especialízalos gradualmente según las necesidades de tu proyecto.

---

## Camino rápido (recomendado)

```bash
minka new [mi-proyecto]        # alias: minka --new-project [mi-proyecto]
```

Hace automáticamente los pasos 1-3 y el 6: copia la plantilla, renombra los `.example`
(config, session_log, decisions_log), crea `<DATA_DIR>/active-context/[mi-proyecto].md` y
escribe `REPOS`, `STACK` y `COMPLIANCE` en el `config.py` del proyecto. Pregunta los repos
(alias y ruta), el stack, si aplica PCI-DSS y si se activa la búsqueda semántica; con
`--repo alias=ruta`, `--stack` y `--yes` no pregunta. Al final corre `minka doctor`.

Solo te queda:
- **Paso 2** — completar el resto de `config.py` (CORE_MODULE_NAME, PR_CHECKLIST, AGENT_KNOWLEDGE, AGENT_TOOLS).
- **Paso 5** — crear el knowledge base del proyecto.

Los pasos de abajo quedan como referencia detallada.

---

## Paso 1 — Copia la plantilla

```bash
cp -r projects/_template <DATA_DIR>/projects/[mi-proyecto]
```

## Paso 2 — Configura el proyecto

Renombra y completa `config.py.example → config.py`:
- `CORE_MODULE_NAME` — nombre del módulo compartido entre repos
- `PR_CHECKLIST` — checklist específico de tu proyecto
- `AGENT_KNOWLEDGE` — qué archivos de knowledge carga cada agente
- `AGENT_TOOLS` — qué tools tiene cada agente

## Paso 3 — Crea la memoria del proyecto (3 capas)

El proyecto usa 3 capas de memoria. Renombra las plantillas y complétalas:

1. **Contexto activo (corto plazo, máx 30 líneas)** — crea
   `<DATA_DIR>/active-context/[mi-proyecto].md` (fuente única):
   ticket actual, alcance, bloqueos, próximo paso y stack.
2. **Historial de sesiones** — `knowledge/team/session_log.md.example → session_log.md`:
   bitácora cronológica de qué se hace cada día.
3. **Decisiones (ADRs)** — `knowledge/team/decisions_log.md.example → decisions_log.md`:
   contexto → decisión → consecuencias.

> A partir de aquí el dev no gestiona qué archivo contiene qué: Claude Code mueve
> el exceso del contexto a `session_log.md`, la arquitectura a
> `knowledge/extracted/architecture.md` y las decisiones a `decisions_log.md`,
> mostrando siempre el diff para aprobación.

## Paso 4 — Especializa los prompts (opcional pero recomendado)

Los prompts en `prompts/` (7 archivos: 5 agentes + orchestrator + meta)
funcionan tal cual para cualquier proyecto. Cada uno indica en su
docstring qué personalizar. Para especializarlos agrega al final de
cada uno las reglas específicas de tu dominio. Ejemplo:

```python
# Al final de development_prompt.py de tu proyecto:
DEVELOPMENT_SYSTEM_PROMPT += """

## Reglas específicas de [mi-proyecto]
- Usa siempre el logger de [mi-librería] con campos semánticos
- Interfaces máximo 5 métodos (convención del equipo)
- [tus reglas específicas aquí]
"""
```

⚠️ No quites las secciones estándar del workspace (Capa 1):
"Lo que NUNCA hago", "Manejo de errores", "Pilares del equipo" y la
"Auditoría cultural" — aplican a todos los proyectos.

## Paso 5 — Crea el knowledge base

Crea los archivos de conocimiento específico de tu proyecto:
```
knowledge/
├── extracted/    ← ejecuta el agente de arquitectura para generarlo
├── professional/ ← conocimiento técnico de tu dominio
└── team/         ← convenciones y decisiones de tu equipo
```

Para generar un borrador de `extracted/` sin modelo (citas verificadas, no sobrescribe):
```
minka knowledge init --project [mi-proyecto]            # muestra el borrador y el diff
minka knowledge init --project [mi-proyecto] --apply    # lo copia a knowledge/extracted/
```

## Paso 6 — Agrega las rutas de tus repos

En el `config.py` del proyecto (`minka new` ya lo deja escrito):
```python
REPOS = {
    "repo1": "repo1",   # relativa a REPOS_ROOT; una ruta absoluta se usa tal cual
}
```

Lo propio de tu máquina va en `<DATA_DIR>/config_local.py`: `REPOS_ROOT` (la carpeta donde
clonas los repos) y, si un repo vive en otro lado, `REPOS_OVERRIDES = {"repo1": "/otra/ruta"}`.

Arranca: `minka --project [mi-proyecto]` (dentro de un repo del proyecto basta `minka`).

---

## Notas

- `REPOS` va en el `config.py` del proyecto (alias y rutas relativas, iguales para todo
  el equipo); las rutas de TU máquina (`REPOS_ROOT`, `REPOS_OVERRIDES`) van en
  `<DATA_DIR>/config_local.py`.
- Los `.md` genéricos del motor (go_best_practices,
  hexagonal_architecture, design_patterns, code_review_checklist) se
  cargan automáticamente por fallback — no los copies al proyecto.

---

## Lo que puedes personalizar libremente (Capa 3)

✓ Prompts de agentes — especialízalos para tu dominio
✓ Knowledge base — agrega todo el contexto que necesites
✓ Config del proyecto — tus repos, tools y knowledge
✓ <DATA_DIR>/active-context/[proyecto].md — tu memoria de sesión

## Lo que debes respetar siempre (Capa 1)

Los pilares del equipo (`TEAM_PILLARS` en el `config.py` del proyecto) aplican
a todos los proyectos. Ejemplo:
- Urgencia: solución más simple que resuelve el problema
- Curiosidad: justifica decisiones con datos
- No ego: código legible para cualquier seniority
- Misión: conecta el código con el impacto en el negocio

También son Capa 1 las secciones estándar de los prompts:
"Lo que NUNCA hago" y "Manejo de errores" (Stop→Report→Propose→Ask).

## Lo que modificas con cuidado (Capa 2)

Si necesitas cambiar algo en `core/`, lee primero
`ADVERTENCIAS_CORE.md` — afecta todos tus proyectos.
