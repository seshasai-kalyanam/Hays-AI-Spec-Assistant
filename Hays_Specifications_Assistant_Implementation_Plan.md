# Hays Specifications Assistant — Implementation Requirements

## 1. Objective and non-negotiable constraints

Enhance the existing **Hays Specifications Assistant**, a Python/Streamlit application using Auth0, an existing database, persistent document assets and an existing document-processing/RAG pipeline. This is **not ProjectIQ**.

Currently, users enter their email and upload the same document in every new session. Previously processed documents may be recognized, but repeated uploading is unnecessary. Replace this workflow with a centralized, administrator-managed document catalog and authenticated, read-only document selection for regular employees. Add response-level AI cost tracking and organized usage reporting.

- Keep Streamlit, Auth0, the existing database, deployment, models, storage and retrieval pipeline wherever practical.
- Preserve existing branding, styling, response quality, citations, document viewer, highlighting, page/section references, chat functionality and other working features. Preserve existing highlighting behavior; do not indiscriminately highlight entire responses or pages.
- Do not rebuild the application, introduce a new frontend framework, or add paid authentication services. Introduce additional components only if necessary for reliability/security, explain the rationale and cost, and prefer existing infrastructure.
- Reuse the existing Auth0 application named **Hays Specifications Assistant**. OAuth/OIDC was previously implemented but disabled in code; restore it.
- Target zero additional authentication subscription cost under the applicable Auth0 Free plan. Do not rely on trial-only or premium features. Hosting, storage, processing and AI consumption are separate costs.
- Implement actual changes, not just an architectural proposal. Do not claim untested features are working.

## 2. Repository assessment before implementation

Inspect the existing entry point, Streamlit version and navigation, dependencies, configuration and deployment files, Auth0 code, database schema/migrations, storage, document hashing and indexing, OCR/extraction, embedding and retrieval paths, chat sessions, model calls and existing usage tracking. Trace a document from upload through processing, storage, selection, retrieval, response, citations and rendering.

Identify reusable modules and existing records; establish a baseline for regression testing. Review the working tree and preserve unrelated changes. Do not commit credentials, overwrite unrelated work, deploy to production, or perform destructive database operations without approval. Produce a concise implementation plan and then proceed with safe code changes and non-production tests. Document blockers rather than inventing missing configuration.

## 3. Regular-user experience

Replace user-side upload and manual email entry with the following workflow:

1. Open the application URL and authenticate using an authorized Hays organizational account through Auth0.
2. Display three clear dependent dropdowns: **Department → Project → Document**.
3. Show projects belonging to the selected department and published, successfully processed documents belonging to the selected project, filtered by the user's access permissions if applicable.
4. On selection, load the existing original file and processed assets automatically. Update the main heading to the selected document's filename; preserve application branding separately.
5. Immediately allow chat with the selected document, including all existing viewer, citation, highlight and response features.
6. Display a small estimated AI response cost beneath every assistant response, including historical responses where recorded.

Use native Streamlit controls (`st.selectbox`, `st.title`, `st.caption`, etc.) consistent with existing styling. Support search/filtering for large catalogs where practical. Reset dependent selections when a parent selection changes; handle empty catalogs, unavailable assets and errors clearly. Avoid implicit AI requests when selecting a document. Allow switching documents without a manual browser refresh; maintain separate document-specific chat contexts and never leak messages or retrieval results between documents or users.

Users can start new chats and access their own historical sessions where supported. They must never have to re-upload a document. Browser refreshes, new sessions and application restarts must not cause reprocessing or loss of persisted assets. Restore a valid previous selection where practical; otherwise present the catalog.

Regular users cannot upload, process, reprocess, publish, delete, edit, replace or archive documents, create or modify departments/projects, change permissions, or access administrator-only pages, operations or other users' private chats.

## 4. Administrator portal

Create a protected Admin section using the existing Streamlit navigation architecture (e.g. `st.navigation`/`st.Page` if compatible). Keep it visually consistent with the current app. Admins retain normal assistant access. Hide Admin navigation from regular users and enforce permissions in server-side Python operations and any existing APIs, not merely the UI.

### Department management

Create departments, edit names/descriptions, activate/deactivate/archive, and view associated projects, documents and usage. Prevent accidental duplicate names according to sensible uniqueness rules.

### Project management

