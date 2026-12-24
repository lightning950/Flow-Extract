"""
Embedder interface with two implementations:
- LocalMiniLM: sentence-transformers/all-MiniLM-L6-v2 (384d, dev & eval)
- GeminiEmbedder: gemini-embedding-001 (768d MRL, production; zero torch dependency)
"""

from __future__ import annotations

import os
import threading
from typing import Optional, Protocol

LOCAL_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
LOCAL_DIMENSIONS = 384

GEMINI_EMBED_MODEL = os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
GEMINI_EMBED_DIM = 768

_LOCK = threading.Lock()
_LOCAL_SINGLETON: Optional["LocalMiniLM"] = None
_GEMINI_SINGLETON: Optional["GeminiEmbedder"] = None


class Embedder(Protocol):
    model_name: str
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class LocalMiniLM:
    model_name = LOCAL_MODEL_NAME
    dimensions = LOCAL_DIMENSIONS

    def __init__(self) -> None:
        self._model = None

    def _ensure_model(self):
        if self._model is None:
            from langchain_huggingface import HuggingFaceEmbeddings

            self._model = HuggingFaceEmbeddings(model_name=self.model_name)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._ensure_model().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._ensure_model().embed_query(text)


class GeminiEmbedder:
    model_name = GEMINI_EMBED_MODEL
    dimensions = GEMINI_EMBED_DIM

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        import time
        from google.genai import types
        import extract

        if extract.client is None:
            raise RuntimeError("Missing GOOGLE_API_KEY or GEMINI_API_KEY for GeminiEmbedder.")
        out: list[list[float]] = []
        batch_size = 50
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            for attempt in range(3):
                try:
                    resp = extract.client.models.embed_content(
                        model=self.model_name,
                        contents=batch,
                        config=types.EmbedContentConfig(output_dimensionality=self.dimensions),
                    )
                    out.extend(list(e.values) for e in resp.embeddings)
                    break
                except Exception as exc:
                    if ("429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc)) and attempt < 2:
                        time.sleep(50 if attempt == 0 else 65)
                        continue
                    raise
        return out

    def embed_query(self, text: str) -> list[float]:
        vecs = self.embed_documents([text])
        return vecs[0] if vecs else []


def get_embedder(kind: Optional[str] = None) -> Embedder:
    global _LOCAL_SINGLETON, _GEMINI_SINGLETON
    choice = (
        kind
        or os.environ.get("EMBEDDER_BACKEND")
        or ("gemini" if os.environ.get("STORAGE_BACKEND") == "postgres" else "local")
    ).strip().lower()

    with _LOCK:
        if choice == "gemini":
            if _GEMINI_SINGLETON is None:
                _GEMINI_SINGLETON = GeminiEmbedder()
            return _GEMINI_SINGLETON
        if _LOCAL_SINGLETON is None:
            _LOCAL_SINGLETON = LocalMiniLM()
        return _LOCAL_SINGLETON
