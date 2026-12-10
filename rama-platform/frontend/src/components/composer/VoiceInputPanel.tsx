/**
 * VoiceInputPanel — purely presentational component that renders the voice
 * input UI: recording status, audio transcript preview, and dictation
 * transcript. All state and logic lives in the parent via hooks.
 */
import { MAX_VOICE_TRANSCRIPT_HEIGHT } from './constants'
import type { AudioPreview } from './useAudioRecording'

interface VoiceInputPanelProps {
  // Audio recording state
  isAudioRecording: boolean
  audioPreview: AudioPreview | null
  onAudioPreviewChange: (preview: AudioPreview | null) => void
  onAttachTranscript: () => void

  // Dictation state
  isDictating: boolean
  dictationTranscript: string
  onDictationTranscriptChange: (text: string) => void
  onDictationDone: () => void
}

export function VoiceInputPanel({
  isAudioRecording,
  audioPreview,
  onAudioPreviewChange,
  onAttachTranscript,
  isDictating,
  dictationTranscript,
  onDictationTranscriptChange,
  onDictationDone,
}: VoiceInputPanelProps) {
  // Auto-resize dictation transcript textarea
  const handleDictationChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    onDictationTranscriptChange(e.target.value)
    const el = e.target
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, MAX_VOICE_TRANSCRIPT_HEIGHT)}px`
  }

  const hasContent = isAudioRecording || audioPreview !== null || isDictating
  if (!hasContent) return null

  return (
    <>
      {/* Audio recording status */}
      {isAudioRecording && (
        <div className="voice-preview" role="status" aria-live="polite">
          <span className="rec-dot" aria-hidden /> Recording… choose "Stop recording" in the + menu to finish.
          Audio is sent to the local STT engine only for transcription; raw audio is not stored.
        </div>
      )}

      {/* Audio transcript preview */}
      {audioPreview !== null && !isAudioRecording && (
        <div className="voice-preview" aria-live="polite">
          {audioPreview.error ? (
            <p className="muted" style={{ fontSize: 12 }}>
              Transcription unavailable: {audioPreview.error}
            </p>
          ) : (
            <>
              <p className="muted" style={{ fontSize: 12, margin: '0 0 4px' }}>
                {audioPreview.engine ?? 'Transcript'} — review before attaching:
              </p>
              <textarea
                className="input voice-transcript"
                aria-label="Transcript preview"
                value={audioPreview.text}
                onChange={e => onAudioPreviewChange({ ...audioPreview, text: e.target.value })}
              />
            </>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
            {!audioPreview.error && audioPreview.text.trim() && (
              <button type="button" className="btn" onClick={onAttachTranscript}>
                Attach transcript
              </button>
            )}
            <button
              type="button"
              className="text-button"
              onClick={() => onAudioPreviewChange(null)}
            >
              Discard
            </button>
          </div>
        </div>
      )}

      {/* Browser dictation */}
      {isDictating && (
        <div className="voice-preview" aria-live="polite">
          <div className="wave" aria-hidden>
            {Array.from({ length: 20 }, (_, index) => (
              <i key={index} style={{ animationDelay: `${index * 0.08}s` }} />
            ))}
          </div>
          <p className="muted" style={{ fontSize: 12, margin: '4px 0 0' }}>
            Dictation uses this browser's speech recognition — audio may be processed by the
            browser vendor, not locally. Only the transcript is kept; raw audio is not stored.
          </p>
          <textarea
            className="input voice-transcript"
            aria-label="Transcript preview"
            placeholder="Transcript appears here"
            value={dictationTranscript}
            onChange={handleDictationChange}
          />
          <button type="button" className="btn" onClick={onDictationDone}>
            Done
          </button>
        </div>
      )}
    </>
  )
}
