"""Model management (administrators only). Fixes legacy issue where any member could load/unload models."""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
import httpx

from ..llm.backends import BACKEND_TYPES, build_backend, validate_backend_url
from ..llm.base import BackendError
from ..llm.base import ChatMessage, GenParams
from ..security import Principal, require_admin, require_verified
from ..provider_vault import InvalidToken, decrypt_provider_key, encrypt_provider_key

router = APIRouter(prefix="/api/models", tags=["models"])
log = logging.getLogger("rama.models")


class ActivateBody(BaseModel):
    backend: str = Field(max_length=32)
    config: dict[str, Any] = Field(default_factory=dict)
    save_as: str | None = Field(default=None, max_length=80)
    make_default: bool = False


class EmbedderBody(BaseModel):
    backend: str | None = Field(default=None, max_length=32)   # None disables a separate embedder
    config: dict[str, Any] = Field(default_factory=dict)


class ProviderCredentialBody(BaseModel):
    provider: str = Field(pattern=r"^(openai|anthropic|gemini)$")
    api_key: str = Field(min_length=1, max_length=500)
    base_url: str = Field(min_length=8, max_length=500)


class DiscoverBody(BaseModel):
    provider: str = Field(pattern=r"^(openai|anthropic|gemini)$")
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)


class LiveTestBody(BaseModel):
    backend: str = Field(pattern=r"^(openai|anthropic|gemini|ollama)$")
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=20000)
    system_instructions: str = Field(default="", max_length=8000)
    base_url: str | None = Field(default=None, max_length=500)
    generation: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=180, ge=5, le=3600)


def _provider_key(request: Request, user_id: str, provider: str) -> str | None:
    row = request.app.state.platform.get_provider_credential(user_id, provider)
    if not row:
        return None
    try:
        return decrypt_provider_key(request.app.state.settings.secret_key, row["encrypted_key"])
    except (InvalidToken, ValueError, UnicodeError):
        raise HTTPException(500, "Saved provider credential cannot be decrypted; remove it and save it again.") from None


@router.get("/credentials")
def provider_credentials(request: Request, p: Principal = Depends(require_admin)) -> list[dict]:
    return request.app.state.platform.list_provider_credentials(p.user_id)


@router.put("/credentials")
async def save_provider_credential(body: ProviderCredentialBody, request: Request,
                                   p: Principal = Depends(require_admin)) -> dict:
    try:
        base_url = validate_backend_url(body.base_url, request.app.state.settings.allowed_model_hosts)
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None
    api_key = body.api_key.strip()
    if not api_key:
        raise HTTPException(422, "API key cannot be blank.")
    encrypted = encrypt_provider_key(request.app.state.settings.secret_key, api_key)
    saved_result = request.app.state.platform.save_provider_credential(
        p.user_id, body.provider, base_url, encrypted, api_key[-4:])
    for profile in request.app.state.platform.list_profiles():
        if profile.get("owner_id") != p.user_id or profile.get("backend") != body.provider:
            continue
        config = dict(profile.get("config") or {})
        config.update(api_key=api_key, base_url=base_url)
        try:
            await request.app.state.models.warm_profile(
                str(profile["profile_id"]), body.provider, config)
        except BackendError as exc:
            # The credential has already rotated in the vault. Do not leave
            # an old client holding the previous secret if rebuilding with
            # the new key failed; force a clean reload on the next attempt.
            await request.app.state.models.remove_profile(str(profile["profile_id"]))
            saved_result.setdefault("warm_errors", []).append(str(exc))
    return saved_result


@router.delete("/credentials/{provider}")
async def remove_provider_credential(provider: str, request: Request,
                                     p: Principal = Depends(require_admin)) -> dict:
    if provider not in {"openai", "anthropic", "gemini"}:
        raise HTTPException(404, "Provider credential not found.")
    removed = request.app.state.platform.delete_provider_credential(p.user_id, provider)
    # A removed secret must stop being usable immediately, not merely disappear
    # from the vault while warmed HTTP clients retain it in memory.
    unloaded = 0
    for profile in request.app.state.platform.list_profiles():
        if profile.get("owner_id") != p.user_id or profile.get("backend") != provider:
            continue
        await request.app.state.models.remove_profile(str(profile["profile_id"]))
        unloaded += 1
    return {"removed": removed, "provider": provider, "unloaded_profiles": unloaded}


