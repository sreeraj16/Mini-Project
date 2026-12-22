"""G. Task Planning Service — dependency-aware DAG planning (LLM + deterministic structured)."""

from __future__ import annotations

import json
import re

from packages.contracts.enums import AgentCode, RiskLevel
from packages.contracts.models import ExecutionPlan, PlanNode
from packages.core.ports import LLMProviderPort
from packages.core.security import wrap_untrusted_content


class TaskPlanningService:
    def __init__(self, llm_provider: LLMProviderPort) -> None:
        self._llm = llm_provider

    async def create_plan(
        self,
        instruction: str,
        *,
        folder_scope: str | None = None,
        recipient_email: str | None = None,
        memory_context: str = "",
        include_desktop_open: bool = True,
    ) -> ExecutionPlan:
        # If a real LLM provider is configured, use it transparently with untrusted data isolation.
        if self._llm.is_configured:
            try:
                system_prompt = (
                    "You are the ORCHESTRA AI Planner Agent. Emit ONLY valid JSON matching "
                    "{goal, complexity, nodes:[{task_key,title,description,assigned_agent,depends_on,"
                    "parallel_group,risk_level,requires_approval,estimated_seconds,tool_hints}]}. "
                    "Never bypass human approval for email.send or file.delete."
                )
                user_prompt = (
                    f"Instruction: {instruction}\n"
                    f"Authorized Folder: {folder_scope or 'none'}\n"
                    f"Context: {wrap_untrusted_content('memory', memory_context) if memory_context else 'none'}"
                )
                resp = await self._llm.complete(system_prompt, user_prompt, temperature=0.1, max_tokens=2048)
                raw = resp["content"].strip()
                json_match = re.search(r"\{.*\}", raw, re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group(0))
                    nodes = [PlanNode(**n) for n in parsed.get("nodes", [])]
                    if nodes:
                        return ExecutionPlan(
                            planner_mode=f"llm:{resp['provider']}",
                            goal=parsed.get("goal", instruction),
                            complexity=parsed.get("complexity", "medium"),
                            nodes=nodes,
                            notes=[f"Planned via live LLM model {resp.get('model')}."],
                        )
            except Exception as exc:
                # Fall back transparently to deterministic planner with explicit provenance note.
                return self._build_structured_plan(
                    instruction,
                    folder_scope=folder_scope,
                    recipient_email=recipient_email,
                    include_desktop_open=include_desktop_open,
                    note=f"Live LLM planner failed ({type(exc).__name__}); used deterministic structured planner.",
                )

        return self._build_structured_plan(
            instruction,
            folder_scope=folder_scope,
            recipient_email=recipient_email,
            include_desktop_open=include_desktop_open,
            note="No live LLM credentials configured; executed transparent deterministic structured planner.",
        )

    def _build_structured_plan(
        self,
        instruction: str,
        *,
        folder_scope: str | None,
        recipient_email: str | None,
        include_desktop_open: bool,
        note: str,
    ) -> ExecutionPlan:
        lower = instruction.lower()
        nodes: list[PlanNode] = []

        # Group 0: Security pre-flight & prompt injection scan
        nodes.append(
            PlanNode(
                task_key="security_preflight",
                title="Security & Policy Pre-flight",
                description="Scan instruction for prompt-injection risks, verify authorized folder and desktop policies.",
                assigned_agent=AgentCode.SECURITY_POLICY,
                depends_on=[],
                parallel_group=0,
                risk_level=RiskLevel.LOW,
                tool_hints=["policy.scan_injection", "policy.classify"],
                params={"folder_scope": folder_scope},
            )
        )

        # Group 1 (Parallelizable!): File discovery + Windows Desktop verification
        if folder_scope or any(k in lower for k in ("folder", "document", "file", "csv", "project")):
            nodes.append(
                PlanNode(
                    task_key="scan_folder",
                    title="Scan Authorized Project Folder",
                    description="Enumerate files strictly inside the user-authorized folder scope and catalog CSV/document assets.",
                    assigned_agent=AgentCode.FILE_MANAGEMENT,
                    depends_on=["security_preflight"],
                    parallel_group=1,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["fs.scan"],
                    params={"folder_scope": folder_scope},
                )
            )
        if include_desktop_open or any(k in lower for k in ("open", "desktop", "explorer", "window", "app")):
            nodes.append(
                PlanNode(
                    task_key="desktop_inspect",
                    title="Windows Desktop Observation & App Launch",
                    description="Enumerate live Windows desktop windows, verify allowlist & E-STOP, and optionally open folder in Explorer.",
                    assigned_agent=AgentCode.DESKTOP,
                    depends_on=["security_preflight"],
                    parallel_group=1,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["desktop.list_windows", "desktop.launch"],
                    params={"folder_scope": folder_scope},
                )
            )

        prev_data_dep = ["scan_folder"] if any(n.task_key == "scan_folder" for n in nodes) else ["security_preflight"]

        # Group 2: CSV analysis, monthly totals & Excel workbook generation
        if any(k in lower for k in ("csv", "analyz", "analys", "monthly", "total", "chart", "excel", "workbook", "spreadsheet", "summary", "xlsx")) or folder_scope:
            nodes.append(
                PlanNode(
                    task_key="analyze_csv_and_build_excel",
                    title="Analyze CSVs, Monthly Totals & Build Excel",
                    description="Profile discovered CSV files deterministically, calculate monthly totals, and build a real .xlsx workbook with formulas and embedded charts.",
                    assigned_agent=AgentCode.SPREADSHEET,
                    depends_on=prev_data_dep,
                    parallel_group=2,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["csv.analyze", "excel.create"],
                )
            )
            doc_deps = ["analyze_csv_and_build_excel"]
        else:
            doc_deps = prev_data_dep

        # Group 3: Word report generation
        if any(k in lower for k in ("word", "report", "doc", "summary", "save")):
            nodes.append(
                PlanNode(
                    task_key="create_word_report",
                    title="Prepare Word Summary Report (.docx)",
                    description="Build a structured Microsoft Word report grounded in verified folder inventory, CSV stats, and monthly totals.",
                    assigned_agent=AgentCode.DOCUMENT,
                    depends_on=doc_deps,
                    parallel_group=3,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["word.create"],
                )
            )
            save_deps = ["create_word_report"]
        else:
            save_deps = doc_deps

        # Group 4: Save both generated files into a new output subfolder inside the project folder
        if folder_scope:
            nodes.append(
                PlanNode(
                    task_key="save_to_output_folder",
                    title="Save Outputs to New Project Output Folder",
                    description="Create 'orchestra_output' inside the authorized project folder and save verified copies of the Excel workbook and Word report.",
                    assigned_agent=AgentCode.FILE_MANAGEMENT,
                    depends_on=save_deps,
                    parallel_group=4,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["fs.organize"],
                    params={"folder_scope": folder_scope, "subfolder_name": "orchestra_output"},
                )
            )
            val_deps = ["save_to_output_folder"]
        else:
            val_deps = save_deps

        # Group 5: Independent Validation Agent (re-opens real files from output folder!)
        nodes.append(
            PlanNode(
                task_key="validate_artifacts",
                title="Independent Artifact & Output Verification",
                description="Re-open generated .xlsx and .docx artifacts directly from the output folder and verify integrity, sheets, paragraphs, and SHA-256 checksums.",
                assigned_agent=AgentCode.VALIDATION,
                depends_on=val_deps,
                parallel_group=5,
                risk_level=RiskLevel.LOW,
                tool_hints=["artifact.validate"],
            )
        )

        # Group 6 & 7: Email Draft -> Security Risk Gate -> Human Approval -> Send (ONLY when requested!)
        if any(k in lower for k in ("email", "mail", "project guide", "send it", "draft")):
            nodes.append(
                PlanNode(
                    task_key="draft_email",
                    title="Prepare Email Draft with Attachments",
                    description="Generate an unsent email draft summarizing findings with Excel and Word attachments metadata.",
                    assigned_agent=AgentCode.EMAIL,
                    depends_on=["validate_artifacts"],
                    parallel_group=6,
                    risk_level=RiskLevel.LOW,
                    tool_hints=["email.draft"],
                    params={"recipient": recipient_email or ""},
                )
            )
            nodes.append(
                PlanNode(
                    task_key="send_email_gated",
                    title="Send Email (Human Approval Gate)",
                    description="HIGH-risk outbound email operation. Pauses workflow with full preview until human approves or rejects.",
                    assigned_agent=AgentCode.EMAIL,
                    depends_on=["draft_email"],
                    parallel_group=7,
                    risk_level=RiskLevel.HIGH,
                    requires_approval=True,
                    tool_hints=["email.send"],
                )
            )

        return ExecutionPlan(
            planner_mode="deterministic_structured",
            goal=instruction,
            complexity="high" if len(nodes) >= 6 else "medium",
            nodes=nodes,
            notes=[note],
        )
