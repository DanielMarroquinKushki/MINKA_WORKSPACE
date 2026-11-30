# Operación de minka

Guía para quien opera el motor en su máquina: qué deja en disco, qué mirar cuando el costo sube,
qué hacer cuando falla la sesión, cómo diagnosticar `MINKA_HOME`, cómo publicar y revertir una
versión, y qué NO está verificado. Todo lo que dice aquí tiene test o se puede reproducir con los
comandos indicados.

## 1. Qué se guarda en disco, quién lo escribe y por cuánto tiempo

Todo vive bajo `MINKA_HOME` (si no está definida, `~/.minka/`). El paquete nunca escribe fuera de
ahí salvo lo que pida una tool de escritura aprobada por el ApprovalGate (parches en los repos).

| Ruta (bajo `MINKA_HOME`) | Qué contiene | Quién lo escribe | Retención |
|---|---|---|---|
| `config_local.py`, `.env` | backend, perfil AWS, `DEFAULT_PROJECT`, `REPOS_ROOT` | el dev (`minka init` crea plantillas sin sobrescribir) | manual |
| `projects/<p>/` | config, prompts, knowledge, evals del proyecto | el dev; `knowledge init --apply` solo añade | manual |
| `active-context/<p>.md` | contexto vivo (ticket, pendientes) | el dev | manual |
| `projects/<p>/evals/routing_feedback.jsonl`, `routing_cases.draft.json` | `/mal`: run_id, router, plan, pedido normalizado y redactado (≤120 caracteres; si no, solo sha256), agente esperado y nota; nunca respuestas ni historial | `/mal` en el REPL; `evals routing --from-feedback` | manual. Archivos 0600, carpeta 0700. Contienen texto de pedidos: **no versionar** |
| `output/metrics/runs/<día>.jsonl` | una línea por corrida: tokens, costo, router, `prompt_hash`, contadores (incl. `absences_said/refuted/unclear`, completados tras mostrar la respuesta); nunca la tarea ni la respuesta | `Orchestrator._close_run_record`, `metrics.amend_run_record` (bajo `<día>.jsonl.lock`, temporal + `os.replace`) | `METRICS_KEEP_DAYS` (90): archivos de días más viejos se retiran al abrir la primera corrida del proceso, con aviso. 0600/0700. `stats --purge --que metricas` |
| `output/metrics/baseline_v3.json` | categorías de salud del rango 2026-11-05..2026-11-11 (referencia, no meta) | `stats --freeze-baseline` | manual; ni la rotación ni `--purge` lo tocan |
| `projects/<p>/evals/response_feedback.jsonl` | `/bien` y `/mal`: ts, run_id, router, plan, veredicto, nota redactada ≤80; nunca pedido ni respuesta | `/bien`, `/mal` en el REPL | manual (`stats --purge --que feedback`). 0600/0700 |
| `output/logs/agent_runs.jsonl` | una línea por corrida de agente: tarea y 500 caracteres del resultado **redactados**, usage | `BaseAgent._log` | `AGENT_LOG_KEEP_DAYS` (30). Al abrir la primera corrida del proceso se retiran las líneas viejas, se avisa cuántas y queda copia completa en `agent_runs.jsonl.1` |
| `output/trace/<día>/<run_id>.jsonl` | traza por corrida: `route`, `turn`, `tool`, `end`; nunca texto del modelo ni contenido de tools | `core/trace_log.py`, solo con `TRACE_ENABLED` o `--trace` | `TRACE_KEEP_DAYS` (7); la rotación se anuncia con una línea al abrir la corrida; `minka trace --clear` borra todo. Directorios 0700, archivos 0600 |
| `output/state/` | checkpoint de una corrida interrumpida para reanudar | `StateManager` | se borra al completar la corrida |
| `output/knowledge_drafts/`, `output/reports/`, `output/diagrams/` | borradores y salidas pedidas | tools de escritura tras aprobación | manual |
| `.chromadb/` | índice RAG (extra `[rag]`) | `--index-repos` / `--index-knowledge` | manual; se reconstruye con los mismos comandos |

`minka verificar` no escribe bajo `MINKA_HOME`: usa un directorio temporal del sistema (lo borra al terminar, también
ante Ctrl-C) y deja en `.git/` del repo el objeto del `stash create` y el registro del worktree (retirado con
`worktree remove --force` + `prune`). El árbol de trabajo del repo no se toca.

