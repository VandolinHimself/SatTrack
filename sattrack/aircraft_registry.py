"""Resolve Mode S addresses and Kismet model names locally, without tracking requests."""

from __future__ import annotations

import gzip
import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

log = logging.getLogger("sattrack.aircraft")
DATA = Path(__file__).with_name("data")
ROW_SIZE = 7  # Three big-endian address bytes, then four ASCII bytes (space-padded).


@lru_cache(maxsize=1)
def type_catalog() -> dict:
    try:
        return json.loads((DATA / "aircraft_types.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Aircraft type descriptions unavailable: %s", exc)
        return {}


@lru_cache(maxsize=1)
def _address_index() -> bytes:
    try:
        with gzip.open(DATA / "aircraft_types.idx.gz", "rb") as f:
            index = f.read()
        if len(index) % ROW_SIZE:
            raise ValueError("Truncated aircraft address index")
        return index
    except (OSError, EOFError, ValueError) as exc:
        log.warning("Aircraft address index unavailable: %s", exc)
        return b""


@lru_cache(maxsize=4096)
def address_type(address: str) -> Optional[str]:
    """Binary search the ~3 MB immutable index, avoiding a 440k-entry dict."""
    if not re.fullmatch(r"[0-9a-fA-F]{6}", address):
        return None
    key = bytes.fromhex(address)
    index = _address_index()
    low, high = 0, len(index) // ROW_SIZE
    while low < high:
        mid = (low + high) // 2
        offset = mid * ROW_SIZE
        hit = index[offset:offset + 3]
        if key == hit:
            return index[offset + 3:offset + ROW_SIZE].decode("ascii").rstrip()
        if key < hit:
            high = mid
        else:
            low = mid + 1
    return None


def _compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


@lru_cache(maxsize=1)
def _model_names() -> dict:
    aliases = {}
    for code, (name, _, _) in type_catalog().items():
        if name:
            key = _compact(name)
            aliases[key] = code if key not in aliases else None
    return aliases


# Many Kismet releases put a manufacturer's variant in adsb.icao.type.
# Keep unambiguous family-specific aliases for aircraft absent from the index.
_ALIASES = (
    (r"737(?:MAX)?10", "B3XM"),
    (r"737(?:MAX)?([789])(?:MAX|200)?", r"B3\1M"),
    (r"737([2-9])[A-Z0-9]{2}(?:ER|F|BCF|WL)?", r"B73\1"),
    (r"7478(?:F|I)?", "B748"),
    (r"7474[A-Z0-9]{2}(?:F|ER|ERF|BCF)?", "B744"),
    (r"7([56])7([234])[A-Z0-9]{2}(?:F|ER|ERF|PF|BDSF)?", r"B7\1\2"),
    (r"7773[A-Z0-9]{2}ER", "B77W"),
    (r"777(?:2[A-Z0-9]{2}LR|F[A-Z0-9]{0,2})", "B77L"),
    (r"777([23])[A-Z0-9]{2}(?:ER)?", r"B77\1"),
    (r"787([89])(?:DREAMLINER)?", r"B78\1"),
    (r"78710(?:DREAMLINER)?", "B78X"),
    (r"A3(19|20|21)(?:NEO|[0-9]{3}N[A-Z]*)", r"A\1N"),
    (r"A3(18|19|20|21)(?:[0-9]{3}|CEO)?", r"A3\1"),
    (r"A330([2389])[0-9]{2}(?:F|P2F)?", r"A33\1"),
    (r"A3509[0-9]{2}", "A359"),
    (r"A35010[0-9]{2}", "A35K"),
    (r"A3808[0-9]{2}", "A388"),
    (r"A300F?46[0-9]{2}R?", "A306"),
    (r"ERJ170200(?:LL|LONGWING)", "E75L"),
    (r"ERJ170200SHORTWING", "E75S"),
    (r"ERJ170100[A-Z]*", "E170"),
    (r"ERJ190100[A-Z]*", "E190"),
    (r"ERJ190200[A-Z]*", "E195"),
    (r"EMB120(?:ER|RT|FC)?", "E120"),
    (r"(?:CL6002B19|CRJ200)", "CRJ2"),
    (r"(?:CL6002C10|CRJ700)", "CRJ7"),
    (r"(?:CL6002D24|CRJ900)", "CRJ9"),
    (r"(?:CL6002E25|CRJ1000)", "CRJX"),
    (r"(?:SAABAB)?SAAB340[AB]?", "SF34"),
    (r"(?:DASSAULT(?:BREGUET)?)?FALCON20(?:0|[A-Z])?", "FA20"),
    (r"PC12(?:47E?|45)?", "PC12"),
    (r"(?:CESSNA|C)(150|152|172|182|206|208|210|310)[A-Z]?", r"C\1"),
    (r"(?:CIRRUS(?:DESIGNCORP)?)?SR(20|22)", r"SR\1"),
    (r"(?:TEXTRONAVIATIONINC|CESSNA)680A", "C68A"),
    (r"(?:ROBINSON(?:HELICOPTERCO)?)?R(22|44|66)(?:II)?", r"R\1"),
)


@lru_cache(maxsize=1024)
def model_type(model: str) -> Optional[str]:
    name = _compact(model)
    exact = _model_names().get(name)
    if exact:
        return exact
    name = re.sub(r"^(?:BOEING|AIRBUS(?:INDUSTRIE)?|EMBRAER(?:SA)?|BOMBARDIER(?:INC)?|PILATUS(?:AIRCRAFTLTD)?)", "", name)
    for pattern, replacement in _ALIASES:
        match = re.fullmatch(pattern, name)
        if match:
            code = match.expand(replacement)
            return code if code in type_catalog() else None
    return None


@dataclass(frozen=True)
class AircraftType:
    code: Optional[str] = None
    source: Optional[str] = None
    name: Optional[str] = None
    type_class: Optional[str] = None
    wake_category: Optional[str] = None


def resolve_type(address: str, reported: str = "", model: str = "") -> AircraftType:
    """Trust explicit designators first. Never guess from callsigns or airlines."""
    catalog = type_catalog()
    code = None
    for value in (reported, model):
        candidate = value.strip().upper()
        if candidate in catalog and candidate != "ZZZZ":
            code, source = candidate, "kismet"
            break
    if not code:
        code, source = address_type(address), "mictronics"
    if not code or code == "ZZZZ":
        code, source = model_type(model) or model_type(reported), "model"
    if not code:
        return AircraftType()
    name, type_class, wake = catalog.get(code, (None, None, None))
    return AircraftType(code, source, name or None, type_class, wake if wake != "-" else None)
