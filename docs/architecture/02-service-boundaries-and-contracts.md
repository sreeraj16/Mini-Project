# Service Boundaries, API Contracts & Event Taxonomy

## 1. Service Inventory (A–O)

Every service has a single domain owner, explicit REST prefix, health endpoints (`/health/live`, `/health/ready`, `/metrics`), versioned Pydantic schemas, and isolated data tables.

| Code | Service | Port (Dev) | Primary Responsibility | Owned Entities |
|---|---|---|---|---|
| **A** | Desktop Client (`apps/desktop_client`) | 5173 (UI) | Electron + React + TS desktop shell, 14 enterprise views, local folder picker, WSS client | Local UI state only |
| **B** | API Gateway (`services/api_gateway`) | 8000 | Edge termination, JWT validation, rate limiting, request correlation, reverse proxy, WebSocket broadcast hub | None (stateless + Redis rate limit) |
| **C** | Auth & Authorization (`services/auth_service`) | 8001 | User identity, password hashing (Argon2/bcrypt), JWT access/refresh tokens, RBAC, service-to-service API tokens | `users`, `sessions`, `service_tokens` |
| **D** | Agent Orchestration (`services/orchestrator_service`) | 8002 | LangGraph-backed stateful orchestration, dependency scheduling, parallel branch fan-out, failure escalation, result aggregation | Orchestration run checkpoints |
| **E** | Agent Runtime (`services/agent_runtime_service`) | 8003 | Execution sandbox for all 10 specialized agents, budget enforcement, timeouts, retries, structured message passing | `agent_executions` |
| **F** | Agent Registry (`services/agent_registry_service`) | 8004 | Agent catalog, system instructions, allowed tools, execution budgets, dynamic capability discovery | `agents`, `agent_configurations` |
| **G** | Task Planning (`services/task_planning_service`) | 8005 | Intent extraction, DAG generation, dependency analysis, parallelization hints, complexity estimation | Plan snapshots (stored via Workflow) |
| **H** | Desktop Automation (`services/desktop_automation_service`) | 8006 | Local Windows UIA/accessibility engine, app discovery, allowlisted launch, window focus, screenshot capture, verified mouse/key input, E-STOP | Local action ledger |
| **I** | Tool Integration (`services/tool_integration_service`) | 8007 | Tool registry, JSON schemas, permission-aware dispatcher, timeout/retry policies, untrusted output tagging | `tool_definitions`, `tool_executions` |
| **J** | Persistent Memory (`services/memory_service`) | 8008 | Short-term, long-term, episodic, semantic memory; Qdrant vector search; provenance, dedup, expiration, user isolation | `memory_records` + Qdrant collections |
| **K** | Human Approval (`services/approval_service`) | 8009 | Risk classification engine, approval queue, expiration, pause/resume signaling, edit-before-approve, history | `approval_requests`, `approval_decisions` |
| **L** | Notification (`services/notification_service`) | 8010 | WebSocket push notifications, approval alerts, Windows desktop toast adapter, email alert adapter | `notifications` |
| **M** | Workflow Execution (`services/workflow_service`) | 8011 | Authoritative FSM engine, tasks/subtasks CRUD, persistent checkpoints, restart recovery, idempotency | `tasks`, `subtasks`, `workflow_executions` |
| **N** | Observability & Audit (`services/observability_service`) | 8012 | Immutable append-only audit log, OpenTelemetry collector integration, metrics aggregation, latency/token analytics | `audit_events`, `system_configurations` |
| **O** | Document & File Mgmt (`services/document_service`) | 8013 | Folder-scoped safe filesystem ops, CSV profiling & analysis, real `.xlsx` (`openpyxl`), real `.docx` (`python-docx`), PDF generation, artifact hashing & validation | `file_operations` (artifact ledger) |

> **Deployment Composition Note**: In production Docker Compose, each service runs as an independent container. For lightweight local Windows development, services B–O can run either as individual `uvicorn` processes **or** mounted cleanly as isolated FastAPI sub-apps inside a composition host (`scripts/run_gateway_local.py`) while strictly preserving HTTP/port contracts and module boundaries (no cross-service direct DB writes).

