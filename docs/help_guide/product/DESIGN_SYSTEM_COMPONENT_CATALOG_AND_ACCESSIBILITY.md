# Shared Design System and Accessibility Component Catalog

This is a product/component specification for the Grace Plan's shared UI system. It is not a mandate to add a new component library. Inventory and extend the existing canonical V5 primitives first.

## 1. Design-system layers

1. **Tokens:** color roles, typography, spacing, radius, elevation, borders, motion, focus and breakpoints.
2. **Primitives:** button, link, input, textarea, select, checkbox, radio, switch, badge, icon, tooltip.
3. **Composites:** dialog, menu, tabs, command palette, table, list, card, toast, pagination, filter bar.
4. **Domain patterns:** resource row, source citation, status timeline, action preview, action receipt, artifact header.
5. **Workspace patterns:** page header, split list/detail, conversation layout, editor/preview, research evidence view.
6. **Application shell:** navigation, route/surface registry, account/session, responsive frame.

Do not let a domain component bypass primitive accessibility, design tokens or shared behavior.

## 2. Semantic token model

Use semantic roles rather than hardcoded color values in domain components.

```css
:root {
  --surface-canvas: var(--palette-neutral-0);
  --surface-raised: var(--palette-neutral-50);
  --surface-overlay: var(--palette-neutral-100);
  --text-primary: var(--palette-neutral-950);
  --text-secondary: var(--palette-neutral-650);
  --text-muted: var(--palette-neutral-550);
  --border-subtle: var(--palette-neutral-200);
  --border-strong: var(--palette-neutral-400);
  --action-primary: var(--palette-accent-700);
  --status-success: var(--palette-success-700);
  --status-warning: var(--palette-warning-700);
  --status-danger: var(--palette-danger-700);
  --focus-ring: var(--palette-focus);
  --space-1: 0.25rem;
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
}
```

This is a semantic example, not a proposed final palette. Define contrast pairs and themes centrally. Never rely on color alone to convey status.

## 3. Component contract cards

### Button
- Variants: primary, secondary, quiet, destructive, link.
- States: default, hover, focus-visible, pressed, disabled, pending.
- Pending state prevents duplicate submission and announces progress.
- Destructive actions are not disguised as ordinary primary actions.
- Use a link for navigation and a button for an action.

### Form field
- Visible label, hint, required/optional indication and field-level error.
- Error connected with `aria-describedby`.
- Preserve user input after server validation failure.
- Validation timing is consistent; do not announce every keystroke unnecessarily.
- IME composition is respected.

### Dialog / confirmation
- Semantic dialog or alertdialog according to urgency.
- Focus moves into the dialog and returns to the invoking control.
- Escape/cancel behavior is deliberate.
- Consequential action summary lists target and effects.
- Default focus should favor the safer action when appropriate.
- No hidden action execution before confirmation.

### Menu / command palette
- Keyboard navigation, typeahead, escape and focus restoration.
- Command availability reflects current capability state.
- Commands call existing operations.
- Disabled commands explain why when useful.
- Shortcuts do not fire while the user is composing text or typing in an editable control.

### Table
- Real header/cell semantics and caption/accessible name.
- Keyboard-scrollable overflow region.
- Sort state and row selection announced.
- Mobile adaptation preserves row-to-label relationships.
- Virtualization only with evidence and semantic equivalence.

### Status / badge
- Text label always carries meaning; color is supplementary.
- Distinguish current state from historical event.
- Do not show success for “queued” or “accepted” operations that have not completed.

### Toast / alert
- Toasts are concise, noncritical and nonblocking.
- Persistent/critical failures use an in-context alert.
- Avoid duplicate announcements and disappearing error messages.
- Include a retry only when retry is safe.

### Tabs / navigation
- URL represents navigable state where appropriate.
- Keyboard behavior matches the chosen pattern.
- Selected state is programmatically exposed.
- Do not use tabs as decorative buttons.

## 4. Accessibility baseline

Target WCAG 2.2 AA for critical user journeys. Automated tooling is a floor, not acceptance by itself.

Manual checks:
- complete core journeys by keyboard only;
- visible focus is never obscured;
- screen-reader labels and live announcements are meaningful;
- dialog focus trap/return works;
- zoom and text enlargement do not hide actions;
- contrast and non-color status cues pass;
- reduced motion is honored;
- touch targets are usable;
- charts, diagrams, images and complex tables have alternatives.

## 5. Streaming accessibility

- Announce milestone changes, not every token.
- Use a stable live region for “response started”, “response complete”, “response interrupted” and actionable errors.
- Do not repeatedly steal focus as new content arrives.
- Preserve reading position when the user scrolls upward.
- Provide a clear jump-to-latest control.
- Keep stop/cancel available and labeled.

## 6. Nepali / Devanagari and mixed-script support

- Verify actual font coverage for Nepali/Devanagari, Latin, punctuation and mixed scripts.
- Test line-height, shaping, wrapping and fallback fonts.
- Enter-to-send must ignore active IME composition.
- Search, selection and token boundaries must not split grapheme clusters incorrectly.
- Normalize text only where semantics permit; preserve original source text for display/provenance.
- Use logical CSS properties (`margin-inline`, `padding-block`, `inline-size`) instead of left/right assumptions.
- Include mixed-script golden fixtures and real device/browser checks.

## 7. Responsive behavior

Define breakpoints from layout needs, not device names alone. Test:
- navigation collapsed/expanded;
- composer visible with virtual keyboard;
- list/detail transition to stacked or sheet layout;
- code/table/diff horizontal overflow;
- modal sizing and safe-area insets;
- touch and pointer interactions;
- portrait and landscape.

## 8. Design-system governance

Each shared component entry should include:
- owner and usage intent;
- API/props and variants;
- supported states;
- accessibility behavior;
- responsive behavior;
- do/don't examples;
- visual regression fixture;
- migration/deprecation notes.

A component is not “shared” merely because it is in a common folder. Shared means multiple workspaces use the same tested behavior and semantics.
