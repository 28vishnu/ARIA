from __future__ import annotations

from core import paths as _paths
import json
from pathlib import Path
from typing import Any, Dict

KNOWLEDGE_DIR = _paths.knowledge_dir()
VECTOR_DIR = _paths.vector_dir()

_collection = None


def _get_collection():
    """Lazily open the Chroma collection (KI-013: chromadb is optional and must not break imports)."""
    global _collection
    if _collection is None:
        import chromadb  # optional dependency (requirements-optional.txt)

        _collection = chromadb.PersistentClient(path=str(VECTOR_DIR)).get_or_create_collection(name="aria_knowledge")
    return _collection


def sync_file_to_vector_db(file_path: str) -> bool:
    """Read a saved JSON knowledge file and upsert its content into ChromaDB."""
    try:
        path = Path(file_path)
        if not path.exists():
            return False

        with open(path, "r", encoding="utf-8") as f:
            record: Dict[str, Any] = json.load(f)

        category = record.get("category", "general")
        data_payload = record.get("data", {})
        
        # Build text string for embedding
        doc_text = f"Category: {category} | Summary: {json.dumps(data_payload)}"
        doc_id = f"{category}_{path.stem}"

        _get_collection().upsert(
            documents=[doc_text],
            metadatas=[{"category": category, "source": str(path)}],
            ids=[doc_id]
        )
        return True
    except Exception as e:
        print(f"[VectorEmbedder Error]: {e}")
        return False
