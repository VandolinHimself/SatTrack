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

function localInput(ms) {
  const date = new Date(ms);
  return new Date(ms - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

// The timeline stays in wall-clock time. Receiver gaps are skipped only when
// positioning the playhead, so the chart and the chosen endpoints stay aligned.
function recordedTime(sessions, ms, end, backLimit = null) {
  if (!sessions?.length) return ms;
  let lo = 0, hi = sessions.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (sessions[mid][1] < ms) lo = mid + 1;
    else hi = mid;
  }
  const next = sessions[lo];
  const previous = sessions[lo - 1];
  if (backLimit != null && previous && previous[1] >= backLimit && (!next || ms < next[0]))
    return previous[1];
  return next && next[0] <= end ? Math.max(ms, next[0]) : end;
}

class TrafficReplay {
  constructor(dashboard) {
    this.dash = dashboard;
    this.globe = dashboard.globe;
    this.el = key => document.getElementById("traffic-" + key);
    this.panel = document.getElementById("traffic");
    this.range = this.el("range");
    this.chart = this.el("activity");
    this.chart.onclick = event => {
      const rect = this.chart.getBoundingClientRect();
      this.seek(Math.round(this.start + (event.clientX - rect.left) / rect.width * (this.end - this.start)));
    };
    this.play = this.el("play");
    // PM2 can still be serving the previous HTML while static assets update.
    const speed = this.el("speed");
    if (!speed.querySelector('option[value="25"]')) speed.add(new Option("25×", "25"));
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
    this.setupRangePicker();
    this.range.oninput = () => {
      const ms = Number(this.range.value);
      if (this.active || ms < this.end) this.seek(ms, true);
    };
    this.el("back").onclick = () => {
      const ms = Math.max(this.start, (this.active ? this.time : this.end) - 30000);
      this.seek(recordedTime(this.sessions, ms, this.end, this.start));
    };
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

  setupRangePicker() {
    // Keep the controls usable while an older PM2 process serves cached HTML.
    const summary = this.calendar.querySelector("summary");
    summary.title = "Choose time range";
    summary.setAttribute("aria-label", summary.title);
    const text = document.createElement("span");
    text.textContent = "Range";
    summary.append(text);
    const form = document.createElement("form");
    form.innerHTML = `
      <div><strong>Time range · local time</strong><small id="traffic-available"></small></div>
      <div class="presets" aria-label="Recent traffic">
        <button type="button" data-minutes="15">15m</button>
        <button type="button" data-minutes="60">1h</button>
        <button type="button" data-minutes="360">6h</button>
        <button type="button" data-minutes="1440">24h</button>
        <button type="button" data-minutes="10080">7d</button>
      </div>
      <label>Start<input id="traffic-start" type="datetime-local" step="1" required></label>
      <label>End<input id="traffic-end" type="datetime-local" step="1" required></label>
      <div id="traffic-error" role="alert"></div>
      <button type="submit">Apply range</button>`;
    this.calendar.replaceChildren(summary, form);
    const from = this.el("start"), to = this.el("end"), error = this.el("error");
    const fill = (start, end) => {
      from.value = localInput(start);
      to.value = localInput(end);
      error.textContent = "";
    };
    const fit = () => {
      if (this.calendar.open)
        form.style.maxHeight = Math.max(90, this.panel.getBoundingClientRect().top - 15) + "px";
    };
    window.addEventListener("resize", fit);
    this.calendar.ontoggle = async () => {
      this.pickerRequest?.abort();
      if (!this.calendar.open) return;
      fit();
      if (this.sessions.length) fill(this.start, this.end);
      this.updateAvailability();
      if (this.active) {
        // Replay may have been paused while the station recorded more traffic.
        this.pickerRequest = new AbortController();
        const {signal} = this.pickerRequest;
        try {
          const sessions = await this.get("", signal);
          if (!signal.aborted && sessions.length) {
            this.sessions = sessions;
            this.updateAvailability();
          }
        } catch {
          if (!signal.aborted) error.textContent = "Showing previously loaded availability.";
        }
      }
    };
    form.oninput = () => { error.textContent = ""; };
    form.querySelectorAll("[data-minutes]").forEach(button => {
      button.onclick = () => {
        if (!this.sessions.length) return;
        const end = this.sessions.at(-1)[1];
        fill(Math.max(this.sessions[0][0], end - Number(button.dataset.minutes) * 60000), end);
      };
    });
    form.onsubmit = event => {
      event.preventDefault();
      const start = new Date(from.value).getTime();
      // Include all snapshots in the final second shown by the picker.
      const end = new Date(to.value).getTime() + 999;
      if (!Number.isFinite(start + end) || end <= start + 999) {
        error.textContent = "Choose an end time after the start.";
      } else if (!this.sessions.some(([a, b]) => a <= end && b >= start)) {
        error.textContent = "No recorded traffic in this range.";
      } else if (!this.dash._pendingData?.observer) {
        error.textContent = "Waiting for the station to connect.";
      } else {
        this.interval(Math.max(start, this.sessions[0][0]), Math.min(end, this.sessions.at(-1)[1]));
        void this.seek(this.start);
      }
    };
  }

  updateAvailability() {
    const first = this.sessions[0]?.[0], last = this.sessions.at(-1)?.[1];
    this.el("available").textContent = this.sessions.length
      ? new Date(first).toLocaleString() + " – " + new Date(last).toLocaleString()
      : "Waiting for recorded traffic";
    if (this.calendar.open && this.sessions.length && !this.el("start").value) {
      this.el("start").value = localInput(this.start);
      this.el("end").value = localInput(this.end);
    }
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
      this.message("");
      this.el("controls").hidden = false;
      const end = sessions.at(-1)[1];
      this.interval(Math.max(sessions[0][0], end - 3600000), end);
      this.updateAvailability();
      this.range.value = end;
      this.el("back").disabled = false;
      this.play.disabled = this.start === this.end;
      this.el("next").disabled = true;
    } catch {
      if (!signal.aborted) this.message("Traffic history unavailable");
    }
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
    const multiDay = new Date(start).toDateString() !== new Date(end).toDateString();
    const label = ms => multiDay ? new Date(ms).toLocaleString() : new Date(ms).toLocaleTimeString();
    ends.firstElementChild.textContent = label(start);
    ends.lastElementChild.textContent = label(end);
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
    this.time = recordedTime(this.sessions, Math.max(this.start, Math.min(ms, this.end)), this.end);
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
      this.frames = trafficSegments(frames.filter(([ms]) => ms <= this.end));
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
  }

  paint() {
    const frame = this.frames.findLast(([ms]) => ms <= this.time);
    if (!frame || this.time - frame[0] > 12000 ||
        (this.time === this.end && this.sessions?.length &&
         !this.sessions.some(([a, b]) => a <= this.time && b >= this.time))) {
      this.show([this.time, []]);
    }
    else if (frame !== this.frame) this.show(frame);
    else this.globe.positionReplay(this.time);
    if (this.second !== Math.floor(this.time / 1000) || !this.playing || this.time === this.end) {
      this.second = Math.floor(this.time / 1000);
      this.clock();
    }
  }

  async tick(now) {
    if (!this.playing) return;
    const speed = Number(this.el("speed").value);
    const next = this.time + Math.max(0, now - this.last) * speed;
    this.time = recordedTime(this.sessions, Math.min(this.end, next), this.end);
    this.last = now;
    // Allow at least two seconds of wall time to fetch the next playback window.
    if (!this.prefetch && this.time < this.until && this.until - this.time < Math.max(20000, speed * 2000)) {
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
