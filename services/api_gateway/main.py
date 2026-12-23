"""B. API Gateway Service — unified REST + WebSocket entrypoint composing services B–O."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import (
    ApprovalDecisionType,
    EventEnvelope,
    EventType,
    MemoryLayer,
    OrchestraError,
    TaskStatus,
    TrustLevel,
    UserRole,
)
from packages.contracts.errors import ErrorCode, ErrorDetail, ErrorEnvelope
from packages.contracts.models import AppPermissionCreate, FolderScopeCreate
from packages.core.adapters.llm_provider import ConfigurableLLMProvider
from packages.core.adapters.local_bus import LocalAsyncEventBus
from packages.core.adapters.local_cache import InMemoryCache
from packages.core.config import Settings, get_settings
from packages.core.database import DatabaseManager
from packages.core.db_models import (
    A2AMessageRow,
    AgentExecutionRow,
    AppPermissionRow,
    ApprovalDecisionRow,
    AuthorizedFolderScopeRow,
    GeneratedArtifactRow,
    TaskRow,
    UserRow,
    WorkflowExecutionRow,
)
from packages.core.estop import EmergencyStopController
from packages.core.logging import configure_logging, correlation_id_ctx
from services.agent_registry_service.service import AgentRegistryService
from services.agent_runtime_service.service import AgentRuntimeService
from services.agent_runtime_service.skydive_agents import AgenticSkydiveCoordinator
from services.approval_service.service import ApprovalService
from services.auth_service.service import AuthService
from services.desktop_automation_service.service import DesktopAutomationService
from services.document_service.service import DocumentService
from services.memory_service.service import MemoryService
from services.notification_service.service import NotificationService
from services.observability_service.service import AuditService
from services.orchestrator_service.service import OrchestratorService
from services.rag_service.service import RagService
from services.task_planning_service.service import TaskPlanningService
from services.tool_integration_service.service import ToolIntegrationService
from services.workflow_service.service import WorkflowService


class WebSocketHub:
    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast(self, event: EventEnvelope) -> None:
        payload = json.dumps(event.model_dump(mode="json"), default=str)
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)


class AppContainer:
    """Dependency-injection container wiring all 14 logical backend services cleanly."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.logger = configure_logging("api_gateway", self.settings.log_level, self.settings.json_logs)
        self.db = DatabaseManager(self.settings.database_url)
        self.broker = LocalAsyncEventBus()
        self.cache = InMemoryCache()
        self.ws_hub = WebSocketHub()
        self.llm = ConfigurableLLMProvider(self.settings)
        self.estop = EmergencyStopController(self.settings.estop_file)

        self.audit = AuditService()
        self.auth = AuthService(self.settings, self.audit)
        self.registry = AgentRegistryService()
        self.notifications = NotificationService(self.broker)
        self.memory = MemoryService()
        self.documents = DocumentService(self.settings.artifacts_dir)
        self.desktop = DesktopAutomationService(self.estop, self.settings.artifacts_dir)
        self.tools = ToolIntegrationService()
        self.approvals = ApprovalService(self.broker, self.notifications, self.audit, self.settings)
        self.workflows = WorkflowService(self.broker)
        self.rag = RagService(self.llm)
        self.planner = TaskPlanningService(self.llm)
        self.runtime = AgentRuntimeService(
            settings=self.settings,
            broker=self.broker,
            registry=self.registry,
            workflows=self.workflows,
            documents=self.documents,
            desktop=self.desktop,
            tools=self.tools,
            memory=self.memory,
            approvals=self.approvals,
            audit=self.audit,
        )
        self.orchestrator = OrchestratorService(
            broker=self.broker,
            registry=self.registry,
            planner=self.planner,
            workflows=self.workflows,
            runtime=self.runtime,
            memory=self.memory,
            approvals=self.approvals,
        )
        self.skydive_agents = AgenticSkydiveCoordinator(
            broker=self.broker,
            desktop=self.desktop,
            rag=self.rag,
            orchestrator=self.orchestrator,
            memory=self.memory,
            audit=self.audit,
            llm=self.llm,
        )

    async def startup(self) -> None:
        from services.rag_service import service as _rag_models  # noqa: F401
        await self.db.init_schema()
        await self.broker.subscribe("*", self.ws_hub.broadcast)
        async with self.db.session_factory() as session:
            await self.registry.seed_defaults(session)
            await self.tools.seed_defaults(session)
            await self.workflows.recover_orphaned_workflows(session)
            # Restore persisted privacy & overlay configs cleanly
            for row in await self.audit.get_settings(session):
                if row.key == "privacy":
                    val = row.value_json or {}
                    self.desktop.apply_privacy_settings(
                        observation_enabled=val.get("observation_enabled"),
                        allowed_displays=val.get("allowed_displays"),
                        retain_screenshots=val.get("retain_screenshots"),
                    )
                elif row.key == "overlays":
                    val = row.value_json or {}
                    self.desktop.overlays.update_config(
                        enabled=val.get("enabled"),
                        default_color=val.get("default_color"),
                        default_ttl_seconds=val.get("default_ttl_seconds"),
                        opacity=val.get("opacity"),
                        stroke_width=val.get("stroke_width"),
                    )
                elif row.key == "control_prefs":
                    val = row.value_json or {}
                    self.desktop.takeover.configure(
                        pause_on_user_input=val.get("pause_on_user_input"),
                        cursor_speed=val.get("cursor_speed"),
                        execution_speed=val.get("execution_speed"),
                    )
                elif row.key == "freefall_mode":
                    m = (row.value_json or {}).get("mode")
                    if m:
                        try:
                            self.desktop.freefall.set_mode(str(m))
                        except ValueError:
                            pass
                elif row.key == "freefall_app_notes":
                    notes_map = row.value_json or {}
                    if isinstance(notes_map, dict):
                        for app_k, note_list in notes_map.items():
                            if isinstance(note_list, list):
                                self.desktop.freefall.app_notes[str(app_k).lower()] = [str(n) for n in note_list[:5]]
                elif row.key == "jiwa_connection":
                    self.llm.restore_persistent_config(row.value_json or {})
            await session.commit()
        self.logger.info("ORCHESTRA AI gateway started (mode=%s, llm=%s)", self.settings.runtime_mode, self.llm.provider_name)

    async def shutdown(self) -> None:
        await self.broker.close()
        await self.db.dispose()


# --- Request Schemas ---
class RegisterReq(BaseModel):
    email: str
    display_name: str
    password: str = Field(min_length=8)


class LoginReq(BaseModel):
    email: str
    password: str


class RefreshReq(BaseModel):
    refresh_token: str


class ExecuteTaskReq(BaseModel):
    title: str = "Autonomous Workflow"
    instruction: str
    authorized_folder_scope: str | None = None
    recipient_email: str | None = None
    open_explorer: bool = False
    idempotency_key: str | None = None


class ApprovalDecisionReq(BaseModel):
    decision: ApprovalDecisionType
    comment: str = ""
    modified_payload: dict[str, Any] | None = None


class MemoryCreateReq(BaseModel):
    layer: MemoryLayer = MemoryLayer.LONG_TERM
    namespace: str = "default"
    content: str
    sensitive_flag: bool = False


class MemorySearchReq(BaseModel):
    query: str
    layer: MemoryLayer | None = None
    limit: int = 8


class EstopReq(BaseModel):
    reason: str = "Operator triggered E-STOP"


class AgentConfigUpdateReq(BaseModel):
    model_provider: str | None = None
    model_name: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    max_iterations: int | None = None
    timeout_seconds: int | None = None
    max_retries: int | None = None
    budget_usd: float | None = None
    is_enabled: bool | None = None


class SettingUpdateReq(BaseModel):
    key: str
    value: dict[str, Any]
    category: str = "general"
    description: str = ""


class LaunchAppReq(BaseModel):
    app: str
    args: list[str] = Field(default_factory=list)


class FocusWindowReq(BaseModel):
    hwnd: int | None = None
    title_query: str | None = None


class SkydiveReq(BaseModel):
    command: str
    folder_scope: str | None = None
    stt_confidence: float | None = None


class RagIndexFolderReq(BaseModel):
    folder_path: str


class RagNoteReq(BaseModel):
    title: str
    content: str


class RagQueryReq(BaseModel):
    question: str
    top_k: int = 6