Create projects under departments; support project name, project number, description and status. Edit, archive or deactivate projects and view related documents. Validate parent relationships and access on every operation.

### Document management

- Upload one or more supported documents under a selected department/project.
- Validate file type, size and safe filenames; use stable storage identifiers rather than trusting filenames as paths.
- Invoke the existing document-processing pipeline and show persistent status, progress and errors.
- Show filename, size, page count (where available), upload/processing timestamps, uploader/processor, version and processing cost.
- Support retrying failed processing, publishing/unpublishing, archiving and replacement/version history. Prefer soft deletion/archival to preserve historical records; destructive deletion requires explicit authorization and appropriate retention rules.
- Only expose successfully processed and explicitly published documents with available assets to regular users.
- Suggested lifecycle: uploaded, pending, processing, processed, published, failed, archived. Separate processing and publication state if cleaner for the current schema.
- Reuse content hashes and existing deduplication; do not repeat OCR, embeddings or indexing for identical assets compatible with the current pipeline. Keep catalog associations and permissions separate from physical asset deduplication. Do not grant access to another project just because content hashes match.
- Make processing jobs durable and independent of the admin keeping a browser open. Reuse existing workers/job infrastructure; if absent, select the simplest reliable deployment-compatible mechanism, document any required infrastructure and cost. An in-memory thread alone is not a durable job system.
- Handle concurrent submissions, retries, partial failures and orphaned assets; publish only after required artifacts are validated.

## 5. Auth0 authentication — same application for all employees

The existing Auth0 dashboard application is named **Hays Specifications Assistant**. Re-enable the existing authentication code rather than creating a second application or switching providers. The tenant was shown as a development tenant with an expiring premium trial; do not assume trial entitlements remain available.

### Authentication flow

- Use the same Auth0 OAuth/OIDC sign-in for regular users, Admins and Super Admins.
- Restrict access to the confirmed Hays organizational domain(s) and trusted organizational identity connection. Do not guess the domain or tenant ID. Obtain values from existing configuration or list them as required manual inputs.
- Prefer the Hays Microsoft Entra ID enterprise connection if it is the approved existing identity provider and available on the applicable Auth0 Free plan. If another approved organizational connection is already configured, reuse it. Do not silently substitute a weaker login method.
- Validate the verified identity and applicable token signature, issuer, audience, expiration, nonce/state and organizational claims through the supported SDK/OIDC flow. Validate tenant/connection membership where available. An email suffix alone, especially an unverified email, is not sufficient proof of employment or organization membership.
- Reject personal accounts, external accounts and unauthorized identity connections. Consider guest accounts explicitly; default to denying unapproved guests. Disable unnecessary login methods in Auth0 for this application, subject to impact on other apps.
- Upsert the user record after successful authorization, identifying users by stable issuer + subject (or equivalent verified immutable identity), not just mutable email. Do not merge legacy email-only records without a verified, unambiguous migration strategy.
- Require authentication before any protected document, chat, analytics or admin operation. Handle logout, expiration, invalid sessions and denied login cleanly. Address account deactivation and session lifetime using the existing provider capabilities and documented organizational policy.
- Evaluate existing Auth0 integration versus native Streamlit OIDC (`st.login`, `st.user`, `st.logout`) if supported by the installed version. Prefer the working implementation; upgrade only when justified and regression-tested. Streamlit authentication is not application authorization.
- Store secrets securely in existing environment configuration, deployment secret store or Streamlit secrets; never hardcode or log secrets/tokens or commit `.streamlit/secrets.toml` containing real credentials.

### Free-plan requirement and external setup

Verify current Auth0 tenant/plan entitlements against official documentation and dashboard before relying on any enterprise connection or Action. Do not require premium RBAC, Organizations or paid authorization products. If an Auth0 Post-Login Action is needed, keep it compatible with available free entitlements and retain application-side authorization. Do not purchase subscriptions or configure paid services. Flag any tenant-specific restrictions or organizational consent requirements instead of bypassing them.

I will configure the Auth0 dashboard at the end. Provide exact values derived from the repository and deployment configuration for application type, allowed callback URLs, logout URLs, web origins where needed, issuer/domain, client ID, secret variable names, cookie secret if applicable, trusted connection and organizational tenant/domain. Include local and deployed URLs as appropriate; use clearly labeled placeholders when unknown. The callback URL is the running application's callback endpoint, not the Git repository URL. Document any enterprise connection/IT consent steps and required Action code. Do not expose real secrets.

