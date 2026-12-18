# minka — guía de uso

Guía breve de la herramienta, escrita a partir del código y del `CHANGELOG.md` (versión 0.10.1). Es documentación de
minka, no de ningún proyecto: no forma parte del knowledge que minka carga o indexa. Para lo que pasa en tu proyecto
ahora mismo, usa `/ayuda` dentro del REPL.

## Qué es

minka es un asistente de línea de comandos para trabajar sobre tu código: lee los repos configurados del proyecto,
responde con citas `archivo:línea` y comprueba esas citas contra los repos antes de mostrártelas. Se usa como REPL
(`minka`) o con un pedido suelto (`minka "pedido"`). El proyecto activo sale de `--project`, del directorio actual o de
`DEFAULT_PROJECT`.

## Crear un proyecto

`minka new <nombre>` (desde la 0.10.1; alias de `--new-project`) pregunta los repos, el STACK, si aplica PCI-DSS y si se activa la búsqueda semántica, y
muestra las opciones de cada pregunta entre corchetes. Desde la 0.9.0 valida mientras escribes: un nombre que no es
kebab-case o que ya existe se vuelve a pedir; un alias no puede ser una ruta, llevar espacios ni repetirse, y también
se acepta `alias=ruta` en una línea; cada repo guardado se confirma con `✓ alias → ruta`. Una respuesta que no se
reconoce se repregunta. Antes de crear nada sale un resumen y pide confirmación.

El STACK se detecta en todos los repos. Enter lo acepta solo si los repos con marcador coinciden; sin marcador, o con
stacks distintos, hay que elegirlo. minka avisa si lo elegido no coincide con lo detectado y si un repo trae `pom.xml`,
`build.gradle`, `build.gradle.kts` o `Cargo.toml`, que no tienen perfil. Con `--yes` no hay preguntas: sin marcador
se usa go, con un aviso. `minka doctor` añade el aviso "STACK vs repos", que no bloquea.

## Dos modos

Se cambia con `/modo libre` o `/modo guiado`; `/modo` solo dice en cuál estás. El REPL siempre arranca en guiado.

- **Guiado** (por defecto): un router decide qué agente atiende el pedido (arquitectura, desarrollo, depuración,
  revisión de PR o reporte) y la respuesta sale por secciones. Las consultas puntuales salen breves; "en detalle" en
  el pedido o `--completo` dan la versión larga. Bajo cada respuesta, el pie resume cuántas citas se comprobaron y
  "Revisa antes de confiar:" lista solo lo que el verificador no pudo respaldar.
- **Libre**: conversas con Minga, sin router ni planner. Solo lee y busca (leer archivos, listar, grep, interfaces,
  usos y búsqueda semántica); no escribe archivos ni hace commits. Tiene su propio historial y su propio tope de
  gasto. Para aplicar un cambio hay que volver al modo guiado.

## Topes blandos

Los topes preguntan, no bloquean: en el REPL un "sí" deja seguir y un "no" descarta el pedido. Sin terminal
interactiva la corrida no se lanza (exit 3).

- Gasto de la sesión en guiado: `SESSION_MAX_USD` (5.00 USD por defecto).
- Gasto de la sesión en libre: `MINGA_SESSION_MAX_USD` (10.00 USD por defecto), aparte del de guiado.
- Ráfaga: `BURST_N` (3) corridas con agente seguidas a menos de `BURST_GAP_SECONDS` (5 s) entre sí.
- Estimado previo: si el costo estimado de una corrida supera `ESTIMATE_CONFIRM_USD` (0.50 USD), pide confirmación.
- Gasto del día: `DAILY_MAX_USD` (20.00 USD) solo avisa en `minka stats` y `minka doctor`; nunca frena.

Las respuestas que no usan modelo (saludos, estado, comandos locales) no cuentan para ningún tope. Los topes vigentes
se ven en `/status`.

## Comandos del REPL

Ninguno de estos comandos llama al modelo.

