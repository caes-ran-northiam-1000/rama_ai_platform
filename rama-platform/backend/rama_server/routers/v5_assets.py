"""RG-D — permission-aware asset delivery.

GET /api/v5/assets/{asset_id}        -> original bytes (auth required)
GET /api/v5/assets/{asset_id}/meta   -> locator/provenance metadata
GET /api/v5/documents/{doc}/assets   -> asset list for a document

Authorization: every request requires a verified principal; asset
metadata/bytes are only served for documents inside collections the
caller can see (same visibility rules as knowledge retrieval). Bytes
are content-addressed and immutable; no filesystem paths exposed.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from ..security import Principal, require_verified

router = APIRouter()


def _store(request: Request):
    from ..v5.assets import AssetStore
    return AssetStore(request.app.state.settings.data_root)


def _doc_visible(request: Request, principal: Principal,
                 document_key: str) -> bool:
    """Asset is visible iff its document belongs to a collection the
    principal can see — same rule as text retrieval."""
    index = getattr(request.app.state, "index", None)
    if index is None:
        return True  # no index wired (tests) — auth still required
    try:
        doc = index.get_document(document_key)
    except Exception:  # noqa: BLE001
        doc = None
    if doc is None:
        return False
    visible = {c["collection_id"]
               for c in index.visible_collections(principal.user_id)}
    return doc.get("collection_id") in visible


def _asset_visible(request: Request, principal: Principal,
                   store, asset_id: str) -> bool:
    """Authorized iff AT LEAST ONE document association is visible to
    the principal — a shared asset never leaks through a hidden doc."""
    index = getattr(request.app.state, "index", None)
    if index is None:
        return True
    try:
        with closing(sqlite3.connect(store.path)) as c:
            keys = [r[0] for r in c.execute(
                "SELECT document_key FROM v5_asset_docs "
                "WHERE asset_id=?", (asset_id,)).fetchall()]
    except Exception:  # noqa: BLE001
        return False
    # capability-generated artifacts carry their owner in locator —
    # visible to that user only (unguessable id + verified principal)
    try:
        meta = store.meta(asset_id) or {}
        loc = meta.get("locator") or {}
        if isinstance(loc, str):
            loc = __import__("json").loads(loc)
        if loc.get("origin") == "capability" and \
                loc.get("owner") == principal.user_id:
            return True
    except Exception:  # noqa: BLE001
        pass
    if not keys:
        return False
    visible = {c["collection_id"]
               for c in index.visible_collections(principal.user_id)}
    for key in keys:
        try:
            doc = index.get_document(key)
        except Exception:  # noqa: BLE001
            doc = None
        if doc is not None and doc.get("collection_id") in visible:
            return True
    return False


@router.get("/api/v5/assets/{asset_id}")
def get_asset(asset_id: str, request: Request,
              p: Principal = Depends(require_verified)) -> Response:
    store = _store(request)
    meta = store.meta(asset_id)
    if meta is None:
        raise HTTPException(404, "Asset not found.")
    if not _asset_visible(request, p, store, asset_id):
        raise HTTPException(404, "Asset not found.")
    got = store.get_bytes(asset_id)
    if got is None:
        raise HTTPException(404, "Asset not found.")
    data, mt = got
    return Response(content=data, media_type=mt,
                    headers={"Cache-Control": "private, max-age=3600",
                             "X-Content-Type-Options": "nosniff"})


@router.get("/api/v5/artifacts")
def list_artifacts(request: Request, limit: int = 60,
                   p: Principal = Depends(require_verified)) -> dict:
    """Cross-thread object library feed: newest capability-produced
    assets owned by the caller (locator.owner == user_id)."""
    store = _store(request)
    items = store.recent(limit=min(limit, 200), owner=p.user_id)
    return {"artifacts": items, "count": len(items)}


@router.get("/api/v5/assets/{asset_id}/meta")
def get_asset_meta(asset_id: str, request: Request,
                   p: Principal = Depends(require_verified)) -> dict:
    store = _store(request)
    meta = store.meta(asset_id)
    if meta is None:
        raise HTTPException(404, "Asset not found.")
    if not _asset_visible(request, p, store, asset_id):
        raise HTTPException(404, "Asset not found.")
    return {**meta, "url": f"/api/v5/assets/{asset_id}"}


@router.get("/api/v5/documents/{document_key}/assets")
def list_document_assets(document_key: str, request: Request,
                         p: Principal = Depends(require_verified)                 ) -> dict:
    store = _store(request)
    if not _doc_visible(request, p, document_key):
        raise HTTPException(404, "Document not found.")
    assets = store.for_document(document_key)
    for a in assets:
        a["url"] = f"/api/v5/assets/{a['asset_id']}"
    return {"document_id": document_key, "assets": assets}


@router.post("/api/v5/tts")
def synthesize_speech(request: Request, body: dict,
                      p: Principal = Depends(require_verified)) -> dict:
    """On-demand TTS for UI read-aloud — Kokoro primary, espeak fallback.
    Returns the stored asset URL; client plays it as audio."""
    text = str((body or {}).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text required")
    if len(text) > 10_000:
        raise HTTPException(400, "text exceeds 10k chars")
    from ..v5 import capability_engines as ce
    ctx = {"settings": request.app.state.settings,
           "user_id": p.user_id,
           "tts": {"voice": str((body or {}).get("voice") or ""),
                   "speed": (body or {}).get("speed") or 1.0}}
    res = ce.execute_capability("audio.tts", ctx,
                                {"text": text,
                                 "caption": "Read aloud",
                                 "engine": str((body or {}).get("engine") or "")})
    if not res.get("ok"):
        raise HTTPException(503, res.get("error") or "TTS unavailable")
    return {"url": res["download_url"], "engine": res.get("engine"),
            "voice": res.get("voice"), "bytes": res.get("bytes")}


# Curated Piper voice catalog (id -> HF repo path under en/)
_PIPER_CATALOG = {
    "en_US-amy-low": "en/en_US/amy/low/en_US-amy-low",
    "en_US-amy-medium": "en/en_US/amy/medium/en_US-amy-medium",
    "en_US-hfc_female-medium": "en/en_US/hfc_female/medium/en_US-hfc_female-medium",
    "en_US-hfc_male-medium": "en/en_US/hfc_male/medium/en_US-hfc_male-medium",
    "en_US-lessac-low": "en/en_US/lessac/low/en_US-lessac-low",
    "en_US-lessac-medium": "en/en_US/lessac/medium/en_US-lessac-medium",
    "en_US-lessac-high": "en/en_US/lessac/high/en_US-lessac-high",
    "en_US-libritts_r-medium": "en/en_US/libritts_r/medium/en_US-libritts_r-medium",
    "en_US-norman-medium": "en/en_US/norman/medium/en_US-norman-medium",
    "en_US-joe-medium": "en/en_US/joe/medium/en_US-joe-medium",
    "en_US-kathleen-low": "en/en_US/kathleen/low/en_US-kathleen-low",
    "en_US-kristin-medium": "en/en_US/kristin/medium/en_US-kristin-medium",
    "en_GB-alba-medium": "en/en_GB/alba/medium/en_GB-alba-medium",
    "en_GB-cori-medium": "en/en_GB/cori/medium/en_GB-cori-medium",
    "en_GB-semaine-medium": "en/en_GB/semaine/medium/en_GB-semaine-medium",
}


@router.get("/api/v5/tts/voices")
def tts_voices(request: Request, engine: str = "",
               p: Principal = Depends(require_verified)) -> dict:
    """List voices for a TTS engine. Piper voices include `installed`
    and `downloadable` flags."""
    from ..v5 import capability_engines as ce
    eng = (engine or "").lower()
    if eng == "kokoro":
        return {"engine": "kokoro", "voices": [
            {"id": v, "label": v, "installed": True}
            for v in ce._KOKORO_VOICES]}
    if eng == "piper":
        base = Path(str(request.app.state.settings.raw.get("tts", {})
                        .get("piper_dir")
                        or Path(ce.__file__).resolve().parents[4]
                        / "models" / "piper"))
        voices = []
        for vid, repo_path in _PIPER_CATALOG.items():
            stem = vid
            voices.append({
                "id": vid, "label": vid.replace("en_US-", "US ")
                .replace("en_GB-", "UK ").replace("_", " "),
                "installed": (base / f"{stem}.onnx").exists(),
                "downloadable": True,
                "repo_path": repo_path})
        # also surface any installed voices not in the catalog
        for f in sorted(base.glob("*.onnx")):
            vid = f.stem
            if vid not in _PIPER_CATALOG:
                voices.append({"id": vid, "label": vid,
                               "installed": True, "downloadable": False})
        return {"engine": "piper", "voices": voices}
    if eng in ("macos", "say", "native"):
        import shutil
        import subprocess
        say = shutil.which("say")
        voices = []
        if say:
            try:
                out = subprocess.run([say, "-v", "?"],
                                     capture_output=True, timeout=15,
                                     text=True).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].startswith("en_"):
                        voices.append({"id": parts[0],
                                       "label": parts[0],
                                       "lang": parts[1],
                                       "installed": True})
            except Exception:
                pass
        return {"engine": "macos", "voices": voices}
    if eng == "espeak":
        return {"engine": "espeak", "voices": [
            {"id": v, "label": v, "installed": True}
            for v in ("en", "en-us", "en-gb", "en-sc", "en-au")]}
    return {"engine": eng, "voices": []}


@router.post("/api/v5/tts/voices/download")
def tts_voice_download(request: Request, body: dict,
                       p: Principal = Depends(require_verified)) -> dict:
    """Download a Piper voice model from the rhasspy/piper-voices HF repo."""
    vid = re.sub(r"[^A-Za-z0-9_-]", "",
                 str((body or {}).get("voice") or ""))
    repo_path = _PIPER_CATALOG.get(vid)
    if not repo_path:
        raise HTTPException(400, "unknown or non-downloadable voice")
    from ..v5 import capability_engines as ce
    cfg = getattr(getattr(request.app.state, "settings", None),
                  "raw", {}) or {}
    tts_cfg = cfg.get("tts") or {} if isinstance(cfg, dict) else {}
    base = Path(str(tts_cfg.get("piper_dir")
                    or Path(ce.__file__).resolve().parents[4]
                    / "models" / "piper"))
    base.mkdir(parents=True, exist_ok=True)
    try:
        from huggingface_hub import hf_hub_download
        import shutil
        for suffix in (".onnx", ".onnx.json"):
            src = hf_hub_download("rhasspy/piper-voices",
                                  f"{repo_path}{suffix}")
            shutil.copy(src, base / f"{vid}{suffix}")
    except Exception as exc:
        raise HTTPException(502, f"voice download failed: {exc}")
    return {"ok": True, "voice": vid}