Perform offline/mocked authentication and authorization tests first. Final live Auth0 validation is pending until I complete dashboard configuration. Never add a production auth bypass; any test identities must be isolated to tests. Recommend a company-controlled production tenant/credentials for confidential Hays documents, subject to IT approval.

## 6. Database-managed authorization

Authentication answers who the user is; the application database decides what the user can do. Do not create separate Auth0 applications for admins and users or depend on Auth0 premium roles.

| Identity / status | Application access |
|---|---|
| Unauthenticated or non-approved organization | Denied |
| Authorized Hays user without active admin assignment | Regular user |
| Authorized Hays user with active Admin assignment | Regular user + scoped admin operations |
| Authorized Hays user with active Super Admin assignment | All authorized administrative operations, including permission management |
| Revoked/inactive admin assignment | Regular user, if still authorized to sign in |

Create a dedicated `admins` table (or extend an equivalent existing table) linked to the verified user ID, with role, active status, granted_by, granted_at, updated_at, revoked_at and permission scope where relevant. Email can be displayed for administration but is not the authoritative identity key. Support multiple scoped assignments if needed; avoid unnecessary role-table complexity.

- All approved Hays employees receive ordinary user access by default to published catalog resources under the configured access policy. If department/project restrictions are needed, support explicit resource grants and enforce them consistently. Confirm policy before production use of confidential documents; do not publish restricted content broadly by accident.
- Admins can manage assigned departments/projects/documents and view corresponding analytics. Super Admins can manage admin assignments, scopes and system-wide analytics/audit logs. Ordinary admins cannot elevate themselves.
- Provide a secure initial Super Admin bootstrap (controlled database migration/command or configuration matched to a verified identity). Prevent accidental loss of the last active Super Admin where practical.
- Support granting/revoking admin access through the database and a protected Super Admin interface. Changes must not require an Auth0 configuration change, code redeployment or restart. Recheck permissions at privileged operation time, including already-open sessions.
- Enforce authorization centrally in server-side data access and mutations, page entry, document downloads/viewers, retrieval, history, analytics and any API endpoints. Deny by default when identity or permission checks fail.
- Do not expose a role-switching control in the real application. The UI role is derived from the authenticated identity and database.

## 7. Persistent document storage, selection and retrieval

Inspect existing storage before changing it. Persist the original file, document/version metadata, extracted text, OCR results, page metadata, embeddings, index references, citations and other required viewer assets using the current durable storage mechanism. Do not depend on ephemeral deployment disks or `st.session_state` for permanent data.

Use stable document/version identifiers and content hashes. Reuse processed assets without uploading or reprocessing. Scope retrieval, page access, source URLs and cached data to the authorized document version. Pin existing chat sessions to their original document version; define behavior for archived/unpublished versions so historical usage stays available without leaking restricted assets. Do not mix context across documents.

Preserve existing extraction, embedding, ranking, prompting, model routing, citations, document viewer and highlighting behavior unless a necessary integration fix is identified. Maintain retrieval quality and performance; document any changes and regression results.

## 8. Response-level AI costs

Display a small caption under each assistant response, e.g. `Estimated AI response cost: $0.0042` (illustrative only). Do not interrupt chat formatting or citations.

Instrument the existing model call paths. Capture actual reported usage whenever available for all operations attributable to one response: LLM input/output tokens, cached tokens, reasoning tokens where separately billed, embedding queries, reranking, vision/OCR, agent/orchestration and other billable AI calls. Aggregate all relevant calls by response/request ID. Do not double-count reasoning or cached tokens included in other usage totals. Account for retries and failed calls if billable; distinguish these from successful responses.

Use a central model pricing configuration/table keyed by provider, actual model/deployment, currency, effective date and billing unit. Support input, output, cached input and other relevant rates. Store the applicable pricing snapshot or reference so past costs do not change when prices update. Derive pricing from approved provider rates, not fabricated values. Use decimal/numeric precision; round only for display, and show enough decimals to distinguish small costs. If usage or rates are unavailable, label cost partial/estimated/unavailable instead of falsely reporting zero.

