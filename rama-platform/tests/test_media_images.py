from __future__ import annotations

import io

from PIL import Image
import pytest

from rama_server.v5.media import normalize_image_for_model


def test_native_raster_image_is_validated_and_preserved():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 12), (40, 80, 120)).save(buffer, format="PNG")
    original = buffer.getvalue()

    result = normalize_image_for_model(original, "photo.png", "image/png")

    assert result["status"] == "ok"
    assert result["mime_type"] == "image/png"
    assert result["converted"] is False
    assert result["data"] == original


def test_gif_is_normalized_to_a_static_bounded_jpeg():
    buffer = io.BytesIO()
    image = Image.new("RGB", (20, 12), (40, 80, 120))
    image.save(buffer, format="GIF")

    result = normalize_image_for_model(buffer.getvalue(), "animation.gif", "image/gif")

    assert result["status"] == "ok"
    assert result["mime_type"] == "image/jpeg"
    assert result["converted"] is True
    with Image.open(io.BytesIO(result["data"])) as converted:
        assert converted.format == "JPEG"
        assert converted.size == (20, 12)


def test_heic_is_normalized_to_jpeg_when_the_optional_decoder_is_installed():
    pillow_heif = pytest.importorskip("pillow_heif")
    pillow_heif.register_heif_opener()
    buffer = io.BytesIO()
    Image.new("RGB", (20, 12), (40, 80, 120)).save(buffer, format="HEIF")

    result = normalize_image_for_model(buffer.getvalue(), "photo.heic", "image/heic")

    assert result["status"] == "ok"
    assert result["mime_type"] == "image/jpeg"
    assert result["converted"] is True
    with Image.open(io.BytesIO(result["data"])) as converted:
        assert converted.format == "JPEG"
        assert converted.size == (20, 12)


def test_image_normalization_rejects_non_raster_formats():
    result = normalize_image_for_model(b"not an image", "payload.svg", "image/svg+xml")

    assert result["status"] == "error"
    assert "Unsupported image type" in result["error"]
