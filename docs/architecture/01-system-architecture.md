# ORCHESTRA AI — System Architecture

> Version: 1.0.0  
> Status: Phase 1 Baseline  
> Target OS: Windows 10 / 11 (Desktop Automation Host) + Containerized Backend Services

---

## 1. Architectural Goals & Principles

ORCHESTRA AI is an enterprise-grade autonomous multi-agent desktop intelligence platform designed around strict separation between **probabilistic AI reasoning** and **deterministic execution**.

Core principles applied across every subsystem:

1. **Domain-Driven Design (DDD) & Clean Architecture** — Pure domain models and state machines (`packages/contracts`, service `domain/` layers) have zero dependency on FastAPI, SQLAlchemy, LangGraph, or Windows APIs.
2. **Event-Driven & Microservices-Oriented** — 15 logical services with explicit API contracts, independent data ownership, synchronous REST for queries/commands, asynchronous broker events for workflow execution and agent coordination, and WebSockets for live UI streaming.
3. **Zero-Trust Security & Least Privilege** — No LLM output executes directly on the OS. Every tool call and desktop action passes through policy evaluation, allowlists, schema validation, permission checks, and (for medium/high-risk actions) human-in-the-loop approval.
4. **Explicit Workflow State & Fault Isolation** — Finite-state-machine enforcement for task lifecycle (`CREATED` → `PLANNING` → `READY` → `RUNNING` → `WAITING_FOR_APPROVAL` → `PAUSED` → `RETRYING` → `COMPLETED` | `FAILED` | `CANCELLED`), persistent checkpoints, idempotency keys, retries with exponential backoff, circuit breakers, and dead-letter queues.
5. **No Fabricated Execution** — No mock LLM responses or simulated desktop successes in production code paths. Missing credentials, unavailable services, or unimplemented OS integrations report explicit structured errors and health states.
6. **Observability by Design** — OpenTelemetry trace context propagation (`trace_id`, `span_id`, `correlation_id`), structured JSON logging, Prometheus metrics, and immutable audit trails for every state transition, tool invocation, approval decision, and desktop action.

---

## 2. High-Level System Architecture

```mermaid
flowchart TB
    subgraph ClientLayer["Client Layer (Windows 10/11)"]
        DesktopUI["A. Desktop Client (Electron + React + TS)"]
        DesktopAuto["H. Desktop Automation Service (Local Windows UIA)"]
    end

    subgraph EdgeLayer["API & Identity Edge"]
        Gateway["B. API Gateway Service (REST + WS)"]
        Auth["C. Auth & Authorization Service (JWT/RBAC/mTLS)"]
    end

    subgraph CoreOrchestration["Intelligence & Execution Plane"]
        Orchestrator["D. Agent Orchestration Service (LangGraph)"]
        Planner["G. Task Planning Service"]
        Workflow["M. Workflow Execution Service (FSM + Checkpoints)"]
        Runtime["E. Agent Runtime Service (10 Specialized Agents)"]
        Registry["F. Agent Registry Service"]
    end

    subgraph CapabilityLayer["Capabilities, Memory & Governance"]
        Tools["I. Tool Integration Service"]
        Files["O. Document & File Mgmt Service"]
        Memory["J. Persistent Memory Service"]
        Approval["K. Human Approval Service"]
        Notify["L. Notification Service"]
        Audit["N. Observability & Audit Service"]
    end

    subgraph InfraLayer["Infrastructure & Storage"]
        PG[("PostgreSQL")]
        Redis[("Redis")]
        Qdrant[("Qdrant Vector DB")]
        RMQ[("RabbitMQ Broker")]
        OTel["OpenTelemetry / Prometheus / Grafana"]
    end

    DesktopUI -->|HTTPS / WSS| Gateway
    Gateway --> Auth
    Gateway --> Orchestrator
    Gateway --> Workflow
    Gateway --> Approval
    Gateway --> Memory
    Gateway --> Registry
    Gateway --> Audit
    Gateway --> Files
    Gateway --> Notify

    Orchestrator --> Planner
    Orchestrator --> Workflow
    Orchestrator --> Runtime
    Orchestrator --> Registry
    Runtime --> Tools
    Runtime --> Memory
    Runtime --> Approval
    Runtime --> Files
    Runtime -->|Signed Local IPC / WSS| DesktopAuto

    Tools --> PG
    Workflow --> PG
    Auth --> PG
    Approval --> PG
    Memory --> PG
    Memory --> Qdrant
    Registry --> PG
    Audit --> PG
    Files --> PG

    Orchestrator <--> RMQ
    Workflow <--> RMQ
    Runtime <--> RMQ
    Approval <--> RMQ
    Notify <--> RMQ
    Audit <--> RMQ

    Gateway --> Redis
    Workflow --> Redis
    Memory --> Redis

    Audit --> OTel
```

---

## 3. Repository Structure (Planned Monorepo)

