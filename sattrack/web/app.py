"""FastAPI application for the real-time SatTrack dashboard."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Set

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..kismet_adsb import fetch_adsb, kismet_gui_url
from ..capture import resolve_dry_run, select_backend
from ..config import Config, load_config
from ..live import build_live_scene, build_schedule_snapshot, build_tracks, pass_detail, satellite_now
from ..predict import predict_all
from ..registry import build_registry
from ..status_store import merge_status, read_status
from ..telemetry import Telemetry
from ..tle import data_dir
from ..traffic import TrafficHistory
from .pass_monitor import PassMonitor
from .pass_archive import PassArchive

log = logging.getLogger("sattrack.web")

STATIC_DIR = Path(__file__).parent / "static"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_INDEX_HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
_ARCHIVE_HTML = (STATIC_DIR / "archive.html").read_text(encoding="utf-8")


def _app_title() -> str:
    return f"SatTrack v{__version__}"


def _public_base_url(request: Request) -> str:
    """Absolute site URL for Open Graph tags (respects reverse-proxy headers)."""
    forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if forwarded_host:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        return f"{scheme}://{forwarded_host.split(',')[0].strip()}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _render_index(request: Request) -> str:
    # Refresh script URLs even when static files are updated between PM2 restarts.
    assets = [*STATIC_DIR.glob("js/*.js"), *STATIC_DIR.glob("css/*.css")]
    revision = max((p.stat().st_mtime_ns for p in assets), default=0)
    return (
        _INDEX_HTML.replace("__SITE_URL__", _public_base_url(request))
        .replace("__APP_TITLE__", _app_title())
        .replace("?v=__APP_VERSION__", f"?v={__version__}-{revision}")
        .replace("__APP_VERSION__", __version__)
    )


def _config_summary(config: Config) -> dict:
    return {
        "observer": {
            "name": config.observer.name,
            "lat": config.observer.latitude,
            "lon": config.observer.longitude,
            "elev_m": config.observer.elevation_m,
        },
        "satellites": [
            {
                "name": s.name,
                "norad_id": s.norad_id,
                "freq_mhz": s.freq_mhz,
                "decoder": s.decoder,
                "mode": s.mode,
                "pipeline": s.pipeline,
                "priority": s.priority,
                "enabled": s.enabled,
            }
            for s in config.satellites
        ],
        "dry_run": resolve_dry_run(config),
        "backend": select_backend(config),
        "data_dir": str(data_dir()),
        "kismet": {
            "enabled": config.kismet.enabled,
            "url": config.kismet.url,
            "gui_url": kismet_gui_url(config.kismet) if config.kismet.enabled else None,
        },
    }


class DashboardHub:
    """Single broadcast loop — one payload build per tick, fan-out to all clients."""

    TICK_SECONDS = 1.0
    TRACKS_TTL = 45.0
    SCHEDULE_TTL = 30.0
    TELEMETRY_TTL = 10.0
    ADSB_TTL = 2.0

    def __init__(self, config: Config) -> None:
        self.config = config
        self.config_summary = _config_summary(config)
        self.clients: Set[WebSocket] = set()
        self.latest_json: Optional[str] = None
        self.latest_lean_json: Optional[bytes] = None
        self.latest_payload: Optional[dict] = None
        self._tracks: dict = {}
        self._tracks_version = 0
        self._tracks_at = 0.0
        self._schedule: list = []
        self._next_pass = None
        self._schedule_at = 0.0
        self._telemetry = {"stats": {}, "recent_captures": [], "recent_passes": []}
        self._telemetry_at = 0.0
        self._adsb: dict = {
            "enabled": config.kismet.enabled,
            "online": False,
            "count": 0,
            "raw_devices": 0,
            "aircraft": [],
        }
        self._adsb_at = 0.0
        self.traffic = TrafficHistory(data_dir() / "traffic.db")
        self._adsb_inflight = False
        self._task: Optional[asyncio.Task] = None
        self._build_lock = threading.Lock()
        self._tle_refresh_inflight = False
        # Fast bind: cached TLEs only; network refresh runs in a background thread.
        self.registry = build_registry(self.config, refresh=False)
        self._registry_at = time.monotonic()
        self._schedule_tle_refresh(force=True)

    async def start(self) -> None:
        if self._task is None:
            try:
                text = await asyncio.to_thread(self._build_json_once)
                if text:
                    self.latest_json = text
            except Exception:  # noqa: BLE001
                log.exception("initial dashboard payload failed")
            self._task = asyncio.create_task(self._broadcast_loop())

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        if self.latest_json:
            asyncio.create_task(self._send_ws_text(ws, self.latest_json))

    async def _send_ws_text(self, ws: WebSocket, text: str) -> None:
        try:
            await ws.send_text(text)
        except Exception:  # noqa: BLE001
            self.clients.discard(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def _broadcast_loop(self) -> None:
        while True:
            started = time.monotonic()
            try:
                text = await asyncio.to_thread(self._build_json_once)
                if text:
                    self.latest_json = text
                    dead: list[WebSocket] = []
                    for ws in list(self.clients):
                        try:
                            await ws.send_text(text)
                        except Exception:  # noqa: BLE001
                            dead.append(ws)
                    for ws in dead:
                        self.clients.discard(ws)
            except Exception:  # noqa: BLE001
                log.exception("dashboard broadcast tick failed")
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(0.05, self.TICK_SECONDS - elapsed))

    def _registry_needs_refresh(self) -> bool:
        """Network TLE pull — rate-limited so stale cache never hammers Celestrak."""
        if self._registry_at <= 0:
            return True
        age_h = (time.monotonic() - self._registry_at) / 3600.0
        return age_h >= self.config.prediction.tle_refresh_interval_hours

    def _schedule_tle_refresh(self, *, force: bool = False) -> None:
        """Network TLE pull off the request/broadcast hot path."""
        if not force and not self._registry_needs_refresh():
            return
        if self._tle_refresh_inflight:
            return
        self._tle_refresh_inflight = True

        def _work() -> None:
            try:
                log.info("refreshing TLEs from Celestrak for dashboard ...")
                reg = build_registry(self.config, refresh=True)
                self.registry = reg
                self._registry_at = time.monotonic()
                self._tracks_at = 0.0
                self._schedule_at = 0.0
            except Exception:  # noqa: BLE001
                log.exception("background TLE refresh failed")
            finally:
                self._tle_refresh_inflight = False

        threading.Thread(target=_work, name="sattrack-tle-refresh", daemon=True).start()

    def _refresh_adsb(self, now: float) -> None:
        if self._adsb_inflight or now - self._adsb_at < self.ADSB_TTL:
            return
        # A shared SDR deliberately takes Kismet offline during each pass.
        # Its HTTP timeouts must not stall the orbit and recording feed.
        self._adsb_at = now
        self._adsb_inflight = True

        def _work() -> None:
            try:
                self._adsb = fetch_adsb(self.config)
                self.traffic.record(self._adsb)
            except Exception:
                log.warning("Kismet update failed")
            finally:
                self._adsb_inflight = False

        threading.Thread(target=_work, name="sattrack-adsb", daemon=True).start()

    def _refresh_tracks(self) -> None:
        self._tracks = build_tracks(self.registry)
        self._tracks_version += 1
        self._tracks_at = time.monotonic()

    def _refresh_schedule(self) -> None:
        snap = build_schedule_snapshot(self.config, self.registry)
        self._schedule = snap["schedule"]
        self._next_pass = snap["next_pass"]
        self._schedule_at = time.monotonic()

    def _refresh_telemetry(self) -> None:
        db = data_dir() / "sattrack.db"
        if db.exists():
            with Telemetry(db) as t:
                self._telemetry = {
                    "stats": t.stats(),
                    "recent_captures": [dict(r) for r in t.recent_captures(12)],
                    "recent_passes": t.recent_passes(15),
                }
        else:
            self._telemetry = {
                "stats": {},
                "recent_captures": [],
                "recent_passes": [],
            }
        self._telemetry_at = time.monotonic()

    def _build_payload(self) -> dict:
        now = time.monotonic()
        self._schedule_tle_refresh()
        if now - self._tracks_at >= self.TRACKS_TTL:
            self._refresh_tracks()
        if now - self._schedule_at >= self.SCHEDULE_TTL:
            self._refresh_schedule()
        if now - self._telemetry_at >= self.TELEMETRY_TTL:
            self._refresh_telemetry()
        self._refresh_adsb(now)

        scene = build_live_scene(
            self.config,
            self.registry,
            tracks=self._tracks,
            schedule=self._schedule,
            next_pass=self._next_pass,
            include_tracks=False,
            include_schedule=False,
        )
        watcher = read_status()
        payload = merge_status(scene, watcher)
        payload["tracks"] = self._tracks
        payload["tracks_version"] = self._tracks_version
        payload["schedule"] = self._schedule
        payload["next_pass"] = self._next_pass
        payload["config"] = self.config_summary
        payload["telemetry"] = self._telemetry
        payload["adsb"] = self._adsb
        self.latest_payload = payload
        lean = {k: v for k, v in payload.items() if k != "tracks"}
        self.latest_lean_json = json.dumps(lean, default=str).encode("utf-8")
        return payload

    def _build_json_once(self) -> Optional[str]:
        """Skip overlapping builds — reverse-proxy clients must never pile up."""
        if not self._build_lock.acquire(blocking=False):
            return self.latest_json
        try:
            return json.dumps(self._build_payload(), default=str)
        finally:
            self._build_lock.release()

    def _warmup_payload(self) -> Dict[str, Any]:
        """Instant response — never blocks on network, DB, or Skyfield batch work."""
        satellites = []
        try:
            for entry in self.registry.values():
                satellites.append(satellite_now(entry, self.config))
        except Exception:  # noqa: BLE001
            log.debug("warmup satellite_now failed", exc_info=True)
        watcher = read_status()
        return {
            "observer": self.config_summary["observer"],
            "satellites": satellites,
            "schedule": self._schedule,
            "next_pass": self._next_pass,
            "tracks": self._tracks,
            "tracks_version": self._tracks_version,
            "telemetry": self._telemetry,
            "adsb": self._adsb,
            "config": self.config_summary,
            "watcher": watcher
            if watcher
            else {"phase": "starting", "message": "Dashboard warming up…"},
            "stale": True,
        }

    def instant_snapshot(self) -> Dict[str, Any]:
        """HTTP/poll path must return immediately — no locks, no builds."""
        if self.latest_payload is not None:
            out = dict(self.latest_payload)
            out["stale"] = False
            return out
        if self.latest_json:
            out = json.loads(self.latest_json)
            out["stale"] = False
            return out
        return self._warmup_payload()

    def lean_bytes(self) -> bytes:
        """Pre-encoded poll payload (no tracks) — must not block in the request handler."""
        if self.latest_lean_json:
            return self.latest_lean_json
        warm = self._warmup_payload()
        warm.pop("tracks", None)
        return json.dumps(warm, default=str).encode("utf-8")


def _dashboard_http_response(hub: DashboardHub) -> Response:
    return Response(
        content=hub.lean_bytes(),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "X-SatTrack-Version": __version__,
        },
    )


def create_app(config_path: Optional[str] = None) -> FastAPI:
    config = load_config(config_path)
    app = FastAPI(title="SatTrack Dashboard", version=__version__)
    hub = DashboardHub(config)
    monitor = PassMonitor(config)
    archive = PassArchive(config)

    @app.on_event("startup")
    async def _startup() -> None:
        await hub.start()

    @app.get("/api/health")
    async def health():
        return {
            "ok": True,
            "clients": len(hub.clients),
            "version": __version__,
            "has_live_data": hub.latest_payload is not None,
        }

    @app.get("/api/config")
    async def api_config():
        return hub.config_summary

    @app.get("/api/tracks")
    async def api_tracks():
        # HTTP clients only need the larger orbit arrays when the version changes.
        return JSONResponse({"tracks": hub._tracks, "tracks_version": hub._tracks_version},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/monitor")
    def api_monitor():
        return JSONResponse(monitor.snapshot(), headers={"Cache-Control": "no-store"})

    @app.get("/api/monitor/audio/{capture_id}")
    def api_monitor_audio(capture_id: str, cursor: int = Query(-1, ge=-1)):
        chunk = monitor.audio(capture_id, cursor)
        headers = {"Cache-Control": "private, no-store"}
        if not chunk:
            return Response(status_code=204, headers=headers)
        pcm, rate, end, signal = chunk
        headers.update({"X-Sample-Rate": str(rate), "X-Audio-Cursor": str(end),
                        "X-Audio-Source": "signal" if signal else "radio"})
        return Response(pcm, media_type="application/octet-stream", headers=headers)

    @app.get("/api/monitor/image/{revision}")
    def api_monitor_image(revision: str):
        frame = monitor.image(revision)
        if frame is None:
            raise HTTPException(404, "Frame superseded")
        return Response(frame, media_type="image/jpeg", headers={
            "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        })

    @app.get("/archive")
    def archive_page():
        return HTMLResponse(_ARCHIVE_HTML.replace("__APP_VERSION__", __version__))

    # Plain def handlers run in FastAPI's worker pool, away from the live feed.
    @app.get("/api/archive")
    def archive_list(offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=60),
                     query: str = Query("", max_length=100), replays_only: bool = False):
        return JSONResponse(archive.list_passes(offset, limit, query, replays_only),
                            headers={"Cache-Control": "private, no-store"})

    @app.get("/api/archive/{capture_id}")
    def archive_pass(capture_id: str):
        result = archive.get_pass(capture_id)
        if result is None:
            raise HTTPException(404, "Pass unavailable")
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    @app.get("/api/archive/{capture_id}/{kind}/{index}")
    def archive_image(capture_id: str, kind: str, index: int):
        data = archive.image(capture_id, kind, index)
        if not data:
            raise HTTPException(404, "Image unavailable")
        return Response(data, media_type="image/jpeg", headers={
            "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
        })

    @app.get("/api/dashboard")
    async def api_dashboard():
        """Primary poll endpoint (Cloudflare often wedges on /api/live)."""
        return _dashboard_http_response(hub)

    @app.get("/api/live")
    async def api_live():
        """Deprecated alias — some tunnels block this path; use /api/dashboard."""
        return _dashboard_http_response(hub)

    @app.get("/api/satellite/{name}")
    async def api_satellite(name: str):
        registry = build_registry(config, refresh=False)
        entry = registry.get(name)
        if entry is None:
            raise HTTPException(404, f"Unknown satellite: {name}")
        return satellite_now(entry, config)

    @app.get("/api/pass/{norad_id}/next")
    async def api_next_pass(norad_id: int):
        registry = build_registry(config, refresh=False)
        entry = next((e for e in registry.values() if e.satellite.norad_id == norad_id), None)
        if entry is None:
            raise HTTPException(404, f"No satellite with NORAD {norad_id}")
        passes = predict_all(config, {entry.name: entry}, hours=24)
        if not passes:
            raise HTTPException(404, "No upcoming pass")
        return pass_detail(config, entry, passes[0])

    @app.get("/api/telemetry/stats")
    async def api_stats():
        db = data_dir() / "sattrack.db"
        if not db.exists():
            return {}
        return await asyncio.to_thread(_telemetry_stats, db)

    @app.get("/api/telemetry/captures")
    async def api_captures(limit: int = 20):
        db = data_dir() / "sattrack.db"
        if not db.exists():
            return []
        return await asyncio.to_thread(lambda: _recent_captures(db, limit))

    @app.get("/api/telemetry/doppler/{pass_id}")
    async def api_doppler(pass_id: int):
        db = data_dir() / "sattrack.db"
        if not db.exists():
            return []
        rows = await asyncio.to_thread(lambda: _doppler_rows(db, pass_id))
        if not rows:
            raise HTTPException(404, "No Doppler samples for pass")
        return rows

    @app.get("/api/traffic")
    def traffic_sessions():
        return JSONResponse(hub.traffic.sessions(), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/traffic/activity")
    def traffic_activity(start: int = Query(..., ge=0, le=253402300799000),
                         end: int = Query(..., ge=0, le=253402300799000)):
        return JSONResponse(hub.traffic.activity(start, end), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/traffic/paths")
    def traffic_paths(at: int = Query(..., ge=0, le=253402300799000),
                      after: int = Query(0, ge=0, le=253402300799000)):
        return JSONResponse(hub.traffic.paths(at, after), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/traffic/frames")
    def traffic_frames(start: int = Query(..., ge=0, le=253402300799000)):
        return JSONResponse(hub.traffic.frames(start), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/adsb")
    async def api_adsb():
        return hub._adsb

    @app.websocket("/ws")
    async def websocket_live(ws: WebSocket):
        await hub.connect(ws)
        try:
            while True:
                # Client may send keepalive pings (reverse proxies / browsers).
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            log.debug("websocket closed: %s", exc)
        finally:
            hub.disconnect(ws)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/your-logo.png")
    async def logo():
        path = REPO_ROOT / "your-logo.png"
        if not path.is_file():
            raise HTTPException(404, "Logo not found")
        return FileResponse(path)

    @app.get("/")
    async def index(request: Request):
        return HTMLResponse(_render_index(request), headers={"Cache-Control": "no-cache"})

    return app


def _telemetry_stats(db: Path) -> dict:
    with Telemetry(db) as t:
        return t.stats()


def _recent_captures(db: Path, limit: int) -> list:
    with Telemetry(db) as t:
        return [dict(r) for r in t.recent_captures(min(limit, 100))]


def _doppler_rows(db: Path, pass_id: int) -> list:
    with Telemetry(db) as t:
        return t.doppler_for_pass(pass_id)
