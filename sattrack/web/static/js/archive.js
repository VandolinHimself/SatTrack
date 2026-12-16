"use strict";

const el = id => document.getElementById(id);
const api = "/api/archive";
const utc = iso => new Date(iso).toISOString().slice(0, 19).replace("T", " ") + " UTC";
const duration = ms => new Date(ms).toISOString().slice(11, 19);
const url = (pass, kind, index = 0) =>
  api + "/" + encodeURIComponent(pass.id) + "/" + kind + "/" + index + "?v=" + pass.revision;
let current, offset = 0, playing = false, timer, searchTimer, listRequest, passRequest, imageToken = 0;
const limit = 24;

async function read(path, signal) {
  const response = await fetch(path, { signal, cache: "no-store" });
  if (!response.ok) throw new Error(response.status);
  return response.json();
}

function empty(title, message) {
  pause();
  ++imageToken;
  current = null;
  el("player").hidden = true;
  el("empty").hidden = false;
  el("empty").querySelector("h2").textContent = title;
  el("empty").querySelector("p").textContent = message;
}

function productLabel(pass) {
  // A rolling upgrade can serve the old API with the new player.
  if (pass.noisy || pass.products?.[0]?.label.endsWith("_unverified")) return "Unverified · noise";
  return pass.partial ? "Partial image" : "Final image";
}

function row(pass) {
  const button = document.createElement("button");
  button.dataset.id = pass.id;
  const thumb = new Image();
  thumb.loading = "lazy";
  thumb.alt = "";
  thumb.src = url(pass, "thumb");
  const info = document.createElement("span");
  const name = document.createElement("strong");
  name.textContent = pass.satellite;
  const date = document.createElement("small");
  date.textContent = utc(pass.aos);
  const type = document.createElement("small");
  type.textContent = pass.frame_count ? "▶ Replay · " + pass.frame_count + " frames" : productLabel(pass);
  if (pass.frame_count) type.className = "replay";
  info.append(name, date, type);
  button.append(thumb, info);
  button.onclick = () => {
    select(pass.id);
    if (matchMedia("(max-width:780px)").matches) window.scrollTo(0, 0);
  };
  return button;
}

async function browse(start = 0) {
  listRequest?.abort();
  passRequest?.abort();
  listRequest = new AbortController();
  const query = el("search").value.trim();
  const replays_only = el("only").checked;
  const params = new URLSearchParams({ offset: start, limit, query, replays_only });
  el("count").textContent = "Loading…";
  try {
    const data = await read(api + "?" + params, listRequest.signal);
    offset = data.offset;
    el("count").textContent = data.total + (data.total === 1 ? " pass" : " passes");
    el("pages").hidden = data.total <= limit;
    el("newer").disabled = offset === 0;
    el("older").disabled = offset + limit >= data.total;
    el("catalog").replaceChildren(...data.items.map(row));
    el("catalog").scrollTop = 0;
    if (!data.items.length) {
      if (offset) return browse();
      return query || replays_only
        ? empty("No matching passes", "Try another date or satellite, or clear the replay filter.")
        : empty("No decoded passes yet", "Completed satellite images will appear here after a successful decode.");
    }
    await select(data.items.find(p => p.id === current?.id)?.id || data.items[0].id);
  } catch (e) {
    if (e.name === "AbortError") return;
    el("count").textContent = "Unavailable";
    empty("Archive unavailable", "Refresh to try again.");
  }
}

function pause() {
  clearTimeout(timer);
  playing = false;
  el("play").textContent = current && !current.frames.length ? "Reveal" : "Replay";
}

function zoom(on) {
  el("stage").classList.toggle("zoomed", on);
  el("zoom").textContent = on ? "Fit" : "1:1";
  el("stage").scrollTo(0, 0);
}

