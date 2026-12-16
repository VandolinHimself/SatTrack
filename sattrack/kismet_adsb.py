"""Kismet ADS-B flight map integration.

Polls the same ``/phy/ADSB/map_data`` endpoint Kismet's built-in flight map uses
and normalizes aircraft positions for the SatTrack Cesium dashboard.
"""

from __future__ import annotations

import logging
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Tuple

import requests
from requests import Session

from .aircraft_history import record_sample
from .aircraft_registry import AircraftType, resolve_type
from .capture import consumer_is_up
from .config import Config, KismetCfg

log = logging.getLogger("sattrack.kismet")

MAP_SUFFIXES = (
    "/phy/ADSB/map_data.json",
    "/phy/ADSB/map_data",
)

# Reuse login session + cookies between polls (direct :2501 requires auth).
_HTTP: Optional[Session] = None
_HTTP_KEY: tuple = ()
_AUTH_WARN_TS: float = 0.0

AUTH_HINT = (
    "Kismet or its proxy returned 401 — check kismet.password, kismet.api_key, "
    "KISMET_PASSWORD / KISMET_API_KEY env, or kismet.password_file"
)

LOC_SUBKEYS = (
    "kismet.common.location.last",
    "kismet.common.location.avg_loc",
    "kismet.common.location.max_loc",
    "kismet.common.location.min_loc",
)

# Kismet's FAA airframe category can be useful even without a designator.
# Do not infer engine type, engine count or a specific manufacturer from it.
_AIRFRAME_CLASSES = {
    "glider": "L0-",
    "helicopter / rotorcraft": "H0-",
    "helicopter": "H0-",
    "rotorcraft": "H0-",
    "gyroplane": "G0-",
}


@dataclass
class Aircraft:
    icao: str
    callsign: str
    lat: float
    lon: float
    alt_m: float
    heading: Optional[float] = None
    speed_m_s: Optional[float] = None
    model: Optional[str] = None
    operator: Optional[str] = None
    type_code: Optional[str] = None
    type_source: Optional[str] = None
    type_class: Optional[str] = None
    wake_category: Optional[str] = None
    position_ts: Optional[float] = None
    vertical_speed_m_s: Optional[float] = None
    reception: Optional[dict] = None

    def to_dict(self) -> dict:
        return {
            "icao": self.icao,
            "reception": self.reception,
            "callsign": self.callsign,
            "lat": round(self.lat, 5),
            "lon": round(self.lon, 5),
            "alt_m": round(self.alt_m, 1),
            "alt_ft": round(self.alt_m * 3.28084),
            "position_ts": self.position_ts,
            "vertical_speed_m_s": self.vertical_speed_m_s,
            "heading": round(self.heading, 1) if self.heading is not None else None,
            "speed_m_s": round(self.speed_m_s, 1) if self.speed_m_s is not None else None,
            "speed_kts": round(self.speed_m_s * 1.94384, 1) if self.speed_m_s is not None else None,
            "model": self.model,
            "operator": self.operator,
            "type_code": self.type_code,
            "type_source": self.type_source,
            "type_class": self.type_class,
            "wake_category": self.wake_category,
        }


def _resolve_password(cfg: KismetCfg) -> str:
    if cfg.password:
        return cfg.password
    if cfg.password_file:
        path = Path(cfg.password_file)
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
    return os.environ.get("KISMET_PASSWORD", "")


def _resolve_api_key(cfg: KismetCfg) -> str:
    if cfg.api_key:
        return cfg.api_key
    return os.environ.get("KISMET_API_KEY", "")


class KismetAuthError(PermissionError):
    """Raised when Kismet rejects credentials (HTTP 401)."""


def _session_key(cfg: KismetCfg) -> tuple:
    if cfg.proxy_auth:
        return (cfg.url, "proxy")
    return (cfg.url, cfg.username, _resolve_password(cfg), _resolve_api_key(cfg))


def _http_session(cfg: KismetCfg) -> Session:
    global _HTTP, _HTTP_KEY
    key = _session_key(cfg)
    if _HTTP is None or _HTTP_KEY != key:
        _HTTP = requests.Session()
        _HTTP_KEY = key
    return _HTTP


