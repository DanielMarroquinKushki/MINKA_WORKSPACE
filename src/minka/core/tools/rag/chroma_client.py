"""
chroma_client — cliente ChromaDB local (Nivel 4).

Activar: instala el extra rag (minka-workspace[rag]; rerank aparte)  +  config.RAG_ENABLED = True

Privacidad (docs/SEGURIDAD.md):
- `Settings(anonymized_telemetry=False)`: sin telemetría de producto (en 1.5.x el cliente Posthog ya es un
  no-op, se fija igual como defensa). OTEL solo exporta con `chroma_otel_collection_endpoint`, que no se toca.
- Función de embeddings EXPLÍCITA (`LocalEmbeddingFunction`): la misma ONNX MiniLM local que Chroma usa por
  defecto, con el mismo nombre registrado ("default") para no chocar con las colecciones ya persistidas
  (pasar otra función a una colección creada con la por defecto da `ValueError`: verificado en 1.5.9).
  Sin descargas: si el modelo no está en `~/.cache/chroma/onnx_models/...`, falla con un mensaje claro;
  `--permitir-descarga` (o `allow_download=True`) lo baja UNA vez.
- `.chromadb` con directorios 0700 y archivos 0600 (`harden_chroma_dir`).
"""

from __future__ import annotations

import os
from pathlib import Path

from minka._app import DIST_NAME, install_source
from minka.config_loader import config

MODEL_FILES = ("model.onnx", "tokenizer.json")


def model_cache_dir() -> Path:
    """Carpeta del modelo ONNX que usa la función por defecto de Chroma (sin importar chromadb)."""
    return Path.home() / ".cache" / "chroma" / "onnx_models" / "all-MiniLM-L6-v2" / "onnx"


def model_cached() -> bool:
    d = model_cache_dir()
    return all((d / f).is_file() for f in MODEL_FILES)


def missing_model_message() -> str:
    return (
        "El modelo local de embeddings no está en caché "
        f"({model_cache_dir()}). minka no descarga nada por sí solo: corre UNA vez "
        "`minka --index-repos --permitir-descarga` (baja ~80 MB desde el bucket de Chroma) y después "
        "vuelve a funcionar sin red."
    )


def harden_chroma_dir(path: Path | None = None) -> int:
    """Deja `.chromadb` con directorios 0700 y archivos 0600. Devuelve cuántas entradas cambió."""
    root = Path(path or config.CHROMA_PATH)
    if not root.exists():
        return 0
    changed = 0
    for p in [root, *root.rglob("*")]:
        try:
            want = 0o700 if p.is_dir() else 0o600
            if (p.stat().st_mode & 0o777) != want:
                os.chmod(p, want)
                changed += 1
        except OSError:
            continue
    return changed


class ChromaUnavailable(RuntimeError):
    """chromadb no está instalado (instalación sin el extra [rag])."""


RAG_UNAVAILABLE_RESULT = "índice no disponible; usa grep_code y read_file"
RAG_UNAVAILABLE_NOTE = "RAG no disponible: reinstala con [rag]"
_rag_unavailable_seen = False


def note_rag_unavailable() -> None:
    """La tool lo anota; el orquestador lo consume tras cada paso para avisar UNA vez en pantalla."""
    global _rag_unavailable_seen
    _rag_unavailable_seen = True


def consume_rag_unavailable() -> bool:
    global _rag_unavailable_seen
    seen, _rag_unavailable_seen = _rag_unavailable_seen, False
    return seen


def _import_chromadb():
    try:
        import chromadb  # import perezoso: solo si RAG está activo
    except ImportError as exc:
        source = install_source(getattr(config, "INSTALL_SOURCE", ""))
        raise ChromaUnavailable(
            "RAG_ENABLED=True pero chromadb no está instalado. Instala el extra rag: "
            f"uv tool install --reinstall '{DIST_NAME}[rag] @ {source}'"
        ) from exc
    return chromadb


def embedding_function(allow_download: bool = False):
    """La función ONNX local de Chroma, explícita y sin descargas salvo `allow_download`."""
    _import_chromadb()
    from chromadb.api.types import DefaultEmbeddingFunction

    class LocalEmbeddingFunction(DefaultEmbeddingFunction):
        """Misma ONNX MiniLM local y mismo nombre ("default") que la función por defecto; sin red."""

        def __init__(self, allow_download: bool = False) -> None:
            super().__init__()
            self._allow_download = allow_download

        def __call__(self, input):
            if not self._allow_download and not model_cached():
                raise RuntimeError(missing_model_message())
            return super().__call__(input)

        @staticmethod
        def build_from_config(config_: dict) -> "LocalEmbeddingFunction":
            return LocalEmbeddingFunction()

    return LocalEmbeddingFunction(allow_download=allow_download)


def get_client(allow_download: bool = False):
    """PersistentClient de ChromaDB sin telemetría, sobre `.chromadb` 0700. Requiere RAG_ENABLED."""
    if not config.RAG_ENABLED:
        raise NotImplementedError(
            "RAG desactivado. Pon RAG_ENABLED=True e instala chromadb (Nivel 4)."
        )
    chromadb = _import_chromadb()
    from chromadb.config import Settings

    from minka.core import metrics

    metrics.mkdir_private(Path(config.CHROMA_PATH))
    client = chromadb.PersistentClient(
        path=str(config.CHROMA_PATH), settings=Settings(anonymized_telemetry=False)
    )
    harden_chroma_dir(Path(config.CHROMA_PATH))
    return client
