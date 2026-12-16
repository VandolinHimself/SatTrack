const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const read = name => fs.readFileSync(path.join(__dirname, "../sattrack/web/static/js", name), "utf8");

test("aircraft camera follows the rendered position across turns and jumps until released", () => {
  const source = read("app.js").split("new PassMonitor();")[0];
  const globe = vm.runInNewContext(source + "\nObject.create(CesiumGlobe.prototype)", {
    URL, document: {currentScript: {src: "https://example.org/app.js"}},
    SatTrackAircraft: {}, SatTrackSatellites: {}, Cesium: {Matrix4: {IDENTITY: "world"}},
  });
  const points = [];
  let position = 20;
  globe.viewer = {camera: {
    lookAt: (p, offset) => points.push([p, offset.range]),
    lookAtTransform: transform => assert.equal(transform, "world"),
  }};
  globe.followIcao = "TST";
  globe._airOffset = {range: 110};
  globe.aircraftEntities = new Map([["TST", {
    show: true, _destination: 99999, _posProp: {getValue: () => position},
  }]]);
  for (position of [20, 50, 40, 30000]) globe._followAircraft();
  globe.userNavigated = true;
  globe._followAircraft();
  assert.deepEqual(points, [[20, 110], [50, 110], [40, 110], [30000, 110]]);
});

test("a returning aircraft resets the ten-second grace period without disturbing free view", () => {
  const source = read("app.js").split("new PassMonitor();")[0];
  const globe = vm.runInNewContext(source + "\nObject.create(CesiumGlobe.prototype)", {
    URL, performance, SatTrackAircraft: {}, SatTrackSatellites: {},
    document: {currentScript: {src: "https://example.org/app.js"},
      getElementById: () => ({classList: {remove() {}}})},
  });
  const station = {lat: 33, lon: -96};
  const flights = [];
  globe.lastData = {observer: station};
  globe.viewer = {entities: {remove() {}}};
  globe.aircraftTrails = new Map();
  globe._flyHome = observer => flights.push(observer);
  for (const free of [false, true]) {
    globe.userNavigated = free;
    globe.followIcao = "A";
    globe.aircraftEntities = new Map([["B", {}], ["A", {}]]);
    globe._pruneAircraft(new Set(), 0);
    assert.equal(globe.aircraftEntities.has("B"), false);
    if (!free) {
      globe._pruneAircraft(new Set(), 9000);
      assert.equal(globe.followIcao, "A");
      globe._pruneAircraft(new Set(["A"]), 9500);
      globe._pruneAircraft(new Set(), 11000);
      globe._pruneAircraft(new Set(), 20999);
      assert.equal(globe.followIcao, "A");
      assert.equal(flights.length, 0);
      globe._pruneAircraft(new Set(), 21000);
    }
    globe._pruneAircraft(new Set(), 22000);
    assert.equal(globe.followIcao, null);
    assert.deepEqual(flights, [station]);
  }
});

test("flyby returns to Station once when the radio is released, even if decoding is skipped", () => {
  const source = read("app.js").split("new PassMonitor();")[0];
  const dash = vm.runInNewContext(source + "\nObject.create(Dashboard.prototype)", {
    performance: {now: () => 100}, URL, document: {currentScript: {src: "https://example.org/app.js"}},
    SatTrackAircraft: {}, SatTrackSatellites: {},
  });
  const station = {lat: 33, lon: -96};
  const actions = [];
  dash.globe = {
    selectSatellite: id => actions.push(id),
    goHome: observer => actions.push(observer),
  };
  dash._syncFollowUi = () => {};
  const update = (phase, pid = 1, aos = "first") => {
    const watcher = dash._stableWatcher({phase, watcher_pid: pid, active_pass: {norad_id: 57166, aos}});
    dash._syncRecordingFocus(watcher, [], station);
  };
  update("waiting");
  update("decoding");
  update("recording");
  update("waiting", 2);
  update("offline");
  update("recording");
  assert.deepEqual(actions, [57166]);
  update("decoding");
  assert.deepEqual(actions, [57166, station]);
  update("decoding");
  update("handoff");
  update("waiting");
  update("recording", 1, "second");
  update("handoff");
  update("idle");
  update("recording", 1, "third");
  update("waiting");
  assert.deepEqual(actions, [57166, station, 57166, station, 57166, station]);
});

test("stale positions expire despite repeated Kismet responses and return on a new fix", () => {
  let now = 0;
  const source = read("app.js").split("new PassMonitor();")[0];
  const dashboard = vm.runInNewContext(source + "\nObject.create(Dashboard.prototype)", {
    performance: {now: () => now}, URL, document: {currentScript: {src: "https://example.org/app.js"}},
    SatTrackAircraft: {}, SatTrackSatellites: {},
  });
  const ac = {icao: "TST", lat: 31, lon: -90, alt_m: 1200, position_ts: 100};
  const sample = () => dashboard._freshTracks({updated_at:new Date(140000 + now).toISOString(), aircraft:[ac]});
  assert.equal(sample().aircraft[0].fix_age_s, 40);
  now = 21000;
  assert.equal(sample().count, 0);
  ac.position_ts = 160;
  assert.equal(sample().count, 1);
  assert.equal(sample().aircraft[0].fix_age_s, 1);
});

test("conflicting legacy status cannot switch an active pass to waiting", () => {
  let now = 0;
  const source = read("app.js").split("new PassMonitor();")[0];
  const dashboard = vm.runInNewContext(source + "\nObject.create(Dashboard.prototype)", {
    performance: {now: () => now}, URL, document: {currentScript: {src: "https://example.org/app.js"}},
    SatTrackAircraft: {}, SatTrackSatellites: {},
  });
  const active = {phase: "recording", capture_id: "meteor"};
  const waiting = {phase: "waiting"};
  const stable = state => dashboard._stableWatcher(state);
  for (let i = 0; i < 12; i++) {
    assert.equal(stable(active), active);
    now += 5000;
    assert.equal(stable(waiting), active);
  }
  assert.equal(stable({phase: "handoff", last_capture: {capture_id: "meteor"}}).phase, "handoff");
  stable(active);
  now += 13000;
  assert.equal(stable(waiting), waiting);
  stable({...active, watcher_pid: 12});
  assert.equal(stable({...waiting, watcher_pid: 12}).phase, "waiting");
});

test("pass monitor waits for a confirmed finish, then accepts a new pass", async () => {
  let now = 0, payload;
  const monitor = vm.runInNewContext(read("pass-monitor.js") + "\nObject.create(PassMonitor.prototype)", {
    performance: {now: () => now}, document: {hidden: false}, AbortSignal,
    fetch: async () => ({ok: true, json: async () => ({...payload})}),
    setTimeout: () => 1, clearTimeout: () => {},
  });
  monitor.render = pass => { monitor.pass = pass; };
  async function poll(phase, id, ok) {
    payload = {phase, id, ok};
    await monitor.poll();
    return monitor.pass.phase;
  }
  assert.equal(await poll("recording", "current"), "recording");
  now += 4000;
  assert.equal(await poll("complete", "current"), "recording");
  assert.equal(await poll("complete", "previous", false), "recording");
  assert.equal(await poll("decoding", "current"), "decoding");
  assert.equal(await poll("complete", "current", false), "complete");
  assert.equal(await poll("recording", "next"), "recording");
  now += 13000;
  assert.equal(await poll("complete", "next"), "complete");
});
