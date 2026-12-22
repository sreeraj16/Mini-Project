# Database, Memory & Caching Architecture

## 1. Relational Schema (PostgreSQL 16 / SQLite Async Compatible)

All primary keys use UUIDv7/UUID4 string identifiers (`VARCHAR(36)`) for safe cross-service generation, idempotency, and zero sequence leakage. All timestamps are UTC ISO-8601 (`TIMESTAMPTZ` in PostgreSQL).

### Core Entities (16 Required)

1. **`users`** — `id (PK)`, `email (UNIQUE, INDEX)`, `display_name`, `password_hash`, `role (admin|operator|viewer)`, `is_active`, `created_at`, `updated_at`.
2. **`sessions`** — `id (PK)`, `user_id (FK users)`, `refresh_token_hash (UNIQUE)`, `expires_at (INDEX)`, `revoked_at`, `client_info`, `created_at`.
3. **`agents`** — `id (PK)`, `code (UNIQUE)` (`orchestrator`, `planner`, `research`, `desktop`, `file_management`, `document`, `spreadsheet`, `email`, `validation`, `security_policy`), `name`, `role_description`, `system_instructions`, `is_enabled`, `version`, `created_at`, `updated_at`.
4. **`agent_configurations`** — `id (PK)`, `agent_id (FK agents, INDEX)`, `model_provider`, `model_name`, `temperature`, `max_tokens`, `max_steps`, `timeout_seconds`, `max_retries`, `allowed_tools_json`, `budget_usd`, `updated_by (FK users)`, `updated_at`.
5. **`tasks`** — `id (PK)`, `user_id (FK users, INDEX)`, `title`, `instruction`, `authorized_folder_scope`, `status (FSM CHECK, INDEX)`, `priority`, `idempotency_key (UNIQUE nullable)`, `metadata_json`, `created_at`, `updated_at`, `completed_at`.
6. **`workflow_executions`** — `id (PK)`, `task_id (FK tasks, INDEX)`, `user_id (FK users, INDEX)`, `status (FSM CHECK, INDEX)`, `plan_version`, `plan_json`, `checkpoint_json`, `started_at`, `paused_at`, `completed_at`, `error_json`, `version (optimistic lock)`, `total_tokens`, `total_cost_usd`, `duration_ms`.
7. **`subtasks`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `task_key`, `title`, `assigned_agent_code (FK agents.code)`, `depends_on_json`, `parallel_group`, `status (FSM CHECK, INDEX)`, `risk_level (LOW|MEDIUM|HIGH)`, `input_json`, `output_json`, `evidence_json`, `verification_status`, `attempt_count`, `max_attempts`, `started_at`, `completed_at`, `error_message`.
8. **`agent_execution_records`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `subtask_id (FK subtasks, INDEX)`, `agent_code (INDEX)`, `status`, `prompt_tokens`, `completion_tokens`, `cost_usd`, `duration_ms`, `input_summary`, `output_summary`, `error_detail`, `correlation_id (INDEX)`, `started_at`, `completed_at`.
9. **`tool_definitions`** — `id (PK)`, `tool_id (UNIQUE)`, `name`, `category`, `description`, `input_schema_json`, `output_schema_json`, `required_permission`, `risk_level`, `timeout_seconds`, `max_retries`, `is_enabled`, `updated_at`.
10. **`tool_execution_history`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `subtask_id (FK subtasks, nullable)`, `agent_code`, `tool_id (INDEX)`, `user_id (FK users, INDEX)`, `status`, `sanitized_input_json`, `output_summary_json`, `untrusted_output_flag (BOOL DEFAULT TRUE)`, `duration_ms`, `attempt`, `error_code`, `error_message`, `correlation_id (INDEX)`, `created_at (INDEX)`.
11. **`memory_records`** — `id (PK)`, `user_id (FK users, INDEX)`, `layer (SHORT_TERM|LONG_TERM|EPISODIC|SEMANTIC, INDEX)`, `namespace`, `content`, `content_hash (INDEX dedup)`, `source_type` (`user_explicit|workflow_outcome|document|agent_note`), `provenance_ref`, `trust_level` (`user_verified|system_observed|untrusted_external`), `relevance_score`, `sensitive_flag (BOOL)`, `qdrant_point_id`, `expires_at (INDEX nullable)`, `created_at`, `updated_at`.
12. **`approval_requests`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `subtask_id (FK subtasks, INDEX)`, `user_id (FK users, INDEX)`, `requesting_agent_code`, `action_type`, `affected_resource`, `reason`, `risk_level (LOW|MEDIUM|HIGH, INDEX)`, `evidence_json`, `proposed_payload_json`, `status (PENDING|APPROVED|REJECTED|MODIFIED|EXPIRED|CANCELLED, INDEX)`, `expires_at (INDEX)`, `created_at`, `resolved_at`.
13. **`approval_decisions`** — `id (PK)`, `approval_request_id (FK approval_requests, UNIQUE)`, `decided_by (FK users)`, `decision (APPROVED|REJECTED|MODIFIED)`, `modified_payload_json`, `comment`, `created_at`.
14. **`audit_events`** (append-only) — `id (PK)`, `user_id (nullable, INDEX)`, `actor_type (user|agent|service|system)`, `actor_id`, `event_type (INDEX)`, `resource_type`, `resource_id`, `action`, `outcome (success|denied|failure)`, `risk_level`, `details_json`, `correlation_id (INDEX)`, `trace_id`, `prev_hash`, `entry_hash` (tamper-evident hash chain), `created_at (INDEX)`.
15. **`notifications`** — `id (PK)`, `user_id (FK users, INDEX)`, `severity (info|warning|critical|success)`, `title`, `message`, `category`, `action_url`, `related_entity_id`, `is_read (INDEX)`, `created_at (INDEX)`.
16. **`system_configurations`** — `id (PK)`, `key (UNIQUE)`, `value_json`, `category`, `is_secret (BOOL)`, `description`, `updated_by (FK users)`, `updated_at`.

