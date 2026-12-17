/* global formatUtc */
"use strict";

// Link successive distinct fixes, without bridging receiver or aircraft gaps.
function trafficSegments(frames) {
  let prior = new Map(), previous;
  for (const [ms, aircraft] of frames) {
    const current = new Map();
    for (const ac of aircraft) {
      const point = {lat: ac.lat, lon: ac.lon, alt_m: ac.alt_m};
      const last = ms - previous <= 12000 && prior.get(ac.icao);
      if (last && last.from.lat === ac.lat && last.from.lon === ac.lon && last.from.alt_m === ac.alt_m) {
        ac.segment = last;
      } else {
        if (last && ms - last.start <= 30000) {
          last.to = point;
          last.end = ms;
        }
        ac.segment = {start: ms, end: ms, from: point, to: point};
      }
      current.set(ac.icao, ac.segment);
    }
    prior = current;
    previous = ms;
  }
  return frames;
}

class TrafficReplay {
  constructor(dashboard) {
    this.dash = dashboard;
    this.globe = dashboard.globe;
    this.el = key => document.getElementById("traffic-" + key);
    this.panel = document.getElementById("traffic");
    this.range = this.el("range");
    this.date = this.el("date");
    this.session = this.el("session");
    this.chart = this.el("activity");
    this.chart.onclick = event => {
      const rect = this.chart.getBoundingClientRect();
      this.seek(Math.round(this.start + (event.clientX - rect.left) / rect.width * (this.end - this.start)));
    };
    this.play = this.el("play");
    this.calendar = this.el("calendar");
    this.el("live").onclick = () => {
      this.calendar.open = false;
      if (this.active) this.close();
      else this.refresh();
    };
    document.addEventListener("pointerdown", e => {
      if (!this.calendar.contains(e.target)) this.calendar.open = false;
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") this.calendar.open = false;
    });
    this.sessions = [];
    this.session.onchange = () => this.select(Number(this.session.value));
    this.date.onchange = () => {
      const t = this.date.valueAsNumber;
      if (!Number.isFinite(t)) return;
      const ms = new Date(this.date.value).getTime();
      const i = this.sessions.findIndex(([start, end]) => ms >= start - 999 && ms <= end);
      if (i < 0) {
        this.pause();
        this.message("No recording at that time. Choose a recorded interval.");
      } else this.select(i, ms);
    };
    this.range.oninput = () => {
      const ms = Number(this.range.value);
      if (ms === this.end && ms === this.sessions.at(-1)?.[1]) {
        if (this.active) this.close();
      } else this.seek(ms, true);
    };
    this.el("back").onclick = () => this.seek((this.active ? this.time : this.end) - 30000);
    this.el("next").onclick = () => this.seek(this.time + 30000);
    this.play.onclick = async () => {
      if (this.playing) return this.pause();
      if (!this.active) await this.seek(Math.max(this.start, this.end - 300000));
      else if (this.time >= this.end) await this.seek(this.start);
      if (!this.active || !this.frame) return;
      this.playing = true;
      this.play.textContent = "Pause";
      this.last = performance.now();
      this.animation = requestAnimationFrame(t => this.tick(t));
    };
    this.liveClock();
    setInterval(() => this.liveClock(), 1000);
    this.refresh();
    setInterval(() => {
      if (!this.active && !document.hidden && !this.calendar.open && document.activeElement !== this.range)
        this.refresh();
    }, 30000);
  }

  liveClock() {
    if (!this.active) this.el("time").textContent = new Date().toLocaleTimeString();
  }

  message(text) { this.el("message").textContent = text; }

  async get(path, signal) {
    const response = await fetch("/api/traffic" + path, {
      cache: "no-store", signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
    });
    if (!response.ok) throw new Error(response.status);
    return response.json();
  }

