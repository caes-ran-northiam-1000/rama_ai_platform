# Rama Repository Hub

The Repository Hub is the product surface for repository collaboration and engineering inside the canonical Rama web application. It is mounted at /api/v6/repository and uses the existing GitHub OAuth, Engineering registration, account, encryption and rate-limit boundaries.

## Capabilities

- **GitHub Pull Request Review Studio:** open PR metadata, changed-file patches, reviews and discussion; submit top-level reviews and up to 30 line-specific inline comments in a single GitHub review. Inline comments are restricted to files changed in that PR; GitLab, Bitbucket and Gitea/Forgejo retain their native top-level review/comment capabilities.
- **CI/CD Pipeline Control Center:** discover pipeline runs across connected forges; for GitHub, inspect jobs/steps, dispatch manual workflows, cancel runs, rerun failed jobs or rerun all jobs; for GitLab, inspect pipeline jobs (including retried jobs), cancel pipelines or retry failed/canceled jobs using GitLab's native pipeline API.
- **Worktree Task Orchestrator:** create and remove user/repository-scoped isolated Git worktrees at a selected base commit. It does not write task changes into the registered working tree.
- **AI Repository Copilot:** build a bounded evidence pack from a registered local repository (languages, entry points, commits, file tree, quality findings and selected text-source excerpts) and open it as a task in Rama chat.
- **Multi-Forge Integration:** reuse the existing account-scoped GitHub OAuth connection, plus per-user encrypted credentials for GitLab, Bitbucket Cloud, Gitea and Forgejo.
- **Git intelligence:** inspect branch/status/commit context, guide a known-good/known-bad binary-search investigation, preview and resolve a three-way text merge, save reviewed results into isolated task worktrees, and run a bounded repository hygiene scan.

## Connection and access model

GitHub is connected through **Settings → GitHub**. Repository Hub reuses that OAuth connection; it does not ask for a second GitHub token.

GitLab, Bitbucket Cloud, Gitea and Forgejo tokens are validated for length/control characters and verified against the provider's authenticated-user endpoint before they are stored in a dedicated per-user SQLite store under Rama's platform data directory. An invalid replacement token does not overwrite an existing working connection. The API never returns token material. Removing a connection deletes that user's credential record. Use tokens with the minimum repository permissions needed for the operations you plan to use.

Bitbucket Cloud always uses its official API. GitLab SaaS uses https://gitlab.com/api/v4 by default. Self-hosted GitLab, Gitea and Forgejo require an administrator-controlled host allowlist. For example, add this section to the active Rama config/config.json (merge it with the existing JSON object):

~~~json
{
  "repository_hub": {
    "allowed_forge_hosts": [
      "gitlab.internal.example",
      "git.internal.example",
      "git.internal.example:8443"
    ],
    "release_repository": "caes-ran-northiam-1000/rama_ai_platform"
  }
}
~~~

Restart the Rama backend after changing the allowlist. Enter the self-hosted forge's HTTPS origin in Repository Hub; Rama appends the provider API path (/api/v4 for GitLab and /api/v1 for Gitea/Forgejo). Hostname entries authorize standard HTTPS (port 443). A non-standard HTTPS port must be allowlisted as an exact `host:port` entry, for example `git.internal.example:8443`. Plain HTTP is accepted only for localhost development. DNS names and IP addresses that are not explicitly allowlisted are rejected.

Local repository intelligence is available only for repositories already registered in the Engineering workspace and only to an authenticated principal with the existing Engineering administrative scope. Remote forge actions use the connected user's token and the forge's own authorization checks.

## Safety boundaries