```text
orchestra-ai/
├── docs/
│   └── architecture/               # Phase 1 specs (this folder)
├── packages/
│   ├── contracts/                  # Shared Pydantic v2 schemas, FSM, events, error envelopes
│   ├── core/                       # Clean-arch ports (Broker, VectorStore, LLMProvider, SecretStore),
│   │                               # logging, OTel, circuit breaker, retry, security utilities
│   └── agent_sdk/                  # BaseAgent, AgentContext, ToolPermissionGuard, BudgetTracker
├── services/
│   ├── api_gateway/                # B. Edge routing, rate limiting, WebSocket hub
│   ├── auth_service/               # C. JWT auth, RBAC, service-to-service tokens
│   ├── orchestrator_service/       # D. Multi-agent coordination & LangGraph state graph
│   ├── agent_runtime_service/      # E. 10 specialized agent implementations & execution loop
│   ├── agent_registry_service/     # F. Agent definitions, schemas, budgets, capabilities
│   ├── task_planning_service/      # G. Intent decomposition, DAG planning, complexity estimation
│   ├── desktop_automation_service/ # H. Windows UIA, window mgmt, controlled input, E-STOP
│   ├── tool_integration_service/   # I. Permission-aware tool registry & dispatcher
│   ├── memory_service/             # J. Short/long-term/episodic/semantic memory + Qdrant
│   ├── approval_service/           # K. Risk scoring, HITL pause/resume, escalation
│   ├── notification_service/       # L. Real-time WS/toast/email notifications
│   ├── workflow_service/           # M. Persistent DAG state machine, checkpoints, recovery
│   ├── observability_service/      # N. Audit log ingestion, metrics, trace correlation
│   └── document_service/           # O. Folder-scoped file ops, CSV analysis, XLSX/DOCX/PDF
├── apps/
│   └── desktop_client/             # A. React + TypeScript + Vite + Electron (14 screens)
├── infrastructure/
│   ├── docker/                     # Dockerfiles per service
│   ├── docker-compose.yml          # Full production-like stack (PG, Redis, Qdrant, RMQ, OTel)
│   ├── prometheus/                 # Scrape configs & alert rules
│   ├── grafana/                    # Dashboards
│   └── env/                        # .env.example templates (never real secrets)
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── security/
│   ├── resilience/
│   ├── agent_eval/
│   └── e2e/
└── scripts/                        # Local Windows dev runner, DB migrations, smoke checks
```

---

## 4. Dual Runtime Deployment Modes

Because the current development host has **Node.js 22.19 + Python 3.11.9 + Git** (and does not yet have Docker, Rust, or live LLM API keys installed), the architecture explicitly supports two clean modes via dependency injection over `packages/core` ports:

| Port / Dependency | Production / Container Mode (`docker-compose.yml`) | Local Windows Native Dev Mode (`scripts/dev-local.ps1`) |
|---|---|---|
| Relational DB | PostgreSQL 16 (asyncpg + Alembic) | SQLite (`aiosqlite` + SQLAlchemy 2.0 async) — **real persisted DB**, same ORM & migrations |
| Message Broker | RabbitMQ 3.13 (`aio-pika`, DLQ, durable queues) | In-process/persisted `LocalAsyncEventBus` implementing the exact `MessageBrokerPort` |
| Vector Store | Qdrant Server | Qdrant Local disk-backed mode (`qdrant-client` path mode) or explicit keyword/cosine SQLite vector index fallback if Qdrant pkg absent |
| Cache / Coordination | Redis 7 (`redis.asyncio`) | In-memory TTL cache implementing `CachePort` (single-process dev only) |
| Desktop Automation | Local Windows Agent Daemon (`pywinauto` / Win32 UIA) | Local Windows Agent Daemon with explicit folder allowlist & E-STOP |
| LLM Provider | OpenAI / Anthropic / Gemini / Ollama via `.env` | Real provider via `.env`; explicit `LLM_CREDENTIALS_REQUIRED` error (never faked) if unset |
| Desktop Client | Electron Windows installer (`.exe`/NSIS) | Electron dev window / Vite browser UI on `localhost` |

> **Architectural Integrity Guarantee**: Even in Local Dev Mode, every service router, database transaction, workflow FSM transition, approval pause/resume, file scan, CSV analysis, `.xlsx` generation, `.docx` generation, validation check, and audit log executes **for real**. The only things requiring external credentials/runtimes are: (1) live LLM inference, (2) SMTP/Graph email sending, (3) Docker containers (PG/Redis/RabbitMQ/Qdrant server), and (4) interactive Windows GUI control (when run outside an interactive desktop session).

---

## 5. Multi-Agent Coordination Flow

