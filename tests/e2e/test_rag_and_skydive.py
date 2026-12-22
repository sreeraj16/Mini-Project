"""Integration tests for RAG Knowledge Engine, Skydive router, and live permission controls."""

from __future__ import annotations

from pathlib import Path

from httpx import ASGITransport, AsyncClient

from packages.core.config import Settings
from services.api_gateway.main import create_app


async def test_rag_indexing_query_isolation_and_skydive(tmp_path: Path) -> None:
    docs_dir = tmp_path / "rag_docs"
    docs_dir.mkdir()
    (docs_dir / "architecture_notes.md").write_text(
        "# ORCHESTRA Security\n"
        "All email sending operations are classified HIGH risk and require explicit human approval.\n"
        "Emergency Stop halts all Windows desktop automation immediately.",
        encoding="utf-8",
    )
    (docs_dir / "budget.csv").write_text(
        "item,cost\ncloud_hosting,1200\nvector_db,450\n",
        encoding="utf-8",
    )

    settings = Settings(
        jwt_secret="rag-skydive-test-secret-1234567890abcdef",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'rag_e2e.db').as_posix()}",
        data_dir=str(tmp_path / "data"),
        artifacts_dir=str(tmp_path / "artifacts"),
        estop_file=str(tmp_path / "estop.flag"),
        llm_provider="none",
    )
    app = create_app(settings)
    await app.state.container.startup()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Register user 1 & user 2
            await client.post("/api/v1/auth/register", json={"email": "u1@test.dev", "display_name": "U1", "password": "Password!123"})
            await client.post("/api/v1/auth/register", json={"email": "u2@test.dev", "display_name": "U2", "password": "Password!123"})
            t1 = (await client.post("/api/v1/auth/login", json={"email": "u1@test.dev", "password": "Password!123"})).json()["tokens"]["access_token"]
            t2 = (await client.post("/api/v1/auth/login", json={"email": "u2@test.dev", "password": "Password!123"})).json()["tokens"]["access_token"]
            h1 = {"Authorization": f"Bearer {t1}"}
            h2 = {"Authorization": f"Bearer {t2}"}

            # Grant folder scope for user 1 only & index into RAG
            await client.post("/api/v1/security/folder-scopes", headers=h1, json={"path": str(docs_dir), "label": "Docs", "allow_read": True})
            idx = await client.post("/api/v1/rag/index-folder", headers=h1, json={"folder_path": str(docs_dir)})
            assert idx.status_code == 200
            assert idx.json()["indexed_documents"] == 2
            assert idx.json()["chunks_created"] >= 2

            # Dedup check on re-index
            idx2 = await client.post("/api/v1/rag/index-folder", headers=h1, json={"folder_path": str(docs_dir)})
            assert idx2.json()["indexed_documents"] == 0
            assert idx2.json()["skipped_documents"] == 2

            # Query RAG for user 1
            q1 = (await client.post("/api/v1/rag/query", headers=h1, json={"question": "How does email approval work?"})).json()
            assert q1["answer_mode"] == "extractive_rag"
            assert len(q1["citations"]) >= 1
            assert q1["citations"][0]["file_name"] == "architecture_notes.md"

            # User 2 MUST see zero documents (strict tenant isolation)
            q2 = (await client.post("/api/v1/rag/query", headers=h2, json={"question": "email approval"})).json()
            assert q2["answer_mode"] == "empty_index"
            assert q2["citations"] == []

            # Skydive: list windows
            sw = (await client.post("/api/v1/skydive/execute", headers=h1, json={"command": "list windows"})).json()
            assert sw["mode"] == "windows"
            assert "count" in sw["data"]

            # Skydive: RAG routing
            sr = (await client.post("/api/v1/skydive/execute", headers=h1, json={"command": "ask rag vector_db budget"})).json()
            assert sr["mode"] == "rag"
            assert any(c["file_name"] == "budget.csv" for c in sr["data"]["citations"])

            # Verify microservices architecture endpoint returns all 15 services (no 500!)
            arch = await client.get("/api/v1/system/architecture", headers=h1)
            assert arch.status_code == 200, arch.text
            assert len(arch.json()["services"]) == 15

            # Verify live telemetry endpoint
            tel = await client.get("/api/v1/desktop/telemetry", headers=h1)
            assert tel.status_code == 200
            assert tel.json()["cpu_cores"] >= 1

            # Verify 15 specialized agents seeded (including voice_assistant, rag_knowledge, desktop_vision, browser, coding)
            ag_list = (await client.get("/api/v1/agents", headers=h1)).json()
            ag_codes = {a["code"] for a in ag_list}
            assert "voice_assistant" in ag_codes
            assert "rag_knowledge" in ag_codes
            assert "desktop_vision" in ag_codes
            assert "browser" in ag_codes
            assert "coding" in ag_codes
            assert len(ag_codes) == 15

            # Verify new real-time operator APIs end-to-end
            comp = await client.get("/api/v1/companion/status", headers=h1)
            assert comp.status_code == 200
            prov = await client.get("/api/v1/providers/status", headers=h1)
            assert prov.status_code == 200
            assert "providers" in prov.json()
            arts = await client.get("/api/v1/artifacts", headers=h1)
            assert arts.status_code == 200
            tk = await client.post("/api/v1/desktop/takeover", headers=h1, json={"reason": "e2e takeover"})
            assert tk.status_code == 200 and tk.json()["takeover_active"] is True
            hb = await client.post("/api/v1/desktop/hand-back", headers=h1)
            assert hb.status_code == 200 and hb.json()["takeover"]["takeover_active"] is False
            ov = await client.post("/api/v1/desktop/overlays", headers=h1, json={"overlay_type": "circle", "x": 100, "y": 100, "label": "E2E"})
            assert ov.status_code == 200 and ov.json()["created"] is True
            clr = await client.delete("/api/v1/desktop/overlays", headers=h1)
            assert clr.status_code == 200 and clr.json()["cleared"] == 1
            pr = await client.patch("/api/v1/privacy", headers=h1, json={"observation_enabled": False})
            assert pr.status_code == 200 and pr.json()["observation_enabled"] is False
            fr = await client.get("/api/v1/desktop/frame", headers=h1)
            assert fr.status_code == 200 and fr.json()["blocked_by_privacy"] is True
            await client.patch("/api/v1/privacy", headers=h1, json={"observation_enabled": True})

            # Skydive: compound voice command routes through cooperating AI agents!
            es_voice = (
                await client.post(
                    "/api/v1/skydive/execute",
                    headers=h1,
                    json={"command": "Hey Orchestra, please list windows and then check ram."},
                )
            ).json()
            assert len(es_voice["results"]) == 2
            assert es_voice["spoken_reply"]
            trace_agents = [t["agent"] for t in es_voice["agent_trace"]]
            assert "voice_assistant" in trace_agents
            assert "security_policy" in trace_agents
            assert "desktop" in trace_agents
            assert "validation" in trace_agents
            assert len(es_voice["a2a_messages"]) >= 2

            # Skydive: reject un-allowlisted arbitrary shell execution attempt
            denied = await client.post("/api/v1/skydive/execute", headers=h1, json={"command": "open cmd.exe"})
            assert denied.status_code == 403

            # App permission live toggle
            perms = (await client.get("/api/v1/security/app-permissions", headers=h1)).json()
            assert len(perms) >= 8
            tog = await client.patch(f"/api/v1/security/app-permissions/{perms[0]['id']}", headers=h1, json={"allow_input": True})
            assert tog.status_code == 200

            # Skydive: voice kill-switch trips real E-STOP
            es = (await client.post("/api/v1/skydive/execute", headers=h1, json={"command": "emergency stop"})).json()
            assert es["mode"] == "estop"
            assert es["data"]["active"] is True
            await client.post("/api/v1/desktop/emergency-stop/reset", headers=h1, json={"reason": "test done"})
    finally:
        await app.state.container.shutdown()