- Forge API calls are bounded by timeouts and response-size limits. Credential-bearing HTTP redirects are blocked unless a redirect target is one of the explicitly supported GitHub release asset hosts in the desktop updater.
- Copilot context is read-only. Source excerpts are limited by file size and total context size; symlinks, binary files, likely credential files and paths outside the registered repository are skipped. Credential-like literals are redacted before the prompt is sent to the regular Rama model.
- Repository quality findings are static signals, not a replacement for a dedicated SAST, dependency, license, secret-scanning or human security review. Findings identify paths and line numbers but never return matched secret values.
- Git bisect creates an ancestry-validated first-parent integration range and guides the user through midpoint good/bad decisions when the range is bounded to 500 commits. The guided result identifies the first bad integration boundary; it may not identify the original change on a merged side branch. Larger ranges must be narrowed or investigated with the included native Git bisect commands. Tests remain user-controlled and should run in a disposable task worktree; Rama does not execute arbitrary project scripts or change the registered repository's bisect state.
- Three-way merge previews independent edits and marks genuine conflicts. Users can edit the result and save it into a selected per-user task worktree. Existing files require a SHA-256 compare-and-swap precondition; symlink traversal, Git metadata paths, unbounded and non-text files are rejected. The registered working tree is never written and no commit is created.
- Worktrees are stored below a per-user/per-repository data-root directory. Task IDs are restricted to safe path segments and base revisions must be 7–40 character hexadecimal commit IDs. The worktree list reports clean/dirty state and changed-file entry counts. Deletion checks for modified and untracked files first; dirty task worktrees are preserved until the user saves/commits or explicitly handles those changes.
- GitHub inline review comments are validated against the pull request's changed-file list and the exact file-line/side positions parsed from its unified diff before submission. Changed-file pagination is bounded to 1,000 files; if the cap is reached, Rama refuses to comment on paths it could not verify. GitHub still performs its own final diff-position validation. COMMENT and REQUEST_CHANGES submissions also require a non-empty top-level review summary, in addition to any queued inline comments.
- GitHub Actions write operations require the connected token to have the corresponding repository Actions permission. A request being accepted by GitHub is not proof that the workflow itself succeeded.

## Provider feature coverage

| Provider | Repository listing | PR/MR detail | Comments / approvals | Pipeline summaries | Job inspection | Dispatch / controls |
|---|---:|---:|---:|---:|---:|---:|
| GitHub | Yes | Yes | Top-level reviews and line-specific inline comments | GitHub Actions | Jobs and steps (bounded to 1,000) | Dispatch, cancel, rerun failed or all |
| GitLab | Yes | Yes | Comments and approval; request-changes is not a native action here | Yes | Pipeline jobs, including retried jobs (bounded to 1,000) | Cancel, retry failed/canceled jobs |
| Bitbucket Cloud | Yes | Yes | Comments and approval; request-changes is not exposed here | Yes | Pipeline steps (bounded to 1,000) | Stop active pipeline |
| Gitea | Yes | Yes | Yes | Actions endpoint where enabled | Jobs and steps (bounded to 1,000) | Cancel active run; rerun completed run |
| Forgejo | Yes | Yes | Yes | Actions endpoint where enabled | Jobs and steps (bounded to 1,000) | Cancel active run; rerun completed run (v17+) |

GitLab nested-group repositories are addressed through validated, bounded namespace paths. GitLab retry re-runs failed or canceled jobs in the selected pipeline; it is not a full pipeline re-dispatch. Bitbucket Cloud pipeline inspection uses the native pipeline-steps endpoint, paginates the step list and enforces a 1,000-step retrieval ceiling. GitHub, GitLab, Gitea and Forgejo job lists use bounded pagination with a 1,000-job cap; Bitbucket pipeline step lists use a 1,000-step cap. Rama reports when a returned list is truncated. GitHub retains its separate rerun-all and manual dispatch operations. Bitbucket Cloud exposes a stop operation for active pipelines, not a full-run rerun operation. Gitea exposes workflow-run cancel and rerun endpoints. Forgejo v16 added workflow-run cancellation and v17 added full-run reruns; older Forgejo instances may not support both operations. These operations use the connected forge token and remain subject to provider-side permissions.

## Release and desktop updates

Tag a version such as v2.1.0 to invoke the Desktop Release workflow. It builds
the Launchpad controller and updater on Windows x64, Windows ARM64, Linux x64,
Linux ARM64 and macOS ARM64 using native runners, then publishes per-user installer/uninstaller
scripts and SHA-256 manifests with each package.

Download the ZIP and SHA256SUMS.txt from the same release. Before extracting
or executing anything from the ZIP, calculate its hash with the operating
system's trusted checksum utility and compare the result with the exact asset
entry in SHA256SUMS.txt:

~~~sh
# Linux x64
sha256sum RamaLaunchpad-linux-x64.zip
# Linux ARM64
sha256sum RamaLaunchpad-linux-arm64.zip
# macOS
shasum -a 256 RamaLaunchpad-macos-arm64.zip
~~~