### Supporting Tables
- **`authorized_folder_scopes`** — `id (PK)`, `user_id (FK users, INDEX)`, `path`, `label`, `allow_read`, `allow_write`, `allow_move`, `allow_delete`, `created_at`, `revoked_at`.
- **`generated_artifacts`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `subtask_id`, `artifact_type (csv_analysis|xlsx|docx|pdf|email_draft|screenshot)`, `file_path`, `sha256_hash`, `size_bytes`, `validation_status`, `metadata_json`, `created_at`.

### Retention Policies
- `sessions`: purged 7 days after expiry/revocation.
- `SHORT_TERM` memory: TTL 24 hours post-workflow completion.
- `EPISODIC` memory: configurable 180 days (user-deletable at any time).
- `audit_events`: immutable 365 days minimum; hash-chained for tamper detection.
- `tool_execution_history`: 90 days operational retention (sensitive payloads redacted before write).

---

## 2. Vector Memory Architecture (Qdrant)

| Collection | Purpose | Payload Filters | Distance |
|---|---|---|---|
| `orchestra_long_term` | User preferences, recurring instructions, approved folders/workflows | `user_id`, `layer`, `trust_level`, `sensitive_flag` | Cosine |
| `orchestra_episodic` | Past task plans, outcomes, failures, user corrections | `user_id`, `outcome`, `agent_code`, `created_at` | Cosine |
| `orchestra_semantic` | Chunked document knowledge from authorized folders | `user_id`, `source_doc_id`, `folder_scope`, `trust_level` | Cosine |

**Mandatory Security Rule**: Every Qdrant query enforces `user_id == current_user.id` at the adapter layer (cannot be bypassed by prompts). Every retrieved item carries its `trust_level` (`untrusted_external` for documents/web content) and is wrapped inside clear XML/delimiter boundaries before entering any LLM prompt.

---

## 3. Redis Key Schema

| Pattern | Type | TTL | Purpose |
|---|---|---|---|
| `rl:{user_id}:{endpoint}` | Counter | 60s | API rate limiting |
| `wf:lock:{workflow_id}` | String (SET NX) | 30s | Distributed workflow execution lock |
| `wf:state:{workflow_id}` | Hash | 1h | Hot workflow status cache |
| `mem:stm:{session_id}` | List/JSON | 24h | Active conversation & recent tool outputs |
| `desktop:estop:{host_id}` | String (`1`/`0`) | None (persistent) | Fast emergency stop check before every action |
| `idem:{key}` | String | 24h | HTTP & event idempotency deduplication |


---

## 4. v1.1 Schema Additions

- **`app_permissions`** — `id (PK)`, `user_id (FK users, INDEX)`, `app_name`, `executable_path`, `window_class_pattern`, `allow_launch`, `allow_focus`, `allow_input`, `allow_capture`, `max_risk_auto`, `is_enabled`, `created_at`.
- **`resource_locks`** — `resource_key (PK)`, `owner_workflow_id (INDEX)`, `owner_subtask_id`, `owner_agent_code`, `acquired_at`, `expires_at (INDEX)`, `reason`.
- **`workflow_replay_events`** (append-only) — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `seq_no (UNIQUE per workflow)`, `event_type`, `actor`, `payload_json`, `checkpoint_ref`, `created_at`.
- **`a2a_messages`** — `id (PK)`, `workflow_id (FK workflow_executions, INDEX)`, `from_agent_code`, `to_agent_code`, `message_type`, `correlation_id`, `payload_json`, `trust_level`, `created_at`.
- **`desktop_actions`** — `id (PK)`, `workflow_id (nullable, INDEX)`, `subtask_id (nullable)`, `user_id (FK users, INDEX)`, `action_type`, `target_app`, `target_element`, `strategy (uia|app_api|cv_ocr|coordinate_fallback)`, `pre_state_json`, `post_state_json`, `verified (BOOL)`, `dialog_detected (BOOL)`, `recovery_action`, `screenshot_path`, `status`, `duration_ms`, `error_message`, `created_at`.
