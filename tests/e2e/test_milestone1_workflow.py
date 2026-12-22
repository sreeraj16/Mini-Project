"""End-to-end acceptance test for Milestone 1 (full 16-step autonomous workflow)."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook

from packages.core.config import Settings
from services.api_gateway.main import create_app


async def test_milestone1_full_end_to_end_workflow(tmp_path: Path) -> None:
    # 1. Prepare a real user-authorized project folder with real CSV + notes
    project_dir = tmp_path / "sample_project"
    project_dir.mkdir()
    (project_dir / "sales_metrics.csv").write_text(
        "month,revenue,expenses,region\n"
        "Jan,12000,7500,North\n"
        "Feb,15400,8200,South\n"
        "Mar,18900,9100,North\n"
        "Apr,16200,8800,West\n",
        encoding="utf-8",
    )
    (project_dir / "project_notes.txt").write_text(
        "Quarterly capstone review notes for project guide.",
        encoding="utf-8",
    )

    settings = Settings(
        jwt_secret="e2e-test-secret-key-long-enough-1234567890",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'e2e.db').as_posix()}",
        data_dir=str(tmp_path / "data"),
        artifacts_dir=str(tmp_path / "artifacts"),
        estop_file=str(tmp_path / "estop.flag"),
        llm_provider="none",
        smtp_host="",
    )
    app = create_app(settings)
    await app.state.container.startup()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 2. Register & login
            reg = await client.post(
                "/api/v1/auth/register",
                json={"email": "sreeraj@example.edu", "display_name": "Sreeraj", "password": "SecurePassword!99"},
            )
            assert reg.status_code == 201
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "sreeraj@example.edu", "password": "SecurePassword!99"},
            )
            assert login.status_code == 200
            token = login.json()["tokens"]["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # 3. Authorize ONLY the project folder scope
            scope = await client.post(
                "/api/v1/security/folder-scopes",
                headers=headers,
                json={"path": str(project_dir), "label": "Capstone Folder", "allow_read": True, "allow_write": False},
            )
            assert scope.status_code == 201

            # 4. Execute the exact Milestone 1 prompt (note: open_explorer=False in headless test, desktop inspect STILL runs real Win32!)
            exec_resp = await client.post(
                "/api/v1/orchestrate/execute",
                headers=headers,
                json={
                    "title": "Capstone Project Analysis",
                    "instruction": (
                        "Find the project documents in my selected folder, analyze any available CSV files, "
                        "create an Excel summary, prepare a Word report, and draft an email to my project guide. "
                        "Ask me before sending the email."
                    ),
                    "authorized_folder_scope": str(project_dir),
                    "recipient_email": "guide@university.edu",
                    "open_explorer": False,
                },
            )
            assert exec_resp.status_code == 201, exec_resp.text
            data = exec_resp.json()
            wf_id = data["workflow_id"]
            # Must pause at HIGH-risk email send gate!
            assert data["status"] == "WAITING_FOR_APPROVAL"

            # 5. Inspect workflow details & verify real artifacts exist on disk
            wf_detail = (await client.get(f"/api/v1/workflows/{wf_id}", headers=headers)).json()
            art_by_type = {a["artifact_type"]: a for a in wf_detail["artifacts"]}
            assert "xlsx" in art_by_type
            assert "docx" in art_by_type
            assert "email_draft" in art_by_type
            assert art_by_type["xlsx"]["validation_status"] == "VERIFIED"
            assert art_by_type["docx"]["validation_status"] == "VERIFIED"

            wb = load_workbook(art_by_type["xlsx"]["file_path"])
            assert "Summary" in wb.sheetnames
            assert "Numeric Stats" in wb.sheetnames
            assert "File Inventory" in wb.sheetnames
            wb.close()

            doc = Document(art_by_type["docx"]["file_path"])
            full_text = "\n".join(p.text for p in doc.paragraphs)
            assert "sales_metrics.csv" in full_text

            # Verify A2A collaboration messages recorded
            assert len(wf_detail["a2a_messages"]) >= 3

            # Verify real Windows desktop action recorded
            desktop_actions = (await client.get("/api/v1/desktop/actions", headers=headers)).json()
            assert len(desktop_actions) >= 1
            assert desktop_actions[0]["verified"] is True

            # 6. Verify Approval Request exists with HIGH risk + ActionPreview
            approvals = (await client.get("/api/v1/approvals?status=PENDING", headers=headers)).json()
            assert len(approvals) == 1
            apr = approvals[0]
            assert apr["risk_level"] == "HIGH"
            assert apr["action_type"] == "email.send"
            assert apr["affected_resource"] == "guide@university.edu"
            assert apr["preview"]["reversible"] is False

            # 7. Approve the email — SMTP is unconfigured, so backend MUST honestly report sent=False (never fabricate!)
            decision = await client.post(
                f"/api/v1/approvals/{apr['id']}/decide",
                headers=headers,
                json={"decision": "APPROVED", "comment": "Looks great, send if SMTP configured."},
            )
            assert decision.status_code == 200
            dec_json = decision.json()
            assert dec_json["workflow_status"] == "COMPLETED"
            assert dec_json["email_sent"] is False
            assert "SMTP" in dec_json["note"]

            # 8. Verify episodic memory was persisted & user-isolated
            mem = (await client.get("/api/v1/memory?layer=EPISODIC", headers=headers)).json()
            assert len(mem) == 1
            assert "Capstone Project Analysis" in mem[0]["content"]

            # 9. Verify tamper-evident audit hash chain integrity across the entire run
            verify = (await client.get("/api/v1/audit/verify", headers=headers)).json()
            assert verify["valid"] is True
            assert verify["checked"] >= 6

            # 10. Verify workflow replay history has chronological entries
            history = (await client.get(f"/api/v1/workflows/{wf_id}/history", headers=headers)).json()
            assert len(history) >= 5
            assert [h["seq_no"] for h in history] == list(range(1, len(history) + 1))

            # 11. Verify analytics summary returns real non-mocked counts
            summary = (await client.get("/api/v1/analytics/summary", headers=headers)).json()
            assert summary["completed_tasks"] == 1
            assert summary["pending_approvals"] == 0

            # 12. Verify E-STOP blocks Windows inspection cleanly
            estop = await client.post("/api/v1/desktop/emergency-stop", headers=headers, json={"reason": "test stop"})
            assert estop.status_code == 200
            blocked = await client.get("/api/v1/desktop/windows", headers=headers)
            assert blocked.status_code == 423
            await client.post("/api/v1/desktop/emergency-stop/reset", headers=headers, json={"reason": "test clear"})

    finally:
        await app.state.container.shutdown()
