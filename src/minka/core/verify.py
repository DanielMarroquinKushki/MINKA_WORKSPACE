"""verify — `minka verificar [repo]`: `go build ./...` y `go vet ./...` sobre una FOTO del repo.

Qué hace, por repo de REPOS:
1. Foto: `git stash create` (commit con los cambios de archivos rastreados, sin tocar el árbol ni los
   refs); si está vacío, HEAD. `git worktree add --detach <tmp> <commit>`. Los archivos sin seguimiento
   NO entran en la foto: se avisa cuántos hay.
2. Entorno mínimo: PATH, GOCACHE y GOMODCACHE existentes (`go env`), HOME temporal, sin AWS_* ni tokens,
   CGO_ENABLED=0, GOTOOLCHAIN=local. Con `vendor/`: GOFLAGS=-mod=vendor; sin él: GOPROXY=off y antes de
   compilar se listan los módulos de go.mod que no están en GOMODCACHE (lo que pediría red). Nunca se
   descarga nada. En macOS, si existe `sandbox-exec`, los comandos corren con `(deny network*)`.
3. Solo build y vet (nunca `go test` ni `go generate`), tope TIMEOUT_SECONDS por repo (compartido).
4. Salida: ok / fallo / omitido / "error de verificar" (fallo de la propia invocación, no del repo) por
   repo y las primeras MAX_ERROR_LINES líneas de error pasadas por
   `security.redact`. Limpieza en `finally` (también ante Ctrl-C): `git worktree remove --force` y borrado
   del temporal. El árbol de trabajo del repo real no se modifica.

Nada de esto toca prompts, schemas ni MODELS: prompt_hash intacto. No llama al modelo.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from minka.core import security

TIMEOUT_SECONDS = 300
MAX_ERROR_LINES = 20
GIT_TIMEOUT = 60

STATUS_OK = "ok"
STATUS_FAIL = "fallo"
STATUS_SKIPPED = "omitido"
STATUS_TOOL = "error de verificar"  # fallo de la propia herramienta (flags, invocación), no del repo
# Salidas de `go` que delatan un error de invocación de verificar, no un problema del código del repo.
TOOL_ERROR_PATTERNS = (
    "no main packages to build",
    "must be a directory when compiling multiple packages",
    "flag provided but not defined",
    "unknown subcommand",
    "invalid value for flag",
)

NO_GO = "go no está en el PATH"
PASSTHROUGH_VARS = ("PATH", "TMPDIR")  # lo único del shell que entra al entorno de go
SANDBOX_PROFILE = "(version 1)(allow default)(deny network*)"

_REQUIRE_LINE_RE = re.compile(r"^\s*([A-Za-z0-9._~/-]+)\s+(v[0-9][^\s]*)")


@dataclass
class RepoResult:
    alias: str
    status: str
    detail: str = ""  # fase que falló ("go build", "go vet", "timeout"), motivo del omitido o "configuración de verificar (...)"
    errors: list[str] = field(default_factory=list)  # ≤ MAX_ERROR_LINES, redactadas
    snapshot: str = ""  # "stash" (cambios rastreados sin commitear) | "HEAD"
    untracked: int = 0  # archivos sin seguimiento que NO entran en la foto
    missing_modules: list[str] = field(default_factory=list)  # go.mod sin vendor: requires fuera del caché
    vendor: bool = False
    sandboxed: bool = False
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK


# -- entorno ---------------------------------------------------------------------------------------


def go_binary() -> str | None:
    return shutil.which("go")


def go_env(go: str) -> dict[str, str]:
    """GOCACHE y GOMODCACHE del `go` del PATH, con el entorno actual (los existentes, no uno nuevo)."""
    out = subprocess.run([go, "env", "GOCACHE", "GOMODCACHE"], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    lines = out.stdout.splitlines()
    if out.returncode != 0 or len(lines) < 2:
        raise RuntimeError(f"go env falló: {(out.stderr or out.stdout).strip()[:200]}")
    return {"GOCACHE": lines[0].strip(), "GOMODCACHE": lines[1].strip()}


def build_env(genv: dict[str, str], home: Path, vendor: bool) -> dict[str, str]:
    """Entorno mínimo: nada del shell salvo PATH (y TMPDIR si existe). Sin AWS_*, sin tokens."""
    env = {key: os.environ[key] for key in PASSTHROUGH_VARS if os.environ.get(key)}
    env.update({
        "HOME": str(home),
        "GOCACHE": genv["GOCACHE"],
        "GOMODCACHE": genv["GOMODCACHE"],
        "CGO_ENABLED": "0",
        "GOTOOLCHAIN": "local",
    })
    if vendor:
        env["GOFLAGS"] = "-mod=vendor"
    else:
        env["GOPROXY"] = "off"
    return env


def sandbox_prefix() -> list[str]:
    """`sandbox-exec` sin red (solo macOS y si está instalado); vacío en otro caso."""
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-p", SANDBOX_PROFILE]
    return []


# -- go.mod vs GOMODCACHE ---------------------------------------------------------------------------


def _escape_module(path: str) -> str:
    """Codificación de GOMODCACHE: cada mayúscula pasa a `!minúscula`."""
    return re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), path)


def required_modules(gomod: Path) -> list[tuple[str, str]]:
    """Pares (módulo, versión) de las líneas `require` (sueltas y en bloque; `// indirect` incluidas)."""
    out: list[tuple[str, str]] = []
    in_block = False
    try:
        text = gomod.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if in_block:
            if line == ")":
                in_block = False
                continue
            m = _REQUIRE_LINE_RE.match(line)
            if m:
                out.append((m.group(1), m.group(2)))
            continue
        if line == "require (":
            in_block = True
        elif line.startswith("require "):
            m = _REQUIRE_LINE_RE.match(line[len("require "):])
            if m:
                out.append((m.group(1), m.group(2)))
    return out


def missing_modules(gomod: Path, modcache: str | Path) -> list[str]:
    """Requires de go.mod sin copia en GOMODCACHE (ni extraído ni `.zip` descargado). No descarga nada."""
    cache = Path(modcache)
    missing: list[str] = []
    for module, version in required_modules(gomod):
        esc = _escape_module(module)
        extracted = cache / f"{esc}@{version}"
        zipped = cache / "cache" / "download" / esc / "@v" / f"{version}.zip"
        if not extracted.is_dir() and not zipped.is_file():
            missing.append(f"{module}@{version}")
    return missing


# -- git -------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)


def snapshot(root: Path) -> tuple[str, str, int]:
    """(commit, tipo, sin_seguimiento). `stash create` no modifica el árbol ni los refs; vacío → HEAD."""
    created = _git(root, "stash", "create")
    commit = created.stdout.strip()
    kind = "stash"
    if created.returncode != 0 or not commit:
        head = _git(root, "rev-parse", "--verify", "HEAD")
        if head.returncode != 0:
            raise RuntimeError("el repo no tiene commits")
        commit, kind = head.stdout.strip(), "HEAD"
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    untracked = sum(1 for line in status.stdout.splitlines() if line.startswith("??"))
    return commit, kind, untracked


def _remove_worktree(root: Path, worktree: Path) -> None:
    try:
        _git(root, "worktree", "remove", "--force", str(worktree))
        _git(root, "worktree", "prune")
    except Exception:  # noqa: BLE001 — la limpieza es best-effort; el temporal se borra igual
        pass


# -- ejecución -------------------------------------------------------------------------------------


def _run(cmd: list[str], cwd: Path, env: dict[str, str], timeout: float) -> tuple[int | None, str]:
    """(returncode, salida combinada). returncode None = tope de tiempo."""
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=max(1, timeout))
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout or ""
        return None, partial.decode(errors="ignore") if isinstance(partial, bytes) else partial
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def is_tool_error(output: str) -> bool:
    """True si la salida de `go` corresponde a un error de la propia invocación (TOOL_ERROR_PATTERNS)."""
    low = (output or "").lower()
    return any(p in low for p in TOOL_ERROR_PATTERNS)


def _error_lines(output: str, worktree: Path, alias: str) -> list[str]:
    """Primeras MAX_ERROR_LINES líneas no vacías, con la ruta del worktree sustituida por el alias y
    pasadas por security.redact."""
    lines = [ln.replace(str(worktree), alias) for ln in output.splitlines() if ln.strip()]
    text, _ = security.redact("\n".join(lines[:MAX_ERROR_LINES]))
    return text.splitlines()


def verify_repo(
    alias: str,
    root: Path,
    go: str | None = None,
    genv: dict[str, str] | None = None,
    timeout: float = TIMEOUT_SECONDS,
    sandbox: list[str] | None = None,
) -> RepoResult:
    """Un repo: foto → worktree temporal → go build → go vet. Siempre limpia."""
    started = monotonic()
    result = RepoResult(alias=alias, status=STATUS_SKIPPED)
    root = Path(root)
    if go is None:
        result.detail = NO_GO
        return result
    if not root.is_dir():
        result.detail = "la ruta no existe"
        return result
    if not (root / "go.mod").is_file():
        result.detail = "sin go.mod"
        return result
    if _git(root, "rev-parse", "--git-dir").returncode != 0:
        result.detail = "no es un repositorio git"
        return result
    try:
        genv = genv or go_env(go)
    except Exception as exc:  # noqa: BLE001
        result.detail = str(exc)[:200]
        return result
    prefix = sandbox_prefix() if sandbox is None else sandbox
    result.sandboxed = bool(prefix)

    tmp = Path(tempfile.mkdtemp(prefix="minka-verificar-"))
    worktree = tmp / "src"
    home = tmp / "home"
    worktree_added = False
    try:
        try:
            commit, result.snapshot, result.untracked = snapshot(root)
        except (RuntimeError, subprocess.SubprocessError) as exc:
            result.detail = str(exc)[:200]
            return result
        added = _git(root, "worktree", "add", "--detach", str(worktree), commit)
        if added.returncode != 0:
            result.status = STATUS_FAIL
            result.detail = "git worktree add"
            result.errors = _error_lines(added.stderr or added.stdout, worktree, alias)
            return result
        worktree_added = True
        home.mkdir()
        result.vendor = (worktree / "vendor").is_dir()
        if not result.vendor:
            result.missing_modules = missing_modules(worktree / "go.mod", genv["GOMODCACHE"])
        env = build_env(genv, home, result.vendor)
        deadline = monotonic() + timeout
        # `go build ./...` sin -o: con varios paquetes (o uno que no es main) descarta el resultado y solo
        # comprueba que compila; con `-o <dir>/` Go exige paquetes main y una librería fallaba con
        # "no main packages to build". Si `./...` fuera un único main, el binario cae en el worktree temporal.
        for phase, cmd in (
            ("go build", [go, "build", "./..."]),
            ("go vet", [go, "vet", "./..."]),
        ):
            code, output = _run([*prefix, *cmd], worktree, env, deadline - monotonic())
            if code is None:
                result.status, result.detail = STATUS_FAIL, f"timeout ({phase}, {int(timeout)} s)"
                result.errors = _error_lines(output, worktree, alias)
                return result
            if code != 0:
                if is_tool_error(output):
                    # Fallo de la invocación de verificar, no del código: se informa aparte.
                    result.status, result.detail = STATUS_TOOL, f"configuración de verificar ({phase})"
                else:
                    result.status, result.detail = STATUS_FAIL, phase
                result.errors = _error_lines(output, worktree, alias)
                return result
        result.status = STATUS_OK
        return result
    finally:
        if worktree_added:
            _remove_worktree(root, worktree)
        shutil.rmtree(tmp, ignore_errors=True)
        result.duration_s = monotonic() - started


def verify(repos: dict[str, Path], only: str | None = None, on_result=None, timeout: float = TIMEOUT_SECONDS) -> list[RepoResult]:
    """Todos los repos (o solo `only`). `on_result(RepoResult)` se llama al terminar cada uno."""
    go = go_binary()
    genv = None
    if go is not None:
        try:
            genv = go_env(go)
        except Exception as exc:  # noqa: BLE001
            go, no_go = None, f"go env falló: {str(exc)[:160]}"
        else:
            no_go = ""
    else:
        no_go = NO_GO
    results: list[RepoResult] = []
    for alias, root in repos.items():
        if only and alias != only:
            continue
        if go is None:
            r = RepoResult(alias=alias, status=STATUS_SKIPPED, detail=no_go)
        else:
            r = verify_repo(alias, Path(root), go, genv, timeout=timeout)
        results.append(r)
        if on_result is not None:
            on_result(r)
    return results


# -- salida ----------------------------------------------------------------------------------------


def format_result(r: RepoResult) -> str:
    head = f"{r.alias}: {r.status}"
    if r.detail:
        head += f" ({r.detail})"
    notes = []
    if r.snapshot == "stash":
        notes.append("foto con cambios rastreados sin commitear")
    if r.untracked:
        notes.append(f"{r.untracked} archivo(s) sin seguimiento fuera de la foto")
    if r.vendor:
        notes.append("vendor/ (-mod=vendor)")
    elif r.status != STATUS_SKIPPED:
        notes.append(
            f"sin vendor: {len(r.missing_modules)} módulo(s) de go.mod fuera de GOMODCACHE (pedirían red)"
            if r.missing_modules
            else "sin vendor: todos los módulos de go.mod están en GOMODCACHE"
        )
    if r.status != STATUS_SKIPPED:
        notes.append("sin red (sandbox-exec)" if r.sandboxed else "sin sandbox")
        notes.append(f"{r.duration_s:.0f} s")
    lines = [head + (f" · {' · '.join(notes)}" if notes else "")]
    for m in r.missing_modules[:MAX_ERROR_LINES]:
        lines.append(f"    falta: {m}")
    if len(r.missing_modules) > MAX_ERROR_LINES:
        lines.append(f"    … y {len(r.missing_modules) - MAX_ERROR_LINES} más")
    lines.extend(f"    {e}" for e in r.errors)
    return "\n".join(lines)


def exit_code(results: list[RepoResult]) -> int:
    """1 si algún repo falló; 2 si hubo un error de la herramienta o no se verificó ninguno (todos
    omitidos o lista vacía); 0 si no."""
    if any(r.status == STATUS_FAIL for r in results):
        return 1
    if any(r.status == STATUS_TOOL for r in results) or not any(r.status == STATUS_OK for r in results):
        return 2
    return 0
