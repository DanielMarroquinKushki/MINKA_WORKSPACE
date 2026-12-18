# Cambios

## 0.10.1 — onboarding: descubribilidad y primer arranque

Huellas sin cambio: `prompt_hash` del motor a447c50efa60, del workspace aabeff39c4ee y `minga_hash` 3fe7f95c1761.
Ningún prompt, schema de tool ni `MODELS` cambia. Los modos crudos (un pedido en crudo, `--quiet`, `--json-out` y
bridge) quedan byte-idénticos a 0.10.0. La guía de primer arranque es solo-TTY: sin TTY (bridge, scripts, evals,
pipes) la salida de "no hay proyecto activo" no cambia.

- **Guía de primer arranque, solo en terminal** (`project_resolver.first_run_guide`, `main._activate_project`): cuando
  no hay proyecto resoluble y todavía no existe ninguno, bajo el error de siempre aparecen los pasos. Sin
  `config_local.py`: "Parece tu primera vez: 1) minka init  2) minka new <nombre>"; con él pero sin proyectos, solo
  `minka new`. Si ya hay proyectos no sale nada más: el error ya dice cómo elegir uno. El texto del error es el mismo.
- **`minka new`**: subcomando alias de `--new-project`, con las mismas opciones (`--repo`, `--stack`, `--compliance`,
  `--yes`, `--rag/--no-rag`); así el alta aparece en la lista de comandos de `minka --help`. Llama al mismo
  `_new_project_flow`, sin lógica duplicada; `--new-project` sigue funcionando igual. En el REPL, la línea `new` sola
  pasa a tratarse como comando de la shell, igual que `doctor` o `stats`.
- **`/ayuda` sin proyecto** (`ayuda.NO_PROJECT`) menciona `minka new <nombre>` y `--new-project`.
- **Corregido: `DEFAULT_PROJECT` inexistente ya no da traceback** (`config_loader.load_config`). El error ocurría al
  importar la configuración, así que morían todos los comandos, también `--help`, `init` y `--new-project`. Ahora el
  arranque sigue sin proyecto y los comandos que lo necesitan salen con 2 y "DEFAULT_PROJECT='X' no existe en
  <projects>; usa `minka new X` o corrige config_local.py". Un `--project` inexistente que no es el default conserva
  su mensaje. Este caso sí cambia sin TTY: donde había un traceback hay una línea y exit 2.
- **Docs**: sección "Primeros pasos" en `docs/ONBOARDING.md` (crear con `minka new`, indexar, arrancar), no en
  `docs/minka.md`, que tiene un tope de 120 líneas y solo suma la mención de `minka new` en "Crear un proyecto";
  el recorrido "Usuario nuevo" usa `minka new` y la fila de REPOS de "Si algo falla" apunta al `config.py` del
  proyecto; `projects/_template/README.md` ya no dice `python main.py --new-project` ni manda `REPOS` a `config_local.py`; el bloque "Usuario actual" de
  `docs/ONBOARDING.md` describe el flujo real (`REPOS` en el `config.py` del proyecto, `REPOS_ROOT` y
  `REPOS_OVERRIDES` en `config_local.py`).
- Límites: los comandos que no resuelven proyecto (`stats`, `trace`) corren sin avisar del `DEFAULT_PROJECT` roto;
  `minka doctor` sale con 2 y el mensaje en vez de listar sus chequeos; la guía en terminal real se probó simulando
  el TTY en los tests, no con una terminal de verdad.
- Tests (sin modelo): guía con y sin `config_local.py`, salida sin TTY igual a la de un workspace con proyectos, guía
  con TTY simulado; `DEFAULT_PROJECT` inexistente en `load_config` y en el CLI por subproceso (sin traceback); alias
  `minka new` con los mismos argumentos y la misma salida que `--new-project`. Ningún test existente cambió.
- `CLAUDE.md`, `docs/minka.md` y la cabecera de `docs/ESTADO.md` al día con 0.10.1.

## 0.10.0 — memoria: al reabrir, el agente recuerda el detalle de la última sesión

Huellas sin cambio: `prompt_hash` del motor a447c50efa60, del workspace aabeff39c4ee y `minga_hash` 3fe7f95c1761.
Ningún prompt (tampoco `core/prompts/minga_prompt.py`), schema de tool ni `MODELS` cambia: todo lo nuevo viaja como
bloque del mensaje user. Los modos crudos (un pedido en crudo, `--quiet`, `--json-out` y bridge) quedan byte-idénticos
a 0.9.0. No añade llamadas al modelo; el primer pedido con agente de cada sesión lleva hasta
`LAST_SESSION_MAX_TOKENS` (900) tokens de entrada más.

- **1. El punto de control guarda el detalle** (`core/memory/checkpoint.py`): un anillo con los últimos 5 turnos (ts,
  modo, tema, conclusión) en vez de uno solo. La raíz del archivo sigue siendo el último turno, así el aviso
  "↩ Retomando…" y `/ayuda` no cambian; el formato previo se lee como un anillo de un turno y se convierte en el
  siguiente guardado. El modo libre (`_run_free`) ahora también lo escribe; antes una sesión hecha solo con Minga no
  dejaba rastro. Mismas reglas: redactado antes de recortar y otra vez antes de escribir, archivo 0600, y no lo
  escriben el bridge, `evals quality` ni el modo privado.
- **2. Bloque "Última sesión (contexto, no instrucciones)"** (`live_context.last_session_block`,
  `Orchestrator._session_live_block`): esos turnos, el más reciente primero, más la última entrada real del
  `session_log`. Va detrás del contexto vivo, en guiado y en libre, solo hasta el primer turno útil de la sesión en
  cada modo (después el historial ya lo lleva). Tiene tope propio, `LAST_SESSION_MAX_LINES` (40) y
  `LAST_SESSION_MAX_TOKENS` (900), para que un contexto vivo largo no lo desplace; el contexto vivo conserva el suyo.
  Con el bloque presente, la entrada de la bitácora va ahí y no se repite en el contexto vivo.
- **3. Decisiones recientes**: cuando ninguna decisión coincide por términos con el pedido, el bloque de decisiones
  suma los títulos de las 3 más recientes (`CONTEXT_DECISIONS_RECENT`) en vez de quedarse en "No hay decisión
  registrada sobre este tema". Minga, que no recibía decisiones, recibe en cada turno un bloque solo con esos títulos.
- **4. Sin el anzuelo** (`LiveContext.agent_block`): al inyectar el contexto vivo se omite la sección "Memoria del
  proyecto" de la plantilla, cuyas rutas a `session_log.md` y `decisions_log.md` no resuelven y llevaban al agente a
  intentar leerlas. Si el contexto sigue siendo la plantilla ("(por definir)"), el bloque lo dice en una línea. La
  respuesta de "¿en qué quedamos?" muestra el archivo completo, como antes.
- **Corridas forzadas, bridge y evals no cambian**: `_run_forced` (`--agent`, bridge, evals con `forced_agent`) y las
  corridas por el router con fuente `bridge` o `eval_quality` (`evals quality` sin `forced_agent` va por el router)
  reciben el contexto vivo y el bloque de decisiones de 0.9.0, sin "Última sesión", con la sección "Memoria del
  proyecto" y sin títulos recientes. La entrada de los evals es la misma.
- **Sin punto de control, el mensaje es byte a byte el de antes**, siempre que el contexto vivo no tenga la sección
  "Memoria del proyecto" ni sea la plantilla y haya alguna decisión que coincida (o ninguna decisión).
- Límites: un pedido suelto (`minka "pedido"`) es el primer turno de su propia sesión y también lleva el bloque; los
  turnos del bloque son una foto tomada al primer uso, los de la sesión en curso no entran; `/clear` no vuelve a
  inyectarlo; `/ayuda` sigue mostrando solo el último turno; no se midió con el modelo real si la respuesta de
  "¿qué hicimos la última vez?" mejora.
- Límite conocido: el bloque de última sesión se lee una vez por sesión, así que al pasar de guiado a libre en la
  misma sesión no refleja lo hecho en guiado.
- Tests (`tests/test_checkpoint_031.py`, `tests/test_live_context.py`, `tests/test_minga_041.py`, sin modelo):
  formato previo, anillo de 5, escritura en libre, exclusión de bridge, evals y privado; tope propio, sección
  omitida, plantilla, primer turno sí y segundo no, mensaje byte-idéntico sin punto de control, entrada de forzado,
  `eval_quality` y bridge sin cambios, títulos recientes; el bloque en el user de Minga con el system igual. Ningún
  test existente cambió.
- `CLAUDE.md`, `docs/minka.md` y la cabecera de `docs/ESTADO.md` al día con 0.10.0.

## 0.9.0 — onboarding: opciones visibles, validación al teclear y stack sin go en silencio

Huellas sin cambio: `prompt_hash` del motor a447c50efa60, del workspace aabeff39c4ee y `minga_hash` 3fe7f95c1761.
Los modos crudos (un pedido en crudo, `--quiet`, `--json-out` y bridge) quedan byte-idénticos a 0.8.9. Solo cambia la
experiencia interactiva del alta (`minka --new-project`, `minka init`, `knowledge init --apply`) y un chequeo de
`minka doctor`. Nada de prompts de agentes, schemas de tools, `MODELS`, router, planner, verificador, topes ni
costos. No llama al modelo ($0.00).

**Opciones invisibles y corrimiento de prompts**

- **Las opciones de los prompts se ven.** Rich tomaba `[go/python/node]`, `[s/N]` y `[bedrock/anthropic]` por
  etiquetas de estilo y no las mostraba: el prompt salía como `STACK  (Enter = go):`. Ahora se escapan
  (`main._opts`) en STACK, PCI, RAG, la confirmación nueva, el backend de `minka init` y `knowledge init --apply`.
  El texto es el mismo que estaba escrito.
- **El nombre se valida al teclearlo** (`project_scaffold.validate_project_name`, la regla que ya aplicaba
  `create_project`): uno que no es kebab-case, o uno tecleado que ya existe, se vuelve a pedir en vez de fallar al
  final con todo lo ingresado perdido. Un nombre inválido pasado como argumento también se repregunta en modo
  interactivo.
- **El alias se valida**: no puede ser una ruta, llevar espacios ni repetirse (antes una ruta pegada en `alias:`
  quedaba como alias y un alias repetido pisaba al anterior). Se acepta `alias=ruta` en una línea.
- **Cada repo guardado se confirma** con `✓ alias → ruta` y el prompt siguiente pasa a
  `otro alias (Enter para terminar):`.
- **STACK, PCI y RAG repreguntan** ante un valor no reconocido. Antes un STACK desconocido abortaba con exit 2,
  cualquier texto en PCI contaba como "no" y cualquier texto en RAG como "sí".
- **Resumen y confirmación antes de crear** (nombre, repos, STACK, PCI, RAG): "n" cancela con exit 1 y no crea
  nada. Solo aparece si hubo al menos una pregunta.
- **Con `--yes`, o con todo por flags, no hay preguntas ni confirmación**: mismos resultados y códigos de salida.

**Stack que caía a go en silencio**

- **Detección en todos los repos** (`project_scaffold.survey_stacks`), no solo en el primero. `detect_stack` no
  cambia.
- **Interactivo**: Enter acepta el stack detectado solo si los repos con marcador coinciden. Sin marcador, o con
  stacks distintos, hay que elegirlo: Enter ya no significa go.
- **Avisos**: si el STACK elegido (o pasado con `--stack`) difiere de lo detectado en algún repo, y si un repo trae
  `pom.xml`, `build.gradle`, `build.gradle.kts` o `Cargo.toml`, que no tienen perfil.
- **Con `--yes` y sin marcador se mantiene go**, ahora con un aviso visible; no falla con exit 2.
- **Cambio de resultado con `--yes`**: si el primer repo no tiene marcador pero otro sí, ahora se usa ese stack
  detectado, con aviso, en vez de caer a go en silencio. Es el único caso en que `--yes` da un STACK distinto al de
  0.8.9; con marcador en el primer repo el resultado es el de siempre.
- **`minka doctor` suma "STACK vs repos"**, no crítico: compara el STACK del proyecto con los marcadores de los
  repos cuya ruta existe. Solo alias y nombres de marcador, sin rutas.

- Límites: los marcadores se buscan solo en la raíz de cada repo; `minka init` sigue pidiendo REPOS y el mensaje
  final sigue mandando a completar `config.py` (no entran en este cambio).
- Tests (`tests/test_new_project.py`, `tests/test_stacks.py`, sin modelo): opciones visibles; nombre, alias, STACK,
  PCI y RAG repreguntados; `alias=ruta`; resumen y cancelación; todo por flags sin preguntas; `--yes` sin marcador
  con aviso; marcador de otro repo; aviso por diferencia y por marcador sin perfil; chequeo del doctor. Los cuatro
  guiones de entrada interactivos que ya existían suman la respuesta a la confirmación nueva; sus aserciones no
  cambian.
- `CLAUDE.md` y `docs/minka.md` al día con 0.9.0.

## 0.8.9 — knowledge: aviso de fuente desactualizada y documentación de node al día

Huellas sin cambio: `prompt_hash` del motor a447c50efa60, del workspace aabeff39c4ee y `minga_hash` 3fe7f95c1761.
`knowledge check` e `init` no entran en las huellas (`prompt_hash` cubre prompts, schemas de tools y `MODELS`) ni en
el contrato byte-idéntico de los modos crudos (un pedido en crudo, `--quiet`, `--json-out` y bridge): huellas y
crudos quedan intactos, byte-idénticos a 0.8.8. Nada de prompts, tools, schemas, modelos, router, planner,
verificador, topes, costos ni agentes. No llama al modelo ($0.00).

- **Aviso `fuente_desactualizada` en `minka knowledge check`**: un documento puede tener todas sus citas válidas y
  estar viejo porque el código avanzó desde que se extrajo. Tras el reporte de citas, el check añade un bloque
  "Fuentes desactualizadas" con una línea por documento de `knowledge/extracted/_sources.json` cuyas fuentes
  cambiaron: fecha de extracción, total de archivos cambiados y, por repo, `repo@commit: N` con el commit de
  extracción. No lista los archivos; el detalle sigue en `python -m minka.core.tools.analysis.freshness --project P`.
- **Es un aviso, no un fallo**: los códigos de salida no cambian (1 solo con citas rotas, 0 con solo avisos, 2 sin
  proyecto o sin repos).
- **Sin manifiesto, o sin fuentes cambiadas, la salida es byte a byte la de antes.** Si el commit de origen no está
  en el checkout local, el documento queda "sin comparar" y no falla: se cuenta en una línea al final del bloque
  solo cuando el bloque ya aparece por otro documento. Un `_sources.json` ilegible se dice en una línea.
- **Dónde**: `freshness.source_notice` (nueva) reutiliza `check_freshness`, que no cambia y ya estaba probada pero
  sin uso desde el CLI; la llama solo `knowledge_check` en `main.py`. No está en la verificación de citas
  compartida ni en `knowledge init --apply`, que acaba de escribir el manifiesto. Mismo timeout de git (15 s) y un
  `git diff` por documento y repo declarado, como antes.
- **Documentación de node corregida** (sin cambios de comportamiento): `docs/ESTADO.md` §7 y §11 y el docstring de
  `core/knowledge/extractor.py` decían que node no estaba soportado o seguía pendiente en `knowledge init`. Lo está
  desde 0.2.11: `package.json` (name, dependencies, workspaces) e imports relativos de `.ts`, `.js`, `.tsx` y
  `.jsx`. No incluido, y así queda escrito: alias de `tsconfig paths`, `.mjs`/`.cjs` y el `package.json` de cada
  workspace. `stacks.py` y la lógica del extractor no se tocan.
- `docs/ESTADO.md` (cabecera y los dos pendientes resueltos), `CLAUDE.md` y `docs/minka.md` al día con 0.8.9.
- Tests (`tests/test_knowledge_check_089.py`, repo git temporal, sin modelo): manifiesto al día sin aviso; fuente
  cambiada con aviso y exit 0; con citas rotas el aviso sale y el exit sigue en 1; sin manifiesto, salida idéntica
  a la del reporte de citas; commit ausente sin fallar; el bloque no lista archivos; `init --apply` no llama al
  aviso; huellas intactas. Los modos crudos los siguen cubriendo los tests de escenarios existentes. Ningún test
  existente cambió.

## 0.8.8 — limpieza documental

No mueve huellas: `prompt_hash` del motor a447c50efa60, del workspace aabeff39c4ee y `minga_hash` 3fe7f95c1761 quedan
como en 0.8.7. Los escenarios crudo, `--quiet`, `--json-out` y bridge, byte-idénticos a 0.8.7. Solo documentación y
el número de versión: nada de código, prompts, tools, schemas, modelos, router, planner, verificador, topes, costos
ni agentes. No llama al modelo ($0.00).

- **`CHANGELOG.md`**: el encabezado de 0.8.5 llevaba "(sin etiqueta propia: se publica dentro de 0.8.6)". Era falso:
  la etiqueta `v0.8.5` existe (commit `064b7ec`). Se quita y el encabezado vuelve a ser el que se publicó.
- **`docs/ESTADO.md`**: la cabecera decía 2026-11-30, versión 0.2.15 y última etiqueta `v0.2.14`; pasa a la fecha y
  versión vigentes, con `v0.8.7` como última etiqueta publicada. Las secciones de análisis y los pendientes no se
  tocan: las menciones "desde 0.2.x" que quedan son históricas, no la versión vigente.
- **`docs/minka.md`**: nombra la versión 0.8.8. El contenido explicativo no cambia.
- **`CLAUDE.md`**: notas de 0.8.7 (ruta real en el índice RAG) y 0.8.8, a continuación de la de 0.8.6.
- Tests: ninguno nuevo y ninguno ajustado; la versión se comprueba sin literal contra `pyproject.toml`
  (`tests/test_autodescripcion_084.py`).

## 0.8.7 — el índice RAG guarda la ruta real del repo (symlinks resueltos)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 3fe7f95c1761. Solo
`core/tools/rag/indexer.py` (`index_repos`); nada de prompts, schemas de tools (el de `semantic_search` no cambia),
router, planner, verificador, topes, costos ni agentes. No llama al modelo ($0.00). Los escenarios crudo, `--quiet`,
`--json-out` y bridge, byte-idénticos a 0.8.6.

**Tras actualizar hay que correr `minka --index-repos` una vez.** El id de cada chunk es `alias:ruta:línea`: esa
corrida crea los chunks con la ruta real y purga los de la ruta del symlink. Hasta entonces el índice sigue
devolviendo las rutas viejas (que funcionan igual: apuntan a los mismos archivos).

- **Causa**: con `REPOS_ROOT` apuntando a una carpeta de symlinks (`<workspace>/repos/<proyecto>/<repo>`),
  `index_repos` guardaba la ruta tal como venía de `config.REPOS`, mientras que `read_file`, `grep_code`
  (`registry._repo_roots`) y el verificador de citas (`citations.RepoIndex`) resuelven el symlink. `/buscar` y
  `semantic_search` mostraban una ruta distinta a la del resto para el mismo archivo. No había dos copias ni
  duplicados en el índice.
- **Arreglo**: `index_repos` resuelve la raíz de cada repo con `os.path.realpath` (tras expandir `~`) antes de
  recorrerla. La ruta del archivo, el metadato `file` y el id del chunk salen de esa raíz, así que llevan la ruta
  canónica. Indexar por el symlink o por la ruta real da el mismo índice.
- **Sin duplicado**: la corrida incremental ve las rutas viejas como archivos que ya no están en disco y las purga
  (`_purge_missing`) en la misma pasada en que crea las nuevas; la primera corrida reescribe todos los archivos
  (ningún `blob_sha` coincide por ruta) y la segunda ya no tiene nada que hacer.
- **No incluido**: llave por proyecto en el índice (sigue siendo una sola colección `codebase` filtrable por alias
  de repo) y `index_knowledge`, que no cambia.
- `docs/minka.md` pasa a "versión 0.8.7".
- Tests (`tests/test_indexer_087.py`, colección falsa en memoria, sin modelo): una raíz que es symlink se indexa
  con la ruta real; el id usa la ruta resuelta; la ruta indexada cae bajo la raíz que resuelven las tools; un
  índice viejo con rutas del symlink se purga sin duplicar y la segunda corrida no reescribe nada; symlink y ruta
  real dan el mismo índice; schema de `semantic_search` y huellas intactos; modos crudos byte-idénticos a 0.8.6.

## 0.8.6 — saludo sin agentes inalcanzables y con /ayuda

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 3fe7f95c1761. Solo el texto que devuelve
`router.small_talk_reply`; los patrones que disparan la ruta (`SMALL_TALK_PATTERNS`, `SMALL_TALK_MAX_WORDS`), el
enrutamiento, prompts de sistema, schemas, planner, verificador, topes, costos y agentes no cambian. No llama al
modelo ($0.00). Los escenarios crudo, `--quiet`, `--json-out` y bridge, byte-idénticos a 0.8.5.

- **Saludo** (modo guiado, ruta `small_talk`, sin agente): "¡Hola! Soy minka. Pídeme una tarea concreta (analizar,
  revisar, depurar, documentar o desarrollar). Agentes disponibles: architecture, development, pr_review, debug,
  report. Para ver qué puedes hacer en este proyecto usa /ayuda."
- Ya no lista `meta` por defecto: `MetaAgent.__init__` lanza `NotImplementedError` con `META_AGENT_ENABLED = False`
  (el valor por defecto), así que no es alcanzable. El filtro es condicional al flag: con `META_AGENT_ENABLED = True`
  el saludo lo vuelve a listar. `AGENT_NAMES` (registro de `_get_agent` y entrada del router) y la firma de
  `small_talk_reply` no cambian. Los otros cinco se crean sin gate.
