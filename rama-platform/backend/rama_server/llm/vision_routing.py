from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .capabilities import model_adapter_supports


@dataclass(frozen=True)
class ImageRoute:
    path: str
    reason: str


def select_image_path(chat_model: dict[str, Any], attachments: list[Any],
                      config: dict[str, Any], helper_healthy: bool) -> ImageRoute:
    maximum = int(chat_model.get("max_images_per_request") or 4)
    if len(attachments) > maximum:
        return ImageRoute("unsupported_too_many", f"This model accepts at most {maximum} images per request.")
    vision = config.get("vision") if isinstance(config.get("vision"), dict) else {}
    if model_adapter_supports(chat_model, "vision") and vision.get("native_enabled", True):
        return ImageRoute("native", "The selected chat model will receive the image directly.")
    helper = vision.get("helper_model_id")
    if helper and helper_healthy:
        return ImageRoute("helper", "A configured local vision helper will describe the image.")
    return ImageRoute("preview", "No available image-capable chat model or local helper is configured.")
