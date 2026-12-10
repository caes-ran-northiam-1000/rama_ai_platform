# components/shelf

V5 Shelf — provisional knowledge items + Personal Context panel.

- `ShelfPage.tsx` — saved items from chat/research, review/promotion,
  JSON export with revision history. Wired via `lib/shelf/notes.ts`
  to `/api/v5/shelf/notes`.
- `PersonalContextPanel.tsx` — owner-scoped memory inspect/correct/
  confirm/reject/dispute/delete/export/pause via `/api/v5/context/items`.
- `ShelfPage.test.tsx` — component tests.
