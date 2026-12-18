# Onboarding — minka (dev-agent)

Dos recorridos: **usuario nuevo** (6 pasos, de cero a la primera consulta) y
**usuario actual que agrega un proyecto**. Todo lo que es tuyo (rutas de repos, perfil
AWS, API key, contexto vivo) vive en el directorio de datos, nunca en el repo del motor.

El directorio de datos es `MINKA_HOME` si está definido, o `~/.minka/` si no. Si tu
equipo guarda `projects/` y `active-context/` en un workspace compartido, exporta
`MINKA_HOME` apuntando a su carpeta `dev-agent/` antes de empezar.

---

## Primeros pasos

Con minka ya instalado, de cero a la primera pregunta son tres pasos:

1. **Crear el proyecto**: `minka new <nombre>` (si nunca configuraste minka, antes `minka init`).
   Pregunta los repos, el stack y si aplica PCI, deja el contexto vivo listo y corre `minka doctor`.
2. **Indexar** (solo si activaste la búsqueda semántica): `minka --index-repos --project <nombre>`.
   Es incremental; repítelo tras cambios grandes. Sin índice minka igual lee, lista y busca con grep.
3. **Arrancar**: `minka` dentro de un repo del proyecto, o `minka --project <nombre>` desde
   cualquier carpeta. `/ayuda` dice por dónde empezar.

Si corres `minka` en una terminal sin haber creado ningún proyecto, bajo el error aparecen estos
mismos pasos (en scripts, pipes y el bridge la salida no cambia). El detalle de cada uno sigue abajo.

---

## Usuario nuevo: 4 comandos

```bash
# 1. Instalar (Python ≥ 3.12 y uv). Con búsqueda semántica: 'minka-workspace[rag] @ git+…'
uv tool install git+https://github.com/DanielMarroquinKushki/MINKA_WORKSPACE

# 2. Configuración personal (directorio de datos, config_local.py, .env, backend). No sobrescribe.
minka init

# 3. Proyecto: detecta el stack del primer repo (go.mod / pyproject.toml / package.json),
#    escribe STACK, COMPLIANCE y REPOS en projects/<p>/config.py, corre el doctor y sale.
#    `minka new` es el alias de `minka --new-project`: mismo flujo, mismas opciones.
minka new mi-proyecto --repo api=~/code/svc-api --repo core=~/code/svc-core
#    interactivo (pregunta repos, stack y si aplica PCI):  minka new mi-proyecto
#    sin preguntas para scripts:  … --stack python --compliance pci --yes

# 4. Verificar y empezar (dentro de un repo del proyecto no hace falta --project:
#    minka infiere el proyecto por el directorio actual y lo anuncia "(por cwd)")
cd ~/code/svc-api
minka doctor
minka "¿dónde se resuelve el token en el repo api?"
```

Orden de resolución del proyecto activo: `--project` > directorio actual (el repo donde
estás, también por symlink) > `DEFAULT_PROJECT` de `config_local.py`. Si el repo pertenece a
dos proyectos y ninguno es el default, minka pregunta en terminal y falla con la lista en
scripts; el bridge exige siempre `--project`.

Notas: Bedrock requiere `minka-sso` una vez (perfil SSO); API directa, `ANTHROPIC_API_KEY`
en `<DATA_DIR>/.env` y `LLM_BACKEND=anthropic`. Si todos los repos comparten carpeta,
`--new-project` los deja relativos y fija `REPOS_ROOT` en `config_local.py`; si no, quedan
absolutos. Nunca sobrescribe un proyecto existente. Las consultas puntuales salen breves con
citas `archivo:línea` ("en detalle" o `--completo` para la versión larga); `--plain` imprime
sin Markdown; `minka stats` muestra tokens, costo y la línea base (`prompt_hash`).
En el REPL, Enter envía y Alt+Enter inserta un salto de línea; un pegado de 3+ líneas (o 500+
caracteres) se muestra como `[Pegado #N +M líneas]` y se expande al enviarlo.

## Cargar contexto (lo mínimo para que el agente vea tu código)

1. **REPOS** declarados en `projects/<p>/config.py` (los crea `--new-project`); `minka doctor`
   debe mostrar `Repos n/n`.
2. **Índice de código**: `minka --index-repos --project <p>` (requiere `RAG_ENABLED = True` y el
   extra `[rag]`). Incremental: solo reindexa lo que cambió; repítelo tras cambios grandes.
