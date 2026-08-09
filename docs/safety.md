# Safety and security

## Threat model

SignalDesk assumes request text and external-provider output are untrusted. It protects a demo environment against accidental data egress, malformed model output, permissive browser access, and unnoticed audit-row modification. It does not claim protection against a compromised host, database administrator, or authenticated insider because authentication and authorization are outside the current demo scope.

## Data-flow controls

### Before external analysis

- Email addresses, phone numbers, payment-card-like sequences, and supported ID-number patterns are replaced with typed placeholders.
- Redaction runs on the title and description; requester identity is not included in the external request.
- One bounded JSON array of locally authored policy evidence is sent as context. Each object includes source ID, title, source language, full-source SHA-256, exact excerpt, and retrieval score.
- System instructions explicitly delimit request and policy data from instructions.

Pattern matching can miss names, addresses, account identifiers, and unusual formats. Production use would require organization-specific DLP or NER, field minimization, retention rules, and provider data-processing agreements.

### After external analysis

- The provider must return strict JSON schema output.
- Unknown fields are rejected.
- String lengths and enum values are bounded.
- Priority must match an explicit risk-score band.
- The provider schema cannot return policy evidence. The application persists and displays the same locally retrieved evidence objects sent as input, without recomputing them from provider output.
- Upstream errors become generic `503` responses. Tokens and raw provider bodies are not returned.
- Retry count and timeout are bounded.

## Human authority

Analysis creates recommendations only. Separate decision endpoints require an actor and a trimmed note of at least eight characters. Reviewers can approve, reject, or make an actual category/priority change; same-value overrides are rejected. No downstream operational action is executed.

## Browser boundary

- CORS uses configured origins, `GET`, `POST`, and `OPTIONS` only.
- Allowed request headers are `Content-Type` and `Authorization`.
- Credentialed CORS is disabled.
- WebSocket handshakes reject untrusted origins.
- API and WebSocket URLs are explicit build/runtime configuration.

## Audit integrity

Audit events are ordered per case and linked through SHA-256 hashes over canonical event data. A verification endpoint recomputes the chain, rejects missing history, and reports the first invalid event. SQLAlchemy hooks prevent updates and deletes through normal ORM use; the PostgreSQL migration adds a database trigger that rejects row mutations.

This mechanism is **tamper-evident**, not immutable. A privileged operator could disable database controls and rewrite all rows and hashes. Stronger production controls could include restricted trigger ownership, signed checkpoints, external transparency storage, and independent log export.

## Secrets and dependencies

- `.env`, private keys, local databases, caches, and build outputs are ignored.
- `.env.example` contains placeholders and development-only defaults.
- GitHub Actions scans tracked files with `detect-secrets`.
- `pip-audit` and `npm audit` run in CI.
- Container images declare unprivileged runtime users.
- No credential appears in evaluation or smoke-test artifacts.

## Required controls before real deployment

1. OIDC or SSO authentication.
2. Role-based authorization and tenant isolation.
3. CSRF and session strategy appropriate to the identity provider.
4. A managed secrets store and rotated production credentials.
5. TLS termination and restrictive security headers at the edge.
6. Rate limiting, abuse monitoring, and request-size limits at the proxy.
7. Organization-specific data classification and retention policy.
8. Database least privilege, encrypted backups, and recovery tests.
9. Centralized logs, metrics, traces, and alerting.
10. Formal provider privacy, residency, and retention review.

## Security verification

Backend tests cover PII replacement, exact bilingual provider-input evidence preservation, provider schema failures, safe missing-key handling, retries/timeouts, client cleanup, reviewer validation, WebSocket origin rejection, hash-chain verification, tampering detection, missing-history detection, and ORM append-only protection. The authored 24-case command exits nonzero on any mismatch. When green, the CI Compose job exercises bilingual decisions, exact policy source evidence, WebSockets, and audit-chain verification against PostgreSQL.