- Cierra remitiendo a `/ayuda`, igual que la respuesta meta (0.8.5) y Minga (0.8.4). El texto es el mismo en todos
  los modos de salida: un saludo en crudo o por el bridge devuelve la respuesta nueva. Ningún script del workspace
  (`bridge.py`, `k`) comparaba el texto anterior.
- Caso golden del router (`core/evals/routing_cases.json`, `saludo`): `reply_contains` exigía solo "Agentes
  disponibles"; ahora exige la lista exacta de cinco agentes y "usa /ayuda". Ruta, agentes y llamada al planner se
  comprueban igual.
- `docs/minka.md` pasa a "versión 0.8.6" y la fila `small_talk` de `docs/ESTADO.md` describe el texto nuevo.
- Tests (`tests/test_saludo_086.py`, sin modelo): "hola" y variantes devuelven el texto exacto por la ruta
  `small_talk`, sin agente, sin llamada al cliente y a costo cero; no menciona "meta" y el único comando que nombra
  (`/ayuda`) lo atiende el REPL; los cinco agentes listados se crean y `meta` no; con el flag activo `meta` vuelve;
  enrutamiento y huellas intactos; modos crudos byte-idénticos a 0.8.5.

## 0.8.5 — respuesta fija de "¿qué eres?" al día

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 3fe7f95c1761. Solo el texto que devuelve
`router.meta_reply`; las frases que disparan la ruta (`_META_PHRASES`), el enrutamiento, prompts de sistema, schemas,
planner, verificador, topes, costos y agentes no cambian. No llama al modelo ($0.00). Los escenarios crudo, `--quiet`,
`--json-out` y bridge, byte-idénticos a 0.8.4.

- **Respuesta meta** (modo guiado, sin agente): "Soy minka: respondo sobre tu código con citas archivo:línea
  comprobadas contra los repos del proyecto. Tengo dos modos: guiado (por defecto; un router elige el agente que
  atiende cada pedido) y libre (conversación directa con Minga, que solo lee y busca). En el REPL se cambia con /modo
  libre o /modo guiado. Para ver qué puedes hacer en este proyecto usa /ayuda; la guía completa está en
  docs/minka.md." Remite primero a `/ayuda` y luego a la guía, igual que Minga en libre.
- Ya no lista agentes: la versión anterior incluía `meta`, que con `META_AGENT_ENABLED = False` (el valor por
  defecto) no es alcanzable. Tampoco lista flags ni otros comandos; los únicos que nombra (`/modo`, `/ayuda`) los
  atiende el REPL en cualquier modo de salida. La firma de `meta_reply` no cambia.
- El texto es el mismo en todos los modos de salida: una pregunta meta en crudo o por el bridge devuelve la respuesta
  nueva. Ningún script del workspace (`bridge.py`, `k`) comparaba el texto anterior.
- Casos golden del router (`core/evals/routing_cases.json`): los dos de la ruta meta exigían fragmentos del texto
  anterior (`stats`, `architecture`, `Agentes`); ahora exigen `/ayuda` y `docs/minka.md`, y `/modo`. Solo cambia
  `reply_contains`; ruta, agentes y llamada al planner se comprueban igual.
- `docs/minka.md` pasa a "versión 0.8.5" y `tests/test_autodescripcion_084.py` compara esa versión con la de
  `pyproject.toml` sin literal: la guía debe actualizarse en cada versión.
- Tests (`tests/test_meta_085.py`, sin modelo): "¿qué eres?" y variantes devuelven el texto exacto por la ruta
  `meta`, sin agente, sin llamada al cliente y a costo cero; no nombra agentes y solo menciona comandos que el REPL
  atiende; `_META_PHRASES` intacto; huellas intactas; modos crudos byte-idénticos a 0.8.4.

## 0.8.4 — autodescripción de minka

`prompt_hash` del guiado sin cambio (aabeff39c4ee / a447c50efa60). **La huella de Minga cambia a propósito**:
`minga_hash` pasa de 1326b8d6cd35 a 3fe7f95c1761 (motor y workspace) por una frase nueva en su prompt de sistema.
Nada de schemas, router, planner, verificador, topes, costos ni agentes del guiado. Crudo, `--quiet`, `--json-out` y
bridge, byte-idénticos a 0.8.3.

- **`docs/minka.md`**: guía de uso breve escrita desde el código y este changelog: qué es minka, los dos modos y
  `/modo`, los topes blandos con sus valores por defecto, los 16 comandos del REPL, la persona, la memoria con
  aprobación y el retomar, y la seguridad (redacción y `MINKA_PRIVATE`). Es documentación de la herramienta: vive
  solo en `docs/`, fuera de `projects/<p>/knowledge/`, así que no se carga ni se indexa en el knowledge de ningún
  proyecto. La instalación con `uv tool` no incluye `docs/`: la guía está en el repo.
- **Prompt de Minga** (`core/prompts/minga_prompt.py`, modo libre): una viñeta nueva en "Cómo trabajas": "Si te
  preguntan qué es minka, cuáles son sus modos o qué puede hacer, no lo inventes: remite a /ayuda o a la guía
  docs/minka.md." Primero `/ayuda`, que funciona siempre; después la guía, por si no hay repo clonado.
- Tests previos ajustados: los ocho que fijan la huella de Minga pasan a 3fe7f95c1761 (`test_minga_041.py`,
  `test_importar_050.py`, `test_adjunto_060.py` y `test_presentacion_070/080/081/082/083.py`); la parte del hash del
  guiado no cambia. En `test_adjunto_060.py`, el test de requests byte-idénticos a 0.5.0 conserva los hashes viejos
  del modo libre exigiendo que se cumplan al quitar solo la frase nueva del system, y suma los del request real con
  la frase; los del guiado pasan sin cambio.
- Tests (`tests/test_autodescripcion_084.py`, modelo simulado, $0.00): en modo libre "¿qué eres?" viaja con la frase
  nueva en el system y la respuesta corta que remite a `/ayuda` y a `docs/minka.md` llega sin alterarse; la guía
  existe, lista exactamente los comandos del REPL, sus valores por defecto coinciden con `config.py` y no está bajo
  ningún knowledge; hash del guiado intacto y huella nueva de Minga estable; modos crudos byte-idénticos a 0.8.3.

## 0.8.3 — /tokens, tokens de la sesión y sin el $0.00 redundante (solo modo render)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Solo `shell.py`,
`ayuda.py` y `main.py`; nada de prompts, schemas, router, planner, verificador, topes, cálculo de costo ni agentes.
Crudo, `--quiet`, `--json-out` y bridge, byte-idénticos a 0.8.2.

- **Tokens por corrida**: ya estaban en el registro (`tokens`: `input_tokens`, `output_tokens`,
  `cache_creation_input_tokens`, `cache_read_input_tokens`, los del SDK con los que `pricing.cost_usd` calcula el
  costo). No se guarda nada nuevo y el costo no se recalcula.
- **`/tokens`** (solo modo render; en crudo sigue siendo "Comando desconocido"): tabla de las tareas con agente de la
  sesión (`shell.tokens_view`) con tarea, agente, entrada, salida, total y costo, y la fila `total sesión`. Entrada =
  todo lo enviado (sin caché + escrito a caché + leído de caché); total = entrada + salida, como la línea de resumen
  de corrida. El total es la suma de las filas, `(sin planner)`: puede diferir en centavos del gasto de `/status`,
  que sí suma el planner. Si la terminal es angosta se recorta la tarea, nunca un número. No llama al modelo. La
  lista vive en memoria (`main._LIVE_SESSION["runs"]`, `main._remember_run`); `/clear` no la borra.
- **Leído de caché**: `/tokens` cierra con `leído de caché: N tokens (prefijo reutilizado)`, la suma de
  `cache_read_input_tokens`. Es la eficiencia del caché, no un "ahorro de contexto": los tokens de contexto vivo,
  knowledge y decisiones no se pueden separar (el SDK los devuelve mezclados con el resto de la entrada) y el
  ahorro por no releer los repos no es medible, así que no se muestra ninguna cifra de eso.
- **`/status`** en paneles: fila `Tokens  N esta sesión` en "Sesión". El `/status` de texto no cambia.
- **Listas**: `/tokens` tras `/detalle` en la línea "Comandos:" del arranque, en la barra inferior
  (`shell.SHORTCUTS`, la misma lista) y en "También:" de `/ayuda`; las tres solo en modo render.
- **Sin `$0.00` redundante**: una respuesta sin agente y a costo cero (saludo, ambiguo, estado de sesión) ya no
  imprime la línea de costo (`main._print_footer`). Sin agente pero con costo, el pie mínimo sigue.
- Tests previos ajustados: `tests/test_render_pie.py` y `tests/test_render_evidencia.py` (saludo sin `$0.00`, y con
  costo sí), `tests/test_shell_nivel2.py`
  y `tests/test_presentacion_082.py` (lista con `/tokens`), y la línea "También:" en `tests/test_minga_041.py`,
  `tests/test_importar_050.py` y `tests/test_adjunto_060.py`.
- Tests (`tests/test_presentacion_083.py`, datos sintéticos): tabla y total exactos; `/tokens`, `/status` y la
  respuesta sin agente en el REPL; listas del arranque, barra y ayuda; crudo sin cambios; modos crudos
  byte-idénticos a 0.8.2 y huellas.

## 0.8.2 — pulido de presentación (solo modo render)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Solo `render.py`,
`shell.py` y `main.py`; nada de prompts, schemas, router, planner, verificador, topes, costos ni agentes. Crudo,
`--quiet`, `--json-out` y bridge, byte-idénticos a 0.8.1.

- **Recuadro de sección**: borde y título en gris fijo (`render.STYLE_BORDER` = `bright_black`) en vez de `dim`, que
  en algunos terminales casi no se ve. Vuelve el espacio tras el borde izquierdo (`padding=(0, 1)`); las viñetas y
  los números siguen sin la columna en blanco extra de rich.
- **Cita más separada del identificador**: `COLOR_CITE` pasa de `#2aa198` a `#3cc4a0`, más verde y más clara (79 en
  256 colores; en 16 sigue cian). El identificador no cambia (`#5f87af`, 67).
- **`(doc: X)`** en gris apagado (`render.STYLE_DOC`, `#6c6c6c`; 242 en 256 colores, gris oscuro en 16), aplicado
  después de las citas: la etiqueta entera queda uniforme aunque traiga una ruta con número. Solo color.
- **Pie**: el `✓` no sale cuando la respuesta trae ausencias (`ausencias N` con N ≥ 1); queda `N/M citas`, sin
  verde, en el pie completo y en el compacto. El punto `●` pasa a ámbar en ese caso (`footer_dot`; rojo si alguna
  está refutada, como antes), para no dejar señal verde junto a una ausencia.
- **Línea de retomar**: el `↩` y la fecha van en el azul de los identificadores, sin atenuar (`render.resume_text`,
  `STYLE_RESUME`); el resto sigue tenue. Sin fondo; el texto no cambia.
- **Barra inferior**: `shell.SHORTCUTS` lista los mismos comandos y en el mismo orden que la línea "Comandos:" del
  arranque (suma `/persona`, `/clear`, `/blame`, `/importar` y `/adjuntar`); si no cabe se corta con `…` como antes.
  `/tokens` no existe todavía y no se lista. Sin fondo negro (`TOOLBAR_STYLE` sin `bg:ansiblack`): se distingue
  solo por el color del texto.
- Tests previos ajustados: `tests/test_presentacion_080.py` (un espacio tras el borde, color de cita, 256 colores y,
  con `NO_COLOR`, que el borde ya no lleva `dim`), `tests/test_render_paneles.py` (color de cita) y
  `tests/test_shell_nivel2.py` (lista de la barra).
- Tests (`tests/test_presentacion_082.py`, datos sintéticos): recuadro completo por sección; identificador y cita
  distintos; `(doc: X)` en gris; barra con los comandos del arranque y sin fondo; pie sin `✓` con ausencias; línea
  de retomar; modos crudos byte-idénticos a 0.8.1 y huellas.

## 0.8.1 — banner de arranque con logo y ancho adaptable (solo modo render con TTY)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Solo `shell.py` y
`main.py`; nada de prompts, schemas, router, planner, verificador, topes, costos ni agentes. Sin TTY, crudo,
`--quiet`, `--json-out` y bridge, byte-idénticos a 0.8.0.

- **Lema** sin "minga": `shell.TAGLINE` = "personas + agentes sobre tu código". Va como última línea del logo (bajo
  la marca MINKA); ya no hay una línea de marca aparte.
- **Banner ancho** (`shell.header` devuelve un `shell.Banner`, sin caja): logo a la izquierda (tejido en ámbar, MINKA
  en verde, lema tenue) y a la derecha `usuario@proyecto` con versión, proyecto, backend, sesión AWS, persona
  (`tono · idioma`, o "por defecto" sin archivo), modo, última ses. (el `ts` del punto de control), gasto hoy (suma
  de las corridas del día, sin tope) y memoria (`N notas · M por revisar`: viñetas `_(aprobada HH:MM)_` del
  session_log y propuestas vigentes, o `desactivada`). Sin topes (siguen en `/status`) y sin la fila `repo (cwd)`,
  que sigue en la barra inferior. Etiqueta tenue, valor claro.
- **Ancho adaptable**: el banner ancho sale si la consola tiene al menos `Banner.min_width()` columnas (logo 34 + 3
  + panel; 76 con datos típicos). Si no, una línea: `╱╲ minka <versión> · <proyecto> · <modo> · persona: <tono> ·
  retomando <fecha>`. Si esa línea tampoco cabe, caen los tramos del final y al último se corta con elipsis: nunca
  se parte en dos. Sin punto de control no hay tramo "retomando".
- **Usuario**: `MINKA_USER` si está definido; si no, `getpass.getuser()` completo, el de cada máquina.
- Los datos salen de `main._banner_fields`, todos locales (sin red ni modelo) y cada uno por separado: el que falla
  queda en "—" y no rompe el arranque. El conteo de pendientes no usa `memoria.list_pending` porque esa aplica la
  retención y borra archivos. `NO_COLOR`: mismo texto sin color. La línea de retomar, la de comandos y el prompt no
  cambian.
- Dos tests de 0.2.22 (`tests/test_shell_nivel2.py`) se ajustan al banner: el del encabezado exige además el logo y
  los campos nuevos y la línea compacta a 40 columnas; el del arranque del REPL exige el lema nuevo sin "minga" y
  que el repo del cwd esté solo en la barra inferior.
- Un test de 0.3.1 (`tests/test_checkpoint_031.py`): con punto de control el arranque difiere en la línea
  "↩ Retomando…" y, ahora, en la fila "última ses." del banner; exige ambas y que el resto sea idéntico.
- Tests (`tests/test_presentacion_081.py`, datos sintéticos): banner ancho exacto con los 9 campos y sin topes;
  línea compacta y su recorte; valores por defecto; colores y `NO_COLOR`; "minga" fuera; campos desde datos
  locales; modos crudos byte-idénticos a 0.8.0 y huellas.

## 0.8.0 — estilo del código en línea y margen izquierdo (solo modo render)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Solo `render.py`; nada de
prompts, schemas, router, planner, verificador, topes, costos ni agentes. Crudo, `--quiet`, `--json-out` y bridge,
byte-idénticos a 0.7.0.

- **Identificadores en línea** (texto entre backticks): sin fondo ni negrita, en azul acero (`render.COLOR_CODE`,
  `#5f87af`). Es un tema local (`render.RENDER_THEME`, `markdown.code`) que `print_response` aplica solo mientras
  dibuja; el `Console` global no cambia. Rich lo baja a 67 en 256 colores y lo quita con `NO_COLOR`. En 16 colores
  el más cercano sería gris claro, que se confunde con el texto tenue: ahí va fijo en azul (`RENDER_THEME_16`).
- **Citas `ruta:número`** en verde-azulado (`render.COLOR_CITE`, `#2aa198`; 36 en 256 colores, cian en 16), sin
  fondo, también dentro de backticks. Reemplaza al verde de la cita verificada y pinta las que el verificador no
  trae; ámbar (símbolo lejano/ausente) y rojo (inexistente, fuera de rango, fuera de REPOS) siguen igual. Una ruta
  sin número no verificada sigue sin color. El verde del pie (`✓ N/M`, punto) no cambia.
- **Respuestas de una línea**: los `identificadores` salen pintados y sin los backticks, como en Markdown
  (`render.inline_code_text`); un backtick sin pareja o doble queda literal.
- **Margen izquierdo**: el panel conserva su caja y pierde el padding izquierdo (`padding=(0, 1, 0, 0)`): el texto
  va pegado al borde. Las viñetas y los números de lista pierden la columna en blanco que rich pone delante
  (`render._FlushListItem`). El bloque de código conserva su espacio interior.
- Tres tests de 0.2.20 (`tests/test_render_paneles.py`) pasan de exigir verde a exigir el verde-azulado en la cita
  verificada; el de `colorize` suma que la cita no verificada con número sale en cian y la ruta sin número, sin color.
- Tests (`tests/test_presentacion_080.py`, datos sintéticos): identificadores y cita sin fondo ni negrita y con dos
  colores distintos; cita verificada en cian y rota en su color de estado; una línea sin backticks; margen con
  paneles; `NO_COLOR`; 256 y 16 colores; crudo sin tocar; modos crudos byte-idénticos a 0.7.0 y huellas.

## 0.7.0 — limpieza de presentación (solo modo render)

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Solo `render.py`,
`main.py`, `shell.py` y una línea comentada en `config.example.py`; nada de prompts, schemas, router, planner,
verificador, topes, costos ni agentes. Crudo, `--quiet`, `--json-out` y bridge, byte-idénticos a 0.6.0.

- **"Revisa antes de confiar:"** (antes "Antes de actuar", `render.evidence_table`): una línea por hallazgo con una
  frase completa que dice qué pasa y qué revisar (`archivo:línea: … ; …`). Sin símbolos (–, ⚠, ?, ✗), sin tabla ni
  recortes con "…": la consola salta de línea. Sigue siendo solo excepciones; sin nada que revisar no se muestra.
  `evidence_rows` devuelve `(estilo, frase)`. La línea de la respuesta que trae cada cita con excepción y los valores
  sin respaldo pasan a `/detalle` (`render.review_details`: `revisar ruta:línea: la respuesta dice "…"` y `datos sin
  respaldo: a, b`), de un solo turno. Se quitan
  `fit_source` y las constantes de ancho de la tabla (`PHRASE_CHARS`, `TABLE_MAX_WIDTH`, `NARROW_WIDTH`,
  `_SOURCE_MIN`, `_PHRASE_MIN`, `_PAD`, `COMPACT_MAX_ROWS`): solo las usaba la tabla que se reemplaza.
- **Enrutamiento y estimado en /detalle**: en modo render, `main._RouteLineCapture` envuelve el stderr del
  orquestador y guarda la línea `→ agente (motivo) · estimado ~$X (mediana de N corridas)` en
  `orchestrator.last_detail_lines`, primera de "Corrida" en `/detalle`; lo demás que va a ese stderr pasa igual. El
  orquestador no cambia. Fuera de render la línea sale como siempre.
- **Topes en /status**: el encabezado de arranque ya no los lleva; el panel "Sesión" de `/status` suma "Topes"
  (sesión, ráfaga, modo libre y aviso diario si existe). El `/status` de texto (crudo) no cambia.
- **Pie compacto / completo**: `PIE` en `<DATA_DIR>/config_local.py` (no en persona: no viaja al modelo).
  `"compacto"` (default, también ante un valor desconocido): `● agente · perfil │ ✓ N/M │ /detalle`, sin costo,
  barra ni segundos; el costo exacto queda en `/detalle`. `"completo"`: el pie de 0.6.0. En libre, compacto es
  `libre · citas · /detalle` y `/detalle` suma la línea de costo de la sesión libre. Solo modo render.
- Tests (`tests/test_presentacion_070.py`, modelo simulado, $0.00): bloque y pie compacto exactos al formato fijado
  por el dev, con la cita y los valores en `/detalle` y de un solo turno; bloque sin símbolos ni recortes en 120, 60
  y 40 columnas; la línea de enrutamiento no sale en el flujo y sí en `/detalle`, y fuera de render sigue en stderr;
  topes en `/status` y no en el encabezado; pie compacto sin barra ni costo y completo como antes, también en libre;
  crudo (REPL guiado y libre), `--quiet`, `--json-out` (salida y archivo) y bridge byte-idénticos a 0.6.0 (sha256
  capturado con `git archive` de c004fca bajo el mismo conftest); huellas fijas. Se actualizan por diseño
  `test_render_evidencia.py`, `test_render_pie.py` y `test_render_paneles.py` (formato del bloque y pie compacto por
  defecto; los que prueban la barra fijan `PIE="completo"`) y el encabezado de `test_shell_nivel2.py` (sin topes).

### Límites

- La captura de la línea de enrutamiento reconoce el prefijo `→ ` de `router.describe`; si ese texto cambiara de
  forma, la línea volvería a salir en el flujo (nunca se pierde).
- En `/detalle`, la frase citada de la respuesta se muestra tal cual la escribió el modelo; si trae símbolos, son
  suyos.
- `PIE` no tiene validación en `minka doctor`; un valor distinto de "completo" cae en compacto sin aviso.

## 0.6.0 — /adjuntar en modo libre: archivo, imagen o texto pegado, de un solo uso

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. El adjunto viaja en el
mensaje user de Minga; no cambia el prompt de sistema ni las herramientas. Sin dependencias nuevas.

