from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import urlparse

from ..settings import Settings


def vision_server_command(settings: Settings) -> list[str]:
    """Build the llama-server command for the configured local vision model."""
    server_bin = shutil.which("llama-server")
    if not server_bin:
        raise FileNotFoundError("llama-server was not found on PATH")
    if not settings.vision_model_path or not Path(settings.vision_model_path).is_file():
        raise FileNotFoundError(f"vision model not found: {settings.vision_model_path}")
    if not settings.vision_projector_path or not Path(settings.vision_projector_path).is_file():
        raise FileNotFoundError(f"vision projector not found: {settings.vision_projector_path}")
    vision_url = getattr(settings, "vision_url", "http://127.0.0.1:8080")
    host = "::1" if urlparse(vision_url).hostname == "::1" else "127.0.0.1"
    return [
        server_bin,
        "-m", str(settings.vision_model_path),
        "--mmproj", str(settings.vision_projector_path),
        "--image-min-tokens", "64",
        "--image-max-tokens", "64",
        "--host", host,
        "--port", str(settings.vision_port),
        "--ctx-size", "2048",
        "--n-predict", "512",
    ]