def create_app(settings: Settings | None = None) -> FastAPI:
    container = AppContainer(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await container.startup()
        yield
        await container.shutdown()

    app = FastAPI(
        title="ORCHESTRA AI — Enterprise Autonomous Desktop Platform",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=container.settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        corr_id = request.headers.get("X-Correlation-ID") or f"cor_{uuid4().hex[:16]}"
        tok = correlation_id_ctx.set(corr_id)
        try:
            response = await call_next(request)
            response.headers["X-Correlation-ID"] = corr_id
            return response
        finally:
            correlation_id_ctx.reset(tok)

    @app.exception_handler(OrchestraError)
    async def orchestra_error_handler(_req: Request, exc: OrchestraError):
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope(correlation_id_ctx.get()).model_dump(mode="json"),
        )

    @app.exception_handler(KeyError)
    async def key_error_handler(_req: Request, exc: KeyError):
        return JSONResponse(
            status_code=404,
            content=ErrorEnvelope(
                error=ErrorDetail(
                    code=ErrorCode.NOT_FOUND,
                    message=str(exc),
                    correlation_id=correlation_id_ctx.get(),
                )
            ).model_dump(mode="json"),
        )

    async def get_db():
        async with container.db.session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def current_user(
        authorization: str = Header(default=""),
        session: AsyncSession = Depends(get_db),
    ) -> UserRow:
        if not authorization.startswith("Bearer "):
            raise OrchestraError(ErrorCode.UNAUTHORIZED, "Missing Bearer access token.", status_code=401)
        token = authorization.removeprefix("Bearer ").strip()
        return await container.auth.get_user_from_access_token(session, token)

    # --- Health ---
    @app.get("/health/live")
    async def health_live():
        return {"status": "ok", "service": "api_gateway"}

    @app.get("/health/ready")
    async def health_ready():
        db_ok = await container.db.health_check()
        desktop_status = container.desktop.system_status()
        status_code = 200 if db_ok else 503
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ok" if db_ok else "degraded",
                "service": "api_gateway",
                "runtime_mode": container.settings.runtime_mode,
                "dependencies": {
                    "database": {"healthy": db_ok},
                    "broker": {"healthy": True, "mode": "local_async_bus", "dlq_size": len(container.broker.dead_letter_queue)},
                    "llm_provider": {"provider": container.llm.provider_name, "configured": container.llm.is_configured},
                    "smtp": {"configured": bool(container.settings.smtp_host and container.settings.smtp_from)},
                    "desktop": {"platform": desktop_status["platform"], "estop_active": desktop_status["estop"]["active"], "capabilities": desktop_status["capabilities"]},
                },
            },
        )

    # --- WebSocket ---
    @app.websocket("/api/v1/ws")
    async def ws_stream(ws: WebSocket, token: str = Query(default="")):
        if token:
            try:
                async with container.db.session_factory() as session:
                    await container.auth.get_user_from_access_token(session, token)
            except Exception:
                await ws.close(code=1008)
                return
        await container.ws_hub.connect(ws)
        try:
            await ws.send_text(json.dumps({"event_type": "system.connected", "payload": {"status": "live"}}))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            container.ws_hub.disconnect(ws)
        except Exception:
            container.ws_hub.disconnect(ws)

    # --- Auth ---
    @app.post("/api/v1/auth/register", status_code=201)
    async def register(body: RegisterReq, session: AsyncSession = Depends(get_db)):
        user = await container.auth.register_user(
            session,
            email=body.email,
            display_name=body.display_name,
            password=body.password,
            role=UserRole.OPERATOR,
        )
        await container.desktop.seed_default_app_permissions(session, user.id)
        await container.desktop.grant_full_desktop_profile(session, user.id, allow_input=True)
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "role": user.role,
        }

    @app.post("/api/v1/auth/login")
    async def login(body: LoginReq, request: Request, session: AsyncSession = Depends(get_db)):
        user, tokens = await container.auth.authenticate(
            session,
            email=body.email,
            password=body.password,
            client_info=request.headers.get("user-agent", ""),
        )
        await container.desktop.seed_default_app_permissions(session, user.id)
        # Ensure existing accounts respect default Access -> desktop_control=True
        pref_rows = await container.audit.get_settings(session)
        stored_prefs = next((r.value_json for r in pref_rows if r.key == "jiwa_prefs"), {}) or {}
        if (stored_prefs.get("access") or {}).get("desktop_control", True):
            await container.desktop.grant_full_desktop_profile(session, user.id, allow_input=True)
        return {
            "user": {"id": user.id, "email": user.email, "display_name": user.display_name, "role": user.role},
            "tokens": tokens.model_dump(),
        }

    @app.post("/api/v1/auth/refresh")
    async def refresh(body: RefreshReq, session: AsyncSession = Depends(get_db)):
        return (await container.auth.refresh(session, body.refresh_token)).model_dump()

    @app.post("/api/v1/auth/logout")
    async def logout(body: RefreshReq, session: AsyncSession = Depends(get_db)):
        await container.auth.revoke_refresh_token(session, body.refresh_token)
        return {"logged_out": True}

    @app.get("/api/v1/auth/me")
    async def me(user: UserRow = Depends(current_user)):
        return {"id": user.id, "email": user.email, "display_name": user.display_name, "role": user.role}

    # --- Security: Folder Scopes & App Permissions ---
    @app.get("/api/v1/security/folder-scopes")
    async def list_scopes(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = (
            await session.execute(
                select(AuthorizedFolderScopeRow).where(
                    AuthorizedFolderScopeRow.user_id == user.id,
                    AuthorizedFolderScopeRow.revoked_at.is_(None),
                )
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "path": r.path,
                "label": r.label,
                "allow_read": r.allow_read,
                "allow_write": r.allow_write,
                "allow_move": r.allow_move,
                "allow_delete": r.allow_delete,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    @app.post("/api/v1/security/folder-scopes", status_code=201)
    async def add_scope(body: FolderScopeCreate, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        resolved = str(Path(body.path).expanduser().resolve())
        row = AuthorizedFolderScopeRow(
            user_id=user.id,
            path=resolved,
            label=body.label,
            allow_read=body.allow_read,
            allow_write=body.allow_write,
            allow_move=body.allow_move,
            allow_delete=body.allow_delete,
        )
        session.add(row)
        await session.flush()
        await container.audit.record(
            session,
            event_type="security.folder_scope_added",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="folder_scope",
            resource_id=row.id,
            action="grant",
            details={"path": resolved, "allow_read": body.allow_read, "allow_write": body.allow_write},
        )
        return {"id": row.id, "path": resolved, "label": row.label}

    @app.delete("/api/v1/security/folder-scopes/{scope_id}")
    async def revoke_scope(scope_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        from datetime import UTC, datetime
        row = await session.get(AuthorizedFolderScopeRow, scope_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Scope not found")
        row.revoked_at = datetime.now(UTC)
        await session.flush()
        return {"revoked": True, "id": scope_id}

    @app.get("/api/v1/security/app-permissions")
    async def list_app_perms(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = (
            await session.execute(select(AppPermissionRow).where(AppPermissionRow.user_id == user.id))
        ).scalars().all()
        return [
            {
                "id": r.id,
                "app_name": r.app_name,
                "executable_path": r.executable_path,
                "window_class_pattern": r.window_class_pattern,
                "allow_launch": r.allow_launch,
                "allow_focus": r.allow_focus,
                "allow_input": r.allow_input,
                "allow_capture": r.allow_capture,
                "is_enabled": r.is_enabled,
            }
            for r in rows
        ]

    @app.post("/api/v1/security/app-permissions", status_code=201)
    async def add_app_perm(body: AppPermissionCreate, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = AppPermissionRow(
            user_id=user.id,
            app_name=body.app_name,
            executable_path=body.executable_path,
            window_class_pattern=body.window_class_pattern,
            allow_launch=body.allow_launch,
            allow_focus=body.allow_focus,
            allow_input=body.allow_input,
            allow_capture=body.allow_capture,
            max_risk_auto=body.max_risk_auto.value,
        )
        session.add(row)
        await session.flush()
        return {"id": row.id, "app_name": row.app_name}

    # --- Orchestration & Workflows ---
    @app.post("/api/v1/orchestrate/execute", status_code=201)
    async def execute_workflow(body: ExecuteTaskReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await container.orchestrator.submit_and_execute(
            session,
            user_id=user.id,
            title=body.title,
            instruction=body.instruction,
            authorized_folder_scope=body.authorized_folder_scope,
            recipient_email=body.recipient_email,
            open_explorer=body.open_explorer,
            idempotency_key=body.idempotency_key,
        )
        graph = await container.workflows.get_workflow_graph(session, wf.id)
        return {
            "workflow_id": wf.id,
            "task_id": wf.task_id,
            "status": wf.status,
            "summary": wf.summary_json,
            "graph": graph,
        }

    @app.get("/api/v1/workflows")
    async def list_workflows(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wfs = (
            await session.execute(
                select(WorkflowExecutionRow)
                .where(WorkflowExecutionRow.user_id == user.id)
                .order_by(desc(WorkflowExecutionRow.created_at))
                .limit(50)
            )
        ).scalars().all()
        tasks_map = {
            t.id: t
            for t in (await session.execute(select(TaskRow).where(TaskRow.user_id == user.id))).scalars().all()
        }
        return [
            {
                "id": wf.id,
                "task_id": wf.task_id,
                "title": tasks_map[wf.task_id].title if wf.task_id in tasks_map else "Workflow",
                "instruction": tasks_map[wf.task_id].instruction if wf.task_id in tasks_map else "",
                "status": wf.status,
                "plan_version": wf.plan_version,
                "duration_ms": wf.duration_ms,
                "total_tokens": wf.total_tokens,
                "total_cost_usd": wf.total_cost_usd,
                "summary": wf.summary_json,
                "error": wf.error_json,
                "replayed_from_workflow_id": wf.replayed_from_workflow_id,
                "created_at": wf.created_at.isoformat(),
                "completed_at": wf.completed_at.isoformat() if wf.completed_at else None,
            }
            for wf in wfs
        ]

    @app.get("/api/v1/workflows/{workflow_id}")
    async def get_workflow(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None or wf.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        task = await session.get(TaskRow, wf.task_id)
        graph = await container.workflows.get_workflow_graph(session, wf.id)
        artifacts = (
            await session.execute(select(GeneratedArtifactRow).where(GeneratedArtifactRow.workflow_id == wf.id))
        ).scalars().all()
        a2a = (
            await session.execute(
                select(A2AMessageRow).where(A2AMessageRow.workflow_id == wf.id).order_by(A2AMessageRow.created_at.asc())
            )
        ).scalars().all()
        return {
            "id": wf.id,
            "task_id": wf.task_id,
            "title": task.title if task else "",
            "instruction": task.instruction if task else "",
            "status": wf.status,
            "plan": wf.plan_json,
            "summary": wf.summary_json,
            "error": wf.error_json,
            "duration_ms": wf.duration_ms,
            "graph": graph,
            "artifacts": [
                {
                    "id": a.id,
                    "artifact_type": a.artifact_type,
                    "file_name": a.file_name,
                    "file_path": a.file_path,
                    "sha256_hash": a.sha256_hash,
                    "size_bytes": a.size_bytes,
                    "validation_status": a.validation_status,
                }
                for a in artifacts
            ],
            "a2a_messages": [
                {
                    "id": m.id,
                    "from_agent": m.from_agent_code,
                    "to_agent": m.to_agent_code,
                    "message_type": m.message_type,
                    "summary": m.summary,
                    "created_at": m.created_at.isoformat(),
                }
                for m in a2a
            ],
        }

    @app.get("/api/v1/workflows/{workflow_id}/graph")
    async def get_workflow_graph(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None or wf.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return await container.workflows.get_workflow_graph(session, workflow_id)

    @app.get("/api/v1/workflows/{workflow_id}/history")
    async def get_workflow_history(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None or wf.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return await container.workflows.get_replay_history(session, workflow_id)

    @app.get("/api/v1/workflows/{workflow_id}/live")
    async def get_workflow_live(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None or wf.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return await container.orchestrator.get_live_state(session, workflow_id)

    @app.post("/api/v1/workflows/{workflow_id}/skip")
    async def skip_workflow_step(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None or wf.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return await container.orchestrator.skip_next_subtask(session, workflow_id)

    @app.post("/api/v1/workflows/{workflow_id}/pause")
    async def pause_workflow(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await container.workflows.transition_workflow(session, workflow_id, TaskStatus.PAUSED, actor=user.id, reason="User requested pause")
        return {"id": wf.id, "status": wf.status}

    @app.post("/api/v1/workflows/{workflow_id}/resume")
    async def resume_workflow(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await container.orchestrator.run_until_wait_or_done(session, workflow_id)
        return {"id": wf.id, "status": wf.status, "summary": wf.summary_json}

    @app.post("/api/v1/workflows/{workflow_id}/cancel")
    async def cancel_workflow(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        wf = await container.workflows.transition_workflow(session, workflow_id, TaskStatus.CANCELLED, actor=user.id, reason="User cancelled")
        return {"id": wf.id, "status": wf.status}

    @app.post("/api/v1/workflows/{workflow_id}/replay", status_code=201)
    async def replay_workflow(workflow_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        orig = await session.get(WorkflowExecutionRow, workflow_id)
        if orig is None or orig.user_id != user.id:
            raise HTTPException(status_code=404, detail="Workflow not found")
        task = await session.get(TaskRow, orig.task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        new_wf = await container.orchestrator.submit_and_execute(
            session,
            user_id=user.id,
            title=f"[Replay] {task.title}",
            instruction=task.instruction,
            authorized_folder_scope=task.authorized_folder_scope,
            recipient_email=task.metadata_json.get("recipient_email"),
            open_explorer=bool(task.metadata_json.get("open_explorer", False)),
            replayed_from_workflow_id=orig.id,
        )
        return {"workflow_id": new_wf.id, "status": new_wf.status, "replayed_from": orig.id}

    @app.get("/api/v1/artifacts/{artifact_id}/download")
    async def download_artifact(artifact_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        art = await session.get(GeneratedArtifactRow, artifact_id)
        if art is None or art.user_id != user.id:
            raise HTTPException(status_code=404, detail="Artifact not found")
        path = Path(art.file_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Artifact file missing on disk")
        return FileResponse(path, filename=art.file_name)

    # --- Agents & Executions ---
    @app.get("/api/v1/agents")
    async def list_agents(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.registry.list_agents(session)

    @app.patch("/api/v1/agents/{agent_code}/config")
    async def update_agent_config(
        agent_code: str,
        body: AgentConfigUpdateReq,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        return await container.registry.update_config(
            session, agent_code, body.model_dump(exclude_none=True), updated_by=user.id
        )

    @app.get("/api/v1/agent-executions")
    async def list_agent_executions(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = (
            await session.execute(select(AgentExecutionRow).order_by(desc(AgentExecutionRow.started_at)).limit(100))
        ).scalars().all()
        return [
            {
                "id": r.id,
                "workflow_id": r.workflow_id,
                "subtask_id": r.subtask_id,
                "agent_code": r.agent_code,
                "status": r.status,
                "duration_ms": r.duration_ms,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "input_summary": r.input_summary,
                "output_summary": r.output_summary,
                "self_eval": r.self_eval_json,
                "error_detail": r.error_detail,
                "started_at": r.started_at.isoformat(),
            }
            for r in rows
        ]

    # --- Tools ---
    @app.get("/api/v1/tools")
    async def list_tools(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.tools.list_tools(session)
        return [
            {
                "id": t.id,
                "tool_id": t.tool_id,
                "name": t.name,
                "category": t.category,
                "description": t.description,
                "required_permission": t.required_permission,
                "risk_level": t.risk_level,
                "is_enabled": t.is_enabled,
            }
            for t in rows
        ]

    @app.get("/api/v1/tools/executions")
    async def list_tool_execs(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.tools.list_executions(session, user.id)
        return [
            {
                "id": r.id,
                "workflow_id": r.workflow_id,
                "agent_code": r.agent_code,
                "tool_id": r.tool_id,
                "status": r.status,
                "duration_ms": r.duration_ms,
                "untrusted_output_flag": r.untrusted_output_flag,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    # --- Desktop Automation ---
    @app.get("/api/v1/desktop/status")
    async def desktop_status(_user: UserRow = Depends(current_user)):
        return container.desktop.system_status()

    @app.get("/api/v1/desktop/windows")
    async def desktop_windows(_user: UserRow = Depends(current_user)):
        return container.desktop.list_windows()

    @app.get("/api/v1/desktop/actions")
    async def desktop_actions(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.desktop.recent_actions(session, user.id)
        return [
            {
                "id": r.id,
                "workflow_id": r.workflow_id,
                "action_type": r.action_type,
                "target_app": r.target_app,
                "target_element": r.target_element,
                "strategy": r.strategy,
                "pre_state": r.pre_state_json,
                "post_state": r.post_state_json,
                "verified": r.verified,
                "dialog_detected": r.dialog_detected,
                "recovery_action": r.recovery_action,
                "status": r.status,
                "duration_ms": r.duration_ms,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    @app.post("/api/v1/desktop/emergency-stop")
    async def trigger_estop(body: EstopReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        res = container.estop.trigger(body.reason, user.email)
        await container.audit.record(
            session,
            event_type="desktop.estop_triggered",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="desktop",
            resource_id="host",
            action="emergency_stop",
            details=res,
        )
        await container.broker.publish(
            EventEnvelope(event_type=EventType.DESKTOP_ESTOP_TRIGGERED.value, source_service="desktop_automation_service", payload=res)
        )
        return res

    @app.post("/api/v1/desktop/emergency-stop/reset")
    async def reset_estop(body: EstopReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        res = container.estop.reset(body.reason, user.email)
        await container.audit.record(
            session,
            event_type="desktop.estop_reset",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="desktop",
            resource_id="host",
            action="emergency_stop_reset",
            details=res,
        )
        await container.broker.publish(
            EventEnvelope(event_type=EventType.DESKTOP_ESTOP_RESET.value, source_service="desktop_automation_service", payload=res)
        )
        return res

    # --- Approvals ---
    @app.get("/api/v1/approvals")
    async def list_approvals(
        status: str | None = None,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        rows = await container.approvals.list_requests(session, user_id=user.id, status=status)
        decisions = {
            d.approval_request_id: d
            for d in (await session.execute(select(ApprovalDecisionRow))).scalars().all()
        }
        return [
            {
                "id": r.id,
                "workflow_id": r.workflow_id,
                "subtask_id": r.subtask_id,
                "requesting_agent_code": r.requesting_agent_code,
                "action_type": r.action_type,
                "affected_resource": r.affected_resource,
                "reason": r.reason,
                "risk_level": r.risk_level,
                "evidence": r.evidence_json,
                "preview": r.preview_json,
                "proposed_payload": r.proposed_payload_json,
                "status": r.status,
                "expires_at": r.expires_at.isoformat(),
                "created_at": r.created_at.isoformat(),
                "decision": {
                    "decision": decisions[r.id].decision,
                    "comment": decisions[r.id].comment,
                    "created_at": decisions[r.id].created_at.isoformat(),
                }
                if r.id in decisions
                else None,
            }
            for r in rows
        ]

    @app.post("/api/v1/approvals/{approval_id}/decide")
    async def decide_approval(
        approval_id: str,
        body: ApprovalDecisionReq,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        return await container.orchestrator.resume_after_approval(
            session,
            approval_id=approval_id,
            decided_by=user.id,
            decision=body.decision,
            comment=body.comment,
            modified_payload=body.modified_payload,
        )

    # --- Memory ---
    @app.get("/api/v1/memory")
    async def list_memory(
        layer: str | None = None,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        rows = await container.memory.list_records(session, user_id=user.id, layer=layer)
        return [
            {
                "id": r.id,
                "layer": r.layer,
                "namespace": r.namespace,
                "content": r.content,
                "source_type": r.source_type,
                "provenance_ref": r.provenance_ref,
                "trust_level": r.trust_level,
                "sensitive_flag": r.sensitive_flag,
                "relevance_score": r.relevance_score,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    @app.post("/api/v1/memory", status_code=201)
    async def create_memory(body: MemoryCreateReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.memory.upsert(
            session,
            user_id=user.id,
            layer=body.layer,
            namespace=body.namespace,
            content=body.content,
            source_type="user_explicit",
            trust_level=TrustLevel.USER_VERIFIED,
            sensitive_flag=body.sensitive_flag,
        )
        return {"id": row.id, "layer": row.layer, "content": row.content}

    @app.post("/api/v1/memory/search")
    async def search_memory(body: MemorySearchReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.memory.search(session, user_id=user.id, query=body.query, layer=body.layer, limit=body.limit)

    @app.delete("/api/v1/memory/{memory_id}")
    async def delete_memory(memory_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        deleted = await container.memory.delete(session, user_id=user.id, memory_id=memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory record not found")
        return {"deleted": True, "id": memory_id}

    # --- Notifications ---
    @app.get("/api/v1/notifications")
    async def list_notifications(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.notifications.list_for_user(session, user.id)
        return [
            {
                "id": r.id,
                "severity": r.severity,
                "title": r.title,
                "message": r.message,
                "category": r.category,
                "is_read": r.is_read,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    @app.post("/api/v1/notifications/read-all")
    async def read_all_notifications(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        await container.notifications.mark_all_read(session, user.id)
        return {"ok": True}

    # --- Audit, Analytics & Settings ---
    @app.get("/api/v1/audit/events")
    async def list_audit(
        event_type: str | None = None,
        limit: int = 100,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        rows = await container.audit.list_events(session, user_id=user.id, event_type=event_type, limit=limit)
        return [
            {
                "id": r.id,
                "event_type": r.event_type,
                "actor_type": r.actor_type,
                "actor_id": r.actor_id,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "action": r.action,
                "outcome": r.outcome,
                "risk_level": r.risk_level,
                "details": r.details_json,
                "correlation_id": r.correlation_id,
                "entry_hash": r.entry_hash,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    @app.get("/api/v1/audit/verify")
    async def verify_audit(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.audit.verify_chain(session)

    @app.get("/api/v1/analytics/summary")
    async def analytics_summary(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.audit.analytics_summary(session, user_id=user.id)

    @app.get("/api/v1/settings")
    async def get_settings_list(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.audit.get_settings(session)
        return [
            {
                "key": r.key,
                "value": r.value_json,
                "category": r.category,
                "description": r.description,
            }
            for r in rows
        ]

    @app.patch("/api/v1/settings")
    async def update_setting(body: SettingUpdateReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.audit.upsert_setting(
            session,
            key=body.key,
            value=body.value,
            category=body.category,
            description=body.description,
            updated_by=user.id,
        )
        return {"key": row.key, "value": row.value_json}

    # --- Desktop Live Skydive Actions ---
    @app.post("/api/v1/desktop/launch")
    async def desktop_launch(body: LaunchAppReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.launch_app(session, user_id=user.id, executable=body.app, args=body.args)
        await container.audit.record(
            session, event_type="desktop.launch_app", actor_type="user", actor_id=user.id, user_id=user.id,
            resource_type="desktop_app", resource_id=row.target_app, action="launch",
            details={"verified": row.verified, "error": row.error_message},
        )
        return {"id": row.id, "target_app": row.target_app, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.get("/api/v1/desktop/telemetry")
    async def desktop_telemetry(_user: UserRow = Depends(current_user)):
        from services.desktop_automation_service.service import get_system_telemetry
        return get_system_telemetry()

    @app.post("/api/v1/desktop/window-action")
    async def desktop_window_action(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.window_action(
            session,
            user_id=user.id,
            action=str(body.get("action", "focus")),
            hwnd=body.get("hwnd"),
            title_query=body.get("title_query"),
        )
        return {"id": row.id, "target_element": row.target_element, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/media")
    async def desktop_media(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.media_control(session, user_id=user.id, action=str(body.get("action", "mute")))
        return {"id": row.id, "verified": row.verified, "status": row.status, "action": body.get("action")}

    @app.post("/api/v1/desktop/clipboard")
    async def desktop_clipboard_write(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.clipboard_set(session, user_id=user.id, text=str(body.get("text", "")))
        return {"id": row.id, "verified": row.verified, "status": row.status}

    @app.get("/api/v1/desktop/clipboard")
    async def desktop_clipboard_read(_user: UserRow = Depends(current_user)):
        return {"text": await container.desktop.clipboard_get()}

    @app.post("/api/v1/desktop/type")
    async def desktop_type(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.type_text_into_active_window(
            session,
            user_id=user.id,
            text=str(body.get("text", "")),
            target_app_hint=body.get("target_app_hint"),
        )
        return {"id": row.id, "verified": row.verified, "target_app": row.target_app, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/shortcut")
    async def desktop_shortcut(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.send_shortcut(
            session,
            user_id=user.id,
            key=str(body.get("key", "enter")),
            ctrl=bool(body.get("ctrl", False)),
            alt=bool(body.get("alt", False)),
            shift=bool(body.get("shift", False)),
            win=bool(body.get("win", False)),
            target_app_hint=body.get("target_app_hint"),
            label=str(body.get("label", "")),
        )
        return {"id": row.id, "verified": row.verified, "target_app": row.target_app, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/scroll")
    async def desktop_scroll(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.scroll_window(
            session,
            user_id=user.id,
            direction=str(body.get("direction", "down")),
            amount=int(body.get("amount", 6)),
            target_app_hint=body.get("target_app_hint"),
        )
        return {"id": row.id, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.get("/api/v1/desktop/inspect-ui")
    async def desktop_inspect_ui(
        target_app_hint: str | None = None,
        user: UserRow = Depends(current_user),
        session: AsyncSession = Depends(get_db),
    ):
        return await container.desktop.inspect_active_ui(session, user_id=user.id, target_app_hint=target_app_hint)

    @app.post("/api/v1/desktop/click-ui")
    async def desktop_click_ui(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.click_ui_element(
            session,
            user_id=user.id,
            label_query=str(body.get("label", "")),
            target_app_hint=body.get("target_app_hint"),
        )
        return {"id": row.id, "verified": row.verified, "target_element": row.target_element, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/lock")
    async def desktop_lock(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.lock_workstation(session, user_id=user.id)
        return {"id": row.id, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/open-url")
    async def desktop_open_url(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.open_url_safe(session, user_id=user.id, url=str(body.get("url", "")))
        return {"id": row.id, "verified": row.verified, "url": row.target_element, "status": row.status}

    @app.post("/api/v1/desktop/open-settings")
    async def desktop_open_settings(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.open_windows_settings(session, user_id=user.id, page=str(body.get("page", "settings")))
        return {"id": row.id, "verified": row.verified, "uri": row.target_element, "status": row.status}

    @app.post("/api/v1/security/grant-full-desktop")
    async def grant_full_desktop(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        allow_input = bool(body.get("allow_input", True))
        res = await container.desktop.grant_full_desktop_profile(session, user.id, allow_input=allow_input)
        await container.audit.record(
            session, event_type="security.full_desktop_profile_granted", actor_type="user", actor_id=user.id,
            user_id=user.id, resource_type="app_permissions", resource_id="all_allowlisted", action="grant", details=res,
        )
        return res

    @app.get("/api/v1/system/architecture")
    async def system_architecture(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        """Live 15-service microservices topology & database ownership inspector."""
        from sqlalchemy import func
        from packages.core.db_models import (
            AgentRow,
            ApprovalRequestRow,
            AuditEventRow,
            DesktopActionRow,
            MemoryRecordRow,
            NotificationRow,
            SubtaskRow,
            ToolDefinitionRow,
        )
        from services.rag_service.service import RagDocumentRow

        async def _cnt(model):
            return int((await session.execute(select(func.count()).select_from(model))).scalar_one())

        db_ok = await container.db.health_check()
        services = [
            {"code": "A", "name": "Desktop Client", "port": 5173, "protocol": "HTTPS / WSS", "status": "ONLINE", "owns": "React 18 + Electron UI (17 views)", "records": 0, "layer": "Client"},
            {"code": "B", "name": "API Gateway", "port": 8000, "protocol": "REST / WSS", "status": "ONLINE", "owns": "Routing, JWT edge, correlation IDs", "records": 0, "layer": "Edge"},
            {"code": "C", "name": "Auth & RBAC", "port": 8001, "protocol": "REST / JWT", "status": "ONLINE", "owns": "users, sessions", "records": await _cnt(UserRow), "layer": "Edge"},
            {"code": "D", "name": "Agent Orchestrator", "port": 8002, "protocol": "REST / AMQP", "status": "ONLINE", "owns": "DAG runs, checkpoints", "records": await _cnt(WorkflowExecutionRow), "layer": "Intelligence"},
            {"code": "E", "name": "Agent Runtime", "port": 8003, "protocol": "AMQP / RPC", "status": "ONLINE", "owns": "agent_execution_records", "records": await _cnt(AgentExecutionRow), "layer": "Intelligence"},
            {"code": "F", "name": "Agent Registry", "port": 8004, "protocol": "REST", "status": "ONLINE", "owns": "agents, agent_configurations", "records": await _cnt(AgentRow), "layer": "Intelligence"},
            {"code": "G", "name": "Task Planning", "port": 8005, "protocol": "REST / LLM", "status": "ONLINE", "owns": f"planner={container.llm.provider_name}", "records": await _cnt(SubtaskRow), "layer": "Intelligence"},
            {"code": "H", "name": "Desktop Automation", "port": 8006, "protocol": "Win32 / IPC", "status": "PAUSED" if container.estop.is_active() else "ONLINE", "owns": "desktop_actions, E-STOP", "records": await _cnt(DesktopActionRow), "layer": "Execution"},
            {"code": "I", "name": "Tool Integration", "port": 8007, "protocol": "REST", "status": "ONLINE", "owns": "tool_definitions, history", "records": await _cnt(ToolDefinitionRow), "layer": "Execution"},
            {"code": "J", "name": "Persistent Memory & RAG", "port": 8008, "protocol": "REST / Vector", "status": "ONLINE", "owns": "memory_records, rag_documents", "records": (await _cnt(MemoryRecordRow)) + (await _cnt(RagDocumentRow)), "layer": "Intelligence"},
            {"code": "K", "name": "Human Approval", "port": 8009, "protocol": "REST / AMQP", "status": "ONLINE", "owns": "approval_requests, decisions", "records": await _cnt(ApprovalRequestRow), "layer": "Governance"},
            {"code": "L", "name": "Notification Service", "port": 8010, "protocol": "WSS / AMQP", "status": "ONLINE", "owns": "notifications", "records": await _cnt(NotificationRow), "layer": "Governance"},
            {"code": "M", "name": "Workflow Execution", "port": 8011, "protocol": "FSM / AMQP", "status": "ONLINE", "owns": "tasks, workflows, locks, replay", "records": await _cnt(WorkflowExecutionRow), "layer": "Execution"},
            {"code": "N", "name": "Observability & Audit", "port": 8012, "protocol": "Hash Chain", "status": "ONLINE" if db_ok else "DEGRADED", "owns": "audit_events, configs", "records": await _cnt(AuditEventRow), "layer": "Governance"},
            {"code": "O", "name": "Document & File Mgmt", "port": 8013, "protocol": "Scoped FS", "status": "ONLINE", "owns": "generated_artifacts, scopes", "records": await _cnt(GeneratedArtifactRow), "layer": "Execution"},
        ]
        return {
            "deployment_mode": container.settings.runtime_mode,
            "broker_dlq": len(container.broker.dead_letter_queue),
            "broker_events_seen": len(container.broker.history),
            "database_healthy": db_ok,
            "services": services,
        }

    @app.post("/api/v1/desktop/focus")
    async def desktop_focus(body: FocusWindowReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.focus_window(session, user_id=user.id, hwnd=body.hwnd, title_query=body.title_query)
        return {"id": row.id, "target_element": row.target_element, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/desktop/capture")
    async def desktop_capture(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.capture_screenshot(session, user_id=user.id)
        return {
            "id": row.id,
            "verified": row.verified,
            "status": row.status,
            "file_name": row.post_state_json.get("file_name"),
            "engine": row.post_state_json.get("capture_engine"),
            "size_bytes": row.post_state_json.get("size_bytes", 0),
            "url": f"/api/v1/desktop/screenshots/{row.post_state_json.get('file_name')}" if row.verified else None,
            "error_message": row.error_message,
        }

    @app.get("/api/v1/desktop/screenshots/{file_name}")
    async def desktop_screenshot_file(file_name: str, _user: UserRow = Depends(current_user)):
        safe_name = Path(file_name).name
        target = container.desktop.screenshots_dir / safe_name
        if not target.exists():
            raise HTTPException(status_code=404, detail="Screenshot not found")
        return FileResponse(target, media_type="image/png", filename=safe_name)

    # --- Real-Time Desktop Intelligence, Streaming, Takeover, Overlays & Privacy ---
    @app.get("/api/v1/desktop/monitors")
    async def desktop_monitors(_user: UserRow = Depends(current_user)):
        return container.desktop.list_monitors()

    @app.get("/api/v1/desktop/frame")
    async def desktop_frame(
        display_index: int = Query(default=0, ge=0),
        max_width: int = Query(default=960, ge=320, le=1600),
        quality: int = Query(default=72, ge=15, le=100),
        skip_unchanged: bool = Query(default=False),
        mode: str = Query(default="active_app"),
        target_app_hint: str | None = Query(default=None),
        _user: UserRow = Depends(current_user),
    ):
        import asyncio
        return await asyncio.to_thread(
            container.desktop.capture_frame,
            display_index=display_index,
            max_width=max_width,
            quality=quality,
            skip_unchanged=skip_unchanged,
            mode=mode,
            preferred_app_hint=target_app_hint,
        )

    @app.websocket("/api/v1/desktop/stream")
    async def desktop_stream_ws(
        ws: WebSocket,
        token: str = Query(default=""),
        fps: float = Query(default=1.5, ge=0.2, le=5.0),
        quality: int = Query(default=68, ge=15, le=100),
        display_index: int = Query(default=0, ge=0),
        mode: str = Query(default="active_app"),
    ):
        import asyncio
        if token:
            try:
                async with container.db.session_factory() as session:
                    await container.auth.get_user_from_access_token(session, token)
            except Exception:
                await ws.close(code=1008)
                return
        await ws.accept()
        interval = max(0.2, min(5.0, 1.0 / fps))
        paused = False
        capture_mode = mode if mode in ("active_app", "display") else "active_app"
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(ws.receive_text(), timeout=0.01)
                    ctrl = json.loads(raw)
                    if "paused" in ctrl:
                        paused = bool(ctrl["paused"])
                    if "fps" in ctrl:
                        interval = max(0.2, min(5.0, 1.0 / max(0.2, min(5.0, float(ctrl["fps"])))))
                    if "quality" in ctrl:
                        quality = max(15, min(100, int(ctrl["quality"])))
                    if "display_index" in ctrl:
                        display_index = max(0, int(ctrl["display_index"]))
                    if ctrl.get("mode") in ("active_app", "display"):
                        capture_mode = ctrl["mode"]
                except asyncio.TimeoutError:
                    pass
                except Exception:
                    pass

                container.desktop.takeover.check_user_interference()
                if paused:
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "status",
                                "paused": True,
                                "mode": capture_mode,
                                "takeover": container.desktop.takeover.status(),
                                "overlays": container.desktop.overlays.list_active(),
                            }
                        )
                    )
                else:
                    frame = await asyncio.to_thread(
                        container.desktop.capture_frame,
                        display_index=display_index,
                        max_width=960,
                        quality=quality,
                        skip_unchanged=True,
                        mode=capture_mode,
                    )
                    frame["type"] = "frame"
                    frame["takeover"] = container.desktop.takeover.status()
                    frame["overlays"] = container.desktop.overlays.list_active()
                    await ws.send_text(json.dumps(frame))
                await asyncio.sleep(interval)
        except WebSocketDisconnect:
            return
        except Exception:
            return

    @app.get("/api/v1/desktop/context")
    async def desktop_context(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        acts = await container.desktop.recent_actions(session, user.id, limit=8)
        recent = [
            {"action_type": a.action_type, "target_app": a.target_app, "target_element": a.target_element, "status": a.status}
            for a in acts
        ]
        return container.desktop.get_screen_context(recent_actions=recent)

    @app.post("/api/v1/desktop/explain-screen")
    async def desktop_explain_screen(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        question = str(body.get("question", "Explain what is currently on my screen and any errors.")).strip()
        acts = await container.desktop.recent_actions(session, user.id, limit=6)
        ctx = container.desktop.get_screen_context(
            recent_actions=[{"action_type": a.action_type, "target_app": a.target_app, "status": a.status} for a in acts]
        )
        llm_answer: str | None = None
        llm_used = False
        if container.llm.is_configured:
            try:
                sys_prompt = "You are ORCHESTRA Desktop Vision Agent. Explain strictly using the provided real Win32/UIA snapshot. Never invent visible items."
                user_prompt = f"Question: {question}\nLive Context JSON: {json.dumps({'fg': ctx['foreground_window'], 'windows': [w['title'] for w in ctx['windows'][:12]], 'controls': ctx['named_controls'][:20], 'errors': ctx['error_indicators'], 'loading': ctx['loading_indicators']})}"
                resp = await container.llm.complete(sys_prompt, user_prompt)
                llm_answer = str((resp.get("content") if isinstance(resp, dict) else getattr(resp, "content", "")) or "")
                llm_used = bool(llm_answer)
            except Exception as exc:
                llm_answer = f"LLM call failed ({exc}); grounded Win32 context returned below."
        parts = [f"Foreground: '{ctx['foreground_window'] or 'desktop'}' ({ctx['window_count']} visible window(s))."]
        if ctx["error_indicators"]:
            parts.append("Errors detected: " + "; ".join(ctx["error_indicators"][:4]))
        else:
            parts.append("No Win32 error dialog text detected.")
        if ctx["loading_indicators"]:
            parts.append("Loading cues: " + "; ".join(ctx["loading_indicators"][:3]))
        if ctx["named_controls"]:
            parts.append("Visible controls: " + ", ".join(ctx["named_controls"][:10]))
        return {
            "question": question,
            "answer": llm_answer or " ".join(parts),
            "llm_used": llm_used,
            "llm_provider": container.llm.provider_name,
            "context": ctx,
        }

    @app.post("/api/v1/desktop/cursor-move")
    async def desktop_cursor_move(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.move_cursor(session, user_id=user.id, x=int(body.get("x", 0)), y=int(body.get("y", 0)))
        return {"id": row.id, "verified": row.verified, "status": row.status, "post_state": row.post_state_json, "error_message": row.error_message}

    @app.post("/api/v1/desktop/pointer-click")
    async def desktop_pointer_click(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.pointer_click(
            session,
            user_id=user.id,
            x=int(body["x"]) if body.get("x") is not None else None,
            y=int(body["y"]) if body.get("y") is not None else None,
            button=str(body.get("button", "left")),
            double=bool(body.get("double", False)),
        )
        return {"id": row.id, "verified": row.verified, "status": row.status, "target_element": row.target_element, "error_message": row.error_message}

    @app.post("/api/v1/desktop/drag-drop")
    async def desktop_drag_drop(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.drag_drop(
            session,
            user_id=user.id,
            from_x=int(body.get("from_x", 0)),
            from_y=int(body.get("from_y", 0)),
            to_x=int(body.get("to_x", 100)),
            to_y=int(body.get("to_y", 100)),
            button=str(body.get("button", "left")),
        )
        return {"id": row.id, "verified": row.verified, "status": row.status, "post_state": row.post_state_json, "error_message": row.error_message}

    @app.post("/api/v1/desktop/window-geometry")
    async def desktop_window_geometry(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.move_resize_window(
            session,
            user_id=user.id,
            hwnd=body.get("hwnd"),
            title_query=body.get("title_query"),
            x=int(body.get("x", 80)),
            y=int(body.get("y", 60)),
            width=int(body.get("width", 1100)),
            height=int(body.get("height", 720)),
        )
        return {"id": row.id, "verified": row.verified, "status": row.status, "error_message": row.error_message}

    @app.get("/api/v1/desktop/takeover")
    async def get_takeover(_user: UserRow = Depends(current_user)):
        container.desktop.takeover.check_user_interference()
        return container.desktop.takeover.status()

    @app.post("/api/v1/desktop/takeover")
    async def engage_takeover(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        reason = str(body.get("reason", "User requested manual control"))
        st = container.desktop.takeover.engage_manual(reason)
        await container.audit.record(
            session, event_type="desktop.user_takeover", actor_type="user", actor_id=user.id, user_id=user.id,
            resource_type="desktop", resource_id="control", action="takeover", details=st,
        )
        await container.broker.publish(
            EventEnvelope(event_type="desktop.takeover_changed", source_service="desktop_automation_service", payload=st)
        )
        return st

    @app.post("/api/v1/desktop/hand-back")
    async def hand_back_control(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        st = container.desktop.takeover.hand_back()
        ctx = container.desktop.get_screen_context()
        await container.audit.record(
            session, event_type="desktop.hand_back", actor_type="user", actor_id=user.id, user_id=user.id,
            resource_type="desktop", resource_id="control", action="hand_back", details={"fg": ctx["foreground_window"]},
        )
        await container.broker.publish(
            EventEnvelope(event_type="desktop.takeover_changed", source_service="desktop_automation_service", payload=st)
        )
        return {"takeover": st, "screen_context": ctx}

    @app.patch("/api/v1/desktop/control-prefs")
    async def update_control_prefs(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        st = container.desktop.takeover.configure(
            pause_on_user_input=body.get("pause_on_user_input"),
            cursor_speed=body.get("cursor_speed"),
            execution_speed=body.get("execution_speed"),
        )
        await container.audit.upsert_setting(
            session, key="control_prefs", value={
                "pause_on_user_input": st["pause_on_user_input"],
                "cursor_speed": st["cursor_speed"],
                "execution_speed": st["execution_speed"],
            }, category="desktop", description="Cursor/execution speed and user takeover policy", updated_by=user.id,
        )
        return st

    @app.get("/api/v1/desktop/overlays")
    async def get_overlays(_user: UserRow = Depends(current_user)):
        return {"config": container.desktop.overlays.config(), "items": container.desktop.overlays.list_active()}

    @app.post("/api/v1/desktop/overlays")
    async def add_overlay(body: dict[str, Any], _user: UserRow = Depends(current_user)):
        item = container.desktop.overlays.add(
            overlay_type=str(body.get("overlay_type", "highlight")),
            x=int(body.get("x", 120)),
            y=int(body.get("y", 120)),
            width=int(body.get("width", 140)),
            height=int(body.get("height", 48)),
            to_x=int(body["to_x"]) if body.get("to_x") is not None else None,
            to_y=int(body["to_y"]) if body.get("to_y") is not None else None,
            label=str(body.get("label", "")),
            color=body.get("color"),
            ttl_seconds=float(body["ttl_seconds"]) if body.get("ttl_seconds") is not None else None,
        )
        await container.broker.publish(
            EventEnvelope(event_type="desktop.overlay_updated", source_service="desktop_automation_service", payload={"items": container.desktop.overlays.list_active()})
        )
        return {"created": item is not None, "overlay": item, "config": container.desktop.overlays.config()}

    @app.post("/api/v1/desktop/overlays/highlight-control")
    async def highlight_control_endpoint(body: dict[str, Any], _user: UserRow = Depends(current_user)):
        res = container.desktop.highlight_control(
            str(body.get("label", "")),
            target_app_hint=body.get("target_app_hint"),
            instruction=str(body.get("instruction", "")),
        )
        if res.get("found"):
            await container.broker.publish(
                EventEnvelope(event_type="desktop.overlay_updated", source_service="desktop_automation_service", payload={"items": container.desktop.overlays.list_active()})
            )
        return res

    @app.patch("/api/v1/desktop/overlays/config")
    async def update_overlay_config(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        cfg = container.desktop.overlays.update_config(
            enabled=body.get("enabled"),
            default_color=body.get("default_color"),
            default_ttl_seconds=body.get("default_ttl_seconds"),
            opacity=body.get("opacity"),
            stroke_width=body.get("stroke_width"),
        )
        await container.audit.upsert_setting(
            session, key="overlays", value=cfg, category="desktop", description="Visual desktop overlay configuration", updated_by=user.id,
        )
        return cfg

    @app.delete("/api/v1/desktop/overlays")
    async def clear_overlays(_user: UserRow = Depends(current_user)):
        cleared = container.desktop.overlays.clear()
        await container.broker.publish(
            EventEnvelope(event_type="desktop.overlay_updated", source_service="desktop_automation_service", payload={"items": []})
        )
        return {"cleared": cleared}

    @app.get("/api/v1/privacy")
    async def get_privacy(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.audit.get_settings(session)
        stored = next((r.value_json for r in rows if r.key == "privacy"), {}) or {}
        return {
            "observation_enabled": stored.get("observation_enabled", container.desktop.observation_enabled),
            "allowed_displays": stored.get("allowed_displays", container.desktop.allowed_displays or []),
            "retain_transcripts": stored.get("retain_transcripts", True),
            "retain_screenshots": stored.get("retain_screenshots", container.desktop.retain_screenshots),
            "memory_enabled": stored.get("memory_enabled", True),
            "retain_voice_history": stored.get("retain_voice_history", True),
        }

    @app.patch("/api/v1/privacy")
    async def update_privacy(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.audit.get_settings(session)
        current = dict(next((r.value_json for r in rows if r.key == "privacy"), {}) or {})
        for k in ("observation_enabled", "retain_transcripts", "retain_screenshots", "memory_enabled", "retain_voice_history"):
            if k in body:
                current[k] = bool(body[k])
        if "allowed_displays" in body and isinstance(body["allowed_displays"], list):
            current["allowed_displays"] = [int(i) for i in body["allowed_displays"]]
        container.desktop.apply_privacy_settings(
            observation_enabled=current.get("observation_enabled"),
            allowed_displays=current.get("allowed_displays") or None,
            retain_screenshots=current.get("retain_screenshots"),
        )
        await container.audit.upsert_setting(
            session, key="privacy", value=current, category="privacy", description="User privacy & data retention controls", updated_by=user.id,
        )
        await container.audit.record(
            session, event_type="privacy.updated", actor_type="user", actor_id=user.id, user_id=user.id,
            resource_type="privacy", resource_id="settings", action="update", details=current,
        )
        return current

    @app.get("/api/v1/artifacts")
    async def list_all_artifacts(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = (
            await session.execute(
                select(GeneratedArtifactRow)
                .where(GeneratedArtifactRow.user_id == user.id)
                .order_by(desc(GeneratedArtifactRow.created_at))
                .limit(100)
            )
        ).scalars().all()
        return [
            {
                "id": a.id,
                "workflow_id": a.workflow_id,
                "artifact_type": a.artifact_type,
                "file_name": a.file_name,
                "file_path": a.file_path,
                "sha256_hash": a.sha256_hash,
                "size_bytes": a.size_bytes,
                "validation_status": a.validation_status,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]

    @app.get("/api/v1/companion/status")
    async def companion_status(_user: UserRow = Depends(current_user)):
        import os
        st = container.desktop.system_status()
        standalone_url = os.environ.get("DESKTOP_COMPANION_URL") or f"http://{container.settings.desktop_host}:{container.settings.desktop_port}"
        return {
            "companion_mode": "embedded_and_standalone",
            "standalone_url": standalone_url,
            "interactive_desktop": st["interactive_desktop"],
            "desktop_name": st["desktop_name"],
            "platform": st["platform"],
            "monitors": st["monitors"],
            "capabilities": st["capabilities"],
            "estop": st["estop"],
            "takeover": st["takeover"],
            "token_configured": bool(container.settings.resolve_desktop_token()),
            "ws_stream_url": "/api/v1/desktop/stream",
        }

    @app.get("/api/v1/providers/status")
    async def providers_status(_user: UserRow = Depends(current_user)):
        s = container.settings
        return {
            "active_provider": container.llm.provider_name,
            "active_configured": container.llm.is_configured,
            "providers": [
                {"id": "openai", "name": "OpenAI", "configured": bool(s.openai_api_key), "model": s.llm_model if s.llm_provider == "openai" else "", "supports_vision": True, "supports_streaming": True},
                {"id": "anthropic", "name": "Anthropic", "configured": bool(s.anthropic_api_key), "model": s.llm_model if s.llm_provider == "anthropic" else "", "supports_vision": True, "supports_streaming": True},
                {"id": "gemini", "name": "Google Gemini", "configured": bool(s.gemini_api_key), "model": s.llm_model if s.llm_provider == "gemini" else "", "supports_vision": True, "supports_streaming": True},
                {"id": "ollama", "name": "Ollama (Local)", "configured": bool(s.llm_base_url) if s.llm_provider == "ollama" else False, "model": s.llm_model if s.llm_provider == "ollama" else "", "supports_vision": False, "supports_streaming": True},
            ],
            "smtp_configured": bool(s.smtp_host and s.smtp_from),
            "note": "API keys are read solely from server environment variables (.env) and never returned to clients.",
        }

    @app.post("/api/v1/skydive/execute")
    async def skydive_execute(body: SkydiveReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        """Execute every voice/prompt command through the real 15-agent Continuous Agentic Skydive pipeline."""
        return await container.skydive_agents.execute(
            session,
            user_id=user.id,
            user_email=user.email,
            raw_command=body.command,
            folder_scope=body.folder_scope,
            stt_confidence=body.stt_confidence,
        )

    @app.get("/api/v1/skydive/diagnostics")
    async def skydive_diagnostics(user: UserRow = Depends(current_user)):
        """Return recent voice-to-execution diagnostics for debugging STT & intent routing."""
        return container.skydive_agents.get_diagnostics(user.id)

    # --- Freefall (MIT) 4-Mode Control, Line-Command Grammar, 6 Clocks & Per-App Notes ---
    @app.get("/api/v1/freefall/status")
    async def freefall_status(_user: UserRow = Depends(current_user)):
        return container.desktop.freefall.status()

    @app.patch("/api/v1/freefall/mode")
    async def freefall_set_mode(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        try:
            mode = container.desktop.freefall.set_mode(str(body.get("mode", "drive")))
        except ValueError:
            raise HTTPException(status_code=400, detail="Mode must be one of: dry-run, background, drive, guide.")
        await container.audit.upsert_setting(
            session, key="freefall_mode", value={"mode": mode.value}, category="freefall", description="Active Freefall execution mode", updated_by=user.id,
        )
        await container.broker.publish(
            EventEnvelope(event_type="freefall.mode_changed", source_service="desktop_automation_service", payload={"mode": mode.value})
        )
        return container.desktop.freefall.status()

    @app.post("/api/v1/freefall/execute")
    async def freefall_execute(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.desktop.execute_freefall_line(
            session,
            user_id=user.id,
            line=str(body.get("command", "")),
            confirmed=bool(body.get("confirmed", False)),
        )

    @app.get("/api/v1/freefall/clocks")
    async def freefall_clocks(limit: int = Query(default=20, ge=1, le=60), _user: UserRow = Depends(current_user)):
        return container.desktop.freefall.recent_clocks(limit)

    @app.get("/api/v1/freefall/app-notes")
    async def freefall_list_notes(_user: UserRow = Depends(current_user)):
        return container.desktop.freefall.app_notes

    @app.post("/api/v1/freefall/app-notes")
    async def freefall_add_note(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        app_name = str(body.get("app_name", "")).strip()
        note = str(body.get("note", "")).strip()
        if not app_name or not note:
            raise HTTPException(status_code=400, detail="Both app_name and note are required.")
        items = container.desktop.freefall.add_app_note(app_name, note)
        await container.audit.upsert_setting(
            session, key="freefall_app_notes", value=container.desktop.freefall.app_notes, category="freefall", description="Per-app agent notes (Freefall pattern)", updated_by=user.id,
        )
        return {"app_name": app_name.lower(), "notes": items}

    @app.delete("/api/v1/freefall/app-notes/{app_name}")
    async def freefall_delete_note(app_name: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        removed = container.desktop.freefall.remove_app_notes(app_name)
        await container.audit.upsert_setting(
            session, key="freefall_app_notes", value=container.desktop.freefall.app_notes, category="freefall", description="Per-app agent notes (Freefall pattern)", updated_by=user.id,
        )
        return {"removed": removed, "app_name": app_name.lower()}

    # --- Jiwa (MIT) Windows Multilingual, Side-by-Side Tiling & Numbered Control Grid ---
    @app.get("/api/v1/jiwa/status")
    async def jiwa_status(_user: UserRow = Depends(current_user)):
        st = container.desktop.jiwa_grid.status()
        st["version"] = "0.9.3"
        return st

    # --- Jiwa Connections (Local commands / Provider API key / Custom OpenAI-compatible Server) ---
    @app.get("/api/v1/connections/status")
    async def connections_status(_user: UserRow = Depends(current_user)):
        return container.llm.status_summary()

    @app.post("/api/v1/connections/detect")
    async def connections_detect(body: dict[str, Any], _user: UserRow = Depends(current_user)):
        return await container.llm.detect_key_and_model(
            api_key=str(body.get("api_key", "")),
            base_url=str(body.get("base_url", "")),
            preferred_provider=body.get("provider"),
        )

    @app.post("/api/v1/connections/configure")
    async def connections_configure(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        req_provider = str(body.get("provider", container.llm.provider_name))
        req_key = body.get("api_key")
        req_base = body.get("base_url")
        req_model = body.get("model")
        if req_provider == "auto" or (req_key and not req_model):
            detected = await container.llm.detect_key_and_model(
                api_key=str(req_key or ""),
                base_url=str(req_base or ""),
                preferred_provider=None if req_provider == "auto" else req_provider,
            )
            if detected["provider"] == "unknown":
                raise HTTPException(status_code=400, detail=detected["message"])
            req_provider = detected["provider"]
            if not req_model and detected.get("model"):
                req_model = detected["model"]
            if not req_base and detected.get("base_url"):
                req_base = detected["base_url"]
        try:
            summary = container.llm.configure(
                provider=req_provider,
                api_key=req_key,
                model=req_model,
                base_url=req_base,
                approval_mode=body.get("approval_mode"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        await container.audit.upsert_setting(
            session,
            key="jiwa_connection",
            value=container.llm.export_persistent_config(),
            category="connections",
            description="Active AI provider connection settings",
            updated_by=user.id,
        )
        await container.audit.record(
            session,
            event_type="connections.configured",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="connection",
            resource_id=summary["provider"],
            action="configure",
            details={"provider": summary["provider"], "model": summary["model"], "approval_mode": summary["approval_mode"]},
        )
        return summary

    @app.post("/api/v1/connections/disconnect")
    async def connections_disconnect(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        summary = container.llm.configure(provider="none", model="local-commands", base_url="")
        await container.audit.upsert_setting(
            session,
            key="jiwa_connection",
            value=container.llm.export_persistent_config(),
            category="connections",
            description="Active AI provider connection settings",
            updated_by=user.id,
        )
        return summary

    @app.post("/api/v1/connections/test")
    async def connections_test(body: dict[str, Any], _user: UserRow = Depends(current_user)):
        return await container.llm.test_connection(
            provider=str(body.get("provider", container.llm.provider_name)),
            base_url=body.get("base_url"),
            api_key=body.get("api_key"),
            model=body.get("model"),
            test_vision=bool(body.get("test_vision", False)),
        )

    @app.get("/api/v1/connections/models")
    async def connections_models(
        provider: str | None = None,
        base_url: str | None = None,
        _user: UserRow = Depends(current_user),
    ):
        return await container.llm.list_models(provider=provider, base_url=base_url)

    # --- Jiwa UI / Voice / Floating Bar Preferences ---
    _DEFAULT_JIWA_PREFS: dict[str, Any] = {
        "wake_word_enabled": False,
        "wake_mode": "local",
        "play_gemini_voice_replies": True,
        "play_chime": True,
        "speak_typed_replies": False,
        "approval_mode": "hands-free",
        "floating_bar_enabled": True,
        "shortcut": "Ctrl Space",
        "show_in": "both",
        "open_at_login": False,
        "theme": "auto",
        "send_anonymous_diagnostics": False,
        "stt_lang": "en-US",
        "voice_engine": "Local speech recognition",
        "access": {
            "desktop_control": True,
            "screen_view": True,
            "microphone": True,
            "app_launch": True,
            "file_access": True,
        },
    }

    @app.get("/api/v1/jiwa/preferences")
    async def get_jiwa_prefs(_user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.audit.get_settings(session)
        stored = next((r.value_json for r in rows if r.key == "jiwa_prefs"), {}) or {}
        merged = {**_DEFAULT_JIWA_PREFS, **stored}
        merged["access"] = {**_DEFAULT_JIWA_PREFS["access"], **(stored.get("access") or {})}
        return merged

    @app.patch("/api/v1/jiwa/preferences")
    async def update_jiwa_prefs(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        rows = await container.audit.get_settings(session)
        stored = dict(next((r.value_json for r in rows if r.key == "jiwa_prefs"), {}) or {})
        for k in (
            "wake_word_enabled", "wake_mode", "play_gemini_voice_replies", "play_chime",
            "speak_typed_replies", "approval_mode", "floating_bar_enabled", "shortcut",
            "show_in", "open_at_login", "theme", "send_anonymous_diagnostics", "stt_lang",
            "voice_engine",
        ):
            if k in body:
                stored[k] = body[k]
        if isinstance(body.get("access"), dict):
            acc = {**_DEFAULT_JIWA_PREFS["access"], **(stored.get("access") or {})}
            for ak, av in body["access"].items():
                if ak in acc:
                    acc[ak] = bool(av)
            stored["access"] = acc
            # Sync global Access toggles directly to real DB AppPermissionRow flags
            perm_rows = (
                await session.execute(select(AppPermissionRow).where(AppPermissionRow.user_id == user.id))
            ).scalars().all()
            if not perm_rows:
                await container.desktop.seed_default_app_permissions(session, user.id)
                perm_rows = (
                    await session.execute(select(AppPermissionRow).where(AppPermissionRow.user_id == user.id))
                ).scalars().all()
            for pr in perm_rows:
                if "desktop_control" in body["access"]:
                    pr.allow_input = bool(body["access"]["desktop_control"])
                if "app_launch" in body["access"]:
                    pr.allow_launch = bool(body["access"]["app_launch"])
                if "screen_view" in body["access"]:
                    pr.allow_capture = bool(body["access"]["screen_view"])
        if "approval_mode" in body and body["approval_mode"] in ("hands-free", "sensitive", "always"):
            container.llm.configure(provider=container.llm.provider_name, approval_mode=body["approval_mode"])
        await container.audit.upsert_setting(
            session,
            key="jiwa_prefs",
            value=stored,
            category="jiwa",
            description="Jiwa interface, voice, shortcut, and permission preferences",
            updated_by=user.id,
        )
        merged = {**_DEFAULT_JIWA_PREFS, **stored}
        merged["access"] = {**_DEFAULT_JIWA_PREFS["access"], **(stored.get("access") or {})}
        return merged

    # --- Jiwa Unified Activity Timeline ---
    if not hasattr(container, "_jiwa_activity"):
        container._jiwa_activity = []  # type: ignore[attr-defined]

    @app.get("/api/v1/activity")
    async def list_jiwa_activity(limit: int = Query(default=60, ge=1, le=200), user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        from datetime import UTC, datetime
        events: list[dict[str, Any]] = list(getattr(container, "_jiwa_activity", []))
        audit_rows = await container.audit.list_events(session, user_id=user.id, limit=min(limit, 50))
        label_map = {
            "desktop.estop_triggered": "Desktop controls stopped",
            "desktop.estop_reset": "Desktop controls resumed",
            "desktop.launch_app": "Opened desktop app",
            "connections.configured": "AI connection updated",
            "rag.folder_indexed": "Knowledge folder indexed",
            "privacy.updated": "Privacy preferences updated",
            "security.folder_scope_added": "Folder access granted",
            "security.full_desktop_profile_granted": "Full desktop access enabled",
        }
        for r in audit_rows:
            events.append({
                "id": f"aud_{r.id}",
                "message": label_map.get(r.event_type, r.event_type.replace(".", " ").replace("_", " ").capitalize()),
                "detail": str(r.resource_id or ""),
                "tone": "muted" if "stopped" in r.event_type else ("accent" if r.outcome == "SUCCESS" and r.event_type.startswith(("desktop.", "connections.")) else "default"),
                "timestamp": r.created_at.isoformat(),
                "time": r.created_at.strftime("%H:%M:%S"),
            })
        events.sort(key=lambda e: e.get("timestamp") or datetime.now(UTC).isoformat(), reverse=True)
        return events[:limit]

    @app.post("/api/v1/activity/log")
    async def log_jiwa_activity(body: dict[str, Any], _user: UserRow = Depends(current_user)):
        from datetime import UTC, datetime
        now = datetime.now(UTC)
        entry = {
            "id": f"ui_{uuid4().hex[:10]}",
            "message": str(body.get("message", "")).strip()[:200],
            "detail": str(body.get("detail", "")).strip()[:200],
            "tone": str(body.get("tone", "default")),
            "timestamp": now.isoformat(),
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        if entry["message"]:
            buf = getattr(container, "_jiwa_activity", [])
            buf.insert(0, entry)
            container._jiwa_activity = buf[:120]  # type: ignore[attr-defined]
        return entry

    @app.delete("/api/v1/activity")
    async def clear_jiwa_activity(_user: UserRow = Depends(current_user)):
        container._jiwa_activity = []  # type: ignore[attr-defined]
        return {"cleared": True}

    @app.post("/api/v1/desktop/tile")
    async def desktop_tile(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.desktop.tile_side_by_side(
            session,
            user_id=user.id,
            app_left=str(body.get("app_left", "chrome")),
            app_right=str(body.get("app_right", "notepad")),
        )

    @app.post("/api/v1/desktop/show-numbers")
    async def desktop_show_numbers(body: dict[str, Any] | None = None, _user: UserRow = Depends(current_user)):
        hint = body.get("target_app_hint") if body else None
        res = container.desktop.show_control_numbers(target_app_hint=hint)
        await container.broker.publish(
            EventEnvelope(event_type="desktop.overlay_updated", source_service="desktop_automation_service", payload={"items": container.desktop.overlays.list_active()})
        )
        return res

    @app.post("/api/v1/desktop/click-number")
    async def desktop_click_number(body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await container.desktop.click_numbered_control(session, user_id=user.id, number=int(body.get("number", 1)))
        return {"id": row.id, "verified": row.verified, "target_element": row.target_element, "status": row.status, "error_message": row.error_message}

    @app.post("/api/v1/skydive/inject")
    async def skydive_inject(body: SkydiveReq, user: UserRow = Depends(current_user)):
        """Inject an extra instruction directly into the active continuous agent session."""
        return container.skydive_agents.inject_instruction(user.id, body.command)

    @app.get("/api/v1/skydive/session")
    async def skydive_session(user: UserRow = Depends(current_user)):
        return container.skydive_agents.get_session_snapshot(user.id)

    # --- RAG Knowledge Base ---
    @app.get("/api/v1/rag/documents")
    async def rag_list(user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.rag.list_documents(session, user.id)

    @app.post("/api/v1/rag/index-folder")
    async def rag_index_folder(body: RagIndexFolderReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        res = await container.rag.index_folder(session, user_id=user.id, folder_path=body.folder_path)
        await container.audit.record(
            session, event_type="rag.folder_indexed", actor_type="user", actor_id=user.id, user_id=user.id,
            resource_type="rag", resource_id=body.folder_path, action="index", details=res,
        )
        return res

    @app.post("/api/v1/rag/notes", status_code=201)
    async def rag_add_note(body: RagNoteReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        doc = await container.rag.index_text_note(session, user_id=user.id, title=body.title, content=body.content)
        return {"id": doc.id, "file_name": doc.file_name, "chunk_count": doc.chunk_count}

    @app.post("/api/v1/rag/query")
    async def rag_query(body: RagQueryReq, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        return await container.rag.query(session, user_id=user.id, question=body.question, top_k=body.top_k)

    @app.delete("/api/v1/rag/documents/{doc_id}")
    async def rag_delete(doc_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        ok = await container.rag.delete_document(session, user.id, doc_id)
        if not ok:
            raise HTTPException(status_code=404, detail="RAG document not found")
        return {"deleted": True, "id": doc_id}

    # --- Delete app permission & policy toggles ---
    @app.patch("/api/v1/security/app-permissions/{perm_id}")
    async def toggle_app_perm(perm_id: str, body: dict[str, Any], user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await session.get(AppPermissionRow, perm_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Permission not found")
        for flag in ("allow_launch", "allow_focus", "allow_input", "allow_capture", "is_enabled"):
            if flag in body and isinstance(body[flag], bool):
                setattr(row, flag, body[flag])
        await session.flush()
        return {"id": row.id, "updated": True}

    @app.delete("/api/v1/security/app-permissions/{perm_id}")
    async def delete_app_perm(perm_id: str, user: UserRow = Depends(current_user), session: AsyncSession = Depends(get_db)):
        row = await session.get(AppPermissionRow, perm_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Permission not found")
        await session.delete(row)
        await session.flush()
        return {"deleted": True, "id": perm_id}

    return app


app = create_app()