Qué **no** se guarda: el historial de la sesión, la investigación oculta y el contexto vivo viven solo
en memoria. Ningún archivo bajo `output/` contiene secretos sin redactar: todo texto libre pasa por
`security.redact` antes de tocar disco (`agent_runs.jsonl`, `reasoning` del planner, trazas).

`minka doctor` muestra el tamaño de `.chromadb`, `logs`, `trace` y `runs` y avisa (no bloquea) si
alguno supera `DOCTOR_SIZE_WARN_MB` (500).

Borrar a mano: `minka stats --purge --que metricas|logs|feedback|todo [--before AAAA-MM-DD]` solo
cuenta; con `--yes` borra. `--que` es obligatorio; `--before` aplica a lo elegido (métricas por archivo
de día; logs y feedback por línea, según su `ts`). `baseline_v3.json` nunca entra.

## 2. Si el costo se dispara

0. El REPL frena solo (lote 5): al llegar a `SESSION_MAX_USD` (5.0) o ante una ráfaga (`BURST_N`=3
   corridas con agente seguidas a menos de `BURST_GAP_SECONDS`=5 s del fin de la anterior, el caso
   del pegado partido en varias líneas) pregunta antes de lanzar el agente; "sí" sube el tope otro
   escalón o reinicia la ráfaga, "no" descarta el pedido. Sin TTY o con `MINKA_SOURCE=bridge` sale
   con 3 y una línea clara. Con router `llm` o plan de 2+ pasos la línea de decisión trae
   `estimado ~$X (mediana de N corridas)` y pide confirmación si supera `ESTIMATE_CONFIRM_USD`
   (0.50); con menos de `ESTIMATE_MIN_RUNS` corridas de esa ruta dice `sin estimado`. `/status`
   muestra el $ de la sesión; `stats` y `doctor` avisan al alcanzar `DAILY_MAX_USD` (20) sin bloquear.
0b. Marcas del verificador (0.2.4): `⚠ símbolo a N líneas` / `⚠ símbolo no está en el archivo` (la
   cita existe pero el identificador no está cerca), `⚠ id inexistente en el catálogo`, `⚠ sin fuente`
   (duración que no está ni en el repo ni en el knowledge), `(solo knowledge: archivo:línea)`,
   `(entrada del <fecha>; verifica en el código)` (contexto con más de `CONTEXT_STALE_DAYS`=30 días) y
   la línea final `Búsqueda sobre: pos@rama (+N sobre master)…` cuando la respuesta niega algo con
   algún repo fuera de master. En `stats`: `citas no encontradas: m/t · símbolo ok/lejano/ausente` y
   `riesgos sin catálogo`. Las líneas base antiguas de citas (28/0, 49/1, 37/0) solo se comparan con el
   contador antiguo `no encontradas/total`.
0c. Salud por semana (0.2.5): `minka stats --salud [--semana AAAA-MM-DD] [--crudo]` muestra por semana
   ISO (ancla, 4 anteriores y base v3) el costo mediano por ruta, caché mediana, % citas no encontradas,
   % símbolo lejano/ausente, % ausencias refutadas, % interrumpidas, % vueltas con tope, /bien sobre
   /bien+/mal y % cierres con oferta. El n va siempre; bajo `HEALTH_MIN_N` (20) por categoría dice
   "sin datos suficientes" (con `--crudo` muestra la cifra y "muestra pequeña"). Un contador que no
   existe en un registro antiguo es "sin dato", no 0: ese registro no entra en el n de esa categoría. La
   base v3 guarda su `source_filter`; si difiere del de las columnas, `--salud` avisa. `minka doctor`
   aplica los mismos datos de los últimos 7 días con `HEALTH_CACHE_MIN` (0.80),
   `HEALTH_CITATIONS_MISSING_MAX` (0.05) y `HEALTH_COST_RISE_PCT` (0.25 contra los 7 anteriores); nunca
   bloquea ni alerta con poca muestra; el % de ausencias refutadas sale como informativo ("–", para
   revisar, no es error). Las ausencias ("no existe", "no hay", `[NO ENCONTRADO`) se
   cuentan tras mostrar la respuesta y se contrastan con `git grep` en la rama checkouteada de los
   repos que la frase menciona (≤1 s, ≤3 nombres); solo conteo: nada se marca ni se avisa al modelo.
