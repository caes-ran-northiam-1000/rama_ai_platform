# The Read-Aloud Process — Full Report

How Rama's text-to-speech read-aloud feature was debugged, redesigned, and
stabilized: every problem encountered, its root cause, and the fix that
resolved it. Covers the backend TTS engine chain, the `/api/v5/tts`
endpoint, the chunked client playback pipeline, the settings UI, and the
macOS notification issue.

Branch: `athena` · Backend: `:8798` · Frontend: Vite `:5173`

---

## 1. Architecture overview

```
User clicks speaker button (message actions or Settings test)
        │
        ▼
Message.tsx readAloud()  →  thin wrapper
        │
        ▼
ttsBus.playTts(text, prefs)   ← ROOT PROCESS, lives outside React —
  │                             survives page navigation/unmounts
  ├─ ttsChunks(content)        → ~160-char sentence chunks (~10s speech)
  ├─ ramaApi.tts(chunk, voice, engine, fallback) per chunk
  │     └─ POST /api/v5/tts    → execute_capability("audio.tts")
  │           └─ _exec_tts()   → user-selected primary → fallback ONLY
  │                 ├─ kokoro-82m  (CoreML EP, quantized ONNX)
  │                 ├─ piper       (en_US-* ONNX voices, models/piper/)
  │                 ├─ macos-say   (say → AIFF → afconvert → WAV)
  │                 └─ espeak-ng   (user-selectable, no auto fallback)
  │           └─ _store_artifact → /api/v5/assets/{id}
  └─ Web Audio API: decodeAudioData + BufferSource scheduled back-to-back
        on ONE AudioContext → single media session, gapless playback
```

Key files:

| Layer | File |
|---|---|
| Engine chain | `backend/rama_server/v5/capability_engines.py` (`_exec_tts`, `_tts_kokoro`, `_tts_piper`, `_tts_macos`, `_tts_espeak`) |
| HTTP endpoints | `backend/rama_server/routers/v5_assets.py` (`/api/v5/tts`, `/api/v5/tts/voices`, `/api/v5/tts/voices/download`) |
| Root playback | `frontend/src/lib/ttsBus.ts` (`playTts`, `ttsBus`, `ttsChunks`) |
| Client wrapper | `frontend/src/components/chat/Message.tsx` (`readAloud`) |
| Top-bar stop | `frontend/src/components/layout/TopBar.tsx` (`TtsStopButton`) |
| Settings UI | `frontend/src/components/settings/SettingsPage.tsx` (`TtsSettings`) |
| API adapter | `frontend/src/lib/api/ramaAdapter.ts` (`tts`, `ttsVoices`, `ttsVoiceDownload`) |
| Prefs | `frontend/src/types/index.ts` (`Prefs.ttsEngine/ttsFallback/ttsVoice`) |

---

## 2. Problems encountered and how each was solved

### 2.1 Browser `speechSynthesis` used instead of server TTS

**Symptom:** "Read aloud" played the macOS system voice, never Kokoro.

**Root cause:** the message-menu item called `speechSynthesis.speak()`
directly — it never touched the server.

**Fix:** added `POST /api/v5/tts` (Kokoro primary, espeak fallback) and
pointed the button at it; browser speech kept only as last-resort
fallback. Commit `e6f1402c`.

### 2.2 Kokoro silently fell back / quantized model dtype error

**Symptom:** `audio.tts` always returned `engine: espeak-ng`.

**Root causes (three stacked bugs):**
1. `onnx-community/Kokoro-82M-v1.0-ONNX` quantized model threw
   `INVALID_ARGUMENT: tensor(int32) expected tensor(float)` — a
   `kokoro-onnx` 0.4.7 package bug feeding `speed` as int32.
2. Patched site-packages dtype; then `create()` yield shape differed
   by version.
3. Model path off-by-one (`parents[3]` vs `parents[4]`).

**Fix:** patched `kokoro_onnx` speed dtype, handle both yield shapes,
correct repo-root path. Commit `75957fbb`.

### 2.3 Read-aloud timed out → robot voice

**Symptom:** Kokoro took 8–23s; the client timeout fired first and fell
back to `speechSynthesis`.

