# Architecture

## System boundaries

SignalDesk has three runtime services in the Compose path:

1. **Web**: a statically optimized Next.js interface. It calls the API from the browser and subscribes to case events over WebSockets.
2. **API**: a FastAPI application containing workflow validation, provider orchestration, local retrieval, and persistence boundaries.
3. **Database**: PostgreSQL in Compose and SQLite for local development and isolated tests.

The repository deliberately avoids a separate vector database, task queue, or microservice layer. The current workload does not justify that operational complexity.

## Request lifecycle

1. `POST /api/cases` validates and persists the request.
2. The repository appends `case.created` to the case's audit chain.
3. The WebSocket manager broadcasts a case-created event.
4. `POST /api/cases/{id}/analyze` loads policies from the relational store.
5. The analyzer redacts supported email, phone, payment-card, and ID patterns from the title/description. External mode does not send requester identity.
6. Deterministic mode applies transparent rules and then retrieves with the resulting category. External mode derives a local category hint from redacted text and retrieves before the provider call. Retrieval uses text overlap plus language/category preferences and never returns evidence from language bonus alone.
7. Retrieval creates `policy_evidence` records containing stable source ID, source title, source language, full-source SHA-256, bounded excerpt, and retrieval score. Deterministic mode retains those records for reviewer context and confidence calculation; external mode serializes that one evidence array into provider input as untrusted JSON data.
8. External JSON is untrusted and validated against a strict schema and cross-field risk invariants. The provider schema has no policy-evidence field.
9. The application persists the exact evidence objects prepared before the external call; it never recomputes them from the provider-returned category. The analysis and redaction metadata are persisted, followed by `case.analyzed` in the hash chain.
10. A reviewer supplies a meaningful note and approves, rejects, or makes an actual category/priority override through the decision endpoint. The resulting decision and audit event commit in one transaction.

## Provider boundary

`Analyzer` is the application interface. Implementations return the same `AnalysisResult` regardless of transport:

- `DemoAnalyzer`: local deterministic classification and retrieval.
- `OpenAIAnalyzer`: supports Responses API and OpenAI-compatible Chat Completions transports.

The adapter owns endpoint details, bounded retries/timeouts, response extraction, schema validation, and safe exception translation. API routes do not parse provider-specific responses and close the adapter after every analysis attempt, including failures.

## Persistence and migrations

SQLAlchemy models are the runtime persistence layer and Alembic owns schema creation and changes. With local `auto_create_schema` enabled, startup serializes preparation, upgrades versioned or empty databases normally, and recognizes only exact unversioned v0.3.0 or current-model schema fingerprints before stamping. Legacy schemas are stamped at the published baseline; exact current-model schemas are stamped only at the last schema-shape revision. Both then upgrade to head so later non-shape controls cannot be skipped. Partial or unknown schemas are left untouched and startup fails with a structural mismatch. Compose keeps automatic preparation disabled: its one-shot migration service must complete successfully before the API can start, avoiding competing service-start migrations.

The provenance migration does not rewrite the published initial migration. Historical `citations_json` values cannot prove what was sent upstream, so they are retained as `legacy_citations_json` and are not exposed as policy evidence. The new `policy_evidence_json` field starts empty for existing analyses and is populated only by the new end-to-end evidence contract. A following idempotent PostgreSQL-only control migration creates or replaces the append-only trigger function and installs the trigger when absent; it repairs exact unversioned schemas without changing table shape and is a no-op on SQLite.

Audit sequences have a unique `(case_id, sequence)` constraint. PostgreSQL workflow transitions and audit appends lock the case row, while the unique constraint remains a backstop. PostgreSQL provides the primary Compose verification path.

## Tamper-evident audit chain

Each audit hash covers a canonical serialization of:

- case identifier
- event sequence
- event type
- actor
- payload
- timestamp
- previous event hash

Changing any stored field breaks that event and all following links. The verification endpoint reports the first invalid event. ORM hooks reject normal update and delete operations. The PostgreSQL migration also installs a trigger that rejects row updates and deletes, and CI exercises that trigger. This still does not make the table immutable because a privileged database operator can disable controls and rewrite an entire chain.

## Real-time behavior

The server stores active WebSocket connections in-process. Clients send heartbeats and reconnect after disconnection. This is sufficient for a single API process. Horizontal scaling would require a shared event bus such as PostgreSQL `LISTEN/NOTIFY`, Redis, or a managed pub/sub service.

## Deliberate trade-offs

- **Local keyword retrieval instead of embeddings:** deterministic, inspectable, fast, and credential-free for a small policy corpus.
- **Single service instead of microservices:** preserves transactional consistency between workflow state and audit events.
- **Pattern PII detection instead of NER:** reproducible and dependency-light, but incomplete for names, addresses, and contextual identifiers.
- **Application hash chain instead of append-only infrastructure:** demonstrates detection and verification without claiming regulatory immutability.
- **No authentication in the demo:** keeps scope focused on decision workflows. This is the largest gap before any real deployment.
- **Focused bidirectional text support instead of full localization:** request, generated, requester, and evidence content receive language/direction metadata; English interface labels are unchanged.
