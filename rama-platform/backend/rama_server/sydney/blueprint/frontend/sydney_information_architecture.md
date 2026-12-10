# Sydney frontend information architecture

## Primary navigation

```text
Chat
Projects
Knowledge
Models
Settings
```

## Project workspace

```text
Project
├── Overview
├── Chats
├── Documents
├── Research
├── Sources
├── Summaries
├── Notes
├── Exports
└── Settings
```

## Chat message anatomy

```text
Assistant answer
├── Answer body
├── Confidence / uncertainty notice
├── Sources panel
├── Conflict notice
├── Retrieval details
├── Read aloud
├── Copy / export
└── Feedback
```

## Progressive disclosure

Keep the default chat simple:

- Composer
- Answer
- Sources toggle
- Read aloud
- Feedback

Place advanced controls behind clear entry points:

- Retrieval details
- Conflict review
- Tool permissions
- Document analysis
- Project settings
- Export options

## Accessibility requirements

- All interactive controls need accessible names.
- Modals must trap focus and restore focus on close.
- Live regions must announce upload, parsing, generation, and speech status.
- Keyboard users must reach every feature.
- Color must not be the only indicator of state.
- Motion must respect reduced-motion preferences.

## Design principles

- Calm, editorial, research-oriented visual language.
- Clear hierarchy between answer, evidence, and actions.
- No dark-pattern urgency or manipulative prompts.
- Source transparency should feel empowering, not intimidating.
- Advanced power should not clutter beginner workflows.