def _auth_params(cfg: KismetCfg) -> tuple[Optional[tuple[str, str]], dict[str, str]]:
    """Keep credentials in HTTP headers, away from proxy URLs and access logs."""
    if cfg.proxy_auth:
        return None, {}
    cookies: dict[str, str] = {}
    auth: Optional[tuple[str, str]] = None

    api_key = _resolve_api_key(cfg)
    password = _resolve_password(cfg)

    if api_key:
        cookies["KISMET"] = api_key
        return auth, cookies

    if cfg.username:
        auth = (cfg.username, password)

    return auth, cookies


def _parse_json_response(r: requests.Response) -> dict:
    text = (r.text or "").strip()
    if not text:
        raise ValueError(f"empty response from {r.url}")
    if not text.startswith("{") and "json" not in (r.headers.get("content-type") or "").lower():
        raise ValueError(f"non-JSON response from {r.url}: {text[:120]!r}")
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError(f"unexpected JSON type from {r.url}")
    return data


def _dig(obj: Any, *paths: str) -> Any:
    """Read Kismet dotted field names from flat or nested JSON."""
    if not isinstance(obj, dict):
        return None
    for path in paths:
        if path in obj and obj[path] not in (None, ""):
            return obj[path]
        cur: Any = obj
        ok = True
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                ok = False
                break
        if ok and cur not in (None, ""):
            return cur
    return None


def _geopoint_from_block(block: Any) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]:
    """Return lat, lon, alt_m, heading, speed_m_s from a location sub-record."""
    if not isinstance(block, dict):
        return None, None, None, None, None

    gp = block.get("kismet.common.location.geopoint")
    lat = lon = None
    if isinstance(gp, (list, tuple)) and len(gp) >= 2:
        lon, lat = float(gp[0]), float(gp[1])

    if lat is None or lon is None:
        lat = _dig(block, "kismet.common.location.lat")
        lon = _dig(block, "kismet.common.location.lon")
        if lat is not None and lon is not None:
            lat, lon = float(lat), float(lon)

    if (lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180
            or (abs(lat) < 0.01 and abs(lon) < 0.01)):
        return None, None, None, None, None

    alt = _dig(block, "kismet.common.location.alt")
    heading = _dig(block, "kismet.common.location.heading")
    speed = _dig(block, "kismet.common.location.speed")
    return (
        lat,
        lon,
        float(alt) if alt is not None else None,
        float(heading) if heading is not None else None,
        # Kismet converts ADS-B knots to km/h when constructing the GPS record.
        float(speed) / 3.6 if speed is not None else None,
    )


def _location_from_device(dev: dict) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]:
    # New Kismet releases separate the aircraft position from the receiver's.
    # If reported_location exists, never place an aircraft at the receiver.
    prefix = "kismet.device.base."
    has_reported = prefix + "reported_location" in dev or prefix + "reported_location_cloud" in dev
    field = "reported_location" if has_reported else "location"
    loc = dev.get(prefix + field)
    if not isinstance(loc, dict):
        loc = {}

    for subkey in LOC_SUBKEYS:
        lat, lon, alt, heading, speed = _geopoint_from_block(loc.get(subkey))
        if lat is not None:
            return lat, lon, alt, heading, speed

    # Recent track samples (same source Kismet's map uses for trails).
    cloud = dev.get(prefix + field + "_cloud") or loc.get(prefix + field + "_cloud")
    if isinstance(cloud, dict):
        samples = _dig(cloud, "kis.gps.rrd.samples_100") or cloud.get("kis.gps.rrd.samples_100")
        if isinstance(samples, list):
            for sample in reversed(samples):
                if not isinstance(sample, dict):
                    continue
                gp = sample.get("kismet.historic.location.geopoint")
                if isinstance(gp, (list, tuple)) and len(gp) >= 2:
                    lon, lat = float(gp[0]), float(gp[1])
                    if abs(lat) > 0.01 or abs(lon) > 0.01:
                        alt = sample.get("kismet.historic.location.alt")
                        heading = sample.get("kismet.historic.location.heading")
                        speed = sample.get("kismet.historic.location.speed")
                        return (lat, lon, float(alt) if alt is not None else None,
                                float(heading) if heading is not None else None,
                                float(speed) / 3.6 if speed is not None else None)

    return None, None, None, None, None


