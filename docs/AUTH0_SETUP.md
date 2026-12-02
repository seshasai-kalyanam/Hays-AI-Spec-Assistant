# Auth0 dashboard checklist — Hays Specifications Assistant

Live OAuth has **not** been verified in this change set. Complete these steps in the existing Auth0 application named **Hays Specifications Assistant**, then tell Cursor to run live sign-in tests.

Do not create a second Auth0 application. Do not enable trial-only or paid Auth0 products (Organizations, premium RBAC, paid Actions beyond the Free plan). Application authorization lives in Neon (`hays_spec_admins`), not Auth0 roles.

## Application type

- Regular Web Application (Streamlit `st.login("auth0")` / Authlib)

## URLs (Auth0 Application Settings)

Allowed Callback URLs (must match `[auth].redirect_uri` exactly):

- Local default: `http://localhost:8501/oauth2callback`
- If Streamlit binds another port (the terminal prints the URL), add that port as well, e.g. `http://localhost:8502/oauth2callback`
- Streamlit Community Cloud: `https://YOUR-APP.streamlit.app/~/+/oauth2callback`  
  Current production hostname from the previous README: `https://hays-ai-spec-assistant-feqtolhixqjrsbc47rppmm.streamlit.app/~/+/oauth2callback`

Allowed Logout URLs and Allowed Web Origins:

- `http://localhost:8501`
- `http://localhost:8502` (if used)
- `https://YOUR-APP.streamlit.app`

## Secrets / variable names (no values in git)

| Location | Names |
|---|---|
| `.streamlit/secrets.toml` top level | `OPENAI_API_KEY` |
| `[auth]` | `redirect_uri`, `cookie_secret`, `SUPER_ADMIN_EMAILS` |
| `[auth.auth0]` | `domain`, `client_id`, `client_secret`, `server_metadata_url`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS`, optional `ALLOWED_CONNECTIONS` |
| `[neon_db]` | `user`, `password`, `host`, `database`, `port`, `TABLE_NAME`, `CHAT_THREADS_TABLE_NAME` |

See `.streamlit/secrets.example.toml`.

## Organizational identity

- Restrict the Auth0 application to the approved Hays Microsoft Entra ID enterprise connection if that connection exists on the **current Free plan**. If it does not, do not assume trial entitlements; use the already-approved organizational connection and record the name.
- Disable unused login methods for this application (personal DB, social, unapproved guests) after checking impact on other apps on the tenant.
- `ALLOWED_DOMAINS` must list the confirmed Hays email domain(s). Do not guess additional domains.
- Optional `ALLOWED_CONNECTIONS`: set to the Auth0 connection name once you have confirmed it appears on the ID token. If the claim is missing, leave the list empty so verified domain users are not locked out.
- Unverified emails are rejected in application code (`email_verified` must be true).

## Super Admin bootstrap

1. Add your verified Hays email to `[auth].SUPER_ADMIN_EMAILS`.
2. Sign in once. If the `hays_spec_admins` table has no active Super Admin, that email is granted Super Admin.
3. Further grants and revokes happen in **Admin → Permissions**. Removing an email from secrets does not revoke an existing assignment; use the Permissions UI.
4. The last active Super Admin cannot be revoked.

## Issuer / domain

- Tenant domain: the `domain` value in `[auth.auth0]`
- Issuer: `https://<domain>/`
- Users are keyed by `issuer + sub`, not email.

## After you configure the dashboard

Ask for live tests of: approved Hays login, personal/external rejection, unverified email, logout, and expired session. Do not mark those passed until they run against the real tenant.
