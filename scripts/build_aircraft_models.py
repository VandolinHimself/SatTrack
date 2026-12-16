"""Build SatTrack's original display models with just the Python standard library.

Distances are metres. +X is starboard, +Y up, -Z forward. The models are
visual approximations, including airfoils, engines, cabin layouts and paint.
No FlightGear geometry is read or modified here.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path


OUTPUT = Path(__file__).resolve().parents[1] / "sattrack/web/static/aircraft"
WHITE = (235, 243, 255)
WING = (179, 198, 221)
METAL = (125, 148, 170)
BLUE = (13, 94, 203)
AQUA = (59, 207, 228)
GLASS = (12, 37, 64)
BLACK = (16, 24, 36)


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w-z*v, z*u-x*w, x*v-y*u


def delta(a, b):
    return tuple(x-y for x, y in zip(a, b))


def unit(p):
    n = math.hypot(*p)
    return tuple(x/n for x in p) if n else (0, 1, 0)


class Mesh:
    """Join swept rings into indexed strips, with smooth normals within each strip."""

    def __init__(self):
        self.vertices = []
        self.indices = []

    def strip(self, rows, color, closed=True):
        start = len(self.vertices)
        width = len(rows[0])
        for i, row in enumerate(rows):
            for j, point in enumerate(row):
                before = row[j-1] if closed or j else point
                after = row[(j+1) % width] if closed or j+1 < width else point
                tangent = delta(after, before)
                axis = delta(rows[min(i+1, len(rows)-1)][j], rows[max(0, i-1)][j])
                normal = unit(cross(tangent, axis))
                self.vertices.append((*point, *normal, *color, 255))
                if i and (j or closed):
                    b = start + i*width + j
                    a = start + i*width + ((j-1) % width)
                    self.indices.extend((a-width, b-width, b, a-width, b, a))

    def lathe(self, x, y, profile, color, count=20):
        rings = []
        for z, radius in profile:
            rings.append([(x + radius*math.cos(i*math.tau/count),
                           y + radius*math.sin(i*math.tau/count), z)
                          for i in range(count)])
        self.strip(rings, color)

    def write(self, code, output=OUTPUT, generator="build_aircraft_models.py"):
        # Interleaved position, normal and normalized linear RGBA, one draw call.
        buf = b"".join(struct.pack("<6f4B", *v[:6],
                                   *(round(255*(c/255)**2.2) for c in v[6:]))
                       for v in self.vertices)
        idx = struct.pack(f"<{len(self.indices)}H", *self.indices)
        bounds = list(zip(*self.vertices))[:3]
        raw = {
            "asset": {"version": "2.0", "generator": "SatTrack " + generator},
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": code, "mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2},
                                         "indices": 3, "material": 0}]}],
            "materials": [{"doubleSided": True, "pbrMetallicRoughness":
                           {"roughnessFactor": 0.51, "metallicFactor": 0.08}}],
            "accessors": [
                {"componentType": 5126, "count": len(self.vertices), "type": "VEC3",
                 "bufferView": 0, "min": list(map(min, bounds)), "max": list(map(max, bounds))},
                {"componentType": 5126, "count": len(self.vertices), "type": "VEC3",
                 "bufferView": 0, "byteOffset": 12},
                {"componentType": 5121, "count": len(self.vertices), "type": "VEC4",
                 "bufferView": 0, "byteOffset": 24, "normalized": True},
                {"componentType": 5123, "count": len(self.indices), "type": "SCALAR", "bufferView": 1},
            ],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(buf), "byteStride": 28, "target": 34962},
                {"buffer": 0, "byteOffset": len(buf), "byteLength": len(idx), "target": 34963},
            ],
            "buffers": [{"byteLength": len(buf) + len(idx)}],
        }
        meta = json.dumps(raw, separators=(",", ":")).encode()
        meta += b" " * (-len(meta) % 4)
        binary = buf + idx + b"\0" * (-len(idx) % 4)
        glb = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(binary), len(meta), b"JSON")
        glb += meta + struct.pack("<I4s", len(binary), b"BIN\0") + binary
        (output / f"{code}.glb").write_bytes(glb)


def surface(mesh, sections, color, vertical=False):
    """Rounded leading edge and sharp trailing edge along an arbitrary planform."""
    rows = []
    for x, y, z, chord, thickness in sections:
        row = []
        for i in range(16):
            a = i*math.tau/16
            f = (1 - math.cos(a))/2
            h = math.sin(a) * thickness * (1 - .75*f)
            row.append((x + (h if vertical else 0), y + (0 if vertical else h), z + chord*f))
        rows.append(row)
    mesh.strip(rows, color)
    # A rounded end cap also closes horizontal stabilizers, winglets and the fin.
    center = [sum(v)/len(rows[-1]) for v in zip(*rows[-1])]
    mesh.strip([rows[-1], [tuple(c + .01*(p-c) for c, p in zip(center, pt)) for pt in rows[-1]]], color)


def fuselage(mesh, length, radius, windows, business):
    # Build the windscreen directly on the contoured nose surface. Cabin glass,
    # the accent stripe and the belly share the cylindrical part of the fuselage.
    nose = min(length*.205, radius*(3.4 if business else 3.0))
    tail = min(length*.28, radius*4.8)
    z0 = -length/2
    start = z0 + nose
    end = length/2 - tail
    profile = [(z0 + nose*f, radius*r, radius*y) for f, r, y in [
        (0, .009, -.25), (.028, .16, -.25), (.09, .32, -.23), (.2, .51, -.22),
        (.36, .67, -.16), (.5, .79, -.11), (.65, .91, -.045), (.86, .987, -.008), (1, 1, 0)]]
    profile.extend((end + tail*f, radius*r, radius*y) for f, r, y in [
        (0, 1, 0), (.18, .97, .03), (.32, .91, .09), (.52, .73, .24), (.8, .32, .54),
        (.97, .1, .67), (1, .005, .68)])
    mesh.strip([[(r*math.cos(i*math.tau/32), y + 1.035*r*math.sin(i*math.tau/32), z)
                 for i in range(32)] for z, r, y in profile], WHITE)
    for sign in (-1, 1):
        def pt(z, r, y, angle):
            return sign*1.006*r*math.cos(angle), y + 1.042*r*math.sin(angle), z

        glass = []
        for index, low, high in [(4, 1.32, 1.54), (5, .67, 1.54),
                                 (6, .36, .93), (7, .34, .70)]:
            z, r, y = profile[index]
            glass.append([pt(z, r*1.02, y, low + k*(high-low)/10) for k in range(11)])
        mesh.strip(glass, GLASS, closed=False)
        for angle, height, color in [(-.20, .075, BLUE), (-.115, .025, AQUA)]:
            mesh.strip([[pt(z, r, y, angle + v) for v in (0, height)]
                        for z, r, y in profile[6:-2]], color, closed=False)
        pitch = (end - start) / (windows + 1)
        for i in range(windows):
            z = start + (i+1)*pitch
            h = min(.19, .22/radius)
            w = min(.21, pitch*.28)
            mesh.strip([[pt(z + w*t, radius, 0, .17 + h*dh*s)
                         for s in (-1, 0, 1)] for t, dh in
                        [(-1, .48), (-.7, .91), (0, 1), (.7, .91), (1, .48)]], GLASS, closed=False)


def nacelle(mesh, x, y, z, r):
    def part(points, color):
        mesh.lathe(x, y, [(z + a*r, b*r) for a, b in points], color)
    part([(-1.05, .85), (-1.16, .89), (-1.19, .94), (-1.12, .985), (-.99, 1)], METAL)
    part([(-.99, 1), (-.45, 1.03), (.38, .97), (1.04, .82)], BLUE)
    part([(1.04, .82), (1.08, .74), (1.07, .51), (1.44, .43)], METAL)
    part([(1.44, .43), (1.4, .01)], BLACK)
    part([(-1.05, .85), (-.82, .81), (-.81, .01)], BLACK)
    part([(-1.02, .012), (-.96, .125), (-.82, .2)], METAL)
    for blade in range(16):
        a = blade * math.tau/16
        mesh.strip([[(x + rr*r*math.cos(a+b+twist), y + rr*r*math.sin(a+b+twist), z-.84*r)
                     for b in (0, .14)] for rr, twist in ((.18, 0), (.79, .23))], (52, 68, 87), False)


def build(code, length, span, diameter, sweep, count, kind, tip, tail_height, engine):
    mesh = Mesh()
    r, half = diameter/2, span/2
    business = kind in ("aft", "tri", "over")
    prop = kind == "prop"
    fuselage(mesh, length, r, count, business)
    root = length * (-.035 if business else -.137)
    chord = span * (.155 if business or prop else .195)
    wing_y = -r*.63
    sweep_factor = math.tan(math.radians(sweep))
    fin = length*.5 - .12*r
    fin_y = tail_height - 1.65*r
    surface(mesh, [(0, .35*r, fin - .25*length, .22*length, .15*r),
                   (0, 1.13*r, fin - .20*length, .17*length, .13*r),
                   (0, fin_y, fin - .066*length, .066*length, .043*r)], BLUE, True)
    for sign in (-1, 1):
        def panel(f, width, thick, rise=0):
            x = half*f
            return sign*x, wing_y + x*.085 + rise, root + x*sweep_factor, chord*width, chord*thick

        extent = .95 if tip in ("split", "up") else 1
        wing = [panel(.012, 1.15, .073), panel(.19, .93, .064), panel(.4, .64, .052),
                panel(.82, .32, .024), panel(extent, .21, .016)]
        surface(mesh, wing, WING)
        x, y, z, c, t = wing[-1]
        if tip in ("split", "up"):
            surface(mesh, [(x, y, z, c, t), (x*1.032, y + half*.035, z + c*.3, c*.82, t*.79),
                           (sign*half, y + half*.114, z + c*1.11, c*.3, t*.38)], BLUE, True)
        if tip == "split":
            surface(mesh, [(x, y, z+.25*c, .71*c, t),
                           (sign*half, y - .064*half, z+c*1.01, c*.21, t*.24)], BLUE, True)
        if tip == "rake":
            surface(mesh, [panel(.925, .26, .018), (x, y+.045*half, z+.83*c, .2*c, t*.45)], WHITE)
        mesh.lathe(x, y, [(z, t*.1), (z+t, t*1.15), (z+2*t, .1*t)],
                   (244, 15, 22) if sign == -1 else (0, 228, 103), 10)
        tail_y = fin_y*.99 if (business and kind != "tri" and code not in ("FA20", "H25B", "H25C")) or prop else r*.64
        if code in ("H25B", "H25C"):
            tail_y = fin_y*.68
        root_z = fin - length*(.073 if tail_y > .8*fin_y else .145)
        surface(mesh, [(0, tail_y, root_z, length*.089, .082*r),
                       (sign*half*.36, tail_y + .13*r, min(fin-.034*length, root_z+.104*length),
                        .034*length, .039*r)], WING)
        if kind == "over":
            x = sign*.44*half
            z = root + .44*half*sweep_factor + .88*chord
            y = wing_y + .44*half*.085 + engine*1.87
            surface(mesh, [(x, y-1.99*engine, z-1.4*engine, 2.6*engine, .076),
                           (x, y, z-.57*engine, 1.55*engine, .056)], METAL, True)
            nacelle(mesh, x, y, z, engine)
        elif business:
            x, y, z = sign*(r + engine*1.32), r*.35, .268*length
            surface(mesh, [(sign*.6*r, y, z-.3*r, 1.65*r, .1*r),
                           (x, y, z, 1.2*r, .086*r)], METAL)
            nacelle(mesh, x, y, z, engine)
        elif prop:
            x, y, z = sign*.325*half, wing_y+.3*r, root + half*.325*sweep_factor
            mesh.lathe(x, y, [(z-1.42*r, .1*r), (z-r, .47*r), (z+.2*r, .51*r),
                              (z+2.4*r, .11*r)], WHITE)
            for i in range(4):
                a = .46 + math.pi*i/2
                mesh.strip([[(x+d*math.cos(a)-u*math.sin(a), y+d*math.sin(a)+u*math.cos(a),
                              z-1.48*r + .25*u) for u in (-w, w)]
                            for d, w in ((.1, .05), (.9, .12), (1.6, .055))], BLACK, False)
            mesh.lathe(x, y, [(z-1.87*r, .025*r), (z-1.5*r, .19*r), (z-1.38*r, .18*r)], BLUE)
        else:
            x = sign*.32*half
            z = root + abs(x)*sweep_factor - .54*engine
            y = wing_y + abs(x)*.085 - engine*1.15
            surface(mesh, [(x, y, z-1.02*engine, 2.9*engine, .15*engine),
                           (x, y+1.23*engine, z, 2.7*engine, .13*engine)], METAL, True)
            nacelle(mesh, x, y, z, engine)
    if kind == "tri":
        nacelle(mesh, 0, r*1.45, length*.362, engine)
    mesh.write(code)


def propeller(mesh, x, y, z, blades, size=.91):
    mesh.lathe(x, y, [(z-.19, .01), (z-.09, .098), (z+.045, .114)], BLUE, 16)
    for i in range(blades):
        angle = .72 + math.tau*i/blades
        a, b = math.sin(angle), math.cos(angle)
        mesh.strip([[(x + d*a + t*b, y + d*b - t*a, z + t*.46) for t in (-w, w)]
                    for d, w in ((.06, .04), (.57*size, .075), (size, .027))], BLACK, False)


def light_cabin(mesh, length, nose, fin, r, engines):
    # The cabin sits over the mains, with a long narrow tail boom.
    profile = [(nose, .48*r if engines == 1 else .015, -.15*r),
               (nose+.28, .66*r, -.12*r), (length*-.312, .78*r, -.073*r),
               (-.223*length, .94*r, .085*r), (-.17*length, r, .18*r),
               (-.055*length, r, .18*r), (.035*length, r*.92, .16*r),
               (.13*length, .69*r, .108*r), (.39*length, .25*r, .25*r),
               (.475*length, .146*r, .34*r), (fin, .008, .4*r)]
    def ring(p, t, scale=1):
        z, rad, y = p
        return (rad*math.cos(t)*scale, y + rad*1.1*math.sin(t)*scale, z)
    if engines == 1:
        mesh.lathe(0, -.15*r, [(nose-.008, .055), (nose, .5*r)], METAL)
    mesh.strip([[ring(p, math.tau*i/24) for i in range(24)] for p in profile], WHITE)
    mesh.strip([[ring(p, .17 + i*2.8/24, 1.013) for i in range(25)]
                for p in profile[2:5]], GLASS, False)
    for sign in (-1, 1):
        for i in range(4, 7 if length > 7 else 6):
            mesh.strip([[(sign*x, y, z) for x, y, z in
                         (ring(p, .168+j*.132, 1.018) for j in range(8))]
                        for p in [(profile[i][0]+.034, *profile[i][1:]),
                                  (profile[i+1][0]-.03, *profile[i+1][1:])]], GLASS, False)
        for angle, color in ((-.18, BLUE), (-.055, AQUA)):
            mesh.strip([[(sign*x, y, z) for x, y, z in (ring(p, angle+t, 1.016) for t in (0, .09))]
                        for p in profile[1:10]], color, False)


def light_plane(code, length, span, radius, high, engines, tail, fixed, blades, taper):
    """Piston and turbine airframes, including strut-braced trainers and light twins."""
    mesh = Mesh()
    half, r = span/2, radius
    nose = -length/2 + (.2 if engines == 1 else 0)
    fin = length/2
    cabin_windows = {"BE9L": 4, "B350": 8, "SW4": 10, "MU2": 5, "C425": 4,
                     "TBM7": 3, "TBM9": 3, "SF50": 3, "K100": 6}
    if code in cabin_windows:
        fuselage(mesh, length, r, cabin_windows[code], False)
    else:
        light_cabin(mesh, length, nose, fin, r, engines)
    # Main spar, tailplane and optional struts or fixed wheels.
    wing_y = r*((.93 if code in cabin_windows else 1.13) if high else -.61)
    chord = max(1.55, span*.143) if span > 10 else 1.31
    z0 = -length*(.205 if high else .167)
    top = r*(3.6 if code in cabin_windows else 2.83)
    if tail == "mooney":
        # The Mooney's leading edge is nearly vertical and its trailing edge
        # slopes forward towards the tip.
        surface(mesh, [(0, .2*r, fin-length*.165, length*.158, .07),
                       (0, top, fin-length*.175, length*.081, .024)], BLUE, True)
    elif tail != "v":
        surface(mesh, [(0, .17*r, fin-length*.219, length*.199, .086),
                       (0, .85*r, fin-length*.16, length*.152, .062),
                       (0, top, fin-length*.087, length*.087, .028)], BLUE, True)
    for sign in (-1, 1):
        tipz = z0 + chord*(1-taper)*.64
        tipy = wing_y + half*(.025 if high else .085)
        surface(mesh, [(sign*.06, wing_y, z0, chord, .13),
                       (sign*half*.42, wing_y + .033*half, z0, chord, .12),
                       (sign*half*.97, tipy, tipz, chord*taper, .076),
                       (sign*half, tipy+.03, tipz+.09, chord*taper-.19, .052)], WING)
        if high and code in ("C150", "C152", "C72R", "C82S", "C206", "TWEN", "T206",
                             "C180", "C185", "C140", "C82T", "K100", "P208", "CH7A", "CH7B", "BL8", "J5"):
            surface(mesh, [(sign*.37*r, -.86*r, -.68, .12, .025),
                           (sign*.52*half, wing_y+.19, z0+.46, .105, .017)], WHITE, True)
        if code in ("TBM9", "B350", "MU2"):
            surface(mesh, [(sign*half, tipy, tipz+.11, .56, .045),
                           (sign*(half+.08), tipy+.47, tipz+.38, .226, .017)], BLUE, True)
        if code == "PTS1":
            surface(mesh, [(0, 1.68*r, z0-.37, 1.23, .085), (sign*half, 1.69*r, z0-.26, 1, .064)], BLUE)
            for dist in (.6, 2.06):
                surface(mesh, [(sign*dist, wing_y, z0+.54, .072, .035),
                               (sign*dist, 1.68*r, z0+.08, .071, .026)], METAL, True)
        base_y = top-.04 if tail == "t" else (.66 if code in cabin_windows else .34)*r
        tip_y = top*.94 if tail == "v" else base_y+.084
        surface(mesh, [(0, base_y, fin-1.29, 1.22, .074),
                       (sign*.345*half, tip_y, fin-.83, .794, .04)],
                BLUE if tail == "v" else WING)
        if engines == 2:
            x, z = sign*.34*half, z0-1.07
            if code in ("BE9L", "B350", "SW4", "MU2", "C425"):
                z -= .44
                mesh.lathe(x, wing_y, [(z, .19), (z+.54, .42), (z+1.65, .454),
                                       (z+2.92, .27), (z+3.65, .016)], WHITE, 16)
                propeller(mesh, x, wing_y, z-.035, blades, 1.18)
                continue
            mesh.lathe(x, wing_y, [(z, .175), (z+.22, .345), (z+1.03, .385),
                                   (z+1.8, .286), (z+2.48, .012)], WHITE, 16)
            propeller(mesh, x, wing_y, z-.035, blades, .958)
    if code == "SF50":
        # Dorsal single turbofan ahead of the V-tail, with two ventral strakes.
        nacelle(mesh, 0, .985, 1.38, .46)
        for sign in (-1, 1):
            surface(mesh, [(sign*.15, .166, fin-1.4, 1.25, .054),
                           (sign*.59, -.4, fin-.54, .46, .033)], BLUE, True)
    elif engines == 1:
        propeller(mesh, 0, -.15*r, nose, blades, 1.16 if code in ("TBM7", "TBM9", "K100") else .91)
    if fixed:
        taildragger = code in ("C140", "C180", "C185", "J5", "CH7A", "CH7B", "BL8", "PTS1",
                                "GB1", "RV4", "RV6", "RV7", "RV8")
        main_z = -.153*length if taildragger else .16
        for x, z in [(-1.01, main_z), (1.01, main_z), (0, fin-.57 if taildragger else nose+.62)]:
            aft = taildragger and x == 0
            y = -.34*r if aft else -.76*r-.57
            size = .098 if aft else .17
            offset = .29*r if aft else -.41*r
            surface(mesh, [(x*.2, offset, z-.27, .14, .033),
                           (x, y, z, .144, .027)], METAL, True)
            mesh.strip([[(x+t, y+size*math.cos(i*math.tau/14), z+size*math.sin(i*math.tau/14))
                         for i in range(14)] for t in (-.062, .062)], BLACK)
            if not aft:
                mesh.lathe(x, y+.06, [(z-.249, .03), (z-.083, .147), (z+.082, .141),
                                       (z+.29, .026)], WHITE, 12)
    mesh.write(code)


def helicopter(code, length, diameter, width, blades, windows, bubble):
    """Light helicopters with cabin, engine cowling, skids, boom and both rotors."""
    mesh = Mesh()
    r = width/2
    mast = diameter/2 - length/2
    tail = length/2 - .71
    top = r*2.12
    nose = mast - (2.4 if bubble else 3.23)*r
    body = [(nose, .025, -.31*r), (nose+.2*r, .47*r, -.23*r),
            (nose+.65*r, .81*r, -.09*r), (nose+1.34*r, r, -.033*r),
            (mast, r, 0), (mast+.83*r, .97*r, 0), (mast+1.65*r, .69*r, .16*r),
            (mast+2.32*r, .38*r, .35*r), (mast+3.12*r, .213*r, .42*r),
            (tail, .092*r, .68*r)]
    def ring(pt, a, scale=1):
        z, radius, y = pt
        return radius*scale*math.cos(a), y + 1.07*radius*scale*math.sin(a), z
    mesh.strip([[ring(p, i*math.tau/24) for i in range(24)] for p in body], WHITE)
    mesh.strip([[ring(p, -.12+i*3.38/22, 1.022) for i in range(23)] for p in body[1:4]], GLASS, False)
    mesh.lathe(0, .93*r, [(mast-.7*r, .014), (mast, .35*r), (mast+1.14*r, .37*r),
                           (mast+2.21*r, .11*r)], BLUE)
    surface(mesh, [(0, -.57*r, tail-.17*r, .32*r, .035), (0, .73*r, tail-.57*r, .83*r, .067),
                   (0, 1.94*r, tail+.02*r, .29*r, .028)], BLUE, True)
    for sign in (-1, 1):
        for i in range(3, 3+windows):
            front, back = body[i], body[i+1]
            mesh.strip([[(sign*x, y, z) for x, y, z in
                         (ring(p, -.115+j*.18, 1.022) for j in range(8))]
                        for p in ((front[0]+.044, *front[1:]), (back[0]-.044, *back[1:]))], GLASS, False)
        mesh.strip([[(sign*x, y, z) for x, y, z in (ring(p, a, 1.018) for a in (-.53, -.36))]
                    for p in body[1:]], BLUE, False)
        surface(mesh, [(0, .63*r, tail-1.64*r, .61*r, .055),
                       (sign*1.55*r, .69*r, tail-1.46*r, .4*r, .028)], WING)
        skid = -1.54*r
        mesh.lathe(sign*1.13*r, skid, [(mast-2.43*r, .044), (mast+2.01*r, .044)], METAL, 10)
        for z in (mast-1.29*r, mast+.87*r):
            surface(mesh, [(sign*.41*r, -.57*r, z, .12, .044),
                           (sign*1.13*r, skid, z, .12, .044)], METAL, True)
    mesh.strip([[(.071*math.cos(a*math.tau/12), h, mast+.071*math.sin(a*math.tau/12))
                 for a in range(12)] for h in (.8*r, top+.046)], METAL)
    for i in range(blades):
        a = i*math.tau/blades
        mesh.strip([[(d*math.sin(a) + t*math.cos(a), top+.093*t, mast - d*math.cos(a) + t*math.sin(a))
                     for t in (-c, c)] for d, c in ((0, .07), (.46, .132), (diameter/2, .121))], BLACK, False)
    if code in ("EC30", "G2CA"):
        # Ducted tail fan. Keep the rotor plane clear of the tail boom.
        inner = .52*r
        fan_y = .91*r
        mesh.strip([[(x, fan_y + s*math.cos(i*math.tau/32), tail + s*math.sin(i*math.tau/32))
                     for i in range(32)] for x, s in
                    ((.104, inner), (-.104, inner), (-.112, inner+.144), (.109, inner+.144), (.104, inner))], BLUE)
        for i in range(9 if code == "EC30" else 7):
            a = math.tau*i/(9 if code == "EC30" else 7)
            mesh.strip([[(-.095, fan_y + d*math.cos(a) - t*math.sin(a),
                          tail + d*math.sin(a) + t*math.cos(a)) for t in (-.035, .035)]
                        for d in (0, inner)], BLACK, False)
    else:
        for direction in (-1, 1):
            mesh.strip([[(-.14, .67*r + d*.85*direction + u*.51, tail + d*.51*direction - u*.85)
                         for u in (-.062, .062)] for d in (0, 1.04*r)], BLACK, False)
    mesh.write(code)


ROTORS = [
    ("B06", 11.82, 10.16, 1.51, 2, 2, False),
    ("R22", 8.74, 7.67, 1.12, 2, 1, True),
    ("R44", 11.66, 10.06, 1.43, 2, 2, True),
    ("R66", 11.66, 10.06, 1.5, 2, 2, True),
    ("AS50", 12.94, 10.69, 1.81, 3, 2, False),
    ("B429", 13.11, 10.98, 1.92, 4, 3, False),
    ("B505", 12.93, 11.28, 1.81, 2, 2, True),
    ("A119", 13.01, 10.83, 1.89, 4, 3, False),
    ("B412", 17.1, 14.02, 2.31, 4, 3, False),
    ("H500", 9.4, 8.05, 1.48, 5, 2, True),
    ("EC45", 13.03, 11, 1.98, 4, 3, False),
    ("EC30", 12.64, 10.69, 2.05, 3, 3, False),
    ("G2CA", 8.05, 7.2, 1.24, 3, 1, True),
]


# ICAO, length, span, cabin radius, high wing, engine count, tail design,
# fixed tricycle gear, number of propeller blades and wing taper.
LIGHT_TYPES = [
    ("C150", 7.29, 10.16, .506, True, 1, "low", True, 2, .73),
    ("C152", 7.34, 10.16, .52, True, 1, "low", True, 2, .75),
    ("C72R", 8.23, 10.97, .582, True, 1, "low", False, 2, .76),
    ("C77R", 8.43, 10.82, .62, True, 1, "low", False, 2, .69),
    ("C82S", 8.84, 10.97, .61, True, 1, "low", True, 3, .75),
    ("C206", 8.61, 10.97, .65, True, 1, "low", True, 3, .78),
    ("C210", 8.59, 11.2, .626, True, 1, "low", False, 3, .62),
    ("PA44", 8.4, 11.8, .596, False, 2, "t", False, 2, .6),
    ("PA34", 8.72, 11.85, .658, False, 2, "low", False, 3, .76),
    ("P28R", 7.62, 10.8, .588, False, 1, "low", False, 2, .63),
    ("BE35", 8.05, 10.21, .6, False, 1, "v", False, 3, .55),
    ("BE36", 8.38, 10.21, .622, False, 1, "low", False, 3, .55),
    ("BE55", 8.53, 11.53, .605, False, 2, "low", False, 3, .55),
    ("BE58", 9.09, 11.53, .63, False, 2, "low", False, 3, .55),
    ("SR20", 7.92, 11.68, .653, False, 1, "low", True, 3, .56),
    ("S22T", 7.92, 11.68, .657, False, 1, "low", True, 4, .56),
    ("P06T", 8.7, 11.4, .62, True, 2, "low", False, 2, .58),
    ("RV7", 6.17, 7.62, .548, False, 1, "low", True, 2, .95),
    ("RV8", 6.4, 7.39, .454, False, 1, "low", True, 2, .96),
    ("RV10", 7.47, 9.68, .63, False, 1, "low", True, 3, .93),
    ("DA40", 8.06, 11.94, .6, False, 1, "t", True, 3, .57),
    ("TWEN", 7.97, 10.3, .6, True, 1, "low", True, 3, .67),
    ("PA46", 8.81, 13.11, .647, False, 1, "low", False, 3, .43),
    ("P46T", 9.02, 13.11, .647, False, 1, "low", False, 4, .43),
    ("FDCT", 6.21, 8.5, .607, True, 1, "low", True, 3, .7),
    ("RV4", 6.17, 7, .43, False, 1, "low", True, 2, .96),
    ("SIRA", 6.61, 8.6, .556, False, 1, "low", True, 2, .7),
    ("BE33", 8.18, 10.21, .59, False, 1, "low", False, 2, .55),
    ("AA5", 6.7, 9.58, .596, False, 1, "low", True, 2, .94),
    ("PA24", 7.62, 10.97, .59, False, 1, "low", False, 2, .51),
    ("PA23", 9.52, 11.33, .66, False, 2, "low", False, 2, .91),
    ("P210", 8.59, 11.2, .637, True, 1, "low", False, 3, .62),
    ("T210", 8.59, 11.2, .632, True, 1, "low", False, 3, .62),
    ("T206", 8.61, 10.97, .65, True, 1, "low", True, 4, .78),
    ("RV6", 6.12, 7.01, .542, False, 1, "low", True, 2, .95),
    ("RV9", 6.25, 8.53, .542, False, 1, "low", True, 2, .95),
    ("RV12", 6.05, 8.15, .54, False, 1, "low", True, 2, .95),
    ("C177", 8.43, 10.82, .61, True, 1, "low", True, 2, .69),
    ("C82R", 8.59, 10.97, .605, True, 1, "low", False, 2, .75),
    ("PA38", 7.04, 10.36, .598, False, 1, "t", True, 2, .95),
    ("PA31", 9.94, 12.4, .68, False, 2, "low", False, 3, .82),
    ("P32R", 8.44, 11, .673, False, 1, "low", False, 3, .65),
    ("DV20", 7.18, 10.89, .585, False, 1, "t", True, 2, .53),
    ("DA62", 9.19, 14.55, .663, False, 2, "t", False, 3, .44),
    ("BE9L", 10.82, 15.32, .838, False, 2, "low", False, 4, .46),
    ("B350", 14.22, 17.65, .879, False, 2, "t", False, 4, .42),
    ("M20P", 8.15, 11.05, .574, False, 1, "mooney", False, 2, .49),
    ("CH7A", 6.7, 10.67, .434, True, 1, "low", True, 2, .966),
    ("CH7B", 6.91, 10.19, .47, True, 1, "low", True, 2, .95),
    ("BL8", 6.93, 9.75, .47, True, 1, "low", True, 2, .972),
    ("BL17", 8.03, 10.36, .6, False, 1, "low", False, 3, .53),
    ("C140", 6.55, 10.16, .485, True, 1, "low", True, 2, .892),
    ("C180", 7.85, 10.97, .579, True, 1, "low", True, 2, .72),
    ("C185", 7.97, 10.97, .595, True, 1, "low", True, 3, .67),
    ("C82T", 8.59, 10.97, .62, True, 1, "low", False, 3, .75),
    ("C425", 10.94, 13.46, .772, False, 2, "low", False, 3, .45),
    ("TBM7", 10.65, 12.68, .803, False, 1, "low", False, 4, .42),
    ("TBM9", 10.736, 12.833, .817, False, 1, "low", False, 5, .415),
    ("SF50", 9.42, 11.79, .868, False, 0, "v", False, 0, .4),
    ("PTS1", 4.72, 5.28, .447, False, 1, "low", True, 2, .92),
    ("J5", 6.86, 10.74, .495, True, 1, "low", True, 2, .93),
    ("GB1", 6.99, 7.7, .45, False, 1, "low", True, 3, .63),
    ("K100", 10.67, 13.72, .818, True, 1, "low", True, 4, .71),
    ("BE23", 7.62, 9.98, .594, False, 1, "low", True, 2, .915),
    ("P208", 6.93, 9, .59, True, 1, "low", True, 2, .64),
    ("P28S", 7.77, 10.8, .593, False, 1, "low", False, 3, .65),
    ("SLG2", 6.69, 9.17, .574, False, 1, "low", True, 3, .69),
    ("VL3", 6.24, 8.44, .56, False, 1, "low", False, 3, .52),
    ("COL3", 7.62, 10.97, .629, False, 1, "low", True, 3, .46),
    ("COL4", 7.72, 11.02, .64, False, 1, "low", True, 3, .43),
    ("PIAT", 6.5, 10.5, .59, True, 1, "t", True, 2, .63),
    ("PISI", 6.6, 14.97, .59, True, 1, "t", True, 2, .49),
    ("SW4", 18.09, 17.37, .852, False, 2, "low", False, 4, .55),
    ("MU2", 11.95, 11.94, .767, True, 2, "t", False, 4, .52),
]


# ICAO, length, span, body diameter, leading-edge sweep, window count per side,
# engine arrangement, wingtip, height, nacelle radius. See the model notice for references.
TYPES = [
    ("B37M", 35.6, 35.9, 3.76, 27, 35, "wing", "split", 12.3, 1.19),
    ("B38M", 39.5, 35.9, 3.76, 27, 42, "wing", "split", 12.3, 1.19),
    ("B39M", 42.1, 35.9, 3.76, 27, 46, "wing", "split", 12.3, 1.19),
    ("B3XM", 43.8, 35.9, 3.76, 27, 48, "wing", "split", 12.3, 1.19),
    ("A19N", 33.84, 35.8, 3.95, 26, 32, "wing", "up", 11.76, 1.24),
    ("A20N", 37.57, 35.8, 3.95, 26, 38, "wing", "up", 11.76, 1.24),
    ("A21N", 44.51, 35.8, 3.95, 26, 47, "wing", "up", 11.76, 1.24),
    ("A306", 54.08, 44.84, 5.64, 30, 58, "wing", "plain", 16.66, 1.46),
    ("A310", 46.66, 43.9, 5.64, 30, 43, "wing", "plain", 15.8, 1.46),
    ("A338", 58.82, 64, 5.64, 31, 64, "wing", "up", 17.4, 1.8),
    ("A339", 63.66, 64, 5.64, 31, 72, "wing", "up", 16.8, 1.8),
    ("A35K", 73.79, 64.75, 5.96, 33, 84, "wing", "up", 17.08, 1.96),
    ("B78X", 68.28, 60.12, 5.77, 33, 72, "wing", "rake", 17.02, 1.8),
    ("B77L", 63.73, 64.8, 6.2, 33, 65, "wing", "rake", 18.6, 1.96),
    ("E120", 20, 19.78, 2.28, 6, 10, "prop", "plain", 6.35, .5),
    ("C25A", 14.53, 15.19, 1.65, 8, 6, "aft", "plain", 4.27, .48),
    ("C25B", 15.59, 16.26, 1.65, 8, 7, "aft", "plain", 4.62, .49),
    ("C25C", 16.26, 15.49, 1.65, 15, 8, "aft", "plain", 4.7, .5),
    ("C56X", 16, 17.17, 1.88, 10, 7, "aft", "plain", 5.23, .57),
    ("C680", 19.3, 22.04, 1.9, 19, 9, "aft", "up", 6.2, .64),
    ("C68A", 18.97, 22.05, 2.11, 18, 8, "aft", "up", 6.38, .64),
    ("C700", 22.3, 21.01, 2.11, 29, 9, "aft", "up", 5.92, .7),
    ("C750", 22.04, 19.23, 1.93, 40, 8, "aft", "up", 5.87, .72),
    ("CL30", 20.92, 19.46, 2.19, 29, 7, "aft", "up", 6.20, .68),
    ("CL35", 20.92, 21, 2.19, 29, 7, "aft", "up", 6.10, .71),
    ("E50P", 12.82, 12.3, 1.69, 10, 4, "aft", "plain", 4.35, .48),
    ("E55P", 15.91, 15.91, 1.69, 23, 6, "aft", "up", 5.1, .54),
    ("FA20", 17.15, 16.3, 2.03, 32, 6, "aft", "plain", 5.32, .59),
    ("FA50", 18.52, 18.86, 2.03, 32, 6, "tri", "plain", 6.98, .53),
    ("F900", 20.21, 19.33, 2.34, 32, 9, "tri", "up", 7.55, .56),
    ("F2TH", 20.23, 21.38, 2.34, 32, 9, "aft", "up", 7.06, .71),
    ("FA7X", 23.38, 26.21, 2.34, 34, 12, "tri", "up", 7.83, .6),
    ("FA8X", 24.46, 26.29, 2.34, 34, 13, "tri", "up", 7.94, .6),
    ("GLF4", 26.92, 23.72, 2.4, 30, 6, "aft", "up", 7.44, .8),
    ("GLF5", 29.39, 28.49, 2.4, 30, 7, "aft", "up", 7.87, .83),
    ("GLF6", 30.41, 30.36, 2.59, 36, 8, "aft", "up", 7.82, .91),
    ("GLEX", 30.3, 28.65, 2.69, 35, 12, "aft", "up", 7.77, .89),
    ("LJ35", 14.83, 12.04, 1.60, 17, 5, "aft", "plain", 3.73, .44),
    ("LJ45", 17.68, 14.56, 1.73, 17, 7, "aft", "up", 4.3, .47),
    ("LJ60", 17.89, 13.34, 1.93, 17, 6, "aft", "up", 4.47, .51),
    ("C550", 14.39, 15.9, 1.68, 7, 6, "aft", "plain", 4.57, .49),
    ("C560", 14.91, 15.91, 1.68, 8, 7, "aft", "plain", 4.64, .5),
    ("G280", 20.37, 19.2, 2.19, 33, 9, "aft", "up", 6.5, .65),
    ("E550", 20.74, 21.5, 2.17, 30, 8, "aft", "up", 6.44, .693),
    ("E545", 19.69, 21.5, 2.17, 30, 7, "aft", "up", 6.43, .693),
    ("GA5C", 27.79, 26.55, 2.53, 36, 7, "aft", "up", 7.78, .847),
    ("GA6C", 29.29, 28.69, 2.53, 36, 7, "aft", "up", 7.7, .847),
    ("GL5T", 29.5, 28.65, 2.69, 35, 11, "aft", "up", 7.77, .9),
    ("GL7T", 33.88, 31.7, 2.69, 35, 14, "aft", "up", 8.14, .96),
    ("PC24", 16.85, 17, 1.97, 15, 6, "aft", "up", 5.4, .573),
    ("B712", 37.8, 28.47, 3.35, 25, 34, "aft", "plain", 8.92, .953),
    ("MD88", 45.06, 32.87, 3.35, 25, 46, "aft", "plain", 9.02, .91),
    ("E135", 26.33, 20.04, 2.28, 23, 14, "aft", "plain", 6.76, .64),
    ("E45X", 29.87, 20.04, 2.28, 23, 19, "aft", "up", 6.76, .65),
    ("H25B", 15.6, 15.66, 2.05, 23, 6, "aft", "plain", 5.51, .54),
    ("H25C", 16.42, 15.66, 2.05, 23, 7, "aft", "plain", 5.21, .61),
    ("C500", 13.26, 13.9, 1.667, 6, 4, "aft", "plain", 4.37, .47),
    ("C501", 13.26, 14.35, 1.667, 6, 4, "aft", "plain", 4.37, .47),
    ("C25M", 12.98, 14.4, 1.642, 8, 5, "aft", "up", 4.24, .451),
    ("HDJT", 12.99, 12.12, 1.68, 11, 4, "over", "up", 4.54, .487),
    ("LJ40", 16.93, 14.56, 1.73, 17, 6, "aft", "up", 4.3, .47),
    ("ASTR", 16.94, 16.64, 1.86, 29, 6, "aft", "up", 5.55, .557),
    ("BE40", 14.76, 13.26, 1.779, 20, 6, "aft", "plain", 4.24, .465),
    ("PRM1", 14.02, 13.56, 1.817, 21, 5, "aft", "plain", 4.67, .49),
]


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True, parents=True)
    for params in TYPES:
        build(*params)
    for params in LIGHT_TYPES:
        light_plane(*params)
    for params in ROTORS:
        helicopter(*params)
    print(f"Built {len(TYPES) + len(LIGHT_TYPES) + len(ROTORS)} original aircraft models in {OUTPUT}")
