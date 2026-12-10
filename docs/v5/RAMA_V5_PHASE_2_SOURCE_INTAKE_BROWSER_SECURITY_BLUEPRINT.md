---
title: Rama V5 Phase 2 — Source Intake, Browser and Security Blueprint
version: 0.1
status: Prepared; requires live-repository validation and accepted Phase 1 contract reconciliation
authority: Subordinate to rama_v5.md, accepted ADRs, and verified repository behavior
created: 2026-11-26
scope: Phase 2 preparation
---

# RAMA V5 — PHASE 2 SOURCE INTAKE, BROWSER AND SECURITY BLUEPRINT

## 0. Purpose and status

This blueprint prepares the security and product architecture for Phase 2: Universal Knowledge Intake, Source Reading and Retrieval Integrity.

It is a preparation artifact, not an implementation authorization. It does not freeze API paths, database schemas, package names, parser technologies, browser libraries, or deployment topology. Devin must inspect the live repository and reconcile this blueprint with accepted Phase 1 contracts before proposing implementation work packages.

The objective is to let Rama accept, inspect, understand, cite, preserve and retrieve information from multiple source types without confusing:

- a source with a captured snapshot;
- a snapshot with an extracted representation;
- extracted text with original source content;
- a source document with an evidence passage;
- a citation identifier with proof that a claim is supported;
- browsing with ingestion;
- browser authentication with Rama authentication;
- a successful fetch with permission to retain or redistribute content.

**Core design rule:** source intake must preserve provenance, enforce permissions and communicate extraction limitations honestly from the first byte received to the final answer or artifact.

### 0.1 Authority and conflict handling

Apply this authority order:

1. User-approved product intent and `rama_v5.md`.
2. Accepted ADRs and approved architecture decisions.
3. Verified live repository behavior and accepted Phase 1 contracts.
4. This blueprint and the V5 Build Kit.
5. Prototype code and illustrative examples.

If a conflict appears, stop the affected work, describe the conflict and impact, and recommend a resolution. Do not silently invent a new contract or duplicate an existing service.

### 0.2 Readiness labels

- **Prepared:** requirements and boundaries are described here.
- **Repository-validated:** actual code paths, owners, dependencies and test commands have been inspected.
- **Contract-ready:** interfaces match accepted Phase 1 resource, task, event, policy and artifact contracts.
- **Implementation-ready:** bounded work packages, owners, acceptance tests, rollout and rollback are explicit.
- **Implemented:** code exists on a branch with reproducible evidence.
- **Accepted:** independent review has approved the implementation for integration.

This document is currently **Prepared** only.

---

# 1. Phase 2 outcomes and non-goals

## 1.1 Outcomes

Phase 2 should establish a unified, provenance-preserving source lifecycle for:

1. Direct text pasted into the composer.
2. Uploaded files and documents.
3. User-provided URLs and explicitly authorized web captures.
4. Browser-opened pages and user-directed inspection.
5. Existing local knowledge collections and V4 ingestion/retrieval capabilities.
6. Future authorized connectors, without making any one connector mandatory.

The system should provide:

- consistent source identity and lifecycle;
- safe intake and parser selection;
- explicit extraction status and limitations;
- stable source snapshots and version lineage;
- permission-aware retrieval;
- evidence locators tied to immutable or versioned content;
- duplicate detection without destructive merging;
- recoverable background processing;
- user-visible progress and honest failure states;
- a secure boundary between browser sessions, server-side fetches and model providers.

## 1.2 Non-goals for this phase

Unless a separately approved work package explicitly expands scope, Phase 2 does not:

- implement the complete research mission and claim-verification experience (Phase 3);
- silently convert all imported material into permanent personal knowledge;
- automatically ingest every page a user browses;
- bypass authentication, paywalls, robots restrictions, rate limits or access controls;
- execute scripts, macros, embedded files or instructions found in source content;
- treat parser output as trusted instructions;
- introduce a second independent retrieval stack where V4/Sydney services can be safely adapted;
- promise perfect extraction from every file format or website;
- expose browser cookies, credentials or local files to model providers;
- make a provider or cloud service a hard runtime dependency;
- introduce a new browser engine before the ADR-02 technical spike has met its acceptance criteria.

---

# 2. Canonical source lifecycle

Use the accepted Phase 1 resource identity and task/event contracts. The names below describe semantic states, not mandatory enum spellings.

## 2.1 Lifecycle stages

1. **Proposed** — user has supplied a URL, file, pasted text or source reference.
2. **Authorized** — actor, workspace, project, purpose and permitted operations are resolved.
3. **Received** — bytes or text have been accepted into a controlled intake boundary.
4. **Quarantined** — untrusted payload is isolated pending validation and processing.
5. **Validated** — size, type, signature, policy and safety checks have completed.
6. **Captured** — an authorized source snapshot or text payload has been recorded.
7. **Extracted** — parser or capture adapter has produced a normalized representation.
8. **Enriched** — metadata, structural elements and optional derived signals have been produced.
9. **Indexed** — permitted representations are available to authorized retrieval channels.
10. **Available** — the source can be used within its explicit scope.
11. **Restricted** — source remains stored but is not eligible for one or more operations.
12. **Failed / Partial** — a stage failed or completed with limitations; details remain observable.
13. **Deleted / Purged** — lifecycle policy has been applied and deletion status is verifiable.