**Fix:** raised the TTS call timeout to 90s. Commit `3a341f75`.
(Later made moot by chunking — no single call processes the whole
answer anymore.)

### 2.4 Ellipsis menu phantom activation + styling

**Symptoms:** clicking "More actions" auto-fired a menu item (often
"Read aloud"); menu looked unstyled.

**What happened:**
- Controlled `open`/`onOpenChange` fought Radix state → uncontrolled
  (`9492f07f`).
- `DropdownMenu.Item`s were wrapped in plain `<div>`s, breaking Radix
  collection semantics → direct children via `Fragment` (`73668247`).
- CSS targeted `button` but Radix items render `div[role="menuitem"]`
  → role-based selectors (`3a341f75`).
- **The phantom clicks turned out to be the Devin browser preview's
  element-capture tool dispatching synthetic clicks** — confirmed by
  the user. The Radix menu was fine; a `usePopover` rewrite was tried
  and reverted (`1e3790fe`/`a60e50eb`).

### 2.5 Read-aloud button UX

- Removed "Read aloud" from the ⋯ menu; added a speaker toggle button
  in message actions (`1771d962`).
- Replaced the "Message N" branch label with the button (`2eb7d290`).
- Equalizer-bars loading animation → shared spinner; then made
  loading **cancellable** via `ttsCancelRef` (`1a16d84d`, `57e57698`).

### 2.6 `NotAllowedError` — no audio at all

**Symptom:** after chunked synthesis, `audio.play()` rejected —
autoplay policy. The preview iframe lacks `allow="autoplay"` and the
click's transient activation expired during ~10s synthesis.

**Fix evolution:**
1. Muted-autoplay then unmute — insufficient.
2. **Silent-WAV unlock**: a persistent `Audio` element played a
   generated silent WAV *inside the click gesture*, then was reused
   for every chunk (`9094009f`).
3. **"Boop" before narration**: the unlock WAV was 8-bit PCM where
   silence = `128`, not `0` — zero-filled data was a full-scale square
   wave. Fixed by filling with `128` (`2c51a5b7`).
4. **Superseded entirely** by the AudioContext rewrite (§2.10) — the
   unlock element is no longer needed.

### 2.7 Kokoro concat crash on long answers

**Symptom:** `[tts] kokoro failed: all the input array dimensions
except for the concatenation axis must match` — every long answer fell
through the chain; calls took 292–329s (past the 90s client timeout).

**Root cause:** Kokoro's chunked `create()` yields mixed shapes
(`(1,N)` vs `(N,)`), and the candidate-pick could grab the int token
array instead of float audio.

**Fix:** keep only `dtype.kind == "f"` arrays with `size > 1000`,
`reshape(-1)` each, then `np.concatenate`. Commit `c6528403`.

### 2.8 TTS too slow — Kokoro minutes per chunk

**Symptom:** ~380-char chunks took **57–91s each** on the server;
read-aloud appeared frozen.

**Fixes:**
- Switched Kokoro to the **quantized** model and enabled the
  **CoreML execution provider** (`ONNX_PROVIDER=CoreMLExecutionProvider`
  before session creation) — Apple GPU/ANE, ~11.6s cold vs minutes.
- Chunk size reduced to ~160 chars (~10s speech).
- Read-aloud chunks route to **Piper** (~1–3s each); Kokoro stays for
  short single-shot TTS. Long text (>2000 chars) prefers Piper.
- Commit `c6528403`, `69a8bc0c`.

### 2.9 Double-fetch bug — every chunk synthesized twice

**Symptom:** server log showed parallel `/api/v5/tts` calls.

**Root cause:** the prefetch promise (`ahead`) was fired but never
awaited — each iteration called `fetchAt(i)` fresh *and* left an
orphaned `fetchAt(i+1)` in flight.

**Fix:** proper pipelining — `pending` holds the next chunk's promise;
each iteration awaits it, then fires the following one. Commit
`69a8bc0c`.

### 2.10 macOS Now-Playing notification spam every ~8s

**Symptom:** a media notification appeared/disappeared every chunk —
each `player.src = url` swap registered as a new track.

