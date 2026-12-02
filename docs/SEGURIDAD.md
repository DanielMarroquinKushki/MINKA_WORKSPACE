# Seguridad y privacidad de minka

Qué guarda minka en disco, qué envía y a quién, cómo apagar cada cosa, qué cambia el modo privado y qué
NO puede garantizar un permiso 0600 frente a otro proceso del mismo usuario. Todo lo afirmado tiene
`archivo:línea` en el código; lo no verificado se marca como tal. Sin rutas de usuario: `<DATA_DIR>` es la
carpeta de datos (`MINKA_HOME`), `~/.cache` la caché del usuario.

## 1. Qué guarda minka y dónde

| Archivo | Contenido | Permisos | Retención | Lo escribe |
|---|---|---|---|---|
| `<DATA_DIR>/output/logs/agent_runs.jsonl` | ts, agente, iteraciones, usage y, SIN modo privado, la tarea completa y 500 caracteres de la respuesta (redactados). En modo privado: `task_sha` (16 hex), `task_len`, `result_len`. | 0600 / carpeta 0700 | `AGENT_LOG_KEEP_DAYS` (14; 7 en privado) | `core/agents/base_agent.py` `_log` |
| `agent_runs.jsonl.1` | Copia de seguridad con el MISMO corte que el original (no conserva lo retirado) | 0600 | se borra a los `AGENT_LOG_COPY_KEEP_DAYS` (14) sin reescribirse | `core/retention.py` |
| `output/metrics/runs/<día>.jsonl` | run_id, fuente, proyecto, cwd (`~/…`; en privado solo el último componente), router, razón, contadores, costo, `prompt_hash`; `reasoning` del planner redactado (en privado `null`) | 0600 / 0700 | `METRICS_KEEP_DAYS` (90) | `core/metrics.py` |
| `output/metrics/baseline_v3.json` | agregados numéricos | 0600 | manual | `core/metrics.py` |
| `*.lock` junto a cada JSONL | vacíos (cerrojo `flock`) | 0600 | — | `core/metrics.py` |
| `output/trace/<día>/<run_id>.jsonl` | eventos route/turn/tool con argumentos ≤500 caracteres redactados; en privado solo `<str:N>` | 0600 / 0700 | `TRACE_KEEP_DAYS` (7) | `core/trace_log.py`; apagado salvo `TRACE_ENABLED` o `--trace` |
| `output/state/current_run.json` | tarea, plan y resultados de la corrida en curso (resume). Redactado. En privado NO se escribe. Se borra al terminar; si la corrida muere queda huérfano: `minka doctor` avisa y `minka doctor --limpiar` lo borra | 0600 / 0700 | hasta cerrar la corrida | `core/orchestrator/orchestrator.py` |
| `output/receipts/<día>.md` | archivo, razón y hash de cada cambio aprobado | 0600 / 0700 | manual | `core/orchestrator/approval_gate.py` |
| `output/knowledge_draft/<p>/` | borrador de arquitectura del repo (`knowledge draft`) | 0600 / 0700 | manual | `core/knowledge/extractor.py` |
| `projects/<p>/memoria/pendientes/<id>.json` | propuestas de memoria en cuarentena (0.2.18): id, fecha, texto de una afirmación con cita, citas, estado; nunca el pedido del usuario | 0600 / 0700 | `MEMORIA_KEEP_DAYS` (30); rechazadas se borran | `core/memory/memoria.py` |
| `projects/<p>/evals/routing_feedback.jsonl`, `response_feedback.jsonl` | `/mal`, `/bien`: pedido normalizado ≤120 caracteres o su sha (en privado SIEMPRE el sha), nota ≤80 (en privado vacía) | 0600 / 0700 | `FEEDBACK_KEEP_DAYS` (90) | `core/evaluator/routing_feedback.py` |
| `projects/<p>/evals/cases.json`, `routing_cases.draft.json` | preguntas de evaluación | 0600 | manual | `core/evaluator/quality_evals.py`, `routing_feedback.py` |
| `<DATA_DIR>/.chromadb/` (solo con `RAG_ENABLED`) | código fuente troceado en crudo con su ruta, y los `.md` de knowledge (en privado, o con `--sin-team`, sin `knowledge/team/`) | directorios 0700, archivos 0600 (`harden_chroma_dir`) | sin retención; `--index-*` incremental; `--sin-team` deja copia `.chromadb.pre_<fecha>` | `core/tools/rag/indexer.py`, `chroma_client.py` |
| `--json-out <archivo>` | `ok`, agente, respuesta, usage y, salvo en privado, la tarea | el de la carpeta destino | manual | `main.py` `_write_json_out` |
| `~/.cache/chroma/onnx_models/…` | modelo local de embeddings (~80 MB), lo baja Chroma una vez | del usuario | manual | `chromadb` (ver §2) |
| `<DATA_DIR>/config_local.py`, `.env` | perfil AWS, backend, rutas de repos | 0600 desde 0.2.17 (`minka init` usa `copy_private`/`write_private`; `minka doctor --reparar-permisos` corrige lo anterior) | — | `core/project_scaffold.py` |