@router.post("/discover")
async def discover_provider_models(body: DiscoverBody, request: Request,
                                   p: Principal = Depends(require_admin)) -> list[dict]:
    key = (body.api_key or "").strip() or _provider_key(request, p.user_id, body.provider)
    if body.provider in {"anthropic", "gemini"} and not key:
        raise HTTPException(400, f"Save or enter your {body.provider.title()} API key first.")
    try:
        base = validate_backend_url(body.base_url, request.app.state.settings.allowed_model_hosts)
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None
    headers: dict[str, str] = {}
    if body.provider == "anthropic":
        headers = {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
        url, params = f"{base}/v1/models", {"limit": 1000}
    elif body.provider == "gemini":
        # Gemini's list endpoint uses the same `?key=` structure as its
        # documented REST URL. Keep the key server-side; it is never returned
        # to the browser or written to logs.
        gemini_base = base if base.endswith("/v1beta") else f"{base}/v1beta"
        url, params = f"{gemini_base}/models", {"key": key or ""}
    else:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        versioned = base if base.endswith("/v1") else f"{base}/v1"
        url, params = f"{versioned}/models", None
    try:
        raw: list[dict] = []
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10)) as client:
            page_token: str | None = None
            seen_tokens: set[str] = set()
            for _ in range(20 if body.provider == "gemini" else 1):
                page_params = dict(params or {})
                if page_token:
                    page_params["pageToken"] = page_token
                response = await client.get(url, headers=headers, params=page_params)
                if response.is_error:
                    try:
                        body_json = response.json()
                        detail = (body_json.get("error") or {}).get("message") or body_json.get("message")
                    except (ValueError, AttributeError):
                        detail = response.text[:300]
                    raise HTTPException(response.status_code,
                                        f"{body.provider.title()} HTTP {response.status_code}: {detail or 'request rejected'}")
                data = response.json()
                raw.extend(data.get("models", []) if body.provider == "gemini"
                           else data.get("data", data.get("models", [])))
                next_token = data.get("nextPageToken") if body.provider == "gemini" else None
                if not next_token or next_token in seen_tokens:
                    break
                seen_tokens.add(next_token)
                page_token = next_token
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"{body.provider.title()} model discovery failed: {exc}") from None
    out = []
    for model in raw:
        model_id = str(model.get("name") or model.get("id") or "").removeprefix("models/")
        if not model_id:
            continue
        methods = model.get("supportedGenerationMethods") or []
        if body.provider == "gemini" and methods and "generateContent" not in methods:
            continue
        if body.provider == "gemini" and any(x in model_id.lower() for x in ("tts", "audio", "embedding", "embed", "imagen", "image-generation")):
            continue
        out.append({"id": model_id, "name": model.get("displayName") or model.get("name") or model_id})
    return out


@router.get("/providers/health")
def provider_health(request: Request, p: Principal = Depends(require_admin)) -> dict:
    """Return safe provider-routing telemetry; never expose credentials or prompts."""
    manager = request.app.state.models
    registry = getattr(manager, "provider_registry", None)
    if registry is None:
        return {"providers": []}
    providers = []
    for provider in registry.providers():
        providers.append({
            "provider_id": provider.provider_id,
            "backend": str(provider.metadata.get("backend") or provider.backend.name),
            "model": provider.metadata.get("model"),
            "capabilities": sorted(provider.capabilities),
            "is_local": provider.is_local,
            "context_window": provider.context_window,
            "max_output_tokens": provider.max_output_tokens,
            "health": registry.health(provider.provider_id),
        })
    return {"providers": providers}


@router.post("/providers/{provider_id}/probe")
async def probe_provider(provider_id: str, request: Request,
                         p: Principal = Depends(require_admin)) -> dict:
    """Run an explicit health probe for one configured provider."""
    registry = getattr(request.app.state.models, "provider_registry", None)
    if registry is None or registry.get(provider_id) is None:
        raise HTTPException(404, "Provider not found.")
    return await registry.probe(provider_id)


@router.get("/status")
def status(request: Request, p: Principal = Depends(require_verified)) -> dict:
    st = request.app.state.models.status()
    if not p.is_admin:  # members see what's serving them, not paths/config
        return {k: st.get(k) for k in ("backend", "model", "loaded", "queue", "embeddings")}
    return {**st, "backend_types": list(BACKEND_TYPES), "allowed_hosts": request.app.state.settings.allowed_model_hosts}


@router.get("/options")
def model_options(request: Request, p: Principal = Depends(require_verified)) -> list[dict]:
    """Safe per-user model choices for chat; provider secrets/config never leave the server."""
    profiles = request.app.state.platform.list_profiles()
    if not p.is_admin:
        profiles = [profile for profile in profiles if profile.get("owner_id") == p.user_id]
    manager = request.app.state.models
    return [{
        "profile_id": str(profile["profile_id"]),
        "name": str(profile["name"]),
        "backend": str(profile["backend"]),
        "model": str((profile.get("config") or {}).get("model") or profile["backend"]),
        "loaded": manager.profile_loaded(str(profile["profile_id"])),
        "health": manager.profile_health(str(profile["profile_id"])),
        "locality": manager.profile_locality(str(profile["profile_id"])),
        "supports_images": bool((profile.get("config") or {}).get("supports_images", False)),
        "max_images_per_request": (profile.get("config") or {}).get("max_images_per_request"),
    } for profile in profiles]


