# Interaction specification

## Panes
Desktop left width 240–360px and right width 320–760px, constrained by available viewport. Collapse before squeezing main content below 480px. Pointer capture during drag; release on pointercancel and unmount. Separator uses role=separator, aria-orientation=vertical and arrow-key adjustments. Escape closes overlays. Mobile panels are modal drawers with focus trapping, backdrop and focus restoration.

## Chat and streaming
Enter sends; Shift+Enter inserts newline; never send during IME composition. New-thread send creates and selects a thread atomically. Maintain request/message IDs and abort on user Stop. Events update the originating thread even if navigation changes. Auto-follow only when within 96px of bottom; otherwise show latest-content button. Do not smooth-scroll each token. Preserve selection and scroll anchor. Render Markdown incrementally with stable keys; sanitize HTML and validate link protocols.

## Composer
Auto-grow until 180px then scroll internally. Keep mobile safe-area padding and keyboard viewport behavior. Show real attachment processing states. Dictation requires explicit user gesture, permission handling, unsupported-browser fallback and accurate listening state. Keep read-aloud controls on responses, not in the composer.

## Sources
Citation click opens the referenced source and highlights a stable locator. Show fetched, unavailable, access denied and stale states. Source mini composer visibly identifies context and never silently switches to global search. Preserve the user's source-reading position. Collapse evidence sections by default without hiding response actions.

## Sharing
Explain snapshot versus live sharing, included files/sources, expiry and access level. Require explicit confirmation before publishing. Provide revoke and copy-link states. Never fabricate a share URL.

## Logs and home
Use timestamped real activity, not synthetic success metrics. Logs redact tokens and document contents by default. Home card reordering and hiding should not remove underlying data. Three suggestion columns on wide screens, two on tablet, one on narrow screens.
