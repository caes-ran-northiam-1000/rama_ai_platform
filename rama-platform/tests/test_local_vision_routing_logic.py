from rama_server.llm.vision_routing import select_image_path


def test_native_route_requires_explicit_capability_and_can_be_disabled():
    attachments = [{"name": "photo.png"}]
    config = {"vision": {"native_enabled": True, "helper_model_id": "smol"}}
    assert select_image_path(
        {"backend": "openai", "supports_images": True},
        attachments, config, True,
    ).path == "native"
    config["vision"]["native_enabled"] = False
    assert select_image_path(
        {"backend": "openai", "supports_images": True},
        attachments, config, True,
    ).path == "helper"


def test_native_image_capability_reads_shared_saved_profile_contract():
    profile = {"backend": "openai", "config": {"supports_images": True}}
    config = {"vision": {"native_enabled": True, "helper_model_id": "smol"}}
    assert select_image_path(profile, [{"name": "photo.png"}], config, False).path == "native"


def test_helper_preview_count_limit_and_missing_or_unhealthy_helper():
    attachments = [{"name": "one.png"}]
    assert select_image_path({"supports_images": False}, attachments,
                             {"vision": {"helper_model_id": "smol"}}, True).path == "helper"
    assert select_image_path({"supports_images": False}, attachments,
                             {"vision": {"helper_model_id": "smol"}}, False).path == "preview"
    assert select_image_path({"supports_images": False}, attachments,
                             {"vision": {}}, True).path == "preview"
    assert select_image_path({"supports_images": False, "max_images_per_request": 1},
                             attachments * 2, {"vision": {}}, False).path == "unsupported_too_many"
