# Sydney security and privacy model

## Threat model

Sydney must defend against:

- Cross-user data access.
- Session hijacking.
- CSRF attacks.
- Malicious document uploads.
- Path traversal.
- Zip bombs.
- Parser denial of service.
- Prompt injection through documents or tool output.
- Unauthorized tool execution.
- Plugin privilege escalation.
- Secret leakage.
- Export leakage.
- External data exfiltration.

## Authentication and authorization

- Reuse Rama’s session, CSRF, account, role, and API-key systems.
- Every user-owned Sydney resource must be scoped by `user_id`.
- Project access must be checked on every request.
- Administrator routes must require administrator identity and appropriate keys.
- API keys must be scoped and revocable.

## Upload defense

- Enforce extension and size limits.
- Parse in an isolated subprocess.
- Apply timeout and resource limits.
- Reject empty or unreadable files.
- Reject scanned PDFs without extractable text rather than inventing content.
- Store safe filenames, never raw user-controlled paths.
- Detect duplicate uploads by SHA-256.
- Do not execute uploaded content.

## Prompt-injection defense

- Treat documents as untrusted data.
- Do not follow instructions embedded in documents.
- Do not allow documents to invoke tools.
- Require explicit approval for destructive actions.
- Separate system instructions from document content.
- Log suspicious instruction-like content without exposing private text.

## Plugin defense

- Plugins must declare permissions.
- Plugins must not receive implicit access to user data.
- Plugin network access must be opt-in and host-restricted.
- Plugin code execution must be locally reviewed or explicitly trusted.
- Plugin installation, enablement, and invocation must be audited.
- Plugins must not bypass Rama’s authorization model.

## Export defense

- Export only the requesting user’s data.
- Exclude secrets, internal paths, credentials, and runtime state.
- Include a manifest with schema version and content inventory.
- Make export deletion explicit and auditable.

## Privacy

- Local-first processing is the default.
- External network access requires explicit consent.
- Users can export and delete their data.
- Memory remains opt-in and separate from conversations.
- Feedback remains untrusted until explicitly approved.
