import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../lib/api/client'
import { ttsBus, playTts } from '../../lib/ttsBus'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

type VoiceState = 'idle' | 'listening' | 'transcribing' | 'review' | 'thinking' | 'speaking'

const engineOptions = ['piper', 'kokoro', 'macos', 'espeak'] as const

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
  const [engine, setEngine] = useState(state.prefs.ttsEngine)
  const [error, setError] = useState('')
  const [waitingForReply, setWaitingForReply] = useState(false)
  const baselineMessage = useRef<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const chunks = useRef<Blob[]>([])
  const mutedRef = useRef(false)
  const sendingRef = useRef(false)
  const closedRef = useRef(false)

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
    setMode('speaking')
    void playTts(reply.content, {
      engine,
      voice: state.prefs.ttsVoice,
      fallback: state.prefs.ttsFallback,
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
        setMode('transcribing')
        try {
          const result = await api.chat.mediaTranscribe(blob, 'voice-turn.webm') as {
            status?: string; text?: string; engine?: string; error?: string
          }
          if (closedRef.current) return
          if (result.status !== 'ok' || !result.text?.trim()) {
            setMode('idle')
            setError(result.error || 'Speech could not be transcribed. Check that a speech engine is available.')
            return
          }
          setTranscript(result.text.trim())
          setMode('review')
        } catch {
          if (closedRef.current) return
          setMode('idle')
          setError('Transcription failed. Check the connection and try again.')
        }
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
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="voice-mode-controls">
        {mode === 'idle' && <button className="btn primary" type="button" disabled={muted} onClick={() => void startCapture()}>Start listening</button>}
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
