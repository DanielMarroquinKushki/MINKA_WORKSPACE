"""Memoria con cuarentena (core/memory/memoria.py, `minka memoria …`): solo afirmaciones con cita verificada,
nunca el pedido del usuario; nada se escribe sin aprobar; MINKA_PRIVATE no genera; 0600/0700 con umask 022;
un secreto descarta la propuesta; `revisar` con entrada simulada. Fixtures temporales, sin red ni modelo."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from datetime import date
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core.memory import memoria
from minka.core.tools.analysis.citations import RepoIndex

GO = "package service\n\nimport \"net/http\"\n\n// ResolveToken pide el token\nfunc ResolveToken() string {\n\treturn \"\"\n}\n\nfunc Other() {}\n"
AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # construida en runtime
LOG_HEAD = "# Session Log — demo\n\n> Bitácora (más reciente arriba).\n\n## 2026-11-01 — Entrada vieja\n\n- algo anterior\n"


def _mode(p) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


def _turn(result: str, claims: dict | None = None, useful: bool = True):
    return SimpleNamespace(request="¿dónde se resuelve el token?", agents=["architecture_agent"], result=result,
                           useful=useful, claims=claims or {}, citations=[])


@pytest.fixture
def world(tmp_path, monkeypatch):
    old = os.umask(0o022)
    repo = tmp_path / "svc-api"
    (repo / "service").mkdir(parents=True)
    (repo / "service" / "token.go").write_text(GO)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t"),
                 ("add", "-A"), ("commit", "-q", "-m", "init")):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    projects = tmp_path / "projects"
    team = projects / "demo" / "knowledge" / "team"
    team.mkdir(parents=True)
    (team / "session_log.md").write_text(LOG_HEAD, encoding="utf-8")
    (team / "decisions_log.md").write_text("# ADRs\n", encoding="utf-8")
    for key, value in (("DATA_DIR", tmp_path), ("PROJECTS_DIR", projects), ("OUTPUT_DIR", tmp_path / "output"),
                       ("REPOS", {"api": str(repo)}), ("PRIVATE_MODE", False), ("MEMORIA_ENABLED", True),
                       ("MEMORIA_MAX_PROPUESTAS", 5), ("MEMORIA_KEEP_DAYS", 30), ("ACTIVE_PROJECT", "demo")):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setenv("MINKA_USER", "revisora")
    yield SimpleNamespace(repo=repo, projects=projects, team=team, log=team / "session_log.md",
                          index=RepoIndex({"api": str(repo)}), pending=projects / "demo" / "memoria" / "pendientes")
    os.umask(old)


GOOD = "El token se resuelve en `ResolveToken()` (svc-api/service/token.go:6)."


def test_solo_entran_afirmaciones_con_cita_verificada_y_nunca_el_pedido(world):
    result = "\n".join([
        "# Hallazgos svc-api/service/token.go:6",  # encabezado: fuera
        GOOD,
        "- `Other()` vive en svc-api/service/token.go:10.",  # viñeta válida: entra limpia
        "Inventado en svc-api/service/nada.go:3 ⚠ no existe",  # marca de cita: fuera
        "Hay `Fantasma()` en svc-api/service/token.go:99.",  # línea fuera de rango: fuera
        "El timeout es 30 s (svc-api/service/token.go:6). ⚠ sin fuente: 30 s",  # sin fuente: fuera
        "Se usa `Helper()` (svc-api/service/token.go:6) ⚠ sin respaldo: `Helper()`",  # sin respaldo: fuera
        "Una frase sin cita alguna.",  # sin cita: fuera
        "```\ncódigo svc-api/service/token.go:6\n```",  # bloque de código: fuera
    ])
    saved = memoria.propose_from_turns(config, "demo", [_turn(result)], world.index, today=date(2026, 12, 1))
    assert [p.texto for p in saved] == [GOOD, "`Other()` vive en svc-api/service/token.go:10."]
    assert saved[0].citas == ["svc-api/service/token.go:6"] and saved[0].estado == "pendiente"
    files = sorted(world.pending.glob("*.json"))
    assert len(files) == 2 and all(f.name.startswith("2026-12-01-") for f in files)
    raw = "".join(f.read_text(encoding="utf-8") for f in files)
    assert "¿dónde" not in raw and "token?" not in raw  # el pedido del usuario nunca se guarda
    # un turno con "declarado sin leer" no aporta nada; un turno no útil tampoco; sin repos no se propone
    assert memoria.propose_from_turns(config, "demo", [_turn("Otra en svc-api/service/token.go:10.", claims={"unread": 1})], world.index) == []
    assert memoria.propose_from_turns(config, "demo", [_turn("Otra en svc-api/service/token.go:10.", useful=False)], world.index) == []
    assert memoria.propose_from_turns(config, "demo", [_turn("Otra en svc-api/service/token.go:10.")], RepoIndex({})) == []
    # la misma afirmación no se duplica
    assert memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index, today=date(2026, 12, 1)) == []


def test_nada_se_escribe_sin_aprobar_y_permisos_con_umask_022(world):
    before = hashlib.sha256(world.log.read_bytes()).hexdigest()
    team_before = sorted(p.name for p in world.team.iterdir())
    saved = memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index)
    assert len(saved) == 1
    assert hashlib.sha256(world.log.read_bytes()).hexdigest() == before and sorted(p.name for p in world.team.iterdir()) == team_before
    assert _mode(world.pending) == 0o700 and _mode(world.pending.parent) == 0o700
    assert all(_mode(f) == 0o600 for f in world.pending.glob("*.json"))
    # tope configurable
    config.MEMORIA_MAX_PROPUESTAS = 1
    many = "\n".join(f"Dato {i} en svc-api/service/token.go:{6 + (i % 2) * 4}." for i in range(4))
    assert len(memoria.propose_from_turns(config, "demo", [_turn(many)], world.index)) == 1


def test_minka_private_no_genera_propuestas(world, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    assert not memoria.enabled(config)
    assert memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index) == [] and not world.pending.exists()
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    assert memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index) == []


def test_un_secreto_descarta_la_propuesta(world):
    result = f"La clave `KEY` vale {AWS_KEY} (svc-api/service/token.go:6).\n{GOOD}"
    saved = memoria.propose_from_turns(config, "demo", [_turn(result)], world.index)
    assert [p.texto for p in saved] == [GOOD]
    assert AWS_KEY not in "".join(f.read_text() for f in world.pending.glob("*.json"))


def test_aprobar_escribe_solo_en_el_session_log_mas_reciente_arriba(world):
    saved = memoria.propose_from_turns(config, "demo", [_turn(GOOD + "\n`Other()` vive en svc-api/service/token.go:10.")], world.index)
    assert len(saved) == 2
    log = memoria.approve(config, "demo", saved[0].id, user="revisora", today=date(2026, 12, 2))
    text = log.read_text(encoding="utf-8")
    lines = text.splitlines()
    first_entry = next(i for i, ln in enumerate(lines) if ln.startswith("## "))
    assert lines[first_entry] == "## 2026-12-02 — Memoria aprobada por revisora"  # antes de la entrada vieja
    assert lines[first_entry + 2].startswith(f"- {GOOD} _(aprobada ") and "## 2026-11-01 — Entrada vieja" in text
    assert text.startswith("# Session Log — demo\n") and _mode(log) == 0o600
    # segunda aprobación el mismo día: se añade bajo la misma entrada, editada
    memoria.approve(config, "demo", saved[1].id, text="`Other()` también está en svc-api/service/token.go:10 (editado).", user="revisora", today=date(2026, 12, 2))
    text = log.read_text(encoding="utf-8")
    assert text.count("Memoria aprobada por revisora") == 1 and "(editado)" in text
    assert not list(world.pending.glob("*.json"))  # aprobadas salen de pendientes
    assert (world.team / "decisions_log.md").read_text() == "# ADRs\n"  # ningún otro archivo de team/
    again = memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index, today=date(2026, 12, 3))
    with pytest.raises(ValueError):
        memoria.approve(config, "demo", again[0].id, text="   ", user="r")  # texto vacío: no se aprueba
    with pytest.raises(ValueError):
        memoria.approve(config, "demo", again[0].id, text=f"clave {AWS_KEY} (svc-api/service/token.go:6)", user="r")
    assert len(list(world.pending.glob("*.json"))) == 1  # sigue pendiente


def test_retencion_rechazo_y_descartar_todo(world):
    saved = memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index, today=date(2026, 10, 1))
    old = memoria.propose_from_turns(config, "demo", [_turn("`Other()` vive en svc-api/service/token.go:10.")], world.index, today=date(2026, 12, 1))
    assert len(saved) == 1 and len(old) == 1
    pending = memoria.list_pending(config, "demo", today=date(2026, 12, 1))
    assert [p.id for p in pending] == [old[0].id]  # la de octubre caducó (30 días) y se borró
    assert memoria.discard(config, "demo", old[0].id) and not memoria.discard(config, "demo", old[0].id)
    memoria.propose_from_turns(config, "demo", [_turn(GOOD)], world.index)
    assert memoria.discard_all(config, "demo") == 1 and memoria.list_pending(config, "demo") == []


def test_cli_revisar_con_entrada_simulada_listar_y_descartar(world, monkeypatch):
    monkeypatch.setattr(minka_main, "_activate_project", lambda *a, **k: None)
    result = "\n".join([GOOD, "`Other()` vive en svc-api/service/token.go:10.", "El archivo svc-api/service/token.go:1 declara el paquete.",
                        "`ResolveToken()` devuelve vacío (svc-api/service/token.go:7)."])
    saved = memoria.propose_from_turns(config, "demo", [_turn(result)], world.index)
    assert len(saved) == 4
    runner = CliRunner()
    res = runner.invoke(minka_main.app, ["memoria", "listar"])
    assert res.exit_code == 0 and "[1/4]" in res.output and "[4/4]" in res.output
    order = [p.texto for p in memoria.list_pending(config, "demo")]  # orden de revisión: fecha, texto
    # a(probar), r(echazar), e(ditar) con texto nuevo, s(altar)
    res = runner.invoke(minka_main.app, ["memoria", "revisar"], input="a\nr\ne\nTexto editado con cita svc-api/service/token.go:1.\ns\n")
    assert res.exit_code == 0, res.output
    flat = " ".join(res.output.split())
    assert "2 aprobada(s) → session_log.md (aprobada por revisora)" in flat and "1 rechazada(s) borrada(s), 1 pendiente(s)" in flat
    text = world.log.read_text(encoding="utf-8")
    assert f"- {order[0]}" in text and "Texto editado con cita" in text and "Memoria aprobada por revisora" in text
    assert order[1] not in text and order[2] not in text  # rechazada y la sustituida por la edición
    left = memoria.list_pending(config, "demo")
    assert [p.texto for p in left] == [order[3]]  # la saltada sigue
    res = runner.invoke(minka_main.app, ["memoria", "descartar"])
    assert res.exit_code == 2 and "exige --todo" in res.output
    res = runner.invoke(minka_main.app, ["memoria", "descartar", "--todo"])
    assert res.exit_code == 0 and "1 propuesta(s) borrada(s)" in res.output and not list(world.pending.glob("*.json"))
    assert "sin propuestas pendientes" in runner.invoke(minka_main.app, ["memoria", "revisar"]).output


def test_gancho_al_cerrar_el_repl_propone_y_no_rompe(world, monkeypatch):
    printed: list[str] = []
    monkeypatch.setattr(minka_main.console, "print", lambda *a, **k: printed.append(str(a[0]) if a else ""))
    orch = SimpleNamespace(memory=SimpleNamespace(turns=[_turn(GOOD)]), _citation_index=lambda: world.index)
    minka_main._propose_memory_on_exit(orch)
    assert any("1 propuesta(s) de memoria en cuarentena" in line for line in printed)
    assert len(list(world.pending.glob("*.json"))) == 1
    printed.clear()
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    minka_main._propose_memory_on_exit(orch)
    assert printed == []
    # un orquestador roto no rompe el cierre
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    minka_main._propose_memory_on_exit(SimpleNamespace(memory=None))


# ---------------------------------------------------------------------------------------------------
# 0.2.19: turnos negativos o fuera de alcance, afirmaciones sobre el buscador, ruta completa de repo
# ---------------------------------------------------------------------------------------------------


def test_los_tres_turnos_de_ejemplo_no_generan_propuestas(world):
    turns = [
        # 1) consulta "minka memoria listar" con respuesta negativa: no existe nada que listar
        SimpleNamespace(request="minka memoria listar", agents=["architecture_agent"], useful=True, citations=[],
                        result="No existe un comando así en el código; lo más cercano está en svc-api/service/token.go:6.",
                        claims={"absences_said": 1}),
        # 2) turno no útil según el router ([NO ENCONTRADO]) aunque traiga una cita válida
        SimpleNamespace(request="¿dónde está X?", agents=["architecture_agent"], useful=False, citations=[],
                        result="[NO ENCONTRADO] en svc-api/service/token.go:6.", claims={}),
        # 3) fuera de alcance / sin evidencia / 0 hallazgos con citas válidas
        SimpleNamespace(request="revisa", agents=["architecture_agent"], useful=True, citations=[],
                        result="Sin evidencia de ese flujo; 0 hallazgos en svc-api/service/token.go:6 y queda fuera del alcance.",
                        claims={}),
    ]
    assert memoria.propose_from_turns(config, "demo", turns, world.index) == [] and not world.pending.exists()
    assert all(memoria.negative_turn(t) for t in turns)
    assert not memoria.negative_turn(_turn(GOOD))


def test_afirmaciones_sobre_el_buscador_y_citas_sin_ruta_completa_no_se_proponen(world):
    result = "\n".join([
        GOOD,
        "La relevancia del top-k baja con ruido en svc-api/service/token.go:6.",  # habla del buscador: fuera
        "semantic_search devuelve `ResolveToken()` (svc-api/service/token.go:6).",  # idem
        "El token se resuelve en `ResolveToken()` (service/token.go:6).",  # sin repo: fuera
        "`Other()` está en token.go:10.",  # solo nombre de archivo: fuera
        "`Other()` vive en api/service/token.go:10.",  # alias de REPOS: vale
    ])
    saved = memoria.propose_from_turns(config, "demo", [_turn(result)], world.index)
    assert [p.texto for p in saved] == [GOOD, "`Other()` vive en api/service/token.go:10."]
    assert memoria.full_repo_path("svc-api/service/token.go", world.index) and memoria.full_repo_path("api/service/token.go", world.index)
    assert not memoria.full_repo_path("service/token.go", world.index) and not memoria.full_repo_path("token.go", world.index)
    assert not memoria.full_repo_path("svc-api/service/token.go", RepoIndex({}))


@pytest.mark.parametrize("frase", ["no existe", "no hay nada", "[NO ENCONTRADO]", "sin evidencia", "0 hallazgos",
                                   "fuera del alcance", "fuera de alcance", "no se encontró", "no encontré", "ningún cliente", "ninguna llamada"])
def test_lista_cerrada_de_frases_negativas(frase):
    assert memoria.NEGATIVE_RE.search(f"Conclusión: {frase} en el repo.")


@pytest.mark.parametrize("frase", ["relevancia", "ruido", "top-k", "top k", "ranking", "reranker", "semantic_search",
                                   "búsqueda semántica", "índice vectorial", "embeddings"])
def test_lista_cerrada_de_frases_del_buscador(frase):
    assert memoria.SELF_SEARCH_RE.search(f"El {frase} del resultado es alto.")
    assert not memoria.SELF_SEARCH_RE.search(GOOD)