def _known(value: Any) -> str:
    value = value.strip() if isinstance(value, str) else ""
    return "" if value.lower() in ("unknown", "unknown aircraft", "n/a", "null") else value


def _aircraft_identity(dev: dict) -> tuple[str, AircraftType, str, str]:
    """Shared with the history scanner, where a device may have no GPS fix."""
    adsb = _dig(dev, "adsb.device")
    if not isinstance(adsb, dict):
        adsb = dev
    record = _dig(adsb, "adsb.device.icao_record", "kismet.adsb.icao_record", "icao_record")
    if not isinstance(record, dict):
        record = adsb

    raw = _dig(adsb, "adsb.device.icao", "icao", "hex")
    if raw is None:
        raw = _dig(record, "adsb.icao.icao")
    if isinstance(raw, int):
        raw = f"{raw:06X}"
    address = str(raw or "").strip().upper().removeprefix("0X")
    if re.fullmatch(r"[0-9A-F]{1,6}", address):
        address = address.zfill(6)
    model = _known(_dig(record, "adsb.icao.model", "model"))
    reported = _known(_dig(record, "adsb.icao.type", "type_code", "t"))
    explicit = _known(_dig(adsb, "adsb.device.type_code", "type_code", "t"))
    info = resolve_type(address, explicit or reported, model)
    category = _known(_dig(record, "adsb.icao.atype"))
    if not info.code and category.lower() in _AIRFRAME_CLASSES:
        info = AircraftType(source="kismet", type_class=_AIRFRAME_CLASSES[category.lower()])
    display_model = model or info.name or reported or category
    return address, info, display_model, _known(_dig(record, "adsb.icao.owner", "operator"))


def _parse_device(dev: dict) -> Optional[Aircraft]:
    icao, info, model, operator = _aircraft_identity(dev)
    if not icao:
        key = _dig(dev, "kismet.device.base.key", "kismet.device.base.macaddr")
        if key:
            icao = str(key).split("_")[0][-6:]
    if not icao:
        return None

    adsb = _dig(dev, "adsb.device") or dev
    callsign = _known(_dig(adsb, "adsb.device.callsign", "callsign"))
    if not callsign:
        callsign = str(icao).upper()

    lat, lon, alt_m, heading, speed = _location_from_device(dev)
    if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    if any(v is not None and not math.isfinite(v) for v in (alt_m, heading, speed)):
        return None

    def number(value):
        try:
            n = float(value)
            return n if math.isfinite(n) else None
        except (ValueError, TypeError):
            return None

    # CPR position timestamps are distinct from a later callsign/velocity packet.
    stamp = max(number(adsb.get("adsb.device." + side + "_ts")) or 0
                for side in ("even", "odd"))
    vertical = number(_dig(adsb, "adsb.device.vertical_speed_m_s", "vertical_speed_m_s"))
    if vertical is None:
        fpm = number(_dig(adsb, "adsb.device.vertical_rate_fpm", "vertical_rate_fpm", "baro_rate", "geom_rate"))
        if fpm is not None:
            vertical = fpm * 0.3048 / 60
    base = "kismet.device.base."
    rrd = _dig(dev, base + "packets.rrd")
    bins = _dig(rrd, "kismet.common.rrd.minute_vec")
    end = number(_dig(rrd, "kismet.common.rrd.last_time"))
    reception = {"total": number(_dig(dev, base + "packets.total")),
                 "heard": number(_dig(dev, base + "last_time"))}
    if end and isinstance(bins, list) and len(bins) == 60:
        # Kismet indexes the circular counter by Unix second modulo 60.
        reception["counts"] = [max(0, int(number(bins[t % 60]) or 0))
                               for t in range(int(end) - 59, int(end) + 1)]
        reception["end"] = int(end)
    signal = _dig(dev, base + "signal")
    unit = _dig(signal, "kismet.common.signal.type")
    strength = number(_dig(signal, "kismet.common.signal.last_signal"))
    if unit in ("dbm", "rssi") and strength is not None:
        reception[unit] = strength
    return Aircraft(
        reception=reception,
        icao=str(icao).upper(),
        callsign=callsign,
        lat=lat,
        lon=lon,
        alt_m=float(alt_m or 0),
        heading=heading,
        speed_m_s=speed,
        position_ts=stamp or number(dev.get("kismet.device.base.last_time")),
        vertical_speed_m_s=vertical,
        model=model or None,
        operator=operator or None,
        type_code=info.code,
        type_source=info.source,
        type_class=info.type_class,
        wake_category=info.wake_category,
    )


