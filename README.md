# ORCHESTRA AI — Enterprise Autonomous Desktop Intelligence Platform

Multi-agent Windows 10/11 desktop intelligence and automation platform implementing Clean Architecture, 14 logical backend service boundaries, zero-trust security, tamper-evident audit logging, human-in-the-loop governance, real document generation (`.xlsx` / `.docx` / `.eml`), real Win32 window inspection & Explorer launch, and an Electron + React + TypeScript Command Center with all 14 enterprise screens.

## Architecture Documentation
- [01-system-architecture.md](docs/architecture/01-system-architecture.md)
- [02-service-boundaries-and-contracts.md](docs/architecture/02-service-boundaries-and-contracts.md)
- [03-database-and-memory-schema.md](docs/architecture/03-database-and-memory-schema.md)
- [04-security-threat-model.md](docs/architecture/04-security-threat-model.md)
- [05-implementation-roadmap.md](docs/architecture/05-implementation-roadmap.md)

## Quick Start (Windows Native Dev Mode)

```powershell
# 1. Copy environment template (optional; local defaults work out of the box)
Copy-Item .env.example .env

# 2. Install Python dependencies (using pinned Python 3.11 .venv)
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# 3. Run full automated test suite (unit + security + Milestone 1 E2E)
.\.venv\Scripts\python.exe -m pytest tests/unit tests/security tests/e2e -v

# 4. Install frontend dependencies & build
npm install --prefix apps/desktop_client
npm run build --prefix apps/desktop_client

# 5. Launch API Gateway + Frontend UI
.\scripts\dev-local.ps1
```

## Production Stack (Docker Compose)
```powershell
docker compose -f infrastructure/docker-compose.yml up -d
```

## Explicit External Dependencies & Honest Status
- **Live LLM Planning**: Optional. Set `ORCHESTRA_LLM_PROVIDER` (`openai` | `anthropic` | `gemini` | `ollama`) and matching API key in `.env`. Without credentials, `ConfigurableLLMProvider` raises `LLM_CREDENTIALS_REQUIRED` (never fabricates fake AI responses), and the planner transparently reports `planner_mode: "deterministic_structured"`.
- **Outbound Email Sending**: `email.send` is hard-coded minimum `HIGH` risk and always pauses for human approval. Actual sending requires `ORCHESTRA_SMTP_HOST` and `ORCHESTRA_SMTP_FROM` in `.env`. Without SMTP configured, the platform honestly preserves the `.eml` draft and reports `SMTP_NOT_CONFIGURED`.
- **Enhanced Windows UIA / CV / OCR**: Win32 window enumeration (`ctypes`), sensitive dialog detection, Explorer launch, and persistent E-STOP work out of the box. Optional packages (`pywinauto`, `mss`, `pillow`, `opencv-python-headless`) are listed in `requirements-windows.txt`.
- **Electron Shell**: `apps/desktop_client/electron/main.cjs` and `preload.cjs` provide native Windows desktop framing and folder-picker IPC. Install Electron (`npm install -D electron --prefix apps/desktop_client`) to launch the native desktop window.