0d. Búsqueda fuera del stack (0.2.7): si `grep_code`/`find_usages` buscan un nombre literal con el glob del
   stack y no hay coincidencias, el resultado de la tool añade `[fuera del stack: N coincidencias]` con lo
   hallado en `EXTRA_SEARCH_GLOBS` (`serverless.yml`, `*.yml`, `*.yaml`, `Makefile`, `*.sh`; añade `"*.json"`
   en `projects/<p>/config.py` si lo necesitas), saltando `EXTRA_SEARCH_SKIP` y `EXCLUDE_PATTERNS`, ≤1 MB por
   archivo, 3 por archivo, 20 en total, 160 caracteres, redactado. `EXTRA_SEARCH_GLOBS = ()` la apaga. La
   nota `Búsqueda sobre` muestra `archivos: *.go, *.yml…` y `no se buscó en YAML/config` cuando la respuesta
   niega un nombre de infraestructura sin haber recorrido YAML. Nada va al modelo ni a la memoria.
0e. Evals quality (0.2.8): `minka evals quality` puntúa la respuesta cruda (`Orchestrator.last_raw_result`,
   antes de las notas `Búsqueda sobre` y `Respuesta acotada`) y `strip_marks` quita además `⚠ no existe`,
   `⚠ línea fuera de rango` y `[fuera del stack: N coincidencias]`. existence toma el Sí/No inicial como
   afirmación; count lee una línea `Total: N` (los casos count del proyecto la piden); consistency compara
   valores solo en citas del anchor. Con `--runs 1` un no evaluable no se tapa: usa `--runs 3` para la
   línea base. Un `caducado` por símbolo retirado del repo se retira o redefine (`--refresh` no aplica).
0f. Privacidad (0.2.9, `docs/SEGURIDAD.md`): `MINKA_PRIVATE=1` deja en disco solo contadores, ids y hashes.
   `minka doctor` avisa de permisos abiertos (también `.chromadb`, `state`, `receipts`, `evals`,
   `knowledge_draft`) y de un `current_run.json` huérfano (> 1 día): `minka doctor --limpiar` lo borra;
   `minka doctor --privado` resume modo, retención y qué de `knowledge/team/` sigue indexado (solo rutas);
   `minka --index-knowledge --sin-team` lo retira (copia previa `.chromadb.pre_<fecha>`). El modelo de
   embeddings no se descarga nunca sin `--permitir-descarga`. Retención: agent_runs 14 d (7 en privado),
   copia `.1` con el mismo corte y 14 d, feedback 90 d, métricas 90 d; todo anunciado al abrir la corrida.
   `scripts/release.sh` falla con el CI en curso (queued/in_progress/pending) salvo `--forzar`.
1. `minka stats --day` (o `--month`). Mira primero **rutas del router**: `info_direct` es una
   llamada directa a architecture (barata); `llm` pasa por el planner y suele encadenar pasos.
   Si la proporción de `llm` subió, revisa qué pedidos lo provocan (`minka trace --last` con la
   traza encendida muestra `route` con las reglas locales descartadas).
2. **`prompt_hash`**: si en el rango aparece más de uno, alguien cambió prompts, tools o `MODELS`;
   las comparaciones de costo entre esas corridas no valen. La huella del motor sin proyecto está
   en `baseline/prompt_hash_motor.txt`.
3. **Caché**: `stats` muestra lectura/escritura de caché. Un prefijo que cambia en cada vuelta
   (knowledge editado a mitad de sesión, contexto vivo enorme) hace que la escritura supere a la
   lectura. Topes: `LIVE_CONTEXT_MAX_TOKENS`, `CONTEXT_NEXT_MAX_CHARS`.
4. **Vueltas por corrida**: `ARCH_MAX_ITERATIONS` (8) y `TOOL_REPEAT_LIMIT` (3). Con `--trace`,
   los eventos `turn` traen tokens y `stop_reason` por vuelta; los `tool`, el tamaño de cada
   resultado. Resultados de tools de miles de líneas son la causa habitual de vueltas caras.
