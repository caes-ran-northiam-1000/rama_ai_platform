# Known scaffold defects and verification targets

These observations refer to the code generated earlier in the conversation, not an audit of the original uploaded application.

## Build blockers
- AppStore.tsx sits in src/lib/store but imports ../types and ../api/client. Expected paths are ../../types and ../api/client respectively; verify the latter relative path before changing it (it is already correct).
- Add src/vite-env.d.ts containing the Vite client types reference so import.meta.env is typed.
- Execute tsc and vite build; other defects may remain.

## Incorrect or incomplete behavior
- Setting VITE_API_BASE_URL does not activate live API calls: all exported methods still call mockApi.
- AppShell changes rightWidth but RightPanel hardcodes 420px, so resizing has no visible effect. Left pane is not resizable.
- LogsPage incorrectly uses artifacts as logs; search and level controls do not filter rows.
- Cmd/Ctrl+K has no global keyboard listener. Escape, arrow navigation, focus trap and restoration need implementation.
- Microphone only toggles a boolean; it does not transcribe. Attach, slash menu, edit, feedback and read-aloud controls are inert.
- Share returns an example.com URL, not a real share. Export has no usable UI/download workflow.
- Sending with no active thread silently does nothing. Suggested question buttons ignore the question text.
- Auto-scroll runs on every message update and pulls readers away from their reading position.
- Stop leaves incomplete streaming state; thread changes can route a running stream into the wrong conversation.
- State is in memory, not local-first persistent storage. Preferences and drafts do not survive reload.
- Creating a project does not update React state. Notes, Files and History tabs are placeholders.
- Markdown is displayed as literal text; citations are not attached to individual claims and source passages are not highlighted.
- Source confidence, disagreement text, stats and answers are hardcoded demo data, not verified evidence.
- Annotation mutation has no creation UI or immutable state refresh.
- No real collaboration, document parsing, agents, monitoring, memory controls, integrations, permission enforcement or privacy deletion exists.
- Contracts from the earlier package are endpoint sketches rather than complete backend implementation.
- No lockfile, automated tests, PWA manifest/service worker, browser validation, or build output was supplied.

Track repairs with evidence in templates/IMPLEMENTATION_REPORT.md.