Windows PowerShell:
~~~powershell
(Get-FileHash .\RamaLaunchpad-windows-x64.zip -Algorithm SHA256).Hash
(Get-FileHash .\RamaLaunchpad-windows-arm64.zip -Algorithm SHA256).Hash
~~~

Only after the digest matches should you extract the archive and execute the
included install.sh on Linux/macOS or install.ps1 on Windows:

~~~sh
bash ./install.sh
~~~

On Windows:
~~~powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
~~~

Installers create per-user application locations and desktop/start-menu
integration without changing Rama data, configuration, models or repositories.
Uninstall scripts remove the application and shortcuts only; user data stays
in place. The release includes stable Linux x64, Linux ARM64, Windows x64,
Windows ARM64 and macOS ARM64 packages. The Linux ARM64 build targets glibc 2.39 or newer, matching
the native Ubuntu 24.04 ARM release runner and current PySide6 ARM64 wheels.
macOS Intel is not currently published.

Every desktop ZIP contains a `RAMA-PLATFORM.json` descriptor identifying its
OS, CPU architecture, expected asset name and executable filenames. The updater
and all three bundled OS installers validate this descriptor against the current
host before replacing or copying any installed files; a checksum-valid package
built for another platform or architecture is rejected. Packages without the
descriptor are also rejected by direct installation, so releases built before
this safeguard must be rebuilt before they can be installed or applied with
the automatic updater.

The installed updater can stage a verified package for review.
Use the platform's installed updater path:

~~~sh
# Linux
~/.local/bin/rama-launchpad-update update
# macOS
"$HOME/Applications/RamaLaunchpad.app/Contents/MacOS/rama-launchpad-update" update
~~~

Windows PowerShell:
~~~powershell
& "$env:LOCALAPPDATA\Programs\RamaLaunchpad\rama-launchpad-update.exe" update
~~~

To explicitly download, verify the checksum manifest and apply the update,
close Launchpad first and add --install:

~~~sh
~/.local/bin/rama-launchpad-update update --install
~~~

macOS:
~~~sh
"$HOME/Applications/RamaLaunchpad.app/Contents/MacOS/rama-launchpad-update" update --install
~~~

Windows PowerShell:
~~~powershell
& "$env:LOCALAPPDATA\Programs\RamaLaunchpad\rama-launchpad-update.exe" update --install
~~~

Use --channel beta to select a prerelease, --destination to choose a staging
ZIP, or --install-dir together with --install to choose an install location.
The updater refuses to replace a running application, rejects unsafe ZIP
paths and unexpected files, verifies the archive before unpacking, and keeps
the previous executable as a .previous rollback copy. It never executes
downloaded code. On Windows, the currently running updater helper is not
replaced during its own update because Windows locks that executable; the
main app is updated, and the helper can be refreshed by running install.ps1
from the newly downloaded release package. Windows binaries are not currently
Authenticode-signed, so SmartScreen may show a publisher warning. macOS builds
are currently unsigned and not notarized, so macOS may show its standard
first-launch warning.

## API overview

- GET /api/v6/repository/forges
- PUT|DELETE /api/v6/repository/forges/{provider}/connection
- GET /api/v6/repository/forges/{provider}/repositories
- GET /api/v6/repository/forges/{provider}/repositories/{owner}/{repo}/pull-requests
- GET /api/v6/repository/forges/{provider}/repositories/{owner}/{repo}/pull-requests/{number}
- POST /api/v6/repository/forges/{provider}/repositories/{owner}/{repo}/pull-requests/{number}/reviews
- GET /api/v6/repository/forges/{provider}/repositories/{owner}/{repo}/pipelines
- GET /api/v6/repository/repos/{repo_id}/git|quality|worktrees
- POST /api/v6/repository/repos/{repo_id}/copilot/context|bisect/plan|worktrees
- GET|POST /api/v6/repository/repos/{repo_id}/worktrees/{worktree_id}/file
- POST /api/v6/repository/merge/preview
- GET /api/v6/repository/releases/latest

All routes share the application's authentication, CSRF, CORS, body-size, rate-limit and security-header middleware. The API docs are served from /api/docs when enabled.