5. `interrumpidas` y `respuestas vacías` en `stats`: corridas que cobraron sin entregar. Si crecen,
   el problema es red o sesión, no el modelo (sección 3).

## 3. Sesión SSO vencida y resultado parcial

- Antes de una tarea, con Bedrock, el orquestador comprueba la sesión; si venció devuelve un
  mensaje con el comando de renovación y no llama al modelo.
- Si la sesión vence **durante** la corrida, o hay un corte de red, timeout o throttling (tras los
  dos reintentos del SDK), el agente devuelve lo que ya tenía más la línea
  `⚠ corrida interrumpida: <red|timeout|throttling|credenciales|servicio>, N vueltas completadas`.
  Con `credenciales` añade `Renueva con aws sso login --profile <perfil>`. Sin traceback.
- Ese resultado **no** entra al historial como turno útil, corta el plan (no se encadenan pasos
  sobre una base rota), no cuenta como acierto en `evals quality` y se cuenta en `stats`. La CLI
  sale con 1; el REPL imprime la línea y sigue. El costo de las vueltas completadas sí se registra.
- `⚠ el modelo no devolvió texto`: respuesta vacía; mismo tratamiento.
- `TypeError` y otros errores de programación, y Ctrl-C, no se capturan: suben con traceback.

```bash
aws sso login --profile <perfil>     # luego repite el pedido
minka doctor                         # "Sesión AWS" muestra los minutos restantes del token
```

## 4. `MINKA_HOME` mal definida

Síntomas: `minka doctor` marca "Directorio de datos" en ✗ aunque configuraste todo; `Proyecto
activo` dice "sin DEFAULT_PROJECT"; `minka stats` responde "Sin corridas registradas" tras usarlo;
aparece una carpeta `~/.minka/` nueva.

```bash
echo "${MINKA_HOME:-<sin definir → ~/.minka>}"
minka doctor                 # la primera línea de "Directorio de datos" dice qué falta y dónde
ls "$MINKA_HOME"             # debe tener config_local.py y projects/
MINKA_HOME=/ruta/correcta minka doctor
```

Causas habituales: la variable está en un shell y no en otro (exportarla en el perfil del shell);
apunta al repo del motor en vez de al directorio de datos; termina en `/dev-agent/` o no según la
instalación. Los tests nunca usan tu `MINKA_HOME`: la suite la redirige a un temporal.

## 5. Publicar y revertir una versión

**Camino corto (0.2.12)**: `scripts/publicar.sh "mensaje" [--release vX.Y.Z] [--dry-run]` hace en orden lo que sigue
abajo a mano: comprueba `main`, repo e índice vacío; agrega solo la lista permitida y se detiene si hay otros archivos;
escanea lo staged con `security.scan_text`; muestra el stat y pide una confirmación (sin TTY o `--dry-run`: no
publica); commit, push, espera al CI (`CI_TIMEOUT_SECONDS`, `CI_POLL_SECONDS`) y, con `--release`, verifica la
versión en pyproject/README/uv.lock, corre `release.sh`, sube el tag, reinstala desde él y corre `minka --version` y
`minka doctor --post-instalacion`. Nunca `--force` ni `--forzar`; si algo falla imprime cómo continuar a mano.
Si quedaron permisos abiertos tras una instalación o copia: `minka doctor --reparar-permisos`.

```bash
# publicar (solo local; el push lo haces tú)
scripts/release.sh v0.3.0            # exige: status limpio, pyproject == 0.3.0, README con @v0.3.0,
                                     # tag libre, uv lock --check, CI verde si hay gh (si no, avisa)
                                     # construye, crea el tag anotado, instala desde el tag en un
                                     # UV_TOOL_DIR temporal y compara `minka --version`
git push origin <rama> && git push origin v0.3.0    # lo imprime el script; nunca lo ejecuta

# revertir
scripts/rollback.sh v0.2.1           # reinstala desde el tag y comprueba --version y doctor;
                                     # no toca MINKA_HOME. MINKA_EXTRAS="[rag]" si usas RAG
scripts/release.sh v0.3.0 --dry-run  # solo verificaciones y build (lo corre el CI)
```

