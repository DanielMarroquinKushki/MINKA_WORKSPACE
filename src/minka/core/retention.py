"""retention — rotación de agent_runs.jsonl (y su copia .1), de evals/*_feedback.jsonl y tamaños de
DATA_DIR para `minka doctor`.

No toca las métricas (`output/metrics/runs/`, ver metrics.rotate_runs).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_AGENT_LOG_KEEP_DAYS = 14
DEFAULT_AGENT_LOG_COPY_KEEP_DAYS = 14
DEFAULT_FEEDBACK_KEEP_DAYS = 90
DEFAULT_SIZE_WARN_MB = 500
SIZE_TARGETS = ((".chromadb", ".chromadb"), ("logs", "output/logs"), ("trace", "output/trace"), ("runs", "output/runs"))


def agent_log_path(cfg) -> Path:
    return Path(getattr(cfg, "OUTPUT_DIR")) / "logs" / "agent_runs.jsonl"


def _entry_ts(line: str) -> datetime | None:
    # El ts es el primer campo que escribe base_agent._log; se lee sin parsear todo el JSON.
    key = '"ts": "'
    i = line.find(key)
    if i < 0:
        return None
    raw = line[i + len(key):].split('"', 1)[0]
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _keep_days(cfg, name: str, default: int) -> int:
    return int(getattr(cfg, name, default) or default)


def _prune_lines(path: Path, cutoff: datetime) -> tuple[list[str], int]:
    """(líneas que quedan, retiradas) de un JSONL por su campo ts; ([], 0) si no se puede leer."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError):
        return [], 0
    kept, removed = [], 0
    for line in lines:
        ts = _entry_ts(line)
        if ts is not None and ts < cutoff:
            removed += 1
            continue
        kept.append(line)
    return kept, removed


def rotate_agent_runs(cfg, now: datetime | None = None) -> int:
    """Retira las líneas con más de AGENT_LOG_KEEP_DAYS días (14; 7 en modo privado). Antes de truncar
    deja la copia agent_runs.jsonl.1 CON EL MISMO CORTE (nunca conserva lo retirado), 0600; la copia se
    borra cuando lleva más de AGENT_LOG_COPY_KEEP_DAYS sin reescribirse. Devuelve cuántas retiró."""
    from minka.core import metrics

    path = agent_log_path(cfg)
    now = now or datetime.now(timezone.utc)
    copy = path.with_name(path.name + ".1")
    copy_keep = _keep_days(cfg, "AGENT_LOG_COPY_KEEP_DAYS", DEFAULT_AGENT_LOG_COPY_KEEP_DAYS)
    try:
        if copy.is_file() and datetime.fromtimestamp(copy.stat().st_mtime, timezone.utc) < now - timedelta(days=copy_keep):
            copy.unlink()
    except OSError:
        pass
    if not path.is_file():
        return 0
    keep = _keep_days(cfg, "AGENT_LOG_KEEP_DAYS", DEFAULT_AGENT_LOG_KEEP_DAYS)
    kept, removed = _prune_lines(path, now - timedelta(days=keep))
    if not removed:
        return 0
    try:
        with metrics.locked(path):
            metrics.write_private(copy, "".join(kept))
            metrics.replace_private(path, "".join(kept))
    except OSError:
        return 0
    return removed


def rotation_notice(removed: int, cfg) -> str:
    keep = _keep_days(cfg, "AGENT_LOG_KEEP_DAYS", DEFAULT_AGENT_LOG_KEEP_DAYS)
    return f"agent_runs.jsonl: {removed} línea(s) con más de {keep} días retiradas (copia .1 con el mismo corte)"


def feedback_files(cfg) -> list[Path]:
    projects = Path(getattr(cfg, "PROJECTS_DIR", Path(getattr(cfg, "DATA_DIR", ".")) / "projects"))
    if not projects.is_dir():
        return []
    return sorted(p for p in projects.glob("*/evals/*_feedback.jsonl") if p.is_file())


def rotate_feedback(cfg, now: datetime | None = None) -> tuple[int, int]:
    """Retira de evals/*_feedback.jsonl de cada proyecto las líneas con más de FEEDBACK_KEEP_DAYS días (90).
    Devuelve (archivos tocados, líneas retiradas)."""
    from minka.core import metrics

    keep = _keep_days(cfg, "FEEDBACK_KEEP_DAYS", DEFAULT_FEEDBACK_KEEP_DAYS)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=keep)
    files = lines = 0
    for path in feedback_files(cfg):
        kept, removed = _prune_lines(path, cutoff)
        if not removed:
            continue
        try:
            with metrics.locked(path):
                metrics.replace_private(path, "".join(kept))
        except OSError:
            continue
        files += 1
        lines += removed
    return files, lines


def feedback_rotation_notice(files: int, lines: int, cfg) -> str:
    keep = _keep_days(cfg, "FEEDBACK_KEEP_DAYS", DEFAULT_FEEDBACK_KEEP_DAYS)
    return f"feedback: {lines} línea(s) en {files} archivo(s) con más de {keep} días retiradas"


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            continue
    return total


def data_dir_sizes(cfg) -> dict[str, int]:
    """Bytes por carpeta de DATA_DIR que crece con el uso: chromadb, logs, trace, runs."""
    data = Path(getattr(cfg, "DATA_DIR"))
    return {label: dir_size_bytes(data / rel) for label, rel in SIZE_TARGETS}


def fmt_mb(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB"
