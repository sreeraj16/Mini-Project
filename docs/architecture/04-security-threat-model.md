# Security Architecture & STRIDE Threat Model

## 1. Zero-Trust Trust Boundaries

1. **TB1 — User / Desktop UI ↔ API Gateway**: Authenticated via short-lived JWT access tokens + HTTP-only/secure refresh tokens. Rate-limited. Strict CORS and CSP.
2. **TB2 — External Content / Documents / Web / Tool Outputs ↔ Agent Reasoning**: All external data (CSV cells, DOCX text, emails, web pages, UI text, retrieved memories) is tagged **`untrusted_external`** and isolated from system/developer instructions.
3. **TB3 — LLM Reasoning Output ↔ Deterministic Tool Dispatcher**: Strict Pydantic schema validation, RBAC role check, agent-to-tool allowlist, risk classification, and path containment checks before any tool runs.
4. **TB4 — Backend Orchestration ↔ Local Windows Desktop Automation Host**: Signed local IPC / authenticated WebSocket with per-host service token, explicit application allowlist, coordinate/action validation, pre-/post-action verification, and hardware/API Emergency Stop (`E-STOP`).
5. **TB5 — Service ↔ Database / Vector Store / Broker**: Parameterized ORM queries, mandatory `user_id` tenant scoping, encrypted secrets via environment/secret manager, TLS in production.

---

## 2. STRIDE Threat Matrix & Mitigations

| Threat | Category | Attack Vector | Concrete Mitigation |
|---|---|---|---|
| Indirect Prompt Injection | Tampering / Elevation | Malicious instruction embedded inside a CSV cell, PDF, Word doc, email, or web page tells agent to email secrets or delete files | Strict untrusted data delimiters; tool permissions enforced in deterministic code (NOT prompt); `HIGH` risk actions ALWAYS pause for human approval; `security_policy` agent cannot be overridden by any agent output |
| Arbitrary OS Command Execution | Elevation / Tampering | LLM emits `cmd.exe /c ...` or PowerShell payload | Raw shell/LLM command execution is **prohibited**. Only typed, allowlisted tool/desktop actions execute via controller classes |
| Unauthorized Filesystem Access | Info Disclosure | Path traversal (`../../Windows/System32`) or scanning entire drive | Canonicalized `Path.resolve()` containment enforced against user-registered `authorized_folder_scopes` table; symlink escape blocked |
| Unauthorized Email / Data Exfiltration | Info Disclosure / Repudiation | Email agent sends sensitive attachments without user consent | `email.send` is **hard-coded minimum `HIGH` risk** (cannot be lowered by agent). Requires explicit human approval with recipient, subject, body, and attachment hashes displayed |
| Privilege Escalation Between Agents | Elevation | Research or File agent attempts to call `email.send` or `desktop.input` | Explicit per-agent tool permission matrix enforced by `ToolPermissionGuard` in deterministic code; agents cannot mutate their own config or permissions |
| Runaway Desktop Automation | Denial of Service / Tampering | Loop clicks wrong buttons, drags files, types into wrong window | Window focus & title verification pre-action; per-workflow step budget & timeout; global **Emergency Stop (`E-STOP`)** checked synchronously before every action; hotkey (`Ctrl+Alt+Shift+S` or UI button) trips E-STOP immediately |
| Cross-User Memory Leakage | Info Disclosure | Vector search returns another user's private docs/episodes | Mandatory `user_id` filter injected by `MemoryService` repository layer (not caller-supplied prompt text) |
| Duplicate Side Effects on Retry | Tampering | Broker redelivery causes duplicate email send or duplicate file move | `Idempotency-Key` ledger + workflow checkpoint versioning + transactional state transitions |
| Audit Tampering | Repudiation | Compromised component alters audit log | Append-only `audit_events` with SHA-256 hash chain (`prev_hash` → `entry_hash`) and periodic verification endpoint |
| Secret Leakage | Info Disclosure | API keys committed to repo or logged in tool history | `.env.example` only; redaction middleware strips `api_key`, `token`, `password`, `authorization` before logging/persisting |

---

## 3. Risk Classification Matrix

| Risk Level | Examples | Default Policy |
|---|---|---|
| **LOW** | Read files inside authorized folder, list directory, analyze CSV, compute statistics, generate new output report in authorized output dir, prepare email draft (unsent), read window metadata | Auto-allowed with audit log & post-action validation |
| **MEDIUM** | Move files, organize folders, rename files, overwrite/modify existing documents, launch allowlisted apps, change app settings | Configurable approval (default: require approval unless user pre-approved folder rule) |
| **HIGH** | Send email (`email.send`), delete files (`file.delete`), install software, financial actions, share sensitive documents, administrative operations, raw clipboard paste of sensitive data | **Mandatory Human Approval** — workflow checkpoints and waits; never auto-approved |

---

## 4. Emergency Stop (E-STOP) Guarantee

- Triggered via `POST /api/v1/desktop/emergency-stop`, UI header red button, or keyboard kill-switch.
- Sets persistent E-STOP flag (`desktop:estop` + local state file) atomically.
- Blocks **all** desktop automation dispatches and transitions active automation subtasks to `PAUSED`.
- Requires explicit authenticated operator reset (`POST /api/v1/desktop/emergency-stop/reset`) with reason logged to `audit_events`.


---

## 5. v1.1 Additional Controls

- **Isolated Desktop Execution**: `desktop_automation_service` runs as a dedicated local Windows companion process authenticated via scoped service token (`X-Desktop-Service-Token`). No arbitrary shell execution or unrestricted network exposure (binds `127.0.0.1` by default).
- **Dual Permission Gates (App + Folder)**:
  - Desktop actions require an active `app_permissions` grant for the target executable/window (`allow_launch`, `allow_focus`, `allow_input`, `allow_capture`).
  - File operations require an active `authorized_folder_scopes` grant containing the canonicalized resolved path (`allow_read`, `allow_write`, `allow_move`, `allow_delete`).
- **Action Preview Enforcement**: Sensitive (`MEDIUM`/`HIGH`) operations cannot transition to `WAITING_FOR_APPROVAL` without a populated `ActionPreview` detailing what will change, whether it is reversible, and the exact target payload/hashes.
- **Dialog Safety Policy**: Unexpected dialogs/popups are never blindly clicked (`OK`/`Yes`). Only non-destructive informational dismissals explicitly allowlisted are automated; permission/UAC/security/overwrite/delete prompts always trigger pause & escalation.