---

## 2. Standard API Conventions

- **Versioning**: All REST endpoints prefixed with `/api/v1/...`.
- **Correlation**: Every request accepts/emits `X-Correlation-ID`, `X-Request-ID`, and W3C `traceparent`.
- **Idempotency**: Mutating endpoints (`POST`) support `Idempotency-Key` header.
- **Standard Error Envelope**:

```json
{
  "error": {
    "code": "APPROVAL_REQUIRED",
    "message": "Action 'email.send' is classified HIGH risk and requires human approval.",
    "details": {
      "approval_id": "apr_01J...",
      "risk_level": "HIGH",
      "workflow_id": "wf_01J..."
    },
    "correlation_id": "cor_01J...",
    "timestamp": "2026-12-19T04:15:00Z"
  }
}
```

- **Health Endpoints (every service)**:
  - `GET /health/live` → `200 { "status": "ok", "service": "<name>" }`
  - `GET /health/ready` → `200` (all dependencies healthy) or `503` with per-dependency status (`database`, `broker`, `vector_store`, `llm_provider`, etc.).

---

## 3. Core REST Endpoint Surface

- **Auth (`/api/v1/auth`)**: `POST /register`, `POST /login`, `POST /refresh`, `POST /logout`, `GET /me`, `POST /service-tokens`
- **Workflows & Tasks (`/api/v1/workflows`, `/api/v1/tasks`)**: `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/pause`, `POST /tasks/{id}/resume`, `POST /tasks/{id}/cancel`, `GET /workflows/{id}`, `GET /workflows/{id}/graph`, `GET /workflows/{id}/checkpoints`
- **Orchestration (`/api/v1/orchestrate`)**: `POST /execute`, `POST /plan`, `GET /runs/{id}`
- **Agents (`/api/v1/agents`)**: `GET /agents`, `GET /agents/{id}`, `PATCH /agents/{id}/config`, `GET /agents/{id}/executions`, `GET /agent-executions/active`
- **Tools (`/api/v1/tools`)**: `GET /tools`, `GET /tools/{id}`, `POST /tools/dispatch`, `GET /tools/executions`
- **Desktop Automation (`/api/v1/desktop`)**: `GET /status`, `GET /apps`, `GET /windows`, `POST /apps/launch`, `POST /windows/focus`, `POST /capture`, `POST /actions`, `POST /emergency-stop`, `POST /emergency-stop/reset`
- **Documents & Files (`/api/v1/documents`)**: `POST /scopes` (authorize folder), `GET /scopes`, `POST /scan`, `POST /organize`, `POST /csv/analyze`, `POST /excel/create`, `POST /word/create`, `POST /validate`, `GET /artifacts/{id}`
- **Memory (`/api/v1/memory`)**: `POST /memory`, `POST /memory/search`, `GET /memory`, `PATCH /memory/{id}`, `DELETE /memory/{id}`
- **Approvals (`/api/v1/approvals`)**: `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/decide` (`approve` | `reject` | `modify`), `GET /approvals/policies`, `PATCH /approvals/policies`
- **Notifications (`/api/v1/notifications`)**: `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`
- **Observability & Audit (`/api/v1/audit`, `/api/v1/analytics`)**: `GET /audit/events`, `GET /analytics/summary`, `GET /analytics/agents`, `GET /settings`, `PATCH /settings`

---

## 4. WebSocket Real-Time Protocol

Endpoint: `WS /api/v1/ws?token=<jwt>`

Every pushed message uses the typed envelope:

```json
{
  "event_id": "evt_01J...",
  "event_type": "workflow.state_changed",
  "source_service": "workflow_service",
  "correlation_id": "cor_01J...",
  "timestamp": "2026-12-19T04:15:02Z",
  "payload": {}
}
```

Subscribed UI events:
- `workflow.created`, `workflow.state_changed`, `workflow.graph_updated`, `workflow.completed`, `workflow.failed`
- `task.updated`, `subtask.updated`
- `agent.started`, `agent.progress`, `agent.tool_called`, `agent.completed`, `agent.failed`
- `approval.requested`, `approval.decided`, `approval.expired`
- `desktop.action_executed`, `desktop.emergency_stop`
- `notification.created`
- `audit.recorded`