Ambos scripts se prueban con `scripts/verify_release_scripts.sh` contra un repositorio git local
temporal (`file://`), nunca contra `origin`; `tests/test_release_scripts.py` lo ejecuta en la suite.

## 6. Resumen programado (launchd, EJEMPLO no instalado)

`docs/ejemplos/com.minka.salud.plist` ejecuta `minka stats --salud --crudo` a las 09:00 y solo
imprime: sin modelo, sin red y sin escrituras de minka (launchd vuelca stdout/stderr en los archivos
de `StandardOutPath`/`StandardErrorPath`). No se instala con el paquete ni con `minka init`: hay que
copiarlo a `~/Library/LaunchAgents/` y rellenar las tres rutas (`minka`, `MINKA_HOME`, log) antes de
`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.minka.salud.plist`. Probar:
`launchctl kickstart -k gui/$(id -u)/com.minka.salud`; quitar: `launchctl bootout …`. No se ha
ejecutado en ninguna máquina: solo se validó la sintaxis con `plutil -lint`.

## 7. Qué NO está verificado

- El workflow de CI (`.github/workflows/ci.yml`) no se ha ejecutado en GitHub: ni la sintaxis con
  `actionlint` (no instalado) ni la **cuota de GitHub Actions en un repositorio privado**.
- `release.sh` consulta el CI con `gh run list`; sin `gh` o sin sesión solo avisa. No se ha probado
  con un repositorio remoto real (la verificación usa `RELEASE_SKIP_GH=1`).
- `rollback.sh` se probó instalando desde `git+file://`; desde `git+https://` usa el mismo comando
  pero no se ejecutó aquí.
- La traza añade una escritura por evento cuando está encendida; apagada no toca disco (test), pero
  la latencia con traza encendida no se ha medido.
- La retención de `agent_runs.jsonl` reescribe el archivo completo una vez por proceso; con archivos
  de cientos de MB no se ha medido el tiempo.
- `python 3.14` corre la suite localmente; el CI declara 3.12 y 3.13 (las de `requires-python`).
- Freno de gasto, estimado y `/mal` (lote 5): probados con agentes, planner y reloj falsos y con
  `Confirm.ask` simulado. La pregunta en una terminal real, el estimado con medianas reales de
  `output/metrics/runs` y el borrador `--from-feedback` sobre un proyecto real no se ejecutaron.
- El costo del planner entra en `cost_usd` desde el lote 5: las medianas de la ruta `llm` no son
  comparables con las corridas anteriores (mismo `prompt_hash`, distinta contabilidad).
- Las dos mediciones del lote 5 (`ka` breve, `inherit_repo`) son de una muestra por par.
- Paso 12 (0.2.4): símbolo cerca de la cita, ids `R-nn`, duraciones con procedencia y antigüedad del
  contexto probados sin red (repos git temporales, fechas fijas) y medidos sobre vistas previas de 500
  caracteres ya anotadas (26/322 citas cambiarían de estado; 0 marcas nuevas de duración; 6 R-nn
  existentes). No se han ejercitado en respuestas completas. La foto de ramas costó ~430 ms por
  corrida con 4 repos en una máquina; no medida en otras. La parte 2 se publicó dentro del commit
  `0285a45`, titulado como la parte 1.
- Paso 12b-C (0.2.7): cota de 1-3 sobre 91 negaciones medida en previews de 500 caracteres, no en respuestas
  completas; el ejemplo `'*.go'` del schema sigue sesgando al modelo y no se tocó por `prompt_hash`; sin
  ripgrep real en la máquina de desarrollo (tests con rg en skip); `*.json` es opcional; latencia de la pasada
  extra en repos grandes no medida.
- Privacidad 0.2.9: un proceso del mismo usuario lee todo lo 0600 y la memoria del proceso; el pedido se ve en
  la lista de procesos con `minka "…"`; la copia `.1` no recupera lo retirado; `backup_index` copia
  `.chromadb` entero (~120 MB); en privado no hay resume ni `--from-feedback`; `redact` cubre knowledge, contexto
  vivo, decisiones y recuerdos pero no el pedido ni el historial, y es por forma (falsos positivos posibles); núcleo
  Rust de chromadb no verificado.
