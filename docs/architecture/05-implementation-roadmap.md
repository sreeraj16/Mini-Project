# Implementation Roadmap & Acceptance Criteria

## 1. Phased Delivery Plan

| Phase | Name | Deliverables | Exit Criteria |
|---|---|---|---|
| **Phase 1** | Architecture | System architecture, 15-service boundaries & API/event contracts, normalized DB/Qdrant/Redis schema, STRIDE threat model, roadmap | All 5 docs created and reviewed |
| **Phase 2** | Foundation | Monorepo layout, `packages/contracts`, `packages/core`, `auth_service`, `observability_service`, DB models & migrations, local event bus + RabbitMQ port, Redis/memory cache port, Docker Compose + Dockerfiles, `.env.example`, health checks, structured logging | Unit & contract tests pass; auth + health + audit hash chain live |
| **Phase 3** | Orchestration & Vertical Slice Core | `agent_registry_service` (10 agents), `task_planning_service`, `workflow_service` (strict FSM + checkpoints), `tool_integration_service` (permission guard), `document_service` (folder scope, CSV analysis, real `.xlsx`, real `.docx`, validation), `agent_runtime_service`, `orchestrator_service` | End-to-end orchestration runs real pipeline and generates verified `.xlsx` & `.docx` |
| **Phase 4** | Windows Desktop Automation | `desktop_automation_service`: app discovery, window enumeration, allowlist launcher, focus mgmt, screen capture, UIA adapter (`pywinauto`/Win32), controlled keyboard/mouse adapter, pre/post verification, **Emergency Stop** | Safe controller tests pass; real Windows enumeration verified (GUI input gated on allowlist & E-STOP) |
| **Phase 5** | Persistent Memory | `memory_service`: STM/LTM/Episodic/Semantic layers, Qdrant adapter + local vector persistence fallback, dedup, expiration, provenance, untrusted tagging, user isolation | Memory CRUD, semantic retrieval, dedup, isolation tests pass |
| **Phase 6** | Human Governance | `approval_service`: risk classifier, pause/resume checkpoint integration, approve/reject/modify API, expiration worker, `notification_service`, email draft + approval-gated SMTP/Graph adapter | Full HITL pause → review → reject/approve/modify → resume verified by integration tests |
| **Phase 7** | Enterprise Desktop UI | `apps/desktop_client` (React + TS + Vite + Electron shell): dark-mode enterprise command center with **all 14 required screens**, live WebSocket updates, interactive workflow DAG visualization, Approval Center, Desktop Automation Monitor + E-STOP button, Memory Explorer, Audit Logs | Builds cleanly (`vite build`), connects to real APIs & WebSocket (zero hardcoded demo metrics) |
| **Phase 8** | Quality & Deployment | Unit, integration, contract, security, resilience, and E2E acceptance tests; Docker production stack verification; deployment guide | Test suite green with real execution logs; honest limitation matrix documented |

---

## 2. First End-to-End Acceptance Milestone

**User Instruction:**
> "Find the project documents in my selected folder, analyze any available CSV files, create an Excel summary, prepare a Word report, and draft an email to my project guide. Ask me before sending the email."

**Verified 16-Step Pipeline:**
1. Orchestrator receives instruction + user-authorized folder scope (never scans full disk).
2. Planner creates a dependency-aware DAG (parallelizable steps grouped cleanly).
3. File Management Agent scans only the authorized folder and indexes discovered files.
4. Spreadsheet Agent profiles & analyzes real CSV files (row counts, schemas, missing values, numeric stats, correlations, anomalies).
5. Spreadsheet Agent creates a **real `.xlsx` workbook** (`openpyxl`) with Summary, Dataset Stats, Data Preview sheets, formulas, and embedded chart.
6. Document Agent creates a **real `.docx` Word report** (`python-docx`) with Executive Summary, File Inventory, Data Insights, Recommendations, and artifact references.
7. Validation Agent verifies both artifacts actually exist on disk, are non-empty, open cleanly with valid schemas/hashes, and match CSV source totals.
8. Email Agent prepares a structured **unsent email draft** (`.eml` / DB record) with recipient, subject, body, and attachment metadata (`xlsx` + `docx`).
9. Security & Policy Agent classifies `email.send` as **`HIGH` risk** and enforces mandatory approval.
10. Human Approval Service persists checkpoint, pauses workflow in `WAITING_FOR_APPROVAL`, and notifies the user in real time via WebSocket.
11. User inspects proposed email draft, evidence, and attachments inside the Approval Center.
12. User approves, rejects, or modifies the email draft.
13. If approved: sends via configured real SMTP provider (or explicitly fails/reports `SMTP_NOT_CONFIGURED` — never fabricates a send!). If rejected: records decision without sending.
14. Workflow records final authoritative state and verification summary.
15. Memory Service persists episodic outcome and approved preferences (excluding sensitive payloads).
16. Desktop Client displays live progress throughout and renders the final Execution Report with real file links and audit trail.

---

## 3. Architectural Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| No Docker / PG / Redis / RabbitMQ / Qdrant installed locally | Cannot run full container cluster immediately on this host | Dual runtime adapters over `packages/core` ports: full `docker-compose.yml` for production AND real SQLite/local-disk/in-process adapters for immediate local Windows dev & testing |
| No LLM API keys configured in environment | Live LLM planning cannot invoke cloud models until keys provided | Pluggable `LLMProvider` port (OpenAI, Anthropic, Gemini, Ollama). Deterministic structural planner works transparently for known core workflows only when explicitly enabled, OR returns explicit `LLM_CREDENTIALS_REQUIRED` — zero fake AI responses |
| `python.exe` on Windows PATH resolves to Microsoft Store stub | CLI commands fail with access errors | Pin virtual environment directly from `Python311\python.exe` and document activation in scripts |
| Rust/Cargo not installed locally | Cannot compile Tauri desktop shell natively right now | Use **Electron** (Node 22 + npm 10 already installed) for the Windows desktop client; keep React frontend shell-agnostic so Tauri can be added later |
| Interactive Windows GUI automation fragility (DPI, popups, Office COM) | Coordinate clicks can miss targets | Hierarchy: (1) direct document APIs (`openpyxl`/`python-docx`), (2) Win32/UIA accessibility tree (`pywinauto`), (3) vision/OCR fallback, (4) bounded coordinates only as last resort; pre/post verification mandatory |
| OneDrive path syncing & spaces in directory (`Mini Project`) | File locks during rapid writes/tests | Quote paths strictly, use atomic temp-file writes + rename, keep virtualenvs/caches configurable |


---

## 4. Updated Delivery Strategy (v1.1)

- **Confirmed Desktop Shell**: Electron + React + TypeScript + Vite.
- **Incremental Service Rollout**: Retain all 14 logical backend service boundaries (`B`–`O`), implementing them incrementally with clean package boundaries so each can run either embedded in the local dev composition gateway OR as an independent container.
- **Real Windows Automation in Milestone 1**: The first end-to-end milestone verifies **actual Windows desktop interaction** via the local companion service (enumerating real running windows, launching/focusing an approved Windows app such as File Explorer on the authorized folder, inspecting UIA elements, capturing optional screenshot evidence, and respecting E-STOP) in addition to CSV analysis, real `.xlsx`/`.docx` generation, validation, email draft, `HIGH` risk approval pause/resume, and UI visualization.
- **Vertical Slice First**: Build Core Foundation → Orchestration + Document + Approval + Desktop Companion vertical slice → Minimal live Command Center / Workflow / Approval UI → verify full E2E → expand remaining enterprise screens and integrations.