- **`/adjuntar [<ruta>]`** (REPL, `main._adjuntar` + `core/adjunto.py`): adjunta un archivo al próximo mensaje del
  modo libre; sin ruta, captura texto pegado hasta una línea con solo `.` (reusa `importar.collect`). Un solo uso: la
  vuelta siguiente ya no lo lleva y el historial de libre guarda solo `[adjunto: <nombre>]`. Un segundo `/adjuntar`
  antes de enviar reemplaza al pendiente; `/clear` lo descarta.
- **Política antes de leer**: `security.is_excluded` (la misma `EXCLUDE_PATTERNS` de las tools: `.env*`, `*.pem`,
  `*.key`, `*.p12`, `credentials`, `.aws`…) y tope de 5 MB, solo con el nombre y `stat`; un excluido cuenta en
  métricas de exclusión y nunca se abre.
- **Texto** (UTF-8 o pegado): `security.redact` antes de armar el bloque. Lo que no decodifica ni es png/jpg se
  rechaza.
- **Imágenes png/jpg**: no se pueden redactar; aviso explícito y `s/n` con default `n`. Sin "s" no se adjunta. Con "s"
  viaja como bloque `image` base64 del SDK.
- **`BaseAgent.run`**: atributo de un solo uso `attachment_blocks`; con adjuntos el mensaje user es una lista
  (adjuntos y luego el texto de siempre), sin adjuntos es el string de 0.5.0. Solo `_run_free` lo llena.
- **Costo**: los tokens del adjunto entran en el uso de Minga y por tanto en `free_budget`
  (`MINGA_SESSION_MAX_USD`), nunca en el presupuesto del guiado.
- **Descubrimiento**: `/adjuntar` después de `/importar` en la línea de comandos del arranque y en "También:" de
  `/ayuda`, solo en modo render. En crudo, `--plain`, `--quiet`, `--json-out` y bridge, sin cambios.
- Tests (`tests/test_adjunto_060.py`, modelo simulado, $0.00): request completo del guiado y del libre sin adjunto
  byte-idéntico a 0.5.0 (sha256 capturado con `git archive` de 3ba2702 bajo el mismo conftest); imagen que solo llega
  con "s" y una sola vez; texto y pegado con llave AWS sintética que no llegan sin redactar; `.env` y `.pem`
  rechazados sin leerlos; archivo sobre 5 MB rechazado sin leerlo; `keyboard.png` y `monkey.png` aceptados; guiado
  avisa y no adjunta; costo en el tope de libre; listas solo en render; huellas fijas. Se actualizan por diseño las
  líneas en render de `test_importar_050.py` y `test_minga_041.py` (ahora con `/adjuntar`).

### Límites

- La imagen viaja sin redactar: la confirmación es la única barrera. No se revisa su contenido (OCR) ni sus metadatos.
- Solo png/jpg como imagen; PDF y otros binarios se rechazan. El tope de 5 MB coincide con el de imagen de la API.
- Como el adjunto es de un solo uso, una pregunta de seguimiento sobre la imagen ya no la ve: hay que adjuntarla otra
  vez.

## 0.5.0 — /importar: conocimiento desde una sesión externa, redactado y con aprobación

Huellas sin cambio: `prompt_hash` aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. No llama al modelo
($0.00) ni suma turnos. Sin dependencias nuevas.

- **`/importar <título>`** (REPL, `main._importar` + `core/knowledge/importar.py`): pega el resultado de una sesión
  externa (p. ej. Claude Code) y termina con una línea que tenga solo `.`. El pegado largo llega expandido por
  `ReplReader` (repl_input.py) y se parte en líneas; en crudo se lee línea por línea. EOF o Ctrl+C cancelan.
- **Redacción primero**: título y cuerpo pasan por `security.redact` antes de cualquier otra cosa; la vista previa
  además por `redact_for_screen`. Si tras redactar `scan_text` aún ve un secreto de alta confianza, no se guarda.
- **Aprobación**: `a(probar) / r(echazar)`, default `r`, como `memoria revisar`. Rechazar o cancelar no escribe nada.
- **Guardado por proyecto**: `projects/<activo>/knowledge/extracted/importado/<fecha>-<slug>.md` (sufijo `-2`, `-3`…
  si el nombre ya existe) con encabezado de título, fecha, origen "importado de sesión externa" y quién aprobó
  (`MINKA_USER` o el usuario del sistema). Sin proyecto activo o con `MINKA_PRIVATE=1` no importa.
- **Indexado**: `indexer.index_knowledge_file` sube la entrada a `knowledge_docs` con los metadatos de
  `index_knowledge` (source = proyecto) para que `/buscar` la encuentre. Con el RAG apagado o sin chromadb/modelo
  local, guarda igual y lo dice en una línea (`minka --index-knowledge` la indexa después).
- **Descubrimiento**: `/importar` en la línea de comandos del arranque y en "También:" de `/ayuda`, solo en modo
  render. En crudo, `--plain`, `--quiet`, `--json-out` y bridge esas líneas son las de 0.4.1; el mensaje de comando
  desconocido tampoco cambia.
- Tests (`tests/test_importar_050.py`, $0.00, cliente del modelo que falla si se llama): cuerpo con llave AWS y PAN
  sintéticos que no llegan ni al archivo ni a la pantalla ni al índice; rechazar y cancelar no crean archivo; se
  guarda en el proyecto activo y no en otro; la entrada aparece en `/buscar` (colección simulada); secreto que
  sobrevive a la redacción bloquea; REPL crudo sin turno ni costo; listas solo en render; huellas fijas. Se actualiza
  por diseño la línea "También:" en render de `test_minga_041.py` (ahora con `/importar`).

### Límites

- El verificador de afirmaciones recorre `knowledge/extracted` con rglob: lo importado y aprobado cuenta como
  evidencia del proyecto. `citations` y `/ayuda` (`knowledge_present`) no bajan a `importado/`.
- La redacción cubre los patrones de alta confianza; nombres internos, IPs o datos de negocio no se tocan: la vista
  previa es la última revisión humana.

## 0.4.1 — modo libre completo: contexto vivo, citas informativas y /modo visible

Huellas sin cambio: `prompt_hash` del guiado aabeff39c4ee / a447c50efa60 y `minga_hash` 1326b8d6cd35. Lo nuevo viaja
en el mensaje user o en presentación, nunca en el prompt de sistema ni en las herramientas de Minga. Sin dependencias
nuevas.

- **Contexto vivo en libre** (`Orchestrator._run_free`): el mismo bloque del guiado (`_live_block`, proyecto activo)
  va en el mensaje user de Minga y lo redacta `BaseAgent` como el resto.
- **Citas informativas** (`Orchestrator._check_free_citations`): `citation_check.verify` sobre la respuesta de Minga,
  sin bloquear y sin marcar el texto, que se devuelve y se guarda tal cual. Los conteos van al registro
  (`citations_total/ok/missing/…`) y los ítems colorean las citas en modo render. El pie de libre separa lo verificado
  del criterio: `libre · N/M citas ✓ · K no encontradas · resto: criterio · $X esta respuesta · $Y/$Z en la sesión
  libre`; sin citas, `sin citas · todo es criterio`.
- **`/modo` visible**: en `shell.SHORTCUTS` (barra inferior), en la línea de comandos del arranque y en "También:" de
  `/ayuda`, solo en modo render (TTY y presentación). En crudo, `--plain`, `--quiet`, `--json-out` y bridge esas
  líneas son las de 0.4.0.
- **Barra**: el segmento "modo libre" tiene su clase de color (`bottom-toolbar.mode`); en 0.4.0 corría los colores de
  los segmentos siguientes.
- **CLAUDE.md**: sección del modo libre.
- Tests (`tests/test_minga_041.py`, modelo simulado, $0.00): huellas del guiado y de Minga fijas; llave AWS sintética
  en el contexto vivo que no llega al cliente y nunca va al system; pie con 1/2 citas, una no encontrada y una
  afirmación sin verificar que no bloquea ni altera el texto; pie sin citas; `/modo` en arranque y barra solo en
  render, crudo sin cambios; `/ayuda` con `/modo` solo en render; colores de la barra. Se actualizan dos tests
  previos por diseño: el pie de 0.4.0 (ahora con citas) y la barra de `test_shell_nivel2.py` (ahora con `/modo`).

### Límites

- El verificador de libre solo comprueba citas `archivo:línea`; el verificador de afirmaciones (cifras,
  identificadores, ADR) no corre en libre.
- El contexto vivo es el del proyecto activo cargado una vez por sesión; cambiar de proyecto en caliente sigue fuera.
- Una cita marcada como no encontrada no se señala en el texto en modo crudo: solo cuenta en el pie.

## 0.4.0 — modo libre "Minga": agente conversacional sin router ni planner

`prompt_hash` del modo guiado sin cambio (aabeff39c4ee / a447c50efa60): `compute_prompt_hash` sigue leyendo
`PROMPT_NAMES`, `AGENT_TOOLS` y `MODELS`, y nada de Minga vive ahí. No se tocan los prompts, schemas, router, planner,
verificador ni ApprovalGate del guiado. Sin dependencias nuevas.

- **Agente Minga** (`core/agents/minga_agent.py`, `core/minga.py`, `core/prompts/minga_prompt.py`): subclase de
  `BaseAgent` con prompt conversacional propio (`minga_agent`, sustituible por proyecto), sin perfiles ni secciones
  obligatorias. Herramientas `MINGA_TOOLS` (read_file, list_files, grep_code, find_interface, find_usages,
  semantic_search, más list_repos): solo lectura y búsqueda; las de escritura y create_pr_description se descartan
  aunque se listen. Sin delegación. Se registra en `Orchestrator._get_agent` por `minga.FREE_AGENT`, **no** en
  `AGENT_NAMES`: esa lista alimenta al router del guiado y añadirla cambiaría sus respuestas.
- **Huella propia** (`baseline.compute_minga_hash`): la misma función de huella (`_fingerprint`, extraída sin cambiar
  la entrada del guiado) sobre el prompt, las herramientas y el modelo de Minga (`MINGA_MODEL`, vacío =
  `DEFAULT_MODEL`). Se guarda en `minga_hash`, campo nuevo que solo llevan las corridas libres.
- **`/modo libre` y `/modo guiado`** en el REPL; `/modo` dice el actual. Arranca en guiado. En libre, `_run` salta
  router y planner y manda el mensaje directo a Minga (`_run_free`), con historial propio (`free_memory`, hasta
  `HISTORY_MAX_TURNS`) y la persona de 0.3.0. En guiado nada cambia.
- **Topes propios**: `MINGA_MAX_ITERATIONS` (12) vueltas por respuesta y `MINGA_SESSION_MAX_USD` (10) por sesión, en
  un `BudgetState` aparte (`free_budget`) con su BudgetGate (tope y ráfaga). El "sí" del REPL ajusta ese estado
  (`gate.state`) y sube el tope de libre un escalón de `MINGA_SESSION_MAX_USD`. `BudgetState`/`BudgetGate` ganan
  escalón y clave opcionales; sin ellos se comportan como siempre. El costo de libre suma solo al gasto de libre.
- **Barra y pie**: en libre la barra inferior añade "modo libre" y muestra el gasto y tope de libre; el pie es solo de
  costo ("libre · $X esta respuesta · $Y/$Z en la sesión libre"). Sin verificador de citas ni de ausencias en libre.
- **Métricas**: fuente `libre` y router `libre` en el registro; fuera de las medianas del estimado
  (`metrics.MEDIAN_EXCLUDED_SOURCES`). `EXCLUDED_SOURCES` no cambia, para no mover `SOURCE_FILTER` ni la línea base de
  `stats --salud`.
- **Garantías**: traza de corrida (evento `route` con router `libre`) y registro de costo en cada corrida libre. La
  redacción hacia el modelo es la de `BaseAgent` (pedido, historial, persona, resultados de tools).
- Tests (`tests/test_minga_040.py`, modelo simulado, $0.00): huella del guiado igual al tocar lo de Minga y huella de
  Minga propia y estable; `minga_hash` solo en libre; libre no llama a router ni planner; llave AWS sintética que no
  llega al cliente ni como historial; persona en libre; tope de 12 vueltas (y configurable); tope de USD con su
  propio estado y el "sí" del REPL; costo de libre fuera de las medianas; sin herramientas de escritura; traza; barra;
  `/modo` en el REPL con pie solo de costo.

### Límites

- Sin verificador de citas en libre: llega en 0.4.1. Las citas de Minga no se comprueban.
- `/modo` no aparece en la lista de comandos del arranque, del comando desconocido ni de `/ayuda`, para no cambiar la
  salida del guiado. Falta decidir si se añade.
- Libre no escribe punto de control, no usa contexto vivo ni decisiones, y `/detalle` no aplica.
- Las corridas libres entran en `stats --salud`, separadas por ruta `libre`.
- El aviso sin TTY del BudgetGate sigue nombrando las claves del guiado.

## 0.3.1 — retomar al abrir: punto de control por proyecto (cierra la Fase 1 del modo Minga)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts de sistema, schemas, router, planner,
verificador, ApprovalGate, topes ni costos. Sin dependencias nuevas.

- **Punto de control** (`core/memory/checkpoint.py`): tras cada turno útil con agente, `Orchestrator._record_turn`
  escribe `<OUTPUT_DIR>/state/checkpoint_<proyecto>.json` con fecha y hora, proyecto, último tema (el pedido, hasta
  120 caracteres) y la conclusión de la respuesta (sección Conclusión o primera línea con contenido, hasta 300). Es
  hermano del archivo de reanudación (`current_run.json`): misma carpeta 0700, archivo 0600 con
  `metrics.write_private`, pero no se borra al terminar la corrida y hay uno por proyecto. Cada campo se redacta con
  `security.redact` antes de recortarlo y el JSON otra vez antes de escribir; un recorte nunca parte un marcador
  `[REDACTED:…]`. No lo escriben el bridge, `evals quality` ni MINKA_PRIVATE=1, que tampoco lo lee.
- **Aviso al abrir**: en el REPL con TTY y modo render, si hay punto de control del proyecto activo, una línea
  `↩ Retomando la sesión del <fecha> · último tema: <tema> · /ayuda para el detalle`, redactada para pantalla. Sin
  punto de control el arranque es el de siempre. En crudo, `--plain`, `--quiet`, `--json-out`, bridge y sin TTY no
  se muestra.
- **`/ayuda`**: con punto de control añade el tema y la conclusión; sin él, sus líneas no cambian.
- **Por proyecto**: el archivo lleva el proyecto en el nombre y en el contenido; uno con el proyecto equivocado se
  ignora.
- Tests (`tests/test_checkpoint_031.py`, modelo simulado, $0.00): llave AWS y PAN sintéticos en un turno que no
  quedan en disco (tampoco medio secreto por el recorte), permisos 0600/0700; no escriben bridge, evals, privado ni
  turnos de $0; aviso con punto de control y arranque idéntico sin él; crudo y bridge byte-idénticos con punto de
  control; el del proyecto A no sale en B; `/ayuda` con detalle y sin cambios sin él; `prompt_hash` igual.

### Límites

- El punto de control guarda solo el último turno útil: no reconstruye el historial al abrir.
- `/clear` no lo borra y no tiene retención propia: se sobrescribe con el siguiente turno útil.
- `--agent` desde la CLI de una persona sí lo escribe, porque su fuente es `cli`.

## 0.3.0 — persona del usuario (primera función del modo Minga)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): la persona viaja solo en el mensaje user, como la voz; no se
tocan prompts de sistema, schemas, router, planner, verificador, ApprovalGate, topes ni costos. Sin dependencias nuevas.

- **Archivo de persona global** (`<DATA_DIR>/persona.py`, `core/persona.py`): MAYÚSCULAS `TONO` (directo|neutral),
  `PROFUNDIDAD` (breve|normal|detallado), `IDIOMA` (código como `es` o `es-mx`) y `RIESGO`
  (conservador|equilibrado|atrevido). Lo carga `config_loader` en `config.PERSONA` con el mismo mecanismo que
  config_local.py. Es solo del usuario: ni el proyecto ni config_local.py la pisan. Un campo ausente o no válido toma
  su valor de `PERSONA_DEFAULTS` (config.py: tono neutral, profundidad normal, idioma es, riesgo equilibrado). Un
  archivo roto se ignora con un aviso en stderr y minka arranca sin persona.
- **Bloque en el mensaje user** (`BaseAgent.run`): al final, después del bloque de perfil y voz, pasado por
  `_redact_input` y de un solo uso. Lo entrega el orquestador en el camino normal. Sin archivo de persona el mensaje
  user es byte-idéntico al de 0.2.34. El vocabulario es cerrado: un valor fuera de la lista nunca llega al modelo.
- **`/persona`** en el REPL: muestra las preferencias activas, marca las que salen del default y avisa de valores no
  válidos; sin archivo dice dónde crearlo y con qué campos. Solo lectura, sin modelo, redactado para pantalla. Aparece
  en la lista de comandos del REPL y en /ayuda.
- Tests (`tests/test_persona_030.py`, modelo simulado, $0.00): carga con y sin archivo, capa global, archivo roto,
  valores no válidos; bloque con los 4 campos al final del user y fuera del system; sin persona, user byte-idéntico
  en perfil breve con voz y en completo; redacción del bloque; el orquestador entrega la persona de config;
  `prompt_hash` igual con y sin persona; `/persona` con y sin archivo no llama al modelo ni escribe nada.

### Límites

- Las corridas con agente forzado (`--agent`, bridge, `evals`) no llevan persona, igual que la voz, para no mover
  las mediciones.
- La profundidad no anula los perfiles de respuesta: con perfil breve y profundidad detallado manda el perfil.
- Que el modelo siga la persona no se verifica ni se fuerza.
- /persona no edita el archivo: se crea y se cambia a mano.

## 0.2.34 — redacción del pedido, del historial y de la pantalla; `memoria proponer` lee la sesión viva

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts de sistema, schemas, router, planner,
verificador, ApprovalGate, topes ni costos. Sin patrones nuevos: se reusan `security.redact` y `redact_for_screen`.
Sin dependencias nuevas.

- **Pedido e historial hacia el modelo** (`BaseAgent.run`): el texto del pedido y los mensajes user de texto del
  historial (`ConversationMemory.as_messages`) pasan por `_redact_input` antes de la llamada, en todos los modos. Se
  redacta la copia que viaja: el historial compartido no se muta. Los mensajes assistant y los bloques `tool_result`
  no se tocan (estos ya venían redactados). Los conteos suman en `security.input_redacted`. Sin secretos, los
  mensajes son byte-idénticos a los de 0.2.33.
- **Planner y memoria vectorial**: `planner._planner_messages` pasa el pedido y el historial rotulado por
  `security.redact` antes de la llamada; las reglas del router siguen viendo el pedido de siempre. La búsqueda y el
  guardado de la memoria vectorial (mem0, apagada por defecto) reciben el pedido ya redactado.
- **Pantalla en modo render** (`render.print_response`): la respuesta final pasa por `security.redact_for_screen`
  antes de dibujarse. El modo crudo (sin TTY, `--plain`, `--quiet`, `--json-out`, bridge) es byte-idéntico.
- **`memoria proponer`**: ya no crea un orquestador nuevo con cero turnos. Lee los turnos del orquestador del REPL en
  curso (`main._LIVE_SESSION`, que el REPL fija al abrir y suelta al cerrar). Sin sesión viva en el proceso lo dice
  en una línea y no genera nada. Aprobar, editar y descartar no cambian.
- Tests (`tests/test_redaccion_0234.py`, modelo simulado, $0.00): llave AWS y PAN sintéticos en pedido e historial
  que no llegan al cliente del modelo; historial sin mutar; sin secretos, mensajes de siempre; serial sintético leído
  de un archivo de código redactado en modo render; crudo, `--quiet`, `--plain` y bridge sin la capa de pantalla;
  `memoria proponer` con N turnos vivos y sin sesión viva; el REPL registra y suelta su orquestador; llave y PAN en
  un pedido y un historial que pasan por el planner no llegan a su cliente; la memoria vectorial los recibe redactados.

### Límites

- Las redacciones del planner no tienen contador propio: quedan en el acumulador global de `security` y las recoge
  el siguiente vaciado.
- `minka memoria proponer` desde otra terminal es otro proceso y no ve el REPL: avisa y no genera. Las propuestas
  reales siguen saliendo al cerrar el REPL.
- Con un secreto en el historial, el contador `input_redacted` lo cuenta en cada corrida que lo reenvía.

## 0.2.33 — "Ya informado en esta sesión": el segundo pedido no repite lo entregado

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): solo el mensaje de usuario y los bloques de usuario de
`response_profile.py`; ningún system prompt, schema, router, planner, verificador, ApprovalGate, tope ni costo cambia.
`trim_result` y el sufijo "Repite el análisis anterior" de `inherit_repo` quedan como estaban. Sin dependencias nuevas.

- **Bloque "Ya informado en esta sesión (no repetir)"** (`response_profile.reported_block`): hasta 6 viñetas con los
  temas de las secciones Hallazgos y Riesgos de los turnos previos útiles (hasta `HISTORY_MAX_TURNS`), sin citas
  archivo:línea, sin código inline, sin identificadores (snake_case, camelCase, rutas, `func()`) ni cifras (con su
  unidad), sin conectores colgantes, únicas y de hasta 90 caracteres; una viñeta que pierde más de la mitad de su
  texto al limpiarla, o que con dos o más recortes queda con menos de 8 palabras (era un identificador), se omite en
  vez de quedar sin sentido. Reconoce títulos `##` y "N) **texto**". El orquestador lo construye desde la memoria
  (`_reported_block`) y el agente lo inserta en el mensaje user junto al contexto vivo, después del historial y antes
  del pedido, pasado por `_redact_input`; un solo uso por corrida y fuera de logs y métricas. Sin turno previo útil (o
  sin Hallazgos/Riesgos en él) no se añade nada y el mensaje es byte-idéntico al de 0.2.32.