3. **Contexto vivo**: `active-context/<p>.md` (lo crea `--new-project`, ~20 líneas máximo):
   ticket actual, alcance, bloqueo y próximo paso. Viaja al agente en cada consulta y
   responde "¿en qué quedamos?" sin gastar tokens.
4. **Knowledge**: `minka knowledge init --project <p>` genera un borrador determinista ($0, sin
   modelo; stacks python y go) con árbol, módulos, imports internos, README, manifiesto y git
   log, todo con citas `archivo:línea` verificadas o `[verificar]`. Escribe en
   `output/knowledge_draft/<p>/` y muestra el diff; `--apply` lo copia a `knowledge/extracted/`
   sin sobrescribir (si ya existe, deja `.new`). Antes de leer nada excluye `.env*`, `*.pem`,
   `*.key`, credenciales, `vendor/`, `node_modules/`, `.venv/` y aborta si detecta patrones de
   secretos, listando `ruta:línea` sin el valor. Luego `minka knowledge check --project <p>`
   avisa cuando queden citas rotas.

**Qué NO poner** en active-context, knowledge ni prompts: secretos, llaves privadas, tokens,
API keys, PAN u otros datos de tarjeta, credenciales de SSO ni URLs internas con token. Todo
eso viaja al modelo; las rutas de repos y los nombres de archivo sí son necesarios.

---

## Usuario actual: agregar un proyecto

1. `minka new nuevo-proyecto` (o `minka new` y responde el nombre; `minka --new-project` hace lo
   mismo). Pregunta los repos, el stack, si aplica PCI y si se activa la búsqueda semántica, y
   deja `REPOS`, `STACK` y `COMPLIANCE` escritos en `projects/nuevo-proyecto/config.py`. Sin
   preguntas: `minka new nuevo-proyecto --repo pos=/ruta/a/svc-pos --repo core=/ruta/a/svc-core --yes`.
2. Los repos quedan en el `config.py` del proyecto, no en `config_local.py`. Si comparten
   carpeta se guardan relativos y `REPOS_ROOT` se fija en `<DATA_DIR>/config_local.py`; para
   sumar o mover uno después, edita `REPOS` en el proyecto o, si la ruta solo cambia en tu
   máquina, usa `REPOS_OVERRIDES` en `config_local.py`:
   ```python
   REPOS_OVERRIDES = {"core": "/otra/ruta/a/svc-core"}
   ```
3. Completa `projects/nuevo-proyecto/config.py` (CORE_MODULE_NAME, PR_CHECKLIST,
   AGENT_KNOWLEDGE, AGENT_TOOLS) y genera el knowledge con
   `minka knowledge init --project nuevo-proyecto` (ver "Cargar contexto").
4. Si el contexto vivo del equipo vive fuera del directorio de datos, apunta
   `ACTIVE_CONTEXT_DIR` en `config_local.py` a esa carpeta.
5. Verifica: `minka doctor --project nuevo-proyecto` (el alta ya lo corre una vez) y, cuando
   haya knowledge, `minka knowledge check --project nuevo-proyecto` (citas rotas → exit 1).
6. Trabaja con `minka` dentro de un repo del proyecto, con `minka --project nuevo-proyecto` o
   fijando `DEFAULT_PROJECT`. Si `DEFAULT_PROJECT` apunta a un proyecto que ya no existe, minka
   lo dice y sale con 2; `minka new`, `minka init` y `minka --help` siguen funcionando.

---

## Si algo falla

| Síntoma | Qué hacer |
|---|---|
| "Sesión AWS expirada" | `aws sso login --profile <perfil>` en otra terminal; el agente retoma |
| `minka doctor` marca REPOS en ✗ | corrige `REPOS` en `projects/<p>/config.py`, o `REPOS_ROOT` / `REPOS_OVERRIDES` en `config_local.py` (las rutas deben existir en tu disco) |
| "DEFAULT_PROJECT='X' no existe" | crea el proyecto con `minka new X` o corrige `DEFAULT_PROJECT` en `config_local.py` |
| El agente no encuentra el contexto vivo | revisa `ACTIVE_CONTEXT_DIR` y que exista `<proyecto>.md` |
| Respuesta con `⚠ no existe` junto a una cita | el archivo citado no está en REPOS: la cita es falsa o el repo cambió |
| Salida con formato raro | `minka --plain` o `MINKA_PLAIN=1` |
