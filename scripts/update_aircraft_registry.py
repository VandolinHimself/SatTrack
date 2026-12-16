"""Refresh SatTrack's offline ICAO index from the Mictronics public data export."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import re
import tempfile
import urllib.request
import zipfile
from pathlib import Path


URL = "https://raw.githubusercontent.com/Mictronics/aircraft-database/main/indexedDB.zip"
DATA = Path(__file__).resolve().parents[1] / "sattrack" / "data"


def build(archive: bytes, output: Path = DATA) -> None:
    """Store just the type descriptions and a sorted index of address/type pairs."""
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        license_text = zf.read("LICENSE")
        if b"ODC Attribution License" not in license_text:
            raise ValueError("Changed aircraft data license. Review it before updating.")
        version = json.loads(zf.read("dbversion.json"))["version"]
        types = json.loads(zf.read("types.json"))
        aircraft = json.loads(zf.read("aircrafts.json"))

    if not all(re.fullmatch(r"[A-Z0-9]{2,4}", k) and len(row) == 3
               and all(isinstance(v, str) for v in row) for k, row in types.items()):
        raise ValueError("Unexpected designator or type record")

    # Seven bytes per record. The code is stored directly, so a partial update
    # cannot silently change an address into an unrelated type by index.
    index = bytearray()
    for address, fields in sorted(aircraft.items()):
        code = fields[1]
        if not code:
            continue
        if code not in types or not re.fullmatch(r"[0-9A-F]{6}", address):
            raise ValueError("Unexpected aircraft record")
        index.extend(bytes.fromhex(address) + code.encode("ascii").ljust(4))
    if len(types) < 2000 or len(index) < 7 * 300_000:
        raise ValueError("Incomplete aircraft data export")

    attribution = (
        "Contains information from the Mictronics Aircraft Database, made available\n"
        "under the Open Data Commons Attribution License (ODC-By) 1.0.\n"
        "https://github.com/Mictronics/aircraft-database\n"
        "https://opendatacommons.org/licenses/by/1-0/\n\n"
        f"Source export {version} from {URL}\n"
        f"SHA-256 {hashlib.sha256(archive).hexdigest()}\n\n"
        f"SatTrack retains {len(types):,} type descriptions and {len(index) // 7:,} "
        "address-to-type mappings.\n"
        "Only aircraft with a known type are indexed. No registration or owner fields\n"
        "are retained. Refresh with python scripts/update_aircraft_registry.py and\n"
        "restart the dashboard to reload the index.\n"
    )
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        folder = Path(tmp)
        (folder / "aircraft_types.json").write_text(
            json.dumps(types, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        (folder / "aircraft_types.idx.gz").write_bytes(gzip.compress(index, mtime=0))
        (folder / "AIRCRAFT-LICENSE.txt").write_bytes(license_text)
        (folder / "AIRCRAFT-SOURCE.txt").write_text(attribution, encoding="utf-8")
        for source in folder.iterdir():
            source.replace(output / source.name)
    print(attribution)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a local indexedDB.zip export")
    args = parser.parse_args()
    if args.archive:
        archive = args.archive.read_bytes()
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            archive = response.read()
    build(archive)


if __name__ == "__main__":
    main()