Lo que viaja en memoria y NUNCA se escribe: el historial de la sesión (`core/memory/conversation_memory.py`),
el contexto vivo y las decisiones que se añaden al mensaje user, los resultados de las tools.

## 2. Qué envía minka y a quién

- **Modelo**: Amazon Bedrock mediante la sesión SSO del perfil configurado (`aws_session_manager.py`) o la API
  directa de Anthropic con `ANTHROPIC_API_KEY`. Va: prompt de sistema del agente + knowledge del proyecto
  (`base_agent.py` `_system_param`), contexto vivo (`active-context/<p>.md`), decisiones y alcance, historial
  de la sesión, el pedido, el perfil de respuesta y los resultados de las tools. `security.redact` se aplica
  a los resultados de las tools (`base_agent.py` `_execute_tools`) y, desde 0.2.9, al knowledge del system
  (solo ese bloque, no el prompt de identidad), al contexto vivo, a las decisiones y a los recuerdos
  (`_redact_input`). El pedido del dev y el historial de la sesión NO se redactan al enviarse (sí al
  escribirse en disco). Límite: la redacción es por forma (clave AWS, llave privada, JWT, Bearer, PAN válido
  por Luhn que no sea un mismo dígito repetido); puede dar falsos positivos sobre tokens tipo KCV con 13-19
  dígitos pegados a `=` y no mira las marcas `<!-- ejemplo -->` del knowledge. El conteo por tipo va a las
  métricas y a la línea "redactado en entrada: N"; los valores, nunca. Nada de esto se almacena fuera de la
  máquina por minka.
- **Chroma (RAG)**: cliente local (`PersistentClient`) con `anonymized_telemetry=False`
  (`chroma_client.py`). En chromadb 1.5.x el emisor de telemetría es un no-op; se fija igual como defensa (el
  núcleo en Rust: no verificado). OpenTelemetry solo exporta si se configura `chroma_otel_collection_endpoint`,
  que minka no toca. La función de embeddings es explícita: la misma ONNX MiniLM local que Chroma trae por
  defecto, con `HF_HUB_OFFLINE=1`; si el modelo no está en caché NO se descarga y falla con instrucciones;
  `--permitir-descarga` lo baja una vez desde el bucket público de Chroma.
- **Apagado por defecto y con dependencia opcional**: reranker (`sentence-transformers`, descarga de Hugging Face
  si se activa `RERANK_ENABLED`), memoria vectorial mem0 (`VECTOR_MEMORY_ENABLED`), Langfuse
  (`OBSERVABILITY_ENABLED`, `PROMPT_REGISTRY_ENABLED`), juez deepeval (`DEEPEVAL_TELEMETRY_OPT_OUT=YES` fijado en
  `config.py`). `minka doctor` no sale a la red. No hay `requests`/`httpx`/`urlopen` propios en el código.

### `knowledge init --with-model` (0.2.21)

- **Qué se envía**: solo archivos con seguimiento de git (`git ls-files`) de los repos de REPOS, con prioridad
  `package.json`, `tsconfig*.json`, `serverless.yml`, README, `go.mod`/`pyproject.toml` y después el código del stack,
  cada línea precedida por su cita `alias/ruta:línea`. Nunca: `.env*`, `*.pem`, `*.key`, `*.p12`, `*.jks`, `id_rsa*`,
  `credentials`, `secrets*`, `.aws/`, `vendor/`, `node_modules/`, binarios, archivos de más de
  `KNOWLEDGE_MODEL_MAX_FILE_BYTES` (60 KB) ni más de `KNOWLEDGE_MODEL_MAX_TOTAL_CHARS` (120.000 caracteres) en total;
  también se aplican los `EXCLUDE_PATTERNS` de `core/security.py`.
- **Qué se redacta**: cada archivo pasa por `security.redact` (clave AWS, llave privada, JWT, Bearer, PAN) y por
  `security.scan_text`; un hallazgo excluye el archivo entero. La salida del modelo pasa otra vez por `redact` y
  `scan_text` antes de escribirse.
- **Antes de llamar**: estimado de coste (caracteres/2,6 tokens + 2.000 de salida, tarifa de lista) que se corta si
  supera `--max-usd` (1,00 por defecto), tope de sesión y ráfaga (`budget`) y confirmación por `ApprovalGate` (recibo en
  `output/receipts/`; en privado el plan no lista archivos). `--yes` salta la confirmación.
