/* global mmss */
"use strict";

// This small feed runs independently of orbit calculations, Kismet and WebGL.
class PassMonitor {
  constructor() {
    this.panel = document.getElementById("monitor");
    document.addEventListener("traffic-mode", () => this.syncAudio());
    this.el = (id) => document.getElementById("monitor-" + id);
    this.canvas = this.el("wave");
    this.image = this.el("image");
    this.progress = this.panel.querySelector(".monitor-progress");
    this.sound = document.createElement("button");
    this.sound.type = "button";
    this.sound.id = "monitor-sound";
    this.sound.style.cssText = "width:auto;font-size:11px;white-space:nowrap";
    this.el("expand").before(this.sound);
    this.muted = false;
    try { this.muted = localStorage.getItem("sattrack-muted") === "yes"; } catch {}
    this.sound.onclick = () => {
      this.muted = !this.muted && this.context?.state === "running";
      try { localStorage.setItem("sattrack-muted", this.muted ? "yes" : "no"); } catch {}
      if (this.muted) this.stopAudio();
      else this.enableAudio();
      this.soundLabel();
    };
    const unlock = event => {
      if (!this.muted && !this.sound.contains(event.target) && this.context?.state !== "running")
        this.enableAudio();
    };
    document.addEventListener("pointerdown", unlock);
    document.addEventListener("keydown", unlock);
    this.soundLabel();
    this.el("toggle").onclick = () => this.resize(!this.collapsed, false);
    this.el("expand").onclick = () => this.resize(false, !this.expanded);
    this.image.onclick = () => this.resize(false, !this.expanded);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.expanded) this.resize(false, false);
    });
    this.observer = new ResizeObserver(() => this.draw());
    this.observer.observe(this.canvas);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) this.poll();
    });
    this.poll();
  }

  soundLabel() {
    const enabled = !this.muted && this.context?.state === "running";
    this.sound.textContent = !enabled ? "Sound off" : this.audioKind === "signal" ? "RF audio" :
      this.audioKind === "radio" ? "Sound on" : "Sound ready";
    this.sound.title = enabled ? "Mute live pass audio" : "Enable live pass audio";
    this.sound.setAttribute("aria-pressed", String(enabled));
  }

  enableAudio() {
    if (!window.AudioContext) return;
    if (!this.context) {
      this.context = new AudioContext();
      this.gain = this.context.createGain();
      this.gain.gain.value = .35;
      this.gain.connect(this.context.destination);
      this.context.onstatechange = () => {
        this.soundLabel();
        this.syncAudio();
      };
    }
    this.context.resume().then(() => this.syncAudio()).catch(() => this.soundLabel());
  }

  stopAudio() {
    this.playback?.abort();
    this.playback = null;
    this.audioKind = null;
    for (const source of this.sources || []) source.stop();
    this.sources = new Set();
    this.soundLabel();
  }

  syncAudio() {
    const id = this.pass?.phase === "recording" ? this.pass.id : null;
    if (!id || this.muted || document.body.classList.contains("replaying") || this.context?.state !== "running") {
      if (this.playback) this.stopAudio();
      return;
    }
    if (this.playback && this.audioId === id) return;
    this.stopAudio();
    this.audioId = id;
    this.playback = new AbortController();
    void this.listen(id, this.playback.signal);
  }

  async listen(id, signal) {
    const ctx = this.context;
    let cursor = -1, next = 0;
    while (!signal.aborted) {
      let delay = 180;
      try {
        const response = await fetch("/api/monitor/audio/" + encodeURIComponent(id) + "?cursor=" + cursor,
          {cache: "no-store", signal: AbortSignal.any([signal, AbortSignal.timeout(4000)])});
        if (!response.ok) throw new Error(response.status);
        if (response.status !== 204) {
          const samples = new Int16Array(await response.arrayBuffer());
          if (signal.aborted) return;
          const buffer = ctx.createBuffer(1, samples.length, Number(response.headers.get("X-Sample-Rate")));
          const channel = buffer.getChannelData(0);
          for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
          const source = ctx.createBufferSource();
          source.buffer = buffer;
          source.connect(this.gain);
          this.sources.add(source);
          source.onended = () => this.sources.delete(source);
          if (next < ctx.currentTime) next = ctx.currentTime + .38;
          source.start(next);
          next += buffer.duration;
          cursor = Number(response.headers.get("X-Audio-Cursor"));
          this.audioKind = response.headers.get("X-Audio-Source");
          this.soundLabel();
        }
      } catch {
        if (signal.aborted) return;
        this.sound.textContent = "Audio offline";
        delay = 2000;
      }
      await new Promise(resolve => setTimeout(resolve, delay));
    }
  }

  resize(collapsed, expanded) {
    this.collapsed = collapsed;
    this.expanded = expanded;
    this.panel.classList.toggle("collapsed", collapsed);
    this.panel.classList.toggle("expanded", expanded);
    const toggle = this.el("toggle");
    const expand = this.el("expand");
    toggle.setAttribute("aria-expanded", String(!collapsed));
    expand.setAttribute("aria-pressed", String(expanded));
    toggle.title = collapsed ? "Show preview" : "Minimize preview";
    expand.title = expanded ? "Restore preview" : "Expand preview";
    toggle.setAttribute("aria-label", toggle.title);
    expand.setAttribute("aria-label", expand.title);
    this.draw();
  }

  async poll() {
    if (this.busy) return;
    clearTimeout(this.timer);
    if (document.hidden && !this.playback) return;
    this.busy = true;
    let delay = 3000;
    try {
      const response = await fetch("/api/monitor", {
        cache: "no-store", signal: AbortSignal.timeout(5500),
      });
      if (!response.ok) throw new Error(response.status);
      const pass = await response.json();
      if (pass) {
        if (pass.phase !== "complete") this.lastActive = performance.now();
        else if (this.pass && this.pass.phase !== "complete" &&
                 performance.now() - this.lastActive < 12000 &&
                 (pass.ok == null || pass.id !== this.pass.id)) {
          // A waiting heartbeat has no completion result. Keep sampling this
          // same recording until an actual result arrives or heartbeats stop.
          if (pass.id !== this.pass.id) {
            delay = 500;
            return;
          }
          pass.phase = this.pass.phase;
          pass.recording = this.pass.recording;
          pass.lrpt = this.pass.lrpt;
        }
        this.render(pass);
        if (pass.phase !== "complete") delay = pass.image || this.collapsed ? 1000 : 320;
      } else {
        this.stopAudio();
        this.pass = null;
        this.panel.hidden = true;
      }
    } catch {
      this.stopAudio();
      if (!this.panel.hidden) {
        this.panel.dataset.phase = "offline";
        this.el("state").textContent = "Feed paused";
      }
    } finally {
      this.busy = false;
      this.timer = setTimeout(() => this.poll(), delay);
    }
  }

  render(pass) {
    const changed = this.pass?.id !== pass.id;
    const previous = this.pass;
    this.pass = pass;
    if (pass.phase === "recording" && !this.muted && !this.context) this.enableAudio();
    this.syncAudio();
    if (changed) {
      this.revision = this.loading = null;
      this.image.removeAttribute("src");
      this.image.hidden = true;
      this.resize(false, false);
      this.image.alt = pass.satellite + " received image";
    }
    this.panel.hidden = false;
    this.panel.dataset.phase = pass.phase;
    const done = pass.phase === "complete";
    this.el("state").textContent = done ? "Last pass" :
      pass.phase === "decoding" ? "Decoding" : "Recording";
    const rec = pass.recording;
    this.el("time").textContent = rec
      ? mmss(rec.elapsed_s) + " / " + mmss(rec.elapsed_s + rec.ends_in_s)
      : new Date(pass.aos).toLocaleString(undefined, {
          month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
        });
    this.progress.hidden = !rec;
    if (rec) {
      this.progress.firstElementChild.style.width =
        100 * rec.elapsed_s / Math.max(1, rec.elapsed_s + rec.ends_in_s) + "%";
    }
    this.el("name").textContent = pass.satellite;
    const lrpt = pass.lrpt;
    const frequency = lrpt?.selected_mhz || lrpt?.channels_mhz?.join(" / ") || pass.freq_mhz;
    this.el("frequency").textContent = frequency ? frequency + " MHz" : "";
    const reception = {
      acquiring: "Searching for LRPT lock",
      symbols: "Receiving LRPT symbols",
      no_lock: "No LRPT signal lock",
      no_packets: "No image packets",
      failed: "Receiver failed",
    }[lrpt?.state];
    const wave = pass.wave;
    this.canvas.hidden = !wave || !!pass.waterfall;
    this.panel.classList.toggle("has-image", !!(pass.image || pass.waterfall));
    const message = this.el("message");
    message.hidden = !!(wave || this.revision);
    const label = this.el("source");
    const detail = this.el("detail");
    if (pass.image) {
      label.textContent = pass.preview ? (done ? "Partial image" : "Decoded preview") : "Decoded image";
      detail.textContent = this.revision ? this.image.naturalWidth + " × " + this.image.naturalHeight : "";
      message.textContent = "Receiving frame…";
      if (pass.image !== this.revision && pass.image !== this.loading) this.loadFrame(pass.image);
    } else if (pass.waterfall) {
      label.textContent = "RF waterfall";
      detail.textContent = reception || (done ? "No image packets" : "Listening for image packets");
      message.textContent = "Reading radio signal…";
      this.image.alt = "Received radio power by frequency and time";
      if (pass.waterfall !== this.revision && !this.loading) this.loadFrame(pass.waterfall);
    } else if (wave) {
      label.textContent = (wave.channel + " · " + (wave.rate / 1000) + " kHz");
      if (pass.imaging) label.textContent = reception || (done ? "No image decoded" : "Waiting for image");
      detail.textContent = wave.dbfs.toFixed(1) + " dBFS · " +
        (wave.seconds < 1 ? Math.round(wave.seconds * 1000) + " ms" : wave.seconds.toFixed(1) + " s");
      if (changed || previous.wave?.offset !== wave.offset || wave.channel !== "Audio") this.draw();
    } else {
      message.textContent = reception || (done ? (pass.imaging ? "No image decoded" : "No samples recorded")
        : pass.imaging ? "Waiting for image data…" : "Waiting for samples…");
      label.textContent = (pass.decoder || "SDR").replaceAll("_", " ").toUpperCase();
      detail.textContent = pass.ok === false ? "Capture failed" : "";
    }
  }

  async loadFrame(revision) {
    // Double-buffer so a superseded or incomplete frame never blanks a good one.
    const next = new Image();
    this.loading = revision;
    next.src = "/api/monitor/image/" + encodeURIComponent(revision);
    try {
      await next.decode();
      if ((this.pass.image || this.pass.waterfall) !== revision) return;
      this.revision = revision;
      this.image.src = next.src;
      this.image.hidden = false;
      this.el("message").hidden = true;
      if (this.pass.image) {
        this.image.alt = this.pass.satellite + " received image";
        this.el("detail").textContent = next.naturalWidth + " × " + next.naturalHeight;
      }
    } catch {
      if (!this.revision) this.el("message").textContent = "Waiting for next frame…";
    } finally {
      if (this.loading === revision) this.loading = null;
    }
  }

  draw() {
    const peaks = this.pass?.wave?.peaks;
    const canvas = this.canvas;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (!peaks?.length || !w || !h || this.collapsed) return;
    const ratio = Math.min(devicePixelRatio, 2);
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    ctx.lineWidth = 1;
    ctx.strokeStyle = "rgba(123,201,221,0.13)";
    ctx.beginPath();
    for (let x = 0; x < w; x += w / 10) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
    }
    for (let y = h / 6; y < h; y += h / 6) {
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
    }
    ctx.stroke();
    const max = peaks.reduce((a, b) => Math.max(a, Math.abs(b)), 64);
    const scale = (h * 0.44) / max;
    const step = w / (peaks.length / 2 - 1);
    const gradient = ctx.createLinearGradient(0, 0, 0, h);
    gradient.addColorStop(0, "#a1ffe5");
    gradient.addColorStop(0.5, "#32dce5");
    gradient.addColorStop(1, "#348bde");
    ctx.strokeStyle = gradient;
    ctx.lineWidth = Math.max(1, step * 0.85);
    ctx.beginPath();
    for (let i = 0; i < peaks.length; i += 2) {
      const x = i / 2 * step;
      ctx.moveTo(x, h / 2 - peaks[i] * scale + 0.5);
      ctx.lineTo(x, h / 2 - peaks[i + 1] * scale - 0.5);
    }
    ctx.stroke();
  }
}
