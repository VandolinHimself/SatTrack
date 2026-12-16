"""Browse completed, decoded passes. No client-supplied paths reach the filesystem."""
from __future__ import annotations

import io
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from ..capture import _slug
from ..pass_image import PREVIEW, _dimensions, _MAX_IMAGE_BYTES, _FRAME_NAME, image_files, preview_rgb
from ..status_store import read_status
from .pass_monitor import _CAPTURE

_DIAGNOSTIC = re.compile(
    r"(?:^|[_ .-])(constellation|spectrum|plot|waterfall|histogram|graph|thumbnail|thumb|fft|snr|logo)(?:$|[_ .-])",
    re.I,
)
_BAD_IMAGE = (OSError, SyntaxError, ValueError, Image.DecompressionBombError)


class PassArchive:
    def __init__(self, config):
        self.root = config.resolve_output_dir().resolve()
        self.roots = [self.root]
        if config.capture.recovered_dir:
            other = Path(config.capture.recovered_dir)
            if not other.is_absolute() and config.path:
                other = config.path.parent / other
            if other.is_dir() and not other.is_symlink() and other.resolve() != self.root:
                self.roots.append(other.resolve())
        self.names = {_slug(s.name): s for s in config.satellites}
        self._lock = threading.Lock()
        self._items = {}
        self._next = 0

    @staticmethod
    def _active():
        status = read_status() or {}
        if status.get("phase") in ("recording", "decoding"):
            return status.get("capture_id") or (status.get("active_pass") or {}).get("aos")

    def _inspect(self, folder, match):
        if (folder.is_symlink() or not folder.is_dir() or folder.resolve().parent not in self.roots
                or (folder / "decoded_DRYRUN.txt").exists()):
            return None
        sat = self.names.get(match["name"])
        if sat and sat.decoder not in ("satdump", "sstv", "noaa_apt"):
            return None
        start = datetime.strptime(match["stamp"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        products, previews = [], []
        for path in image_files(folder):
            if _DIAGNOSTIC.search(path.stem):
                continue
            try:
                st = path.stat()
                if not 0 < st.st_size <= _MAX_IMAGE_BYTES:
                    continue
                w, h = _dimensions(path, st.st_size, st.st_mtime_ns)
                composite = any(x in path.stem.lower() for x in ("rgb", "composite", "natural", "false_color"))
                bucket = previews if path.name == PREVIEW else products
                bucket.append(((composite, w*h, st.st_mtime_ns), path, w, h))
            except _BAD_IMAGE:
                continue
        if not products:
            products = previews
        if not products:
            return None
        products.sort(reverse=True)
        replay = folder / ".replay"
        frames = []
        if replay.is_dir() and not replay.is_symlink() and replay.resolve().parent == folder:
            frames = sorted(p for p in replay.iterdir() if _FRAME_NAME.fullmatch(p.name)
                            and not p.is_symlink() and p.is_file())[:160]
        info = dict(id=folder.name, aos=start.isoformat(), satellite=sat.name if sat else match["name"].replace("_", " "),
                    max_elevation_deg=int(folder.name.rsplit("_", 1)[1][:-3]),
                    freq_mhz=sat.freq_mhz if sat else None, decoder=sat.decoder if sat else None,
                    partial=products[0][1].name in (PREVIEW, "meteor_partial.png"),
                    noisy=products[0][1].stem.endswith("_unverified"),
                    frame_count=len(frames), image_count=len(products),
                    revision=str(products[0][0][2]))
        return info, products, frames

    def _catalog(self):
        active = self._active()
        with self._lock:
            if time.monotonic() >= self._next or active != getattr(self, "_last_active", None):
                items = {}
                for root in self.roots:
                    if not root.is_dir() or root.is_symlink():
                        continue
                    for folder in root.iterdir():
                        match = _CAPTURE.fullmatch(folder.name)
                        if not match or folder.name == active or folder.name in items:
                            continue
                        try:
                            item = self._inspect(folder, match)
                            if item and item[0]["aos"] != active:
                                items[folder.name] = item
                        except _BAD_IMAGE:
                            continue
                self._items = dict(sorted(items.items(), reverse=True))
                self._last_active = active
                self._next = time.monotonic() + 20
            return self._items

    def list_passes(self, offset=0, limit=24, query="", replays_only=False):
        rows = [info for info, _, _ in self._catalog().values()
                if (not replays_only or info["frame_count"])
                and query.strip().casefold() in (info["satellite"] + " " + info["aos"]).casefold()]
        return dict(total=len(rows), offset=offset, limit=limit, items=rows[offset:offset+limit])

    def get_pass(self, capture_id):
        entry = self._catalog().get(capture_id)
        if not entry:
            return None
        info, products, frames = entry
        return dict(info, products=[dict(index=i, label=p.stem, width=w, height=h)
                                    for i, (_, p, w, h) in enumerate(products)],
                    frames=[dict(index=i, elapsed_ms=int(p.stem)) for i, p in enumerate(frames)])

    def image(self, capture_id, kind, index):
        entry = self._catalog().get(capture_id)
        if not entry or index < 0 or kind not in ("thumb", "frame", "product"):
            return None
        try:
            path = entry[2][index] if kind == "frame" else entry[1][index][1]
            # Recheck after indexing in case a folder has since been replaced.
            if (path.is_symlink() or path.resolve() != path or not path.is_file()
                    or not any(path.is_relative_to(root / capture_id) for root in self.roots)
                    or path.stat().st_size > _MAX_IMAGE_BYTES):
                return None
            side = {"thumb": 256, "frame": 1152, "product": 4096}[kind]
            with Image.open(path) as source:
                buf = io.BytesIO()
                preview_rgb(source, (side, side)).save(buf, "JPEG", quality=92)
                return buf.getvalue()
        except (IndexError, *_BAD_IMAGE):
            return None
