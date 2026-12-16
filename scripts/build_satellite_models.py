"""Original SatTrack spacecraft display meshes. +Y zenith, -Z along track."""
import math
from pathlib import Path

from build_aircraft_models import Mesh, cross, unit, delta

DEST = Path(__file__).resolve().parents[1] / "sattrack/web/static/satellites"
WHITE, SILVER, DARK = (233, 237, 238), (162, 178, 192), (33, 42, 54)
GOLD, COPPER, CELL, CYAN = (232, 165, 59), (177, 103, 44), (40, 73, 144), (84, 171, 224)
SIGNS = (-1, 1)


class Craft(Mesh):
    def box(self, center, size, color):
        for i in range(3):
            for s in SIGNS:
                def corner(u, v):
                    p = list(center)
                    for j, f in enumerate((s, u, s*v)):
                        k = (i+j) % 3
                        p[k] += size[k]*f/2
                    return p
                self.strip([[corner(u, v) for u in SIGNS] for v in SIGNS], color, False)

    def pipe(self, a, b, radius, color=SILVER, sides=8):
        w = unit(delta(b, a))
        u = unit(cross(w, (0, 1, 0) if abs(w[1]) < .9 else (1, 0, 0)))
        v = cross(w, u)
        def ring(c, r):
            return [tuple(c[k]+r*(u[k]*math.cos(i*math.tau/sides)+v[k]*math.sin(i*math.tau/sides))
                          for k in range(3)) for i in range(sides)]
        self.strip([ring(a, radius), ring(b, radius)], color)
        for p, pair in ((a, (.001, 1)), (b, (1, .001))):
            self.strip([ring(p, radius*r) for r in pair], color)

    def array(self, x, y, z, w, d, nx, nz, frame=SILVER, cell=CELL):
        t = min(w, d)*.025
        self.box((x, y, z), (w, t, d), frame)
        for i in range(nx):
            for j in range(nz):
                self.box((x + ((i+.5)/nx-.5)*w, y, z + ((j+.5)/nz-.5)*d),
                         (w/nx*.94, t*1.4, d/nz*.96), cell)

    def save(self, code):
        self.write(str(code), DEST, "build_satellite_models.py")
        self.thumbnail(DEST / f"{code}.png")

    def thumbnail(self, path):
        """Orthographic view of the same mesh for the orbit selector."""
        import numpy as np
        from PIL import Image

        front = unit((.39, .69, -.77))
        right = unit(cross(front, (0, 1, 0)))
        down = cross(front, right)
        vertices = np.asarray(self.vertices)
        points = vertices[:, :3] @ np.array([right, down, front]).T
        width, height = 576, 384
        bounds = points.max(axis=0) - points.min(axis=0)
        points -= points.min(axis=0) + bounds / 2
        points *= .94 * min(width / bounds[0], height / bounds[1])
        points += (width / 2, height / 2, 0)
        depth = np.full((height, width), -np.inf)
        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        light = unit((-.35, .96, -.41))
        for face in np.asarray(self.indices).reshape(-1, 3):
            tri = points[face]
            a, b, c = tri
            u, v = b - a, c - a
            det = u[0]*v[1] - u[1]*v[0]
            if abs(det) < .01:
                continue
            x0, y0 = np.ceil(tri.min(axis=0)[:2]).astype(int)
            x1, y1 = np.floor(tri.max(axis=0)[:2]).astype(int) + 1
            y, x = np.ogrid[y0:y1, x0:x1]
            s = ((x-a[0])*v[1] - (y-a[1])*v[0]) / det
            t = ((y-a[1])*u[0] - (x-a[0])*u[1]) / det
            z = a[2] + s*u[2] + t*v[2]
            plane = depth[y0:y1, x0:x1]
            mask = (s >= 0) & (t >= 0) & (s+t <= 1) & (z > plane)
            if mask.any():
                plane[mask] = z[mask]
                normal = vertices[face, 3:6].mean(axis=0)
                color = vertices[face[0], 6:9] * (.66 + .64*abs(normal @ light))
                rgba[y0:y1, x0:x1][mask] = (*np.clip(color, 0, 255), 255)
        Image.fromarray(rgba).resize((192, 128), Image.Resampling.LANCZOS).save(path)


