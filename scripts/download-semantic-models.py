"""Download only the pinned inference files, never the corpus or any credentials."""
from __future__ import annotations

import json
from pathlib import Path

from huggingface_hub import snapshot_download

MODELS = {
    "BAAI/bge-m3": "5617a9f61b028005a4858fdac845db406aefb181",
    "BAAI/bge-reranker-v2-m3": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
}

for name, revision in MODELS.items():
    location = snapshot_download(
        name,
        revision=revision,
        allow_patterns=["*.json", "*.bin", "*.safetensors", "*.model", "*.txt"],
        ignore_patterns=["onnx/*", "assets/*", "imgs/*"],
        max_workers=2,
    )
    print(json.dumps({"model": name, "revision": revision, "files": len(list(Path(location).rglob("*")))}, ensure_ascii=False), flush=True)
