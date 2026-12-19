# Runner trust contract

Scope: accidental integrity and execution failures in trusted project tests. This is not a sandbox.
The trusted launcher supplies a unique invocation ID and exact Git candidate, rejects dirty tracked files,
uses a fresh receipt filename, and requires matching ID, candidate, process exit, complete plan and lane receipts.
A direct runner invocation is not release acceptance. Never accept an old receipt by filename alone.
Legacy script lanes attest process exit, not assertions; pytest lanes attest collection, per-node phase
reports and JUnit consistency, not assertion quality or exhaustive behavioral coverage. Source SHA-256
normalizes CRLF to LF. Planned suites, modes, source digests and contract digest are compared at completion. The launcher also checks the suite inventory against the candidate Git tree; passing and skipped JUnit totals must reconcile with the node-phase reports.
Coroutine diagnostics visible in pytest warning hooks or process output fail the pytest lane, including
ordinary warning filters that downgrade errors to warnings. Deliberate warning suppression (ignore),
forged artifacts, hostile test/plugin/interpreter code, adversarial filesystem races and transient
source replacement are outside the trusted-test threat model. No claim of detecting invisible warnings.
The receipt destination is canonicalized once, shared destinations are exclusively locked, stale locks
require operator cleanup; the launcher uses a unique destination and requires successful process exit.
Do not reuse invocation IDs. No release claim without complete native and hosted CI evidence.
