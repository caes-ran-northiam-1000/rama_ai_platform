from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import httpx


class LocalVisionProvider:
    """Image question answering through a local llama.cpp OpenAI-compatible server."""

    def __init__(self, base_url: str, model: str, timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(timeout, connect=2))

    async def health(self) -> dict[str, Any]:
        try:
            response = await self.client.get("/health")
            response.raise_for_status()
            return {"ok": True, **response.json()}
        except (httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def analyze(self, image: bytes, mime_type: str, question: str) -> str:
        if not image:
            raise ValueError("Image is empty.")
        if not mime_type.startswith("image/"):
            raise ValueError("Unsupported image media type.")
        content = [
            {"type": "text", "text": question[:4000]},
            {"type": "image_url", "image_url": {
                "url": f"data:{mime_type};base64,{base64.b64encode(image).decode('ascii')}"}},
        ]
        response = await self.client.post("/v1/chat/completions", json={
            "model": self.model, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "max_tokens": 512,
        })
        response.raise_for_status()
        data = response.json()
        try:
            result = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("Vision server returned an invalid completion.") from exc
        if not isinstance(result, str) or not result.strip():
            raise ValueError("Vision server returned an empty completion.")
        return result.strip()

    async def analyze_path(self, path: Path, question: str) -> str:
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(path.suffix.lower())
        if not mime:
            raise ValueError("Unsupported image extension.")
        return await self.analyze(path.read_bytes(), mime, question)

    def info(self) -> dict[str, Any]:
        return {"backend": "local-vision", "model": self.model,
                "base_url": self.base_url, "loaded": True}

    async def close(self) -> None:
        await self.client.aclose()
