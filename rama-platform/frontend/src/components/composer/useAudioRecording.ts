/**
 * useAudioRecording — manages push-to-talk audio recording via MediaRecorder,
 * transcribes via backend STT, and provides a preview before attaching.
 */
import { useState, useRef, useCallback, useEffect } from 'react'
import { api } from '../../lib/api/client'
import { formatTranscriptSegments } from './utils'

export interface AudioPreview {
  name: string
  text: string
  engine?: string
  error?: string
}

interface UseAudioRecordingReturn {
  isRecording: boolean
  isBusy: boolean
  preview: AudioPreview | null
  setPreview: (preview: AudioPreview | null) => void
  toggleRecording: () => Promise<void>
  attachTranscript: (onAttach: (text: string, engine?: string) => void) => void
}

export function useAudioRecording(onShowToast: (message: string) => void): UseAudioRecordingReturn {
  const [isRecording, setIsRecording] = useState(false)
  const [isBusy, setIsBusy] = useState(false)
  const [preview, setPreview] = useState<AudioPreview | null>(null)
  const mediaRec = useRef<MediaRecorder | null>(null)
  const recChunks = useRef<Blob[]>([])
  const audioStreamRef = useRef<MediaStream | null>(null)

  const toggleRecording = useCallback(async () => {
    if (isBusy) {
      mediaRec.current?.stop()
      return
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      onShowToast('Audio recording is not supported in this browser.')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      audioStreamRef.current = stream
      recChunks.current = []
      const rec = new MediaRecorder(stream)
      mediaRec.current = rec
      rec.ondataavailable = e => { if (e.data.size) recChunks.current.push(e.data) }
      rec.onstop = async () => {
        stream.getTracks().forEach(t => t.stop())
        audioStreamRef.current = null
        setIsBusy(false)
        const blob = new Blob(recChunks.current, { type: rec.mimeType || 'audio/webm' })
        if (!blob.size) {
          setPreview({ name: 'recording', text: '', error: 'No audio captured.' })
          return
        }
        setPreview({ name: 'recording.webm', text: '' })
        try {
          const res = await api.chat.mediaTranscribe(blob, 'recording.webm') as {
            status?: string; text?: string; engine?: string; error?: string
            segments?: unknown
          }
          if (res?.status === 'ok' && res.text) {
            setPreview({
              name: 'recording.webm',
              text: formatTranscriptSegments(res.segments, res.text),
              engine: `transcribed locally via ${res.engine ?? 'local STT'}; not persisted`,
            })
          } else {
            setPreview({
              name: 'recording.webm',
              text: '',
              error: res?.error ?? 'Transcription unavailable.',
            })
          }
        } catch {
          setPreview({ name: 'recording.webm', text: '', error: 'Transcription request failed.' })
        }
      }
      rec.start()
      setIsBusy(true)
      setPreview(null)
    } catch {
      onShowToast('Microphone access was denied or unavailable.')
    }
  }, [isBusy, onShowToast])

  const attachTranscript = useCallback((onAttach: (text: string, engine?: string) => void) => {
    if (!preview?.text.trim()) return
    onAttach(preview.text, preview.engine)
    setPreview(null)
  }, [preview])

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      mediaRec.current?.stop()
      audioStreamRef.current?.getTracks().forEach(t => t.stop())
    }
  }, [])

  return { isRecording: isBusy, isBusy, preview, setPreview, toggleRecording, attachTranscript }
}