- 0.2.10: `HEALTH_MIN_RUNS` y la comparación con la semana previa probados con registros sintéticos y fecha fija;
  `remove_orphan_locks` solo sobre `metrics/runs` (los `.lock` de `logs/` y `evals/` se quedan); las formas de
  código de las duraciones son las del stack Go (`time.*`, `ExpiresIn`, `expires_in`, `RefreshExpiresIn`); las
  marcas de símbolo "lejano/ausente" se midieron re-anotando 132 previews de 500 caracteres contra los repos vivos
  (10 marcas; regla propuesta en `CHANGELOG.md`, no aplicada); el set de oro se revalidó con `git grep` y un caso
  quedó `sin revisar` sin corrida con modelo; `checkout@v7` y `setup-uv@v10.4.0` (Node 24) sin ejecutar aún en GitHub.
- 0.2.11: contradicciones entre pasos probadas solo con agentes falsos (ruido real no medido: 10 de 371 corridas con
  plan de 2+ pasos); `/blame` muestra autor y fecha en pantalla (no van al modelo ni a disco); evals `reporte` y su
  comparación antes/después sin corrida con modelo, 5 casos reales `sin revisar`; relleno de `report_agent` no
  confirmado (2 corridas en 14 días); `knowledge init` Node sin probar sobre un repo real; `--with-model` y memoria
  con cuarentena pendientes.
- 0.2.12: `publicar.sh` probado solo contra un repo temporal, un remoto bare y un `gh` falso (lista permitida, clave
  construida en runtime, CI en failure/en curso con tope de 1 s, `--dry-run`, sin TTY, versión que no coincide); la
  release completa (tag, reinstalación desde el tag, `doctor`) no se ejecutó contra el remoto real; `--aprobar`,
  `--retirar`, `--reparar-permisos` y `--post-instalacion` probados con archivos temporales, sin corrida con modelo.
- 0.2.13: reporte vía architecture decidido con 3 casos × 1 corrida (empate en 2, 2 afirmaciones sin respaldo contra 0
  en el tercero); costo del brazo report_agent solo por la medición previa (n=8, $0.56 frente a $0.36); relleno del
  encabezado no confirmado; reversible con `REPORT_VIA_AGENT=True` (también por proyecto); sin corrida con modelo
  tras el cambio.
- 0.2.14: la reinstalación desde el tag y la de comprobación de `release.sh` llevan `[rag]` (descargan chromadb: más
  lentas y con red); `rollback.sh` también por defecto (`MINKA_EXTRAS=""` lo quita). Si una instalación quedó sin el
  extra: `minka doctor` lo marca ✗ bloqueante y `semantic_search` responde "índice no disponible; usa grep_code y
  read_file" hasta reinstalar con `[rag]`. `flush_stdin` de `publicar.sh` probado solo sobre un pipe.
- 0.2.15: `verificar` probado contra módulos Go temporales de un archivo (ok, fallo, stash create con cambios sin
  commitear, módulo fuera del caché sin descarga, Ctrl-C, timeout simulado), no contra repos reales ni con `vendor/`
  real; ignora archivos sin seguimiento y no ejecuta tests; `sandbox-exec` sin red comprobado una vez a mano en una
  máquina (si falta, corre sin sandbox y lo dice). "Declarado sin leer" probado solo con agentes falsos: heurístico,
  sin medición de ruido, sin corpus de bugs sembrados, sin relanzado. Embedder multilingüe y skills pospuestos.
- Evaluador 0.2.8: el efecto de `[fuera del stack: N]` en count está inferido (un entero más si N ≠ la
  respuesta), no medido; el desglose del modelo sigue ocurriendo y sin línea Total deja el caso no
  evaluable; los valores de consistencia se agrupan por línea y se comparan por cita escrita; el set de
  oro se ajustó mirando los fallos de `quality_v4`; sin corrida real con modelo tras el arreglo.
- Paso 12b (0.2.5): medidor pasivo con muestra pequeña (semana 45: 125 corridas; 46: 18; 47: 2). Solo
  10 de 112 negaciones guardadas eran evaluables con el patrón estricto (1 refutada); la precisión de las
  refutadas no se verificó a mano. `/bien` y `/mal` provienen de un solo usuario. La comprobación de
  ausencias mira solo la rama checkouteada. Todo probado sin red (repos git temporales, fechas fijas);
  el plist de launchd no se instaló.