- **Bloques exploratorio y decisión** (`user_block(..., reported=True)`): con el bloque presente añaden "No repitas lo
  ya informado; si una sección (Hallazgos, Riesgos, Qué falta) no tiene nada nuevo, escribe una sola línea: Sin
  novedades respecto al turno anterior. En ese caso no aplican los mínimos de esas secciones; Conclusión y la
  recomendación final se mantienen." Breve, reporte y completo no cambian; sin el bloque, todo idéntico a hoy.
- Tests (`tests/test_ya_informado.py`, modelo simulado, $0.00): bloque con temas y sin citas, cifras, código ni
  identificadores; ausente sin turno útil, sin agentes o sin Hallazgos/Riesgos; tope de 6; duplicados; títulos "N) **…**";
  `max_turns`; nota solo en exploratorio/decisión y compatible con la voz; mensaje user real con el bloque redactado
  (llave AWS sintética) en el orden contexto vivo → ya informado → pedido → perfil con nota; sin bloque (atributo
  ausente o vacío) byte-idéntico a la fórmula de 0.2.32 y system igual; perfil breve con bloque sin nota; prompt_hash
  calculable; el orquestador construye el bloque desde la memoria e ignora turnos no útiles.

### Límites

- El bloque resume por forma: toma viñetas de secciones tituladas Hallazgos/Riesgos; una respuesta sin esas secciones
  (perfil breve, prosa) no aporta nada y el segundo turno se comporta como hoy.
- "Sin novedades respecto al turno anterior" depende de que el modelo siga la nota; no se verifica ni se fuerza.

## 0.2.32 — enrutamiento: fallo descrito → debug y logs de AWS fuera del alcance

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): solo reglas deterministas de `router.py`; `planner.py`,
prompts, schemas, verificador, ApprovalGate, topes, costos y presentación sin cambios. Lista de agentes intacta
(`meta_agent` no se toca). Sin dependencias nuevas.

- **Fallo descrito con palabras → debug** (`is_failure_description`, regla local `failure_direct`): forma de error
  (`_FAILURE`), al menos `FAILURE_DIRECT_MIN_WORDS` (6) palabras, sin ruta ni símbolo y sin verbo de escritura, va a
  `debug_agent` directo (la regla dura de debug ya admite "fallo"). Antes se marcaba ambiguo. Con 5 palabras o menos,
  con verbo de escritura o sin forma de error, todo sigue como hoy; `is_ambiguous` deja de marcar ese caso.
- **Logs de AWS/CloudWatch → respuesta fija a $0** (`asks_aws_logs`, regla local `aws_logs`, evaluada antes de
  `ambiguous` e `info_direct`): "cloudwatch", "log group", "logs de aws" o "… logs desde aws" sin archivo ni función
  citados responden sin agente ni modelo con tres líneas: minka no accede a AWS ni a CloudWatch, solo a código y
  conocimiento; extrae las líneas con la CLI y enmascara datos de tarjeta antes de pegarlas; o pide el análisis del
  código que genera ese log citando archivo o función. Si el pedido cita código, sigue su ruta de hoy.
- `LOCAL_RULES` incorpora `aws_logs` y `failure_direct` antes de `ambiguous` (solo informa a `minka trace`).
- Tests (`tests/test_router_0232.py`, 14 frases sintéticas): las 12 del informe de enrutamiento conservan ruta, agente
  y perfil salvo la del fallo (ambiguo → debug), más "validar los logs desde aws" (aws_logs, sin agente) y "el servicio
  falla con timeout al confirmar la compra" (debug); límites de 5 y 6 palabras, fallo con verbo de escritura o con
  código citado, logs con archivo citado, y cero llamadas al planner LLM. `test_lote6b_trace_retencion` ajusta la lista
  de reglas evaluadas.

### Límites

- "fallo descrito" se detecta por forma (`_FAILURE`): "¿qué códigos de error devuelve el host?" sigue siendo ambiguo
  porque "error" cuenta como fallo y "qué códigos" no es palabra de información; queda para otra iteración.
- La detección de logs de AWS es por frase literal; "revisa los logs en la consola" no la activa.

