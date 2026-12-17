const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname, "../sattrack/web/static/js/traffic.js"), "utf8");
const segments = vm.runInNewContext(src + "\ntrafficSegments");
const plane = lat => ({icao: "A", lat, lon: -96, alt_m: 1234});

test("repeated observations share one continuous flight segment", () => {
  const frames = segments([[1000,[plane(30)]], [3000,[plane(30)]], [5000,[plane(31)]]]);
  const first = frames[0][1][0].segment;
  assert.equal(first, frames[1][1][0].segment);
  assert.equal(first.start, 1000);
  assert.equal(first.end, 5000);
  assert.equal(first.to.lat, 31);
});

test("no interpolation across loss of contact or a recording outage", () => {
  const frames = segments([[0,[plane(30)]], [2000,[]], [4000,[plane(31)]], [19000,[plane(32)]]]);
  for (const [, planes] of frames) for (const {segment} of planes) {
    assert.equal(segment.start, segment.end);
  }
});

test("playback preloads the next window and stops at the archive boundary", async () => {
  const replay = vm.runInNewContext(src + "\nObject.create(TrafficReplay.prototype)", {
    performance, requestAnimationFrame() {}, cancelAnimationFrame() {},
  });
  const requests = [];
  Object.assign(replay, {
    playing: true, start: 0, time: 100000, until: 120000, last: 0, end: 130000,
    request: new AbortController(), play: {}, el: () => ({value: "10"}),
    message() {}, clock() {}, show(frame) { this.frame = frame; },
    globe: {positionReplay() {}},
    frames: [[100000, []]],
    async get(path) {
      requests.push(path);
      return [[120000, [plane(30)]], [130000, [plane(31)]]];
    },
  });
  await replay.tick(100);
  assert.deepEqual(requests, ["/frames?start=120000"]);
  await replay.tick(2000);
  assert.equal(replay.frame[0], 120000);
  assert.equal(requests.length, 1);
  await replay.tick(replay.last + 2000);
  assert.equal(replay.time, 130000);
  assert.equal(replay.playing, false);
});