  open() {
    this.liveRequest?.abort();
    this.dash._view("aircraft");
    this.active = true;
    this.el("live").setAttribute("aria-pressed", "false");
    this.el("live").textContent = "Go live";
    this.el("next").disabled = false;
    document.body.classList.add("replaying");
    document.dispatchEvent(new Event("traffic-mode"));
    this.dash._setConn(this.dash.connected);
    this.dash._renderLegend([], null);
    this.globe.resetTraffic(0);
    this.globe.tracksVersion = null;
    document.getElementById("phase-pill").textContent = "archive";
    document.getElementById("utc-clock").textContent = "—";
    this.observer = this.dash._pendingData.observer;
    void this.globe.flyToObserver(this.observer);
  }

  async refresh() {
    this.liveRequest?.abort();
    this.liveRequest = new AbortController();
    const {signal} = this.liveRequest;
    try {
      const sessions = await this.get("", signal);
      if (signal.aborted) return;
      this.sessions = sessions;
      if (!sessions.length) {
        this.el("controls").hidden = true;
        this.play.disabled = this.el("back").disabled = true;
        this.message("Waiting for recorded traffic");
        return;
      }
      const stamp = ms => new Date(ms).toLocaleString(undefined, {
        month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
      });
      const options = this.sessions.map(([a, b], i) => new Option(stamp(a) + " – " + stamp(b), i));
      this.session.replaceChildren(new Option("Choose a recording", ""), ...options.reverse());
      this.session.options[0].disabled = true;
      this.message("");
      this.el("controls").hidden = false;
      const i = this.sessions.length - 1;
      const [start, end] = sessions[i];
      this.interval(Math.max(start, end - 3600000), end);
      this.range.value = end;
      this.el("back").disabled = false;
      this.play.disabled = this.start === this.end;
      this.el("next").disabled = true;
      this.date.value = "";
    } catch {
      if (!signal.aborted) this.message("Traffic history unavailable");
    }
  }

  select(i, ms) {
    this.session.value = String(i);
    this.interval(...this.sessions[i]);
    return this.seek(ms ?? this.start);
  }

  interval(start, end) {
    this.start = start;
    this.end = end;
    this.activity?.abort();
    this.activity = new AbortController();
    this.loadChart(this.activity.signal);
    this.range.min = this.start;
    this.range.max = this.end;
    const ends = this.panel.querySelector(".traffic-ends");
    ends.firstElementChild.textContent = new Date(this.start).toLocaleTimeString();
    ends.lastElementChild.textContent = new Date(this.end).toLocaleTimeString();
  }

  async loadChart(signal) {
    this.chart.replaceChildren();
    try {
      const counts = await this.get("/activity?start=" + this.start + "&end=" + this.end, signal);
      if (signal.aborted) return;
      const peak = Math.max(1, ...counts);
      this.chart.setAttribute("aria-label", "Peak aircraft per interval, maximum " + Math.max(...counts));
      counts.forEach((n, i) => {
        const bar = document.createElement("i");
        const time = this.start + (this.end - this.start) * i / counts.length;
        bar.style.height = n / peak * 100 + "%";
        bar.title = new Date(time).toLocaleString() + " · " + n + " aircraft";
        this.chart.append(bar);
      });
    } catch {
      if (!signal.aborted) this.chart.textContent = "Activity unavailable";
    }
  }

  async seek(ms, debounce = false) {
    if (!this.dash._pendingData?.observer) return;
    this.calendar.open = false;
    if (!this.active) this.open();
    this.pause();
    this.request?.abort();
    clearTimeout(this.timer);
    this.prefetch = null;
    this.request = new AbortController();
    this.time = Math.max(this.start, Math.min(ms, this.end));
    this.frame = null;
    this.play.disabled = true;
    const following = this.globe.getFollowIcao();
    this.globe.resetTraffic(this.time);
    if (following) void this.globe.flyToObserver(this.observer);
    this.show([this.time, []]);
    this.frame = null;
    this.clock();
    this.message("Loading traffic…");
    if (debounce) this.timer = setTimeout(() => this.load(), 120);
    else await this.load();
  }

