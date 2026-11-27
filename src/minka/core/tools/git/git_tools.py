"""
git_tools — operaciones git sobre los repos Go.

Reglas del proyecto:
- Los commits los hace el DEV, no el agente, salvo Nivel 5+ con AUTO_COMMIT.
- Toda escritura crea rama primero (config.AUTO_BRANCH).
- Nunca se opera sobre main/master directamente.

Se usa subprocess con `git -C <repo>` para apuntar al repo correcto sin cambiar
el cwd del proceso.
"""

import re
import subprocess
from pathlib import Path


def _run_git(repo_path: str, args: list[str], timeout: int = 30) -> tuple[int, str, str]:
    """Ejecuta `git -C repo_path <args>`. Devuelve (returncode, stdout, stderr)."""
    if not Path(repo_path).is_dir():
        return 1, "", f"no existe el repo {repo_path}"
    try:
        proc = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def _slugify(reason: str, max_len: int = 40) -> str:
    """Convierte una razón libre en un slug de rama seguro."""
    slug = "".join(c if c.isalnum() else "-" for c in reason.lower())
    slug = "-".join(filter(None, slug.split("-")))
    return slug[:max_len].strip("-") or "change"


def show_diff(repo_path: str, staged: bool = False) -> str:
    """Muestra el diff de trabajo (o del staging si staged=True), sin los archivos excluidos."""
    args = ["diff"] + (["--staged"] if staged else [])
    code, out, err = _run_git(repo_path, args)
    if code != 0:
        return f"ERROR git diff: {err}"
    return strip_excluded_diff(out) or "[sin cambios]"


def strip_excluded_diff(diff: str) -> str:
    """Quita las secciones `diff --git a/x b/x` cuya ruta está excluida por política."""
    from minka.core import security

    if not diff:
        return diff
    sections = re.split(r"(?m)^(?=diff --git )", diff)
    kept, dropped = [], 0
    for sec in sections:
        m = re.match(r"diff --git a/(\S+) b/", sec)
        if m and security.is_excluded(m.group(1)):
            dropped += 1
            continue
        kept.append(sec)
    security.note_excluded(dropped)
    return "".join(kept).rstrip("\n") + security.excluded_footer(dropped)


def git_log(repo_path: str, n: int = 10) -> str:
    """Últimos `n` commits en formato compacto."""
    code, out, err = _run_git(repo_path, ["log", f"-{n}", "--oneline"])
    if code != 0:
        return f"ERROR git log: {err}"
    return out or "[sin commits]"


BLAME_MAX_LINES = 60
BLAME_MAX_BYTES = 8_000


def git_blame(repo_path: str, path: str, start: int, end: int | None = None) -> str:
    """`git blame -L start,end --date=short -- path`, acotado. Archivo excluido por política → mensaje
    sin contenido; rango inválido → ERROR; más de BLAME_MAX_LINES líneas o BLAME_MAX_BYTES → se recorta
    con nota; la salida pasa por `security.redact`. Solo la usa el REPL (/blame): no está en
    AGENT_TOOLS ni en el schema de tools, así que prompt_hash no cambia."""
    from minka.core import security

    if security.is_excluded(path):
        return security.excluded_result(path)
    end = end or start
    if start < 1 or end < start:
        return f"ERROR: rango inválido {start}-{end}"
    notes: list[str] = []
    if end - start + 1 > BLAME_MAX_LINES:
        end = start + BLAME_MAX_LINES - 1
        notes.append(f"rango recortado a {BLAME_MAX_LINES} líneas")
    code, out, err = _run_git(repo_path, ["blame", "-L", f"{start},{end}", "--date=short", "--", path])
    if code != 0:
        return f"ERROR git blame: {security.redact(err)[0]}"
    raw = out.encode("utf-8")
    if len(raw) > BLAME_MAX_BYTES:
        out = raw[:BLAME_MAX_BYTES].decode("utf-8", errors="ignore").rsplit("\n", 1)[0]
        notes.append(f"salida recortada a {BLAME_MAX_BYTES // 1000} KB")
    text, _ = security.redact(out)
    return text + (f"\n[{'; '.join(notes)}]" if notes else "")


def current_branch(repo_path: str) -> str:
    """Rama actual del repo."""
    code, out, err = _run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"])
    return out if code == 0 else f"ERROR: {err}"


def create_branch(repo_path: str, reason: str, prefix: str = "agent/") -> str:
    """
    Crea y cambia a una rama nueva `<prefix><slug-de-reason>`.
    Nunca opera si ya estás en la rama destino.
    """
    branch = f"{prefix}{_slugify(reason)}"
    code, out, err = _run_git(repo_path, ["checkout", "-b", branch])
    if code != 0:
        # Puede que la rama ya exista; intenta cambiar a ella.
        code2, _, err2 = _run_git(repo_path, ["checkout", branch])
        if code2 != 0:
            return f"ERROR creando rama {branch}: {err or err2}"
    return branch


def commit_change(repo_path: str, message: str, paths: list[str] | None = None) -> str:
    """
    Hace stage + commit. Solo debe invocarse en Nivel 5+ (AUTO_COMMIT) o si el
    dev lo pide explícitamente. En Nivel 3 el commit lo hace el dev.
    """
    add_args = ["add"] + (paths if paths else ["-A"])
    code, _, err = _run_git(repo_path, add_args)
    if code != 0:
        return f"ERROR git add: {err}"

    code, out, err = _run_git(repo_path, ["commit", "-m", message])
    if code != 0:
        return f"ERROR git commit: {err or out}"
    return f"OK commit: {out}"


def has_pending_changes(repo_path: str) -> bool | None:
    """Solo lectura: True si el árbol tiene cambios (status --porcelain, incluye
    untracked) o diff contra HEAD; False si está limpio; None si no se pudo saber."""
    code, out, _ = _run_git(repo_path, ["status", "--porcelain"])
    if code != 0:
        return None
    if out:
        return True
    code, _, _ = _run_git(repo_path, ["diff", "--quiet", "HEAD"])
    if code == 0:
        return False
    if code == 1:
        return True
    return None