def _parse_map_payload(payload: dict) -> tuple[List[Aircraft], int]:
    devices = payload.get("kismet.adsb.map.devices")
    if not isinstance(devices, list):
        return [], 0

    out: List[Aircraft] = []
    seen = set()
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        try:
            ac = _parse_device(dev)
        except (TypeError, ValueError, OverflowError):
            # A single malformed position must not blank the entire map.
            continue
        if ac is None or ac.icao in seen:
            continue
        seen.add(ac.icao)
        out.append(ac)
    return out, len(devices)


def _fetch_map(url: str, cfg: KismetCfg, timeout: float) -> dict:
    session = _http_session(cfg)
    auth, cookies = _auth_params(cfg)
    headers = {"Accept": "application/json"}

    paths = [cfg.map_data_path] if cfg.map_data_path else []
    paths.extend(p for p in MAP_SUFFIXES if p not in paths)

    # A reverse proxy may expose the ADS-B route without /system/status.
    # The same HTTP Basic credentials or API cookie work on the map itself.
    last_err: Optional[Exception] = None
    for path in paths:
        target = url.rstrip("/") + "/" + path.lstrip("/")
        try:
            r = session.get(
                target,
                auth=auth,
                cookies=cookies or None,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
            )
            if r.status_code == 401:
                raise KismetAuthError(AUTH_HINT)
            if r.is_redirect:
                raise KismetAuthError("Kismet proxy redirected the map request. Check the configured URL and login.")
            r.raise_for_status()
            data = _parse_json_response(r)
            log.debug("kismet map ok %s (%d bytes)", target, len(r.content))
            return data
        except KismetAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            log.debug("kismet map request failed: %s", type(exc).__name__)

    if last_err:
        raise last_err
    return {}


def kismet_gui_url(cfg: KismetCfg) -> str:
    base = cfg.url.rstrip("/")
    return f"{base}/#adsb.adsb_map"


def fetch_adsb(config: Config) -> dict:
    """Live ADS-B snapshot for the web dashboard."""
    cfg = config.kismet
    if not cfg.enabled or not cfg.url:
        return {
            "enabled": False,
            "online": False,
            "service_up": None,
            "count": 0,
            "raw_devices": 0,
            "aircraft": [],
            "gui_url": None,
        }

    service_up = (
        consumer_is_up(config, timeout=2.0)
        if config.sdr_sharing.status_command
        else None
    )
    now = datetime.now(timezone.utc).isoformat()
    gui = kismet_gui_url(cfg)

    try:
        payload = _fetch_map(cfg.url, cfg, cfg.timeout_seconds)
        aircraft, raw_count = _parse_map_payload(payload)
        record_sample(a.type_code for a in aircraft)
        return {
            "enabled": True,
            "online": True,
            "service_up": service_up,
            "count": len(aircraft),
            "raw_devices": raw_count,
            "aircraft": [a.to_dict() for a in aircraft],
            "type_attribution": "Mictronics Aircraft Database · ODC-By 1.0",
            "gui_url": gui,
            "updated_at": now,
            "error": None,
        }
    except KismetAuthError as exc:
        global _AUTH_WARN_TS
        now_ts = time.monotonic()
        if now_ts - _AUTH_WARN_TS > 60:
            log.warning("kismet adsb auth: %s", exc)
            _AUTH_WARN_TS = now_ts
        return {
            "enabled": True,
            "online": False,
            "service_up": service_up,
            "count": 0,
            "raw_devices": 0,
            "aircraft": [],
            "gui_url": gui,
            "updated_at": now,
            "error": str(exc),
            "auth_required": True,
        }
    except Exception as exc:  # noqa: BLE001
        # Requests exception messages may contain Kismet query credentials.
        log.debug("kismet adsb fetch: %s", type(exc).__name__)
        return {
            "enabled": True,
            "online": False,
            "service_up": service_up,
            "count": 0,
            "raw_devices": 0,
            "aircraft": [],
            "gui_url": gui,
            "updated_at": now,
            "error": f"Map feed unavailable ({type(exc).__name__})",
        }