@router.post("/activate")
async def activate(body: ActivateBody, request: Request, p: Principal = Depends(require_admin)) -> dict:
    config = dict(body.config)
    if body.backend in {"openai", "anthropic", "gemini"} and config.get("api_key"):
        try:
            base_url = validate_backend_url(
                str(config.get("base_url") or ""),
                request.app.state.settings.allowed_model_hosts)
        except BackendError as exc:
            raise HTTPException(400, str(exc)) from None
        config["api_key"] = str(config["api_key"]).strip()
        encrypted = encrypt_provider_key(request.app.state.settings.secret_key, config["api_key"])
        request.app.state.platform.save_provider_credential(
            p.user_id, body.backend, base_url, encrypted, config["api_key"][-4:])
        config["base_url"] = base_url
    if body.backend in {"openai", "anthropic", "gemini"} and not config.get("api_key"):
        saved = request.app.state.platform.get_provider_credential(p.user_id, body.backend)
        if saved:
            config["api_key"] = _provider_key(request, p.user_id, body.backend)
            config.setdefault("base_url", saved["base_url"])
    safe = {k: v for k, v in config.items() if k != "api_key"}
    profile_name = body.save_as or " · ".join(filter(None, [
        body.backend.title(), str(config.get("model") or "Default model")]))
    existing = next((profile for profile in request.app.state.platform.list_profiles()
                     if profile.get("owner_id") == p.user_id
                     and profile.get("backend") == body.backend
                     and profile.get("name") == profile_name), None)
    profile = request.app.state.platform.save_profile(
        profile_name, body.backend, safe, body.make_default,
        profile_id=existing.get("profile_id") if existing else None,
        owner_id=p.user_id)
    try:
        info = await request.app.state.models.warm_profile(profile["profile_id"], body.backend, config)
        if body.backend in {"openai", "anthropic", "gemini"}:
            for other in request.app.state.platform.list_profiles():
                if (other["profile_id"] == profile["profile_id"]
                        or other.get("owner_id") != p.user_id
                        or other.get("backend") != body.backend):
                    continue
                other_config = dict(other.get("config") or {})
                other_config["api_key"] = config["api_key"]
                other_config.setdefault("base_url", config.get("base_url"))
                try:
                    await request.app.state.models.warm_profile(
                        other["profile_id"], body.backend, other_config)
                except BackendError as exc:
                    log.warning("saved model profile %s failed to refresh: %s",
                                other["profile_id"], exc)
    except BackendError as exc:
        raise HTTPException(400, f"Could not load this model: {exc}") from None
    return {**info, "profile_id": profile["profile_id"], "name": profile["name"],
            "loaded": True, "fallback": False}


@router.post("/default")
async def activate_default(request: Request, p: Principal = Depends(require_admin)) -> dict:
    """Restore the platform's configured default Rama model."""
    config = dict(request.app.state.settings.section("model") or {})
    try:
        await request.app.state.models.activate_from_config(config)
    except BackendError as exc:
        raise HTTPException(400, f"Could not activate the configured Rama model: {exc}") from None
    return request.app.state.models.status()


@router.post("/test")
async def test(request: Request, p: Principal = Depends(require_admin)) -> dict:
    try:
        return await request.app.state.models.backend.health()
    except BackendError as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/live-test")
