#!/usr/bin/env bash
# publicar.sh "mensaje" [--release vX.Y.Z] [--dry-run]
#
# Publica lo que hay en el árbol de trabajo en UN commit a main, espera el CI y, con --release, etiqueta,
# sube el tag, reinstala desde él y comprueba `minka --version` y `minka doctor`.
#
#   1. Exige rama main, estar en el repo "motor-nuevo" (PUBLICAR_EXPECTED_DIR) y el índice vacío.
#   2. Agrega SOLO rutas de la lista permitida (src, tests, docs, scripts, .github, baseline, CHANGELOG.md,
#      CLAUDE.md, README.md, pyproject.toml, uv.lock). Cualquier otro archivo modificado o sin seguimiento
#      detiene el script y se lista.
#   3. Escanea lo staged con security.scan_text: un hallazgo de alta confianza detiene, salvo en los tests
#      con fixtures falsas de ALLOW_TESTS (misma lista que .github/workflows/ci.yml).
#   4. Muestra `git diff --cached --stat` y los archivos y pide UNA confirmación [s/N]. Sin TTY o con
#      --dry-run no publica y deja el índice como estaba.
#   5. Commit, push (nunca --force) y espera al CI con scripts/ci_status.sh hasta CI_TIMEOUT_SECONDS
#      (900) consultando cada CI_POLL_SECONDS (20); failure detiene.
#   6. --release vX.Y.Z: pyproject, README y uv.lock deben declarar la versión; corre release.sh (sin
#      --forzar), sube el tag, reinstala con `uv tool install` (extra [rag]) desde el tag y corre `minka --version` y
#      `minka doctor`. Tabla resumen al final.
#
# Si algo falla imprime cómo continuar a mano. Variables solo para tests: PUBLICAR_PYTHON (intérprete con
# minka importable; default `uv run python`), PUBLICAR_SIN_TTY_OK=1 (salta la confirmación).
set -euo pipefail

ALLOWED=(src tests docs scripts .github baseline CHANGELOG.md CLAUDE.md README.md pyproject.toml uv.lock)
EXPECTED_DIR="${PUBLICAR_EXPECTED_DIR:-motor-nuevo}"
REMOTE="${PUBLICAR_REMOTE:-origin}"
PY="${PUBLICAR_PYTHON:-uv run python}"
CI_TIMEOUT="${CI_TIMEOUT_SECONDS:-900}"
CI_POLL="${CI_POLL_SECONDS:-20}"
DIST_NAME="minka-workspace"

ok() { echo "✓ $*"; }
warn() { echo "⚠ $*" >&2; }
die() { echo "✗ $*" >&2; exit 1; }
HINT=""
die_hint() {  # mensaje, cómo continuar a mano
  echo "✗ $1" >&2
  echo "" >&2
  echo "Cómo continuar a mano:" >&2
  printf '%s\n' "$2" >&2
  exit 1
}
unstage() { git reset -q -- . 2>/dev/null || true; }
# Lo tecleado mientras corre el escaneo o la espera del CI queda en el búfer de la terminal y, si nadie lo
# lee, llega al shell al salir (p.ej. un ":wq" suelto). `read` consume UNA línea: antes de preguntar y antes
# de terminar se vacía lo pendiente. Sin `read -t 0` (no funciona en el bash 3.2 de macOS): se lee con
# tope de 1 s hasta que no quede nada, así que cuesta como mucho 1 s cuando el búfer está vacío.
flush_stdin() {
  [[ -t 0 ]] || return 0
  local _junk
  while IFS= read -r -t 1 -n 4096 _junk; do :; done
}

MSG=""; TAG=""; DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --release) shift; TAG="${1:-}"; [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "uso: --release vX.Y.Z" ;;
    --*) die "opción desconocida: $1 (uso: scripts/publicar.sh \"mensaje\" [--release vX.Y.Z] [--dry-run])" ;;
    *) [[ -z "$MSG" ]] && MSG="$1" || die "solo un mensaje de commit" ;;
  esac
  shift
done
[[ -n "$MSG" ]] || die "uso: scripts/publicar.sh \"mensaje\" [--release vX.Y.Z] [--dry-run]"

# 1. repo, rama e índice
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "no es un repositorio git"
[[ "$(basename "$ROOT")" == "$EXPECTED_DIR" ]] || die "estás en $(basename "$ROOT"), no en $EXPECTED_DIR"
cd "$ROOT"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[[ "$BRANCH" == "main" ]] || die "rama actual $BRANCH: publicar.sh solo publica desde main"
[[ -z "$(git diff --cached --name-only)" ]] || die "ya hay cambios en el índice: commitea o quítalos (git reset) antes"
ok "repo $EXPECTED_DIR, rama main, índice vacío"