**Fix:** replaced the `HTMLAudioElement` src-swapping with the **Web
Audio API** — one `AudioContext`, each chunk WAV fetched →
`decodeAudioData` → `BufferSourceNode` scheduled at `nextT` (gapless).
Single media session, no per-chunk notifications, and gapless playback.
Commit `22663543`.

### 2.13 Playback died on page navigation

**Symptom:** read-aloud was owned by `ChatMessageView` — switching to
Shelf/Sources or starting other work risked killing narration.

**Fix:** moved the entire pipeline into `lib/ttsBus.ts` as
`playTts()` — a root process outside React. It owns the `AudioContext`,
chunk loop, cancel flag, and a `generation` counter guarding against
stale runs. `Message.readAloud` is a thin wrapper; the top-bar stop
and message button both call `ttsBus.stop()`. Commit `793fbb6e`.

### 2.11 "Every voice plays a few seconds then gets replaced by ng"

**Symptom:** first chunk played in the selected voice, then a robotic
voice took over.

**Root cause:** one failed chunk fetch/play aborted the whole loop →
`fallbackSpeak()` → browser `speechSynthesis` (the "ng" robot).

**Fix:** failed chunks **skip ahead**; browser fallback only fires if
*every* chunk fails. Commit `901da993`.

### 2.12 espeak-ng disable → re-enable as user-selectable

User asked to disable espeak entirely, then later requested it back as
a *user-selected* engine with no automatic progression.

**Final model:** Settings stores `ttsEngine` (primary),
`ttsFallback` (or `none`), `ttsVoice`. The backend tries **only**
primary → fallback — no hidden hierarchy. Commit `41f3c558` (disable),
`22663543` (full settings + espeak restored).

---

## 3. Key code

### 3.1 Engine selection — `_exec_tts` (`capability_engines.py`)

```python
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
    order = (["piper", "macos", "kokoro", "espeak"] if long_text
             else ["kokoro", "piper", "macos", "espeak"])

import sys as _s
for eng in order:
    if eng == "kokoro":
        cand = _tts_kokoro(text, ctx,
                           voice=str(_tts_pref.get("voice") or ""),
                           speed=float(_tts_pref.get("speed") or 1.0))
        en = "kokoro-82m"
    elif eng == "piper":
        cand = _tts_piper(text, ctx,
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
```

### 3.2 Kokoro CoreML + float-only concat (`_tts_kokoro`)

```python
if _KOKORO_MODEL is None:
    import os
    os.environ.setdefault("ONNX_PROVIDER",
                          "CoreMLExecutionProvider")  # Apple GPU/ANE
    from kokoro_onnx import Kokoro
    _KOKORO_MODEL = Kokoro(paths[0], paths[1])
...
audio_parts = []
for item in _KOKORO_MODEL.create(text, voice=_kokoro_voice(voice),
                                 speed=spd, lang="en-us"):
    cands = item if isinstance(item, (tuple, list)) else (item,)
    for c in cands:
        a = np.asarray(c)
        # token arrays are int dtype; chunk shapes vary 1D/2D —
        # float-only + ravel fixes the concatenate crash
        if a.dtype.kind == "f" and a.size > 1000:
            audio_parts.append(a.reshape(-1))
            break
audio = np.concatenate(audio_parts) \
    if len(audio_parts) > 1 else audio_parts[0]
```

### 3.3 macOS `say` fallback (`_tts_macos`)

```python
def _tts_macos(text: str, _ctx) -> bytes | None:
    say = shutil.which("say")
    af = shutil.which("afconvert") or "/usr/bin/afconvert"
    if not say or not Path(af).exists():
        return None
    with tempfile.TemporaryDirectory() as td:
        aiff, wav = Path(td) / "speech.aiff", Path(td) / "speech.wav"
        subprocess.run([say, "-o", str(aiff), text],
                       capture_output=True, timeout=60)
        subprocess.run([af, "-f", "WAVE", "-d", "LEI16@22050",
                        str(aiff), str(wav)],
                       capture_output=True, timeout=30)
        data = wav.read_bytes() if wav.exists() else b""
    return data if data[:4] == b"RIFF" else None
```

### 3.4 Piper voice selection (`_piper_paths` / `_tts_piper`)