def station():
    m = Craft()
    # Main truss and diagonal braces, gimbals, paired photovoltaic blankets.
    for y in SIGNS:
        for z in SIGNS:
            m.pipe((-51, y, z), (51, y, z), .22)
        for x in range(-48, 48, 4):
            m.pipe((x, y, -1), (x+4, y, 1), .15, WHITE, 5)
            m.pipe((x, -1, y), (x+4, 1, y), .15, WHITE, 5)
    for s in SIGNS:
        for x in (28*s, 46*s):
            m.pipe((x-3, 0, 0), (x+3, 0, 0), 1.5, WHITE, 16)
            m.pipe((x, 0, -36), (x, 0, 36), .29, GOLD)
            for z in SIGNS:
                for a in SIGNS:
                    m.array(x+a*3.1, 0, z*19, 5.3, 33, 3, 16, COPPER, (61, 56, 92))
                m.box((x, 0, z*35.7), (12, .38, .45), WHITE)
        for x in (9, 13, 17):
            m.pipe((s*x, 0, 0), (s*x, 0, 16), .24)
            for z in range(2, 17, 2):
                m.box((s*x, .15, z), (3.7, .23, 1.9), WHITE)
        m.box((s*20, 0, 0), (7, 3.4, 3.4), SILVER)
        m.box((s*11, 0, 0), (9, 3.7, 3.7), WHITE)
    # Pressurized modules, docking rings, laboratory wings and aft panels.
    for a, b, r, color in [(-26,-21,1.6,SILVER),(-21,-14,2.25,WHITE),(-14,-4,2.2,WHITE),
                           (-4,3,2.35,SILVER),(3,12,2.1,WHITE),(12,23,2.1,SILVER),
                           (23,30,1.65,WHITE),(30,34,1.3,SILVER)]:
        m.pipe((0,-3,a), (0,-3,b), r, color, 24)
        for z in (a+.35, b-.35):
            m.pipe((0,-3,z), (0,-3,z+.22), r+.1, DARK, 24)
    for s in SIGNS:
        m.pipe((0,-3,-17), (s*(15 if s==1 else 10),-3,-17), 2, WHITE, 20)
        for z in (9, 21):
            m.array(8*s, -3, z, 12, 3, 6, 2)
        m.pipe((0,-3,1), (s*8,-3,1), 1.8, SILVER, 18)
    m.pipe((0,-8,1), (0,4,1), 1.4, WHITE, 18)
    for a,b in [((8,1,-2),(12,6,-5)), ((12,6,-5),(6,7,-13)), ((6,7,-13),(4,6,-16))]:
        m.pipe(a,b,.31,WHITE)
        m.pipe(a,(a[0],a[1]+.55,a[2]),.56,DARK)
    m.save(25544)


def meteor(generic=False):
    m = Craft()
    for s in SIGNS:
        m.pipe((0,.5,0), (s*2,.5,0), .1, GOLD)
        for i in range(2 if generic else 3):
            m.array(s*(2.65+i*2.23), .5, 0, 2.2, 3.0, 6, 8)
    if generic:
        m.box((0,0,0), (2,2.7,2), GOLD)
        m.pipe((0,1,0), (0,1.8,0), .83, WHITE, 16)
        m.save("generic")
        return
    m.pipe((0,-1.15,0), (0,1.9,0), 1.15, WHITE, 32)
    for y in (-1.1, -.2, 1.52, 1.9):
        m.pipe((0,y,0), (0,y+.09,0), 1.21, SILVER, 32)
    m.pipe((0,1.99,0), (0,2.44,0), .93, GOLD, 24)
    m.pipe((0,2.42,0), (0,2.52,0), .78, DARK, 24)
    m.box((0,-1.75,0), (2.25,1.33,2.18), SILVER)
    for s in SIGNS:
        m.box((s*.82,-1.9,-.92), (.7,1.65,.8), GOLD)
        m.box((s*1.14,.57,.02), (.18,1.5,1.07), DARK)
        for j in range(7):
            m.box((s*1.25,-.04+.2*j,0), (.04,.14,1.01), SILVER)
        m.pipe((s*.6,-2.4,.55), (s*.6,-2.86,.55), .41, WHITE, 24)
        m.pipe((s*.6,-2.85,.55), (s*.6,-2.9,.55), .33, DARK, 24)
        m.pipe((s*.91,1.6,.4), (s*1.15,3.35,.8), .036, WHITE)
    m.pipe((0,-1.6,-1), (0,-1.6,-1.72), .55, DARK, 24)
    m.pipe((0,-1.6,-1.72), (0,-1.6,-1.76), .39, CYAN, 24)
    m.save(57166)


def small(code, d, rows, frame):
    m = Craft()
    # Body-mounted cells on all faces, corner rails, instrument deck and whips.
    m.box((0,0,0), (d,d,d), frame)
    for axis in range(3):
        def xyz(x,y,z):
            p = (x*d,y*d,z*d)
            return p[axis:]+p[:axis]
        for s in SIGNS:
            for a in SIGNS:
                m.box(xyz(.477*s,.477*a,0), xyz(.075,.075,1.08), SILVER)
            for i in range(rows):
                for j in range(2):
                    m.box(xyz(s*.507, .86*((i+.5)/rows-.5), (j-.5)*.426),
                          xyz(.024,.81/rows,.399), (32,49+i*5,90+j*20))
    m.pipe((0,.5*d,0),(0,.59*d,0), .21*d, DARK, 16)
    m.pipe((0,.59*d,0),(0,.61*d,0), .14*d, GOLD, 16)
    if code == 27607:
        m.pipe((-.1,.12,.1),(-.14,.63,.14),.004,WHITE)
        m.pipe((.1,-.12,-.1),(.18,-.26,-.12),.004,WHITE)
    elif code == 43017:
        for s in SIGNS:
            m.pipe((0,.047,0), (s*.41,.07,0),.0027,WHITE)
            m.pipe((0,-.047,0), (0,-.07,s*.16),.0027,GOLD)
    else:
        for s in SIGNS:
            for a in SIGNS:
                l = .31 if s==a else .125
                m.pipe((0,.049,0), (s*l,.065,a*l), .0025, WHITE)
    m.save(code)


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    station()
    meteor()
    meteor(True)
    small(27607, .25, 6, SILVER)
    small(43017, .1, 2, GOLD)
    small(39444, .1, 2, DARK)
