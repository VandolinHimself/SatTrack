const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const code = fs.readFileSync(path.join(root, "sattrack/web/static/js/satellite-models.js"), "utf8");
const models = vm.runInNewContext(code + "\nSatTrackSatellites;");
test("configured NORAD IDs get unique self-contained meshes", () => {
  const ids = fs.readFileSync(path.join(root, "satellites.txt"), "utf8").match(/^\d+/gm);
  const uris = new Set();
  for (const id of ids) {
    const model = models.resolve({norad_id: Number(id)});
    assert.equal(model.uri, "/static/satellites/" + id + ".glb");
    assert.ok(model.scale >= 1 && model.viewRange > 0);
    const data = fs.readFileSync(path.join(root, "sattrack/web", model.uri));
    assert.equal(data.toString("utf8", 0, 4), "glTF");
    assert.equal(data.readUInt32LE(8), data.length);
    const meta = JSON.parse(data.toString("utf8", 20, 20 + data.readUInt32LE(12)));
    assert.ok(meta.accessors[0].count > 100);
    assert.ok(!meta.buffers[0].uri);
    uris.add(model.uri);
  }
  assert.equal(uris.size, ids.length);
});
test("unlisted spacecraft never turn into arbitrary URLs", () => {
  for (const id of [999, "../abc", "constructor", null]) {
    assert.equal(models.resolve({norad_id: id}).uri, "/static/satellites/generic.glb");
  }
});
