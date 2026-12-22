"""Standalone Windows Desktop Automation Companion Service (127.0.0.1:8006).

Provides:
- Authenticated local pairing (6-digit code -> desktop service token)
- Adaptive live frame streaming over WebSocket (/ws/stream) with change detection
- Multi-monitor enumeration, cursor control, drag-and-drop, window geometry
- Automatic user mouse/keyboard takeover detection & hand-back
- Non-blocking transparent overlay annotation feed
- Honest interactive-desktop detection (never fabricates frames or actions)
"""

from __future__ import annotations

import asyncio
import json

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from packages.core.config import get_settings
from packages.core.estop import EmergencyStopController
from services.desktop_automation_service.realtime import PairingManager
from services.desktop_automation_service.service import DesktopAutomationService

settings = get_settings()
estop = EmergencyStopController(settings.estop_file)
desktop_svc = DesktopAutomationService(estop, settings.artifacts_dir)
_expected_token = settings.resolve_desktop_token()
pairing = PairingManager(_expected_token)

app = FastAPI(title="ORCHESTRA AI — Windows Desktop Companion", version="0.2.0")


def verify_service_token(x_desktop_service_token: str = Header(default="")) -> None:
    if not x_desktop_service_token or x_desktop_service_token != _expected_token:
        raise HTTPException(status_code=401, detail="Invalid desktop service token.")


class EstopRequest(BaseModel):
    reason: str = "Operator triggered emergency stop"
    actor: str = "desktop-companion"


class PairExchangeReq(BaseModel):
    code: str
    client_name: str = "orchestra-ui"


class OverlayReq(BaseModel):
    overlay_type: str = "highlight"
    x: int = 100
    y: int = 100
    width: int = 120
    height: int = 44
    to_x: int | None = None
    to_y: int | None = None
    label: str = ""
    color: str | None = None
    ttl_seconds: float | None = None


@app.get("/health/live")
async def live() -> dict:
    return {"status": "ok", "service": "desktop_automation_companion", "version": "0.2.0"}


@app.get("/health/ready")
async def ready() -> dict:
    return {"status": "ok", "service": "desktop_automation_companion", **desktop_svc.system_status()}


# --- Local Pairing ---
@app.post("/api/v1/companion/pair/code", dependencies=[Depends(verify_service_token)])
async def create_pairing_code() -> dict:
    return pairing.generate_code()


@app.post("/api/v1/companion/pair/exchange")
async def exchange_pairing_code(body: PairExchangeReq) -> dict:
    res = pairing.pair(code=body.code, client_name=body.client_name)
    if res is None:
        raise HTTPException(status_code=401, detail="Invalid or expired pairing code.")
    return res


@app.get("/api/v1/companion/clients", dependencies=[Depends(verify_service_token)])
async def list_paired_clients() -> list[dict]:
    return pairing.list_paired()


# --- Observation & Context ---
@app.get("/api/v1/desktop/status", dependencies=[Depends(verify_service_token)])
async def status() -> dict:
    return desktop_svc.system_status()


@app.get("/api/v1/desktop/monitors", dependencies=[Depends(verify_service_token)])
async def monitors() -> list[dict]:
    return desktop_svc.list_monitors()


@app.get("/api/v1/desktop/windows", dependencies=[Depends(verify_service_token)])
async def windows() -> dict:
    return desktop_svc.list_windows()


@app.get("/api/v1/desktop/context", dependencies=[Depends(verify_service_token)])
async def screen_context() -> dict:
    return desktop_svc.get_screen_context()


@app.get("/api/v1/desktop/frame", dependencies=[Depends(verify_service_token)])
async def single_frame(
    display_index: int = Query(default=0, ge=0),
    max_width: int = Query(default=960, ge=320, le=1600),
    quality: int = Query(default=75, ge=10, le=100),
    skip_unchanged: bool = Query(default=False),
) -> dict:
    return desktop_svc.capture_frame(
        display_index=display_index,
        max_width=max_width,
        quality=quality,
        skip_unchanged=skip_unchanged,
    )


# --- Takeover & Control ---
@app.post("/api/v1/desktop/takeover", dependencies=[Depends(verify_service_token)])
async def engage_takeover(body: EstopRequest) -> dict:
    return desktop_svc.takeover.engage_manual(body.reason)


@app.post("/api/v1/desktop/hand-back", dependencies=[Depends(verify_service_token)])
async def hand_back_control() -> dict:
    return {"takeover": desktop_svc.takeover.hand_back(), "screen_context": desktop_svc.get_screen_context()}


# --- Visual Overlays ---
@app.get("/api/v1/desktop/overlays", dependencies=[Depends(verify_service_token)])
async def list_overlays() -> dict:
    return {"config": desktop_svc.overlays.config(), "items": desktop_svc.overlays.list_active()}


@app.post("/api/v1/desktop/overlays", dependencies=[Depends(verify_service_token)])
async def create_overlay(body: OverlayReq) -> dict:
    item = desktop_svc.overlays.add(**body.model_dump())
    return {"created": item is not None, "overlay": item}


@app.delete("/api/v1/desktop/overlays", dependencies=[Depends(verify_service_token)])
async def clear_overlays() -> dict:
    return {"cleared": desktop_svc.overlays.clear()}


# --- Emergency Stop ---
@app.post("/api/v1/desktop/emergency-stop", dependencies=[Depends(verify_service_token)])
async def trigger_estop(body: EstopRequest) -> dict:
    return estop.trigger(body.reason, body.actor)


@app.post("/api/v1/desktop/emergency-stop/reset", dependencies=[Depends(verify_service_token)])
async def reset_estop(body: EstopRequest) -> dict:
    return estop.reset(body.reason, body.actor)


# --- Real-time Adaptive Frame Stream WebSocket ---
@app.websocket("/ws/stream")
async def stream_desktop(
    ws: WebSocket,
    token: str = Query(default=""),
    fps: float = Query(default=1.5, ge=0.2, le=6.0),
    quality: int = Query(default=68, ge=15, le=100),
    display_index: int = Query(default=0, ge=0),
):
    if not token or token != _expected_token:
        await ws.close(code=1008)
        return
    await ws.accept()
    interval = max(0.16, min(5.0, 1.0 / fps))
    paused = False
    try:
        while True:
            # Handle optional control messages without blocking the stream
            try:
                raw_msg = await asyncio.wait_for(ws.receive_text(), timeout=0.01)
                msg = json.loads(raw_msg)
                if "paused" in msg:
                    paused = bool(msg["paused"])
                if "fps" in msg:
                    interval = max(0.16, min(5.0, 1.0 / max(0.2, min(6.0, float(msg["fps"])))))
                if "quality" in msg:
                    quality = max(15, min(100, int(msg["quality"])))
                if "display_index" in msg:
                    display_index = max(0, int(msg["display_index"]))
            except asyncio.TimeoutError:
                pass
            except Exception:
                pass

            desktop_svc.takeover.check_user_interference()
            if paused:
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "status",
                            "paused": True,
                            "takeover": desktop_svc.takeover.status(),
                            "overlays": desktop_svc.overlays.list_active(),
                        }
                    )
                )
            else:
                frame = await asyncio.to_thread(
                    desktop_svc.capture_frame,
                    display_index=display_index,
                    max_width=960,
                    quality=quality,
                    skip_unchanged=True,
                )
                frame["type"] = "frame"
                frame["takeover"] = desktop_svc.takeover.status()
                frame["overlays"] = desktop_svc.overlays.list_active()
                await ws.send_text(json.dumps(frame))
            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        return
    except Exception:
        return
