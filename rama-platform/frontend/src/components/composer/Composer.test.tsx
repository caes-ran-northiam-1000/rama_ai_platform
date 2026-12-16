// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { AttachmentChip } from './AttachmentChip'
import { AutocompleteMenu } from './AutocompleteMenu'
import { FailedSendsBanner } from './FailedSendsBanner'
import { VoiceInputPanel } from './VoiceInputPanel'
import type { Attachment } from '../../types'

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('AttachmentChip', () => {
  const baseAttachment: Attachment = {
    id: '1',
    name: 'test.txt',
    kind: 'file',
    status: 'ready',
    note: 'Attached for this message',
  }

  it('renders file name and status', () => {
    render(
      <AttachmentChip
        attachment={baseAttachment}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByText('test.txt')).toBeInTheDocument()
    expect(screen.getByText('Attached for this message')).toBeInTheDocument()
  })

  it('shows "Reading…" for reading status', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, status: 'reading' }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByText('Reading…')).toBeInTheDocument()
  })

  it('shows edge-processing state while the original is being saved', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, status: 'ready', originalStatus: 'saving' }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByTestId('attachment-chip-1')).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByText('Saving original…')).toBeInTheDocument()
  })

  it('offers retry when the original file could not be saved', () => {
    const retry = vi.fn()
    const failureNote = 'Attachment service unavailable. Restart Rama with the current backend, then retry.'
    render(
      <AttachmentChip
        attachment={{
          ...baseAttachment,
          status: 'ready',
          originalStatus: 'failed',
          note: failureNote,
        }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={retry}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByText(failureNote)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry save' }))
    expect(retry).toHaveBeenCalledWith('1')
  })

  it('does not expose a manual OCR action for images', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, kind: 'image', status: 'unsupported', name: 'img.png' }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.queryByRole('button', { name: /extract text/i })).not.toBeInTheDocument()
  })

  it('offers to capture and attach links', () => {
    const onSave = vi.fn()
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, kind: 'link', url: 'https://example.com', status: 'unsupported' }}
        onSaveToSources={onSave}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /capture and attach/i }))
    expect(onSave).toHaveBeenCalled()
  })

  it('shows the durable source ID after a URL has been captured', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, kind: 'link', url: 'https://example.com',
          intakeSourceId: 'src_123', intakeCaptured: true, status: 'ready' }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByText('Captured source · src_123')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /capture and attach/i })).not.toBeInTheDocument()
  })

  it('reuses a registered source when capture needs to be retried', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, kind: 'link', url: 'https://example.com',
          intakeSourceId: 'src_123', status: 'unsupported' }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    expect(screen.getByText('Registered source · src_123')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /retry capture and attach/i })).toBeInTheDocument()
  })

  it('explains the selected modality route and available alternatives', () => {
    render(
      <AttachmentChip
        attachment={{ ...baseAttachment, routePlan: {
          plan_id: 'p1', filename: 'test.txt', media_type: 'text/plain',
          size_bytes: 12, modality: 'document', status: 'degraded',
          label: 'Local text extraction', steps: [
            { stage: 'extract', engine: 'local', reason: 'No remote document model selected.' },
          ], reasons: ['Remote parsing is not configured.'],
          alternatives: ['Use local extraction'], max_bytes: 1000,
        } }}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={vi.fn()}
        onShowToast={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByText('Capability check'))
    expect(screen.getByText('Detected document · degraded · Local text extraction')).toBeInTheDocument()
    expect(screen.getByText(/No remote document model selected/)).toBeInTheDocument()
    expect(screen.getByText(/Use local extraction/)).toBeInTheDocument()
  })

  it('calls onRemove when remove button clicked', () => {
    const onRemove = vi.fn()
    render(
      <AttachmentChip
        attachment={baseAttachment}
        onSaveToSources={vi.fn()}
        onRetryOriginal={vi.fn()}
        onRemove={onRemove}
        onShowToast={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByLabelText('Remove test.txt'))
    expect(onRemove).toHaveBeenCalledWith('1')
  })
})

