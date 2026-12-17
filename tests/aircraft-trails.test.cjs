const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname, "../sattrack/web/static/js/app.js"), "utf8")
  .split("new PassMonitor();")[0];

function setup(saved) {
  const master = {}, button = {
    setAttribute(key, value) { this[key] = value; },
    getAttribute(key) { return this[key]; },
  };
  const document = {
    currentScript: {src: "https://test/app.js"},
    createElement: () => button, querySelectorAll: () => [],
    getElementById: key => ({
      "globe-light-btn": {before() {}}, "aircraft-paths": master,
    })[key],
  };
  const point = (longitude, latitude, height) => ({longitude, latitude, height});
  const Cesium = {
    Cartographic: {fromCartesian: p => p, fromDegrees: point},
    Cartesian3: {
      fromDegrees: point, fromRadians: point,
      equals: (a, b) => a?.longitude === b.longitude,
      distanceSquared: (a, b) => (a.longitude - b.longitude) ** 2,
    },
    Material: {fromType: (_, options) => options},
    Color: {fromCssColorString: color => ({withAlpha: () => color})},
  };
  const context = {
    URL, AbortController, AbortSignal, document, Cesium, SatTrackAircraft: {}, SatTrackSatellites: {},
    localStorage: {getItem: () => saved, setItem: (key, value) => { saved = value; }},
  };
  const {globe, dash, trailGeometry} = vm.runInNewContext(src + `
    ({globe: Object.create(CesiumGlobe.prototype), dash: Object.create(Dashboard.prototype), trailGeometry})
  `, context);
  const collection = () => ({
    lines: new Set(),
    add(line) { this.lines.add(line); return line; },
    remove(line) { this.lines.delete(line); },
  });
  Object.assign(globe, {
    pathOverrides: new Map(), pathCache: new Map(), pathCursor: 0, aircraftTrails: new Map(),
    routes: collection(), connectors: collection(), aircraftEntities: new Map(),
    viewer: {scene: {requestRender() {}, globe: {getHeight: () => 100}}},
  });
  dash.globe = globe;
  dash._setupPathControls();
  return {globe, button, master, context, point, trailGeometry};
}

test("trails default on and the globe and sidebar controls respect an explicit opt-out", () => {
  const {globe, button, master} = setup(null);
  assert.equal(globe.pathsOn, true);
  assert.equal(master.checked, true);
  button.onclick();
  assert.equal(globe.pathsOn, false);
  assert.equal(master.checked, false);
  master.checked = true;
  master.onchange();
  assert.equal(button["aria-pressed"], "true");
  assert.equal(setup("off").globe.pathsOn, false);
});

test("motion only updates the connector and trails survive a missing archive", async () => {
  const {globe, context, point} = setup();
  const ent = {
    _pendingPath: [1, 2].map(x => ({pos: point(x, 1, 200), stamp: x, height: 200})),
    _posProp: {getValue: () => point(6, 1, 200)},
  };
  globe.aircraftEntities.set("AC", ent);
  context.fetch = async () => ({ok: false, status: 503});
  globe._syncPaths({frameMs: 2});
  await new Promise(resolve => setImmediate(resolve));
  const trail = globe.aircraftTrails.get("AC");
  assert.equal(trail.route.show, true);
  const history = trail.route.positions;
  globe._positionTrail(trail, point(9, 1, 200));
  assert.equal(trail.route.positions, history);
  assert.equal(trail.connector.positions[1].longitude, 9);
  context.fetch = async () => ({ok: true, json: async () => ({
    at: 2, paths: {AC: {points: [[2,1,200], [1,1,200], [0,1,0]]}},
  })});
  await globe._loadPaths(2);
  assert.equal(trail.route.positions.length, 3);
  assert.equal(trail.route.positions[0].height, 104);
  assert.equal(ent._pendingPath.length, 0);
  globe._resetPaths();
  assert.equal(globe.routes.lines.size + globe.connectors.lines.size, 0);
});

test("brief altitude spikes are bridged only in the rendered trail", () => {
  const {point, trailGeometry} = setup();
  const fixes = [4000, 200, 210, 4300, 4500].map((height, x) => ({
    height, pos: point(x, 2, height), floor: 100,
  }));
  const line = trailGeometry(fixes);
  assert.deepEqual(line.map(p => p.height), [4000, 4100, 4200, 4300, 4500]);
  assert.equal(line[1].longitude, 1);
  assert.equal(fixes[1].pos.height, 200);
  assert.equal(trailGeometry(fixes.slice(0, 3)).at(-1).height, 210);
});