```python
def _piper_paths(ctx, voice: str = "") -> tuple[str, str] | None:
    vid = re.sub(r"[^A-Za-z0-9_-]", "", str(voice or "")) or \
        "en_US-amy-low"
    base = Path(... / "models" / "piper")
    model = base / f"{vid}.onnx"
    cfgj = base / f"{vid}.onnx.json"
    return (str(model), str(cfgj)) if model.exists() else None
```

Voices download on demand from `rhasspy/piper-voices` (HF) via
`POST /api/v5/tts/voices/download`; catalog in `_PIPER_CATALOG`
(`v5_assets.py`) — 15 voices across US/UK, low/medium/high quality.

### 3.5 Chunked root playback — `ttsBus.ts` (`playTts`)

The whole pipeline lives in `lib/ttsBus.ts` **outside React**, so it
survives page navigation and component unmounts:

```ts
export function ttsChunks(t: string): string[] {
  const parts = t.match(/[^.!?]+[.!?]+["'""')\]]*\s*|[^.!?]+$/g) ?? [t]
  const out: string[] = []
  let cur = ''
  for (const p of parts) {
    if (cur && cur.length + p.length > 160) { out.push(cur.trim()); cur = p }
    else cur += p
  }
  if (cur.trim()) out.push(cur.trim())
  return out.filter(Boolean)
}
```

```ts
export async function playTts(text: string, prefs: TtsPrefs = {}): Promise<void> {
  stopPlayback()                    // kill any previous run
  const gen = ++generation          // stale-run guard
  cancelFlag = false
  const chunks = ttsChunks(text)
  if (!chunks.length) return

  const AC = window.AudioContext ?? window.webkitAudioContext
  const ctx = new AC()
  actx = ctx
  void ctx.resume().catch(() => {})
  nextT = ctx.currentTime + 0.1
  nodes = []

  const alive = () => gen === generation && !cancelFlag
  const fetchAt = (i: number) =>
    ramaApi.tts(chunks[i], prefs.voice || undefined, undefined,
                prefs.engine, prefs.fallback || undefined)
      .then(r => r.url)
  const schedule = async (url: string) => {
    const buf = await (await fetch(url)).arrayBuffer()
    const audio = await ctx.decodeAudioData(buf)
    const src = ctx.createBufferSource()
    src.buffer = audio
    src.connect(ctx.destination)
    const when = Math.max(ctx.currentTime + 0.05, nextT)
    src.start(when)
    nextT = when + audio.duration
    nodes.push(src)
    return audio.duration
  }

  let pending: Promise<string> | null = fetchAt(0)
  let failures = 0
  let started = false
  try {
    for (let i = 0; i < chunks.length && alive(); i++) {
      let url: string | null = null
      try { url = await pending! } catch { url = null }
      pending = i + 1 < chunks.length ? fetchAt(i + 1) : null
      if (!alive()) break
      if (!url) { failures++; continue }        // skip bad chunk
      try {
        await schedule(url)
        failures = 0
        if (!started) { started = true; setPlaying(true) }
      } catch {
        failures++
        if (failures >= chunks.length) break
      }
    }
    const remainMs = Math.max(0, (nextT - ctx.currentTime) * 1000)
    if (remainMs > 0 && alive()) {
      await new Promise(r => setTimeout(r, remainMs + 150))
    }
  } finally {
    if (gen === generation) {
      nodes = []; actx = null
      void ctx.close().catch(() => {})
      setPlaying(false)
    }
  }
  if (failures >= chunks.length && chunks.length) {
    throw new Error('all TTS chunks failed')
  }
}
```

`Message.readAloud` is now a thin wrapper — toggle calls
`ttsBus.stop()`; start calls `playTts(content, prefs)` and only uses
`speechSynthesis` if *every* chunk fails:

```ts
const readAloud = () => {
  if (ttsState !== 'idle' || ttsBus.isPlaying() || speechSynthesis.speaking) {
    ttsBus.stop()
    speechSynthesis.cancel()
    setTtsState('idle')
    return
  }
  setTtsState('loading')
  void playTts(content, {
    voice: app.prefs.ttsVoice || undefined,
    engine: app.prefs.ttsEngine,
    fallback: app.prefs.ttsFallback === 'none' ? undefined : app.prefs.ttsFallback,
  }).then(() => setTtsState('idle'))
    .catch(e => { setTtsState('idle'); app.showToast(...); fallbackSpeak() })
}
```

