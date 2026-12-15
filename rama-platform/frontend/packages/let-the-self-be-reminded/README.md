# Let the self be reminded

A quiet, contemplative reminder app. Reminders are orientations, inquiries and anchors you return to, not tasks to finish. Built with React, TypeScript, Vite and Zustand. It remains local-first, with IndexedDB as the durable offline copy.

## Getting started standalone

```bash
npm ci
npm run dev        # http://localhost:5173
```

The standalone package defaults to local-only mode. Copy `.env.example` to `.env.local` if you want to make that explicit. The `VITE_API_ADAPTER=rama` setting is consumed by Rama's host integration, not by a standalone public service client.

## Rama workspace integration

In Rama, this package is bundled as the **Let The Self Be Reminded** workspace under **Apps and Accessories**. Rama owns authentication and supplies the existing same-origin `/api/v5/artifact-store` client. There are no app-specific API URLs, tokens, tenant IDs, cloud registrations, or external publication steps.

When Rama runs with `VITE_API_ADAPTER=rama` and an authenticated user, the workspace synchronizes one versioned snapshot artifact under that user's existing artifact-store ownership. Reminder text, list names, and reminder metadata are included in the private artifact payload as approved for this workspace. The artifact's visible title and preview contain counts only. The adapter never emits reminder text to logs or analytics. Signed-in users also get a separate local IndexedDB snapshot key, so browser profiles and authenticated accounts do not reuse each other's local data.

Every edit is written to IndexedDB first. When connected, sync merges lists and reminders by their `updatedAt` timestamps and preserves deletion tombstones. A failed request leaves the local copy available and retries with backoff or when the browser comes back online. `VITE_API_ADAPTER=mock` keeps the workspace local-only. Rama's single-host deployment serves it as part of the normal frontend build.

For local Rama development, use the repository's existing `frontend/.env.example` and same-origin API setup. No reminder-specific secret or environment value is required. Use a non-production/local Rama environment for development data; this repository has no separate cloud environment registrations for the accessory.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Start the Vite dev server |
| `npm run build` | Type-check and produce a production build in `dist/` |
| `npm run preview` | Serve the production build on port 4173 |
| `npm run typecheck` | Type-check app and config files |
| `npm run lint` | Run ESLint |
| `npm test` | Run unit and component tests (Vitest + Testing Library) |
| `npm run e2e` | Run end-to-end tests (Playwright; run `npx playwright install chromium` once) |
| `npm run build:lib` | Build the importable library into `dist-lib/` (ES module, types and `style.css`) |
| `npm run format` | Format with Prettier |

## Project structure

```
src/
├── app/          App shell, providers (persistence, sync status), hash routing
├── components/   UI components (board, columns, reminders, sidebar, dialogs)
├── features/     Domain stores, selectors and types (reminders, lists, views)
├── lib/          IndexedDB wrapper, dates, ids, keyboard, toasts, focus helpers
├── integration/  Local-only adapter, Rama artifact adapter, config and merge logic
├── styles/       Design tokens, dark and light themes, global styles
├── test/         Test setup and fixtures
├── index.ts      Library entry point
└── main.tsx      Standalone app entry point
```

## Using it inside another React + Vite + TypeScript app

The app is exported as a single component. Copy the `src/` folder into your project (or add this repository as a workspace package), then:

```tsx
import { LetTheSelfBeReminded } from './let-the-self-be-reminded/src';

export function Page() {
  return <LetTheSelfBeReminded theme="system" />;
}
```

Notes for embedding:

- All styles are scoped under `.lsbr-root`, so the host page's global CSS is not overridden by the app's rules, and the app's global rules do not leak out.
- Props: `theme?: 'dark' | 'light' | 'system'` (default `'dark'`). The header toggle lets users switch themes at runtime.
- Optional `backend?: SnapshotBackend` and `snapshotKey?: string` props let a host inject authenticated sync and isolate IndexedDB snapshots. Rama's wrapper supplies these; the app itself has no auth-token handling.
- State lives in module-level Zustand stores and the data lives in one IndexedDB database (`let-the-self-be-reminded`). Mount one instance per page; two instances would share the same data.
- Routing uses the URL hash (`#/all`, `#/pinned`, `#/list/<id>`), so it does not depend on your router. It rewrites the hash on the current page only.
- The store hooks (`useReminderStore`, `useListStore`, `useViewStore`) and helper selectors are exported from `src/index.ts` if the host app wants to read the data.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| `/` | Search reminders |
| `n` | Focus the new reminder field (or create a list if none exist) |
| `[` | Toggle the sidebar |
| `Enter` | Save a reminder (in a new-reminder field, `Shift+Enter` adds a line) |
| `?` | Show the shortcut help |
| `Shift+N` | New list |
| `Space` on a reminder | Acknowledge or un-acknowledge |
| `p` / `e` / `Delete` on a focused reminder | Pin, edit, delete (delete can be undone) |
| `Alt+↑` / `Alt+↓` | Move a reminder within its list |
| `Alt+←` / `Alt+→` | Move a reminder to the adjacent list |

## Data rules

- **Acknowledged** means held for today. Unpinned reminders reset at local midnight.
- **Pinned** reminders (up to 12) stay acknowledged until you un-acknowledge them.
- Deleting a list deletes its reminders after confirmation.
- List names are unique (case-insensitive). Imports add `(2)`, `(3)` when a name is taken.
- Reminders can be dragged by their handle within a column or between columns, in the All and list views. Drag is turned off in the Pinned view. Keyboard users can focus the handle and use the arrow keys.
- Pinned reminders always stay above unpinned ones in a list.

## Lists

- Each list's menu has Rename, Clear acknowledged, Pin all (up to the limit), Change colour (a small accent on the column), Export as Markdown, and Delete.
- The sidebar's **Import Markdown** button creates a list from a `.md` file. The format matches the export, and plain Markdown bullet lists also import.

Export format:

```markdown
# Daily Orientation

- [x] Morning grounding before screen
- [ ] Evening quiet reflection
  second line of a longer reminder
```

## Using the library build

```bash
npm run build:lib
```

This writes `dist-lib/index.js`, `dist-lib/index.d.ts` and `dist-lib/style.css`. Install the peer dependencies in the host app (`react`, `react-dom`, `zustand`, `lucide-react`, `@dnd-kit/core`, `@dnd-kit/sortable`, `@dnd-kit/utilities`), then:

```tsx
import { LetTheSelfBeReminded } from 'let-the-self-be-reminded';
import 'let-the-self-be-reminded/style.css';
```

The package is marked `private`, so it is meant for local or workspace use. Remove that flag to publish it to a registry.

## Accessibility

- Automated axe checks run in the unit test suite on a populated board. Colour contrast is verified by design tokens rather than by jsdom.
- Dialogs trap focus, return focus when closed, and close with Escape.
- The sidebar, board and reminders are labelled landmarks and controls. The phone switcher reflects which column is in view.
