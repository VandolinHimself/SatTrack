// Run with node --test tests/aircraft-models.test.cjs (no npm install).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const web = path.join(__dirname, "../sattrack/web");
const library = path.join(web, "static/aircraft");
require(path.join(web, "static/js/aircraft-models.js"));
const { resolve, update } = globalThis.SatTrackAircraft;

test("all local meshes are reachable, self-contained glTF 2.0 files in metres", () => {
  const files = fs.readdirSync(library).filter(f => f.endsWith(".glb"));
  assert.ok(files.length >= 220);
  const geometry = new Set();
  for (const file of files) {
    const code = file.slice(0, -4);
    const model = resolve({ type_code: code });
    assert.equal(model.uri, "/static/aircraft/" + file);
    assert.equal(model.match, code === "GLID" ? "category" : "type");
    const data = fs.readFileSync(path.join(library, file));
    assert.equal(data.toString("ascii", 0, 4), "glTF");
    assert.equal(data.readUInt32LE(4), 2);
    assert.equal(data.readUInt32LE(8), data.length);
    const meta = JSON.parse(data.toString("utf8", 20, 20 + data.readUInt32LE(12)));
    const fingerprint = crypto.createHash("sha256").update(data.subarray(28 + data.readUInt32LE(12))).digest("hex");
    assert.ok(!geometry.has(fingerprint), "duplicate geometry and materials in " + file);
    geometry.add(fingerprint);
    assert.ok(meta.buffers.every(b => !b.uri), file);
    assert.ok(!meta.images || meta.images.every(i => !i.uri && i.bufferView != null), file);
    const positions = meta.meshes.flatMap(m => m.primitives.map(p => meta.accessors[p.attributes.POSITION]));
    assert.ok(positions.reduce((n, p) => n + p.count, 0) > 100, file);
    const length = Math.max(...positions.map(p => p.max[2])) - Math.min(...positions.map(p => p.min[2]));
    assert.ok(Math.abs(length / model.length - 1) < .07, file + " length " + length);
  }
});

test("license, editable sources and provenance are distributed with third-party meshes", () => {
  for (const file of ["NOTICE.txt", "COPYING.txt", "source/finish.py", "source/skytrails-source.zip",
    "source/livetaiwan-source.zip"]) {
    assert.ok(fs.statSync(path.join(library, file)).size > 1000);
  }
  const catalog = require(path.join(library, "source/catalog.json"));
  for (const [code, spec] of Object.entries(catalog)) {
    const data = fs.readFileSync(path.join(library, code + ".glb"));
    const meta = JSON.parse(data.toString("utf8", 20, 20 + data.readUInt32LE(12)));
    assert.ok(meta.asset.copyright, code);
    if (spec.source.startsWith("Skytrails")) {
      assert.equal(crypto.createHash("sha256").update(data).digest("hex"), spec.sha256);
    } else {
      assert.match(meta.asset.extras.modified, /SatTrack/);
    }
  }
});

test("prefer a type over a family, class, speed or untrusted text", () => {
  assert.equal(resolve({ type_code: " b38m ", model: "B738" }).code, "B38M");
  assert.equal(resolve({ model: "A21N" }).code, "A21N");
  assert.equal(resolve({ type_code: "C72R" }).code, "C72R");
  assert.equal(resolve({ type_code: "H25C" }).name, "Hawker 1000");
  assert.equal(resolve({ type_code: "C82T" }).match, "type");
  assert.equal(resolve({ type_code: "M20T" }).match, "family");
  assert.equal(resolve({ type_code: "M20T" }).code, "M20P");
  assert.equal(resolve({ type_class: "H2T" }).code, "EC35");
  assert.equal(resolve({ type_class: "L2J", wake_category: "H" }).match, "category");
  assert.equal(resolve({ type_code: "../../other", model: "constructor" }).match, "unknown");
  assert.equal(resolve({ icao: "A321", callsign: "B737" }).match, "unknown");
  assert.equal(resolve({ type_code: "GLID" }).match, "category");
  const db = require("../sattrack/data/aircraft_types.json");
  const files = new Set(fs.readdirSync(library));
  for (const [type_code, [model, type_class, wake_category]] of Object.entries(db)) {
    const ac = resolve({ type_code, model, type_class, wake_category });
    assert.ok(files.has(ac.code + ".glb"), type_code);
  }
});

test("headings, selection, equipment changes and missing headings update one entity", () => {
  globalThis.Cesium = {
    ModelGraphics: class { constructor(settings) { Object.assign(this, settings); } },
    Color: { fromCssColorString: s => s },
    Math: { toRadians: d => d * Math.PI / 180 },
    HeadingPitchRoll: class { constructor(h) { this.heading = h; } },
    Transforms: { headingPitchRollQuaternion: (pos, hpr) => [pos, hpr.heading] },
  };
  const ent = {};
  update(ent, { type_code: "C150", heading: 0 }, "north", false);
  assert.deepEqual(ent.orientation, ["north", Math.PI / 2]);
  const old = ent.model;
  update(ent, { type_code: "C150", heading: 90 }, "east", true);
  assert.deepEqual(ent.orientation, ["east", Math.PI]);
  assert.equal(ent.model, old);
  assert.ok(ent.model.minimumPixelSize > 44);
  update(ent, { type_code: "C152", heading: null }, "next", false);
  assert.deepEqual(ent.orientation, ["next", Math.PI]);
  assert.notEqual(ent.model, old);
  assert.equal(ent.model.minimumPixelSize, 44);
});
