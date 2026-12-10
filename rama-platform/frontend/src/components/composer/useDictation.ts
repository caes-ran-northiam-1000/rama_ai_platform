/**
 * useDictation — manages browser speech recognition (SpeechRecognition API)
 * for live dictation into the composer textarea.
 */
import { useState, useRef, useCallback } from 'react'

// Minimal SpeechRecognition type declarations (not in all TS libs)
interface SpeechRecognitionResult {
  0: { transcript: string }
  isFinal: boolean
  length: number
}

interface SpeechRecognitionResultList {
  length: number
  [index: number]: SpeechRecognitionResult
}

interface SpeechRecognitionEvent extends Event {
  results: SpeechRecognitionResultList
}

interface SpeechRecognitionInstance extends EventTarget {
  continuous: boolean
  interimResults: boolean
  onresult: ((event: SpeechRecognitionEvent) => void) | null
  onerror: ((event: Event) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionInstance

interface UseDictationReturn {
  isRecording: boolean
  transcript: string
  setTranscript: (text: string) => void
  startDictation: () => void
  stopDictation: () => void
  recognitionRef: React.RefObject<SpeechRecognitionInstance | null>
}

export function useDictation(onShowToast: (message: string) => void): UseDictationReturn {
  const [isRecording, setIsRecording] = useState(false)
  const [transcript, setTranscript] = useState('')
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null)

  const startDictation = useCallback(() => {
    if (isRecording) {
      recognitionRef.current?.stop()
      setIsRecording(false)
      return
    }

    const w = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor
      webkitSpeechRecognition?: SpeechRecognitionConstructor
    }
    const SpeechRecognitionCtor = w.SpeechRecognition ?? w.webkitSpeechRecognition
    if (!SpeechRecognitionCtor) {
      onShowToast('Dictation is not available in this browser. Use "Record audio clip" in the + menu instead.')
      return
    }

    const instance = new SpeechRecognitionCtor()
    instance.continuous = true
    instance.interimResults = true
    instance.onresult = (event: SpeechRecognitionEvent) => {
      const results = Array.from({ length: event.results.length }, (_, i) => event.results[i])
      setTranscript(results.map(result => result[0].transcript).join(' '))
    }
    instance.onerror = () => {
      setIsRecording(false)
      onShowToast('Microphone unavailable or permission denied.')
    }
    instance.onend = () => setIsRecording(false)
    recognitionRef.current = instance
    try {
      instance.start()
      setIsRecording(true)
    } catch {
      onShowToast('Could not start microphone access.')
    }
  }, [isRecording, onShowToast])

  const stopDictation = useCallback(() => {
    recognitionRef.current?.stop()
    setIsRecording(false)
  }, [])

  return {
    isRecording,
    transcript,
    setTranscript,
    startDictation,
    stopDictation,
    recognitionRef,
  }
}
