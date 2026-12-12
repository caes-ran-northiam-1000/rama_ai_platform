"""Universal capability registry + deterministic engines (Workstream A/B).

Three independent extensibility dimensions, kept decoupled:

- **intelligence** — which model/provider reasons (primary LLM, specialists)
- **execution** — which engine/library/runtime performs the work
- **modality/presentation** — which artifact types flow through shared
  contracts (blocks, AssetStore, /api/v5/assets/{id})

A capability declares: stable id, category, modality, engine identity,
availability probe, typed params (same schema language as chat_tools),
risk, and an executor returning a typed result. Adding a model/engine/
renderer never requires touching the others — new entries register here.

v1 ships deterministic engines only (no heavyweight models): chart spec
validation, mermaid passthrough, file generation -> AssetStore artifacts.
Generative engines (image gen, TTS, vision) register as *unavailable* so
discovery is honest — never fake success.
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Callable

# ---------------------------------------------------------------- registry


def _avail_always(_ctx) -> tuple[bool, str]:
    return True, "available"


def _unavailable(reason: str) -> Callable:
    def probe(_ctx) -> tuple[bool, str]:
        return False, reason
    return probe


# params use the chat_tools schema language; complex payloads arrive as
# JSON strings (``spec_json``/``content_json``) and are parsed+validated.
CAPABILITIES: dict[str, dict[str, Any]] = {}


def _reg(cap_id: str, **kw) -> None:
    CAPABILITIES[cap_id] = {"id": cap_id, "schema_version": "v5.capability/1",
                            **kw}


# ------------------------------------------------------- deterministic ---

_CHART_TYPES = {"bar", "line", "area", "pie", "scatter"}
_FILE_FORMATS = {"md", "txt", "csv", "json", "jsonl", "svg", "png"}
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_SPEC_CHARS = 60_000


def _exec_chart(ctx, args):
    try:
        spec = json.loads(args["spec_json"])
    except (KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"invalid chart spec JSON: {exc}"}
    if not isinstance(spec, dict):
        return {"ok": False, "error": "chart spec must be an object"}
    if spec.get("type") not in _CHART_TYPES:
        return {"ok": False,
                "error": f"chart type must be one of {sorted(_CHART_TYPES)}"}
    data = spec.get("data")
    if not isinstance(data, list) or not data or len(data) > 500:
        return {"ok": False, "error": "data must be a non-empty list (<=500 rows)"}
    series = spec.get("series")
    if not isinstance(series, list) or not series or len(series) > 8:
        return {"ok": False, "error": "series must be a non-empty list (<=8)"}
    return {"ok": True, "kind": "chart", "spec": spec,
            "render": "chart_block", "engine": "spec-validator"}


def _exec_mermaid(ctx, args):
    src = str(args.get("source") or "")
    if not src.strip():
        return {"ok": False, "error": "empty diagram source"}
    if len(src) > 20_000:
        return {"ok": False, "error": "diagram source exceeds 20k chars"}
    # cheap sanity: mermaid needs a diagram header keyword
    if not any(k in src for k in ("graph", "flowchart", "sequenceDiagram",
                                  "classDiagram", "stateDiagram", "erDiagram",
                                  "gantt", "pie", "mindmap", "timeline")):
        return {"ok": False, "error": "source lacks a mermaid diagram header"}
    return {"ok": True, "kind": "diagram", "format": "mermaid",
            "source": src, "render": "mermaid_block", "engine": "passthrough"}


def _pil_available(_ctx) -> bool:
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def _reportlab_available(_ctx) -> bool:
    try:
        import reportlab  # noqa: F401
        return True
    except ImportError:
        return False


def _openpyxl_available(_ctx) -> bool:
    try:
        import openpyxl  # noqa: F401
        return True
    except ImportError:
        return False


def _docx_available(_ctx) -> bool:
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


def _pptx_available(_ctx) -> bool:
    try:
        import pptx  # noqa: F401
        return True
    except ImportError:
        return False


def _matplotlib_available(_ctx) -> tuple[bool, str]:
    try:
        import matplotlib  # noqa: F401
        return True, "matplotlib"
    except ImportError:
        return False, "matplotlib not installed"


def _exec_plot(ctx, args):
    """ChartSpec -> real PNG via matplotlib (Agg, no display)."""
    try:
        spec = json.loads(args["spec_json"])
    except (KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"invalid chart spec JSON: {exc}"}
    ctype = spec.get("type")
    if ctype not in _CHART_TYPES:
        return {"ok": False, "error": f"unsupported chart type {ctype!r}"}
    data, series, x = spec.get("data") or [], spec.get("series") or [], \
        str(spec.get("x") or "")
    if not data or not series:
        return {"ok": False, "error": "chart requires data and series"}
    try:
        import io
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(7, 4), dpi=110)
        xs = [str(r.get(x) or i) for i, r in enumerate(data)]
        for s in series[:8]:
            key = str(s.get("key") or "")
            ys = [r.get(key) for r in data]
            if ctype == "bar":
                ax.bar(xs, [float(y or 0) for y in ys],
                       label=str(s.get("name") or key))
            elif ctype == "pie":
                ax.pie([float(y or 0) for y in ys],
                       labels=xs, labeldistance=None)
                break
            else:
                ax.plot(xs, [float(y or 0) for y in ys],
                        marker="o" if ctype == "scatter" else None,
                        label=str(s.get("name") or key))
        ax.set_title(str(spec.get("title") or "")[:120])
        if ctype != "pie":
            ax.legend(fontsize=8)
            if spec.get("x_label"):
                ax.set_xlabel(str(spec["x_label"]))
            if spec.get("y_label"):
                ax.set_ylabel(str(spec["y_label"]))
        buf = io.BytesIO()
        fig.tight_layout()
        fig.savefig(buf, format="png")
        plt.close(fig)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"plot render failed: {exc}"}
    png = buf.getvalue()
    if len(png) > 8 * 1024 * 1024:
        return {"ok": False, "error": "rendered plot exceeds 8 MB"}
    art = _store_artifact(ctx, png, "png",
                          f"{str(spec.get('title') or 'chart').lower()[:60]}.png",
                          caption=str(spec.get("title") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "image", "format": "png",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "matplotlib", "bytes": art["byte_size"]}


def _tts_binary(_ctx) -> str | None:
    import shutil
    for name in ("espeak-ng", "espeak"):
        p = shutil.which(name)
        if p:
            return p
    for p in ("/opt/homebrew/bin/espeak-ng", "/opt/homebrew/bin/espeak",
              "/usr/local/bin/espeak-ng", "/usr/bin/espeak"):
        if Path(p).exists():
            return p
    return None


def _tts_available(ctx) -> tuple[bool, str]:
    if _kokoro_paths(ctx):
        return True, "kokoro-82m q8 (af_heart)"
    if _piper_paths(ctx):
        return True, "piper en_US-amy-low"
    b = _tts_binary(ctx)
    return (True, f"espeak-ng ({b})") if b else \
        (False, "no TTS engines available")


_KOKORO_MODEL = None
_KOKORO_VOICE = "af_heart"  # American Female — single default voice
_KOKORO_VOICES = ("af_heart", "af_bella", "af_nicole", "af_sarah",
                  "af_sky", "af_kore", "am_adam", "am_michael")


def _kokoro_voice(requested: str) -> str:
    v = (requested or "").strip().lower()
    return v if v in _KOKORO_VOICES else _KOKORO_VOICE


def _kokoro_paths(ctx) -> tuple[str, str] | None:
    """Locate kokoro onnx model + voices bundle (config override, then
    repo models dir)."""
    cfg = getattr(getattr(ctx, "settings", None), "raw", {}) or {}
    tts = (cfg.get("tts") or {}) if isinstance(cfg, dict) else {}
    base = Path(str(tts.get("kokoro_dir") or
                    Path(__file__).resolve().parents[4] / "models" /
                    "kokoro"))
    model = base / "onnx_model_quantized.onnx"
    if not model.exists():
        model = base / "onnx_model.onnx"
    voices = base / "voices-v1.0.bin"
    return (str(model), str(voices)) if model.exists() and \
        voices.exists() else None


def _tts_kokoro(text: str, ctx, voice: str = "",
                speed: float = 1.0) -> bytes | None:
    """Kokoro-82M neural TTS -> 24kHz WAV bytes. Cached pipeline."""
    global _KOKORO_MODEL
    paths = _kokoro_paths(ctx)
    if not paths:
        return None
    try:
        if _KOKORO_MODEL is None:
            import os
            # Apple Silicon: CoreML EP uses GPU/ANE — much faster than CPU
            os.environ.setdefault("ONNX_PROVIDER",
                                  "CoreMLExecutionProvider")
            from kokoro_onnx import Kokoro
            _KOKORO_MODEL = Kokoro(paths[0], paths[1])
        import io
        import numpy as np
        import soundfile as sf
        audio_parts = []
        spd = max(0.5, min(2.0, float(speed or 1.0)))
        for item in _KOKORO_MODEL.create(
                text, voice=_kokoro_voice(voice), speed=spd,
                lang="en-us"):
            # yields vary across versions — keep float audio arrays only
            # (token arrays are int dtype; chunk shapes vary 1D/2D)
            cands = item if isinstance(item, (tuple, list)) else (item,)
            for c in cands:
                a = np.asarray(c)
                if a.dtype.kind == "f" and a.size > 1000:
                    audio_parts.append(a.reshape(-1))
                    break
        if not audio_parts:
            return None
        audio = np.concatenate(audio_parts) \
            if len(audio_parts) > 1 else audio_parts[0]
        buf = io.BytesIO()
        sf.write(buf, audio, 24000, format="WAV")
        return buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        import sys
        print(f"[tts] kokoro failed: {exc}", file=sys.stderr)
        return None


def _piper_paths(ctx, voice: str = "") -> tuple[str, str] | None:
    """Locate Piper voice model + config. `voice` is a voice id like
    'en_US-amy-low' (file stem under models/piper/)."""
    vid = re.sub(r"[^A-Za-z0-9_-]", "", str(voice or "")) or \
        "en_US-amy-low"
    cfg = getattr(getattr(ctx, "settings", None), "raw", {}) or {}
    tts = (cfg.get("tts") or {}) if isinstance(cfg, dict) else {}
    base = Path(str(tts.get("piper_dir") or
                    Path(__file__).resolve().parents[4] / "models" /
                    "piper"))
    model = base / f"{vid}.onnx"
    cfgj = base / f"{vid}.onnx.json"
    return (str(model), str(cfgj)) if model.exists() else None


def _tts_piper(text: str, ctx, voice: str = "") -> bytes | None:
    """Piper neural TTS -> WAV via `python -m piper`."""
    paths = _piper_paths(ctx, voice)
    if not paths:
        return None
    import subprocess
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "speech.wav"
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "piper",
                 "--model", paths[0], "--config", paths[1],
                 "--output_file", str(out)],
                input=text.encode(), capture_output=True, timeout=120)
        except (subprocess.TimeoutExpired, OSError):
            return None
        if proc.returncode != 0 or not out.exists():
            return None
        wav = out.read_bytes()
    return wav if wav[:4] == b"RIFF" else None


def _tts_macos(text: str, _ctx) -> bytes | None:
    """macOS `say` -> AIFF -> WAV via afconvert. System voices."""
    import shutil
    import subprocess
    import tempfile
    say = shutil.which("say")
    af = shutil.which("afconvert") or "/usr/bin/afconvert"
    if not say or not Path(af).exists():
        return None
    with tempfile.TemporaryDirectory() as td:
        aiff, wav = Path(td) / "speech.aiff", Path(td) / "speech.wav"
        try:
            subprocess.run([say, "-o", str(aiff), text],
                           capture_output=True, timeout=60)
            subprocess.run([af, "-f", "WAVE", "-d", "LEI16@22050",
                            str(aiff), str(wav)],
                           capture_output=True, timeout=30)
        except (subprocess.TimeoutExpired, OSError):
            return None
        if not wav.exists():
            return None
        data = wav.read_bytes()
    return data if data[:4] == b"RIFF" else None


def _tts_espeak(text: str, ctx, voice: str = "") -> bytes | None:
    """espeak-ng -> WAV. Last-resort robotic voice."""
    binary = _tts_binary(ctx)
    if not binary:
        return None
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "speech.wav"
        cmd = [binary, "-w", str(out)]
        if voice:
            cmd += ["-v", voice]
        cmd.append(text)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return None
        if proc.returncode != 0 or not out.exists():
            return None
        wav = out.read_bytes()
    return wav if wav[:4] == b"RIFF" else None


def _exec_tts(ctx, args):
    """text -> WAV. Primary: Kokoro neural TTS; fallback: espeak-ng."""
    text = str(args.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "empty text"}
    if len(text) > 10_000:
        return {"ok": False, "error": "text exceeds 10k chars"}
    wav = None
    engine = None
    _tts_pref = ctx.get("tts") if isinstance(ctx, dict) else None
    _tts_pref = _tts_pref if isinstance(_tts_pref, dict) else {}
    # User picks primary + fallback in Settings — no hidden progression.
    # want/fallback may come from args or ctx["tts"] (read-aloud, narration).
    want = str(args.get("engine")
               or _tts_pref.get("engine") or "").lower()
    fallback = str(args.get("fallback")
                   or _tts_pref.get("fallback") or "").lower()
    long_text = len(text) > 2000
    _all = ["kokoro", "piper", "macos", "espeak"]
    if want in _all:
        order = [want] + ([fallback] if fallback in _all
                          and fallback != want else [])
    elif fallback in _all:
        order = [fallback]
    else:
        # no explicit choice: sensible auto order (kokoro too slow long-form)
        order = (["piper", "macos", "kokoro", "espeak"] if long_text
                 else ["kokoro", "piper", "macos", "espeak"])
    import sys as _s
    for eng in order:
        if eng == "kokoro" and (want == "espeak" and long_text):
            continue  # espeak requested: keep it cheap on long text
        if eng == "kokoro" and long_text and want not in ("kokoro",):
            continue  # kokoro too slow for long text unless forced
        if eng == "kokoro":
            cand = _tts_kokoro(text, ctx,
                               voice=str(_tts_pref.get("voice") or ""),
                               speed=float(_tts_pref.get("speed") or 1.0))
            en = "kokoro-82m"
        elif eng == "piper":
            cand = _tts_piper(
                text, ctx,
                voice=str(_tts_pref.get("voice") or
                          args.get("voice") or ""))
            en = "piper"
        elif eng == "macos":
            cand = _tts_macos(text, ctx)
            en = "macos-say"
        else:
            cand = _tts_espeak(text, ctx,
                               voice=str(args.get("voice") or "")[:40])
            en = "espeak-ng"
        ok = bool(cand and cand[:4] == b"RIFF")
        print(f"[tts]   try {eng}: {'ok' if ok else 'fail'}",
              file=_s.stderr)
        if ok:
            wav, engine = cand, en
            break
    print(f"[tts] want={want or 'auto'} len={len(text)} "
          f"-> {engine or 'FAILED'}", file=_s.stderr)
    if wav is None:
        return {"ok": False,
                "error": "no TTS engine produced WAV output"}
    art = _store_artifact(ctx, wav, "wav",
                          "speech.wav",
                          caption=str(args.get("caption")
                                      or text[:80]))
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "audio", "format": "wav",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": engine, "bytes": art["byte_size"],
            "voice": (_kokoro_voice(str(_tts_pref.get("voice") or ""))
                      if engine == "kokoro-82m"
                      else (str(_tts_pref.get("voice") or
                                args.get("voice") or "en_US-amy-low"))
                      if engine == "piper"
                      else "macOS" if engine == "macos-say"
                      else None)}


_MELODIES = {
    # name -> [(midi_note, beats)] — midi 60 = middle C, 4/4 at 100bpm
    "twinkle": [(60, 1), (60, 1), (67, 1), (67, 1), (69, 1), (69, 1),
                (67, 2), (65, 1), (65, 1), (64, 1), (64, 1), (62, 1),
                (62, 2), (67, 1), (67, 1), (65, 1), (65, 1), (64, 1),
                (64, 2), (62, 1), (62, 1), (60, 1), (60, 1), (67, 1),
                (67, 1), (65, 1), (65, 1), (64, 2), (62, 1), (62, 1),
                (60, 2)],
    "scale": [(60, 1), (62, 1), (64, 1), (65, 1), (67, 1), (69, 1),
              (71, 1), (72, 2)],
    "ode": [(67, 1), (67, 1), (69, 1), (72, 1), (72, 1), (69, 1),
            (67, 1), (65, 1), (64, 1), (62, 1), (60, 2), (64, 1),
            (64, 1), (65, 1), (67, 1), (67, 1), (65, 1), (64, 2)],
}
_MELODY_ALIASES = {"twinkle": "twinkle", "twinkle twinkle": "twinkle",
                   "happy birthday": "ode", "ode to joy": "ode",
                   "ode": "ode", "scale": "scale", "major scale": "scale"}


def _exec_melody(ctx, args):
    """Note sequence -> WAV via sine+harmonic synth (stdlib only).

    args: melody=<name> picks a built-in tune; or notes=[[midi_or_hz,
    seconds], ...] for arbitrary sequences. Always available — pure
    Python DSP, no engine dependency.
    """
    import math
    import struct
    import wave
    import io

    notes = args.get("notes")
    seq = []
    if isinstance(notes, list) and notes:
        for n in notes[:64]:
            try:
                f, d = float(n[0]), float(n[1])
            except (TypeError, ValueError, IndexError):
                continue
            if f > 0 and d > 0:
                seq.append((f if f > 100 else 440.0 * 2 ** ((f - 69) / 12),
                            min(d, 4.0)))
    else:
        name = str(args.get("melody") or "twinkle").lower()
        key = next((k for k in _MELODY_ALIASES if k in name), "twinkle")
        seq = [(440.0 * 2 ** ((m - 69) / 12), b * 0.55)
               for m, b in _MELODIES[_MELODY_ALIASES[key]]]
    if not seq:
        return {"ok": False, "error": "no playable notes"}

    sr = 22050
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = bytearray()
        for freq, dur in seq:
            n = int(sr * dur)
            attack = int(sr * 0.008)
            for i in range(n):
                t = i / sr
                env = min(1.0, i / max(attack, 1)) * math.exp(-2.2 * t / dur)
                s = (math.sin(2 * math.pi * freq * t)
                     + 0.35 * math.sin(4 * math.pi * freq * t)
                     + 0.12 * math.sin(6 * math.pi * freq * t))
                frames += struct.pack("<h", int(9000 * env * s))
            # 40ms rest between notes
            frames += b"\x00\x00" * int(sr * 0.04)
        w.writeframes(bytes(frames))
    wav = buf.getvalue()
    art = _store_artifact(ctx, wav, "wav", "melody.wav",
                          caption=str(args.get("caption")
                                      or "Melody demonstration")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "audio", "format": "wav",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "sine-synth", "bytes": art["byte_size"],
            "notes": len(seq)}


_PY_TIMEOUT_S = 90
_MAX_CODE_CHARS = 20_000
_MAX_OUT_CHARS = 50_000


def _exec_python(ctx, args):
    """Isolated subprocess execution — process separation, scrubbed env,
    temp cwd, hard timeout. Honest scope: NOT container/namespace
    isolation; untrusted code gets no API-process access but shares the
    OS user. Documented limitation, upgrade path = worker container."""
    code = str(args.get("code") or "")
    if not code.strip():
        return {"ok": False, "error": "empty code"}
    if len(code) > _MAX_CODE_CHARS:
        return {"ok": False, "error": "code exceeds 20k chars"}
    import os
    import subprocess
    import tempfile
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": tempfile.gettempdir(),
           "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
           # persistent matplotlib cache — a fresh temp HOME would rebuild
           # the font cache on every run and blow the timeout
           "MPLCONFIGDIR": str(Path.home() / ".cache" / "matplotlib")}
    # strip anything credential-shaped defensively
    env = {k: v for k, v in env.items()
           if not any(t in k.upper() for t in
                      ("KEY", "SECRET", "TOKEN", "PASS"))}
    with tempfile.TemporaryDirectory() as td:
        script = Path(td) / "job.py"
        script.write_text(code)
        cmd = [sys.executable, "-I", str(script)]
        isolation = "subprocess+env-scrub (process-level, not container)"
        # macOS seatbelt: deny network egress, confine writes to the job
        # dir + temp + matplotlib cache. Falls back to plain subprocess
        # where sandbox-exec is unavailable.
        import shutil
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            mpl = str(Path.home() / ".cache" / "matplotlib")
            profile = (
                "(version 1)(allow default)"
                "(deny network*)"
                "(deny file-write*)"
                f'(allow file-write* (subpath "{td}")'
                ' (subpath "/tmp") (subpath "/private/tmp")'
                ' (subpath "/var/folders")'
                ' (literal "/dev/null") (literal "/dev/urandom")'
                f' (subpath "{mpl}"))')
            cmd = ["sandbox-exec", "-p", profile] + cmd
            isolation = "seatbelt: no network, writes confined (macOS)"
        try:
            proc = subprocess.run(
                cmd, cwd=td, env=env, capture_output=True,
                timeout=_PY_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"execution timed out "
                                          f"({_PY_TIMEOUT_S}s)"}
        except FileNotFoundError:
            return {"ok": False, "error": "python interpreter not found"}
        stdout = proc.stdout.decode("utf-8", "replace")[:_MAX_OUT_CHARS]
        stderr = proc.stderr.decode("utf-8", "replace")[:_MAX_OUT_CHARS]
        artifacts = []
        for f in sorted(Path(td).glob("*.png")) + \
                sorted(Path(td).glob("*.svg")) + \
                sorted(Path(td).glob("*.csv")) + \
                sorted(Path(td).glob("*.json"))[:20]:
            try:
                data = f.read_bytes()
                if len(data) > 8 * 1024 * 1024:
                    continue
                ext = f.suffix.lstrip(".")
                art = _store_artifact(ctx, data, ext, f.name,
                                      caption=f"compute output {f.name}")
                if art:
                    artifacts.append({"filename": f.name,
                                      "artifact_id": art["asset_id"],
                                      "download_url":
                                          f"/api/v5/assets/{art['asset_id']}",
                                      "bytes": art["byte_size"]})
            except OSError:
                continue
    ok = proc.returncode == 0
    return {"ok": ok, "kind": "compute",
            "exit_code": proc.returncode,
            "stdout": stdout, "stderr": stderr,
            "artifacts": artifacts,
            "engine": "python-sandbox",
            "isolation": isolation}


def _dot_binary(_ctx) -> str | None:
    import shutil
    p = shutil.which("dot")
    if p:
        return p
    for p in ("/opt/homebrew/bin/dot", "/usr/local/bin/dot", "/usr/bin/dot"):
        if Path(p).exists():
            return p
    return None


def _exec_graphviz(ctx, args):
    """DOT source -> SVG/PNG via graphviz `dot` subprocess."""
    src = str(args.get("source") or "")
    fmt = str(args.get("format") or "svg").lower()
    if fmt not in ("svg", "png"):
        return {"ok": False, "error": "format must be svg or png"}
    if not src.strip() or len(src) > 50_000:
        return {"ok": False, "error": "invalid DOT source"}
    binary = _dot_binary(ctx)
    if not binary:
        return {"ok": False, "error": "graphviz `dot` not installed"}
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / "in.dot"
        out = Path(td) / f"out.{fmt}"
        inp.write_text(src)
        try:
            proc = subprocess.run(
                [binary, f"-T{fmt}", "-o", str(out), str(inp)],
                capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "graphviz timed out"}
        if proc.returncode != 0 or not out.exists():
            return {"ok": False,
                    "error": f"dot failed: {proc.stderr.decode()[:200]}"}
        data = out.read_bytes()
    art = _store_artifact(ctx, data, fmt,
                          f"diagram.{fmt}",
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "image", "format": fmt,
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "graphviz", "bytes": art["byte_size"]}


def _exec_image_transform(ctx, args):
    """PIL ops on a stored asset: resize/convert/grayscale/thumbnail."""
    asset_id = str(args.get("asset_id") or "")
    op = str(args.get("operation") or "")
    if not asset_id or op not in ("resize", "thumbnail", "grayscale",
                                  "convert"):
        return {"ok": False,
                "error": "asset_id + operation (resize|thumbnail|"
                         "grayscale|convert) required"}
    try:
        from .assets import AssetStore
        store = AssetStore(ctx["settings"].data_root)
        got = store.get_bytes(asset_id)
        if got is None:
            return {"ok": False, "error": "asset not found"}
        data, _mt = got
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"asset read failed: {exc}"}
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        if op == "resize":
            w = min(int(args.get("width") or 0), 4096)
            h = min(int(args.get("height") or 0), 4096)
            if w <= 0 or h <= 0:
                return {"ok": False, "error": "resize needs width+height"}
            im = im.resize((w, h), Image.LANCZOS)
        elif op == "thumbnail":
            im.thumbnail((512, 512), Image.LANCZOS)
        elif op == "grayscale":
            im = im.convert("L")
        fmt = str(args.get("format") or "png").lower()
        if fmt not in ("png", "jpeg", "webp"):
            fmt = "png"
        buf = io.BytesIO()
        im.save(buf, format={"jpeg": "JPEG", "webp": "WEBP"}.get(fmt, "PNG"))
        out = buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"image op failed: {exc}"}
    ext = "jpg" if fmt == "jpeg" else fmt
    art = _store_artifact(ctx, out, ext, f"{op}-{asset_id[:8]}.{ext}",
                          caption=f"{op} of {asset_id}")
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "image", "format": ext,
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "pillow", "bytes": art["byte_size"]}


def _exec_pdf(ctx, args):
    """Markdown-ish text -> real PDF via reportlab (lightweight, pure py)."""
    text = str(args.get("content") or args.get("text") or "")
    if not text.strip():
        return {"ok": False, "error": "empty content"}
    if len(text) > 500_000:
        return {"ok": False, "error": "content exceeds 500k chars"}
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import (SimpleDocTemplate, Paragraph,
                                        Spacer)
        import io
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter,
                                title=str(args.get("title")
                                          or "Rama report")[:200])
        styles = getSampleStyleSheet()
        flow = []
        for para in text.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            style = styles["Heading1"] if para.startswith("# ") else \
                styles["Heading2"] if para.startswith("## ") else \
                styles["BodyText"]
            flow.append(Paragraph(para.lstrip("# ")[:4000], style))
            flow.append(Spacer(1, 6))
        doc.build(flow)
        pdf = buf.getvalue()
    except ImportError:
        return {"ok": False, "error": "reportlab not installed"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pdf render failed: {exc}"}
    art = _store_artifact(ctx, pdf, "pdf",
                          f"{str(args.get('filename') or 'report')[:80]}.pdf",
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "file", "format": "pdf",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "reportlab", "bytes": art["byte_size"]}


_PIPELINE = None
_PIPELINE_LOCK = None


def _image_model_dir(ctx) -> Path | None:
    """Locate a local text2image checkpoint (repo models/ first, then
    HF cache). Returns dir containing unet/config or None."""
    candidates = [
        ctx["settings"].project_root / "models" / "sd-turbo",
        Path.home() / ".cache" / "huggingface" / "hub"
        / "models--stabilityai--sd-turbo" / "snapshots",
    ]
    for c in candidates:
        if not c.exists():
            continue
        if c.name == "snapshots":
            snaps = sorted(c.iterdir())
            if snaps and (snaps[-1] / "model_index.json").exists():
                return snaps[-1]
        elif (c / "model_index.json").exists():
            return c
    return None


def _image_available(ctx) -> tuple[bool, str]:
    binary, model = _sd_cli_paths(ctx)
    if binary and model:
        return True, f"sd-turbo GGUF ({Path(model).name}) via sd.cpp"
    if _image_model_dir(ctx) is None:
        return False, "no local image model (models/sd-turbo missing)"
    try:
        import torch  # noqa: F401
        import diffusers  # noqa: F401
        return True, "sd-turbo (diffusers)"
    except ImportError as exc:
        return False, f"diffusers/torch missing: {exc}"


def _get_pipeline(ctx):
    global _PIPELINE, _PIPELINE_LOCK
    import threading
    if _PIPELINE_LOCK is None:
        _PIPELINE_LOCK = threading.Lock()
    with _PIPELINE_LOCK:
        if _PIPELINE is not None:
            return _PIPELINE
        import torch
        from diffusers import AutoPipelineForText2Image
        model_dir = _image_model_dir(ctx)
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        pipe = AutoPipelineForText2Image.from_pretrained(
            str(model_dir), torch_dtype=torch.float16
            if device == "mps" else torch.float32,
            safety_checker=None)
        pipe = pipe.to(device)
        _PIPELINE = pipe
        return pipe


def _sd_cli_paths(ctx) -> tuple[str | None, str | None]:
    """(sd-cli binary, gguf model) for the lightweight sd.cpp engine."""
    root = ctx["settings"].project_root
    binary = root / "libraries" / "sd.cpp" / "sd-cli"
    models = sorted((root / "models" / "sd-turbo-gguf").glob("*.gguf"))
    return (str(binary) if binary.exists() else None,
            str(models[-1]) if models else None)


def _img_size(args) -> int:
    """Output edge in px — default 240 for speed; 'size' arg overrides
    (240/256/320/384/512/768, clamped, multiple of 8 for latent compat)."""
    try:
        n = int(args.get("size") or 240)
    except (TypeError, ValueError):
        n = 240
    n = max(240, min(n, 768))
    return (n // 8) * 8


def _exec_image_gen_sdcpp(ctx, args):
    """prompt -> PNG via stable-diffusion.cpp sd-cli (Q4/Q8 GGUF,
    Metal/CPU). Subprocess-isolated from the API process."""
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt required"}
    binary, model = _sd_cli_paths(ctx)
    if not binary or not model:
        return {"ok": False, "error": "sd-cli or GGUF model missing"}
    import subprocess
    import tempfile
    steps = min(int(args.get("steps") or 4), 8)
    size = _img_size(args)
    with tempfile.TemporaryDirectory() as td:
        out_base = Path(td) / "img"
        try:
            proc = subprocess.run(
                [binary, "-m", model, "-p", prompt,
                 "-o", str(out_base), "--steps", str(steps),
                 "-W", str(size), "-H", str(size)],
                capture_output=True, timeout=600)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "sd-cli timed out (600s)"}
        pngs = sorted(Path(td).glob("img*.png"))
        if proc.returncode != 0 or not pngs:
            tail = (proc.stderr or proc.stdout).decode(
                "utf-8", "replace")[-300:]
            return {"ok": False, "error": f"sd-cli failed: {tail}"}
        png = pngs[0].read_bytes()
    fname = "".join(c if c.isalnum() or c in "-_ " else ""
                    for c in prompt)[:40].strip() or "image"
    art = _store_artifact(ctx, png, "png", f"{fname}.png",
                          caption=prompt[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "image", "format": "png",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "sd-turbo-gguf/sd.cpp", "bytes": art["byte_size"]}


def _exec_image_gen(ctx, args):
    """prompt -> image PNG. Prefers lightweight sd.cpp GGUF engine;
    falls back to diffusers pipeline when sd-cli/model absent."""
    binary, model = _sd_cli_paths(ctx)
    if binary and model:
        res = _exec_image_gen_sdcpp(ctx, args)
        if res.get("ok"):
            return res
        fb = _exec_image_gen_diffusers(ctx, args)
        if fb.get("ok"):
            fb["engine"] += " (sd.cpp fallback)"
        return fb
    return _exec_image_gen_diffusers(ctx, args)


def _exec_image_gen_diffusers(ctx, args):
    """prompt -> SD-Turbo PNG via diffusers (lazy model load, MPS/CPU)."""
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt required"}
    if len(prompt) > 2_000:
        return {"ok": False, "error": "prompt exceeds 2k chars"}
    model_dir = _image_model_dir(ctx)
    if model_dir is None:
        return {"ok": False,
                "error": "no local image model installed "
                         "(models/sd-turbo)"}
    try:
        import torch
        pipe = _get_pipeline(ctx)
        steps = min(int(args.get("steps") or 4), 8)
        with torch.inference_mode():
            out = pipe(prompt=prompt, num_inference_steps=steps,
                       guidance_scale=float(args.get("guidance") or 0.0),
                       width=_img_size(args), height=_img_size(args))
        img = out.images[0]
        import io
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"image generation failed: {exc}"}
    if len(png) > 16 * 1024 * 1024:
        return {"ok": False, "error": "generated image exceeds 16 MB"}
    fname = "".join(c if c.isalnum() or c in "-_ " else ""
                    for c in prompt)[:40].strip() or "image"
    art = _store_artifact(ctx, png, "png", f"{fname}.png",
                          caption=prompt[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "image", "format": "png",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "sd-turbo/diffusers", "bytes": art["byte_size"]}


def _exec_ocr(ctx, args):
    """Stored image asset -> tesseract OCR via media.py (ephemeral:
    extracted text is returned, not persisted unless caller saves it)."""
    asset_id = str(args.get("asset_id") or "")
    if not asset_id:
        return {"ok": False, "error": "asset_id required"}
    try:
        from .assets import AssetStore
        store = AssetStore(ctx["settings"].data_root)
        got = store.get_bytes(asset_id)
        if got is None:
            return {"ok": False, "error": "asset not found"}
        data, mt = got
        meta = store.meta(asset_id) or {}
        mt = mt or meta.get("media_type") or ""
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"asset read failed: {exc}"}
    ext = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(mt, ".png")
    try:
        from . import media
        res = media.ocr_image(data, f"{asset_id}{ext}")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"ocr failed: {exc}"}
    if res.get("status") == "unavailable" or res.get("error"):
        return {"ok": False,
                "error": res.get("error") or "OCR unavailable"}
    return {"ok": True, "kind": "ocr",
            "text": res.get("text") or "",
            "confidence": res.get("confidence"),
            "engine": res.get("engine") or "tesseract",
            "asset_id": asset_id, "persisted": False,
            "note": "extraction is ephemeral — not persisted"}


def _exec_xlsx(ctx, args):
    """JSON rows -> real .xlsx via openpyxl."""
    try:
        rows = json.loads(args.get("rows_json") or "[]")
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid rows_json: {exc}"}
    if not isinstance(rows, list) or not rows or len(rows) > 10_000:
        return {"ok": False, "error": "rows_json must be a non-empty list"}
    try:
        import io
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = str(args.get("sheet") or "Sheet1")[:31]
        header = list(rows[0].keys()) if isinstance(rows[0], dict) else None
        if header:
            ws.append(header)
            for r in rows:
                ws.append([r.get(h) for h in header])
        else:
            for r in rows:
                ws.append(r if isinstance(r, list) else [r])
        buf = io.BytesIO()
        wb.save(buf)
        data = buf.getvalue()
    except ImportError:
        return {"ok": False, "error": "openpyxl not installed"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"xlsx render failed: {exc}"}
    art = _store_artifact(ctx, data, "xlsx",
                          f"{str(args.get('filename') or 'data')[:80]}.xlsx",
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "file", "format": "xlsx",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "openpyxl", "bytes": art["byte_size"]}


def _exec_docx(ctx, args):
    """Markdown-ish text -> real .docx via python-docx."""
    text = str(args.get("content") or args.get("text") or "")
    if not text.strip():
        return {"ok": False, "error": "empty content"}
    if len(text) > 500_000:
        return {"ok": False, "error": "content exceeds 500k chars"}
    try:
        import io
        from docx import Document
        doc = Document()
        for block in text.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            if block.startswith("# "):
                doc.add_heading(block.lstrip("# ").strip(), level=1)
            elif block.startswith("## "):
                doc.add_heading(block.lstrip("# ").strip(), level=2)
            elif block.startswith("- ") or block.startswith("* "):
                for li in block.splitlines():
                    if li.strip().startswith(("- ", "* ")):
                        doc.add_paragraph(li.strip()[2:], style="List Bullet")
            else:
                doc.add_paragraph(block[:4000])
        buf = io.BytesIO()
        doc.save(buf)
        data = buf.getvalue()
    except ImportError:
        return {"ok": False, "error": "python-docx not installed"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"docx render failed: {exc}"}
    art = _store_artifact(ctx, data, "docx",
                          f"{str(args.get('filename') or 'document')[:80]}.docx",
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "file", "format": "docx",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "python-docx", "bytes": art["byte_size"]}


def _exec_transcribe(ctx, args):
    """base64 audio -> whisper.cpp transcript via media.py (ephemeral)."""
    import base64
    from . import media
    b64 = str(args.get("audio_b64") or "")
    if not b64:
        return {"ok": False, "error": "audio_b64 required"}
    max_encoded_bytes = 4 * ((media.MAX_UPLOAD_BYTES + 2) // 3)
    if len(b64) > max_encoded_bytes:
        return {"ok": False, "error": "audio exceeds 25 MB"}
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception:
        return {"ok": False, "error": "invalid base64 audio"}
    if len(data) > media.MAX_UPLOAD_BYTES:
        return {"ok": False, "error": "audio exceeds 25 MB"}
    filename = str(args.get("filename") or "audio.wav")[:120]
    try:
        res = media.transcribe_audio(data, filename)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"transcription failed: {exc}"}
    if res.get("status") in ("unavailable", "error") or res.get("error"):
        return {"ok": False,
                "error": res.get("error") or "STT unavailable"}
    return {"ok": True, "kind": "transcript",
            "text": res.get("transcript") or res.get("text") or "",
            "engine": res.get("engine") or "whisper.cpp",
            "model": res.get("model"),
            "segments": res.get("segments"),
            "persisted": False,
            "note": "transcription is ephemeral — not persisted"}


def _whisper_available(_ctx) -> tuple[bool, str]:
    """Use the same end-to-end readiness contract as media upload routing."""
    try:
        from . import media
        status = media._engine_status()
    except Exception as exc:  # noqa: BLE001 - discovery must stay available
        return False, f"local transcription readiness check failed: {type(exc).__name__}"
    if status.get("stt"):
        return True, "whisper.cpp + ffmpeg + configured model"
    if not status.get("stt_engine"):
        return False, "whisper.cpp, ffmpeg, and ffprobe are required"
    return False, "a local whisper.cpp model is required"


def _exec_pptx(ctx, args):
    """Markdown-ish text -> .pptx via python-pptx (## headings = slides)."""
    text = str(args.get("content") or args.get("text") or "")
    if not text.strip():
        return {"ok": False, "error": "empty content"}
    if len(text) > 500_000:
        return {"ok": False, "error": "content exceeds 500k chars"}
    try:
        import io
        from pptx import Presentation
        prs = Presentation()
        blank = prs.slide_layouts[1]
        sections = re.split(r"(?m)^##[ \t]+", text.strip())
        if len(sections) > 1:
            preamble = next(
                (line.strip().lstrip("# ").strip()
                 for line in sections[0].splitlines() if line.strip()), "")
            if preamble:
                prs.core_properties.title = preamble[:255]
            slides = sections[1:]
        else:
            slides = sections
        for i, chunk in enumerate(slides[:50]):
            lines = [line.strip() for line in chunk.splitlines()
                     if line.strip()]
            slide = prs.slides.add_slide(blank)
            slide.shapes.title.text = (lines[0].lstrip("# ")[:200]
                                       if lines else f"Slide {i + 1}")
            body = slide.placeholders[1].text_frame
            body.text = "\n".join(lines[1:6])[:2000]
        buf = io.BytesIO()
        prs.save(buf)
        data = buf.getvalue()
    except ImportError:
        return {"ok": False, "error": "python-pptx not installed"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pptx render failed: {exc}"}
    art = _store_artifact(ctx, data, "pptx",
                          f"{str(args.get('filename') or 'deck')[:80]}.pptx",
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "file", "format": "pptx",
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "engine": "python-pptx", "bytes": art["byte_size"]}


def _exec_file(ctx, args):
    fmt = str(args.get("format") or "").lower().lstrip(".")
    if fmt not in _FILE_FORMATS:
        return {"ok": False,
                "error": f"format must be one of {sorted(_FILE_FORMATS)}"}
    content = str(args.get("content") or "")
    if not content:
        return {"ok": False, "error": "empty content"}
    data = content.encode("utf-8")
    if len(data) > _MAX_FILE_BYTES:
        return {"ok": False, "error": "content exceeds 2 MB"}
    if fmt == "json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"invalid JSON: {exc}"}
    elif fmt == "jsonl":
        for i, line in enumerate(content.splitlines()):
            if line.strip():
                try:
                    json.loads(line)
                except json.JSONDecodeError as exc:
                    return {"ok": False,
                            "error": f"invalid JSONL line {i + 1}: {exc}"}
    if fmt == "svg":
        # sanitize: strip script/foreignObject/on* handlers before storing
        import re as _re
        if _re.search(r"<script|javascript:|on\w+\s*=|foreignObject",
                      content, _re.I):
            return {"ok": False,
                    "error": "SVG contains active content — rejected"}
    filename = str(args.get("filename") or f"artifact.{fmt}")[:120]
    art = _store_artifact(ctx, data, fmt, filename,
                          caption=str(args.get("caption") or "")[:200])
    if art is None:
        return {"ok": False, "error": "artifact storage unavailable"}
    return {"ok": True, "kind": "file", "format": fmt,
            "artifact_id": art["asset_id"],
            "download_url": f"/api/v5/assets/{art['asset_id']}",
            "filename": filename, "bytes": art["byte_size"],
            "engine": "file-writer"}


def _store_artifact(ctx, data: bytes, fmt: str, filename: str,
                    caption: str = "") -> dict | None:
    """Persist bytes through the canonical AssetStore — same store, same
    authorized /api/v5/assets/{id} delivery as every other asset."""
    try:
        from .assets import AssetStore, AssetRecord
        store = AssetStore(ctx["settings"].data_root)
        media = {"md": "text/markdown", "txt": "text/plain",
                 "csv": "text/csv", "json": "application/json",
                 "jsonl": "application/x-ndjson",
                 "svg": "image/svg+xml", "png": "image/png",
                 "wav": "audio/wav"}.get(
                     fmt, "application/octet-stream")
        rec = AssetRecord(
            asset_id=uuid.uuid4().hex[:24],
            content_hash=__import__("hashlib").sha256(data).hexdigest(),
            media_type=media, byte_size=len(data), kind="file",
            filename=filename, caption=caption or None,
            locator={"origin": "capability", "format": fmt,
                            "owner": ctx.get("user_id")})
        rec.payload = data
        store.put(rec, data,
                  document_key=f"capability/{ctx.get('user_id') or 'anon'}",
                  source_id=rec.asset_id)
        return rec.to_dict()
    except Exception:
        return None


# ------------------------------------------------------------------ reg ---

_reg("capability.list", category="meta", modality="none",
     description="List registered capabilities with live availability.",
     risk="read", params={}, availability=_avail_always,
     execute=lambda ctx, a: {"ok": True,
                             "capabilities": capability_listing(ctx),
                             "prompt_catalog": prompt_catalog(ctx)})

_reg("artifact.chart", category="visual", modality="chart",
     description="Validate and emit a chart spec (line/bar/area/pie/scatter) "
                 "for inline rendering.",
     risk="write", params={"spec_json": {"type": "str", "required": True}},
     availability=_avail_always, execute=_exec_chart)

_reg("artifact.diagram", category="visual", modality="diagram",
     description="Emit a Mermaid diagram source for inline rendering.",
     risk="write", params={"source": {"type": "str", "required": True}},
     availability=_avail_always, execute=_exec_mermaid)

_reg("artifact.plot", category="visual", modality="image",
     description="Render a chart spec to a real PNG via matplotlib and "
                 "persist it as an authorized artifact.",
     risk="write", params={"spec_json": {"type": "str", "required": True}},
     availability=_matplotlib_available, execute=_exec_plot)

_reg("artifact.file", category="document", modality="file",
     description="Generate a file artifact (md/txt/csv/json/jsonl/svg) "
                 "persisted to the asset store with a download URL.",
     risk="write",
     params={"format": {"type": "str", "required": True},
             "content": {"type": "str", "required": True},
             "filename": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=_avail_always, execute=_exec_file)

_reg("artifact.graphviz", category="visual", modality="diagram",
     description="Render DOT source to SVG/PNG via graphviz `dot`.",
     risk="write",
     params={"source": {"type": "str", "required": True},
             "format": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=lambda c: (True, "graphviz")
     if _dot_binary(c) else (False, "graphviz `dot` not installed"),
     execute=_exec_graphviz)

_reg("image.transform", category="image", modality="image",
     description="Pillow ops on a stored asset: resize/thumbnail/"
                 "grayscale/convert -> new artifact.",
     risk="write",
     params={"asset_id": {"type": "str", "required": True},
             "operation": {"type": "str", "required": True},
             "width": {"type": "int", "required": False},
             "height": {"type": "int", "required": False},
             "format": {"type": "str", "required": False}},
     availability=lambda c: (True, "pillow")
     if _pil_available(c) else (False, "pillow not installed"),
     execute=_exec_image_transform)

_reg("artifact.pdf", category="document", modality="file",
     description="Render markdown-ish text to a real PDF via reportlab.",
     risk="write",
     params={"content": {"type": "str", "required": True},
             "title": {"type": "str", "required": False},
             "filename": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=lambda c: (True, "reportlab")
     if _reportlab_available(c) else (False, "reportlab not installed"),
     execute=_exec_pdf)

_reg("image.ocr", category="vision", modality="text",
     description="OCR a stored image asset via tesseract; returns "
                 "extracted text + confidence (ephemeral, not persisted).",
     risk="read",
     params={"asset_id": {"type": "str", "required": True}},
     availability=lambda c: (True, "tesseract")
     if (__import__("shutil").which("tesseract")
         or Path("/opt/homebrew/bin/tesseract").exists())
     else (False, "tesseract not installed"),
     execute=_exec_ocr)

_reg("artifact.xlsx", category="document", modality="file",
     description="JSON rows -> real .xlsx workbook via openpyxl.",
     risk="write",
     params={"rows_json": {"type": "str", "required": True},
             "sheet": {"type": "str", "required": False},
             "filename": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=lambda c: (True, "openpyxl")
     if _openpyxl_available(c) else (False, "openpyxl not installed"),
     execute=_exec_xlsx)

_reg("artifact.docx", category="document", modality="file",
     description="Markdown-ish text -> real .docx via python-docx.",
     risk="write",
     params={"content": {"type": "str", "required": True},
             "filename": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=lambda c: (True, "python-docx")
     if _docx_available(c) else (False, "python-docx not installed"),
     execute=_exec_docx)

_reg("audio.transcribe", category="audio", modality="text",
     description="Transcribe base64 audio via local whisper.cpp; "
                 "returns transcript (ephemeral, not persisted).",
     risk="read",
     params={"audio_b64": {"type": "str", "required": True},
             "filename": {"type": "str", "required": False}},
     availability=_whisper_available,
     execute=_exec_transcribe)

_reg("artifact.pptx", category="document", modality="file",
     description="Markdown-ish text -> .pptx deck (headings -> slides) "
                 "via python-pptx.",
     risk="write",
     params={"content": {"type": "str", "required": True},
             "filename": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=lambda c: (True, "python-pptx")
     if _pptx_available(c) else (False, "python-pptx not installed"),
     execute=_exec_pptx)

_reg("compute.python", category="compute", modality="data",
     description="Run Python in an isolated subprocess (env-scrubbed, "
                 "temp cwd, 30s timeout); collects output artifacts.",
     risk="write", approval=True,
     params={"code": {"type": "str", "required": True}},
     availability=_avail_always, execute=_exec_python)

_reg("audio.tts", category="audio", modality="audio",
     description="Text-to-speech via local espeak-ng -> WAV artifact.",
     risk="write",
     params={"text": {"type": "str", "required": True},
             "voice": {"type": "str", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=_tts_available, execute=_exec_tts)

_reg("audio.melody", category="audio", modality="audio",
     description="Melody/tune synthesis -> WAV artifact (sine+harmonic, "
                 "built-in tunes or arbitrary note lists).",
     risk="write",
     params={"melody": {"type": "str", "required": False},
             "notes": {"type": "list", "required": False},
             "caption": {"type": "str", "required": False}},
     availability=_avail_always, execute=_exec_melody)

_reg("image.generate", category="generation", modality="image",
     description="Text-to-image via local SD-Turbo (diffusers, lazy "
                 "load, MPS/CPU) -> PNG artifact.",
     risk="write",
     params={"prompt": {"type": "str", "required": True},
             "steps": {"type": "int", "required": False},
             "size": {"type": "int", "required": False},
             "guidance": {"type": "num", "required": False}},
     availability=_image_available, execute=_exec_image_gen)

_VLM = {}


def _vlm_model(ctx):
    """Lazy local VLM for image captioning — BLIP-base (~1 GB,
    models/blip-caption), native transformers 5.x support."""
    if "pipe" in _VLM:
        return _VLM["pipe"]
    from pathlib import Path
    mdir = Path(ctx["settings"].project_root) / "models" / "blip-caption"
    if not (mdir / "config.json").exists():
        return None
    try:
        import torch
        from transformers import BlipForConditionalGeneration, BlipProcessor
        dtype = torch.float16 if torch.backends.mps.is_available() else None
        pipe = BlipForConditionalGeneration.from_pretrained(
            str(mdir), dtype=dtype).eval()
        proc = BlipProcessor.from_pretrained(str(mdir))
        dev = "mps" if torch.backends.mps.is_available() else "cpu"
        _VLM.update(pipe=pipe.to(dev), proc=proc, dev=dev, torch=torch)
        return _VLM["pipe"]
    except Exception:  # noqa: BLE001
        return None


def _exec_image_analyze(ctx, args):
    """asset_id -> caption/description via local BLIP VLM."""
    asset_id = str(args.get("asset_id") or "")
    if not asset_id:
        return {"ok": False, "error": "asset_id required"}
    try:
        from .assets import AssetStore
        store = AssetStore(ctx["settings"].data_root)
        got = store.get_bytes(asset_id)
        if got is None:
            return {"ok": False, "error": "asset not found"}
        data, _mt = got
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"asset read failed: {exc}"}
    pipe = _vlm_model(ctx)
    if pipe is None:
        return {"ok": False,
                "error": "VLM weights missing (models/blip-caption)"}
    try:
        import io
        from PIL import Image
        task = str(args.get("task") or "caption")
        im = Image.open(io.BytesIO(data)).convert("RGB")
        torch = _VLM["torch"]
        inputs = _VLM["proc"](im, return_tensors="pt").to(_VLM["dev"])
        with torch.no_grad():
            ids = pipe.generate(**inputs, max_new_tokens=80)
            text = _VLM["proc"].decode(ids[0], skip_special_tokens=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"VLM failed: {exc}"}
    return {"ok": True, "kind": "text", "engine": "blip-caption",
            "text": text, "asset_id": asset_id, "task": task}


# generative/perceptual engines — registered for discovery, honestly
# unavailable until a real engine is provisioned (no fake success)
def _vlm_available(ctx) -> tuple[bool, str]:
    mdir = Path(ctx["settings"].project_root) / "models" / "blip-caption"
    if not (mdir / "config.json").exists():
        return False, "models/blip-caption missing"
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True, "blip-caption (local VLM)"
    except ImportError as exc:
        return False, f"transformers/torch missing: {exc}"


_reg("image.analyze", category="perception", modality="image",
     description="Image captioning/description via local Florence-2 "
                 "VLM on stored assets.",
     risk="read",
     params={"asset_id": {"type": "str", "required": True},
             "task": {"type": "str", "required": False}},
     availability=_vlm_available, execute=_exec_image_analyze)


def capability_listing(ctx=None) -> list[dict]:
    out = []
    for cap in CAPABILITIES.values():
        try:
            avail, why = cap["availability"](ctx) if ctx else (True, "")
        except Exception:
            avail, why = False, "probe failed"
        out.append({"id": cap["id"], "category": cap["category"],
                    "modality": cap["modality"],
                    "description": cap["description"],
                    "risk": cap["risk"], "available": avail,
                    "reason": None if avail else why})
    return out


def prompt_catalog(ctx=None) -> list[dict]:
    """Treatise §2.12 — tool descriptions ARE prompts. Compact spec the
    orchestrator/model can reason over when driving capability selection:
    id, one-line description, params (name/type/required), modality,
    availability. Excludes meta capabilities."""
    out = []
    for cap in CAPABILITIES.values():
        if cap["category"] == "meta":
            continue
        try:
            avail, _why = (cap["availability"](ctx)
                           if ctx else (True, ""))
        except Exception:
            avail = False
        params = {k: {"type": v.get("type", "str"),
                      "required": bool(v.get("required"))}
                  for k, v in (cap.get("params") or {}).items()}
        out.append({"id": cap["id"],
                    "description": cap["description"],
                    "modality": cap["modality"],
                    "params": params, "available": avail})
    return out


def _err(code: str, msg: str) -> dict:
    return {"ok": False, "error": msg, "code": code}


def execute_capability(cap_id: str, ctx: dict, args: dict) -> dict:
    """Execute a registered capability. Failures carry a structured
    `code` (unknown|unavailable|invalid_params|timeout|denied|engine)
    so callers/frontend can render specific recovery UI."""
    cap = CAPABILITIES.get(cap_id)
    if cap is None:
        return _err("unknown", f"unknown capability '{cap_id}'")
    avail, why = cap["availability"](ctx)
    if not avail:
        return _err("unavailable", f"{cap_id} unavailable: {why}")
    try:
        res = cap["execute"](ctx, args or {})
    except Exception as exc:  # noqa: BLE001
        return _err("engine", f"{cap_id} failed: {exc}")
    if isinstance(res, dict) and res.get("ok") is False:
        msg = str(res.get("error") or "")
        code = ("timeout" if "timed out" in msg or "timeout" in msg
                else "invalid_params" if "required" in msg
                or "invalid" in msg.lower() else "engine")
        res.setdefault("code", code)
    # dual-channel result (Treatise §2.5): `model_summary` is the compact
    # text an LLM can reason over; the rest of the payload is the
    # UI-facing block data. Additive — existing consumers unaffected.
    if isinstance(res, dict) and res.get("ok"):
        kind = res.get("kind") or cap_id.split(".")[-1]
        eng = res.get("engine") or cap_id
        art = res.get("artifact_id") or ""
        if res.get("kind") == "text" and res.get("text"):
            res["model_summary"] = str(res["text"])[:500]
        else:
            res["model_summary"] = (
                f"{cap_id} completed via {eng}: {kind} artifact"
                + (f" {art}" if art else ""))[:500]
    return res
