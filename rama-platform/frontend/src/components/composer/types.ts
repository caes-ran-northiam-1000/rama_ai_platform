/**
 * Shared types for the Composer component tree.
 */

/** An autocomplete option shown above the textarea for "/" and "@". */
export interface MenuOption {
  id: string
  label: string
  hint?: string
  apply: (value: string) => string
}

/** A chat tool available for /tool invocation. */
export interface ChatTool {
  name: string
  description: string
}

/** State for push-to-talk audio recording. */
export interface RecordingState {
  isRecording: boolean
  isBusy: boolean
  preview: {
    name: string
    text: string
    engine?: string
    error?: string
  } | null
}

/** State for browser dictation. */
export interface DictationState {
  isRecording: boolean
  transcript: string
}
