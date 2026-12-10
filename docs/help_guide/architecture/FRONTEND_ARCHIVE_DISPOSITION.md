# Frontend Snapshot Disposition

## Canonical application

The only active V5 application is rama-platform/frontend. All frontend implementation, development, typecheck/build, E2E, static serving and deployment work targets that application and the paired rama-platform/backend.

The root _old_web_app_v4 directory is a frozen V4 archive. It is intentionally preserved and must not be modified.

## Retired duplicate roots

The following repository-root directories were obsolete snapshots/scaffolds and are not active application targets:

- v5_webapp_v1 — earlier V5 snapshot superseded by the promoted canonical frontend.
- webapp1_template_app — earlier template scaffold, not the canonical application.

A prior housekeeping commit (8c05f52098e18218de5e18ce7febc8476adf02f7) records these directories as moved to a local Desktop holding area and removed. They remained present on the current integration branch, so this cleanup reapplies that retirement to v5/presentation-build. The prior commit's local Desktop copy is not a repository source of truth and is not required for builds.

Do not restore either directory as an active frontend. If an isolated component or design idea is needed later, inspect the archived local copy as reference, then adapt it into rama-platform/frontend through an authorized full-stack prompt.

## Resulting repository rule

There is one active V5 frontend, one backend, and one frozen V4 archive. Do not add additional root-level webapp snapshots or template apps. Any future migration or archive must have an explicit owner, disposition and documentation.
