"""Mandatory Section 10 End-to-End Acceptance Test: Continuous Autonomous Desktop Execution."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook

from packages.core.config import Settings
from services.api_gateway.main import create_app


async def test_continuous_autonomous_csv_monthly_charts_output_folder(tmp_path: Path) -> None:
    # 1. Create a real user project folder with multi-month CSV data
    proj = tmp_path / "quarterly_project"
    proj.mkdir()
    (proj / "sales_q1.csv").write_text(
        "date,revenue,expenses,region\n"
        "2026-01-05,10000,4000,North\n"
        "2026-01-20,5000,2000,South\n"
        "2026-02-10,18000,7000,North\n"
        "2026-03-15,22000,8500,West\n",
        encoding="utf-8",
    )
    (proj / "notes.txt").write_text("Q1 project review materials.", encoding="utf-8")

    settings = Settings(
        jwt_secret="continuous-e2e-secret-key-1234567890abcdef",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'cont.db').as_posix()}",
        data_dir=str(tmp_path / "data"),
        artifacts_dir=str(tmp_path / "artifacts"),
        estop_file=str(tmp_path / "estop.flag"),
        llm_provider="none",
    )
    app = create_app(settings)
    await app.state.container.startup()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/v1/auth/register", json={"email": "owner@orch.dev", "display_name": "Owner", "password": "Password!123"})
            tok = (await client.post("/api/v1/auth/login", json={"email": "owner@orch.dev", "password": "Password!123"})).json()["tokens"]["access_token"]
            h = {"Authorization": f"Bearer {tok}"}

            # A. Clarifying question when NO folder scope is authorized yet
            clarify = (
                await client.post(
                    "/api/v1/skydive/execute",
                    headers=h,
                    json={"command": "Find the CSV files in my selected project folder and analyse them"},
                )
            ).json()
            assert clarify["mode"] == "clarification_needed"

            # B. Authorize the project folder scope
            await client.post(
                "/api/v1/security/folder-scopes",
                headers=h,
                json={"path": str(proj), "label": "Q1 Project", "allow_read": True, "allow_write": True},
            )

            # C. Execute the EXACT Section 10 single-instruction autonomous task via voice/Skydive!
            res = (
                await client.post(
                    "/api/v1/skydive/execute",
                    headers=h,
                    json={
                        "command": (
                            "Find the CSV files in my selected project folder, analyse them, "
                            "create an Excel workbook with useful charts, generate a Word summary, "
                            "and save both files in a new output folder."
                        ),
                        "folder_scope": str(proj),
                    },
                )
            ).json()

            assert res["mode"] == "workflow"
            wf_data = res["data"]
            assert wf_data["status"] == "COMPLETED", wf_data
            live = wf_data["live"]
            assert live["progress_pct"] == 100
            assert live["counts"]["failed"] == 0
            assert live["counts"]["pending"] == 0
            assert len(live["logs"]) >= 6

            # D. Verify REAL output folder created inside user's project folder with BOTH files!
            out_dir = Path(live["output_folder"])
            assert out_dir.exists()
            assert out_dir.name == "orchestra_output"
            xlsx_path = out_dir / "orchestra_summary.xlsx"
            docx_path = out_dir / "orchestra_report.docx"
            assert xlsx_path.exists() and xlsx_path.stat().st_size > 0
            assert docx_path.exists() and docx_path.stat().st_size > 0

            # E. Independently re-open Excel workbook and verify Monthly Totals + 2 Charts!
            wb = load_workbook(xlsx_path)
            assert set(wb.sheetnames) == {"Summary", "Monthly Totals", "Numeric Stats", "File Inventory"}
            ws_m = wb["Monthly Totals"]
            assert len(ws_m._charts) >= 1
            # Verify exact Jan monthly revenue total = 10000 + 5000 = 15000
            jan_found = False
            for row in ws_m.iter_rows(values_only=True):
                if row and row[0] == "2026-01":
                    assert float(row[1]) == 15000.0
                    assert float(row[2]) == 6000.0
                    jan_found = True
            assert jan_found, "2026-01 monthly total missing!"
            assert len(wb["Numeric Stats"]._charts) >= 1
            wb.close()

            # F. Independently re-open Word report and verify Monthly Totals & CSV name!
            doc = Document(docx_path)
            all_text = "\n".join(p.text for p in doc.paragraphs)
            assert "sales_q1.csv" in all_text
            assert "Monthly Totals Breakdown" in all_text

            # G. Verify voice follow-up "what are you doing?" returns real live progress!
            status_resp = (
                await client.post("/api/v1/skydive/execute", headers=h, json={"command": "what are you doing?"})
            ).json()
            assert status_resp["mode"] == "wf_status"
            assert "100% verified" in status_resp["spoken_reply"]

            # H. Verify live REST endpoint returns same authoritative state
            live_api = (await client.get(f"/api/v1/workflows/{wf_data['workflow_id']}/live", headers=h)).json()
            assert live_api["progress_pct"] == 100
            assert live_api["output_folder"] == str(out_dir.resolve())
    finally:
        await app.state.container.shutdown()
