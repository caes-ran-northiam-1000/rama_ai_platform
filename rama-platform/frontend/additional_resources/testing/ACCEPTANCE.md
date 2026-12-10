# Release acceptance checklist

## Build
- [ ] Clean install from lockfile, typecheck, production build and preview succeed.
- [ ] No console errors, broken imports, unhandled rejections or dummy production URLs.
- [ ] Live mode never falls back silently to mock responses.

## Core interactions
- [ ] New chat and first send work from every entry point; suggested prompt is prefilled or submitted.
- [ ] Left/right pane resizing visibly works, persists and supports keyboard/pointer cancel.
- [ ] Theme and per-thread drafts survive reload.
- [ ] Every displayed button has functional behavior or an explicit disabled reason.
- [ ] Copy/edit older prompts creates correct branches; regenerate preserves prior versions.
- [ ] Voice input does not claim to listen without recording/transcription support.
- [ ] Evidence groups default collapsed; action row remains accessible on touch and keyboard.
- [ ] Source citations open exact supporting passages; mini composer uses only selected context unless user opts in.
- [ ] Markdown links, code and tables render safely; long URLs do not overflow.

## Streaming
- [ ] Scroll up while generating: viewport stays anchored and latest button appears.
- [ ] Stop preserves partial text and accurate terminal state.
- [ ] Switch threads mid-stream: tokens never appear in the wrong chat.
- [ ] Reconnect/dedup, split UTF-8 chunks and malformed events are handled.
- [ ] Retry does not duplicate messages, jobs or billing-triggering requests.

## Data and workflows
- [ ] Project/task/note creation updates UI immediately and persists correctly.
- [ ] File upload validates limits and shows progress/failure/retry.
- [ ] Logs contain logs, not artifact data; all filters and exports work.
- [ ] Share links are real, scope is explained, revocation works.
- [ ] Memory opt-out, deletion and integration disconnect actually update backend state.
- [ ] Collaboration rejects unauthorized operations on the server.

## Accessibility/responsiveness
- [ ] Full keyboard journey with visible focus, semantic controls and accessible names.
- [ ] Modal focus trap, Escape close and focus restoration.
- [ ] Screen reader announces streaming status without reading every token.
- [ ] Contrast checked in both themes; reduced motion honored.
- [ ] Verify 360/768/1280/1920px widths, 200% zoom, long text and mobile keyboard.