  async load() {
    const {signal} = this.request;
    const start = Math.floor(this.time);
    try {
      const pending = this.prefetch;
      this.prefetch = null;
      let frames = pending && start < this.until + 10000 ? await pending : null;
      if (!frames) frames = await this.get("/frames?start=" + start, signal);
      if (signal.aborted) return;
      this.frames = trafficSegments(frames.filter(([ms]) => ms >= this.start && ms <= this.end));
      this.until = frames[frames.length - 1]?.[0] >= this.end ? Infinity : start + 120000;
      this.paint();
      this.play.disabled = this.start === this.end;
      this.message(this.start === this.end ? "Single observation" : "");
    } catch (error) {
      if (signal.aborted) return;
      this.pause();
      this.message("Recording unavailable. Select another time.");
      console.warn("Traffic replay", error);
    }
  }

  show(frame) {
    const [ms, aircraft] = frame;
    const adsb = {replay: true, frameMs: ms, aircraft, count: aircraft.length, online: true, enabled: true};
    const data = {observer: this.observer, adsb, satellites: [], tracks: {}};
    this.frame = frame;
    this.globe.replayTime = this.time ?? ms;
    this.dash._renderAdsb(adsb);
    this.dash._renderLegend([], adsb);
    void this.globe.update(data).then(() => {
      if (!this.active || this.frame !== frame) return;
      this.globe.positionReplay(this.time);
      this.dash._updateDiagnostics();
    });
  }

  clock() {
    const date = new Date(this.time);
    this.range.value = this.time;
    this.el("time").textContent = date.toLocaleString();
    document.getElementById("utc-clock").textContent = formatUtc(date.toISOString());
    if (document.activeElement !== this.date)
      this.date.value = new Date(this.time - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  }

  paint() {
    const frame = this.frames.findLast(([ms]) => ms <= this.time);
    if (!frame || this.time - frame[0] > 12000) throw new Error("No traffic observation");
    if (frame !== this.frame) this.show(frame);
    else this.globe.positionReplay(this.time);
    if (this.second !== Math.floor(this.time / 1000) || !this.playing || this.time === this.end) {
      this.second = Math.floor(this.time / 1000);
      this.clock();
    }
  }

  async tick(now) {
    if (!this.playing) return;
    this.time = Math.min(this.end, this.time + Math.max(0, now - this.last) * Number(this.el("speed").value));
    this.last = now;
    if (!this.prefetch && this.time < this.until && this.until - this.time < 20000) {
      this.prefetch = this.get("/frames?start=" + this.until, this.request.signal).catch(() => null);
    }
    if (this.time >= this.until) {
      const request = this.request;
      await this.load();
      if (this.request !== request || !this.playing) return;
      this.last = performance.now();
    } else this.paint();
    if (this.time >= this.end) this.pause();
    else this.animation = requestAnimationFrame(t => this.tick(t));
  }

  pause() {
    this.playing = false;
    cancelAnimationFrame(this.animation);
    this.play.textContent = "Play";
  }

  close() {
    this.pause();
    this.activity?.abort();
    clearTimeout(this.timer);
    this.request.abort();
    this.active = false;
    this.prefetch = null;
    this.frame = this.frames = null;
    this.el("live").setAttribute("aria-pressed", "true");
    this.el("live").textContent = "Live";
    this.el("next").disabled = true;
    this.el("controls").hidden = true;
    this.play.disabled = this.el("back").disabled = true;
    this.liveClock();
    this.refresh();
    document.body.classList.remove("replaying");
    document.dispatchEvent(new Event("traffic-mode"));
    this.globe.resetTraffic(null);
    this.dash._adsbAt = null;
    this.dash._renderTick = 0;
    this.dash._autoFocusKey = null;
    this.dash._setConn(this.dash.connected);
    this.dash.render(this.dash._pendingData);
    void this.globe.flyToObserver(this.observer);
  }
}