async function select(id) {
  passRequest?.abort();
  passRequest = new AbortController();
  empty("Opening pass…", "");
  document.querySelectorAll("#catalog button").forEach(b =>
    b.setAttribute("aria-current", String(b.dataset.id === id)));
  try {
    const data = await read(api + "/" + encodeURIComponent(id), passRequest.signal);
    current = data;
    el("name").textContent = data.satellite;
    el("date").textContent = utc(data.aos);
    el("meta").textContent = [
      data.max_elevation_deg + "° peak elevation", data.freq_mhz && data.freq_mhz + " MHz",
      data.decoder?.replaceAll("_", " ").toUpperCase(),
    ].filter(Boolean).join(" · ");
    el("product").replaceChildren(...data.products.map(p => new Option(p.label, p.index)));
    el("product").hidden = data.products.length < 2;
    el("empty").hidden = true;
    el("player").hidden = false;
    el("picture").hidden = true;
    zoom(false);
    chooseProduct();
  } catch (e) {
    if (e.name !== "AbortError") empty("Pass unavailable", "Refresh the archive or select another pass.");
  }
}

function chooseProduct() {
  pause();
  const replay = el("product").value === "0" ? current.frames.length : 0;
  el("controls").hidden = !!current.frames.length && !replay;
  el("speed").hidden = !replay;
  el("seek").max = replay || 100;
  el("explanation").textContent = replay
    ? "Recorded decoder previews · time since the recorder started · ends on the final image"
    : current.frames.length ? "Select the primary image to replay this pass."
    : "Reveal uncovers the saved image from top to bottom. Original reception timing is unavailable.";
  showFrame(+el("seek").max);
}

async function showFrame(i) {
  const ticket = ++imageToken;
  const pass = current;
  const frame = pass.frames[i];
  const product = pass.products[+el("product").value];
  const isStill = !pass.frames.length;
  const urlToLoad = frame ? url(pass, "frame", i) : url(pass, "product", product.index);
  el("seek").value = i;
  const picture = el("picture");
  if (picture.getAttribute("src") !== urlToLoad || picture.hidden) {
    const img = new Image();
    img.src = urlToLoad;
    const spinner = setTimeout(() => {
      if (ticket === imageToken) el("loading").textContent = "Loading image…";
    }, 400);
    try {
      await img.decode();
    } catch {
      if (ticket === imageToken) {
        pause();
        el("loading").textContent = "Image unavailable. Try another frame.";
      }
      return;
    } finally {
      clearTimeout(spinner);
    }
    if (ticket !== imageToken) return;
    picture.src = urlToLoad;
    picture.alt = pass.satellite + " · " + (frame ? "recorded preview " + (i+1) : product.label);
    picture.hidden = false;
  }
  el("loading").textContent = "";
  picture.style.clipPath = isStill && i < 100 ? "inset(0 0 " + (100-i) + "% 0)" : "";
  el("kind").textContent = frame ? "Recorded replay" : isStill && i < 100 ? "Image reveal" : productLabel(pass);
  el("progress").textContent = frame
    ? duration(frame.elapsed_ms) + " · " + (i+1) + "/" + pass.frames.length
    : product.width + " × " + product.height;
  if (!playing) return;
  if (i >= +el("seek").max) return pause();
  const next = pass.frames[i+1];
  const delay = isStill ? 70 : next ? (next.elapsed_ms-frame.elapsed_ms) / +el("speed").value : 700;
  timer = setTimeout(() => showFrame(i+1), Math.max(60, delay));
}

el("play").onclick = () => {
  if (playing) return pause();
  playing = true;
  el("play").textContent = "Pause";
  const seek = el("seek");
  showFrame(+seek.value >= +seek.max ? 0 : +seek.value);
};
el("seek").oninput = () => { pause(); showFrame(+el("seek").value); };
el("speed").onchange = () => { if (playing) { clearTimeout(timer); showFrame(+el("seek").value); } };
el("product").onchange = chooseProduct;
el("picture").onclick = el("zoom").onclick = () => zoom(!el("stage").classList.contains("zoomed"));
el("full").hidden = !document.fullscreenEnabled;
el("full").onclick = () => document.fullscreenElement ? document.exitFullscreen() : el("player").requestFullscreen();
el("search").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => browse(), 250); };
el("only").onchange = () => browse();
el("refresh").onclick = () => browse();
el("newer").onclick = () => browse(Math.max(0, offset-limit));
el("older").onclick = () => browse(offset+limit);
document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); });
browse();
