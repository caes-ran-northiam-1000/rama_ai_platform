import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../lib/api/client'
import { ttsBus, playTts, ttsChunks } from '../../lib/ttsBus'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

type VoiceState = 'idle' | 'listening' | 'transcribing' | 'review' | 'thinking' | 'speaking'
interface VoiceSegment {
  start: number
  end: number
  text: string
  speaker?: string
}

const engineOptions = ['piper', 'kokoro', 'macos', 'espeak'] as const

function formatVoiceTime(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds))
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

function parseVoiceSegments(value: unknown): VoiceSegment[] {
  if (!Array.isArray(value)) return []
  return value.flatMap(item => {
    if (!item || typeof item !== 'object') return []
    const row = item as Record<string, unknown>
    const start = row.start
    const end = row.end
    if (typeof start !== 'number' || !Number.isFinite(start)
      || typeof end !== 'number' || !Number.isFinite(end) || end < start
      || typeof row.text !== 'string' || !row.text.trim()) return []
    return [{
      start: Math.max(0, start),
      end: Math.max(start, end),
      text: row.text.trim(),
      ...(typeof row.speaker === 'string' ? { speaker: row.speaker } : {}),
    }]
  })
}

export default function VoiceConversation({ onClose }: { onClose: () => void }) {
  const actions = useAppActions()
  const state = useAppState(current => ({
    activeThreadId: current.activeThreadId,
    messages: current.messages,
    prefs: current.prefs,
    streaming: current.streaming,
    threads: current.threads,
  }))
  const [mode, setMode] = useState<VoiceState>('idle')
  const [muted, setMuted] = useState(false)
  const [transcript, setTranscript] = useState('')
  const [segments, setSegments] = useState<VoiceSegment[]>([])
  const [sourceAudio, setSourceAudio] = useState<Blob | null>(null)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [audioTime, setAudioTime] = useState(0)
  const [engine, setEngine] = useState(state.prefs.ttsEngine)
  const [error, setError] = useState('')
  const [waitingForReply, setWaitingForReply] = useState(false)
  const [spokenReply, setSpokenReply] = useState('')
  const [activeSpeechChunk, setActiveSpeechChunk] = useState<number | null>(null)
  const baselineMessage = useRef<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const chunks = useRef<Blob[]>([])
  const mutedRef = useRef(false)
  const sendingRef = useRef(false)
  const closedRef = useRef(false)
  const audioRef = useRef<HTMLAudioElement>(null)

  useEffect(() => {
    if (!sourceAudio) {
      setAudioUrl(null)
      return
    }
    const url = URL.createObjectURL(sourceAudio)
    setAudioUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [sourceAudio])

  const transcribeAudio = async (blob: Blob, filename: string) => {
    setError('')
    setSourceAudio(blob)
    setSegments([])
    setMode('transcribing')
    try {
      const result = await api.chat.mediaTranscribe(blob, filename)
      if (closedRef.current) return
      if (result.status !== 'ok' || typeof result.text !== 'string' || !result.text.trim()) {
        setMode('idle')
        setError(typeof result.error === 'string'
          ? result.error : 'Speech could not be transcribed. Check that a speech engine is available.')
        return
      }
      setTranscript(result.text.trim())
      setSegments(parseVoiceSegments(result.segments))
      setMode('review')
    } catch {
      if (closedRef.current) return
      setMode('idle')
      setError('Transcription failed. Check the connection and try again.')
    }
  }

  const stopCapture = useCallback(() => {
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }, [])

  const close = useCallback(() => {
    closedRef.current = true
    sendingRef.current = false
    stopCapture()
    stream.current?.getTracks().forEach(track => track.stop())
    stream.current = null
    ttsBus.stop()
    onClose()
  }, [onClose, stopCapture])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      closedRef.current = true
      window.removeEventListener('keydown', onKeyDown)
      recorder.current?.stop()
      stream.current?.getTracks().forEach(track => track.stop())
      ttsBus.stop()
    }
  }, [close])

  useEffect(() => {
    if (!waitingForReply || state.streaming) return
    const reply = [...state.messages].reverse().find(message =>
      message.role === 'assistant' && message.status === 'complete'
      && message.content.trim() && message.id !== baselineMessage.current)
    if (!reply) return
    setWaitingForReply(false)
    setSpokenReply(reply.content)
    setActiveSpeechChunk(null)
    setMode('speaking')
    void playTts(reply.content, {
      engine,
      voice: state.prefs.ttsVoice,
      fallback: state.prefs.ttsFallback,
      onProgress: progress => setActiveSpeechChunk(progress?.index ?? null),
    }).then(() => {
      if (!closedRef.current) setMode('idle')
    }).catch(() => {
      if (closedRef.current) return
      setMode('idle')
      setError('Speech output is unavailable. The answer is still in your chat.')
    })
  }, [waitingForReply, state.streaming, state.messages, engine, state.prefs.ttsFallback, state.prefs.ttsVoice])

  const startCapture = async () => {
    setError('')
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('This browser does not support microphone recording.')
      return
    }
    try {
      const activeStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      if (closedRef.current) {
        activeStream.getTracks().forEach(track => track.stop())
        return
      }
      stream.current = activeStream
      chunks.current = []
      const activeRecorder = new MediaRecorder(activeStream)
      recorder.current = activeRecorder
      activeRecorder.ondataavailable = event => {
        if (event.data.size) chunks.current.push(event.data)
      }
      activeRecorder.onstop = async () => {
        activeStream.getTracks().forEach(track => track.stop())
        stream.current = null
        if (mutedRef.current || closedRef.current) return
        const blob = new Blob(chunks.current, { type: activeRecorder.mimeType || 'audio/webm' })
        if (!blob.size) {
          setMode('idle')
          setError('No audio was captured. Try again.')
          return
        }
        await transcribeAudio(blob, 'voice-turn.webm')
      }
      activeRecorder.start()
      setMode('listening')
    } catch {
      if (closedRef.current) return
      setError('Microphone access was denied or is unavailable. Check your browser permissions.')
      setMode('idle')
    }
  }

  const sendTranscript = async () => {
    const text = transcript.trim()
    if (!text || state.streaming) return
    setError('')
    setMode('thinking')
    sendingRef.current = true
    baselineMessage.current = [...state.messages].reverse().find(message => message.role === 'assistant')?.id ?? null
    const projectId = state.threads.find(thread => thread.id === state.activeThreadId)?.projectId
    let sent: boolean
    try {
      sent = await actions.send(text, projectId)
    } catch {
      sendingRef.current = false
      if (!closedRef.current) {
        setMode('review')
        setError('The message could not be sent. Your transcript is still here to retry.')
      }
      return
    }
    const wasCancelled = !sendingRef.current || closedRef.current
    sendingRef.current = false
    if (sent && !wasCancelled) setWaitingForReply(true)
    else if (!sent && !wasCancelled) {
      setMode('review')
      setError('The message was not sent. Your transcript is still here to retry.')
    }
  }

  const stopSpeaking = () => {
    ttsBus.stop()
    setActiveSpeechChunk(null)
    setMode('idle')
  }

  const changeEngine = (value: string) => {
    if (!engineOptions.some(option => option === value)) return
    const next = value as typeof engineOptions[number]
    setEngine(next)
    actions.setPref('ttsEngine', next)
  }

  return <div className="voice-mode-layer">
    <section className="voice-mode-card" role="dialog" aria-modal="true" aria-labelledby="voice-mode-title">
      <header className="voice-mode-header">
        <div><span className="eyebrow">Turn-based voice</span><h2 id="voice-mode-title">Voice conversation</h2></div>
        <button className="icon-btn" type="button" aria-label="End voice conversation" onClick={close}>×</button>
      </header>
      <div className={`voice-mode-orb ${mode}`} aria-hidden><span /></div>
      <p className="voice-mode-state" role="status" aria-live="polite">
        {mode === 'listening' ? 'Listening — stop when you’re done'
          : mode === 'transcribing' ? 'Transcribing your recording…'
            : mode === 'review' ? 'Review or edit your transcript'
              : mode === 'thinking' ? 'Rama is responding…'
                : mode === 'speaking' ? 'Speaking the response…'
                  : muted ? 'Microphone muted' : 'Ready when you are'}
      </p>
      {mode === 'review' && <label className="voice-mode-transcript-label">Transcript
        <textarea className="input voice-mode-transcript" value={transcript} onChange={event => setTranscript(event.target.value)} rows={4} />
      </label>}
      {audioUrl && <audio ref={audioRef} controls src={audioUrl}
        onTimeUpdate={event => setAudioTime(event.currentTarget.currentTime)}
        aria-label="Source audio playback" />}
      {spokenReply && <section className="voice-mode-spoken-reply" aria-label="Spoken Rama response">
        <h3>Rama’s response</h3>
        <p>{ttsChunks(spokenReply).map((chunk, index) => <span
          key={`${index}-${chunk}`}
          aria-current={activeSpeechChunk === index ? 'true' : undefined}>
          {chunk}{' '}
        </span>)}</p>
      </section>}
      {mode === 'review' && segments.length > 0 && <section className="voice-mode-segments" aria-label="Timestamped transcript">
        <h3>Timestamped transcript</h3>
        <div>{segments.map((segment, index) => {
          const active = audioTime >= segment.start && audioTime <= segment.end
          return <button key={`${segment.start}-${index}`} type="button"
            aria-current={active ? 'time' : undefined}
            onClick={() => {
              if (!audioRef.current) return
              audioRef.current.currentTime = segment.start
              void audioRef.current.play()
            }}>
            <time>{formatVoiceTime(segment.start)}</time>
            <span>{segment.speaker ? `${segment.speaker}: ` : ''}{segment.text}</span>
          </button>
        })}</div>
        {!segments.some(segment => segment.speaker) && <p className="voice-mode-note">Speaker labels are not available from this transcription engine.</p>}
      </section>}
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="voice-mode-controls">
        {mode === 'idle' && <button className="btn primary" type="button" disabled={muted} onClick={() => void startCapture()}>Start listening</button>}
        {mode === 'idle' && <label className="btn">
          Upload audio
          <input type="file" accept="audio/*" aria-label="Upload audio for transcription"
            onChange={event => {
              const file = event.target.files?.[0]
              if (file) void transcribeAudio(file, file.name)
              event.currentTarget.value = ''
            }} hidden />
        </label>}
        {mode === 'listening' && <button className="btn primary" type="button" onClick={stopCapture}>Stop &amp; transcribe</button>}
        {mode === 'review' && <button className="btn primary" type="button" disabled={!transcript.trim()} onClick={() => void sendTranscript()}>Send to Rama</button>}
        {mode === 'speaking' && <button className="btn" type="button" onClick={stopSpeaking}>Stop speaking</button>}
        {mode === 'thinking' && state.streaming && <button className="btn" type="button" onClick={() => { sendingRef.current = false; actions.stop(); setWaitingForReply(false); setMode('idle') }}>Stop response</button>}
        <button className={`btn ${muted ? 'primary' : ''}`} type="button" onClick={() => {
          const next = !mutedRef.current
          mutedRef.current = next
          setMuted(next)
          if (next) { stopCapture(); setMode('idle') }
        }}>{muted ? 'Unmute' : 'Mute mic'}</button>
      </div>
      <label className="voice-mode-engine">Speech engine
        <select className="input" value={engine} onChange={event => changeEngine(event.target.value)}>
          {engineOptions.map(option => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>
      <p className="voice-mode-note">Recording is transcribed after you stop. Your confirmed transcript is sent as a normal chat message; spoken replies use the selected text-to-speech engine.</p>
    </section>
  </div>
}
