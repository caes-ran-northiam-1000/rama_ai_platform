# GitHub integration

Rama supports account-scoped GitHub OAuth through the OAuth App **Device Flow**.
This lets a signed-in Rama user connect GitHub without entering a GitHub password
or pasting a personal access token into Rama.

## Configure the OAuth App

1. In GitHub, open **Settings → Developer settings → OAuth Apps** and select
   the OAuth App whose Client ID is used by Rama.
2. Enable **Device Flow** in that OAuth App's settings and save the change.
3. Configure the Client ID on the Rama backend:
   - Preferred: set `RAMA_GITHUB_CLIENT_ID=<your OAuth App Client ID>` in the
     backend process environment.
   - Or set `integrations.github.client_id` in Rama's active configuration JSON.
   - The backend must be restarted after changing the setting.
4. Keep the Rama data root and its `.secret_key` file durable across restarts.
   In production, set a stable `RAMA_SECRET_KEY` and protect it as a server
   secret. Losing/changing the encryption key means saved GitHub credentials
   can no longer be decrypted and each account must reconnect.

A device-flow OAuth App does **not** need its Client Secret on the Rama server.
The Client ID is not a secret. Never put a Client Secret, access token, refresh
token, or device code in frontend configuration, source control, logs, or issue
reports.

## Connect a user account

A user signs in to Rama, opens **Settings → GitHub integration**, and selects
**Connect GitHub**. Rama requests a device code from GitHub, displays the
one-time code and opens `https://github.com/login/device`. The user confirms
the authorization on GitHub. Rama polls at the interval provided by GitHub,
then validates the connected GitHub profile.

Device Flow must be enabled in the OAuth App. The device code and user code
expire (normally after 15 minutes); an expired attempt must be restarted.

Rama requests these OAuth scopes:

- `repo`: broad read/write access to public and private repositories the
  authorizing GitHub account can access. GitHub documents that this scope also
  covers some repository-related organization resources.
- `workflow`: create or update GitHub Actions workflow files.
- `read:org`: read-only organization membership and team information.
- `offline_access`: request an expiring access token and a refresh token.

The `repo` scope is broad. Rama intentionally does **not** request
`delete_repo` or `admin:org`; the generic repository API bridge also blocks
deleting a repository. GitHub still enforces the connected user's permissions,
organization policies, repository rules, and the scopes actually granted.
For narrower per-repository permissions, consider a GitHub App with selected
repository permissions rather than an OAuth App.

## Security and storage

- GitHub access tokens, refresh tokens, and pending device codes are encrypted
  using Rama's existing provider-vault encryption and stored in the platform
  SQLite database. Pending device flows expire and polling is rate-limited.
- Tokens are scoped to the signed-in Rama user. API operations require that
  user's interactive session and CSRF protection.
- The browser receives only the one-time user code and non-secret connection
  metadata. Tokens are never returned to the frontend.
- Expiring access tokens are refreshed server-side. GitHub rotates refresh
  tokens; Rama persists the replacement pair.
- **Disconnect** removes the stored credentials from Rama. To revoke the OAuth
  grant at GitHub too, open
  [GitHub Applications settings](https://github.com/settings/applications)
  and revoke the authorization there.

## API surface

All routes below require a signed-in Rama session:

- `GET /api/integrations/github/status`
- `POST /api/integrations/github/device/start`
- `POST /api/integrations/github/device/poll`
- `POST /api/integrations/github/device/cancel`
- `GET /api/integrations/github/repositories`
- `POST /api/integrations/github/request`
- `DELETE /api/integrations/github/connection`

The repository API bridge accepts a GitHub API path under
`/repos/{owner}/{repo}/...`, a method (`GET`, `POST`, `PUT`, `PATCH`,
or `DELETE`), optional query parameters, and an optional JSON object body.
It always connects to `api.github.com`; callers cannot supply a host or
authorization header. GitHub remains the authority for endpoint permissions.

Official references:

- [Authorizing OAuth Apps and Device Flow](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)
- [OAuth App scopes](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)
