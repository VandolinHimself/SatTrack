"""Apply SatTrack's display paint to the original LiveTaiwan GLBs. GPL-2.0.

Run with Python 3.10+ from any directory. The source archive alongside this
file contains the unmodified GLBs, their upstream models and build scripts.
"""
import hashlib
import json
import struct
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Approximate centre of cabin, radius and display window count. Because the
# neutral meshes have no UVs, map the two fuselage sides by projection.
CABINS = {
    "A318": (-3.07, 2, 31), "A319": (-3.05, 2, 34), "A321": (-2.8, 2, 48),
    "A332": (-4.25, 2.85, 60), "A359": (-3.94, 3, 70), "A3ST": (-3.9, 2.85, 0),
    "AT45": (-1.86, 1.42, 16), "B407": (-.38, .76, 3), "B462": (-2, 1.73, 26),
    "B703": (-3.13, 1.87, 48), "B736": (-3.55, 1.89, 33), "B737": (-3.55, 1.89, 36),
    "B739": (-3.57, 1.89, 45), "B748": (-5.2, 3.34, 80), "B753": (-3.4, 1.93, 59),
    "B762": (-4.02, 2.55, 52), "B763": (-4.02, 2.55, 58), "B764": (-4.12, 2.55, 64),
    "B772": (-4.53, 3.12, 63), "B773": (-4.53, 3.12, 78),
    "B788": (-3.72, 2.91, 58), "B789": (-3.72, 2.91, 65),
    "BCS1": (-2.70, 1.75, 31), "BCS3": (-2.65, 1.75, 36), "C421": (-.43, .83, 4),
    "CRJ9": (-1.52, 1.41, 35), "DHC4": (-2.1, 1.55, 8),
    "E170": (-2.4, 1.55, 24), "E75L": (-2.4, 1.55, 27),
    "EC35": (-.52, .85, 3), "GAZL": (-.57, .79, 2), "MD11": (-4.44, 3.05, 68),
    "PA22": (-.12, .57, 2), "PA32": (-.32, .65, 3), "PC12": (-.54, .83, 6),
    "PC21": (-.39, .51, 1), "SR22": (-.11, .63, 2), "T134": (-2.33, 1.51, 27),
}


