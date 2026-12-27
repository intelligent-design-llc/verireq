"""Optional local embeddings for near-duplicate detection.

The model is not imported, downloaded, or run unless VERIREQ_EMBEDDINGS is
set. A download happens only when VERIREQ_EMBEDDINGS_DOWNLOAD is also set,
or when the image was built with the model already on disk. Otherwise the
wording comparison in consistency.py stands on its own.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_NAME = "all-MiniLM-L6-v2"

_model = None
_failed = False


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "on", "yes"}


def configured() -> bool:
    from .sandbox import enabled as sandbox_enabled

    if sandbox_enabled():
        return False
    return _flag("VERIREQ_EMBEDDINGS")


def download_allowed() -> bool:
    return _flag("VERIREQ_EMBEDDINGS_DOWNLOAD")


def library_installed() -> bool:
    return importlib.util.find_spec("sentence_transformers") is not None


def _cache_roots() -> list[Path]:
    roots = []
    for key in ("VERIREQ_EMBEDDINGS_PATH", "SENTENCE_TRANSFORMERS_HOME", "HF_HOME"):
        raw = os.environ.get(key, "").strip()
        if raw and "\x00" not in raw:
            roots.append(Path(raw).expanduser())
    roots.append(Path.home() / ".cache" / "huggingface")
    roots.append(Path.home() / ".cache" / "torch" / "sentence_transformers")
    return roots


def weights_on_disk() -> bool:
    """True when a local snapshot is already present. Does not contact the network."""
    folder_names = ("all-MiniLM-L6-v2", "models--sentence-transformers--all-MiniLM-L6-v2")
    for root in _cache_roots():
        if not root.is_dir():
            continue
        candidates = [root / name for name in folder_names]
        candidates += [root / "hub" / name for name in folder_names]
        for candidate in candidates:
            if not candidate.is_dir():
                continue
            if (candidate / "config.json").is_file() or (candidate / "modules.json").is_file():
                return True
            for config in candidate.glob("snapshots/*/config.json"):
                if config.is_file():
                    return True
    return False


def public_status() -> dict:
    ready = configured() and library_installed() and (weights_on_disk() or download_allowed())
    return {
        "enabled": ready,
        "configured": configured(),
        "model": MODEL_NAME if configured() else "",
    }


def embed(texts: list[str]) -> list[list[float]] | None:
    """Return one vector per text, or None when the local model is not in use.

    None means the caller keeps the wording comparison. Requirement text is
    not logged and is not sent anywhere by this function unless a download
    was explicitly allowed and the weights are not on disk yet.
    """
    if not configured() or not texts:
        return None
    model = _load()
    if model is None:
        return None
    try:
        vectors = model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
    except Exception:
        return None
    return [[float(x) for x in row] for row in vectors]


def _load():
    global _model, _failed
    if _failed:
        return None
    if _model is not None:
        return _model
    if not library_installed():
        _failed = True
        return None
    local_only = not download_allowed()
    if local_only and not weights_on_disk():
        _failed = True
        return None
    try:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_ID, local_files_only=local_only)
    except TypeError:
        try:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer(MODEL_ID)
        except Exception:
            _failed = True
            return None
    except Exception:
        _failed = True
        return None
    return _model


def reset() -> None:
    """Drop the cached model. Tests use this after changing environment flags."""
    global _model, _failed
    _model = None
    _failed = False
