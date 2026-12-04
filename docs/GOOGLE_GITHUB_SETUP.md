# Google and GitHub setup (read-only; no secrets in this file)

JARVIS only reads. It cannot send, delete, forward, label, share, comment, push or change anything. No passwords are
ever requested: connections use OAuth (or a read-only token you create yourself) and can be revoked.

## Environment variable NAMES
`JARVIS_TOKEN_KEY` (required: encrypts stored tokens; losing it means reconnecting), `JARVIS_PUBLIC_URL` (or
`RENDER_EXTERNAL_URL`), `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GITHUB_OAUTH_CLIENT_ID`,
`GITHUB_OAUTH_CLIENT_SECRET`, optional `GITHUB_READONLY_TOKEN`, `MONGODB_URI` (so tokens survive Render restarts).
Without an external database, connections live in ephemeral storage and disappear on restart (`/status` says so).

## Google
1. Google Cloud Console: create a project, enable the Gmail, Calendar and Drive APIs.
2. OAuth consent screen, then create an **OAuth client (Web application)**. Authorized redirect URI:
   `https://<your-service>.onrender.com/oauth/callback/google`.
3. Scopes JARVIS requests (all read-only): `gmail.readonly`, `calendar.readonly`, `drive.metadata.readonly`
   (file names/dates only). Contacts (`contacts.readonly`) is off unless you run `/connect google contacts`.
4. In Telegram: `/connect google`, open the link, approve. `/connections` shows status, `/disconnect google` revokes
   at Google and deletes the stored token.
**Testing status:** Google OAuth apps whose publishing status is "Testing" can have refresh tokens that expire after
about 7 days (verify against Google's current documentation). JARVIS detects this: `/connections` shows "needs
re-authorization" and `/connect google` repeats the flow. Publishing the app, or verification for sensitive scopes,
changes this: check the current Google rules.

## GitHub
Classic OAuth scopes such as `repo` can WRITE, so they are not used. Choose one:
* **GitHub App (recommended):** create a GitHub App with read-only permissions only (Metadata, Contents, Issues,
  Pull requests: Read-only), callback URL `https://<your-service>.onrender.com/oauth/callback/github`, then
  `/connect github`.
* **Fine-grained personal access token, read-only:** create it yourself with read-only repository permissions and set
  `GITHUB_READONLY_TOKEN`. Revoke it in GitHub settings when you no longer want access.

## What JARVIS does with your data
Emails: headers and snippets are listed; a body is fetched only when you ask (`/email read <id>`), summarized in
memory (extractive, no LLM) and not stored. Lists show subjects only by default (`/privacy email summaries`
adds snippets). `/privacy gmail|calendar|drive|github off` switches a service off.

## Drafting and a future "send"
`/email reply <id> accept|confirm|decline|more_time|info` produces draft text for you to copy. Sending would need a
separate `gmail.send` scope, a new consent screen and per-message approval through the approval gate. That is
deliberately not implemented and needs your separate explicit approval before anyone builds it.

## Verification status
Mock-provider checks only (state/PKCE, encryption, refresh, revoked grant, read-only allowlist). Real Google and
GitHub flows are UNVERIFIED until you supply credentials.