Track ingestion/processing costs separately from chat response costs; do not charge previous ingestion to every question. Track other AI expenditures separately when they cannot be attributed to a response. Clearly distinguish estimated AI API expenditure from actual invoices and total infrastructure cost. Do not expose provider credentials or contract-sensitive pricing details to unauthorized users.

## 9. Database schema, relationships and migrations

Inspect and reuse existing tables; this is a logical design, not a mandate to create redundant physical tables. Choose types and migration tooling appropriate to the existing database engine.

| Logical entity | Important fields / purpose |
|---|---|
| users | Stable verified issuer/subject, email, name, status, first/last login |
| admins | User FK, role, scope, active, grant/revoke metadata |
| resource_permissions | Optional department/project grants, if required |
| departments | ID, name, description, status, timestamps |
| projects | ID, department FK, project number/name, description, status |
| documents | ID, project FK, display filename, lifecycle/publication status, creator |
| document_versions | Document FK, version, content hash, storage/index references, size/page count, timestamps |
| document_processing | Version FK, job ID, status, progress, attempts, errors, actor, processing timestamps |
| chat_sessions | User FK, document/version FK, timestamps and session status |
| chat_messages | Session FK, message ID, role, content, citations as currently supported, timestamps, response/request association |
| ai_usage | Unique call/request identifier, response or processing job FK, model/provider, usage units, price reference, cost, category, status, timestamps |
| model_pricing | Provider/model, rates, units, currency, effective dates |
| audit_logs | Actor, action, resource, scope, timestamp, result and safe metadata |

Ensure Department → Project → Document → Version → Chat Session → Messages → AI Usage relationships are queryable. Keep user/admin and processing-job associations. Derive cost aggregates from a single consistent ledger; if materialized totals are used, reconcile them. Preserve historical department/project attribution if resources move. Keep records for archived resources and historical sessions according to the organization's retention policy.

Use primary/foreign keys, appropriate uniqueness constraints, indexes, transactions, UTC timestamps and precise cost types. Add idempotency constraints to prevent duplicate calls/records from Streamlit reruns and retries. Handle concurrent writes safely. Use parameterized queries. Minimize stored personal data and never store credentials or raw OAuth tokens in logs.

Provide versioned, non-destructive migrations and a rollback/restore procedure. Backfill legacy data only when mappings are verified; put unmapped documents into an admin-only review state rather than publishing automatically. Preserve already processed assets, existing sessions and historical records. Mark historical costs unknown where usage is missing; do not manufacture historical values. Test on a safe database copy before production migration.

## 10. Admin analytics and reporting

Build a native Streamlit dashboard using existing libraries/components, restricted by admin scope. Include date range and relevant department/project/document/user/model/session filters.

- Registered and active users (define active interval), departments, projects and published documents.
- Sessions, AI responses, input/output/other usage, average response cost, chat expenditure, ingestion expenditure and total tracked AI expenditure.
- Daily, weekly and monthly trends; frequently accessed documents and department/project/user breakdowns.
- Processing job status, failures, processing history and costs.
- Drill-down from department to project, document, user and session; reconcile displayed totals with underlying usage records.
- Authorized CSV exports where practical; apply the same scope to exports as to on-screen views.

Do not grant unrestricted access to employee chat content merely because someone can view usage analytics. Restrict detailed content separately, with an explicit business need and policy. Keep the dashboard understandable and do not introduce a separate paid BI platform.

## 11. Streamlit-specific reliability and security

- Use `st.session_state` only for transient per-session UI state, selected document and temporary interaction state. Persist authoritative records in the database/storage.
- Account for widget reruns, browser reconnects and session resets. Trigger uploads, processing, AI requests and writes only on intended actions; use persistent request/job identifiers and idempotent writes. Test double-clicks and interrupted requests.
- Use `st.cache_data` and `st.cache_resource` only for suitable data/resources. Do not globally cache private chat history, identity or mutable permissions. Authorize before fetching cached assets and scope by document/version and relevant security context. Invalidate affected caches on changes; never treat cache keys as access control. Ensure shared resources are thread-safe.
- Protect document viewer/download paths and index access, not just the chat UI. Prevent ID tampering and unauthorized direct page access. Avoid leaking protected storage URLs.
- Handle concurrent users and jobs with safe transactions and session isolation. Do not assume a single process or persistent local filesystem without verifying the deployment.
- Record administrative events: department/project changes, uploads, processing/retries, publication, archival/deletion, admin changes and significant denied access. Include actor, resource, timestamp, outcome and safe context; exclude secrets and unnecessary document/chat contents.
- Use existing secure deployment configuration, HTTPS and appropriate session/cookie handling. Check dependencies, error handling and file validation.