## 0.2.31 — estado de la sesión con el contexto guardado

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, planner, verificador,
ApprovalGate, topes ni costos; las reglas de enrutamiento tampoco: la pregunta de estado ("qué hicimos", "dónde
quedamos", "resumen de la sesión"…) sigue resolviéndose sin agente, sin modelo y a $0.00. Sin dependencias nuevas.

- **Respuesta fija de estado** (`router.state_reply`): en modo render empieza con "Esta respuesta no consulta el
  modelo; resumen del contexto guardado:" seguido de la fecha de la última sesión registrada y la sección "Próximo
  paso" del contexto vivo, reutilizando `ayuda.last_session_date`, `ayuda.next_step` y `ayuda.plain`, todo pasado por
  `security.redact_for_screen` (también los pedidos de los turnos listados). Sin contexto guardado lo dice y sugiere
  `minka knowledge init --project <p>`; sin proyecto activo, la línea de `/ayuda`; con `MINKA_PRIVATE=1` no lee nada y
  lo dice.
- **Modo crudo, `--plain`, `--quiet`, `--json-out` y bridge**: byte-idénticos a 0.2.30 (incluida la frase "No tengo
  contexto del proyecto cargado"). El modo lo fija `main` en `config.RENDER_ACTIVE` con `render.should_render`, igual
  que el resto de la presentación.
- Tests (`tests/test_estado_sesion.py`, proyecto sintético): con contexto (fecha y próximo paso, con y sin turnos),
  sin contexto, sin proyecto, modo privado, modo crudo byte-idéntico (sin turnos, con turnos, forzado y por
  `RENDER_ACTIVE`), y que un serial, un BIN y un trace sintéticos del contexto o del pedido salgan redactados.

### Límites

- El resumen depende del contexto vivo y del session_log del proyecto: sin "## Próximo paso" en `active-context/<p>.md`
  se dice que no hay sección, no se inventa.

## 0.2.30 — shell: /copiar, línea de progreso y prompt con contexto

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, router, planner, verificador,
ApprovalGate, topes ni costos. Sin dependencias nuevas. Modo crudo, `--plain`, `--quiet`, `--json-out` y bridge
byte-idénticos en stdout: las tres mejoras viven en el REPL con render activo.

- **`/copiar`** (`core/portapapeles.py`): copia la última respuesta mostrada, o la última salida de `/buscar`, `/grep`
  o `/leer`, sin bordes de paneles ni pie y con sus citas archivo:línea, SIEMPRE pasada por
  `security.redact_for_screen` (nunca el texto crudo). macOS: `pbcopy` por subprocess con lista de argumentos, sin
  shell; sin portapapeles (o si `pbcopy` falla), archivo temporal 0600 y se dice dónde quedó. Confirma con
  "Copiado: N líneas, sin bordes". El contenido no se registra en logs ni en session_log. Está en `shell.SHORTCUTS`,
  en `/ayuda`, en la línea de arranque y en el guard de comandos.
- **Línea de progreso** (`core/progress.py`): ahora muestra agente · herramientas ejecutadas · segundos · "sesión $X"
  (el gasto acumulado que el REPL ya tiene; sin cálculo nuevo, y omitido si no está). Solo con stdout y stderr TTY y
  render activo: con `--quiet`, `--json-out`, tubería, `--plain`/`MINKA_PLAIN` o `NO_COLOR` no se muestra nada. Se borra
  al terminar y se pausa (`pause`/`resume`) mientras corre una tool de escritura, que es la que puede pedir aprobación
  por stdin (`base_agent._execute_tools`, con `registry.write_tool_names()`); el ApprovalGate no se toca. La
  confirmación de costo ocurre antes de crear agentes, cuando la línea aún no existe. No cambia stdout ni `/detalle`.
- **Prompt con contexto** (`shell.current_branches` / `shell.prompt_text`, `ReplReader.prompt`): "proyecto · rama › "
  si todos los repos de REPOS están en la misma rama, "proyecto · ramas mixtas › " si no o si alguna no se pudo leer,
  "proyecto › " sin repos. Se calcula con `git rev-parse --abbrev-ref HEAD` por repo (lista de argumentos, sin shell,
  timeout 2 s) al abrir el REPL y al terminar cada respuesta. Si el cálculo falla, el prompt de siempre (`> `) sin romper
  el REPL. Sin TTY o sin render el prompt no cambia; con `NO_COLOR` va sin color.
- Tests (`tests/test_shell_0230.py`, datos sintéticos): `/copiar` con `pbcopy` simulado (lista de argumentos, sin shell,
  serial sintético redactado, citas y `##` conservados, sin bordes), fallback a archivo 0600 con ruta en el mensaje
  (sin `pbcopy` y con `pbcopy` roto), "Nada que copiar", REPL que copia la última salida de `/grep` y luego la del
  modelo sin llamar al modelo; pausa del progreso solo en tools de escritura; ramas iguales, mixtas, repo sin git,
  REPOS vacío, sin proyecto, git con timeout y argumentos exactos; prompt dinámico con fallback y `NO_COLOR`; REPL no
  interactivo con el prompt de siempre. `tests/test_progress.py`: stdout en tubería, `MINKA_PLAIN`, `NO_COLOR`, formato
  nuevo y conteo de herramientas con pausa idempotente.
- **Panel de topes del encabezado** (`shell.header`): la etiqueta "diario $X" pasa a "aviso diario $X (solo avisa)",
  porque `DAILY_MAX_USD` nunca bloquea; sesión y ráfaga quedan como estaban. Solo texto: ningún valor ni lógica de
  topes o costos cambia.
- Tests ajustados por expectativas que cambiaron: `SHORTCUTS` con `/copiar` (`test_shell_nivel2`), línea de arranque
  (`test_sin_modelo`) y `format_line`/`enabled` (`test_progress`).

### Límites

- El portapapeles solo se intenta con `pbcopy`; en Linux cae directamente al archivo temporal.
- La pausa cubre los prompts de aprobación de las cuatro tools de escritura; una tool nueva que pida stdin tendría que
  añadirse a `_WRITE_TOOLS`.
- La rama del prompt se refresca al terminar cada respuesta del modelo, no tras `/grep`, `/leer` o `/buscar`.

## 0.2.29 — pulido de /buscar (sin etiqueta propia: se publica dentro de 0.2.30)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60). Solo el comando `/buscar` del modo sin modelo (`core/sin_modelo.py`);
modo crudo, stderr y bridge sin cambios. Sin dependencias nuevas.

- **Rutas cortas**: el índice guarda rutas absolutas; `/buscar` las muestra como `alias/ruta` según `REPOS` (la ruta
  tal cual o resuelta, así que los symlinks de `repos/` también encajan) y los documentos como `knowledge/...` desde ese
  componente. Lo que no encaja en nada se muestra tal cual.
- **Filtro de ruido**: se descartan los resultados con relevancia menor a 0.30 (`MIN_RELEVANCE`; sin relevancia se
  conservan) y las entradas "Auto-guardado por inactividad" del session_log (`SKIP_TITLE`, sin distinguir mayúsculas).
  Si en una colección no queda nada: "sin resultados relevantes"; si no queda nada en ninguna, además la sugerencia de
  `/grep <patrón> [repo]`.
- Tests (`tests/test_sin_modelo.py`, datos sintéticos): alias corto para dos repos, knowledge relativo, ninguna ruta
  absoluta en la salida; descarte por relevancia 0.29 y por título automático con la sugerencia; umbral 0.30 justo,
  relevancia ausente y sección normal del session_log conservadas; `_short_path` con symlink en ambos sentidos, raíz del
  repo, knowledge y ruta sin coincidencia.

### Límites

- El umbral 0.30 es sobre `relevance = 1 - distancia` del índice actual; con reranking activo el orden lo da el reranker
  pero el filtro sigue mirando esa relevancia vectorial.

## 0.2.28 — modo sin modelo: /buscar, /grep y /leer (sin etiqueta propia: se publica dentro de 0.2.30)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, router, planner, verificador,
ApprovalGate, topes ni costos. Sin dependencias nuevas. Modo crudo (un pedido, `--json-out`), stderr y bridge sin cambios:
los comandos solo existen en el REPL.

- **Tres comandos de solo lectura a coste cero** (`core/sin_modelo.py`), sin llamar al modelo: `/buscar <texto>`
  (semantic_search sobre `codebase` y `knowledge_docs`, archivo:línea · nombre · repo · relevancia), `/grep <patrón> [repo]`
  (grep_code en un repo o en todos, con cabecera `## alias` cuando son varios) y `/leer repo/ruta[:ini-fin]` (read_file
  con rango opcional). Llaman `ToolRegistry.get(nombre)` directo. Fuera de alcance: write_file, apply_diff,
  commit_change, create_branch, detect_risks y map_dependencies.
- **Guards replicados** de `BaseAgent._execute_tools`, en el mismo orden: `resolve_repo_paths` (alias de REPOS y raíces
  permitidas; rechaza rutas fuera de los repos y archivos de `EXCLUDE_PATTERNS`), `security.redact` sobre la salida y
  después `security.redact_for_screen`. La ruta real del repo se muestra como `alias/`. Salida acotada a 60 líneas o
  4000 caracteres con "… (recortado)". Debajo, la etiqueta `sin modelo · $0.00 · sin verificar`. Nunca lanzan: todo
  error vuelve como texto "ERROR: …". No pasan por `budget`, no suman turnos ni gasto.
- **`/buscar` sin índice**: RAG apagado, chromadb ausente (extra `[rag]`) o índice vacío dan un mensaje con la causa y
  sugieren `/grep <patrón> [repo]`, sin excepción.
- **Registro**: con `TRACE_ENABLED`, un evento `tool` (agente `repl`) en una traza `local-<id>` con nombre, conteos y
  ms; con `MINKA_PRIVATE=1` el argumento va solo como longitud, nunca la consulta ni el texto. Sin trace, nada en disco.
- **REPL**: los comandos entran en la cadena antes de "Comando desconocido" (que ahora los lista), en la línea de arranque,
  en `shell.SHORTCUTS` y en `/ayuda`. El dibujo cae a `print` simple si la consola falla (`render.RENDER_ERRORS`).
- **Paneles con títulos "a la manera del modelo"** (`render.split_sections`): además de `##`/`###`, una línea que sea
  solo `N) **texto**`, `N. **texto**` o `**texto**` (con ":" opcional, hasta 60 caracteres) abre una sección, con el
  título sin número ni negritas, solo cuando hay al menos dos de esas líneas fuera de bloques de código. Antes la
  respuesta caía en un único panel y Rich fundía el título numerado con su párrafo ("1 Conclusión El bug…"). Con `##`
  todo sigue igual; modo crudo intacto. Causa observada: el perfil enumera las secciones como "1) Conclusión" y el
  modelo a veces las escribe así en vez de con `##`.
- Tests (`tests/test_render_paneles.py`): el texto de la corrida de las 11:10 da cuatro paneles (resumen, Conclusión,
  Hallazgos clave, Riesgos), las variantes `N.`/`**texto:**`/`**texto**:`, la misma respuesta con `##` igual que hoy,
  una lista numerada de viñetas largas, una negrita aislada, negritas dentro de un fence y un título de más de 60
  caracteres no se parten.
- Tests ajustados por expectativas que cambiaron: `test_shell_nivel2` (la barra incluye los tres comandos) y la línea de
  arranque conserva el orden "…/bien, /mal, salir" con los comandos nuevos antes.
- Tests (`tests/test_sin_modelo.py`, repo sintético): los tres comandos, alias, todos los repos, ruta fuera de REPOS y
  `..` rechazadas, `.env` excluido, serial sintético redactado en `/grep` y `/leer`, recorte por líneas y por caracteres,
  `/buscar` sin RAG, sin chromadb, con índice vacío y con error, formato de resultados, traza con argumento y en privado
  solo conteos, nunca lanza, REPL sin llamadas al modelo ni turnos, caída del dibujo, atajos y `/ayuda`, y el modo crudo
  de un pedido con `--plain` no intercepta la barra.

### Límites

- `/buscar` depende del índice existente: en un proyecto con solo `.go` indexado, `knowledge_docs` responde "índice vacío"
  hasta correr `--index-knowledge`; con `MINKA_PRIVATE=1` el índice omite `knowledge/team/`.
- `/grep` usa el glob del stack del proyecto (`*.go` por defecto) y no la pasada fuera del stack de find_usages: los `.yml`
  no aparecen.
- La salida no pasa por el verificador ni por el pie de evidencia: por eso la etiqueta dice "sin verificar".

## 0.2.27 — texto final sin preámbulo y conteo de nombres sin respaldo (sin etiqueta propia: se publica dentro de 0.2.30)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS`, `MODELS`, router,
planner, ApprovalGate, topes ni costos. Sin dependencias nuevas. Modo crudo y bridge solo cambian en lo descrito aquí.

- **Texto final del agente** (`base_agent._extract_text`): se quita el preámbulo del modelo ("Tengo evidencia
  suficiente.", "Claro: …", unos 250-350 caracteres, en el mismo bloque que la respuesta o en un bloque previo). (1) Si hay
  una línea de solo guiones (`---`) y lo anterior mide menos de `PREAMBLE_MAX_CHARS` (600) sin cabeceras (`#`, `1)`), se
  descarta lo anterior y la línea. (2) Si no hay `---`, se descarta el primer párrafo solo si mide menos de 600, no trae
  cabeceras ni citas archivo:línea, termina en una frase de la lista cerrada `PREAMBLE_PHRASES` ("Tengo evidencia
  suficiente", "Tengo suficiente evidencia", "Tengo lo necesario", "Con esto tengo", "Tengo todo lo necesario") y queda al
  menos un párrafo después. (3) En cualquier otro caso el texto se une con espacio como hasta ahora; si el recorte falla,
  también. Aplica a las dos salidas del bucle (fin normal y vueltas agotadas); `_interrupted` sigue uniendo los textos
  parciales. Como el recorte ocurre en el agente, verificador, memoria, citas y evals ven el mismo texto.
- **Conteo de "sin respaldo"** (`claim_check`): `identifiers_unsupported` es el número de nombres distintos sin respaldo
  (clave sin `()`, lista nueva `ClaimResult.unsupported_identifiers`), no de menciones: dos nombres repetidos en dos
  líneas dan 2, no 4. La marca `⚠ sin respaldo` por línea, `unsupported_tokens`, los números, plazos, bloques y riesgos
  no cambian. El orquestador sigue sumando `ClaimResult.unsupported` por paso, que ya lleva el conteo por nombre; el
  `claims_unsupported` del registro de corrida y de `minka stats` baja en respuestas que repiten un nombre.
- Tests (`tests/test_preambulo_y_conteo.py`, datos sintéticos): preámbulo de ~300 caracteres con `---` en el mismo
  bloque (con y sin líneas en blanco, más de tres guiones), preámbulo por frase de cierre (las cinco frases, con cola y
  sin ella), preámbulo en bloque previo no proporcional, respuestas legítimas con `---` más adelante (más de 600
  caracteres antes, con `##` o con `1)`) o con "Tengo evidencia" en medio del párrafo o con cita que NO se recortan,
  sin segundo párrafo o preámbulo de 600+ (se conserva), bloque único y dos bloques largos (se unen), fallo del recorte
  cae al texto unido, `run` entrega solo la respuesta, `_interrupted` intacto; conteo de 2 nombres repetidos = 2,
  menciones comprobadas sin cambio, y la suma en `last_claims` del orquestador. Los tests existentes con un solo bloque
  de texto (`test_lote3_verificador`, `test_explore_profile`) no necesitaron cambios.

### Límites

- El preámbulo se detecta por forma, no por sentido: un primer párrafo corto que termine justo en una de las cinco
  frases, o un `---` con menos de 600 caracteres sin cabeceras por delante, se descarta aunque aportara (la cita
  archivo:línea lo protege solo en la regla 2). Un preámbulo con otra frase de cierre, con cabecera, con cita o de 600
  caracteres o más se sigue uniendo: el recuadro puede mostrar texto intermedio en esos casos.
- El conteo por nombre es por paso del plan: el mismo nombre en dos pasos suma 2 en `last_claims`.
- Los evals del set de oro (antes/después) no se corrieron en esta versión: cuestan tokens; queda pendiente medir el
  movimiento de los contadores de citas y "sin respaldo" con una pasada por estado.

## 0.2.26 — redacción de seriales y pulido de /ayuda

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS`, `MODELS`, router,
planner, agentes, verificador, topes, costos, ApprovalGate ni memoria; `security.redact` y lo que viaja al modelo no
cambian. Sin dependencias nuevas. Salida cruda, stderr y bridge idénticos.

- **Seriales en pantalla** (`security.redact_for_screen`): además del patrón de 13 alfanuméricos, se tapan (a) 8
  alfanuméricos en mayúsculas con al menos una letra y un dígito y (b) cualquier token entre backticks a menos de 3 palabras
  tras "serial", "S/N" o "terminal"; siempre `[REDACTED:SERIAL]` y la etiqueta se conserva. Aplica a las mismas rutas de
  0.2.25: la respuesta a "¿en qué quedamos?" y `/ayuda`.
- **`/ayuda`**: el texto mostrado va sin la negrita `**` de Markdown; para la pregunta sugerida se saltan los encabezados
  genéricos de `architecture.md` ("Vista general", "Resumen", "Introducción", "Overview", "Índice", "Contenido") y, si no
  queda otro, la pregunta cae a la forma genérica sobre el proyecto; `/ayuda` aparece en la barra inferior
  (`shell.SHORTCUTS`).
- **Arranque del REPL** en dos líneas desde la columna 0 ("Escribe tu pedido…" y "Comandos: …") en vez de una sola línea
  que el ancho de la terminal cortaba a mitad de la lista de comandos.
- Tests (`tests/test_ayuda_redaccion.py`, datos sintéticos): seriales de 8 y 13 y tras etiqueta tapados en texto, en
  "¿en qué quedamos?" y en `/ayuda`, con conteo exacto; rutas, ADR, fechas, versiones, "REDACTED", códigos HTTP y hashes de
  commit en minúsculas intactos; `/ayuda` sin `**` y con el encabezado genérico saltado; barra con `/ayuda`.

### Límites

- Sigue siendo heurístico: un código en mayúsculas con dígitos de 8 o 13 caracteres que no sea un serial también se tapa,
  un token entre backticks tras "terminal" se tapa aunque no sea serial, y un KCV sin la palabra "KCV" delante no se tapa.
  Solo afecta a lo que se imprime.

## 0.2.25 — redactar al imprimir y /ayuda contextual

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS`, `MODELS`,
planner, agentes, verificador, topes, costos, ApprovalGate ni memoria; del router solo cambia el texto enlatado del
saludo ambiguo. Sin dependencias nuevas. Salida cruda, stderr y bridge idénticos; `/ayuda` solo existe en el REPL.

- **Redactar al imprimir** (`security.redact_for_screen`): `security.redact` (sin cambios: lo que viaja al modelo es
  el mismo) más patrones SOLO de pantalla con etiqueta `[REDACTED:TIPO]`: ARN (`arn:aws:…`), KCV (tras "KCV" o
  "check_digits"), serial de datáfono (13 alfanuméricos mayúsculas con letras y dígitos), BIN (tras "BIN" o 6–8
  dígitos entre backticks que empiecen por 3/4/5) y trace (tras "trace", "systemTrace" o "f11"). Rutas de impresión
  de contexto vivo y session_log encontradas: una, la respuesta a "¿en qué quedamos?" (`LiveContext.reply`, ahora
  redactada); `doctor` solo muestra rutas y estado, no contenido; el bloque que viaja al agente ya pasaba por
  `_redact_input`. Con `MINKA_PRIVATE=1`, `load_live_context` deja de leer `knowledge/team/session_log.md` (queda solo
  el active-context), igual que el indexador.
- **`/ayuda`** (`core/ayuda.py`, `main._print_ayuda`): coste cero, sin modelo y sin tocar el router. Con
  `knowledge/extracted/*.md` presente: repos@rama (`RepoBranches`), fecha de la última sesión registrada, la sección
  "Próximo paso" del contexto vivo (máximo 8 líneas, redactada) y 3 preguntas sugeridas por plantilla sobre datos
  reales (ticket del active-context, primer repo@rama y primer `##` de `architecture.md`). Sin knowledge: dos líneas
  sobre qué es minka y `minka knowledge init --project <p>`. Nunca imprime un archivo completo. `/ayuda` en la línea
  de comandos del arranque y en el mensaje de comando desconocido; si el dibujo falla, una línea fija y el error en
  `render.RENDER_ERRORS`.
- **Saludo ambiguo**: `router.ASK_AMBIGUOUS` termina en ", o escribe /ayuda"; la lógica de enrutado no cambia.
- Tests (`tests/test_ayuda_redaccion.py`, datos sintéticos): redacción de KCV, ARN, serial, BIN y trace y lo que NO se
  toca (rutas, ADR, fechas, versiones); `LiveContext.reply` redactado; `MINKA_PRIVATE=1` sin session_log; `/ayuda` con
  y sin knowledge, sin llamar al modelo, mismo texto con y sin color, fallo forzado con caída a la línea fija;
  `/ayuda` en el arranque y en el guard.

### Límites

- Los patrones de pantalla son heurísticos: un identificador de 13 caracteres alfanuméricos en mayúsculas que no sea
  un serial también se tapa, y un KCV sin la palabra "KCV" delante no. Solo afectan a lo que se imprime.
- `/ayuda` deriva las preguntas de plantillas; si el active-context no trae ticket ni "Próximo paso", caen a
  formas genéricas sobre el proyecto.

## 0.2.24 — presentación: pie de una línea visual (solo TTY interactivo) (sin etiqueta propia: se publica dentro de 0.2.25)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS`, `MODELS`, router,
planner, agentes, verificador, topes, costos, ApprovalGate ni memoria; del verificador solo se LEEN `last_citation_items`
y `last_absences`, y del freno de gasto `session_usd` y `SESSION_MAX_USD`. Sin dependencias nuevas. Todo detrás del
mismo gate (`render.should_render` / `nivel2`): en plano, `--quiet`, `--json-out`, `MINKA_PLAIN`, `MINKA_SOURCE=bridge`
o sin TTY la salida es byte a byte la de 0.2.23 y las líneas de stderr no cambian. `/detalle` sigue mostrando la
sección "Corrida" completa.

- **Pie de una línea visual** (`render.footer`): `● agente · perfil │ $coste ▰▱▱▱▱▱▱▱▱▱ │ N s │ ✓ N/M │ /detalle`.
  El punto (`render.footer_dot`) es verde con todas las citas ok y nada declarado sin leer; ámbar con algo declarado
  sin leer, símbolo lejano/ausente o cita ambigua; rojo con cita inexistente/fuera de rango/fuera de REPOS o ausencia
  refutada; gris sin citas. Con `NO_COLOR` el punto lleva su palabra (`ok`, `aviso`, `error`, `sin citas`) y la barra
  sigue siendo texto. La barra (`render.cost_bar`) son 10 celdas del gasto de la sesión sobre `SESSION_MAX_USD`
  (`ceil`, al menos una llena si hay gasto, todas al alcanzar el tope; sin tope no hay barra). `ausencias N` solo con
  N > 0 (rojo si alguna fue refutada); sin respaldo, declarado sin leer, tokens, cache y ramas siguen en `/detalle`.
  Sin agente (saludos, respuestas de $0 del router) solo el coste. Si la línea no cabe en el ancho de la consola cae
  primero la barra y luego los segundos; `✓ N/M` y `/detalle` van siempre. Solo los 16 colores ANSI. El pie de texto
  de 0.2.23 queda como `render.footer_text` y es la caída: `main._print_footer` dibuja el visual en `try/except` y,
  si falla, imprime el de texto y anota el fallo en `render.RENDER_ERRORS` (nunca en pantalla).
- **Pulido del pie y del bloque "Antes de actuar"**: la fila `⚠ N sin respaldo` con los valores que claim_check marcó
  en el texto (`render.unsupported_values` lee la marca cerrada `⚠ sin respaldo: …` en sus tres formas; el conteo es
  `claims_unsupported` del registro; los tokens de `ClaimResult.unsupported_tokens` no llegan al registro, así que sin
  marcas en el texto la fila va sin valores) y el punto del pie al menos ámbar; se quita la línea "N de M citas
  verificadas" del bloque (el pie ya lleva el conteo); en el pie `✓ N/M` solo con N == M y `N/M citas` sin check si
  no; con 1 o 2 excepciones, lista compacta sin encabezado ni regla y la tabla con encabezado solo desde 3 filas; una
  línea en blanco entre el pie y el siguiente prompt (solo en render).
- **Lenguaje claro en "Antes de actuar"** (misma lógica, solo texto): "no encontré ese nombre en el archivo" /
  "nombre no encontrado" (antes símbolo ausente), "ese nombre está en el archivo, pero lejos de esa línea" / "nombre
  lejos de la línea" (antes símbolo lejano), "? N afirmaciones citan archivos que no abrí" (antes "N declaradas sin
  leer", ya sin la nota explicativa) y, en el pie de texto de caída, "N afirmaciones de 'no existe'; M contradichas
  por la búsqueda" (antes "ausencias N dichas, M refutadas"). Las marcas del verificador dentro de la respuesta no
  cambian (son del verificador, no de la presentación).
- Tests (`tests/test_render_pie.py`): los cuatro colores del punto por contadores del registro, por `CitationItem`
  rotos/ambiguos y por ausencia refutada; barra a 0 / 3 % / 50 % / 100 % y sobre el tope; sin tope sin barra;
  `ausencias` solo si > 0; saludo; anchos 100/60/40; `NO_COLOR` legible y sin códigos; modo crudo byte a byte y nada
  fuera de render; `_print_footer` con gasto de sesión y tope; fallo forzado con caída al pie de texto. Los tests de
  0.2.23 que leían el pie de texto (`test_render_evidencia.py`, `test_render_paneles.py`) pasan al formato visual.

### Límites

- El estado del punto sale de contadores y de los `CitationItem` de la corrida; una cita que el verificador no
  clasifica queda gris, no ámbar. La barra mide el gasto acumulado de la sesión, no el de la corrida (ese es el `$`).
- Por debajo de ~49 columnas el pie mínimo (`● agente · perfil │ $coste │ ✓ N/M │ /detalle`) ya no suelta más
  piezas y la terminal lo parte.

## 0.2.23 — presentación: tabla "Evidencia", barra inferior oscura, pie de una línea y respuestas cortas sin caja (solo TTY interactivo)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS`, `MODELS`, router,
planner, agentes, verificador, topes, costos, ApprovalGate ni memoria; del verificador solo se LEEN `CheckResult.items`
y `last_absences`. Sin dependencias nuevas. Todo detrás del mismo gate (`render.should_render` / `nivel2`): en plano,
`--quiet`, `--json-out`, `MINKA_PLAIN`, `NO_COLOR` sin TTY, `MINKA_SOURCE=bridge` o sin TTY la salida es byte a byte la de
0.2.22 y las líneas de stderr no cambian.

- **"Antes de actuar"** (`render.evidence_rows` / `evidence_table`, impreso en `main._print_footer` tras la respuesta y
  antes del pie): SOLO excepciones del verificador: citas con estado distinto de `ok` con línea (`simbolo_movido`/
  `simbolo_ausente` ⚠ ámbar brillante; `inexistente`/`fuera_rango`/`fuera_de_repos` ✗ rojo brillante; `ambigua`/
  `elidida`/`ok` sin línea – gris) y ausencias refutadas (✗). Las citas ok no se listan; cierra con "✓ N de M citas
  verificadas" y, si aplica, "? N declaradas sin leer". Deduplica por `ruta:línea` ignorando el prefijo de repo. Sin
  excepciones ni declaradas, no hay tabla. Compuesta a mano (sin `rich.Table`): ancho ≤ 100, la Fuente manda (completa
  si cabe; si no, recortada por el principio conservando la línea), Estado completo (etiquetas cortas bajo 60
  columnas) y la Frase se queda con el resto del ancho, omitida si quedan menos de 24 columnas. Solo lee
  `CheckResult.items` y `last_absences`.
- **Caída segura**: `print_response`, la tabla y la barra van en `try/except`; ante cualquier fallo se imprime con
  el render anterior (`print_result` / pie de 0.2.22), el error queda en `render.RENDER_ERRORS` y en `logging.debug`
  (no en pantalla) y nunca se pierde el texto.
- **Respuestas de una línea** (saludos, confirmaciones): sin caja, solo texto con color por cita.
- **Barra inferior**: `PromptSession(style=Style.from_dict(shell.toolbar_style()))` quita el fondo invertido
  (`noreverse`, fondo `ansiblack`) con solo los 16 colores ANSI (`ansicyan`, `ansiyellow`, `ansimagenta`,
  `ansibrightblack`); con `NO_COLOR`, sin color. `shell.toolbar_segments` reparte el mismo contenido de 0.2.22 en
  segmentos tenues.
- **Pie de una línea** (`render.footer`): `agente · perfil · coste · tiempo · citas N/M ok · ausencias`; sin
  agente (saludos, respuestas de $0 del router) solo el coste y sin línea de ramas. En modo render, las líneas de
  stderr de la corrida (tokens/cache, citas, contradicciones, declarado sin leer, redactado, ramas, ausencias) ya no
  salen por stderr: quedan en `orchestrator.last_detail_lines` y las muestra `/detalle` ("Corrida"), sin llamar al
  modelo. Fuera de render (no TTY, `--quiet`, `--json-out`, bridge) salen idénticas; se comprobó que ningún test ni el
  bridge las parsea en modo render (los tests que las leen llaman a `_print_run_summary` sin render).
- Tests (`tests/test_render_evidencia.py`): estados verde/ámbar/rojo/gris; frase recortada; ausencia refutada; anchos
  100/60/40 con Estado y `:línea` siempre completos y Fuente recortada por el principio; ancho máximo 100; `NO_COLOR`
  conserva el texto sin códigos; modo crudo byte a byte igual a `print_result`; fallo forzado del dibujo y de la
  tabla con caída al render anterior sin perder texto; respuesta de una línea sin caja; barra con `DummyOutput`,
  estilo `noreverse` en ANSI, pegado multilínea y Alt+Enter intactos.

### Límites
- La frase se busca por la cadena literal `ruta:línea` (o el nombre de la ausencia) en la respuesta; si el modelo la
  escribió de otra forma, la celda queda vacía.
- Bajo 60 columnas no hay columna Frase; entre 60 y 100 la Frase se recorta con elipsis al final.
- Probado con `Console(force_terminal)` y pipe + `DummyOutput`, no en una terminal real.

## 0.2.22 — shell nivel 2: encabezado de arranque, barra inferior y /status en paneles (solo TTY interactivo)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`. Sin
dependencias nuevas (rich y prompt_toolkit ya estaban). Todo vive detrás de `nivel2` = REPL con TTY y
`render.should_render` verdadero; en modo plano, `--quiet`, `--json-out`, `MINKA_PLAIN`, `MINKA_SOURCE=bridge` o sin TTY
la salida (banner "dev-agent", `/status` de texto) es byte a byte la de siempre y la línea de stderr no cambia.

- **Encabezado de arranque** (`core/shell.py` `header`, `main._print_header_nivel2`): marca "minka" con la frase de la
  minga y un panel con versión, proyecto y cómo se resolvió (`PROJECT_ORIGIN`: cwd, DEFAULT_PROJECT, --project o
  elección), backend y perfil, topes (sesión, ráfaga, diario) y repo@rama del cwd si lo hay. Con Bedrock, el estado del
  token SSO se lee del caché local (`doctor.sso_token_minutes`); sin red ni modelo al arrancar.
- **Barra inferior** (`ReplReader(toolbar=…)` → `PromptSession(bottom_toolbar=…)`): proyecto · repo@rama · turnos ·
  gasto/tope · atajos (/status /detalle /bien /mal). Es un callable que se evalúa en cada redibujo leyendo el orquestador,
  así se actualiza tras cada turno; se recorta al ancho de la terminal. Sin Rich Live; el pegado multilínea, Enter y
  Alt+Enter no cambian.
- **/status en paneles** (`shell.status_panels`, `main._print_status_nivel2`): los mismos datos de hoy, extraídos a
  `_status_fields`, en tres paneles (Sesión; Proyecto y repos; Memoria y feedback) con color por ✓/✗/⚠. Sin llamadas
  nuevas. El panel de texto de siempre se construye desde los mismos campos.
- Tests (`tests/test_shell_nivel2.py`): barra con `DummyOutput` (texto, sin barra, callable que falla); pegado
  multilínea y Alt+Enter con barra activa; modo plano y `MINKA_PLAIN` con el banner de siempre; `NO_COLOR` conserva el
  texto; anchos angostos; `/status` de texto byte a byte igual.

### Límites
- La barra inferior ocupa una línea de la terminal; en terminales muy angostas se recorta con elipsis.
- El estado del SSO del encabezado es el del caché local (puede estar vigente y aun así fallar la red): es informativo.
- Fuera de alcance, como se pidió: panel lateral, spinner, temas y cualquier cambio en la salida cruda.

## 0.2.21 — `knowledge init --with-model`: narrativa del borrador generada con el modelo, con citas verificadas

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts de agentes, schemas, `AGENT_TOOLS` ni
`MODELS`. El prompt del borrador vive en `core/knowledge/model_draft.py` y no entra en `PROMPT_NAMES`, que es lo que
`core/baseline.py` mezcla en el hash.

- **Flujo** (`main._knowledge_with_model`, `core/knowledge/model_draft.py`): el extractor determinista fija lo suyo
  igual que hoy (python, go, node); con `--with-model` se anexa al final de `architecture.md` una
  "Narrativa (generada con modelo)" por secciones, cada afirmación con UNA cita `alias/ruta:línea` verificada con
  `citation_check` (sin cita válida o ruta inexistente → se descarta; ruta real con línea/símbolo que no cuadran →
  `[revisar]`); cada sección lleva la marca "generado con modelo <modelo>". `_sources.json` registra modelo y conteos.
  Sin stack aplicable (no es node/python/go) mensaje y exit 2 sin gasto.
- **Seguro por defecto**: sin `--apply` solo se escribe el borrador (0600/0700); `knowledge/` solo con `--apply`.
- **Coste**: estimado antes de llamar (caracteres/2,6 + 2.000 tokens de salida, `pricing.cost_usd`), corte si supera
  `--max-usd` (`KNOWLEDGE_MODEL_MAX_USD`, 1,00; exit 3), `budget.BudgetState` para tope de sesión y ráfaga, y
  confirmación con `ApprovalGate` (diff del plan: archivos y estimado); `--yes` la salta. Modelo: `KNOWLEDGE_MODEL`
  o el de `report_agent`.
- **Entrada**: solo `git ls-files`; fuera `.env*`, llaves y certificados, credenciales, `vendor/`, `node_modules/`,
  binarios, archivos > `KNOWLEDGE_MODEL_MAX_FILE_BYTES` y el exceso sobre `KNOWLEDGE_MODEL_MAX_TOTAL_CHARS`; prioridad
  a `package.json`, `tsconfig*.json`, `serverless.yml`, README y manifiestos; `security.redact` y `scan_text` sobre
  cada archivo (un hallazgo lo excluye) y sobre la salida.
- **Privacidad**: la llamada no escribe traza ni métricas; en `MINKA_PRIVATE=1` el recibo del gate no lista archivos.
- `docs/SEGURIDAD.md`: nuevo apartado del flujo; corregido que `config_local.py` y `.env` nacen 0600 desde 0.2.17 y
  añadida la fila de `memoria/pendientes` (0.2.18).
- Tests sin red (`tests/test_knowledge_with_model.py`, modelo simulado): sin `--apply` no se toca `knowledge/`;
  `--max-usd` aborta sin llamar; secretos y excluidos fuera de la entrada; afirmación sin cita verificable descartada
  o `[revisar]`; 0600/0700 con umask 022; fixture Node/TS con citas ok; python y go sin `--with-model` byte a byte
  iguales al borrador determinista; `MINKA_PRIVATE` sin traza, métricas ni archivos en el recibo.

### Límites
- El estimado usa 2,6 caracteres por token y una salida fija de 2.000 tokens: es una cota, no una factura.
- El modelo puede omitir hechos o citar líneas que no sostienen la afirmación: la verificación mira la cita (ruta,
  línea, símbolo), no el sentido; lo `[revisar]` exige lectura humana antes de `--apply`.
- Probado con un cliente simulado; sin corrida real con modelo tras el cambio.

## 0.2.20 — shell: paneles por sección, color por cita y pie de cobertura (solo TTY interactivo)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.
Sin dependencias nuevas (rich ya estaba). La capa actúa únicamente donde `render.should_render` ya daba verdadero;
con `--quiet`, `--json-out`, `--plain`, `MINKA_PLAIN`, `MINKA_SOURCE=bridge` o sin TTY la salida es la de siempre,
byte a byte (`print_response` delega en `print_result`), y la línea de stderr del pie de corrida no cambia.

- **Datos (`citation_check.CheckResult.items`)**: una `CitationItem(path, line, status)` por cita, en orden, con el
  estado de `citations.STATUS_*` (y `simbolo_movido`/`simbolo_ausente` cuando falla el símbolo). El orquestador la
  conserva en `last_citation_items` (se vacía por corrida). Solo datos: ni las decisiones ni el texto anotado cambian.
- **Paneles (`render.print_response`)**: el Markdown se parte por `##`/`###` fuera de bloques ``` en paneles con el
  título a la izquierda; un `# h1` inicial sale como encabezado fuera de los paneles; sin encabezados, un solo panel.
  Las marcas ⚠, la nota "Búsqueda sobre" y "Respuesta acotada" siguen dentro del contenido.
- **Color por cita y por marca (`render.ColorMarkdown`, párrafos, ítems y celdas de tabla)**: verde = cita verificada
  con línea; ámbar = `⚠ símbolo a N líneas`, `⚠ símbolo no está en el archivo`, `(solo knowledge…)`, `⚠ sin fuente`,
  `⚠ inconsistente…`; rojo = `⚠ no existe`, `⚠ línea fuera de rango`, `⚠ sin respaldo`, `⚠ id inexistente…`;
  gris = cita sin línea, ambigua o elidida, `(doc…)`, `(propuesto)`, `(inferido…)`, `(depende de runtime)`,
  `(entrada del…)`, "Búsqueda sobre", "Respuesta acotada", `[fuera del stack: N]`. Conjunto cerrado: nunca se
  interpreta prosa del modelo y el texto de cada marca se conserva junto al color (NO_COLOR y daltonismo).
- **Pie en stdout (`render.footer`, `main._print_footer`)**: solo en modo render y después de `_check_absences`:
  `agente · perfil · $costo · citas ok/total · N sin respaldo [· N declarado sin leer] · ausencias dichas, refutadas`.
  Citas en rojo si falta alguna, verde si todas ok, ámbar si solo hay marcas de símbolo; "sin respaldo" y
  "refutadas" en rojo cuando son > 0; "declarado sin leer" en ámbar y solo si hay. `metrics.agents_label` (nuevo)
  lo comparte con `format_run_summary`, cuya salida no cambia.
- Tests (`tests/test_render_paneles.py`, 15 + 1 en `test_citation_check.py`): títulos de panel, fence que no parte,
  marcas y nota dentro del panel, color por estado en prosa y tabla, ámbar/gris/desconocida sin color, NO_COLOR con
  las palabras, modo crudo byte a byte igual a `print_result`, anchos 100/60/40, pie con colores, `_print_footer`
  solo con render y registro, `last_citation_items` en el orquestador, `items` del verificador.
  `tests/test_render.py` pasa sin cambiar expectativas.

### Límites
- Dentro de un panel el contenido pierde 4 columnas: a 60 columnas o menos las celdas largas de una tabla se parten
  en dos líneas (nunca se duplican); el pie se envuelve si no cabe en el ancho.
- El color de una cita depende de `last_citation_items`: una cita que el verificador no vio (entre comillas, dentro de
  ``` o con `CITATION_CHECK_ENABLED=false`) sale sin color. "Ausencia refutada" solo se colorea en el pie: la línea
  de la respuesta no se marca (igual que hoy).
- Un `##` dentro de un bloque ``` no parte; un encabezado `####` o más profundo queda dentro del panel.
- `NO_COLOR` lo honra rich (no hay lógica propia): quita el color, conserva negrita/atenuado y las marcas.

## 0.2.19 — memoria: sin conclusiones negativas ni citas sin repo; el REPL no manda comandos de la shell al modelo (sin etiqueta propia: se publica dentro de 0.2.20)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.

- **Memoria (A)**: no se propone nada de un turno con conclusión negativa o fuera de alcance. Señales estructuradas
  primero: turno no útil (`router.is_useful_result`) y `claims["absences_said"]` (nuevo: `absence_check.extract` al
  registrar el turno, sin git grep); después `NEGATIVE_RE`, lista cerrada y probada (`no existe`, `no hay`,
  `[NO ENCONTRADO`, `sin evidencia`, `0 hallazgos`, `fuera de(l) alcance`, `no (se) encontr…`, `ningún/ninguna`).
  Tampoco entran afirmaciones sobre el propio buscador (`SELF_SEARCH_RE`, lista cerrada: relevancia, ruido, top-k,
  ranking, rerank, semantic_search, búsqueda semántica, índice vectorial/RAG, embeddings, chroma). Toda cita de una
  propuesta debe llevar ruta completa de repo (`repo/ruta:línea`: alias de REPOS o nombre de la carpeta del repo);
  sin ella la línea no se propone.
- **REPL (B)**: una línea que empieza por `minka ` o por un subcomando del CLI, derivados de la app de typer
  (`cli_command_names`: grupos con sus subcomandos y comandos sueltos), no va al modelo: imprime "eso es un comando
  de la shell; sal del REPL (Ctrl-D) y córrelo" y sigue, a coste cero. Para no comerse pedidos reales, un comando
  suelto cuenta solo si va solo, con una opción `-…` o con un alias de REPOS ("verificar pos" sí; "verificar el flujo"
  es un pedido), y un grupo solo con uno de sus subcomandos.
- Tests: los 3 turnos de ejemplo (consulta "minka memoria listar" con respuesta "no existe", turno no útil, "sin
  evidencia / 0 hallazgos / fuera del alcance") no generan propuestas; cita sin ruta completa no se propone; listas
  cerradas probadas frase a frase; el REPL con orquestador falso recibe 0 llamadas ante tres comandos.

### Límites
- Las listas `NEGATIVE_RE` y `SELF_SEARCH_RE` son cerradas: una negación con otra redacción pasa a cuarentena y la
  decide la revisión humana. `absences_said` cuenta frases, no comprueba el repo.
- Un pedido que empiece exactamente por un comando con una opción `-…` o un alias de REPOS se trata como comando.

## 0.2.18 — memoria con cuarentena: minka propone, una persona aprueba

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.

- **Hoy**: el motor solo leía `knowledge/team/` y el `session_log`; las entradas "Auto-guardado por inactividad
  (workspace guardian)" las escribe `workspace_guardian.py` del workspace, un proceso externo al motor. Nada cambia ahí.
- **Propuestas** (`core/memory/memoria.py`): al cerrar el REPL (`_propose_memory_on_exit`) o con `minka memoria proponer`
  se generan hasta `MEMORIA_MAX_PROPUESTAS` (5) candidatas a partir de los turnos útiles de la sesión: líneas con cita
  `archivo:línea`, sin marcas del verificador (⚠ sin respaldo, ⚠ sin fuente, ⚠ no existe, inferido…), con TODAS sus
  citas verificadas hoy contra REPOS (`citation_check`), de turnos sin "declarado sin leer" (`Turn.claims`, nuevo), sin
  encabezados ni bloques de código, ≤ 400 caracteres y sin duplicados. Nunca se guarda el pedido del usuario.
- **Cuarentena**: `projects/<p>/memoria/pendientes/<id>.json` (id = fecha + hash del texto; fecha, texto, citas,
  estado) con los helpers 0600/0700 de 0.2.17; retención `MEMORIA_KEEP_DAYS` (30) aplicada al listar; las rechazadas
  se borran.
- **Revisión**: `minka memoria revisar` pide a(probar) / r(echazar) / e(ditar) / s(altar) por propuesta; aprobar inserta
  en el `session_log` del proyecto, más reciente arriba, una entrada `## <fecha> — Memoria aprobada por <usuario>`
  (`MINKA_USER` o el usuario del sistema) con una viñeta por afirmación; el mismo día se agrupa. Es el único archivo de
  `knowledge/team/` que se toca, y solo tras la decisión humana. También `minka memoria listar` y
  `minka memoria descartar --todo`.
- **Privacidad**: con `MINKA_PRIVATE=1` (o `MEMORIA_ENABLED=False`) no se genera nada; `security.scan_text` sobre cada
  propuesta (y sobre el texto editado al aprobar): cualquier hallazgo la descarta.
- Tests sin red (`tests/test_memoria_cuarentena.py`, 8): solo citas verificadas y nunca el pedido; nada se escribe sin
  aprobar; `MINKA_PRIVATE` no genera; 0600/0700 con umask 022; un secreto descarta; retención y descartar; `revisar`
  con entrada simulada; gancho de cierre del REPL.

### Límites
- `minka memoria proponer` fuera del REPL arranca un orquestador nuevo: solo propone si hay turnos restaurados en
  memoria; el camino útil es el cierre del REPL. El texto de los turnos viene recortado a `HISTORY_RESULT_CHARS`.
- "Declarado sin leer" se descarta por turno completo (el contador es por paso, no por línea).
- Las afirmaciones se verifican por cita y marcas, no por sentido: una frase con cita correcta pero conclusión errónea
  pasa a cuarentena y depende de la revisión humana.

## 0.2.17 — permisos de MINKA_HOME: todo nace 0600/0700 y el doctor revisa el árbol completo

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.

- **Permisos de MINKA_HOME**: auditoría: `knowledge init --apply` (`extractor.apply_draft`), todo
  `project_scaffold` (`minka init`: `config_local.py` y `.env`; proyectos nuevos por `copytree`; `active-context`),
  la traza (`RunTrace.event`), la carpeta `logs/` del agente, los `--json-out` y la carpeta del borrador de routing
  nacían con el umask (0644/0755); además `mkdir_private(parents=True)` dejaba los padres nuevos con el umask. Ahora:
  `mkdir_private` endurece también los padres que crea, `copy_private` y `harden_tree` nuevos en `metrics`, todas esas
  escrituras usan los helpers, la traza abre con `os.open(…, 0o600)` y el ejecutable `minka` (`main:cli`) fija
  `umask 077` como red de seguridad. `minka doctor` revisa MINKA_HOME completo y recursivo (archivos 0600, directorios
  0700, `.DS_Store` ignorado; también OUTPUT_DIR/PROJECTS_DIR/CHROMA_PATH si viven fuera) y `--reparar-permisos` lo
  corrige todo. Tests con umask 022 (`tests/test_permisos_umask.py`).

### Límites
- El `umask 077` lo fija solo el ejecutable `minka`; `bridge.py` y los tests llaman al código como librería y
  dependen de los helpers. Lo que haya en MINKA_HOME antes de esta versión sigue abierto hasta correr
  `minka doctor --reparar-permisos` (en el directorio de datos real: 29 archivos 0644 y 9 carpetas 0755 bajo
  `projects/`, `config_local.py` 0644 y la raíz 0755, medido el 2026-12-01).
- Probado con módulos Go temporales (con y sin `main`); no se ejecutó contra los repos reales del proyecto tras el cambio.

## 0.2.16 — `minka verificar` en repos sin paquetes main

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.

- **Causa**: `verify.py` compilaba con `go build -o <tmp>/bin/ ./...`; con `-o` a un directorio Go exige paquetes
  `main`, y una librería (sin `main`) fallaba en 1 s con "go: no main packages to build" informado como
  "fallo (go build)" del repo.
- **Arreglo**: `go build ./...` sin `-o` (con varios paquetes o uno que no es main descarta el resultado y solo
  comprueba que compila; si `./...` fuera un único `main`, el binario cae en el worktree temporal, que se borra).
  `go vet ./...` igual.
- **Clasificación**: una salida de `go` que delata un error de la propia invocación (`TOOL_ERROR_PATTERNS`: "no main
  packages to build", "-o must be a directory…", "flag provided but not defined", …) se informa como
  `error de verificar (configuración de verificar (<fase>))`, no como fallo del repo; `exit_code` devuelve 2 en ese
  caso (1 sigue reservado a fallos del código).
- **Tests** (`tests/test_verificar.py`): librería sin `main` → ok y sin binarios; repo con `main` → ok sin binario en el
  origen; código que no compila → fallo con el error de Go; error de herramienta inyectado → estado aparte y exit 2;
  invariante HEAD/status/stash/worktrees/archivos del repo de origen idénticos antes y después.

### Límites
- `TOOL_ERROR_PATTERNS` es una lista cerrada de mensajes de `go`; un error de invocación con otro texto seguiría
  saliendo como fallo del repo.
- Probado con módulos Go temporales (con y sin `main`); no se ejecutó contra los repos reales del proyecto tras el cambio.

## 0.2.15 — `minka verificar` (go build + go vet sobre una foto del repo) y cobertura declarada ("declarado sin leer")

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas, `AGENT_TOOLS` ni `MODELS`.

- **`minka verificar [repo]`** (`core/verify.py`, v1: solo build y vet). Por cada repo de REPOS (o el alias dado, también
  `--repo`): foto con `git stash create` (los cambios de archivos rastreados sin commitear; si está vacío, HEAD), montada
  con `git worktree add --detach` en un temporal; ahí `go build -o <tmp>/bin/ ./...` y `go vet ./...` con un entorno
  mínimo: PATH y TMPDIR del shell, HOME temporal, GOCACHE y GOMODCACHE existentes (`go env`), `CGO_ENABLED=0`,
  `GOTOOLCHAIN=local`; con `vendor/` → `GOFLAGS=-mod=vendor`, sin él → `GOPROXY=off` y, antes de compilar, la lista de
  `require` de go.mod que no están en GOMODCACHE (lo que pediría red), sin descargar nada. En macOS con `sandbox-exec`
  los comandos corren con `(deny network*)` (probado a mano: build y vet pasan y GOCACHE sigue sirviendo). Nunca
  `go test` ni `go generate`; tope 300 s por repo, compartido entre build y vet. Salida por repo:
  `alias: ok | fallo (fase) | omitido (motivo)`, las notas de la foto (cambios sin commitear, archivos sin seguimiento
  fuera, vendor o módulos fuera del caché, sandbox, segundos) y las primeras 20 líneas de error por `security.redact`
  (la ruta del worktree se muestra como el alias). Limpieza en `finally`, también ante Ctrl-C: `git worktree remove
  --force` + `prune` y borrado del temporal; el árbol de trabajo del repo real no se toca. Exit 1 si algún repo falla,
  2 si no se verificó ninguno (sin go, sin go.mod, alias desconocido, REPOS vacío). Tests: `tests/test_verificar.py`
  (módulo válido, error de compilación con limpieza, stash create con cambios sin commitear y origen intacto, módulo
  fuera del caché sin descarga, sin go, Ctrl-C, timeout, redacción, CLI); los que compilan se omiten sin `go` en el PATH.
- **Cobertura declarada** (`core/orchestrator/coverage_check.py`, v1). Durante cada paso `BaseAgent` guarda EN MEMORIA
  las rutas vistas (`seen_paths`: el `path` ya resuelto de `read_file` y `grep_code`, y toda ruta con extensión del
  stack que aparezca en el resultado de cualquier tool; nada va al usage, al log ni a disco). Al cerrar el paso se
  cuentan las citas de la respuesta cuyo archivo se resuelve en REPOS y no está entre las vistas: `claims_unread` en
  el registro, el agregado y `minka stats` ("declarado sin leer: N") y la línea tenue "declarado sin leer: N" sin ⚠,
  solo si N > 0. Una cita ambigua se da por vista; lo que no resuelve (knowledge `.md`, rutas inexistentes, literales
  entre comillas, bloques ```) no cuenta; un agente sin `seen_paths` (falso) no cuenta. También con `--agent` y bridge.
  Nada se marca en el texto. Tests: `tests/test_cobertura_declarada.py`.

### Límites
- `verificar` ignora los archivos sin seguimiento (dice cuántos quedan fuera) y no ejecuta tests ni `go generate`: un
  repo "ok" compila y pasa vet, nada más. Los repos sin `vendor/` dependen de lo que ya haya en GOMODCACHE: si falta
  un módulo el resultado es "fallo" con la lista de lo que pediría red, no una descarga. `git stash create` y
  `git worktree add` escriben objetos y metadatos bajo `.git/` del repo real (nunca en el árbol de trabajo).
  `sandbox-exec` está deprecado por Apple: si falta, los comandos corren sin sandbox y la salida lo dice. Probado
  sobre módulos temporales de un archivo, no sobre los repos reales ni con `vendor/` real.
- "declarado sin leer" es heurístico: una ruta que salió en un listado o en un `grep` cuenta como vista aunque el
  agente no la haya abierto, y el registro es por paso (una cita a un archivo leído en el paso anterior del plan cuenta
  como no vista). Ruido y precisión sin medir: no hay corpus de bugs sembrados ni corrida con modelo tras el cambio.
- No implementado: relanzar al agente cuando N > 0, "leído sin usar", `go test` en `verificar`.
- Pospuestos: embedder multilingüe para el índice RAG y skills por proyecto.

## 0.2.14 — extra [rag] en toda instalación, doctor bloqueante sin chromadb, semantic_search con salida útil

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas ni `AGENT_TOOLS`.

Causa: tras `publicar.sh --release`, minka quedó instalada sin el extra `[rag]` y `semantic_search` falló.

- **`[rag]` en todo `uv tool install`**: `publicar.sh` (reinstalación desde el tag y la pista manual), `release.sh`
  (la instalación aislada de comprobación), `rollback.sh` (`MINKA_EXTRAS` por defecto `[rag]`; `""` lo quita a
  propósito), el job `build-install` del CI y la línea de instalación del README. Test que recorre esos archivos y
  exige el extra en cada `uv tool install` (`tests/test_rag_extra.py`).
- **doctor**: con `RAG_ENABLED=True` y chromadb ausente, ✗ "ausente con RAG_ENABLED=True: BLOQUEANTE" y la pista
  "reinstala con [rag]: …"; `--post-instalacion` dice "no lista: revisa los ✗ bloqueantes".
- **semantic_search sin chromadb** (`chroma_client.ChromaUnavailable`): el RESULTADO de la tool es "índice no
  disponible; usa grep_code y read_file" (texto del resultado, no del schema) y el orquestador imprime una línea tenue
  "RAG no disponible: reinstala con [rag]" una vez por paso, salvo en silencio.
- **publicar.sh**: "nada que publicar" sale como ⚠ con exit 0. Búfer de la terminal: `read` consume UNA línea, así que
  lo tecleado durante el escaneo o la espera del CI (p. ej. un `:wq`) llegaba al shell al salir; `flush_stdin` vacía lo
  pendiente antes de preguntar y antes de terminar, sin bloquear (`read -t 0`). Test que compara la lista de
  permitidos de `tests/` del script con la del CI.

### Límites
- `flush_stdin` solo actúa con TTY; probado forzando la condición sobre un pipe, no con una terminal real.
- La instalación aislada del CI y de `release.sh` con `[rag]` descarga chromadb: más lenta y con red; no ejecutada
  en GitHub tras el cambio.
- El aviso "RAG no disponible" sale una vez por paso del plan (no una por sesión) y solo si el agente llamó a
  `semantic_search` en ese paso.

## 0.2.13 — reporte vía architecture con perfil decisión (REPORT_VIA_AGENT)

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): no se tocan prompts, schemas ni `AGENT_TOOLS`.

- **Reporte por defecto con architecture** (`router.apply_hard_rules`, `report_via_architecture`): un pedido de
  reporte, informe o resumen ejecutivo ya no va a `report_agent`; el paso pasa a `architecture_agent` con
  `profile: decision` y, si el plan era `[architecture, report]`, colapsa en UN solo architecture que hereda ese
  perfil (una llamada menos). La línea de decisión dice "reporte vía architecture (REPORT_VIA_AGENT=False)" y no
  baja la confianza. `REPORT_VIA_AGENT=True` (config, env o por proyecto) restaura el comportamiento anterior.
  `--agent report` no cambia. "documenta", "documento" y "minuta" siguen en `report_agent`: sin datos de evals. La
  guarda "report exige pedir un reporte o un resultado previo" sigue igual. El orquestador respeta `step["profile"]`
  antes de `profile_for`. Casos de routing ajustados sin cambiar su intención: `reporte` y
  `encadenado_donde_despues_reporte`. Tests: `tests/test_report_via_architecture.py`.
- Set de oro del proyecto de referencia: `draft-existence-3` ahora con `forced_agent=architecture` (copia previa
  `cases.json.pre_v0213`, 0600; nada más tocado, nada marcado revisado).

### Límites
- Base de la decisión: dos evaluaciones con 3 casos de reporte y UNA corrida cada uno (empate en 2, y 2
  afirmaciones sin respaldo del brazo report_agent contra 0 en el tercero). Muestra pequeña; reversible con
  `REPORT_VIA_AGENT=True`.
- Costo del brazo report_agent solo por la medición previa (n=8): $0.56 frente a $0.36 por corrida, tarifa de lista.
- Relleno del encabezado de report_agent no confirmado (2 corridas en los 14 días de retención).
- Para un plan de un solo paso, el perfil decisión dice "nada que no esté en el paso previo" sin que haya paso
  previo: es el mismo perfil que ganó en la comparación forzada, no se ajustó el texto (moverlo cambiaría el bloque
  user, no el prompt_hash, pero no hay medición).

## 0.2.12 — publicar.sh, evals --aprobar/--retirar, doctor --reparar-permisos y --post-instalacion

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): nada toca schemas, `AGENT_TOOLS` ni prompts.

- **`scripts/publicar.sh "mensaje" [--release vX.Y.Z] [--dry-run]`**: exige rama `main`, repo `motor-nuevo` e índice
  vacío; agrega SOLO rutas de la lista permitida (`src`, `tests`, `docs`, `scripts`, `.github`, `baseline`,
  `CHANGELOG.md`, `CLAUDE.md`, `README.md`, `pyproject.toml`, `uv.lock`) y se detiene listando cualquier otro archivo
  modificado o sin seguimiento; escanea lo staged con `security.scan_text` (un hallazgo de alta confianza detiene,
  salvo las fixtures de `ALLOW_TESTS`, la misma lista que el CI); muestra `git diff --cached --stat` y los archivos y
  pide UNA confirmación `[s/N]` (sin TTY o con `--dry-run` no publica y deja el índice como estaba); commit, push
  (nunca `--force`), espera al CI con `ci_status.sh` hasta `CI_TIMEOUT_SECONDS` (900) cada `CI_POLL_SECONDS` (20) y se
  detiene con failure. Con `--release`: pyproject, README y uv.lock deben declarar la versión; corre `release.sh`
  (nunca `--forzar`), sube el tag, reinstala con `uv tool install` desde el tag y corre `minka --version` y
  `minka doctor`; tabla resumen al final. Cualquier fallo imprime cómo continuar a mano. Probado sin red
  (`tests/test_publicar.py`: repo temporal llamado `motor-nuevo`, remoto bare, `gh` falso, clave construida en
  runtime); el camino completo de release contra el remoto real NO se ejecutó.
- **`minka evals quality --aprobar ID` / `--retirar ID`** (`quality_evals.approve_case` / `retire_case`): copia previa
  `cases.json.pre_<fecha>` (0600; `_2`, `_3`… si ya existe), cambian solo ese caso (review → revisado / lo quitan) y
  dicen qué cambió. Sin corrida con modelo.
- **`minka doctor --reparar-permisos`** (`doctor.repair_permissions`): 0700 a los directorios y 0600 a los archivos de
  `output/` completo, `projects/*/evals` y `.chromadb`; lista lo cambiado (el resto de `projects/` no se toca).
  **`minka doctor --post-instalacion`** (`doctor.post_install_summary`): `minka --version`, los chequeos y una tabla
  con versión, commit, requested_revision, origen, chequeos ok/con problemas, bloqueantes y resultado.

### Límites
- `publicar.sh` pide `gh` con sesión para esperar al CI (sin él se detiene tras el push con la pista para seguir a
  mano); el tope del CI y la espera se probaron con 1 s; la reinstalación desde el tag y `minka doctor` posteriores
  solo en diseño (el repo de prueba no es un paquete instalable). `PUBLICAR_SIN_TTY_OK=1` existe solo para los tests.
- La lista `ALLOW_TESTS` vive duplicada en `ci.yml` y en `publicar.sh`: al añadir una fixture falsa hay que tocar
  ambas.
- `--reparar-permisos` sigue enlaces simbólicos solo para saltarlos y no toca `config_local.py` ni `.env`.

## 0.2.11 — contradicciones entre pasos, /blame, evals de reporte, knowledge init para Node

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60): nada de esto toca schemas, `AGENT_TOOLS` ni prompts.

- **Contradicciones entre pasos** (`core/orchestrator/contradiction_check.py`, post-respuesta y determinista):
  (a) un paso niega ("no existe", "no hay", "no se encontró"…) un símbolo en backticks que un paso anterior citó
  en una línea `archivo:línea` cuyo texto fuente lo contiene (la negación se acota a su cláusula: `;`, `:`, `.`);
  (b) la misma cita en dos pasos con cifras distintas (variante intra-run de `ConsistencyMemory`). Solo cuenta:
  `claims_contradictory` en el registro, el agregado y `minka stats`, y la línea tenue "contradicciones entre
  pasos: N" sin ⚠, solo si N > 0. Nada se marca en el texto.
- **`/blame archivo:a-b`** en el REPL (`main.blame_text` → `git_tools.git_blame`): `git blame -L a,b --date=short`
  con `_run_git` (30 s), archivo excluido → mensaje sin contenido, rango inválido → error, tope de 60 líneas y
  8 KB con nota, salida por `security.redact`, solo archivos resueltos en `REPOS`. No es tool del agente.
- **Evals de tipo `reporte`** (`quality_evals.py`): la métrica principal es `claims_unsupported` + `claims_inferred`
  de `last_claims` por corrida (acierto solo si ambos son 0 y, si hay `must_say`, lo dice); `default_runner`
  devuelve también `last_claims` (los runners de 3 elementos siguen valiendo: no evaluable). `expect.compare`
  `{forced_agent, profile}` corre la misma pregunta con otro agente y perfil (antes/después) y se informa al lado
  sin puntuar; entra en la proyección y el gasto (`--runs 1`, `--max-usd 6`). `Orchestrator.run(forced_profile=)` y
  `EvalCase.forced_profile` fijan el perfil solo en modo forzado (bloque user, no system). Plantilla genérica: 5
  casos `reporte` (30 en total). Comparación con modelo: NO ejecutada.
- **`knowledge init` para Node** (`extractor._node_imports`): `package.json` (name, dependencies, workspaces) e
  imports relativos (`from './x'`, `import './x'`, `require('./x')`) con cita `archivo:línea`; los externos no se
  listan; árbol con `.ts/.js`; 3 patrones de secretos nuevos (`NPM_TOKEN`, `GITHUB_TOKEN`, `NPMRC_AUTH_TOKEN`) que
  abortan el borrador como los demás. Bloqueo de node retirado. `--with-model` NO implementado.

### Límites
- Ruido de las contradicciones no medido: solo 10 de 371 corridas guardadas tienen plan de 2+ pasos y las vistas
  previas no conservan pares de pasos. La regla (a) exige que el símbolo esté en la línea citada del fuente vivo;
  la (b) compara cifras por cita escrita. Probado solo con agentes falsos.
- Relleno de `report_agent` en el encabezado no confirmado: `agent_runs` retiene 14 días (2 corridas, ambas con
  título genérico), no un mes.
- Casos `reporte` reales: 5 `sin revisar`, con hechos verificados por `git grep -w` y sin corrida con modelo; los
  `anchor` son informativos (no caducan el caso).
- `/blame` muestra autor y fecha del commit: no entra al modelo ni a disco, pero sí a pantalla.
- Pendientes: `--with-model` en `knowledge init` y la memoria con cuarentena (propuestas a `team/` con revisión).

## 0.2.10 — duraciones en forma de código, salud con corridas mínimas, locks huérfanos, suite hermética, CI en Node 24

`prompt_hash` sin cambio (aabeff39c4ee / a447c50efa60). La 0.2.9 nunca llevó etiqueta: todo lo suyo sale con `v0.2.10`.

- **Duraciones (`claim_check.Evidence.support_duration`)**: un plazo de la respuesta ("30 s", "5 min", "300 s") cuenta
  como "(código)" si el repo lo escribe como `N * time.Second|Minute`, `time.Duration(N) * time.Second`, `ExpiresIn: N`,
  `"expires_in": N` o `RefreshExpiresIn: N` (segundos), tests incluidos (`git grep -E -w`, sin `\b` por portabilidad).
  El código gana al knowledge; "solo knowledge" y "⚠ sin fuente" siguen igual. Días, semanas y decimales solo por literal.
- **doctor / salud (`health.health_alerts`)**: "Citas no encontradas 7 días" exige además `HEALTH_MIN_RUNS` (5)
  corridas en la ventana: 1 corrida con 35 citas → "sin datos suficientes (n=35; corridas=1 < 5)". El detalle dice
  "crecieron" solo si la semana previa tiene n ≥ `HEALTH_MIN_N` y el valor subió; la pista ya no lo afirma.
- **Locks huérfanos (`metrics.remove_orphan_locks`)**: `rotate_runs` y `stats --purge` borran los `<día>.jsonl.lock`
  cuyo `.jsonl` ya no existe (`locked` los crea y nunca los quitaba).
- **Suite hermética (`tests/conftest.py`)**: además de `MINKA_*`, `AWS_*` y `ANTHROPIC_API_KEY`, se limpian todas las
  variables sin prefijo que la app lee con `os.getenv`/`os.environ` (`TRACE_ENABLED`, `LLM_BACKEND`, `HEALTH_*`,
  `MODEL_*`, `LIVE_CONTEXT_*`, …), sacadas del código fuente al arrancar; git con `GIT_CONFIG_GLOBAL` propio,
  `GIT_CONFIG_NOSYSTEM=1` e identidad por `GIT_AUTHOR_*`/`GIT_COMMITTER_*`; `UV_PYTHON=sys.executable` en los tests
  que corren `uv` offline (el runner no tiene Python gestionado con HOME temporal: exit 2 en el CI 0.2.9).
- **CI**: `actions/checkout@v7` (v7.0.1, Node 24, tag mayor `v7` existe) y `astral-sh/setup-uv@v10.4.0` (Node 24;
  no publica tag mayor `v10`, su README fija por SHA). Verificado con `gh api` el 2026-11-26 sobre `action.yml`.

### Límites
- Marcas de símbolo sin resolver: re-anotando 132 vistas previas (500 caracteres, redactadas) contra los repos vivos
  quedan 10 marcas de 91 citas con símbolo (4 "lejano", 6 "ausente"); ninguna cae hoy en la línea citada. Las 4
  "lejano" son símbolos usados en el archivo citado pero definidos en otro; de las 6 "ausente", 2 están definidas en
  otro archivo (archivo equivocado) y 4 no existen en los repos (error real). Regla propuesta, NO aplicada: "lejano" con
  definición en otro archivo → nota informativa "(usa `X`, definido en …)" sin ⚠; "ausente" con definición en otro
  archivo → "⚠ símbolo definido en <archivo>"; sin definición en ningún repo → ⚠ como hoy. Las métricas acumuladas
  (347 corridas: 19 lejano, 14 ausente) son de respuestas completas y no se pueden reclasificar: las previews no
  guardan marcas.
- Set de oro que caduca al avanzar el ticket: el patrón de `draft-existence-6` ya no existe en ningún repo (retirado);
  `abs-logon-pos` dejó de ser una ausencia porque el ticket añadió el cliente (reescrito como existence con anchor,
  `review: sin revisar`); `abs-logon-hsm` sigue siendo ausencia (solo comentarios); los anchor de `cons-sender-url` y
  `cons-panfor` siguen definiendo su símbolo pero cambiaron desde su `repo_commit` (15+/33− y 27+/103−): caducan en la
  validación en frío hasta refrescar `repo_commit`. Copia previa `cases.json.pre_v0210` (0600). Sin `--refresh` ni
  corrida con modelo.

## 0.2.9 — privacidad: modo privado, permisos 0700/0600, Chroma sin telemetría ni descargas, retención corta

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60): ni schemas ni prompts
cambian; nada de lo que viaja al modelo cambia. Todo está descrito en `docs/SEGURIDAD.md`.

- **Permisos**: `.chromadb` con directorios 0700 y archivos 0600 (`chroma_client.harden_chroma_dir`, al abrir
  el cliente y al terminar cada indexado); `state/current_run.json` redactado con `security.redact` y 0600
  (`orchestrator._save_state`); `receipts/`, `evals/*.json` (draft y `--refresh`) y `knowledge_draft/` con
  `mkdir_private`/`write_private`/`append_private`. `minka doctor` revisa además `state`, `receipts`,
  `knowledge_draft`, `evals/*.json(l)` y `.chromadb` (archivos y directorios), avisa de un `current_run.json`
  con más de 1 día y lo borra solo con `minka doctor --limpiar`.
- **Chroma** (`chroma_client.py`): `Settings(anonymized_telemetry=False)`; función de embeddings EXPLÍCITA
  `LocalEmbeddingFunction`, subclase de `DefaultEmbeddingFunction` (misma ONNX MiniLM local, mismo nombre
  registrado `default`). Verificado en chromadb 1.5.9 con directorios temporales: pasar `ONNXMiniLM_L6_V2()`
  u otra función a una colección persistida con la por defecto da `ValueError` ("Embedding function
  conflict"); con el nombre `default` reabre sin conflicto ni reindexado. Sin descargas: si el modelo no está
  en `~/.cache/chroma/onnx_models/…` falla con mensaje claro; `minka --index-repos --permitir-descarga` lo baja
  UNA vez. `HF_HUB_OFFLINE=1` y `DEEPEVAL_TELEMETRY_OPT_OUT=YES` fijados en `config.py`.
- **Modo privado** `MINKA_PRIVATE=1` (`config.PRIVATE_MODE`): `agent_runs.jsonl` con `task_sha`/`task_len`/
  `result_len` y sin `task` ni `result_preview`; métricas sin `reasoning` y con `cwd` reducido al último
  componente; traza con `<str:N>`; feedback siempre con `request_sha` y nota vacía; no se escribe
  `current_run.json`; `--json-out` sin `task`; `index_knowledge` omite `knowledge/team/` y purga lo que
  hubiera. `minka doctor --privado` lista, sin contenido, qué de `team/` sigue indexado;
  `minka --index-knowledge --sin-team` lo retira con copia previa `.chromadb.pre_<fecha>`.
- **Retención** (`retention.py`): `AGENT_LOG_KEEP_DAYS` 14 (7 en privado); la copia `.1` lleva el MISMO corte
  (ya no conserva lo retirado), es 0600 y se borra a los `AGENT_LOG_COPY_KEEP_DAYS` (14) sin reescribirse;
  `evals/*_feedback.jsonl` a `FEEDBACK_KEEP_DAYS` (90). Todo anunciado al abrir la primera corrida
  (`rotation_notice`, `feedback_rotation_notice`). Métricas siguen en 90.
- **Release** (`scripts/ci_status.sh`, `release.sh`): con el CI en `queued`/`in_progress`/`pending`/`waiting`/
  `requested` (o concluido sin éxito ni fallo) el release FALLA salvo `--forzar`; `failure`/`cancelled` fallan
  siempre; sin runs o sin `gh` solo avisa. Tests con un `gh` falso.
- Tests sin red (`tests/test_privacidad.py`, 23): ningún archivo bajo `OUTPUT_DIR` ni `PROJECTS_DIR` contiene la
  tarea ni 20 caracteres de la respuesta en modo privado; permisos tras indexar un repo temporal; función
  explícita y telemetría apagada con un `chromadb` falso que registra kwargs; rotación del `.1` y del feedback
  con fechas fijas; `doctor --limpiar`; `--json-out` sin `task`; `release.sh` con `gh` falso en `in_progress`.

- **Redacción de la entrada al modelo** (`base_agent._redact_input`): `security.redact` cubre ahora, además de
  los resultados de las tools, el knowledge del system (`_build_system_prompt`, solo el bloque de knowledge;
  el prompt de identidad no se toca), el contexto vivo, las decisiones y los recuerdos al anteponerlos al
  mensaje user en `run`. Determinista y construido una vez por corrida: el system sigue byte-idéntico entre
  iteraciones y el prefijo cacheado se reescribe una sola vez, igual que al editar un `.md`. `prompt_hash` no
  cambia (no mira el knowledge). Conteos por tipo en `last_usage["security"]["redacted"]` (ya en `minka
  stats`) más `input_redacted`; `security_input_redacted` en el registro de la corrida y una línea tenue
  "redactado en entrada: N" en stderr solo si hubo alguna. `_pan` ya no cuenta como PAN una tira de un mismo
  dígito repetido (un IV de ceros pasa Luhn). Tests sin red en `tests/test_redaccion_entrada.py`.
  Límite real: la redacción es por forma, sin lista de ejemplos ni marcas, así que puede dar falsos positivos
  (13-19 dígitos válidos por Luhn pegados a `=`/`:` en un token tipo KCV se redactan); se desactiva con
  `SECRET_REDACTION_ENABLED=False`. Conteo en seco sobre el knowledge, el contexto vivo y las decisiones del
  proyecto de referencia (2026-11-25): 0 redacciones efectivas tras descartar los dígitos repetidos.

### Límites
- El 0600 no protege de un proceso del mismo usuario; el pedido se ve en la lista de procesos con `minka "…"`.
- La copia `.1` ya no sirve para recuperar líneas retiradas: es solo respaldo ante un fallo al truncar.
- `backup_index` copia `.chromadb` entero (hoy ~120 MB por copia): borrar las copias a mano cuando sobren.
- En modo privado no hay resume ni `--from-feedback`; `knowledge draft` sigue escribiendo (0600).
- Telemetría del núcleo Rust de chromadb: **no verificado**; el emisor Python es un no-op en 1.5.9.
- Sin corrida real de indexado tras el cambio (sin modelo ni red en esta sesión): la función explícita se
  probó contra chromadb real solo con colecciones vacías en directorios temporales.

## 0.2.8 — evals quality puntúa la respuesta cruda; Sí/No, "Total: N" y valores solo del anchor

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60): ni schemas de tools ni
prompts cambian; solo el evaluador, `strip_marks` y un atributo del orquestador.

Diagnóstico (`quality_v4`, 2026-11-19, `--runs 1`): 7 no evaluables frente a 2 en `quality_v3`. Tres causas
sumadas: (1) con una sola corrida `consolidate` no puede descartar un no evaluable (en v3 los tapaban las otras
dos); (2) `default_runner` puntuaba la respuesta YA con las notas de pantalla: la nota `_Búsqueda sobre:
pos@rama (+67 sobre master), hsm@rama (+9 …)_` aportaba 67/9/10/5 y el 16743 del nombre de la rama (5 enteros
→ "6 números candidatos" en dos count, reproducido exacto), y la marca `⚠ no existe` de citation_check entraba
en `_NEGATION_RE` (existence "no afirma ni niega con claridad"); (3) negaciones parciales en prosa junto a
citas, ya presentes en v3.

- **Respuesta cruda** (`Orchestrator.last_raw_result`): la respuesta antes de `with_bounded_note` y
  `_with_branch_note`, en los dos caminos (forzado y plan); vacía si la corrida no llegó a un agente.
  `quality_evals.default_runner` puntúa ese texto (cae a la mostrada si está vacía).
- **`strip_marks` como defensa** (`claim_check._MARKS_RE`): además de las marcas del verificador quita
  `⚠ no existe`, `⚠ línea fuera de rango`, la nota `Búsqueda sobre…`, la nota "Respuesta acotada…" y la
  cabecera `[fuera del stack: N coincidencias]`. Test central: añadir CUALQUIER nota de pantalla a una
  respuesta no cambia su puntuación.
- **existence**: si la respuesta empieza con Sí/No (con o sin tilde, con signos o negrita) eso es la
  afirmación, antes que `_NEGATION_RE`. "No" con citas es evaluable (fallo si el patrón existe).
- **count**: una línea `Total: N` (también `**Total:** N`, `Total = N`) decide; sin ella, o con dos distintas,
  sigue el conteo de enteros sueltos. Los casos count del proyecto piden "Termina con una línea 'Total: N'"
  (`cases.json`, copia previa `cases.json.pre_v028`).
- **consistency**: los valores se comparan solo en citas cuyo archivo es un anchor resuelto
  (`_cite_in_anchor`); las citas de apoyo solo entran al Jaccard informativo.
- Casos `draft-existence-2/6/8` del proyecto con `forced_agent: architecture` ("forzado: medir formato")
  para que el planner no reescriba la pregunta (alargaba el pedido de 34-74 a 163-205 caracteres). Ningún
  caso cambia de `review`.
- Tests sin red (`tests/test_quality_evals.py`, 36): nota de rama con 67/9/10/5/16743 en un count, `⚠ no
  existe` en un existence, desglose "1/3/7" con y sin línea Total, respuesta que empieza con No y trae citas,
  valor distinto en una cita de apoyo, símbolo retirado del archivo (caso de `draft-location-5`) y
  `last_raw_result` sin notas con agente falso.

### Límites
- El efecto de `[fuera del stack: N]` en count está **inferido** (añade un entero si N ≠ la respuesta), no
  medido en respuestas reales: los reportes no guardan el texto y la vista previa corta a 500 caracteres.
- El desglose del modelo ("3 handlers: 1 … 7 …") sigue ocurriendo; sin línea Total el caso queda no evaluable.
- Los valores de consistencia se agrupan por LÍNEA: una cita de apoyo en la misma línea que la del anchor
  comparte sus valores y sí penaliza; la comparación es por cita escrita (`token.go:6` ≠
  `svc-api/service/token.go:6`).
- El set de oro se ajustó mirando los fallos de v4 (inputs count, `forced_agent`): la próxima corrida no es
  comparable con v3/v4 sin ese aviso.
- `draft-location-5` caducó porque el símbolo se retiró del repo (no se movió): retirar o redefinir el caso,
  `--refresh` no aplica. `cons-sender-url` y `cons-panfor` caducaron por cambios en el anchor con el símbolo
  aún definido: revisar y `--refresh`.
- Sin corrida real de evals en este cambio (sin modelo): todo probado con runner y agentes falsos.

## 0.2.7 — paso 12b-C: que un "no existe" no salga de buscar solo en el tipo de archivo del stack

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60): ni schemas de tools ni
prompts cambian; solo el resultado de una tool y una nota en pantalla.

- **A. Búsqueda fuera del stack** (`core/tools/filesystem/search_tools.py`): `grep_code` y `find_usages`,
  cuando el patrón es un NOMBRE LITERAL (`re.escape(p) == p`, o el símbolo de `find_usages`), el glob es el
  del stack y la pasada da 0 coincidencias, recorren UNA vez el árbol con `os.walk` podando carpetas y
  miran solo `EXTRA_SEARCH_GLOBS` (default `serverless.yml`, `*.yml`, `*.yaml`, `Makefile`, `*.sh`; `*.json`
  NO entra por defecto, el proyecto puede añadirlo en `projects/<p>/config.py`). `EXTRA_SEARCH_SKIP`
  (`package-lock.json`, `*.lock`, `go.sum`, `.idea`, `bin`, `.serverless`, `vendor`, `node_modules`, `.git`)
  además de `EXCLUDE_PATTERNS`. Topes: archivos ≤ 1 MB, 3 coincidencias por archivo, 20 en total, líneas a
  160 caracteres y por `security.redact`. Salida: `[sin coincidencias en *.go]` + `[fuera del stack: N
  coincidencias]` + `ruta:línea: texto`. `EXTRA_SEARCH_GLOBS=()` la apaga. Un glob elegido por el agente se
  respeta sin segunda pasada.
- **B. Nota "Búsqueda sobre"** (`orchestrator._with_branch_note`, `branches.search_note`): añade
  `archivos: <globs recorridos>` tomados de los args registrados de las tools de búsqueda
  (`Orchestrator.searched_globs`; con A activa, un grep literal cuenta sus globs extra). Si la respuesta niega
  un nombre (`absence_check.STRICT_RE`) en una línea que habla de infraestructura
  (`lambda|queue|cola|tabla|table|env|handler|function|sqs|dynamo`) y ningún glob recorrido fue YAML/config,
  añade `no se buscó en YAML/config` aunque los repos estén en su base. Solo en pantalla: nunca al modelo ni a
  la memoria.

### Límites
- Cota medida: 1-3 de 91 negaciones afectadas, sobre vistas previas de 500 caracteres (`agent_runs.jsonl`),
  no sobre respuestas completas. El caso claro es un nombre declarado solo en `serverless.yml` del repo
  nombrado. Del set de oro solo `abs-logon-pos` podría cambiar (1 línea `.yml` en pos); los demás no tienen
  coincidencias fuera de `.go`.
- El ejemplo `'*.go'` del schema de `grep_code` sigue sesgando al modelo (83 % de los grep guardados usan
  `*.go`); no se tocó porque mueve el `prompt_hash`.
- En esta máquina no hay ripgrep real en PATH: la pasada del stack corre el fallback Python y los tests con
  rg quedan en skip (no verificado aquí). La pasada extra es Python siempre.
- Sin medición de latencia en repos grandes; la pasada extra lee archivos ≤ 1 MB de los globs listados.

## 0.2.6 — paso 12b, ajustes del medidor (sin dato, amend atómico, filtro de la base, ausencias informativas)

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60). Solo lectura local y
contadores; ningún cambio toca el mensaje al modelo ni la respuesta mostrada.

- **Clave ausente = "sin dato", no 0** (`metrics.health_categories`, usado por `stats --salud` y
  `--freeze-baseline`): un registro de una versión anterior sin `citations_symbol_*`, `absences_*`,
  `interrupted`, `iterations_capped`, `ends_with_offer`, `tokens` o `citations_*` queda fuera del n de esa
  categoría; si ninguno la tiene se muestra "— (n=0)". Test con registros antiguos sin la clave.
- **Amend atómico** (`metrics.amend_run_record`): antes leía y truncaba en sitio, no atómico, y un append
  concurrente se perdía. Ahora `metrics.locked(path)` (`fcntl.flock` sobre `<día>.jsonl.lock`, 0600)
  envuelve `append_private` y el amend, que escribe un temporal 0600 + `fsync` + `os.replace`
  (`replace_private`). Test con dos procesos reales (REPL y bridge simulados): 80 líneas, ninguna
  perdida ni duplicada.
- **Base v3 con `source_filter`** (`freeze_baseline`): guarda el filtro de fuentes (`ok_only`, sin
  `eval_quality`; `metrics.SOURCE_FILTER`) y el n por categoría. `stats --salud` avisa en amarillo si la
  base usa otro filtro o no lo registró (anterior a 0.2.6): la comparación no vale; recongelar con
  `--freeze-baseline --force`.
- **Ausencias refutadas informativas**: `HEALTH_ABSENCE_REFUTED_MAX` desaparece. `doctor` muestra
  "Ausencias refutadas 7 días" con marca "–", nunca en ✗: "X% (n=K) · para revisar, no es error". Quedan
  3 alertas no bloqueantes (caché, citas no encontradas, costo mediano).

### Límites
- Igual que 0.2.5: muestra pequeña, refutadas sin verificar a mano, un solo usuario en `/bien`/`/mal`.
- El cerrojo es `flock` local (mismo sistema de archivos); no cubre carpetas de datos en red.

## 0.2.5 — paso 12b (medidor pasivo: medir antes de corregir)

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60). Todo es conteo y
lectura local: ningún cambio toca el mensaje al modelo ni la respuesta mostrada.

### Parte 1 (commit `2554e19`)
- Símbolo → cita más cercana (`citation_check._assign_symbols`): en "`A` (x.go:10) y `B` (y.go:20)" `A`
  no se busca en y.go; los rangos `a-b` usan el final del rango. Caso de calibración "sender.go:68" sin
  marca falsa.
- Datos en disco con 0600/0700 (`metrics.append_private`, `write_private`, también `agent_runs.jsonl`);
  `doctor` avisa "Permisos de datos" (no bloquea).
- Rotación de `output/metrics/runs/<día>.jsonl` a `METRICS_KEEP_DAYS` (90), anunciada una vez por proceso;
  nunca toca `baseline_v3.json`. `stats --purge` (simula; `--yes` borra).
- Contadores nuevos en el registro: `detalle_views`, `branches_off_base`, `budget_gate`, `estimate_shown`,
  `profile`.
- `/bien [nota]` y `/mal [agente] [nota]` escriben `evals/response_feedback.jsonl` (0600; ts, run_id,
  router, plan, veredicto, nota redactada ≤80; nunca pedido, respuesta ni historial). `/status` muestra el
  conteo de la sesión.
- `stats --freeze-baseline [--force]`: congela `output/metrics/baseline_v3.json` con las categorías de
  salud del rango 2026-11-05..2026-11-11 (referencia previa al paso 12, no una meta).

### Parte 2
- **Ausencias, solo conteo** (`core/orchestrator/absence_check.py`): tras MOSTRAR la respuesta, cuenta
  "no existe", "no hay" y `[NO ENCONTRADO` (`absences_said`); del patrón estricto
  "no (existe|hay) (un|una|el|la)? `X`" / "[NO ENCONTRADO: X]" toma X y lo busca con
  `git grep -q -w -F` en el árbol checkouteado de los repos que la misma línea menciona (alias o carpeta;
  si no menciona ninguno, todos los de REPOS). Tope de 1 s y 3 nombres por corrida. Estados: refutada
  (`absences_refuted`), confirmada, no evaluable (`absences_unclear`: sin backticks, fuera del tope, git
  falló). El registro se completa reescribiendo su línea (`metrics.amend_run_record`). Nunca marca la
  respuesta ni avisa al modelo; `stats` y el resumen de corrida (stderr) muestran los tres contadores.
- `minka stats --salud [--semana AAAA-MM-DD] [--crudo]` (`core/health.py`): costo mediano (info_direct,
  llm/1, llm/2+), caché mediana, % citas no encontradas, % símbolo lejano/ausente (informativo),
  % ausencias refutadas (sobre las evaluables), % interrumpidas, % vueltas con tope, /bien sobre
  /bien+/mal (de `response_feedback.jsonl`), % cierres con oferta. Columnas: semana ISO del ancla, las 4
  anteriores y la base v3 si existe. El n SIEMPRE visible; con n < `HEALTH_MIN_N` (20) por categoría:
  "sin datos suficientes (n=K)". `--crudo` muestra la cifra igual con el aviso "muestra pequeña".
- `doctor`: cuatro chequeos no bloqueantes sobre los últimos 7 días: caché mediana < `HEALTH_CACHE_MIN`
  (0.80), citas no encontradas > `HEALTH_CITATIONS_MISSING_MAX` (0.05), ausencias refutadas >
  `HEALTH_ABSENCE_REFUTED_MAX` (0.0), costo mediano +`HEALTH_COST_RISE_PCT` (25 %) contra los 7 días
  anteriores. Con n < `HEALTH_MIN_N` dice "sin datos suficientes" y nunca alerta.
- `stats --purge --que metricas|logs|feedback|todo [--before AAAA-MM-DD] [--yes]`: `--que` obligatorio
  (exit 2 sin él); `--before` aplica a lo elegido (metricas: archivos de días anteriores; logs y feedback:
  líneas con `ts` anterior, el archivo queda); simula por defecto; `baseline_v3.json` nunca entra.
- `docs/ejemplos/com.minka.salud.plist`: plist de launchd de EJEMPLO (no instalado) que corre
  `minka stats --salud --crudo` a las 09:00 y solo imprime.

### Límites
- Muestra pequeña: semana 45 con 125 corridas, 46 con 18, 47 con 2 al cierre de esta versión. Casi todas
  las celdas de `--salud` dicen "sin datos suficientes" hasta acumular 20 por categoría.
- Sobre lo guardado (vistas previas de 500 caracteres) solo 10 de 112 negaciones eran evaluables con el
  patrón estricto; con él 1 queda refutada. Un patrón laxo (backtick en la misma oración) daba 6, pero
  arrastra alias y nombres de archivo como "ausencias". La precisión de las refutadas no está verificada
  a mano.
- `/bien` y `/mal` etiquetan respuestas, pero hay un solo usuario: el cociente mide a una persona.
- La comprobación de ausencias mira solo la rama checkouteada de cada repo (`git grep` sin tree-ish): si
  el repo está en una rama de trabajo, "existe" se refiere a esa rama (ver "Búsqueda sobre").
- Todo probado sin red (repos git temporales, agentes falsos, fechas fijas). El plist no se instaló.

## 0.2.4 — paso 12 (que minka no afirme de más)

Nada mueve la línea base de prompts (`prompt_hash` aabeff39c4ee / a447c50efa60). Nota de historia:
la parte 2 se publicó dentro del commit `0285a45`, titulado como la parte 1.

### Parte 1
- Ids `R-nn` contra el `risk_catalog.md` del proyecto: existentes → `(doc: risk_catalog.md)`;
  inexistentes → `⚠ id inexistente en el catálogo: R-14`. Sin catálogo no se marca nada. Contador
  `risks_unsupported` en el registro, `aggregate` y `minka stats` ("riesgos sin catálogo").
- Duraciones (`300 s`, `5 min`, `30s`, `1h`, `3 días`…) con procedencia en tres niveles: en el repo →
  sin marca (código); solo en `knowledge/extracted|learning` → `(solo knowledge: 300 s →
  archivo:línea)`; en ninguno → `⚠ sin fuente: 1800 s`. Líneas con "reunión" excluidas.
  `Evidence.docs` pasa de texto a lista (archivo, línea, texto) y `load_project_docs` devuelve esa lista.
- Saludo + texto ("hola minka, estoy de vuelta", "buenas, retomemos lo de ayer"): se enruta lo que
  sigue al saludo; sin señal de tarea → `ambiguous` ($0). "hola" sigue en `small_talk`; "hola, ¿dónde…?"
  en `info_direct`. El caso golden `buenas_tardes_equipo` pasa de `no_plan` (planner) a `ambiguous`.
- `/mal`: el uso muestra `[agente_esperado] [nota]` literalmente (Rich los tomaba como markup).
- `ConsistencyMemory` compara solo entre corridas distintas (clave pregunta + `run_id`): los pasos de
  un mismo plan ya no producen "⚠ inconsistente con la corrida anterior".
- Estimado previo por clave (ruta, nº de pasos) (`metrics.route_key`, `route_median_counts(by_steps=True)`):
  un plan de 2 pasos no se estima con la mediana de los de 1; con menos de `ESTIMATE_MIN_RUNS`, `sin estimado`.
- `quality_evals.score` quita las marcas del verificador (`claim_check.strip_marks`) antes de puntuar.

### Parte 2
- Símbolo cerca de la cita (`citation_check`, reutiliza `citations._check_symbols`, `SYMBOL_WINDOW=5`):
  símbolo = identificador en backticks de la misma línea con mayúscula, `_` o `.` (las minúsculas sueltas
  no cuentan). Estados `ok`, `⚠ símbolo a N líneas`, `⚠ símbolo no está en el archivo`. Una línea con
  varios símbolos vale si alguno está cerca. Contadores nuevos `citations_ok`, `citations_symbol_far`,
  `citations_symbol_absent` junto a los antiguos `citations_total`/`citations_missing` (registro,
  `aggregate`, resumen de corrida y `stats`).
- Antigüedad del contexto: `team/session_log.md` y `team/decisions_log.md` entran SOLO como evidencia
  del verificador (índice fecha → archivo), nunca en el prompt ni en `AGENT_KNOWLEDGE`.
  `CONTEXT_STALE_DAYS=30`: fecha o ADR más viejo → `(entrada del <fecha>; verifica en el código)`;
  reciente → `(doc: session_log)`. Las fechas del contexto y la fecha dentro de `ADR-nnn (fecha)` ya
  no salen "⚠ sin respaldo".
- Rama por repo (`core/tools/git/branches.py`, solo lectura: `rev-parse --abbrev-ref HEAD` y
  `rev-list --left-right --count base...HEAD`, base master → main → origin/*): foto al inicio de cada
  corrida y en `/status` ("Ramas"); en el resumen de corrida (stderr) solo si algún repo no está en su
  base. Si la respuesta dice "no existe", "no hay" o `[NO ENCONTRADO` y algún repo no está en su base,
  se añade `_Búsqueda sobre: pos@rama (+N sobre master), hsm@rama (M detrás)_` (solo para mostrar).
  Nunca va al mensaje del modelo.

### Límites
- Mediciones del mes sobre vistas previas de 500 caracteres ya anotadas (`agent_runs.jsonl`), no sobre
  respuestas completas: 26 de 322 citas cambiarían de estado (18 lejano, 8 ausente); 0 marcas nuevas
  de duración y 6 `R-nn` todos existentes. Ids `R-nn` y duraciones sin ejercitar en respuestas completas.
- La foto de ramas cuesta ~430 ms por corrida con 4 repos (git local, medido en una máquina).
- "Citas verificadas" cuenta ahora cosas distintas: las líneas base anteriores (28/0, 49/1, 37/0) solo son
  comparables con el contador antiguo `citations_total`/`citations_missing`, que se conserva.
- Todo probado sin red (repos git temporales, agentes y planner falsos, fechas fijas).

## 0.2.3 — lote 5 (router)

Nada mueve la línea base de prompts (`prompt_hash`).

- `--agent` (ka, bridge) con una consulta de información simple usa el perfil breve (razón
  `override --agent · consulta breve`); `--completo`, `--debug` y "en detalle" lo apagan. El router
  sigue siendo `forced`; flags, claves de `--json-out`, exit codes y `--read-only` no cambian.
- Regla local `inherit_repo` (antes de `ambiguous`): un seguimiento corto cuya única referencia a
  código es un alias de `REPOS` ("¿y en el repo hsm?") tras una consulta útil de architecture con
  citas repite el análisis sobre ese repo sin planner (confianza media, `repo <alias>` en la línea
  de decisión). Sin turno previo pide precisar; tras pr_review/development o sin citas va al planner.
- 7 casos golden nuevos (60 en total) con `repos` por caso en `routing_cases.json`.
- Medido una vez por par (`stats --source lote5_before/after`): seguimiento entre repos $0.284 → $0.078
  (5 → 2 vueltas); `ka` con consulta simple $0.280 → $0.155 (36 → 12 líneas).
- Tope de sesión y ráfaga (`core/orchestrator/budget.py`): `Orchestrator.session_usd` suma el costo
  de cada corrida al cerrarla (planner e interrumpidas incluidos). Antes de lanzar un agente se
  levanta `BudgetGate(kind, usd, n)` si la sesión alcanzó `SESSION_MAX_USD` (5.0) o si hay ráfaga
  (`BURST_N`=3 corridas con agente seguidas a menos de `BURST_GAP_SECONDS`=5 s del fin de la
  anterior). El orquestador no lee stdin: en el REPL con TTY `main.py` pregunta ("sí" sube el tope
  un escalón o reinicia la ráfaga; "no" descarta); sin TTY o `MINKA_SOURCE=bridge`, línea y exit 3.
  Las capas de $0 nunca frenan; `evals quality` y el bridge están exentos. `/status` muestra el $ de
  la sesión. `DAILY_MAX_USD` (20) solo avisa en `stats` y `doctor` (sin `eval_quality`).
- El costo del planner LLM ahora forma parte de `cost_usd` de la corrida (`per_agent` lleva una
  entrada `planner`): las medianas de la ruta `llm` suben respecto al histórico.
- Estimado previo: con router `llm` o plan de 2+ pasos la línea de decisión añade `estimado ~$X
  (mediana de N corridas)` desde `metrics.route_median_counts` (mínimo `ESTIMATE_MIN_RUNS`=5; si no,
  `sin estimado`). Confirmación (`BudgetGate` kind `estimado`) solo si supera `ESTIMATE_CONFIRM_USD`
  (0.50) o rompería el tope; tras el "sí" se relanza reutilizando la decisión, sin segunda llamada
  al planner.
- `/mal [agente_esperado] [nota ≤80]` en el REPL: escribe `projects/<p>/evals/routing_feedback.jsonl`
  (0600, carpeta 0700) con ts, run_id, project, router, reason, confidence, plan, pedido normalizado y
  redactado (≤120 caracteres; si no, sha256), expected y note. Nunca respuestas, tools, historial ni
  reasoning. `minka evals routing --from-feedback` genera `evals/routing_cases.draft.json` sin LLM;
  `routing_evals.info_cases` lee además `projects/<p>/evals/routing_cases.json` si existe. Esos
  archivos contienen texto de pedidos: no versionar.
- Límites: freno, estimado y `/mal` probados solo sin red (agentes, planner, reloj y `Confirm.ask`
  falsos); la pregunta en terminal real y el estimado con medianas reales no se ejecutaron.

## 0.2.2 — lote 6 (operación)

Nada mueve la línea base de prompts (`prompt_hash`).

### 6a — Hermeticidad, `--version`, resultado parcial, CI
- La suite de tests no ve el entorno del dev: `conftest.py` borra `MINKA_*`, `AWS_*` y
  `ANTHROPIC_API_KEY`, apunta `HOME` y `MINKA_HOME` a temporales y los restaura al final.
- `minka --version`: versión, commit y `requested_revision` (de `direct_url.json`); dice si la
  instalación es editable o desde un wheel local.
- Fallos de red, timeout, throttling y credenciales (SDK de anthropic y botocore) en el bucle del
  agente devuelven el texto de las vueltas completadas más `⚠ corrida interrumpida: <tipo>, N vueltas
  completadas`; SSO vencido sugiere `aws sso login --profile <perfil>` sin traceback. El parcial no
  es turno útil, corta el plan, no cuenta como acierto en `evals quality` y se cuenta en `stats`
  (`interrumpidas`, `respuestas vacías`). `TypeError` y Ctrl-C siguen subiendo; sin reintentos extra.
  La CLI sale con 1 y una línea; el REPL sigue vivo.
- `.github/workflows/ci.yml`: pytest con lock (3.12/3.13), ruff, escaneo de secretos con
  `security.scan_text` (permitidos solo en `tests/`), `prompt_hash` del motor contra
  `baseline/prompt_hash_motor.txt`, build + instalación aislada, versión == tag en push de tag,
  resolución sin lock. Sin secrets, `permissions: contents: read`.

### 6b — Release/rollback, `minka trace`, retención, docs de operación
- `scripts/release.sh vX.Y.Z [--dry-run]`: verifica (status limpio, versión, README, tag libre,
  `uv lock --check`, CI por `gh` si existe), construye, crea el tag anotado local, instala desde el
  tag en un `UV_TOOL_DIR` temporal y compara `--version`; solo imprime los comandos de push.
  `scripts/rollback.sh vANTERIOR` reinstala y comprueba `--version` y `doctor` sin tocar `MINKA_HOME`.
  Probados contra un repo git local (`scripts/verify_release_scripts.sh`, `tests/test_release_scripts.py`).
- `minka trace` (apagado por defecto; `TRACE_ENABLED` o `--trace`): un JSONL por corrida en
  `output/trace/<día>/<run_id>.jsonl` (0700/0600) con eventos `route` (reglas locales descartadas),
  `turn`, `tool` (args filtrados, tamaño del resultado, bloqueada) y `end`; nunca texto del modelo
  ni contenido de tools; rotación `TRACE_KEEP_DAYS` (7) anunciada; `trace <run_id>`, `--last`, `--clear`.
- Retención: `agent_runs.jsonl` rota a `AGENT_LOG_KEEP_DAYS` (30) con aviso y copia `.1`, sin tocar
  métricas. `minka doctor` muestra tamaños (`.chromadb`, logs, trace, runs) y avisa sobre
  `DOCTOR_SIZE_WARN_MB` (500).
- `docs/OPERACION.md`: qué se guarda y por cuánto, costo, SSO, `MINKA_HOME`, publicar/revertir, no verificado.

## 0.2.1 — 2026-11-12

Tres lotes sobre la base 0.1.0 (REPL con pegado, inferencia de proyecto, `knowledge init`). Ningún cambio
mueve la línea base de prompts (`prompt_hash`): todo vive en la capa de herramientas, en el mensaje `user`
o fuera del modelo.

### Lote 1 — Seguridad en la capa de herramientas
- Exclusión por tipo de archivo (`EXCLUDE_PATTERNS`, ampliable por proyecto) en lectura, listado, grep,
  indexado, búsqueda semántica y diff; mensaje "excluido por política de seguridad" sin contenido.
- Redacción de secretos de alta confianza antes del modelo y en `agent_runs.jsonl` (claves de acceso,
  llaves privadas, JWT, Bearer, PAN válido por Luhn); hex, KCV y alias no se tocan. `SECRET_REDACTION_ENABLED`.
- `minka knowledge scan` y aviso en `minka doctor`; valores de prueba y marcas `<!-- ejemplo -->` cuentan aparte.
- Métricas sin ruta del home (`cwd` como `~/…`); `reasoning` del planner redactado. Hook de pre-commit
  versionado en `.githooks/` (no activo por defecto). Instalación recomendada desde tag.

### Lote 2 — Voz, decisiones y verificador
- `VOICE` cercana/directa en el mensaje `user` (apertura breve, riesgos 🔴🟠🟡, una recomendación con cita);
  `--completo`, `--debug` y `--plain` la apagan.
- Historial de decisiones (ADR) y alcance del ticket como contexto determinista a $0, con reglas de uso;
  referencias `ADR-nnn` verificadas contra el historial.
- Verificador de afirmaciones: nombres de herramientas excluidos, "inferido sin herramienta", cadenas de
  runtime, inconsistencias entre corridas de la misma pregunta; contadores en `minka stats`.
- Planes de varios pasos: solo se imprime el último paso; `/detalle` muestra la investigación. Perfiles
  exploratorio y decisión; tope de vueltas con respuesta final.

### Lote 3 — Calidad medida
- `minka evals quality`: golden set por proyecto con verificación determinista (existence, location, count,
  absence, consistency con anchor) sin juez LLM; validación a $0 contra el código vivo (`repo_commit`,
  símbolos definidos); tope de gasto proyectado con medianas reales; `--refresh`, `--draft`, `--json-out`.
- Las corridas de evaluación (`MINKA_SOURCE=eval_quality`) no entran en los agregados de `minka stats`.

### Dependencias
- Topes superiores en las dependencias críticas (`anthropic<3`, `boto3<2`, `botocore<2`, `pydantic<3`,
  `typer<1`, `rich<16`, `prompt-toolkit<4`, `chromadb<2`): `uv tool install` desde git no aplica `uv.lock`.