### 3.6 Global stop — `ttsBus.ts` + `TopBar.tsx`

```ts
export const ttsBus = {
  stop() {
    stopPlayback()   // halts scheduled buffers + closes AudioContext
    if ('speechSynthesis' in window) speechSynthesis.cancel()
    setPlaying(false)
  },
  isPlaying: () => playing,
  setPlaying,
  subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
}
// TopBar TtsStopButton renders only while useTtsPlaying() is true —
// one click stops narration from any page.
  subscribe(fn) { ... },
}
```

`TtsStopButton` renders before `NotificationBell` only while
`useTtsPlaying()` is true — one click halts scheduled buffers.

### 3.7 Settings — `TtsSettings` (`SettingsPage.tsx`)

- Primary engine segmented control: Kokoro / Piper / Native / eSpeak
- Fallback engine segmented control: None + same four (primary disabled)
- Voice `<select>` populated by `GET /api/v5/tts/voices?engine=…`
- Piper "Download voices" `<select>` → `POST /api/v5/tts/voices/download`
- "Test" button → `POST /api/v5/tts` with current engine/fallback/voice,
  plays the returned asset URL, reports `engine` used
- Persisted via `a.setPref('ttsEngine' | 'ttsFallback' | 'ttsVoice', …)`

### 3.8 Voice catalog endpoint — `v5_assets.py`

```python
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
```

`GET /api/v5/tts/voices?engine=kokoro|piper|macos|espeak` returns
`{id, label, installed, downloadable, lang?}` per voice; macOS voices
come from `say -v ?` filtered to `en_*`. `POST /api/v5/tts/voices/download`
fetches `.onnx` + `.onnx.json` from HF into `models/piper/`.

---

## 4. Engine chain summary

| Engine | Voice | Speed | Quality | Notes |
|---|---|---|---|---|
| `kokoro-82m` | `af_heart` (+7 more Kokoro ids) | ~10s/chunk (CoreML) | Best | Quantized ONNX, 88MB |
| `piper` | `en_US-amy-low` (+14 downloadable) | ~1–3s/chunk | Good | 63MB/voice, `models/piper/` |
| `macos-say` | system voices | fast | Decent | `say`→`afconvert` |
| `espeak-ng` | `en`, `en-us`, `en-gb`, … | fastest | Robotic | binary fallback |

Selection rules (`_exec_tts`):

- `engine`/`fallback` args or `ctx["tts"]` → **only** primary→fallback tried.
- No explicit choice → auto order: `kokoro,piper,macos,espeak` short;
  `piper,macos,kokoro,espeak` long (>2000 chars, Kokoro too slow).
- Every result reports real `engine` + `voice` in provenance.

## 5. Debugging trail (server log)

```
[tts]   try piper: ok
[tts] want=piper len=121 -> piper-en_US-amy-low
[tts]   try kokoro: ok
[tts] want=kokoro len=119 -> kokoro-82m
```

Slow-request warnings appear as `http.slow` events with `duration_ms`
for `/api/v5/tts` — the 57–91s chunk calls were the diagnostic that
exposed the Kokoro-on-CPU bottleneck.

## 6. Known limitations / follow-ups

- **Auto-narration blocks** (the "Narrated answer" artifact generated
  during chat streaming) still use the auto chain — plumbing
  `prefs.ttsEngine/Fallback/Voice` into `ChatBody.tts` → `ctx["tts"]`
  is the remaining step to make *all* read-aloud honor settings.
- Kokoro `create()` concurrency: two simultaneous chunk requests share
  `_KOKORO_MODEL` — fine in practice but unverified under heavy load.
- `kokoro-onnx` site-package patch (speed dtype) will be reverted by
  any package reinstall — pin the version or upstream the fix.
- macOS `say` voice quality is the system default; per-voice `-v`
  selection is wired but unverified for non-default voices.
- Piper downloads are synchronous HF fetches (~60MB) inside the request
  — fine for settings use, would need a job for bulk catalogs.