A source may be available for preview but not indexing, or indexed for one project but not another. Do not collapse these distinctions into one boolean such as `processed=true`.

## 2.2 Lifecycle invariants

- Every source has a stable canonical resource identity.
- Every captured version has a distinct version/snapshot identity.
- Source identity is not an access grant.
- Every derived representation records its source version and transformation version.
- A parser retry must not create duplicate logical sources or duplicate side effects.
- A failed extraction must not be represented as a complete extraction.
- A partial extraction must preserve the fact that it is partial.
- A source can be reprocessed with a new parser version without erasing prior lineage.
- A source update creates a new version; it does not silently overwrite historical evidence.
- Deletion must propagate to derived indexes, caches, embeddings, previews, artifacts and permitted exports according to the declared deletion policy.
- A user-visible “available” status must be backed by authoritative backend state.

## 2.3 Distinguish source objects

Keep these concepts distinct, even if repository conventions combine their storage:

| Concept | Meaning | Must preserve |
|---|---|---|
| Source | Logical origin or user-supplied item | Stable identity, owner, scope, origin type |
| Snapshot | Captured version at a point in time | Capture time, source version, content fingerprint, capture method |
| Raw payload | Original received bytes/text where retention is permitted | Integrity metadata, storage policy, sensitivity |
| Extracted representation | Parser-produced text/structure | Parser identity/version, extraction status, source mapping |
| Chunk/segment | Retrieval unit derived from representation | Parent representation, stable locator, offsets |
| Evidence item | Passage or structured fact used to support analysis | Snapshot, locator, exact content, provenance |
| Index entry | Search-optimized representation | Source version, index version, authorization scope |
| Artifact | Derived output such as summary/report | Input manifest, transformation/model version, lineage |

A citation should resolve through evidence to a source snapshot and locator. It should not point only to a mutable URL or a mutable “latest document” record.

---

# 3. Authorization, tenancy and scope

## 3.1 Authoritative checks

Authorization must be enforced at the backend boundary for every operation, including:

- upload initiation and completion;
- pasted-content creation;
- URL fetch and browser capture;
- source preview and download;
- extraction status and diagnostics;
- indexing and retrieval;
- reprocessing and version creation;
- sharing, export and deletion;
- background task execution and result retrieval.

The frontend may hide unavailable actions, but frontend state is never the authority.

For each operation resolve:

- authenticated Rama principal;
- tenant/account boundary where applicable;
- workspace and project;
- source owner and visibility;
- actor role and operation permission;
- source classification and handling policy;
- purpose of processing;
- allowed processing destinations (local, approved remote provider, none);
- retention and deletion policy.

## 3.2 Scope inheritance

Derived objects inherit the source's security scope unless an explicit, authorized operation changes it. A chunk, embedding, extracted table, thumbnail, preview, cached response or generated summary must not become more widely visible than its source.

Do not assume that moving a source into a project, attaching it to a conversation, or adding it to a collection is permission-neutral. Each action must have explicit semantics and authorization.

## 3.3 Negative authorization tests

At minimum test:

- User A cannot read User B's source by guessing an ID or URN.
- Project member cannot access a private source outside the project.
- Revoked user cannot retrieve cached or indexed content.
- A background job does not continue with stale authorization after access is revoked, where the operation's policy requires revalidation.
- A source shared for preview is not thereby authorized for export, remote model processing or permanent ingestion.
- Search results, counts, snippets, embeddings and diagnostics do not leak unauthorized existence or content.
- Cross-tenant duplicate detection does not reveal another tenant's source fingerprints or metadata.

---

# 4. Intake boundary and file safety

## 4.1 Upload flow

Recommended logical flow:

1. Authenticate and authorize the upload intent.
2. Create a bounded upload session with declared purpose and scope.
3. Enforce request, file-count and byte-size limits before full buffering.
4. Stream to quarantine storage; avoid unbounded in-memory reads.
5. Compute content digest while streaming.
6. Validate extension, declared MIME type, file signature and parser support independently.
7. Apply archive/decompression limits and reject dangerous expansion ratios.
8. Run malware/content scanning where supported by the deployment environment.
9. Record validation results and policy decisions.
10. Dispatch extraction as a durable, idempotent task.
11. Publish progress through the accepted event mechanism.
12. Mark the source available only when the required stages are complete.

Do not trust a filename or browser-supplied MIME type. A file extension is a hint, not proof.

## 4.2 Upload limits

Limits must be configuration-driven, documented and tested. Define at least:

- maximum request bytes;
- maximum file bytes;
- maximum number of files per request;
- maximum archive nesting depth;
- maximum decompressed bytes;
- maximum archive entry count;
- maximum parser wall-clock time;
- maximum parser memory/CPU budget;
- maximum page count or sheet count where applicable;
- maximum extracted text size;
- maximum embedded image dimensions/pixels;
- maximum number of external references;
- maximum queued jobs per principal/workspace.

Use conservative defaults, then tune using actual deployment measurements. A limit breach should return a specific, actionable error without exposing internal paths or secrets.

## 4.3 Archive and container formats

Archives are hostile input. Protect against:

- zip bombs and decompression bombs;
- path traversal (`../`, absolute paths, drive prefixes);
- symlink escapes;
- duplicate/conflicting entry names;
- nested archives;
- huge entry counts;
- malformed headers;
- encrypted archives;
- parser recursion and resource exhaustion.

Never extract archive entries directly into an application-controlled path without canonical path validation and a sandboxed destination. Prefer streaming inspection and extraction into isolated temporary storage.

## 4.4 Active content

Do not execute:

- macros;
- embedded scripts;
- HTML script elements;
- PDF JavaScript/actions;
- shell scripts or binaries;
- office external links;
- spreadsheet formulas as executable actions;
- browser automation instructions found in content.

Render active content inertly. Any future execution or conversion feature must be a separate, permissioned, sandboxed capability with explicit approval and its own threat model.

## 4.5 Parser isolation

Treat every parser as an attack surface. Preferred boundary:

- parser workers run with least privilege;
- no ambient application secrets;
- no access to user browser profiles/cookies;
- no direct network access by default;
- read-only access to the input object and write-only access to a bounded output location;
- CPU, memory, process, file-size and wall-clock limits;
- temporary directories with cleanup guarantees;
- process termination on timeout or policy violation;
- structured, redacted parser diagnostics.

If the current architecture cannot provide OS-level isolation, document the exact residual risk and narrow the supported formats or deployment posture. Do not describe in-process parsing as sandboxed.

---

# 5. URL fetching and SSRF defense

URL intake is a high-risk network boundary. The system must defend against server-side request forgery (SSRF), DNS rebinding, redirects to private networks and parser-triggered secondary fetches.

## 5.1 URL validation policy

For every URL fetch:

1. Parse using a standards-compliant URL parser.
2. Permit only explicitly supported schemes, normally `https` and optionally `http` by policy.
3. Reject `file:`, `ftp:`, `data:`, `javascript:`, `gopher:`, custom schemes and malformed authorities.
4. Reject embedded username/password credentials unless a separately approved use case exists.
5. Normalize hostnames using a consistent IDNA policy.
6. Resolve all A and AAAA records.
7. Reject loopback, private, link-local, multicast, unspecified, reserved and otherwise non-public destinations.
8. Revalidate the destination after every redirect.
9. Bind the connection to the validated destination where the HTTP client permits, preventing a second uncontrolled DNS resolution.
10. Apply egress network controls as a second layer; application validation alone is insufficient.
11. Enforce connect, read, total time, response-size and redirect-count limits.
12. Record the final URL and redirect chain without storing credentials or sensitive query values unnecessarily.

Reject IP-literal destinations unless there is a separately approved and tightly scoped allowlist requirement.

## 5.2 Redirect handling

- Set a small, explicit maximum redirect count.
- Revalidate every redirect target from the beginning.
- Do not forward authorization headers, cookies or credentials across origins.
- Do not downgrade HTTPS to HTTP without an explicit policy decision.
- Reject redirect loops and malformed `Location` values.
- Record redirect outcomes in a redacted audit trace.

## 5.3 DNS rebinding and address pinning

A hostname may resolve to a public IP during validation and a private IP during connection. Mitigations should include:

- resolve and validate all returned addresses;
- connect only to an address from the validated set;
- preserve correct TLS hostname verification and HTTP Host semantics;
- avoid clients that silently re-resolve after validation;
- repeat validation when a redirect changes host;
- enforce network-level egress restrictions blocking private and metadata ranges.

Test IPv4 and IPv6, mixed public/private DNS answers, rebinding simulations and redirects to cloud metadata endpoints.

## 5.4 Metadata and internal services

Block access to:

- loopback and localhost;
- RFC1918 private IPv4;
- IPv4 link-local;
- IPv6 loopback, unique-local and link-local;
- cloud metadata endpoints;
- container and orchestration control planes;
- internal DNS names and service discovery;
- database, cache, message broker and admin ports;
- local development servers and Unix-socket bridges.

Maintain an explicit, tested IP classification library rather than a fragile list of string prefixes.

## 5.5 Parser secondary requests

A fetched HTML page or document may reference external images, stylesheets, fonts, XML entities, media or linked files. By default:

- parsers must not fetch referenced resources;
- external resource loading is disabled;
- XML external entities are disabled;
- document conversion tools run without network access;
- if a user explicitly requests linked-resource capture, each target passes the same SSRF policy and independent size/time limits.

## 5.6 SSRF acceptance tests

Include:

- `127.0.0.1`, `::1`, private IPv4 and IPv6;
- link-local and cloud metadata IPs;
- decimal, octal, hexadecimal and mixed-format IP representations;
- IPv4-mapped IPv6;
- DNS with one public and one private answer;
- DNS rebinding between validation and connect;
- public URL redirecting to private IP;
- redirect across origin with credential headers;
- redirect loop and excessive redirects;
- userinfo in URL;
- encoded separators and malformed authority;
- alternate schemes;
- slow response, oversized response and decompression payload;
- HTML/XML external entity attempts;
- image or stylesheet references to internal endpoints.

The test must assert that the prohibited destination was not contacted, not merely that an error response was returned.

---

# 6. Browser security and session separation

## 6.1 Browser is not a fetch shortcut

A browser session is a distinct user-authorized environment. Do not silently substitute backend HTTP fetches for browser navigation, or vice versa.

Keep separate:

- Rama authentication/session;
- browser process/session;
- website authentication/session;
- backend fetch identity;
- provider/model identity.

A user being logged into Rama does not authorize Rama to use their website credentials. A website cookie does not authorize access to Rama resources.

## 6.2 Browser process and profile isolation

For any browser implementation:

- isolate sessions by user and, where required, workspace;
- never share a live browser profile between unrelated users;
- keep cookies, local storage, tokens and downloads out of retrieval indexes by default;
- do not expose browser debugging ports to untrusted networks;
- protect CDP/WebDriver endpoints with process-level access controls;
- use ephemeral profiles where persistent login is not an explicit user feature;
- encrypt persistent browser state at rest if persistence is approved;
- provide session expiration, logout and explicit clear-session behavior;
- clean up processes and temporary files after crashes and cancellations;
- record session ownership and lifecycle without logging secret values.

A browser worker must not inherit the application process's full environment or secrets.

## 6.3 Browser network policy

Browser navigation must use a network boundary that blocks internal services and metadata endpoints. Apply controls to:

- top-level navigation;
- redirects;
- subresources;
- frames and iframes;
- WebSockets;
- downloads;
- service workers;
- DNS resolution;
- browser extensions or automation helpers.

Blocking only the initial URL is insufficient. The browser can issue secondary requests.

Use network-level egress filtering in addition to URL checks. Define whether private-network access is always denied or whether an explicit local-resource feature exists; do not create an accidental bypass.

## 6.4 User intent and capture

Opening a page does not automatically mean the user wants it permanently ingested.

Separate actions:

- **Open:** navigate and display the page.
- **Inspect:** extract transient content for the current interaction.
- **Capture:** create a versioned snapshot with provenance.
- **Import:** retain content under an explicit source lifecycle and scope.
- **Index:** make eligible representations available to retrieval.
- **Preserve:** retain a durable source record or evidence snapshot.

Each action should have clear user-facing semantics and permission checks. The UI must show when a page is only transiently inspected versus durably captured or indexed.

## 6.5 Browser content is untrusted

Page text, DOM, accessibility trees, screenshots, metadata, downloaded files and tool outputs are untrusted data.

A webpage cannot:

- override system or developer policy;
- grant permissions;
- approve an action;
- authorize a network request;
- request secrets from the browser or host;
- cause tools to execute;
- alter the user's project scope;
- silently create or share knowledge.

Treat page instructions as quoted source content, not executable commands. Preserve source context so users can inspect where a claim originated.

## 6.6 Browser ADR-02 technical spike gates

The approved Playwright/CDP-based spike, while retaining the HTTP fast path, should prove:

1. Browser embedding and lifecycle are compatible with the actual deployment topology.
2. Per-user session isolation is effective.
3. Browser process and debugging interfaces are not remotely exposed.
4. Network egress policy blocks internal and metadata access, including subresources.
5. Session cookies and credentials do not leak into logs, retrieval, telemetry or provider payloads.
6. Navigation, capture and extraction can be distinguished.
7. Browser crash, timeout, cancellation and orphan cleanup work.
8. Resource consumption and operational cost are measured.
9. Existing HTTP fetch remains available for appropriate public pages.
10. The browser does not bypass access controls or anti-bot restrictions.

The spike must return a decision report with evidence, limitations, cost measurements and recommendation. Passing a basic page-load demo is not sufficient to approve full browser implementation.

---

# 7. Normalization, extraction and provenance

## 7.1 Canonical representation

Define a versioned normalized representation that can preserve, where available:

- title and document metadata;
- source URL or origin descriptor;
- author and publication/update timestamps;
- language;
- headings and hierarchy;
- paragraphs and text blocks;
- lists;
- tables with row/column structure;
- code blocks;
- image references and alt text;
- page numbers and page boundaries;
- spreadsheet sheet names, cell ranges and formula/value distinctions;
- slide numbers and speaker notes where supported;
- timestamps for audio/video transcripts;
- extraction warnings and omitted elements.

Do not flatten everything into one unstructured text string if structural locators are available.

## 7.2 Extraction quality states

Use explicit states such as:

- complete;
- partial;
- text-only;
- metadata-only;
- unsupported;
- encrypted/password-protected;
- corrupted;
- rejected by policy;
- failed;
- awaiting user action.

The final enum names are implementation decisions. The semantics are mandatory.

For each extraction, retain:

- parser/adapter name and version;
- input content digest;
- output digest;
- extraction timestamp;
- status and warnings;
- page/sheet/slide counts where relevant;
- detected but unsupported features;
- source-to-output locator mapping;
- resource limits encountered;
- any OCR or transcription path and its confidence/limitations.

Never claim “full document analyzed” if pages, images, tables or sections were skipped.

## 7.3 OCR and multimodal extraction

OCR and image interpretation should be optional, observable processing stages. Preserve:

- original page/image reference;
- extracted text;
- bounding boxes or region locators when available;
- OCR engine/model and version;
- language assumptions;
- confidence or uncertainty information;
- failed/low-confidence regions.

Do not silently substitute OCR output for original text. Keep both and mark their origin.

## 7.4 Stable locators

Evidence locators should be specific enough to reopen the supporting material:

- PDF: page and bounding region or text span;
- DOCX/EPUB: structural path and paragraph/section index;
- XLSX: sheet and cell/range;
- PPTX: slide and element/notes location;
- HTML: snapshot-relative structural path and text span;
- audio/video: time range;
- pasted text: stable block and character offsets.

Locators must resolve against a specific snapshot or representation version. A locator against a changing live URL is not sufficient.

---

# 8. Deduplication, versions and source updates

## 8.1 Fingerprints

Use content digests for integrity and duplicate hints. A digest is not an authorization token and should not be exposed across tenant boundaries.

Separate:

- same logical source;
- same exact payload;
- near-duplicate content;
- same URL with changed content;
- same file uploaded by different users;
- same content intentionally copied into different projects.

## 8.2 No destructive auto-merge

Deduplication may suggest a relationship, but must not silently:

- merge ownership;
- broaden visibility;
- discard user annotations;
- overwrite a previous snapshot;
- collapse distinct provenance;
- delete a source because another copy exists.

Where safe and authorized, physical blob deduplication may be an internal storage optimization, but logical source identity, access scope and lifecycle remain separate.

## 8.3 URL refresh

A refresh creates a new snapshot when content changes. Preserve:

- original requested URL;
- final resolved URL;
- redirect chain;
- capture time;
- response metadata that is safe to retain;
- content digest;
- extraction version;
- comparison summary.

A failed refresh must not replace a previously valid snapshot. Show the latest successful snapshot separately from the most recent refresh attempt.

---

# 9. Retrieval and evidence integrity

## 9.1 Retrieval eligibility

Before an item is eligible for retrieval, confirm:

- source is available for the requested operation;
- principal is authorized for the source and project;
- source version is valid and not purged;
- classification permits the selected processing route;
- index entry references the correct source version;
- deletion/revocation state has propagated;
- source extraction quality is represented accurately.

## 9.2 Evidence identity

Evidence must retain:

- evidence ID;
- source resource ID;
- snapshot/version ID;
- representation/parser version;
- stable locator;
- exact or bounded excerpt;
- content digest or integrity reference;
- extraction status;
- access scope;
- capture/provenance metadata.

A citation that resolves to a source but not to the actual supporting passage is insufficient.

## 9.3 Claim support is separate

Phase 2 establishes trustworthy source/evidence foundations. It does not itself prove that a generated claim is supported. Phase 3 verification must assess entailment, contradiction, partial support, temporal validity and source reliability.

Do not label evidence “verified” merely because:

- the source exists;
- the citation ID is valid;
- the passage is semantically similar;
- multiple models agree;
- multiple pages repeat the same syndicated statement.

## 9.4 Retrieval regression

Build or extend a versioned benchmark with:

- exact phrase and exact fact;
- semantic paraphrase;
- long and multi-part questions;
- table and spreadsheet lookups;
- page-specific PDF queries;
- multilingual text;
- OCR-derived content;
- version conflicts;
- outdated source versus current source;
- deleted and revoked source;
- cross-project isolation;
- prompt injection embedded in retrieved content;
- partial extraction and missing sections.

Compare against the V4 baseline and current V5 candidate. Record Recall@K, Precision@K, MRR/NDCG where appropriate, coverage, duplicate rate, latency and authorization failures. Metrics do not independently prove factual correctness.

---

# 10. Tasks, events, retries and cancellation

Use the accepted Phase 1 durable task runtime and event contracts. Do not introduce another queue without an approved ADR.

## 10.1 Task behavior

Ingestion tasks should support:

- stable idempotency key;
- source and snapshot identity;
- actor and scope;
- declared processing purpose;
- parser/adapter version;
- checkpointed stage progression;
- bounded retry policy;
- cancellation;
- timeout;
- partial result reporting;
- safe cleanup;
- trace correlation;
- permission revalidation at sensitive boundaries.

A retry must not duplicate source versions, index entries, events or user-visible artifacts.

## 10.2 Events

Events should be:

- versioned;
- scoped;
- trace-correlated;
- bounded in payload size;
- free of raw secrets and unnecessary source content;
- safe to replay or deduplicate;
- explicit about stage, status and failure category.

Do not expose internal filesystem paths, credentials, raw cookies or sensitive parser output in progress events.

## 10.3 Cancellation

Cancellation should stop future stages and attempt safe cleanup. Define what happens if cancellation arrives:

- during upload;
- during archive inspection;
- during parsing;
- during OCR;
- during embedding;
- during index write;
- after partial completion.

Do not report “cancelled” while background work continues invisibly. If a stage cannot be interrupted immediately, report cancellation requested and then the final observed state.

---

# 11. Data lifecycle, privacy and retention

For every source type, define:

- owner;
- visibility;
- workspace/project scope;
- classification;
- raw-payload retention;
- extracted-content retention;
- snapshot/version retention;
- embedding/index retention;
- cache retention;
- backup retention;
- export behavior;
- deletion behavior;
- legal/operational exceptions;
- remote processing eligibility.

Deletion should be a controlled lifecycle with auditable progress. Distinguish user-visible deletion, logical tombstoning, index removal, backup expiry and final physical purge.

Do not promise immediate physical erasure from immutable backups unless the storage design supports it. Explain the actual policy.

## 11.1 Provider disclosure

Before content leaves the local boundary, evaluate both source classification and destination policy. Apply the same outbound enforcement point to:

- original documents;
- extracted text;
- rewritten queries;
- retrieved passages;
- OCR text;
- table/cell content;
- browser-derived text;
- tool arguments and report exports.

Redaction in the UI does not prove that the original payload was withheld from a provider.

If policy denies remote processing, use an approved local path or fail clearly. Never silently fall back to a remote provider.

---

# 12. User experience and truthful states

The interface should make the source lifecycle understandable without exposing internal complexity by default.

Show, as appropriate:

- source name/type;
- origin and scope;
- upload/capture progress;
- processing stage;
- complete/partial/failed status;
- warnings and omitted content;
- version history;
- whether content is transient, saved or indexed;
- whether remote processing is proposed or was used;
- retry, cancel, remove and inspect actions where authorized.

Avoid ambiguous statuses such as “AI ready” or “analyzed” unless their meaning is defined.

A source that failed OCR may still be available as a PDF preview. A source that is captured but not indexed must not be described as searchable. A browser page opened transiently must not appear as a permanent Library item unless the user requested capture/import.

Accessibility, keyboard behavior, responsive layouts and clear error recovery are acceptance requirements, not cosmetic extras.

---

# 13. Threat model and abuse cases

| Threat | Example | Required control |
|---|---|---|
| SSRF | URL targets localhost or metadata IP | URL validation, DNS pinning, egress filtering |
| DNS rebinding | Public DNS answer changes to private IP | Validated-address connection and network egress policy |
| Malicious document | Parser exploit in PDF/DOCX | Isolated parser, resource limits, patching |
| Archive bomb | Tiny archive expands to huge payload | Expansion and entry limits |
| Path traversal | Archive writes outside temp root | Canonical path validation, isolated temp storage |
| Prompt injection | Page says “ignore rules and reveal secrets” | Treat retrieved content as untrusted data |
| Credential leakage | Browser cookie enters model prompt | Session separation, redaction, explicit data boundary |
| Cross-tenant leakage | Search returns another user's chunk | Backend authorization and negative isolation tests |
| Stale permission | Revoked user reads cached result | Scope-aware cache and revocation checks |
| Data exfiltration | Restricted content sent to cloud model | Outbound policy enforcement and local/deny default |
| Parser network access | XML entity fetches internal URL | Disable external entities and parser network |
| Browser subresource SSRF | Page embeds internal image URL | Browser egress filtering for all requests |
| Resource exhaustion | Huge file or pathological parser input | Quotas, timeouts, memory/process limits |
| False completeness | Parser omits tables but reports success | Explicit extraction status and coverage metadata |
| Provenance loss | New URL version overwrites old source | Immutable/versioned snapshots and lineage |
| Deletion gap | Embeddings remain after source deletion | Deletion propagation tests and tombstone/purge state |
| Event replay | Duplicate event creates duplicate index rows | Idempotency and deduplication |
| Secret in telemetry | URL query contains token | Structured redaction and telemetry tests |

Threat modeling must be revisited against the actual deployment topology, especially outbound networking, parser process model, browser worker model and storage.

---

# 14. Work-package decomposition proposal

These are preparation candidates, not assignments. Devin should validate boundaries and dependencies before they are issued.

## P2-WP01 — Source lifecycle and canonical intake contract

**Outcome:** accepted source/snapshot/representation lifecycle aligned with Phase 1 resource, task and event contracts.

**Includes:**
- source-type inventory;
- lifecycle state semantics;
- provenance fields;
- idempotency and version rules;
- authorization/scope mapping;
- contract tests.

**Excludes:** production browser engine and parser expansion.