```mermaid
sequenceDiagram
    participant U as User (Desktop UI)
    participant GW as API Gateway
    participant WF as Workflow Service
    participant OR as Orchestrator Agent
    participant PL as Planner Agent
    participant SEC as Security & Policy Agent
    participant AG as Specialized Agents
    participant VAL as Validation Agent
    participant AP as Human Approval Service
    participant MEM as Memory Service
    participant AUD as Audit Service

    U->>GW: Submit instruction + authorized folder scope
    GW->>WF: Create Workflow (state: CREATED)
    GW->>AUD: Log command received
    WF->>OR: Dispatch workflow.created event
    OR->>WF: Transition → PLANNING
    OR->>MEM: Retrieve relevant context (untrusted data tag)
    OR->>PL: Generate dependency-aware task DAG
    PL-->>OR: Typed ExecutionPlan (parallel + sequential stages)
    OR->>WF: Persist DAG & transition → READY → RUNNING

    loop For each ready DAG stage
        OR->>SEC: Classify action risk & check tool permissions
        alt LOW RISK (permitted)
            OR->>AG: Execute task (bounded budget, timeout, retry)
            AG-->>OR: Structured artifact + evidence
            OR->>VAL: Verify output & post-conditions
            VAL-->>OR: Verification verdict (PASS / RETRY / FAIL)
        else MEDIUM/HIGH RISK (approval required)
            OR->>AP: Create ApprovalRequest with evidence
            OR->>WF: Checkpoint & transition → WAITING_FOR_APPROVAL
            U->>AP: Review & Approve / Reject / Modify
            AP-->>OR: Emit approval.decided event
            OR->>WF: Resume → RUNNING (or CANCELLED/FAILED)
        end
        OR->>AUD: Record immutable execution & verification audit
    end

    OR->>MEM: Store episodic summary + approved preferences
    OR->>WF: Transition → COMPLETED (only if all required tasks verified)
    WF-->>GW: Stream final ExecutionReport via WebSocket
    GW-->>U: Display report & real generated artifacts
```


---

## 6. Refined Architecture Enhancements (v1.1)

The following enterprise enhancements are now baseline requirements across the platform:

1. **Advanced Desktop Intelligence (`services/desktop_automation_service`)**
   - Visual understanding layer combining **Windows UI Automation (UIA) / Accessibility tree** (primary), **application-specific APIs** (secondary), and **Computer Vision / OCR / template matching** (fallback when UIA nodes are unavailable or owner-drawn).
   - Mandatory **pre-action snapshot & post-action verification** (window title/focus, control state, pixel/tree diff, expected artifact check).
   - Automatic **unexpected dialog / popup detection** (modal OS prompts, Save As dialogs, error dialogs, crash alerts) with safe recovery policies (capture screenshot, classify dialog, dismiss only safe allowlisted prompts, otherwise pause and escalate to human).
   - Runs strictly as a **locally executed Windows companion service** isolated behind an authenticated local channel.

2. **Advanced Multi-Agent Coordination (`packages/agent_sdk`, `orchestrator_service`, `agent_runtime_service`)**
   - Typed **Agent-to-Agent (A2A) message bus** (`A2AMessage`: `from_agent`, `to_agent`, `message_type`, `correlation_id`, `payload`, `trust_level`).
   - **Dynamic task delegation & parallel DAG fan-out** for independent subtasks.
   - **Shared Resource Conflict Resolution**: cooperative resource lease/locking manager (`ResourceLockManager`) preventing concurrent writes to the same file, folder, or active Windows application window.
   - Per-agent **execution budgets** (tokens, cost USD, tool calls), **maximum iteration limits**, and **timeout policies**.
   - **Self-evaluation** step inside each agent followed by **independent Validation Agent** verification (two-person integrity).

3. **Enterprise Workflow Management (`workflow_service`)**
   - **Workflow Replay & Immutable Execution History**: every state transition, A2A message, decision, and checkpoint is sequenced (`seq_no`) so any workflow can be inspected chronologically or replayed cleanly from any safe checkpoint.
   - **Checkpoint-based Crash Recovery**: automatic detection of orphaned `RUNNING` workflows on startup with safe resume/retry semantics.
   - Full lifecycle controls: **cancel, pause, resume, retry** with optimistic locking (`version`).

4. **Advanced Security & Action Previews (`approval_service`, `tool_integration_service`)**
   - **Isolated desktop automation execution** with separate process boundary, **application-level permissions** (explicit allowlist of executables/window classes), and **folder-level permissions** (read/write/move/delete flags per user-authorized scope).
   - **Structured Action Preview** attached to every sensitive `ApprovalRequest` (exact diff/before-after, target path/app, email recipient/body/attachments, SHA-256 hashes).
   - Global **Emergency Stop (`E-STOP`)** that atomically halts automation and pauses active subtasks.

5. **Confirmed Stack & Delivery Discipline**
   - **Desktop Client**: Electron + React + TypeScript + Vite (confirmed).
   - **Vertical Slice Priority**: End-to-end milestone demonstrating *real Windows application automation* (e.g., launching/focusing Windows Explorer or Notepad/Word/Excel and inspecting real UIA state) alongside real document generation, validation, approval pause/resume, and UI display — **before** building all 14 secondary screens.
   - **Zero Mock Data**: Every UI view binds strictly to live backend APIs and WebSocket events.