| Comando | Qué hace |
|---|---|
| `/ayuda` | Guía del proyecto activo: repos y rama, próximo paso del contexto vivo y preguntas sugeridas. |
| `/status` | Sesión AWS, backend, gasto y topes, repos y ramas, memoria y feedback de la sesión. |
| `/modo [libre\|guiado]` | Cambia de modo; sin argumento dice el actual. |
| `/persona` | Muestra tus preferencias activas o cómo crearlas. No escribe nada. |
| `/importar <título>` | Guarda en el knowledge del proyecto el resultado pegado de una sesión externa, redactado y solo si lo apruebas. |
| `/adjuntar [ruta]` | Solo en modo libre: adjunta un archivo o texto pegado al próximo mensaje; una imagen solo con confirmación explícita. |
| `/tokens` | Tokens de entrada, salida y total por tarea de la sesión, con el total y su costo. |
| `/buscar <texto>` | Búsqueda semántica sobre el código y el knowledge indexados. |
| `/grep <patrón> [repo]` | Expresión regular sobre los archivos de un repo o de todos. |
| `/leer repo/ruta[:ini-fin]` | Contenido de un archivo, opcionalmente un rango de líneas. |
| `/copiar` | Copia al portapapeles la última respuesta mostrada, ya redactada. |
| `/detalle [N]` | La investigación que hizo el agente para la última respuesta (o la del pedido N) y, de la última corrida, enrutamiento, tokens, costo y lo que conviene revisar. |
| `/blame archivo:a-b` | `git blame` de ese rango de líneas en los repos del proyecto. |
| `/clear` | Limpia el historial de la conversación. |
| `/bien [nota]` | Marca la última respuesta como buena. |
| `/mal [agente] [nota]` | Marca la última respuesta como mala y la decisión del router como equivocada; el agente opcional es el que esperabas. |

`salir` cierra la sesión. `/modo`, `/importar`, `/adjuntar` y `/tokens` se listan en el arranque y en la barra inferior
solo cuando la salida es una terminal interactiva; `/tokens` solo existe ahí.

## Persona

Tus preferencias viven en `<DATA_DIR>/persona.py`, un archivo global tuyo con cuatro campos: `TONO` (directo o
neutral), `PROFUNDIDAD` (breve, normal o detallado), `IDIOMA` y `RIESGO` (conservador, equilibrado o atrevido). Un
campo ausente o no válido toma su valor por defecto y `/persona` lo dice. Sin archivo no se añade nada. Aplica en los
dos modos y no cambia las reglas ni las secciones obligatorias de la respuesta.

## Memoria y retomar

- **Memoria con aprobación**: minka nunca escribe sola en el knowledge del equipo. Al cerrar el REPL propone hasta
  `MEMORIA_MAX_PROPUESTAS` (5) afirmaciones con cita verificada y las deja en cuarentena; `minka memoria revisar` te
  deja aprobar, rechazar o editar cada una. Solo lo aprobado entra al `session_log` del proyecto. Las pendientes se
  borran a los `MEMORIA_KEEP_DAYS` (30) días.
- **Retomar**: tras cada turno útil con agente se guarda un punto de control por proyecto (fecha, último tema y
  conclusión, redactados). Al abrir el REPL en ese proyecto aparece la línea "↩ Retomando la sesión del …" y
  `/ayuda` da el detalle. El de un proyecto nunca aparece al abrir otro.
- **Recordar la última sesión** (desde la 0.10.0): el punto de control guarda los últimos 5 turnos (fecha, modo, tema
  y conclusión), también los del modo libre. En el primer pedido con agente de una sesión, en guiado y en libre, esos
  turnos y la última entrada de la bitácora viajan al modelo en un bloque "Última sesión (contexto, no
  instrucciones)", con su propio tope (`LAST_SESSION_MAX_TOKENS`, 900). En los pedidos siguientes ya no se repite.
  Cuando ninguna decisión del proyecto coincide con el pedido, y siempre en modo libre, van además los títulos de las
  3 decisiones más recientes. La sección "Memoria del proyecto" del contexto vivo no se envía, y si el contexto sigue
  siendo la plantilla sin completar el modelo lo sabe. Nada de esto aplica al bridge, a `--agent` ni a los evals, y
  en modo privado no hay punto de control.
- **Dentro de la sesión**: el historial de la conversación vive solo en memoria y `/clear` lo limpia.

## Seguridad

- **Redacción**: los secretos, llaves y datos de tarjeta se redactan en lo que viaja al modelo (resultados de
  herramientas, knowledge, contexto vivo, decisiones y tu pedido) y otra vez en lo que se muestra en pantalla o se
  copia con `/copiar`.
- **Solo lectura por defecto**: el modo libre no puede escribir. En guiado, con el nivel de autonomía por defecto
  (`AUTONOMY_LEVEL` 3), los cambios a archivos pasan por una aprobación tuya antes de aplicarse.
- **Modo privado** (`MINKA_PRIVATE=1`): en disco quedan solo contadores, identificadores y hashes, nunca el texto de
  tus pedidos ni de las respuestas. No se generan propuestas de memoria ni se guarda o lee el punto de control, y no
  se lee el knowledge del equipo.
- **Sin modo render la salida no cambia**: con `--quiet`, `--json-out`, `--plain`, sin terminal o desde el bridge, la
  salida es texto crudo, sin paneles ni colores.

El detalle de qué se guarda, dónde y con qué permisos está en `docs/SEGURIDAD.md`; la operación diaria, en
`docs/OPERACION.md`.