# 2. lista permitida
ADD=(); OTHER=()
while IFS= read -r line; do
  [[ -n "$line" ]] || continue
  path="${line:3}"
  path="${path##* -> }"
  top="${path%%/*}"
  allowed=0
  for a in "${ALLOWED[@]}"; do [[ "$top" == "$a" ]] && allowed=1 && break; done
  if [[ $allowed -eq 1 ]]; then ADD+=("$path"); else OTHER+=("$path"); fi
done < <(git status --porcelain --untracked-files=all)
if [[ ${#OTHER[@]} -gt 0 ]]; then
  echo "Archivos fuera de la lista permitida (${ALLOWED[*]}):" >&2
  printf '  %s\n' "${OTHER[@]}" >&2
  die "no se publica nada: muévelos, bórralos o añádelos a .gitignore y vuelve a correr"
fi
if [[ ${#ADD[@]} -eq 0 ]]; then warn "nada que publicar (árbol limpio)"; exit 0; fi
git add -A -- "${ADD[@]}"
STAGED_LIST="$(git diff --cached --name-only)"
if [[ -z "$STAGED_LIST" ]]; then warn "nada que publicar tras agregar"; exit 0; fi
ok "${#ADD[@]} ruta(s) agregadas, todas dentro de la lista permitida"

# 3. escaneo de lo staged
SCAN_LIST="$(mktemp)"; printf '%s\n' "$STAGED_LIST" > "$SCAN_LIST"
set +e
SCAN_OUT="$(MINKA_HOME="$(mktemp -d)" SCAN_LIST="$SCAN_LIST" $PY - <<'PY'
import os, subprocess, sys
from pathlib import Path
from minka.core.security import scan_text

ALLOW_TESTS = {
    "tests/test_backend.py", "tests/test_hidden_investigation.py", "tests/test_lote6b_trace_retencion.py",
    "tests/test_lote3_verificador.py", "tests/test_knowledge_init.py", "tests/test_repl_input.py",
    "tests/test_risk_patterns.py", "tests/test_security.py",
}
bad = []
for path in Path(os.environ["SCAN_LIST"]).read_text().split("\n"):
    path = path.strip()
    if not path:
        continue
    proc = subprocess.run(["git", "show", f":{path}"], capture_output=True)
    if proc.returncode != 0:
        continue  # borrado
    try:
        text = proc.stdout.decode("utf-8")
    except UnicodeDecodeError:
        continue
    for hit in scan_text(text, path):
        if hit["level"] == "fallo" and path not in ALLOW_TESTS:
            bad.append(f"{hit['path']}:{hit['line']} ({hit['kind']})")
for b in bad:
    print(b)
sys.exit(1 if bad else 0)
PY
)"
SCAN_CODE=$?
set -e
rm -f "$SCAN_LIST"
if [[ $SCAN_CODE -ne 0 ]]; then
  unstage
  echo "Secretos de alta confianza en lo staged (ruta:línea, nunca el valor):" >&2
  printf '  %s\n' "$SCAN_OUT" >&2
  die "no se publica: quita el valor del archivo (o, si es una fixture falsa de tests/, añádela a ALLOW_TESTS en ci.yml y en este script)"
fi
ok "escaneo de secretos: sin hallazgos de alta confianza"

# 4. mostrar y confirmar
echo ""
git diff --cached --stat
echo ""
echo "Archivos:"; printf '  %s\n' $STAGED_LIST
echo ""
if [[ $DRY_RUN -eq 1 ]]; then
  unstage; echo "dry-run: nada publicado; el índice queda como estaba."; exit 0
fi
if [[ "${PUBLICAR_SIN_TTY_OK:-}" == "1" ]]; then
  warn "PUBLICAR_SIN_TTY_OK=1: confirmación saltada (solo tests)"
elif [[ ! -t 0 ]]; then
  unstage; echo "sin TTY: no se publica (corre publicar.sh en una terminal). El índice queda como estaba."; exit 0
else
  flush_stdin
  read -r -p "¿Publicar \"$MSG\" en main${TAG:+ y liberar $TAG}? [s/N] " answer
  [[ "$answer" =~ ^[sS]$ ]] || { unstage; echo "cancelado; el índice queda como estaba."; exit 0; }
fi

# 5. commit, push, CI
git commit -q -m "$MSG"
SHA="$(git rev-parse HEAD)"; SHORT="${SHA:0:12}"
ok "commit $SHORT"
git push "$REMOTE" "$BRANCH" >/dev/null 2>&1 || die_hint "git push falló" "  git push $REMOTE $BRANCH   # y revisa el remoto; el commit $SHORT ya está hecho en local"
ok "push a $REMOTE/$BRANCH"
MANUAL_CI="  bash scripts/ci_status.sh $SHA   # repite hasta exit 0; luego: scripts/release.sh ${TAG:-vX.Y.Z} && git push $REMOTE ${TAG:-vX.Y.Z}"
deadline=$(( $(date +%s) + CI_TIMEOUT ))
CI_MSG=""
while :; do
  set +e; CI_MSG="$(bash scripts/ci_status.sh "$SHA")"; CI_CODE=$?; set -e
  case "$CI_CODE" in
    0) ok "$CI_MSG"; break ;;
    1) die_hint "$CI_MSG" "  Arregla el fallo, vuelve a correr publicar.sh con el arreglo.
$MANUAL_CI" ;;
    4) die_hint "$CI_MSG" "  Instala gh o inicia sesión (gh auth login) y:
$MANUAL_CI" ;;
    *) ;;  # 2 (aún sin corridas) y 3 (en curso): se espera
  esac
  if (( $(date +%s) >= deadline )); then
    die_hint "CI sin concluir tras ${CI_TIMEOUT}s: $CI_MSG" "$MANUAL_CI"
  fi
  sleep "$CI_POLL"
done

# 6. release
VERSION_LINE="(sin release)"; DOCTOR_LINE="(sin release)"; INSTALL_LINE="(sin release)"; TAG_LINE="(sin release)"
if [[ -n "$TAG" ]]; then
  VERSION="${TAG#v}"
  PY_VERSION="$(sed -n 's/^version = "\([^"]*\)"/\1/p' pyproject.toml | head -1)"
  LOCK_VERSION="$(awk '/^name = "'"$DIST_NAME"'"$/{getline; sub(/^version = "/, ""); sub(/"$/, ""); print; exit}' uv.lock)"
  MANUAL_REL="  Corrige la versión y luego: scripts/release.sh $TAG && git push $REMOTE $TAG"
  [[ "$PY_VERSION" == "$VERSION" ]] || die_hint "pyproject.toml declara $PY_VERSION y se pide $VERSION" "$MANUAL_REL"
  grep -q "@${TAG}['\"]" README.md || die_hint "README.md no referencia @${TAG}" "$MANUAL_REL"
  [[ "$LOCK_VERSION" == "$VERSION" ]] || die_hint "uv.lock declara ${LOCK_VERSION:-?} y se pide $VERSION (uv lock)" "$MANUAL_REL"
  ok "pyproject, README y uv.lock en $VERSION"
  bash scripts/release.sh "$TAG" || die_hint "release.sh falló (el commit ya está en $REMOTE/$BRANCH)" "  scripts/release.sh $TAG && git push $REMOTE $TAG"
  git push "$REMOTE" "$TAG" >/dev/null 2>&1 || die_hint "no se pudo subir el tag $TAG" "  git push $REMOTE $TAG"
  TAG_LINE="$TAG subido a $REMOTE"
  URL="$(git remote get-url "$REMOTE")"
  if uv tool install --no-progress --force "${DIST_NAME}[rag] @ git+${URL}@${TAG}" >/dev/null 2>&1; then
    INSTALL_LINE="uv tool install [rag] desde ${TAG}"
  else
    die_hint "uv tool install desde el tag falló (tag ya publicado)" "  uv tool install --force '${DIST_NAME}[rag] @ git+${URL}@${TAG}'"
  fi
  MINKA_BIN="${UV_TOOL_BIN_DIR:+$UV_TOOL_BIN_DIR/}minka"
  command -v "$MINKA_BIN" >/dev/null 2>&1 || MINKA_BIN="$(command -v minka || true)"
  [[ -n "$MINKA_BIN" ]] || die_hint "minka no está en PATH tras instalar" "  uv tool update-shell; minka --version; minka doctor"
  VERSION_LINE="$("$MINKA_BIN" --version 2>&1 | tr '\n' ' ')"
  set +e; "$MINKA_BIN" doctor >/dev/null 2>&1; DOCTOR_CODE=$?; set -e
  DOCTOR_LINE=$([[ $DOCTOR_CODE -eq 0 ]] && echo "sin bloqueantes" || echo "exit $DOCTOR_CODE: revisa \`minka doctor\`")
fi

flush_stdin
echo ""
printf '%-14s %s\n' "rama" "$BRANCH" "commit" "$SHORT" "CI" "$CI_MSG" "tag" "$TAG_LINE" \
  "instalación" "$INSTALL_LINE" "--version" "$VERSION_LINE" "doctor" "$DOCTOR_LINE"