---

## 5. Asynchronous Event Taxonomy (RabbitMQ Exchanges)

Topic exchange: `orchestra.events` (durable) + Dead-Letter Exchange: `orchestra.dlx` → `orchestra.dlq`.

| Routing Key | Producer | Consumers | Idempotency Key |
|---|---|---|---|
| `task.submitted` | API Gateway | Orchestrator, Audit | `task_id` |
| `workflow.plan_requested` | Orchestrator | Task Planning | `workflow_id + plan_version` |
| `workflow.state_changed` | Workflow | Notification, Audit, Gateway WS | `workflow_id + version` |
| `agent.task_dispatched` | Orchestrator | Agent Runtime, Audit | `subtask_id + attempt` |
| `agent.task_completed` | Agent Runtime | Orchestrator, Workflow, Memory, Audit | `execution_id` |
| `agent.task_failed` | Agent Runtime | Orchestrator, Workflow, Notification, Audit | `execution_id` |
| `tool.executed` | Tool Integration | Audit, Observability | `tool_execution_id` |
| `approval.requested` | Approval | Workflow, Notification, Gateway WS, Audit | `approval_id` |
| `approval.decided` | Approval | Orchestrator, Workflow, Notification, Audit | `approval_id + decision_id` |
| `desktop.action_executed` | Desktop Automation | Audit, Gateway WS | `action_id` |
| `desktop.estop_triggered` | Desktop Automation | Orchestrator, Workflow, Runtime, Notification, Audit | `estop_event_id` |
| `memory.record_upserted` | Memory | Audit | `memory_id + version` |

---

## 6. Explicit Workflow & Task State Machine

Allowed transitions only (all others raise `InvalidStateTransitionError`):

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PLANNING
    CREATED --> CANCELLED
    PLANNING --> READY
    PLANNING --> FAILED
    PLANNING --> CANCELLED
    READY --> RUNNING
    READY --> PAUSED
    READY --> CANCELLED
    RUNNING --> WAITING_FOR_APPROVAL
    RUNNING --> PAUSED
    RUNNING --> RETRYING
    RUNNING --> COMPLETED
    RUNNING --> FAILED
    RUNNING --> CANCELLED
    WAITING_FOR_APPROVAL --> RUNNING
    WAITING_FOR_APPROVAL --> PAUSED
    WAITING_FOR_APPROVAL --> CANCELLED
    WAITING_FOR_APPROVAL --> FAILED
    PAUSED --> RUNNING
    PAUSED --> READY
    PAUSED --> CANCELLED
    RETRYING --> RUNNING
    RETRYING --> FAILED
    RETRYING --> CANCELLED
    COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```


---

## 7. v1.1 Contract Additions

- **Agent-to-Agent Protocol**: `A2AMessage` (`request`, `response`, `delegation`, `conflict_notice`, `self_eval`, `validation_result`, `escalation`) routed with correlation and provenance IDs.
- **Resource Conflict Leases**: `resource_id` keys (`file:<canonical_path>`, `window:<app_name>`, `email:draft:<id>`) locked with TTL and FIFO wait/escalation on contention.
- **Action Previews**: `ActionPreview` schema attached to `ApprovalRequest` containing `summary`, `risk_level`, `before_state`, `after_state`, `affected_paths`, `reversible`, and `expires_at`.
- **Workflow Replay Endpoints**:
  - `GET /api/v1/workflows/{id}/history` — chronological sequence of transitions, A2A messages, tool calls, and decisions.
  - `POST /api/v1/workflows/{id}/replay` — creates a new replay run from a specified checkpoint sequence number (never mutates historical audit records).
- **Application Permission Endpoints**:
  - `GET /api/v1/security/app-permissions`, `POST /api/v1/security/app-permissions`, `DELETE /api/v1/security/app-permissions/{id}`
  - `GET /api/v1/security/folder-scopes`, `POST /api/v1/security/folder-scopes`, `DELETE /api/v1/security/folder-scopes/{id}`