def paint_texture(code, length, radius, count):
    """Emit a small lossless GLB material atlas. No external images or fonts."""
    white, blue, teal, glass = b"\xf7\xfb\xff", b"\x23\x6b\xc2", b"\x21\xbd\xd3", b"\x08\x25\x41"
    w, h = 1024, 256
    rows = [bytearray(white*w) for _ in range(h)]
    heli = code in ("B407", "EC35", "GAZL")
    small = length < 16

    def rect(x0, y0, x1, y1, color):
        a, b = max(0, int(x0*w)), min(w, int(x1*w))
        if b <= a:
            return
        for row in rows[max(0, int(y0*h)):min(h, int(y1*h))]:
            row[a*3:b*3] = color*(b-a)

    # Put constant swatches in the top and bottom margins of the atlas.
    rect(0, 0, 1, .04, (b"\xb8\xcf\xe9"))
    rect(0, .96, 1, 1, blue)
    rect(0, .92, 1, .96, glass)
    rect(.083, .55, .78, .574, blue)
    rect(.083, .58, .78, .59, teal)
    wind = .07 if heli else .235 if small else .058
    start = .35 if small else .15
    end = .595 if small else .795
    if heli:
        start, end = .21, .435
    # The wraparound windscreen narrows on the upper side of the nose.
    for j in range(h):
        f = (.477-j/h)/(.236 if small else .118)
        if 0 <= f <= 1:
            a = wind + f*(.055 if small else .036)
            b = start - (.032 if small else .023) - .009*f
            rect(a, j/h, b, (j+1)/h, glass)
    if count:
        step = (end-start)/count
        width = step*(.73 if small else .5)
        height = .16 if small else min(.08, .115/radius)
        for i in range(count):
            u = start + (i+.5)*step
            rect(u-width*.5, .435-height*.44, u+width*.5, .435+height*.44, glass)
            rect(u-width*.38, .435-height*.55, u+width*.38, .435+height*.55, glass)
    if code == "B748":
        for i in range(23):
            rect(.078+i*.009, .24, .082+i*.009, .274, glass)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag+data))

    raw = b"".join(b"\x00"+r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def finish(code, data):
    size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20+size])
    binary = bytearray(data[28+size:])
    doc["asset"]["extras"] = {
        "modified": "2026-12-15 by SatTrack. Applied neutral display paint and corrected Bell 407 roll.",
        "source": "/static/aircraft/source/livetaiwan-source.zip",
        "script": "/static/aircraft/source/finish.py",
    }
    if code == "B407":
        doc["nodes"][0]["rotation"] = [0, 0, 1, 0]
    pos = doc["accessors"][0]
    length = pos["max"][2] - pos["min"][2]
    center, radius, count = CABINS[code]
    primitive = doc["meshes"][0]["primitives"][0]
    # One texture and one indexed mesh. Split shared rim vertices where
    # different paint regions meet, to avoid streaks along the entire wing.
    def read(i, fmt):
        a = doc["accessors"][i]
        v = doc["bufferViews"][a["bufferView"]]
        start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        return list(struct.iter_unpack(fmt, binary[start:start+struct.calcsize(fmt)*a["count"]]))

    coords = read(0, "<3f")
    normals = read(1, "<3f")
    colors = read(2, "<4B")
    triangles = [t[0] for t in read(3, "<H")]
    lookup = {}
    vertices = bytearray()
    indices = bytearray()
    for n in range(0, len(triangles), 3):
        tri = triangles[n:n+3]
        x, y, z = (sum(c)/3 for c in zip(*(coords[i] for i in tri)))
        y = -y if code == "B407" else y
        x, y, z = abs(x)/radius, (y-center)/radius, z/length+.5
        if x < .58 and y > .73 and z > .67:
            swatch = .98  # fin
        elif x < 1.075 and -.98 < y < 1.45:
            swatch = None  # cabin
        elif x > 1.5 and y < -.87 and length > 26 and z < .62:
            swatch = .98  # under-wing engines
        elif y > 1.12 and code in ("B407", "EC35", "GAZL"):
            swatch = .94  # rotor
        else:
            swatch = .02  # wings and stabilizers
        for i in tri:
            key = (i, swatch)
            if key not in lookup:
                lookup[key] = len(lookup)
                _, py, pz = coords[i]
                py = -py if code == "B407" else py
                u, v = (.5, swatch) if swatch else (.5+pz/length, min(.89, max(.06, .5-.24*(py-center)/radius)))
                vertices.extend(struct.pack("<6f4B2f", *coords[i], *normals[i], *colors[i], u, v))
            indices.extend(struct.pack("<H", lookup[key]))
    doc["bufferViews"] = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(vertices), "byteStride": 36, "target": 34962},
        {"buffer": 0, "byteOffset": len(vertices), "byteLength": len(indices), "target": 34963},
    ]
    doc["accessors"].append({"bufferView": 0, "componentType": 5126, "type": "VEC2"})
    for a, offset in zip((0, 1, 2, 4), (0, 12, 24, 28)):
        doc["accessors"][a].update(bufferView=0, byteOffset=offset, count=len(lookup))
    doc["accessors"][3].update(bufferView=1, byteOffset=0)
    primitive["attributes"]["TEXCOORD_0"] = 4
    texture = paint_texture(code, length, radius, count)
    binary = vertices + indices + b"\0"*(-len(indices) % 4)
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(texture)})
    binary += texture
    doc["buffers"] = [{"byteLength": len(binary)}]
    doc["images"] = [{"bufferView": 2, "mimeType": "image/png"}]
    doc["textures"] = [{"source": 0}]
    mat = doc["materials"][0]
    mat["doubleSided"] = True
    mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    meta = json.dumps(doc, separators=(",", ":")).encode()
    meta += b" " * (-len(meta) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28+len(meta)+len(binary), len(meta), b"JSON")
            + meta + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


if __name__ == "__main__":
    catalog = json.loads((HERE/"catalog.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(HERE/"livetaiwan-source.zip") as archive:
        for code, spec in catalog.items():
            if spec["source"] != "LiveTaiwan":
                continue
            data = archive.read(spec["original"])
            if hashlib.sha256(data).hexdigest() != spec["sha256"]:
                raise ValueError(f"Unexpected source for {code}")
            (HERE.parent/f"{code}.glb").write_bytes(finish(code, data))