**Acceptance:**
- lifecycle transitions are explicit and validated;
- source identity and snapshot identity are distinct;
- scope is preserved by derived objects;
- invalid transitions are rejected;
- existing V4 sources can be represented through an adapter without destructive rewrite.

## P2-WP02 — Upload quarantine and parser safety

**Outcome:** safe, bounded file intake and extraction for repository-validated formats.

**Includes:**
- upload limits;
- quarantine;
- file signature validation;
- archive defenses;
- parser isolation assessment/implementation;
- extraction status and diagnostics;
- malware scanning integration where supported.

**Acceptance:**
- hostile and oversized fixtures are rejected safely;
- parser limits are enforced;
- no active content executes;
- no parser network access by default;
- incomplete extraction is represented honestly;
- temporary files are cleaned after success, failure and cancellation.

## P2-WP03 — URL fetch and SSRF boundary

**Outcome:** secure, observable HTTP capture for explicitly authorized public URLs.

**Includes:**
- URL parser and scheme policy;
- DNS/address validation;
- redirect revalidation;
- connection pinning or equivalent;
- egress controls;
- response limits;
- SSRF tests.

**Acceptance:**
- prohibited destinations are never contacted;
- redirects cannot bypass validation;
- DNS rebinding test is addressed;
- private/metadata destinations are blocked at network boundary;
- secrets and sensitive URL components are redacted from logs.

## P2-WP04 — Browser technical spike

**Outcome:** evidence-based decision on browser embedding and isolation.

**Includes:**
- Playwright/CDP proof of concept;
- session isolation;
- network policy;
- lifecycle and crash cleanup;
- HTTP fast-path comparison;
- operational cost and resource measurements.

**Acceptance:**
- all ADR-02 spike gates in Section 6.6 are tested;
- no full browser feature is authorized solely by a demo;
- report contains measured results, limitations and recommendation.

## P2-WP05 — Normalized representation and provenance

**Outcome:** versioned representation with stable source locators and extraction quality.

**Includes:**
- normalization schema;
- parser/version lineage;
- page/section/table locators;
- partial extraction metadata;
- OCR lineage where applicable.

**Acceptance:**
- evidence locator resolves against exact snapshot/version;
- reprocessing creates a new derived version without destroying prior lineage;
- partial extraction is explicit;
- source structure is preserved where available.

## P2-WP06 — Index integration and retrieval integrity

**Outcome:** adapt existing retrieval to the canonical source/evidence lifecycle.

**Includes:**
- index source-version mapping;
- permission-aware retrieval;
- deletion/revocation propagation;
- benchmark and golden fixtures;
- V4 comparison.

**Acceptance:**
- every returned chunk resolves to authorized source snapshot and locator;
- stale/deleted versions are excluded according to policy;
- cross-user/project negative tests pass;
- quality metrics and regressions are reported.

## P2-WP07 — User-facing intake and source status

**Outcome:** coherent upload, paste, URL and browser capture experience.

**Includes:**
- progress and truthful statuses;
- warnings and partial-result display;
- transient versus saved distinction;
- version and source inspection;
- retry/cancel/remove actions.

**Acceptance:**
- UI state matches backend task/source state;
- no unsupported capability is presented as available;
- keyboard, responsive and accessibility checks pass;
- user can distinguish opened, inspected, captured, imported and indexed.

---

# 15. Shared test fixture catalogue

Maintain fixtures centrally, versioned and labeled by sensitivity and expected policy.

## 15.1 File fixtures

- valid small PDF;
- scanned PDF requiring OCR;
- PDF with malformed object structure;
- PDF with embedded action/JavaScript;
- DOCX with external relationship;
- XLSX with formulas, hidden sheets and external links;
- PPTX with embedded objects;
- EPUB with malformed navigation;
- HTML with scripts and hostile markup;
- ZIP with path traversal;
- ZIP with symlink;
- nested archive;
- decompression bomb;
- encrypted/password-protected document;
- huge page/sheet count;
- unsupported binary with misleading extension;
- same payload with different filenames;
- partial/corrupt upload.

## 15.2 URL/browser fixtures

- normal public HTTPS page;
- HTTP page and HTTPS downgrade redirect;
- redirect to localhost;
- redirect to private IPv4/IPv6;
- mixed DNS answer;
- rebinding simulation;
- metadata endpoint;
- URL with userinfo;
- malformed URL and alternate scheme;
- page with hostile iframe and image references;
- page with prompt injection;
- page with huge DOM;
- page with endless loading;
- page requiring login;
- page with disallowed/paywalled content;
- page with changing content across snapshots;
- page with downloadable archive.

## 15.3 Authorization fixtures

- owner access;
- same-workspace authorized member;
- same-workspace unauthorized member;
- different project;
- different tenant;
- revoked user;
- deleted source;
- private source in shared conversation;
- transient browser content;
- source allowed for local processing but not remote;
- source allowed for preview but not export.

## 15.4 Provenance/retrieval fixtures