describe('AutocompleteMenu', () => {
  const options = [
    { id: '1', label: '/summarize', hint: 'Summarize', apply: () => '/summarize ' },
    { id: '2', label: '/compare', apply: () => '/compare ' },
  ]

  it('renders options as listbox', () => {
    render(
      <AutocompleteMenu
        options={options}
        activeIndex={0}
        isSlashMenu={true}
        onChoose={vi.fn()}
        onHover={vi.fn()}
      />,
    )
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    expect(screen.getAllByRole('option')).toHaveLength(2)
  })

  it('marks active option with aria-selected', () => {
    render(
      <AutocompleteMenu
        options={options}
        activeIndex={1}
        isSlashMenu={true}
        onChoose={vi.fn()}
        onHover={vi.fn()}
      />,
    )
    const opts = screen.getAllByRole('option')
    expect(opts[0]).toHaveAttribute('aria-selected', 'false')
    expect(opts[1]).toHaveAttribute('aria-selected', 'true')
  })

  it('calls onChoose when option clicked', () => {
    const onChoose = vi.fn()
    render(
      <AutocompleteMenu
        options={options}
        activeIndex={0}
        isSlashMenu={true}
        onChoose={onChoose}
        onHover={vi.fn()}
      />,
    )
    fireEvent.click(screen.getAllByRole('option')[0])
    expect(onChoose).toHaveBeenCalledWith(0)
  })

  it('returns null for empty options', () => {
    const { container } = render(
      <AutocompleteMenu
        options={[]}
        activeIndex={0}
        isSlashMenu={true}
        onChoose={vi.fn()}
        onHover={vi.fn()}
      />,
    )
    expect(container.firstChild).toBeNull()
  })
})

describe('FailedSendsBanner', () => {
  it('renders nothing when count is 0', () => {
    const { container } = render(<FailedSendsBanner count={0} onRetry={vi.fn()} />)
    expect(container.firstChild).toBeNull()
  })

  it('shows count and retry button', () => {
    render(<FailedSendsBanner count={2} onRetry={vi.fn()} />)
    expect(screen.getByText(/2 messages failed to send/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument()
  })

  it('uses singular for count of 1', () => {
    render(<FailedSendsBanner count={1} onRetry={vi.fn()} />)
    expect(screen.getByText(/1 message failed to send/)).toBeInTheDocument()
  })

  it('calls onRetry when button clicked', () => {
    const onRetry = vi.fn()
    render(<FailedSendsBanner count={1} onRetry={onRetry} />)
    fireEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(onRetry).toHaveBeenCalled()
  })
})

describe('VoiceInputPanel', () => {
  it('renders nothing when no voice state', () => {
    const { container } = render(
      <VoiceInputPanel
        isAudioRecording={false}
        audioPreview={null}
        onAudioPreviewChange={vi.fn()}
        onAttachTranscript={vi.fn()}
        isDictating={false}
        dictationTranscript=""
        onDictationTranscriptChange={vi.fn()}
        onDictationDone={vi.fn()}
      />,
    )
    expect(container.firstChild).toBeNull()
  })

  it('shows recording status with aria-live', () => {
    render(
      <VoiceInputPanel
        isAudioRecording={true}
        audioPreview={null}
        onAudioPreviewChange={vi.fn()}
        onAttachTranscript={vi.fn()}
        isDictating={false}
        dictationTranscript=""
        onDictationTranscriptChange={vi.fn()}
        onDictationDone={vi.fn()}
      />,
    )
    const status = screen.getByRole('status')
    expect(status).toHaveAttribute('aria-live', 'polite')
    expect(screen.getByText(/Recording/)).toBeInTheDocument()
  })

  it('shows transcript preview with attach button', () => {
    const onAttach = vi.fn()
    render(
      <VoiceInputPanel
        isAudioRecording={false}
        audioPreview={{ name: 'rec.webm', text: 'hello world', engine: 'local STT' }}
        onAudioPreviewChange={vi.fn()}
        onAttachTranscript={onAttach}
        isDictating={false}
        dictationTranscript=""
        onDictationTranscriptChange={vi.fn()}
        onDictationDone={vi.fn()}
      />,
    )
    expect(screen.getByLabelText('Transcript preview')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /attach transcript/i }))
    expect(onAttach).toHaveBeenCalled()
  })

  it('shows error message for failed transcription', () => {
    render(
      <VoiceInputPanel
        isAudioRecording={false}
        audioPreview={{ name: 'rec.webm', text: '', error: 'STT unavailable' }}
        onAudioPreviewChange={vi.fn()}
        onAttachTranscript={vi.fn()}
        isDictating={false}
        dictationTranscript=""
        onDictationTranscriptChange={vi.fn()}
        onDictationDone={vi.fn()}
      />,
    )
    expect(screen.getByText(/STT unavailable/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /attach transcript/i })).not.toBeInTheDocument()
  })

  it('shows dictation panel with transcript', () => {
    const onDone = vi.fn()
    render(
      <VoiceInputPanel
        isAudioRecording={false}
        audioPreview={null}
        onAudioPreviewChange={vi.fn()}
        onAttachTranscript={vi.fn()}
        isDictating={true}
        dictationTranscript="hello"
        onDictationTranscriptChange={vi.fn()}
        onDictationDone={onDone}
      />,
    )
    expect(screen.getByLabelText('Transcript preview')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /done/i }))
    expect(onDone).toHaveBeenCalled()
  })
})
