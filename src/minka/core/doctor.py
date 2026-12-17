"""doctor — diagnóstico local del entorno (`minka doctor`), sin red ni modelo.

Cada chequeo devuelve ✓/✗, un detalle sin valores sensibles (nunca rutas de repos,
tokens ni claves) y qué hacer. `critical=True` marca los que impiden trabajar: con
alguno en ✗ el comando sale con código 1.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MIN_PYTHON = (3, 12)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    hint: str = ""
    critical: bool = True
    optional: bool = False  # "–": falta algo que no hace falta en esta configuración

    @property
    def mark(self) -> str:
        if self.optional:
            return "–"
        return "✓" if self.ok else "✗"


def sso_token_minutes(cache_dir: Path | None = None, now: datetime | None = None) -> int | None:
    """Minutos restantes del token SSO más reciente en ~/.aws/sso/cache (solo lectura local).
    None si no hay token."""
    cache_dir = cache_dir or Path.home() / ".aws" / "sso" / "cache"
    now = now or datetime.now(timezone.utc)
    best: datetime | None = None
    if not cache_dir.is_dir():
        return None
    for path in cache_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "accessToken" not in data or not data.get("expiresAt"):
            continue
        try:
            exp = datetime.fromisoformat(str(data["expiresAt"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        best = exp if best is None or exp > best else best
    if best is None:
        return None
    return int((best - now).total_seconds() // 60)


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _stack_check(cfg, repos: dict) -> Check | None:
    """STACK del proyecto contra los marcadores de sus repos (go.mod, pyproject.toml, package.json…).
    Aviso, nunca bloquea; solo alias y nombres de marcador, sin rutas. None si no hay repos que mirar."""
    if not repos:
        return None
    from minka.core import stacks
    from minka.core.project_scaffold import survey_stacks

    declared = stacks.stack_name(cfg)
    survey = survey_stacks({alias: str(path) for alias, path in repos.items()})
    other = survey.mismatches(declared)
    no_profile = survey.unsupported_only()
    if other or no_profile:
        parts = [f"{alias}: {s}" for alias, s in other.items()]
        parts += [f"{alias}: {', '.join(marks)} (sin perfil)" for alias, marks in no_profile.items()]
        detail = f"STACK = {declared}, pero " + "; ".join(parts)
    else:
        matching = sum(1 for s in survey.detected.values() if s == declared)
        detail = (
            f"{declared} · coincide en {matching}/{len(repos)} repo(s)"
            if matching
            else f"{declared} · sin marcador reconocido en los repos"
        )
    return Check(
        "STACK vs repos",
        not (other or no_profile),
        detail,
        "Revisa STACK en projects/<p>/config.py (go | python | node): decide qué archivos se leen e indexan.",
        critical=False,
    )


def run_checks(cfg, *, sso_cache_dir: Path | None = None, now: datetime | None = None) -> list[Check]:
    checks: list[Check] = []

    v = sys.version_info
    checks.append(
        Check(
            "Python",
            (v.major, v.minor) >= MIN_PYTHON,
            f"{v.major}.{v.minor}.{v.micro}",
            f"Se requiere Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} o superior.",
        )
    )

    checks.append(
        Check(
            "uv",
            shutil.which("uv") is not None,
            "en PATH" if shutil.which("uv") else "no encontrado",
            "Instala uv (https://docs.astral.sh/uv/) para instalar y actualizar el agente.",
            critical=False,
        )
    )

    data_dir = Path(getattr(cfg, "DATA_DIR", "."))
    local = data_dir / "config_local.py"
    env = data_dir / ".env"
    # config_local.py es imprescindible (REPOS, DEFAULT_PROJECT). .env es opcional cuando
    # config_local.py ya define el backend (LLM_BACKEND o AWS_PROFILE): entonces su
    # ausencia se marca "–", no ✗.
    missing_files = [n for n, p in (("config_local.py", local), (".env", env)) if not p.is_file()]
    backend_in_local = bool(
        local.is_file()
        and re.search(r"^\s*(LLM_BACKEND|AWS_PROFILE)\s*=", local.read_text(encoding="utf-8", errors="ignore"), re.M)
    )
    env_optional = missing_files == [".env"] and backend_in_local
    checks.append(
        Check(
            "Directorio de datos",
            not missing_files or env_optional,
            "config_local.py y .env presentes"
            if not missing_files
            else ("sin .env (opcional: backend definido en config_local.py)" if env_optional else "falta " + " y ".join(missing_files)),
            "Corre `minka init` para crearlos sin sobrescribir.",
            critical=not local.is_file(),
            optional=env_optional,
        )
    )

    use_bedrock = bool(getattr(cfg, "USE_BEDROCK", False))
    if use_bedrock:
        minutes = sso_token_minutes(sso_cache_dir, now)
        ok = minutes is not None and minutes > 0
        detail = f"token SSO vigente ({minutes} min)" if ok else "token SSO vencido o ausente"
        profile = getattr(cfg, "AWS_PROFILE", "bedrock")
        checks.append(Check("Sesión AWS", ok, detail, f"Ejecuta `aws sso login --profile {profile}`."))
    else:
        has_key = bool(os.getenv("ANTHROPIC_API_KEY"))
        checks.append(
            Check(
                "API key",
                has_key,
                "ANTHROPIC_API_KEY definida" if has_key else "ANTHROPIC_API_KEY ausente",
                "Defínela en <DATA_DIR>/.env o exporta LLM_BACKEND=bedrock con un perfil SSO.",
            )
        )

    repos = {k: v for k, v in (getattr(cfg, "REPOS", {}) or {}).items() if v}
    missing = [alias for alias, path in repos.items() if not Path(str(path)).expanduser().is_dir()]
    source = getattr(cfg, "REPOS_SOURCE", "none")
    if not repos:
        checks.append(
            Check(
                "Repos",
                False,
                "REPOS vacío",
                "Declara {alias: ruta relativa} en projects/<p>/config.py → REPOS y REPOS_ROOT en config_local.py.",
            )
        )
    else:
        checks.append(
            Check(
                "Repos",
                not missing,
                f"{len(repos) - len(missing)}/{len(repos)} rutas existen"
                + (f"; faltan: {', '.join(missing)}" if missing else ""),
                "Revisa REPOS_ROOT / REPOS_OVERRIDES en config_local.py y las rutas relativas del proyecto.",
            )
        )
        if source == "local":
            checks.append(
                Check(
                    "REPOS por proyecto",
                    False,
                    "REPOS sigue en config_local.py (esquema viejo, deprecado)",
                    "Mueve los alias a projects/<p>/config.py → REPOS (rutas relativas) y deja REPOS_ROOT en config_local.py.",
                    critical=False,
                )
            )

        stack_check = _stack_check(cfg, {a: p for a, p in repos.items() if a not in missing})
        if stack_check:
            checks.append(stack_check)

    rag = bool(getattr(cfg, "RAG_ENABLED", False))
    chroma = _module_available("chromadb")
    checks.append(
        Check(
            "chromadb",
            chroma or not rag,
            "instalado" if chroma else ("ausente con RAG_ENABLED=True: BLOQUEANTE" if rag else "ausente (RAG apagado)"),
            "reinstala con [rag]: `uv tool install --reinstall 'minka-workspace[rag] @ git+<url>@vX.Y.Z'` "
            "(semantic_search no funciona sin chromadb).",
            critical=rag,
        )
    )

    project = getattr(cfg, "ACTIVE_PROJECT", None)
    projects_dir = Path(getattr(cfg, "PROJECTS_DIR", data_dir / "projects"))
    project_ok = bool(project) and (projects_dir / project).is_dir()
    origin = getattr(cfg, "PROJECT_ORIGIN", None)
    checks.append(
        Check(
            "Proyecto activo",
            project_ok,
            (f"{project} (por {origin})" if origin else project)
            if project_ok
            else ("sin DEFAULT_PROJECT ni repo del cwd" if not project else f"{project}: carpeta ausente"),
            "Define DEFAULT_PROJECT en config_local.py o crea el proyecto con `minka --new-project <nombre>`.",
        )
    )

    from minka.core.memory.live_context import active_context_dir

    ac_dir = active_context_dir(cfg)
    ac_file = ac_dir / f"{project}.md" if project else None
    ac_ok = ac_dir.is_dir() and bool(ac_file and ac_file.is_file())
    checks.append(
        Check(
            "Contexto vivo",
            ac_ok,
            "active-context/<proyecto>.md presente" if ac_ok else ("carpeta ausente" if not ac_dir.is_dir() else "<proyecto>.md ausente"),
            "Ajusta ACTIVE_CONTEXT_DIR en config_local.py o crea <proyecto>.md en esa carpeta.",
            critical=False,
        )
    )
    if project_ok:
        from minka.core import security

        hits = security.scan_tree(projects_dir / project / "knowledge", getattr(cfg, "RISK_PATTERNS", None))
        s = security.scan_summary(hits)
        fails, review = s["fails"], s["review"]
        examples = s["example_mark"] + s["example_list"]
        checks.append(
            Check(
                "Secretos en knowledge",
                fails == 0,
                "sin hallazgos" if not hits else (
                    f"{fails} fallo(s), {review} a revisar, {examples} ejemplo(s) "
                    f"({s['example_mark']} por marca, {s['example_list']} por lista)"
                ),
                "Corre `minka knowledge scan` y retira los valores: todo el knowledge viaja al modelo.",
                critical=False,
            )
        )
    from minka.core import retention

    sizes = retention.data_dir_sizes(cfg)
    warn_mb = int(getattr(cfg, "DOCTOR_SIZE_WARN_MB", retention.DEFAULT_SIZE_WARN_MB) or retention.DEFAULT_SIZE_WARN_MB)
    over = [label for label, n in sizes.items() if n > warn_mb * 1_000_000]
    checks.append(
        Check(
            "Tamaño de datos",
            not over,
            " · ".join(f"{label} {retention.fmt_mb(n)}" for label, n in sizes.items()),
            f"Supera {warn_mb} MB (DOCTOR_SIZE_WARN_MB): {', '.join(over)}. "
            "Revisa `minka trace --clear`, la rotación de agent_runs.jsonl o reindexa chromadb.",
            critical=False,
        )
    )
    # Gasto del día (metrics/runs, sin eval_quality): solo aviso, nunca bloquea.
    daily_max = float(getattr(cfg, "DAILY_MAX_USD", 0) or 0)
    if daily_max > 0:
        try:
            from minka.core import metrics

            spent = metrics.aggregate(metrics.read_run_records(cfg=cfg))["cost_usd"] or 0.0
        except Exception:  # noqa: BLE001
            spent = 0.0
        over = spent >= daily_max
        checks.append(
            Check(
                "Gasto del día",
                not over,
                f"${spent:.2f} de ${daily_max:.2f} (DAILY_MAX_USD; aviso, no bloquea)",
                "Revisa `minka stats`; el tope diario es informativo.",
                critical=False,
            )
        )
    # Permisos de MINKA_HOME completo (recursivo): archivos 0600 y directorios 0700; .DS_Store se ignora. Aviso.
    open_files = loose_permissions(cfg)
    checks.append(
        Check(
            "Permisos de datos",
            not open_files,
            "MINKA_HOME completo en 0600/0700" if not open_files
            else f"{len(open_files)} ruta(s) fuera de 0600/0700 (p.ej. {open_files[0]})",
            "`minka doctor --reparar-permisos` lo corrige; lo que minka crea ya nace 0600/0700.",
            critical=False,
        )
    )
    # Estado de corrida huérfano (output/state/current_run.json lleva la tarea y los resultados): aviso;
    # se borra solo con `minka doctor --limpiar`.
    orphan = orphan_state(cfg, now=now)
    checks.append(
        Check(
            "Estado de corrida",
            orphan is None,
            "sin current_run.json huérfano" if orphan is None else f"current_run.json con más de {ORPHAN_STATE_DAYS} día(s)",
            "Contiene la tarea y los resultados de una corrida interrumpida: bórralo con `minka doctor --limpiar`.",
            critical=False,
        )
    )
    checks.append(
        Check(
            "Modo privado",
            True,
            "activo (MINKA_PRIVATE=1): sin texto de tareas ni respuestas en disco"
            if getattr(cfg, "PRIVATE_MODE", False)
            else "inactivo: agent_runs.jsonl guarda la tarea y 500 caracteres de la respuesta (ver docs/SEGURIDAD.md)",
            "",
            critical=False,
            optional=not getattr(cfg, "PRIVATE_MODE", False),
        )
    )
    # Salud de los últimos 7 días (core/health.py): umbrales HEALTH_*; aviso, nunca bloquea; con menos de
    # HEALTH_MIN_N registros dice "sin datos suficientes".
    try:
        from minka.core import health

        alerts = health.health_alerts(cfg, today=(now.astimezone().date() if now else None))
    except Exception:  # noqa: BLE001 — el diagnóstico de salud nunca rompe el doctor
        alerts = []
    for a in alerts:
        checks.append(Check(a["name"], a["ok"], a["detail"], a["hint"], critical=False, optional=bool(a.get("informative"))))
    return checks


DATA_SUBDIRS = ("metrics", "logs", "trace", "state", "receipts", "knowledge_draft")
ORPHAN_STATE_DAYS = 1


def data_roots(cfg) -> list[Path]:
    """MINKA_HOME (DATA_DIR) y, si viven fuera de él, OUTPUT_DIR, PROJECTS_DIR y CHROMA_PATH. Sin duplicados."""
    candidates = [getattr(cfg, k, None) for k in ("DATA_DIR", "OUTPUT_DIR", "PROJECTS_DIR", "CHROMA_PATH")]
    roots: list[Path] = []
    for r in candidates:
        if not r:  # sin DATA_DIR configurado no se adivina nada (nunca el cwd)
            continue
        r = Path(r)
        if not r.exists() or any(r == x or x in r.parents for x in roots):
            continue
        roots.append(r)
    return roots


def loose_permissions(cfg) -> list[str]:
    """Todo lo que hay bajo MINKA_HOME (y bajo OUTPUT_DIR/PROJECTS_DIR/CHROMA_PATH si viven fuera), recursivo:
    archivo que no sea 0600 o directorio que no sea 0700 → "ruta" (directorios con "/" final), relativa a su
    raíz; la raíz misma sale como "./". Se ignoran `.DS_Store` y los enlaces."""
    from minka.core.metrics import PRIVATE_SKIP

    out: list[str] = []
    for root in data_roots(cfg):
        for p in [root, *sorted(root.rglob("*"))]:
            if p.is_symlink() or p.name in PRIVATE_SKIP:
                continue
            try:
                mode = p.stat().st_mode & 0o777
                if p.is_dir() and mode != 0o700:
                    out.append((p.relative_to(root).as_posix() if p != root else ".") + "/")
                elif p.is_file() and mode != 0o600:
                    out.append(p.relative_to(root).as_posix())
            except (OSError, ValueError):
                continue
    return out


def repair_permissions(cfg) -> list[str]:
    """`doctor --reparar-permisos`: 0700 a los directorios y 0600 a los archivos de MINKA_HOME completo (y de
    OUTPUT_DIR/PROJECTS_DIR/CHROMA_PATH si viven fuera), recursivo; `.DS_Store` y enlaces se saltan.
    Devuelve las rutas cambiadas como "rel → modo", relativas a su raíz."""
    from minka.core.metrics import harden_tree

    changed: list[str] = []
    for root in data_roots(cfg):
        changed += harden_tree(root)
    return changed


def post_install_summary(checks: list[Check]) -> str:
    """`doctor --post-instalacion`: versión, commit y revisión pedida (direct_url.json), más el recuento
    de chequeos, en una tabla de dos columnas."""
    from importlib.metadata import PackageNotFoundError, version

    from minka._app import DIST_NAME, _direct_url

    try:
        ver = version(DIST_NAME)
    except PackageNotFoundError:
        ver = "sin paquete instalado (código fuente)"
    info = _direct_url() or {}
    vcs = info.get("vcs_info") or {}
    commit = str(vcs.get("commit_id", ""))[:12] or "—"
    rev = vcs.get("requested_revision") or ("sin revisión pedida" if vcs else "—")
    origin = "git" if vcs else ("local: " + str(info.get("url"))[:60] if info.get("url") else "editable / sin direct_url.json")
    bad = [c for c in checks if not c.ok]
    rows = [
        ("versión", ver), ("commit", commit), ("requested_revision", rev), ("origen", origin),
        ("chequeos", f"{len(checks) - len(bad)} ok · {len(bad)} con problemas"),
        ("bloqueantes", str(sum(1 for c in bad if c.critical))),
        ("resultado", "lista para usar" if not has_critical_failure(checks) else "no lista: revisa los ✗ bloqueantes"),
    ]
    width = max(len(k) for k, _ in rows)
    return "\n".join(f"{k.ljust(width)}  {v}" for k, v in rows)


def state_path(cfg) -> Path:
    return Path(getattr(cfg, "OUTPUT_DIR", ".")) / "state" / "current_run.json"


def orphan_state(cfg, now: datetime | None = None) -> Path | None:
    """current_run.json con más de ORPHAN_STATE_DAYS (una corrida interrumpida lo deja atrás), o None."""
    path = state_path(cfg)
    try:
        if not path.is_file():
            return None
        age = (now or datetime.now(timezone.utc)) - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return None
    return path if age.days >= ORPHAN_STATE_DAYS else None


def clean_orphan_state(cfg, now: datetime | None = None) -> bool:
    """`minka doctor --limpiar`: borra el current_run.json huérfano. True si borró algo."""
    path = orphan_state(cfg, now=now)
    if path is None:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def private_report(cfg) -> list[str]:
    """`minka doctor --privado`: líneas sobre el modo privado y qué de knowledge/team/ hay indexado en
    `.chromadb` (solo rutas, nunca contenido)."""
    lines = [
        "modo privado: " + ("activo (MINKA_PRIVATE=1)" if getattr(cfg, "PRIVATE_MODE", False) else "inactivo (MINKA_PRIVATE=1 lo activa)"),
        f"retención: agent_runs {getattr(cfg, 'AGENT_LOG_KEEP_DAYS', '?')} d · copia .1 {getattr(cfg, 'AGENT_LOG_COPY_KEEP_DAYS', '?')} d · "
        f"feedback {getattr(cfg, 'FEEDBACK_KEEP_DAYS', '?')} d · metrics {getattr(cfg, 'METRICS_KEEP_DAYS', '?')} d",
    ]
    if not getattr(cfg, "RAG_ENABLED", False):
        lines.append("índice .chromadb: RAG apagado, nada indexado por minka")
        return lines
    try:
        from minka.core.tools.rag import indexer

        team = indexer.team_indexed(cfg)
    except Exception as exc:  # noqa: BLE001 — sin chromadb o índice ilegible: se informa, no se rompe
        lines.append(f"índice .chromadb: no se pudo leer ({type(exc).__name__})")
        return lines
    if not team:
        lines.append("índice .chromadb: sin archivos de knowledge/team/ indexados")
    else:
        lines.append(f"índice .chromadb: {len(team)} archivo(s) de knowledge/team/ indexados (texto de trabajo del equipo):")
        lines += [f"  - {t}" for t in team]
        lines.append("  → `minka --index-knowledge --sin-team` los retira del índice (deja copia previa de .chromadb).")
    return lines


def has_critical_failure(checks: list[Check]) -> bool:
    return any(c.critical and not c.ok for c in checks)


def format_report(checks: list[Check]) -> str:
    width = max(len(c.name) for c in checks)
    lines = [f"{c.mark} {c.name.ljust(width)}  {c.detail}" + (f"\n    → {c.hint}" if not c.ok else "") for c in checks]
    bad = [c for c in checks if not c.ok]
    lines.append("")
    lines.append(
        "Todo en orden." if not bad else f"{len(bad)} chequeo(s) con problemas"
        + (" (hay bloqueantes)." if has_critical_failure(checks) else " (ninguno bloqueante).")
    )
    return "\n".join(lines)
