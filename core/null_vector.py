"""Stand-in for a ChromaDB collection when vector search is disabled (Render free tier).

Implements the collection methods JARVIS calls (add/upsert/query/get/delete/count/peek)
with chroma-shaped, empty results, so every consumer keeps working and simply finds nothing.
Retrieval is served by the SQLite FTS5 knowledge engine instead.
"""
from __future__ import annotations


class NullVectorCollection:
    available = False

    def __init__(self, name: str = "disabled") -> None:
        self.name = name

    def add(self, *args, **kwargs) -> None:
        return None

    upsert = update = add

    def delete(self, *args, **kwargs) -> None:
        return None

    def query(self, *args, **kwargs) -> dict:
        return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]], "embeddings": None}

    def get(self, *args, **kwargs) -> dict:
        return {"ids": [], "documents": [], "metadatas": [], "embeddings": None}

    peek = get

    def count(self) -> int:
        return 0