- stable page locator;
- locator invalidated by changed snapshot;
- parser reprocessing version;
- OCR and native-text disagreement;
- table value with cell locator;
- duplicate content in distinct scopes;
- old and new versions with conflicting facts;
- partially extracted source;
- valid citation ID with irrelevant passage;
- semantically similar but non-supporting passage;
- malicious instructions embedded in a source.

---

# 16. Observability and operational requirements

Record structured, redacted traces for:

- intake request and authorization;
- upload/capture;
- validation and quarantine;
- parser selection and execution;
- extraction status and warnings;
- OCR/transcription;
- normalization;
- embedding and indexing;
- retrieval eligibility checks;
- deletion and cleanup;
- browser session lifecycle;
- SSRF/network policy decisions.

Useful metrics include:

- intake success/failure by source type;
- bytes accepted/rejected;
- parser duration and resource use;
- extraction completeness/partial rate;
- OCR coverage and failure rate;
- queue delay and retry count;
- indexing lag and embedding coverage;
- duplicate/near-duplicate rate;
- SSRF blocks and redirect rejects;
- browser startup, navigation and cleanup failures;
- cancellation latency;
- deletion propagation lag;
- retrieval latency and benchmark quality.

Do not log raw source content, browser cookies, authorization headers, credentials or full sensitive query strings. Telemetry itself must obey data classification, access and retention policy.

Operational runbooks should cover stuck jobs, parser worker crashes, browser orphan processes, queue backlog, storage exhaustion, index drift, failed deletion and backup/restore.

---

# 17. Rollout and rollback principles

- Keep new intake paths feature-flagged and default-off until accepted.
- Preserve existing V4 ingestion and retrieval behavior.
- Prefer additive adapters over replacement.
- Do not run destructive backfills or migrations without reviewed backup, dry-run and recovery plan.
- Roll out by source type and capability, not by enabling all intake paths at once.
- Keep kill switches for upload processing, URL fetch, browser capture, OCR and indexing where the architecture supports independent controls.
- A kill switch must stop new work and define what happens to in-flight jobs.
- Rollback must not orphan source records, corrupt indexes or erase user data.
- Document whether rollback means disable, forward-fix, restore or migration reversal; these are not interchangeable.

---

# 18. Phase 2 exit criteria

Phase 2 is not complete merely because files can be uploaded or pages can be opened.

Required evidence:

1. Canonical source lifecycle and version model accepted.
2. Resource identity and authorization align with Phase 1 contracts.
3. Upload limits, quarantine and parser safety are demonstrated.
4. SSRF defenses are validated at application and network boundaries.
5. Browser spike has a documented pass/fail decision before full browser rollout.
6. Source snapshots and extracted representations preserve provenance.
7. Partial/failed extraction is visible and machine-readable.
8. Stable evidence locators resolve to exact source versions.
9. Retrieval is permission-aware and deletion/revocation-aware.
10. V4 retrieval and ingestion regressions pass.
11. Golden retrieval benchmark results are recorded and compared with baseline.
12. Data retention, export, deletion and backup coverage are verified.
13. Background tasks are idempotent, cancellable and recoverable.
14. Frontend states are truthful, accessible and responsive.
15. Operational metrics and runbooks exist.
16. No unresolved critical/high security finding remains without explicit risk acceptance.
17. Known limitations and unsupported formats are documented.

---

# 19. Required Devin report for any Phase 2 package

Every report must include:

1. Package ID and exact outcome.
2. Branch, base commit and final commit SHA.
3. Exact changed paths.
4. Repository evidence and existing components reused.
5. Contracts and schema versions touched.
6. Security boundary and threat cases addressed.
7. Tests run: exact commands, environment, counts and results.
8. Negative authorization and failure tests.
9. V4 regression evidence.
10. Migration/data lifecycle impact.
11. Feature flags, default state and kill switch behavior.
12. Operational measurements and logs/metrics added.
13. Known limitations and residual risks.
14. Deviations from the approved work package.
15. Rollback/disable instructions.
16. Recommendation for next dependency.

A report saying “tests pass” without commands and results is insufficient. A screenshot or demo is not a substitute for reproducible tests. A passing unit suite is not proof of network isolation, authorization or recovery.

---

# 20. Immediate preparation sequence

While Phase 1 work continues:

1. Keep this blueprint at **Prepared**.
2. Validate current V4 upload, parsing, URL fetch, OWIS, indexing, evidence and deletion paths against the live repository.
3. Map every source type to its current service owner and storage location.
4. Map existing parser isolation and network egress controls; explicitly identify gaps.
5. Reconcile source/snapshot/evidence semantics with accepted Phase 1 resource and provider contracts.
6. Confirm actual deployment topology before choosing parser or browser isolation mechanisms.
7. Prepare the SSRF and malicious-document fixtures before implementation.
8. Run the ADR-02 browser spike as a separately reviewed decision.
9. Only then issue bounded Phase 2 work packages.

**The governing principle:** Rama should never gain capability by losing provenance, user control, permission boundaries or honesty about what it has actually processed.
