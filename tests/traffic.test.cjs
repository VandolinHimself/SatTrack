const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname, "../sattrack/web/static/js/traffic.js"), "utf8");
const segments = vm.runInNewContext(src + "\ntrafficSegments");
const recordedTime = vm.runInNewContext(src + "\nrecordedTime");
const plane = lat => ({icao: "A", lat, lon: -96, alt_m: 1234});

test("range selection skips outages in either direction without leaving the selected range", () => {
  const runs = [[1000, 11000], [75000, 85000], [900000, 910000]];
  assert.equal(recordedTime(runs, 5000, 85000), 5000);
  assert.equal(recordedTime(runs, 11000, 85000), 11000);
  assert.equal(recordedTime(runs, 45000, 85000), 75000);
  assert.equal(recordedTime(runs, 45000, 85000, 1000), 11000);
  assert.equal(recordedTime(runs, 45000, 85000, 30000), 75000);
  assert.equal(recordedTime(runs, 86000, 87000), 87000);
});

test("a custom range plays across separate recordings and stops before later fixes", async () => {
  const replay = vm.runInNewContext(src + "\nObject.create(TrafficReplay.prototype)", {
    performance, requestAnimationFrame() {}, cancelAnimationFrame() {},
  });
  Object.assign(replay, {
    sessions: [[0, 10000], [600000, 610000]], start: 8000, end: 605000,
    time: 9000, until: 120000, last: 0, playing: true,
    request: new AbortController(), play: {}, el: () => ({value: "1"}),
    message() {}, clock() {}, show(frame) { this.frame = frame; },
    async get(path) {
      assert.equal(path, "/frames?start=600000");
      return [[600000, [plane(30)]], [605000, [plane(31)]], [610000, [plane(32)]]];
    },
  });
  await replay.tick(2000);
  assert.equal(replay.time, 600000);
  assert.equal(replay.frame[0], 600000);
  await replay.tick(replay.last + 7000);
  assert.equal(replay.time, 605000);
  assert.equal(replay.frame[0], 605000);
  assert.equal(replay.frame[1][0].segment.to.lat, 31);
  assert.equal(replay.playing, false);
});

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

for (const speed of [10, 25]) test(`${speed}× playback preloads the next window and stops at the archive boundary`, async () => {
  const replay = vm.runInNewContext(src + "\nObject.create(TrafficReplay.prototype)", {
    performance, requestAnimationFrame() {}, cancelAnimationFrame() {},
  });
  const requests = [];
  Object.assign(replay, {
    playing: true, start: 0, time: 100000, until: 120000, last: 0, end: 130000,
    request: new AbortController(), play: {}, el: () => ({value: String(speed)}),
    message() {}, clock() {}, show(frame) { this.frame = frame; },
    globe: {positionReplay() {}},
    frames: [[100000, []]],
    async get(path) {
      requests.push(path);
      return [[120000, [plane(30)]], [130000, [plane(31)]]];
    },
  });
  await replay.tick(100);
  assert.equal(replay.time, 100000 + 100 * speed);
  assert.deepEqual(requests, ["/frames?start=120000"]);
  await replay.tick(20000 / speed);
  assert.equal(replay.frame[0], 120000);
  assert.equal(requests.length, 1);
  await replay.tick(replay.last + 2000);
  assert.equal(replay.time, 130000);
  assert.equal(replay.playing, false);
});