- **Qué se escribe**: solo el borrador en `output/knowledge_draft/<p>/` (0600/0700). `knowledge/extracted/` únicamente
  con `--apply`, igual que sin modelo. Cada afirmación lleva una cita verificada con `citation_check`; sin cita válida
  se descarta, con ruta real pero línea o símbolo que no cuadran queda `[revisar]`; cada sección lleva la marca
  "generado con modelo". El prompt del borrador vive en `core/knowledge/model_draft.py`, fuera de `prompt_hash`.
- **Privado**: `MINKA_PRIVATE=1` no escribe traza ni métricas de esta llamada (no las hay) y el recibo solo lleva
  conteos.

## 3. Cómo apagar cada cosa

| Qué | Cómo |
|---|---|
| Texto de tareas/respuestas en disco | `MINKA_PRIVATE=1` (ver §4) |
| Traza por corrida | no pasar `--trace` ni poner `TRACE_ENABLED` (default apagada) |
| Resume de corridas (`current_run.json`) | `MINKA_PRIVATE=1`; limpieza: `minka doctor --limpiar` |
| Índice RAG | `RAG_ENABLED = False` en `config_local.py`; borrar `<DATA_DIR>/.chromadb` y `~/.cache/chroma` |
| `knowledge/team/` en el índice | `MINKA_PRIVATE=1` o `minka --index-knowledge --sin-team` (copia previa automática) |
| Descarga del modelo de embeddings | nunca sin `--permitir-descarga` |
| Telemetría de Chroma / deepeval / Hugging Face | fijadas en código (`Settings`, `DEEPEVAL_TELEMETRY_OPT_OUT`, `HF_HUB_OFFLINE`) |
| Retención | `AGENT_LOG_KEEP_DAYS`, `AGENT_LOG_COPY_KEEP_DAYS`, `FEEDBACK_KEEP_DAYS`, `METRICS_KEEP_DAYS`, `TRACE_KEEP_DAYS`; borrado manual: `minka stats --purge --que <metricas|logs|feedback|todo>` |
| Feedback `/mal`, `/bien` | no usarlos; `minka stats --purge --que feedback` |
| `--json-out` con la tarea | `MINKA_PRIVATE=1` |

## 4. Modo privado (`MINKA_PRIVATE=1`)

Solo contadores, ids y hashes en disco: `agent_runs.jsonl` sin tarea ni vista previa; métricas sin `reasoning`
y con `cwd` reducido; traza con tipo y longitud; feedback con sha y nota vacía; sin `current_run.json`;
`--json-out` sin `task`; `knowledge/team/` fuera del índice. Retención de `agent_runs` a 7 días.

Se pierde: depurar una corrida por su texto (`agent_runs.jsonl`), reanudar una corrida interrumpida, convertir
`/mal` en casos de routing (`--from-feedback` necesita el pedido), `/detalle` tras reiniciar el proceso,
`knowledge draft` sigue disponible (es 0600). Se mantiene: costos, cache, router, salud, `prompt_hash`, evals
(puntúan en memoria), la comprobación de ausencias (usa el texto mostrado, en memoria). No cambia lo que viaja
al modelo ni el `prompt_hash`.

`minka doctor --privado` resume modo, retención y qué de `knowledge/team/` sigue indexado (solo rutas).

## 5. Límites del 0600

Un permiso 0600 solo frena a OTROS usuarios del sistema. Cualquier proceso que corra con el mismo usuario (un
agente de inventario, un IDE, un recolector de actividad) puede leer `<DATA_DIR>` completo, `~/.cache/chroma`,
`~/.local/share/uv` y la memoria del proceso de minka. Además, el pedido pasa como argumento de línea de
comandos (`minka "pedido"`) y se ve en la lista de procesos mientras corre; el REPL evita eso.

Mitigable: `MINKA_HOME` en un volumen cifrado que se monte solo al trabajar; `MINKA_PRIVATE=1`; retenciones
cortas; `RAG_ENABLED=False` si el código no debe quedar troceado en un índice local (chromadb no cifra:
solo a nivel de volumen). No mitigable desde minka: lectura en caliente por un proceso del mismo usuario,
la memoria del proceso, lo que el propio shell o el IDE registren de la terminal.

## 6. Preguntas para el equipo de la otra herramienta

1. ¿Recoge contenido de archivos o solo metadata (nombres, tamaños, fechas, procesos)?
2. ¿Lee `~/.cache`, `~/.local/share/uv` o `~/Documents`? ¿Con qué frecuencia?
3. ¿Captura argumentos de línea de comandos de los procesos (ahí va el pedido con `minka "…"`)?
4. ¿Captura transcripciones, hooks o salidas de Claude Code u otras herramientas de terminal?
5. ¿Las exclusiones por ruta son configurables? ¿Podemos excluir `MINKA_HOME`, `~/.cache/chroma` y los repos?
6. ¿Cuál es el destino y la retención de lo recogido, y quién puede consultarlo?
