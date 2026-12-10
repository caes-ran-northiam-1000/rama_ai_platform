# Suggested automated coverage

Use Vitest + Testing Library for units/components, MSW for network fixtures, Playwright for browser flows and axe for automated accessibility checks. Add these dependencies deliberately and commit a lockfile; they are not bundled here.

Unit: bounded pane width calculation, date grouping, branch ancestry, draft isolation, CSV escaping/formula protection, URL validation, permission selectors, stream event parser with fragmented UTF-8 and duplicate IDs.

Component: composer Enter/Shift+Enter/IME; disabled submit during run; default-collapsed evidence; keyboard-resizable separators; accessible command palette; source-context indicator; log filter conjunction; project creation refresh.

Browser: first send, navigation during stream, stop/retry, reader anchor, two-theme screenshots, mobile drawer, persisted draft after reload, real local export, revoked share, denied workspace access, network interruption, storage quota failure.

CI order: npm ci -> typecheck -> lint -> unit/component -> build -> browser smoke -> accessibility scan. Add production preview with explicit test/demo data. Fail if live-mode network requests reference example.com or silently use mock adapters. Manual assistive-technology and UX validation remain necessary.