## 12. Implementation sequence

1. Assess the repository and establish baseline tests; identify external configuration blockers.
2. Implement safe database migrations, durable resource relationships, permissions and storage/retrieval integration.
3. Build admin catalog, processing, publication and permission management.
4. Build regular-user dropdown flow, document heading, existing viewer/chat integration and persistent sessions.
5. Instrument AI usage, central pricing and response captions; build scoped reporting and audit records.
6. Restore Auth0 and wire identity/authorization throughout. Implement authentication guards early in development; do not expose protected features before guards are complete.
7. Run unit, integration, concurrency, security and regression tests using safe environments; provide Auth0 dashboard instructions.
8. Once I update external Auth0 settings, perform live end-to-end authentication tests and document results. Do not mark these tests passed beforehand.

## 13. Mandatory acceptance tests

| Area | Acceptance criteria |
|---|---|
| Catalog | Admin creates department/project, uploads, processes and publishes a document; regular users see only permitted published documents. |
| Persistence | New users, browser refreshes, new sessions and application restarts load the existing file and assets without upload, OCR, embeddings or indexing. |
| Selection | Dependent dropdowns reset correctly, heading matches filename, switching versions/documents isolates chat and retrieval. |
| Regression | Existing chat quality, citations, highlights, viewer, page references and other features remain functional. |
| Authentication | Approved Hays identity accepted; external/personal/unverified/unapproved tenant or guest identities rejected; expired/invalid sessions handled. Live cases pending external configuration. |
| Authorization | Regular users cannot reach admin pages or invoke protected operations directly; cross-user history and unauthorized documents cannot be accessed through IDs, URLs, cache or API calls. |
| Admin scopes | Scoped admins cannot manage unrelated resources or elevate themselves; Super Admin can grant/revoke access, including revocation during an existing session. |
| Processing | Duplicate files do not cause unnecessary processing; simultaneous submissions, failed jobs, retries, worker interruption and browser closure are handled; unpublished/failed assets stay hidden. |
| Usage | Each new response has a cost caption; multi-call aggregation, cached/reasoning token treatment, failed calls, missing usage/rates and precision are tested. |
| Reporting | Session, user, project, department and application totals reconcile; ingestion costs are separate; exports obey permissions. |
| Streamlit | Reruns, double-clicks, refreshes, concurrent users, cache isolation and permission changes do not duplicate writes or leak data. |
| Migration | Existing records/assets preserved, legacy mappings handled safely, migration and rollback tested in non-production. |
| Free plan | No trial-only/premium dependency required; applicable Auth0 entitlements and organizational connection confirmed before live sign-off. |

Test actual functionality rather than only checking syntax. Use mocked identity flows for automated tests, with no bypass shipped to production. Report each scenario as passed, failed, not run or externally blocked, with evidence and commands where applicable.

## 14. Final deliverables from Cursor

- Summary of actual implemented changes and preserved functionality.
- Architecture/workflow and list of modified/new files.
- Updated schema/relationships, migrations and legacy backfill/rollback procedure.
- Initial Super Admin setup and grant/revoke instructions.
- Exact Auth0 dashboard configuration checklist, callback/logout URLs, allowed origins as needed, required environment variable names, trusted connection and any IT dependencies. Never include real secrets.
- Cost calculation, pricing configuration, usage ledger and analytics documentation.
- Deployment instructions, new dependencies/resources and estimated incremental costs if applicable.
- Test commands/results, regression and security validation, remaining limitations and external blockers.
- Clearly identify any decisions made without explicit guidance and any production steps requiring approval.

## Final instruction

Use your best technical judgment while keeping the implementation simple, secure, maintainable and cost-efficient. Preserve the existing Hays Specifications Assistant and its working pipeline. Do not stop after planning: implement the changes and validate them to the extent possible in the current environment. Do not silently replace the technology stack, invent database fields as if they already exist, guess the Hays domain, assume Auth0 trial features are free, or claim live OAuth has been verified before I complete the required external setup.
