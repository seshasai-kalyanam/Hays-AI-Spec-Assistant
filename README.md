# Hays Specifications Assistant

Streamlit app for querying construction specification PDFs on electrical and related building projects. Administrators publish specs into a Neon catalog. Employees sign in with Auth0, pick **Department → Project → Document**, and chat against that file. Answers come from OpenAI using retrieved specification excerpts (hybrid search over pgvector + keywords). The original PDF stays in Neon and opens in the page viewer with citations.

Maintained by Hays Electrical Services. Contact: [sesha.kalyanam@hayselectrical.com](mailto:sesha.kalyanam@hayselectrical.com).

**This `dev_v2` Cloud app:** [dev-v2-hays-ai-spec-assistant-jnoscglij4uhvg2pcetwqp.streamlit.app](https://dev-v2-hays-ai-spec-assistant-jnoscglij4uhvg2pcetwqp.streamlit.app)

Repository: [github.com/seshasai-kalyanam/Hays-AI-Spec-Assistant](https://github.com/seshasai-kalyanam/Hays-AI-Spec-Assistant), branch **`dev_v2`**, main file `app.py`.

---

## What changed on `dev_v2`

Employees no longer type an email or re-upload the same PDF every session. Admins own the catalog. Regular users only select published documents. Auth0 is the sign-in path. Usage and estimated cost are stored in Neon.

---

## For employees

1. Open the Cloud URL and **Log in** with an authorized Hays account (Auth0). Email must be verified and on an allowed domain (typically `hayselectrical.com`).
2. Choose **Department → Project → Document**. Only **processed and published** specs appear.
3. Chat immediately. The PDF loads in the right pane. No re-upload.

**Chat (Home, `app.py`)**

- Default model `gpt-6.1-sol`. Settings also offers `gpt-6.1-terra` and `gpt-6-astra`.
- Follow-ups: draft email, draft RFI, make checklist, show source excerpts, find related sections.
- **View source** jumps the PDF viewer to the cited page (`utils/pdf_citation_viewer.py`, [streamlit-pdf-viewer](https://pypi.org/project/streamlit-pdf-viewer/)).
- Helpful / not helpful feedback is stored with the prompt log.
- Collected Responses: save, edit, export Markdown or Word.
- Recents: reopen threads for the **selected document**, new chat, rename, remove from visible history. Switching documents isolates chat context.
- Estimated AI cost under each new assistant response (from token usage × rates in Admin → Pricing).
- Appearance: Streamlit menu **⋮ → System / Light / Dark**.

**Spec. Compliance Review Checklist** (`pages/spec_checklist.py`, sidebar **Tools**)

- ~384 prompts from `db/prompts.csv`, aligned to the Hays Word template.
- Uses the **same published PDF** selected on Home (not a per-user re-upload).
- Auto-fill selected fields in batches of 10 from retrieved excerpts.
- Later runs skip rows that already have answers. Clear a row to re-run it.
- Statuses include answered, Needs review, Not found in specification, and error.
- Export Word (`.docx`) from the official template, or Markdown (full, answered only, or not-in-spec).

Regular users cannot upload, process, publish, archive, edit catalog data, change permissions, or open Admin pages.

---

## For administrators

Admins keep full chat access. Sidebar **Admin catalog** and **Admin analytics** appear only for Admin / Super Admin.

**Admin catalog** (`pages/admin.py`)

- **Departments** — create, edit name/description, set active / inactive / archived.
- **Projects** — under a department: name, project number, description, status.
- **Documents** — upload PDF(s) under a project (app limit **200 MB** per file; Streamlit upload max 1 GB). Processing job is queued in Neon. Publish only after `lifecycle_status = processed`. Unpublish, archive, replace (new version). If the PDF is already indexed on this Neon branch, **Attach existing index** (or pick a ready index) instead of re-embedding.
- **Jobs** — pending / processing / processed / failed. **Complete with existing index** reuses a ready hash match. Jobs run **in the Streamlit process**, not a separate worker. Closing the browser leaves the job row in Neon; another admin session can continue it.
- **Permissions** (Super Admin) — grant or revoke Admin / Super Admin in Neon. Auth0 is not used for app roles.
- **Pricing** (Super Admin) — USD per 1M tokens (input, cached input, output, embedding). Rates are snapshotted onto each usage row. Changing a rate does not rewrite history. Chat model rates are entered here; embedding `text-embedding-3-large` is seeded at $0.13 / 1M.

**Admin analytics** (`pages/admin_analytics.py`)

- Usage totals, chat vs ingestion cost, published-document count, CSV export. Chat content is not shown.

**Super Admin bootstrap:** put verified Hays emails in `[auth].SUPER_ADMIN_EMAILS`. The first sign-in grants Super Admin if none exists. Later grants/revokes are in Admin → Permissions. The last Super Admin cannot be revoked.

---

## How documents are stored and searched

Everything is in **Neon Postgres** (the database in `[neon_db]`). There is no S3 bucket and no PDF folder on disk.

Two layers:

| Layer | Tables | Role |
|---|---|---|
| Catalog | `hays_spec_departments`, `_projects`, `_catalog_documents`, `_document_versions`, `_document_blobs`, `_document_processing` | What people pick, publish, and view |
| Search index | `hays_spec_documents`, `hays_spec_chunks` | Embeddings used to answer questions |

- **PDF bytes** live in `hays_spec_document_blobs.bytes` (`bytea`), keyed by SHA-256 `content_hash`. The viewer reads this blob. Postgres `bytea` max is 1 GB.
- **Search text + vectors** live in `hays_spec_chunks` after CSI-style section chunking and `text-embedding-3-large` (1536 dims, halfvec). Identical file hash reuses a ready index.
- Home dropdown shows a file only when catalog `lifecycle_status = processed`, `publication_status = published`, and `vector_document_id` points at a ready index row.
- Scanned PDFs with no text layer are rejected. Image-only pages need OCR before upload.

**Identity and usage**

- `hays_spec_app_users` — Auth0 issuer + `sub`
- `hays_spec_admins` — roles
- `hays_spec_ai_usage` — token counts and estimated cost
- `hays_spec_audit_logs` — admin actions
- `hays_spec_logs` / `hays_spec_chat_threads` — prompt logs and Recents

Chat cost formula (when rates exist for that model):

`(new input tokens × input_rate + cached tokens × cached_rate + output tokens × output_rate) / 1,000,000`

New input = `input_tokens − cached_tokens`. Reasoning tokens are not billed on top of output.

---

## Sign-in and secrets

Do not commit `.streamlit/secrets.toml`. Copy `.streamlit/secrets.example.toml`. Auth0 dashboard steps: [`docs/AUTH0_SETUP.md`](docs/AUTH0_SETUP.md). Reuse the existing Auth0 app **Hays Specifications Assistant**. Do not create a second application. App authorization is Neon roles, not Auth0 RBAC.

**Required names**

- `OPENAI_API_KEY` (top of the file, above every `[section]`)
- `[auth]`: `redirect_uri`, `cookie_secret`, `SUPER_ADMIN_EMAILS`
- `[auth.auth0]`: `domain`, `client_id`, `client_secret`, `server_metadata_url`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS`, optional `ALLOWED_CONNECTIONS`
- `[neon_db]`: `user`, `password`, `host`, `database`, `port`, `TABLE_NAME`, `CHAT_THREADS_TABLE_NAME`

Use a **Neon branch** for this `dev_v2` app so Cloud/local work does not write production data. Point `host` at that branch’s pooler.

### Redirect URI (must match Auth0 Allowed Callback URLs exactly)

| Where | `[auth].redirect_uri` |
|---|---|
| Local | `http://localhost:8501/oauth2callback` |
| This Cloud app | `https://dev-v2-hays-ai-spec-assistant-jnoscglij4uhvg2pcetwqp.streamlit.app/~/+/oauth2callback` |

Community Cloud requires the `/~/+/oauth2callback` path.

**Auth0 Allowed Callback URLs** (both, comma-separated):

```
http://localhost:8501/oauth2callback
https://dev-v2-hays-ai-spec-assistant-jnoscglij4uhvg2pcetwqp.streamlit.app/~/+/oauth2callback
```

**Allowed Logout URLs and Allowed Web Origins:**

```
http://localhost:8501
https://dev-v2-hays-ai-spec-assistant-jnoscglij4uhvg2pcetwqp.streamlit.app
```

Local secrets keep the localhost callback. Streamlit Cloud **Settings → Secrets** must use the Cloud callback above. Generate `cookie_secret` with a long random string (32+ characters).

---

## Run locally

```
git clone -b dev_v2 https://github.com/seshasai-kalyanam/Hays-AI-Spec-Assistant.git
cd Hays-AI-Spec-Assistant
python -m venv venv
venv\Scripts\activate.bat
pip install -r requirements.txt
copy .streamlit\secrets.example.toml .streamlit\secrets.toml
```

Edit `.streamlit/secrets.toml` (never commit it), then:

```
streamlit run app.py
```

Open `http://localhost:8501`. If Streamlit binds another port, add that callback in Auth0 too.

---

## Deploy

This Cloud app deploys from GitHub branch **`dev_v2`**, main file `app.py`. A push to `dev_v2` rebuilds **this** Streamlit app only.

- Do not push secrets.
- Do not treat this README’s Cloud URL as the production `main` app. Production (if deployed separately from `main`) uses a different hostname.
- Paste Cloud secrets in Streamlit **Settings → Secrets**, including the Cloud `redirect_uri`.

---

## Limits and notes

- App PDF storage check: **200 MB**. Streamlit `maxUploadSize`: **1024 MB**. Neon `bytea`: **1 GB** max per value.
- Processing is not a background Cloud worker; an open or later Streamlit session claims jobs.
- `qa/` and `qa_checklist/` are older scripts (Gemini / OpenRouter). The running app does not need `GEMINI_API_KEY` or `OPENROUTER_API_KEY`.

Hays Specifications Assistant · © 2026