async def live_test(body: LiveTestBody, request: Request,
                    p: Principal = Depends(require_admin)) -> dict:
    """Run a short prompt against a chosen provider/model without activating it."""
    manager = request.app.state.models
    active = manager.status()
    same_active = active.get("backend") == body.backend and active.get("model") == body.model
    backend = manager.backend if same_active else None
    if backend is None:
        config: dict[str, Any] = {"model": body.model}
        if body.base_url:
            config["base_url"] = body.base_url
        saved = None
        if body.backend in {"openai", "anthropic", "gemini"}:
            saved = request.app.state.platform.get_provider_credential(p.user_id, body.backend)
            if saved:
                config["api_key"] = _provider_key(request, p.user_id, body.backend)
                config.setdefault("base_url", saved["base_url"])
            elif body.backend in {"anthropic", "gemini"}:
                raise HTTPException(400, f"Save a {body.backend.title()} credential before testing this model.")
        try:
            backend = build_backend(body.backend, config, request.app.state.settings.allowed_model_hosts,
                                    request.app.state.models.project_root)
        except BackendError as exc:
            raise HTTPException(400, str(exc)) from None
    assert backend is not None
    cancel = threading.Event()

    async def collect() -> str:
        chunks: list[str] = []
        size = 0
        messages = ([ChatMessage("system", body.system_instructions)]
                    if body.system_instructions.strip() else [])
        messages.append(ChatMessage("user", body.prompt))
        async for chunk in backend.stream(messages,
                                          GenParams.from_mapping(body.generation), cancel):
            if not chunk:
                continue
            remain = 400_000 - size
            if remain <= 0:
                cancel.set()
                break
            value = str(chunk)[:remain]
            chunks.append(value)
            size += len(value)
        return "".join(chunks)

    try:
        response = await asyncio.wait_for(collect(), timeout=body.timeout_seconds)
        return {"ok": True, "provider": body.backend, "model": body.model, "response": response}
    except TimeoutError:
        cancel.set()
        raise HTTPException(504, f"Model test timed out after {body.timeout_seconds} seconds.") from None
    except BackendError as exc:
        raise HTTPException(502, str(exc)) from None
    finally:
        if not same_active and backend is not None:
            await backend.close()


@router.get("/profiles")
def profiles(request: Request, p: Principal = Depends(require_admin)) -> list[dict]:
    manager = request.app.state.models
    return [{**profile, "loaded": manager.profile_loaded(str(profile["profile_id"]))}
            for profile in request.app.state.platform.list_profiles()]


@router.post("/profiles/{profile_id}/activate")
async def activate_profile(profile_id: str, request: Request, p: Principal = Depends(require_admin)) -> dict:
    prof = next((x for x in request.app.state.platform.list_profiles() if x["profile_id"] == profile_id), None)
    if not prof:
        raise HTTPException(404, "Profile not found.")
    config = dict(prof["config"])
    owner_id = prof.get("owner_id")
    if prof["backend"] in {"openai", "anthropic", "gemini"} and not config.get("api_key") and owner_id:
        saved = request.app.state.platform.get_provider_credential(owner_id, prof["backend"])
        if saved:
            config["api_key"] = _provider_key(request, owner_id, prof["backend"])
            config.setdefault("base_url", saved["base_url"])
    try:
        info = await request.app.state.models.warm_profile(profile_id, prof["backend"], config)
        return {**info, "profile_id": profile_id, "name": prof["name"],
                "loaded": True, "fallback": False}
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/profiles/{profile_id}")
async def delete_profile(profile_id: str, request: Request, p: Principal = Depends(require_admin)) -> dict:
    request.app.state.platform.delete_profile(profile_id)
    await request.app.state.models.remove_profile(profile_id)
    return {"deleted": profile_id}


@router.post("/embedder")
async def embedder(body: EmbedderBody, request: Request, p: Principal = Depends(require_admin)) -> dict:
    import asyncio
    mgr = request.app.state.models
    if not body.backend:
        mgr.set_embedder(None)
        return mgr.status()
    s = request.app.state.settings
    try:
        be = await asyncio.to_thread(build_backend, body.backend, body.config, s.allowed_model_hosts, s.project_root)
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None
    if not be.supports_embeddings:
        raise HTTPException(400, f"The {body.backend} backend does not provide embeddings.")
    try:
        await be.embed(["health check"])
    except BackendError as exc:
        raise HTTPException(400, f"Embedding test failed: {exc}") from None
    mgr.set_embedder(be)
    return mgr.status()


class DaemonBody(BaseModel):
    socket: str | None = Field(default=None, max_length=300)


@router.post("/daemon/connect")
async def daemon_connect(body: DaemonBody, request: Request,
                         p: Principal = Depends(require_admin)) -> dict:
    """Switch generation to the shared runtime daemon (must be serving)."""
    from ..llm.backends import DaemonBackend
    cfg: dict[str, Any] = {"backend": "daemon"}
    if body.socket:
        cfg["socket"] = body.socket
    probe = DaemonBackend(cfg.get("socket"), request.app.state.settings.project_root)
    health = await probe.health()
    if not health.get("ok"):
        raise HTTPException(400, f"Rama daemon not ready (status: {health.get('daemon') or 'offline'})")
    try:
        await request.app.state.models.activate_from_config(cfg)
        return request.app.state.models.status()
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/daemon/disconnect")
async def daemon_disconnect(request: Request,
                            p: Principal = Depends(require_admin)) -> dict:
    """Leave the daemon — engine slot goes empty (echo backend)."""
    try:
        await request.app.state.models.activate_from_config({"backend": "echo"})
        return request.app.state.models.status()
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None
