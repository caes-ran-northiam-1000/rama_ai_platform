/**
 * Per-device draft storage for unsaved Canvas edits. Server state stays
 * canonical; this only keeps in-progress text across switches and reloads.
 * Every access is guarded: storage can be full, blocked or unavailable.
 *
 * Implemented on the shared draft storage factory (src/hooks/useLocalDrafts).
 */
import { createDraftStorage } from '../../hooks/useLocalDrafts'

const storage = createDraftStorage('rama.canvasDraft.v1.')

export const readDraft = storage.read
export const writeDraft = storage.write
export const clearDraft = storage.clear
