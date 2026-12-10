# Sydney versioning and release policy

## Versioning

Use semantic versioning:

```text
SYDNEY_MAJOR.MINOR.PATCH
```

- **Major:** breaking API, data-model, permission, or migration change.
- **Minor:** backward-compatible feature addition.
- **Patch:** bug fix, documentation, or small improvement.

Example:

```text
Sydney 0.1.0 — prototype
Sydney 0.2.0 — workspace and documents
Sydney 0.3.0 — agent tools and plugins
Sydney 1.0.0 — stable platform contract
```

## Release channels

| Channel | Purpose | Stability |
|---|---|---|
| `dev` | Active development | No guarantee |
| `preview` | Internal testing | Experimental |
| `beta` | Selected users | Feature-flagged |
| `stable` | Default platform | Supported |

## Release rule

No feature enters `stable` until it has:

- Passed tests.
- Passed security review.
- Passed retrieval/quality gates where applicable.
- Been documented.
- Been feature-flagged.
- Been rollback-tested.
- Been reviewed by a human for answer quality where applicable.

## Data migrations

Every schema change must:

- Have a version.
- Have an upgrade path.
- Have a rollback path where feasible.
- Preserve user data.
- Fail loudly rather than silently corrupting data.
- Be tested against realistic and malformed inputs.

## Deprecation policy

Deprecations must:

- Be announced in the changelog.
- Remain available for at least one minor release when feasible.
- Provide a migration path.
- Not break existing user workflows without explicit notice.
