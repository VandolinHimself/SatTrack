/**
 * SatTrack dashboard — CesiumJS geospatial globe (Esri World Imagery).
 */
/* global Cesium, SatTrackAircraft, SatTrackEarth, SatTrackSatellites, PassMonitor */

// During an in-place update an older dashboard process can still serve its
// original HTML alongside newer static files. Load missing model libraries
// independently so one unavailable script can't blank the other layer.
const assetQuery = new URL(document.currentScript.src).search;
function loadModelLibrary(name) {
  const script = document.createElement("script");
  script.src = "/static/js/" + name + ".js" + assetQuery;
  script.onerror = () => console.warn("Model library unavailable:", name);
  document.head.appendChild(script);
}
if (typeof SatTrackSatellites === "undefined") loadModelLibrary("satellite-models");
if (document.head && (typeof SatTrackAircraft === "undefined" || !SatTrackAircraft.measure)) {
  const library = document.createElement("script");
  library.src = "/static/js/aircraft-models.js" + assetQuery;
  document.head?.appendChild(library);
}

function setEntityPosition(entity, cartesian) {
  if (!entity._posProp) {
    entity._posProp = new Cesium.ConstantPositionProperty(cartesian);
    entity.position = entity._posProp;
  } else {
    entity._posProp.setValue(cartesian);
  }
}

function setPolylinePositions(entity, cartesians) {
  if (!entity._lineProp) {
    entity._lineProp = new Cesium.ConstantProperty(cartesians);
    entity.polyline.positions = entity._lineProp;
  } else {
    entity._lineProp.setValue(cartesians);
  }
}

function hexColor(hex) {
  return Cesium.Color.fromCssColorString(hex || "#94a3b8");
}

function formatLocal(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatUtc(iso) {
  if (!iso) return "—";
  return new Date(iso).toISOString().slice(11, 19) + " UTC";
}

function mmss(seconds) {
  seconds = Math.max(0, Math.floor(seconds));
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function aosCountdown(aosIso) {
  const sec = (new Date(aosIso) - Date.now()) / 1000;
  return sec > 0 ? mmss(sec) : "now";
}

function altColorHex(altM) {
  const ft = (altM || 0) * 3.28084;
  if (ft < 5000) return "#fbbf24";
  if (ft < 18000) return "#fb923c";
  if (ft < 35000) return "#f472b6";
  return "#e2e8f0";
}

// Some receivers alternate between aircraft and near-ground altitudes at the
// same location. Only bridge brief, kilometre-scale excursions bounded by
// consistent readings. Preserve the measured coordinates and both endpoints.
function trailGeometry(fixes) {
  const points = fixes.map(fix => fix.pos);
  for (let i = 1; i < fixes.length - 1; i++) {
    const before = fixes[i - 1].height;
    const jump = fixes[i].height - before;
    if (Math.abs(jump) < 1000) continue;
    for (let j = i + 1; j < fixes.length && j <= i + 3; j++) {
      const delta = fixes[j].height - before;
      if (Math.abs(delta) > 600) {
        if (Math.sign(delta) !== Math.sign(jump)) break;
        continue;
      }
      for (let k = i; k < j; k++) {
        const {longitude, latitude} = Cesium.Cartographic.fromCartesian(fixes[k].pos);
        const height = before + delta * (k - i + 1) / (j - i + 1);
        points[k] = Cesium.Cartesian3.fromRadians(longitude, latitude, Math.max(fixes[k].floor, height));
      }
      i = j;
      break;
    }
  }
  return points;
}

class CesiumGlobe {
  constructor(containerId, { onEntityPick, onFollowChange } = {}) {
    this.containerId = containerId;
    this.onEntityPick = onEntityPick;
    this.onFollowChange = onFollowChange;
    this.viewer = null;
    this.followNorad = null;
    this.followIcao = null;
    this.userNavigated = false;
    this.lastData = null;
    this.satEntities = new Map();
    this.satEntitiesByNorad = new Map();
    this.trackEntities = new Map();
    this.aircraftEntities = new Map();
    this.aircraftTrails = new Map();
    this.pathCache = new Map();
    this.pathCursor = 0;
    this.pathsOn = true;
    this.pathOverrides = new Map();
    this.lookLine = null;
    this.observerEntity = null;
    this.tracksVersion = -1;

    this.ready = this._init();
  }

  async _init() {
    // baseLayer: false — skip Cesium Ion (needs token; otherwise solid blue globe).
    this.viewer = new Cesium.Viewer(this.containerId, {
      baseLayer: false,
      animation: false,
      timeline: false,
      fullscreenButton: false,
      vrButton: false,
      geocoder: false,
      homeButton: false,
      infoBox: false,
      sceneModePicker: false,
      navigationHelpButton: false,
      baseLayerPicker: false,
      selectionIndicator: true,
      shouldAnimate: false,
      requestRenderMode: true,
      maximumRenderTimeChange: Infinity,
    });

    SatTrackEarth.install(this.viewer);
    // Keep moving endpoints out of the route geometry batch. Updating a static
    // polyline entity each frame can prevent Cesium from finishing its rebuild.
    const primitives = this.viewer.scene.primitives;
    this.routes = primitives.add(new Cesium.PolylineCollection());
    this.connectors = primitives.add(new Cesium.PolylineCollection());
    // Only the sun and celestial objects use the clock. Earth remains fixed.
    this.viewer.clock.shouldAnimate = true;
    this.viewer.clock.clockStep = Cesium.ClockStep.SYSTEM_CLOCK;
    this.viewer.targetFrameRate = 30;
    // Apply the lock after Cesium's terrain and camera controls have updated.
    this.viewer.scene.preRender.addEventListener(() => this._followAircraft());

    this.viewer.cesiumWidget.creditContainer.classList.add("cesium-credit-compact");

    const handler = this.viewer.screenSpaceEventHandler;
    handler.setInputAction(() => {
      if (this.followNorad != null || this.followIcao != null) {
        this._cancelApproach();
        this.userNavigated = true;
        this.viewer.trackedEntity = undefined;
        const hint = document.getElementById("follow-hint");
        if (hint) {
          hint.textContent = "Free view — click a satellite or aircraft to follow";
        }
      }
    }, Cesium.ScreenSpaceEventType.LEFT_DOWN);
    handler.setInputAction((delta) => {
      if (this.followNorad != null && !this.userNavigated && this._satOffset) {
        const range = this._satOffset.range * (delta > 0 ? 0.82 : 1.22);
        this._satOffset.range = Cesium.Math.clamp(range, 38, 8000000);
        this._followSpacecraft();
        this.viewer.scene.requestRender();
      } else if (this.followIcao && !this.userNavigated && this._airOffset) {
        const range = this._airOffset.range * (delta > 0 ? 0.82 : 1.22);
        this._airOffset.range = Cesium.Math.clamp(range, this._airMinRange, 8000000);
        this._followAircraft();
        this.viewer.scene.requestRender();
      }
    }, Cesium.ScreenSpaceEventType.WHEEL);
    handler.setInputAction((click) => {
      const picked = this.viewer.scene.pick(click.position);
      if (!Cesium.defined(picked) || !picked.id?.id) return;
      const entityId = picked.id.id;
      if (entityId.startsWith("adsb-")) {
        this.onEntityPick?.({ type: "aircraft", id: entityId.slice(5) });
        return;
      }
      const satMatch = entityId.match(/^sat-(\d+)-/);
      if (satMatch) {
        this.onEntityPick?.({ type: "satellite", id: parseInt(satMatch[1], 10) });
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

    this.lookLine = this.viewer.entities.add({
      id: "look-line",
      show: false,
      polyline: {
        positions: [],
        width: 2,
        material: new Cesium.PolylineDashMaterialProperty({
          color: Cesium.Color.fromCssColorString("#22d3ee"),
          dashLength: 12,
        }),
        arcType: Cesium.ArcType.NONE,
      },
    });

    return this.viewer;
  }

  async _ensureReady() {
    await this.ready;
  }

  _observerPosition(observer) {
    return Cesium.Cartesian3.fromDegrees(
      observer.lon,
      observer.lat,
      observer.elev_m || 180,
    );
  }

  _upsertObserver(observer) {
    if (!observer) return;
    const pos = this._observerPosition(observer);
    const label = observer.name || "Plano, TX";

    if (!this.observerEntity) {
      this.observerEntity = this.viewer.entities.add({
        id: "ground-station",
        position: pos,
        point: {
          pixelSize: 14,
          color: Cesium.Color.fromCssColorString("#4ade80"),
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 2,
          disableDepthTestDistance: 300000,
        },
        ellipse: {
          semiMajorAxis: 95000,
          semiMinorAxis: 95000,
          material: Cesium.Color.fromCssColorString("#4ade80").withAlpha(0.025),
          outline: true,
          outlineColor: Cesium.Color.fromCssColorString("#4ade80").withAlpha(0.85),
          outlineWidth: 2,
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
        },
        label: {
          text: label,
          font: "600 13px JetBrains Mono, monospace",
          fillColor: Cesium.Color.fromCssColorString("#4ade80"),
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new Cesium.Cartesian2(0, -22),
          disableDepthTestDistance: 300000,
        },
      });
    } else {
      setEntityPosition(this.observerEntity, pos);
      this.observerEntity.label.text = label;
    }

    const obsLabel = document.getElementById("observer-label");
    if (obsLabel) obsLabel.textContent = label;
  }

  _trackPositions(points) {
    const flat = [];
    for (const p of points) {
      flat.push(p.lon, p.lat, (p.alt_km || 0) * 1000);
    }
    return Cesium.Cartesian3.fromDegreesArrayHeights(flat);
  }

  async update(data) {
    await this._ensureReady();
    this.lastData = data;

    const { observer, satellites, tracks, watcher } = data;
    this._upsertObserver(observer);

    const targetName =
      watcher?.active_pass?.satellite ||
      watcher?.next_pass?.satellite ||
      data.next_pass?.satellite;
    const targetNorad =
      watcher?.active_pass?.norad_id ??
      watcher?.next_pass?.norad_id ??
      data.next_pass?.norad_id ??
      satellites?.find((s) => s.name === targetName)?.norad_id ??
      null;
    const isLivePass =
      watcher?.phase === "recording" || watcher?.phase === "decoding";

    const seenSats = new Set();
    const seenTracks = new Set();

    for (const sat of satellites || []) {
      seenSats.add(sat.name);
      const color = hexColor(sat.color);
      const isTarget = sat.norad_id === targetNorad;
      const isSelected = sat.norad_id === this.followNorad;
      const emphasis = isSelected || (this.followNorad == null && isTarget);
      const altM = (sat.alt_km || 400) * 1000;
      const pos = Cesium.Cartesian3.fromDegrees(sat.lon, sat.lat, altM);

      let ent = this.satEntities.get(sat.name);
      if (!ent) {
        ent = this.viewer.entities.add({
          id: `sat-${sat.norad_id}-${sat.name}`,
          name: sat.name,
          position: pos,
          label: {
            distanceDisplayCondition: new Cesium.DistanceDisplayCondition(1200, 60000000),
            text: sat.name,
            font: "12px JetBrains Mono, monospace",
            fillColor: color,
            outlineColor: Cesium.Color.BLACK,
            outlineWidth: 2,
            style: Cesium.LabelStyle.FILL_AND_OUTLINE,
            pixelOffset: new Cesium.Cartesian2(0, -41),
            show: false,
          },
        });
        this.satEntities.set(sat.name, ent);
        this.satEntitiesByNorad.set(sat.norad_id, ent);
      }

      ent.show = true;
      if (!ent._posProp) setEntityPosition(ent, pos);
      if (!Cesium.Cartesian3.equals(pos, ent._destination)) {
        const now = performance.now();
        const start = ent._posProp.getValue();
        const span = now - (ent._fixTime ?? now);
        ent._destination = pos;
        ent._fixTime = now;
        if (span > 0 && span < 6000 && Cesium.Cartesian3.distance(start, pos) < 55000) {
          ent._motion = { start, now, duration: Math.max(400, span) };
          this._animatePositions();
        } else {
          ent._motion = null;
          setEntityPosition(ent, pos);
        }
      }
      if (typeof SatTrackSatellites !== "undefined") {
        SatTrackSatellites.update(ent, sat, pos, emphasis);
      }
      ent.label.fillColor = isLivePass && isTarget ? Cesium.Color.fromCssColorString("#fb923c") : color;
      ent.label.show = isSelected || isTarget;
      ent.label.text = `${sat.name}\nel ${sat.elevation_deg.toFixed(1)}° az ${sat.azimuth_deg.toFixed(0)}°`;

      const trackPoints = tracks?.[sat.name];
      if (trackPoints?.length > 1 && data.tracks_version !== this.tracksVersion) {
        seenTracks.add(sat.name);
        const positions = this._trackPositions(trackPoints);
        let track = this.trackEntities.get(sat.name);
        if (!track) {
          track = this.viewer.entities.add({
            id: `track-${sat.name}`,
            polyline: {
              positions,
              width: emphasis ? 3 : 1.5,
              material: color.withAlpha(emphasis ? 0.9 : 0.28),
              arcType: Cesium.ArcType.NONE,
            },
          });
          this.trackEntities.set(sat.name, track);
        } else {
          setPolylinePositions(track, positions);
          track.polyline.width = emphasis ? 3 : 1.5;
          track.polyline.material = color.withAlpha(emphasis ? 0.9 : 0.28);
        }
        track.show = true;
      } else if (trackPoints?.length > 1) {
        seenTracks.add(sat.name);
      }
    }

    if (data.tracks_version != null && data.tracks_version !== this.tracksVersion) {
      this.tracksVersion = data.tracks_version;
    }

    for (const [name, ent] of this.satEntities) {
      if (!seenSats.has(name)) ent.show = false;
    }
    for (const [name, ent] of this.trackEntities) {
      if (!seenTracks.has(name)) ent.show = false;
    }

    const lineSat = this.followNorad != null
      ? satellites?.find((s) => s.norad_id === this.followNorad)
      : satellites?.find((s) => s.norad_id === targetNorad);

    if (lineSat && observer) {
      this.lookLine.show = this.followNorad == null || this.userNavigated;
      const isLive = watcher?.phase === "recording" || watcher?.phase === "decoding";
      if (this._lookLineLive !== isLive) {
        this._lookLineLive = isLive;
        const lineColor = isLive ? "#fb923c" : "#22d3ee";
        this.lookLine.polyline.material = new Cesium.PolylineDashMaterialProperty({
          color: Cesium.Color.fromCssColorString(lineColor),
          dashLength: isLive ? 8 : 12,
        });
        this.lookLine.polyline.width = isLive ? 3 : 2;
      }
      setPolylinePositions(this.lookLine, [
        this._observerPosition(observer),
        Cesium.Cartesian3.fromDegrees(lineSat.lon, lineSat.lat, (lineSat.alt_km || 400) * 1000),
      ]);
    } else {
      this.lookLine.show = false;
    }

    const label = document.getElementById("reticle-label");
    const isLive = watcher?.phase === "recording" || watcher?.phase === "decoding";
    label.classList.toggle("visible", !!lineSat);
    label.classList.toggle("recording", isLive && !!lineSat);
    if (lineSat) {
      const prefix = isLive
        ? watcher?.phase === "decoding"
          ? "DEC · "
          : "REC · "
        : "";
      label.textContent = `${prefix}${lineSat.name} · el ${lineSat.elevation_deg.toFixed(1)}° · az ${lineSat.azimuth_deg.toFixed(0)}°`;
    }

    this._followSpacecraft();
    this._updateAircraft(data.adsb);
    this._followAircraft();
    this.viewer.scene.requestRender();
  }

  _updateAircraft(adsb) {
    if (typeof SatTrackAircraft === "undefined" || !SatTrackAircraft.measure) return;
    const seen = new Set();
    const now = this.replayTime ?? performance.now();
    const stamp = adsb?.frameMs ?? Date.parse(adsb?.updated_at);
    for (const ac of adsb?.aircraft || []) {
      if (!Number.isFinite(ac.lat) || !Number.isFinite(ac.lon) || !ac.icao) continue;
      seen.add(ac.icao);
      const ground = this.viewer.scene.globe.getHeight(Cesium.Cartographic.fromDegrees(ac.lon, ac.lat));
      const height = Math.max(ac.alt_m || 0, (ground ?? 0) + 4);
      const pos = Cesium.Cartesian3.fromDegrees(ac.lon, ac.lat, height);
      const color = hexColor(altColorHex(ac.alt_m));
      const label = ac.callsign || ac.icao;
      const selected = ac.icao === this.followIcao;
      let ent = this.aircraftEntities.get(ac.icao);
      if (!ent) {
        ent = this.viewer.entities.add({
          id: "adsb-" + ac.icao,
          name: label,
          position: pos,
          label: {
            font: "600 12px JetBrains Mono, monospace",
            outlineColor: Cesium.Color.BLACK,
            outlineWidth: 3,
            style: Cesium.LabelStyle.FILL_AND_OUTLINE,
            pixelOffset: new Cesium.Cartesian2(0, -27),
            distanceDisplayCondition: new Cesium.DistanceDisplayCondition(400, 400000),
            scaleByDistance: new Cesium.NearFarScalar(50000, 1.05, 400000, 0.75),
          },
        });
        ent._icao = ac.icao;
        this.aircraftEntities.set(ac.icao, ent);
        setEntityPosition(ent, pos);
      }
      const returning = ent._missingSince != null;
      const fresh = SatTrackAircraft.measure(ent, ac, now, ground ?? 0);
      if (returning && selected && !this.userNavigated) this._showFollowHint(label);
      SatTrackAircraft.update(ent, {...ac, heading: ent._course}, ent._posProp.getValue(), selected, now);
      ent._floor = (ground ?? 0) + 4;
      if (fresh || returning || !ent._flight) {
        ent._flight = {anchor: pos, at: now - (ac.fix_age_s || 0) * 1000, last: ent._flight?.last ?? now};
      }
      if (adsb.replay) {
        ent._segment = ac.segment;
        ent._trackDegrees = ent._course;
        ent._vertical = ent._climb || 0;
      } else this._animatePositions();
      ent.name = label;
      ent.label.show = !selected || this.userNavigated;
      ent.label.text = [label, ac.type_code].filter(Boolean).join(" · ");
      ent.label.fillColor = color;
      // Keep received fixes while the history request is pending or unavailable.
      if (!ent._pendingPath || stamp - ent._lastSeenAt > 12000) {
        ent._pendingPath = [];
        this.pathCache.delete(ac.icao);
      }
      ent._lastSeenAt = stamp;
      const last = ent._pendingPath.at(-1) ?? this.pathCache.get(ac.icao)?.at(-1);
      if (!last || (fresh && !Cesium.Cartesian3.equals(last.pos, pos))) {
        ent._pendingPath.push({stamp, pos, height, floor: ent._floor});
      }
    }
    this._pruneAircraft(seen, now);
    this._syncPaths(adsb);
  }

  _pruneAircraft(seen, now) {
    for (const [icao, ent] of this.aircraftEntities) {
      if (seen.has(icao)) {
        ent._missingSince = null;
        continue;
      }
      if (this.followIcao === icao) {
        if (!this.userNavigated && this.replayTime == null) {
          if (ent._missingSince == null) {
            ent._missingSince = now;
            this._coastAircraft(ent, now);
          }
          if (now - ent._missingSince < 10000) continue;
        }
        this.followIcao = null;
        this.viewer.trackedEntity = this.viewer.selectedEntity = undefined;
        document.getElementById("follow-hint").classList.remove("visible");
        this._notifyFollowChange();
        const observer = this.lastData?.observer;
        if (!this.userNavigated && observer) void this._flyHome(observer);
      }
      this.viewer.entities.remove(ent);
      this.aircraftEntities.delete(icao);
      this._removeTrail(icao);
    }
  }

  _coastAircraft(ent, now) {
    if (!ent._flight) return;
    ent._flight = {anchor: ent._posProp.getValue(), at: now, last: now};
    this._showFollowHint(ent.name + " · estimated");
    this._animatePositions();
  }

  _advanceAircraft(ent, now) {
    const f = ent._flight;
    const dt = Math.max(0, Math.min(1, (now - f.last) / 1000));
    f.last = Math.max(now, f.last);
    const age = Math.max(0, (now - f.at) / 1000 - dt);
    const pos = ent._posProp.getValue();
    const frame = Cesium.Transforms.eastNorthUpToFixedFrame(pos);
    const C = Cesium.Cartesian3;
    const M = Cesium.Matrix4;
    const local = M.multiplyByPoint(M.inverseTransformation(frame, new M()), f.anchor, new C());
    const speed = ent._speed || 0;
    const course = Cesium.Math.toRadians(ent._course ?? 0);
    const east = Math.sin(course), north = Math.cos(course);
    // Correct along-track error with speed, cross-track error with steering.
    // Never slide a flying model sideways or pull it backwards to an old fix.
    const along = local.x * east + local.y * north + speed * age;
    const cross = local.x * north - local.y * east;
    const correction = Cesium.Math.clamp(Math.atan2(cross, Math.max(100, speed * 6)), -.45, .45);
    if (Number.isFinite(ent._course)) {
      ent._trackDegrees = (ent._course + (speed > 2 ? Cesium.Math.toDegrees(correction) : 0) + 360) % 360;
    }
    const climb = ent._climb || 0;
    const up = climb * Math.max(0, Math.min(1, (18 - age) / 6));
    const vertical = up + Cesium.Math.clamp((local.z + climb * Math.min(age, 15)) / 4, -8, 8);
    ent._vertical = (ent._vertical || 0) + (vertical - (ent._vertical || 0)) * (1 - Math.exp(-dt / .8));
    SatTrackAircraft.orient(ent, pos, now);
    const heading = Cesium.Math.toRadians(ent._displayHeading ?? 0);
    const distance = Number.isFinite(ent._course)
      ? dt * (speed + Cesium.Math.clamp(along / 5, -speed * .28, speed * .28)) : 0;
    const height = Cesium.Cartographic.fromCartesian(pos).height;
    const dz = Math.max(ent._floor - height, ent._vertical * dt);
    const step = new C(distance * Math.sin(heading), distance * Math.cos(heading), dz);
    if (!speed && ent._rotor) {
      // A helicopter can move to a new hover point without a forward heading.
      const weight = 1 - Math.exp(-dt / 1.4);
      step.x = local.x * weight;
      step.y = local.y * weight;
    }
    const next = M.multiplyByPoint(frame, step, new C());
    setEntityPosition(ent, next);
    if (this.followIcao === ent._icao && !this.userNavigated && now >= (ent._readoutAt || 0)) {
      ent._readoutAt = now + 250;
      const estimated = age >= 8 || ent._missingSince != null;
      const rate = Math.round(ent._vertical * 196.85 / 10) * 10;
      const courseText = Number.isFinite(ent._displayHeading) ? Math.round(ent._displayHeading) % 360 + "°" : "—";
      this._showFollowHint([ent.name, courseText, Math.round(height * 3.28084).toLocaleString() + " ft",
        (rate > 0 ? "+" : "") + rate + " ft/min", estimated ? "estimated" : ""].filter(Boolean).join(" · "));
    }
    return next;
  }

  pathEnabled(id) {
    return this.pathOverrides.get(id) ?? this.pathsOn;
  }

  _removeTrail(id) {
    const trail = this.aircraftTrails.get(id);
    if (!trail) return;
    this.routes.remove(trail.route);
    this.connectors.remove(trail.connector);
    this.aircraftTrails.delete(id);
  }

  _resetPaths() {
    this.pathRequest?.abort();
    this.pathRequest = null;
    this.pathCursor = this.pathTarget = 0;
    this.pathCache = new Map();
    for (const id of this.aircraftTrails.keys()) this._removeTrail(id);
    const status = document.getElementById("path-status");
    if (status) status.textContent = "";
  }

  _syncPaths(adsb) {
    const status = document.getElementById("path-status");
    const visible = [...this.aircraftEntities.keys()].filter(id => this.pathEnabled(id));
    if (!visible.length) {
      if (this.pathTarget || this.aircraftTrails.size) this._resetPaths();
      return;
    }
    for (const [id, ent] of this.aircraftEntities) {
      if (!this.pathEnabled(id)) this._removeTrail(id);
      else this._drawPath(id, ent);
    }
    const target = adsb?.frameMs ?? Date.parse(adsb?.updated_at);
    if (!Number.isFinite(target) || !target) return;
    this.pathTarget = target;
    if (!this.pathRequest && target > this.pathCursor) void this._loadPaths(target, status);
  }

  async _loadPaths(target, status) {
    const request = this.pathRequest = new AbortController();
    if (status && !this.pathCursor) status.textContent = "Loading history…";
    try {
      const response = await fetch("/api/traffic/paths?at=" + target + "&after=" + this.pathCursor, {
        cache: "no-store", signal: AbortSignal.any([request.signal, AbortSignal.timeout(20000)]),
      });
      if (!response.ok) throw new Error(response.status);
      const {at, paths} = await response.json();
      if (request.signal.aborted) return;
      if (at == null) {
        if (status) status.textContent = "Session trails only";
        return;
      }
      const cache = new Map();
      for (const [id, route] of Object.entries(paths)) {
        const fixes = route.join ? this.pathCache.get(id) || [] : [];
        // The server walks backwards from the requested time.
        for (const [lon, lat, alt] of route.points.reverse()) {
          const floor = (this.viewer.scene.globe.getHeight(Cesium.Cartographic.fromDegrees(lon, lat)) ?? 0) + 4;
          const height = Math.max(floor, alt);
          const pos = Cesium.Cartesian3.fromDegrees(lon, lat, height);
          if (!Cesium.Cartesian3.equals(fixes.at(-1)?.pos, pos)) fixes.push({pos, height, floor});
        }
        cache.set(id, fixes);
      }
      this.pathCache = cache;
      this.pathCursor = at;
      for (const [id, ent] of this.aircraftEntities) {
        if (cache.has(id)) ent._pendingPath = ent._pendingPath.filter(fix => fix.stamp > at);
        if (this.pathEnabled(id)) this._drawPath(id, ent);
      }
      if (status) status.textContent = "";
      this.viewer.scene.requestRender();
    } catch {
      if (status && !request.signal.aborted) status.textContent = "History unavailable";
    } finally {
      if (this.pathRequest === request) {
        this.pathRequest = null;
        if (this.pathTarget > target) void this._loadPaths(this.pathTarget, status);
      }
    }
  }

  _drawPath(id, ent) {
    const fixes = this.pathCache.get(id);
    const pending = ent._pendingPath;
    if (!fixes?.length && !pending.length) return;
    let trail = this.aircraftTrails.get(id);
    const selected = this.followIcao === id;
    if (!trail) {
      // Picking either part should select the corresponding aircraft.
      trail = {
        route: this.routes.add({id: ent, show: false}),
        connector: this.connectors.add({id: ent, show: false}),
      };
      this.aircraftTrails.set(id, trail);
    }
    const color = selected ? "#65e9ff" : altColorHex(ent._fix?.alt || 0);
    if (trail.color !== color) {
      trail.color = color;
      for (const line of [trail.route, trail.connector]) {
        line.width = selected ? 5 : 3.5;
        line.material = Cesium.Material.fromType("PolylineOutline", {
          color: hexColor(color).withAlpha(selected ? 1 : .95),
          outlineColor: hexColor("#061523").withAlpha(.85),
          outlineWidth: 1,
        });
      }
    }
    if (trail.count !== fixes?.length || trail.fixes !== fixes || trail.pending !== pending.at(-1)) {
      trail.fixes = fixes;
      trail.count = fixes?.length;
      trail.pending = pending.at(-1);
      const points = trailGeometry(fixes ? fixes.concat(pending) : pending);
      trail.lastFix = points.at(-1);
      trail.route.show = points.length >= 2;
      if (trail.route.show) trail.route.positions = points;
      this._positionTrail(trail, ent._posProp.getValue());
    }
  }

  _positionTrail(trail, pos) {
    // Only the short connector to the moving model changes on animation frames.
    const {connector, lastFix} = trail;
    connector.show = Cesium.Cartesian3.distanceSquared(lastFix, pos) > 1;
    if (connector.show) connector.positions = [lastFix, pos];
  }

  _animatePositions() {
    if (this._animationPending) return;
    this._animationPending = true;
    requestAnimationFrame((now) => {
      this._animationPending = false;
      if (this.replayTime != null) return;
      let moving = false;
      for (const [icao, ent] of this.aircraftEntities) {
        if (!ent._flight) continue;
        const limit = ent._missingSince != null ? 10000 : 60000;
        if (now - ent._flight.at > limit) continue;
        const pos = this._advanceAircraft(ent, now);
        const trail = this.aircraftTrails.get(icao);
        if (trail) this._positionTrail(trail, pos);
        moving = true;
      }
      for (const ent of this.satEntities.values()) {
        const motion = ent._motion;
        if (!motion) continue;
        const t = Math.min(1, Math.max(0, (now - motion.now) / motion.duration));
        setEntityPosition(ent, Cesium.Cartesian3.lerp(motion.start, ent._destination, t, new Cesium.Cartesian3()));
        if (t === 1) ent._motion = null;
        else moving = true;
      }
      this._followSpacecraft();
      this._followAircraft();
      this.viewer.scene.requestRender();
      if (moving) this._animatePositions();
    });
  }

  resetTraffic(time) {
    this._resetPaths();
    this._cancelApproach();
    this.viewer.camera.cancelFlight();
    this.followIcao = this.followNorad = null;
    this.viewer.trackedEntity = this.viewer.selectedEntity = undefined;
    document.getElementById("follow-hint").classList.remove("visible");
    this._pruneAircraft(new Set(), 0);
    this.replayTime = time;
    this.viewer.clock.shouldAnimate = time == null;
    this.viewer.clock.clockStep = time == null ? Cesium.ClockStep.SYSTEM_CLOCK : Cesium.ClockStep.TICK_DEPENDENT;
    this._notifyFollowChange();
  }

  positionReplay(time) {
    this.replayTime = time;
    this.viewer.clock.currentTime = Cesium.JulianDate.fromDate(new Date(time));
    for (const [icao, ent] of this.aircraftEntities) {
      const {from, to, start, end} = ent._segment;
      const t = end > start ? Math.max(0, Math.min(1, (time - start) / (end - start))) : 0;
      const lon = from.lon + ((to.lon - from.lon + 540) % 360 - 180) * t;
      const lat = from.lat + (to.lat - from.lat) * t;
      const alt = Math.max(ent._floor, from.alt_m + (to.alt_m - from.alt_m) * t);
      const pos = Cesium.Cartesian3.fromDegrees(lon, lat, alt);
      setEntityPosition(ent, pos);
      SatTrackAircraft.orient(ent, pos, time);
      const trail = this.aircraftTrails.get(icao);
      if (trail) this._positionTrail(trail, pos);
    }
    this.viewer.scene.requestRender();
  }

  _cancelApproach() {
    if (this._approachFrame != null) cancelAnimationFrame(this._approachFrame);
    this._approachFrame = null;
  }

  _flyToTarget(ent, offset) {
    this._cancelApproach();
    const {camera, scene} = this.viewer;
    camera.cancelFlight();
    const C = Cesium.Cartesian3;
    const start = Cesium.Cartographic.fromCartesian(camera.positionWC);
    const from = C.fromRadians(start.longitude, start.latitude, 0, Cesium.Ellipsoid.UNIT_SPHERE);
    const distance = C.distance(camera.positionWC, ent._posProp.getValue());
    const duration = Cesium.Math.clamp(850 + 475 * Math.log10(1 + distance / 1500), 850, 3200);
    const initial = [camera.heading, camera.pitch, camera.roll];
    const destination = new Cesium.Camera(scene);
    let last = performance.now();
    let t = 0;
    const tick = now => {
      if (this.userNavigated || !ent.show) return this._cancelApproach();
      const target = ent._posProp.getValue();
      // A delayed WebGL frame during terrain loading must not skip the flight.
      t = Math.min(1, t + Cesium.Math.clamp((now - last) / duration, 0, .085));
      last = now;
      if (t >= 1) {
        this._approachFrame = null;
        camera.lookAt(target, offset);
        camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
        scene.requestRender();
        return;
      }
      // Recompute the endpoint every frame. A satellite can travel tens of
      // kilometres during the flight, so a fixed destination would miss it.
      destination.lookAt(target, offset);
      destination.lookAtTransform(Cesium.Matrix4.IDENTITY);
      const end = Cesium.Cartographic.fromCartesian(destination.positionWC);
      const to = C.fromRadians(end.longitude, end.latitude, 0, Cesium.Ellipsoid.UNIT_SPHERE);
      const arc = C.angleBetween(from, to);
      const u = t * t * t * (10 + t * (6 * t - 15));
      const axis = C.cross(from, to, new C());
      if (C.magnitudeSquared(axis) < 1e-20) C.cross(from, C.mostOrthogonalAxis(from, axis), axis);
      const rotation = Cesium.Quaternion.fromAxisAngle(axis, arc * u);
      const radial = Cesium.Matrix3.multiplyByVector(Cesium.Matrix3.fromQuaternion(rotation), from, new C());
      const lift = Math.min(4500000, arc * 6378137 * .32) * 4 * u * (1-u);
      const height = start.height + (end.height - start.height) * u + lift;
      const position = C.fromRadians(Math.atan2(radial.y, radial.x),
        Math.atan2(radial.z, Math.hypot(radial.x, radial.y)), height);
      const blend = (a, b) => a + Cesium.Math.negativePiToPi(b - a) * u;
      const pitch = blend(initial[1], destination.pitch);
      camera.setView({destination: position, orientation: {
        heading: blend(initial[0], destination.heading),
        pitch: pitch + (-1.32 - pitch) * 4 * u * (1-u) * Math.min(1, distance / 100000),
        roll: blend(initial[2], destination.roll),
      }});
      scene.requestRender();
      this._approachFrame = requestAnimationFrame(tick);
    };
    this._approachFrame = requestAnimationFrame(tick);
  }

  _followSpacecraft() {
    if (this._approachFrame != null || this.userNavigated || this.followNorad == null || !this._satOffset) return;
    const ent = this.satEntitiesByNorad.get(this.followNorad);
    if (!ent?.show) return;
    const camera = this.viewer.camera;
    camera.lookAt(ent._posProp.getValue(), this._satOffset);
    camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
  }

  _followAircraft() {
    if (this._approachFrame != null || this.userNavigated || !this.followIcao || !this._airOffset) return;
    const ent = this.aircraftEntities.get(this.followIcao);
    if (!ent?.show) return;
    // The last ADS-B fix can be kilometres ahead of the rendered aircraft.
    // Look at exactly the same predicted position the model uses.
    const camera = this.viewer.camera;
    camera.lookAt(ent._posProp.getValue(), this._airOffset);
    camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
  }

  _showFollowHint(name) {
    const hint = document.getElementById("follow-hint");
    if (!hint) return;
    hint.textContent = `Following ${name} — drag globe to free view`;
    hint.classList.add("visible");
  }

  _notifyFollowChange() {
    this.onFollowChange?.({
      norad: this.followNorad,
      icao: this.followIcao,
    });
  }

  clearFollow() {
    this._cancelApproach();
    this.followNorad = null;
    this.followIcao = null;
    this.userNavigated = false;
    this.viewer.trackedEntity = undefined;
    this.viewer.selectedEntity = undefined;
    const hint = document.getElementById("follow-hint");
    if (hint) {
      hint.classList.remove("visible");
      hint.textContent = "Following — drag globe to free view";
    }
    this._notifyFollowChange();
    if (this.lastData) return this.update(this.lastData);
  }

  async selectSatellite(norad, { follow = true } = {}) {
    await this._ensureReady();
    this._cancelApproach();
    this.followNorad = norad;
    this.followIcao = null;
    this.userNavigated = !follow;

    const sat = this.lastData?.satellites?.find((s) => s.norad_id === norad);
    if (!sat) {
      this._notifyFollowChange();
      return norad;
    }

    const ent = this.satEntitiesByNorad.get(norad) || this.satEntities.get(sat.name);
    if (!ent) {
      this._notifyFollowChange();
      return norad;
    }

    if (follow) {
      const model = typeof SatTrackSatellites === "undefined"
        ? { name: sat.name, viewRange: 1500000 }
        : SatTrackSatellites.resolve(sat);
      const offset = new Cesium.HeadingPitchRange(
        Cesium.Math.toRadians((sat.heading_deg ?? 0) - 28),
        Cesium.Math.toRadians(-32), model.viewRange,
      );
      this.viewer.trackedEntity = this.viewer.selectedEntity = undefined;
      this._satOffset = offset;
      this.userNavigated = false;
      this._flyToTarget(ent, offset);
      this._showFollowHint(model.name);
    }
    if (this.lastData) await this.update(this.lastData);
    this._notifyFollowChange();
    return norad;
  }

  async selectAircraft(icao, { follow = true } = {}) {
    await this._ensureReady();
    this._cancelApproach();
    this.followNorad = null;
    this.followIcao = icao;
    this._airOffset = null;
    this.userNavigated = !follow;

    const ac = this.lastData?.adsb?.aircraft?.find((a) => a.icao === icao);
    const ent = this.aircraftEntities.get(icao);
    if (!ent) {
      this._notifyFollowChange();
      return icao;
    }

    const label = ac?.callsign || ac?.icao || icao;

    if (follow && ac) {
      const length = SatTrackAircraft.resolve(ac).length;
      const aspect = this.viewer.camera.frustum.aspectRatio || 1;
      this._airMinRange = Math.max(14, length * 1.18);
      const range = Math.max(32, length * 2.65) * Math.max(1, 1 / aspect, aspect / 1.85);
      this._airOffset = new Cesium.HeadingPitchRange(
        Cesium.Math.toRadians((ent._displayHeading ?? ac.heading ?? 0) - 35), Cesium.Math.toRadians(-23), range,
      );
      this.viewer.trackedEntity = undefined;
      this.viewer.selectedEntity = undefined;
      this.userNavigated = false;
      this._flyToTarget(ent, this._airOffset);
      this._showFollowHint(label);
    }

    if (this.lastData) await this.update(this.lastData);
    this._notifyFollowChange();
    return icao;
  }

  getFollowNorad() {
    return this.followNorad;
  }

  getFollowIcao() {
    return this.followIcao;
  }

  _homeView(observer) {
    const center = this._observerPosition(observer);
    return {
      sphere: new Cesium.BoundingSphere(center, 800),
      offset: new Cesium.HeadingPitchRange(
        0,
        Cesium.Math.toRadians(-42),
        185_000,
      ),
    };
  }

  async _flyHome(observer, duration = 1.4) {
    this._cancelApproach();
    const { sphere, offset } = this._homeView(observer);
    await this.viewer.camera.flyToBoundingSphere(sphere, { offset, duration });
  }

  async goHome(observer) {
    await this._ensureReady();
    if (!observer) return;

    this.followNorad = null;
    this.followIcao = null;
    this.userNavigated = false;
    this.viewer.trackedEntity = undefined;
    this.viewer.selectedEntity = undefined;
    const hint = document.getElementById("follow-hint");
    if (hint) hint.classList.remove("visible");
    this._notifyFollowChange();
    await this._flyHome(observer, 1.4);
    if (this.lastData) await this.update(this.lastData);
  }

  async flyToObserver(observer) {
    await this._ensureReady();
    if (!observer) return;
    await this._flyHome(observer, 0.5);
  }
}

class Dashboard {
  constructor() {
    this.diagnostics = new AircraftDiagnostics();
    this.globe = new CesiumGlobe("cesiumContainer", {
      onEntityPick: ({ type, id }) => {
        if (type === "satellite") this._selectSat(id);
        else if (type === "aircraft") this._selectAircraft(id);
      },
      onFollowChange: () => this._syncFollowUi(),
    });
    document.querySelectorAll(".view-tabs button").forEach((button) => {
      button.onclick = () => this._view(button.dataset.view);
    });
    document.getElementById("adsb-pill").onclick = () => this._view("aircraft");
    this._setupPathControls();
    this.globe.ready.then(() => {
      document.getElementById("globe-home-btn")?.addEventListener("click", () => {
        const obs = this.globe.lastData?.observer;
        if (obs) this.globe.goHome(obs);
      });
      document.getElementById("globe-world-btn").onclick = () => {
        const obs = this.globe.lastData?.observer;

        this.globe.clearFollow();
        this.globe.viewer.camera.flyTo({
          destination: Cesium.Cartesian3.fromDegrees(obs?.lon ?? 0, obs?.lat ?? 0, 16000000),
          duration: 1.35,
        });
      };
    });
    this.ws = null;
    this.reconnectTimer = null;
    this._wsOpenTimer = null;
    this._pollTimer = null;
    this._polling = false;
    this._wsFailCount = 0;
    this._renderTick = 0;
    this._renderPending = false;
    this._pendingData = null;
    this._autoFocusKey = null;
    this._stationReturnPending = false;

    if (document.getElementById("traffic") && typeof TrafficReplay !== "undefined")
      this.replay = new TrafficReplay(this);
    this._view("passes");
    this._startClock();
    this.connect();

    document.getElementById("next-pass")?.addEventListener("click", (ev) => {
      const card = ev.target.closest(".pass-card[data-norad]");
      if (!card?.dataset.norad) return;
      const norad = parseInt(card.dataset.norad, 10);
      if (Number.isNaN(norad)) return;
      this._selectSat(norad);
    });
  }

  _view(view) {
    if (view !== "aircraft" && this.replay?.active) this.replay.close();
    this.view = view;
    this._updateDiagnostics();
    document.querySelectorAll("[data-view]").forEach((button) =>
      button.setAttribute("aria-pressed", String(button.dataset.view === view)));
    document.querySelectorAll("[data-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.panel !== view;
    });
    document.querySelector(".sidebar").scrollTop = 0;
  }

  connect() {
    // Cloudflare tunnel: /ws often stalls; polling /api/live must stay instant.
    if (!/^(localhost|127\.0\.0\.1)$/i.test(location.hostname)) {
      this._startPolling();
      return;
    }
    this._stopPolling();
    clearTimeout(this.reconnectTimer);
    clearTimeout(this._wsOpenTimer);
    if (this.ws) {
      this.ws.onclose = null;
      this.ws.onmessage = null;
      try {
        this.ws.close();
      } catch (_) {
        /* already closed */
      }
      this.ws = null;
    }

    if (this._wsFailCount >= 1) {
      this._startPolling();
      return;
    }

    const url = new URL("/ws", window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    this.ws = new WebSocket(url);

    this._wsOpenTimer = setTimeout(() => {
      if (this.ws?.readyState !== WebSocket.OPEN) {
        this._wsFailCount += 1;
        this.ws?.close();
        this.connect();
      }
    }, 5000);

    this.ws.onopen = () => {
      clearTimeout(this._wsOpenTimer);
      this._wsFailCount = 0;
      this._setConn(true);
    };
    this.ws.onclose = () => {
      clearTimeout(this._wsOpenTimer);
      if (this._polling) return;
      this._setConn(false);
      this.reconnectTimer = setTimeout(() => this.connect(), 3000);
    };
    this.ws.onmessage = (ev) => {
      try {
        this.render(JSON.parse(ev.data));
      } catch (e) {
        console.warn("bad payload", e);
      }
    };
    this.ws.onerror = () => {
      /* onclose will handle retry / poll fallback */
    };
  }

  _startPolling() {
    if (this._polling) return;
    this._polling = true;
    this._setConn(true);
    const tick = async () => {
      if (!this._polling || this._httpPending) return;
      this._httpPending = true;
      try {
        const res = await fetch("/api/dashboard", {
          cache: "no-store",
          signal: AbortSignal.timeout(8000),
        });
        if (!res.ok) throw new Error(`${res.status}`);
        const data = await res.json();
        if (data.tracks_version !== this._orbitCache?.tracks_version && !this._loadingTracks) {
          this._loadingTracks = true;
          fetch("/api/tracks", {cache: "no-store", signal: AbortSignal.timeout(8000)})
            .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
            .then((orbits) => { this._orbitCache = orbits; })
            .catch((err) => console.warn("Orbit refresh failed", err))
            .finally(() => { this._loadingTracks = false; });
        }
        this.render({ ...data, tracks_version: -1, ...this._orbitCache });
        this._setConn(true);
      } catch (err) {
        console.warn("HTTP poll failed", err);
        this._setConn(false);
      } finally {
        this._httpPending = false;
      }
    };
    void tick();
    this._pollTimer = setInterval(tick, 2000);
  }

  _stopPolling() {
    this._polling = false;
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  }

  render(data) {
    this._pendingData = data;
    if (this.replay?.active) return;
    if (this._renderPending) return;
    this._renderPending = true;
    requestAnimationFrame(() => {
      this._renderPending = false;
      const payload = this._pendingData;
      if (payload && !this.replay?.active) void this._renderFrame(payload);
    });
  }

  _setConn(ok) {
    this.connected = ok;
    const pill = document.getElementById("conn-pill");
    if (this.replay?.active) {
      pill.textContent = "replay";
      pill.className = "pill";
      return;
    }
    pill.textContent = ok ? "live" : "reconnecting";
    pill.className = `pill ${ok ? "connected" : "disconnected"}`;
  }

  _startClock() {
    const tick = () => {
      if (!this.replay?.active) document.getElementById("utc-clock").textContent = formatUtc(new Date().toISOString());
    };
    tick();
    setInterval(tick, 1000);
  }

  _stableWatcher(w) {
    // A legacy watcher can overwrite the active recorder's heartbeat while
    // a station is being upgraded. Honor a confirmed handoff immediately.
    if (w?.phase === "recording" || w?.phase === "decoding") {
      this._activeHeartbeat = { watcher: w, at: performance.now() };
    } else if (this._activeHeartbeat) {
      const { watcher, at } = this._activeHeartbeat;
      const finished = w?.last_capture?.capture_id && w.last_capture.capture_id === watcher.capture_id;
      const sameRecorder = w?.watcher_pid && w.watcher_pid === watcher.watcher_pid;
      if (!finished && !sameRecorder && ["waiting", "idle", "refreshing", "handoff"].includes(w?.phase) &&
          performance.now() - at < 12000) {
        return watcher;
      } else this._activeHeartbeat = null;
    }
    return w;
  }

  _freshTracks(feed) {
    if (!feed?.aircraft) return feed;
    const now = performance.now();
    const sampled = Date.parse(feed.updated_at) / 1000;
    this._fixes ??= new Map();
    const aircraft = [];
    const seen = new Set();
    for (const ac of feed.aircraft) {
      seen.add(ac.icao);
      const prior = this._fixes.get(ac.icao);
      const key = [ac.lat, ac.lon, ac.alt_m, ac.position_ts].join("/");
      const age = ac.position_ts && Number.isFinite(sampled) ? Math.max(0, sampled - ac.position_ts) : 0;
      const at = prior?.key === key ? prior.at : now - age * 1000;
      this._fixes.set(ac.icao, {key, at});
      const fix_age_s = (now - at) / 1000;
      if (fix_age_s < 60) aircraft.push({...ac, fix_age_s});
    }
    for (const id of this._fixes.keys()) if (!seen.has(id)) this._fixes.delete(id);
    return {...feed, aircraft, count: aircraft.length, stale: feed.aircraft.length - aircraft.length};
  }

  async _renderFrame(data) {
    data = { ...data, watcher: this._stableWatcher(data.watcher), adsb: this._freshTracks(data.adsb) };
    this._renderTick += 1;
    const slow = this._renderTick === 1 || this._renderTick % 5 === 0;
    const { observer, watcher, schedule, satellites, telemetry, config, next_pass, adsb } = data;

    const phase = watcher?.phase || "offline";
    const phasePill = document.getElementById("phase-pill");
    phasePill.textContent = phase;
    phasePill.className = `pill phase ${phase}`;

    document.getElementById("status-message").textContent =
      watcher?.message || "Watcher not running — showing predicted schedule only";

    this._renderRecordingState(watcher);
    this._renderNextPass(next_pass, watcher, schedule);

    const isLive = watcher?.phase === "recording" || watcher?.phase === "decoding";
    if (isLive) {
      this._renderMetrics(watcher);
    }

    if (slow) {
      document.getElementById("observer-name").textContent =
        `${observer?.name || config?.observer?.name || "Ground station"} · ${watcher?.backend || config?.backend || "—"}`;
      this._renderMetrics(watcher);
      this._renderSchedule(schedule, watcher);
      this._renderSatellites(satellites);
      this._renderTelemetry(telemetry);
      this._renderLegend(satellites, adsb);
    }
    if (typeof SatTrackAircraft !== "undefined" &&
        (this._renderTick === 1 || this._adsbAt !== adsb?.updated_at || this._adsbCount !== adsb?.count)) {
      this._adsbAt = adsb?.updated_at;
      this._adsbCount = adsb?.count;
      this._renderAdsb(adsb, config);
    }

    await this.globe.update(data);
    this._updateDiagnostics();
    if (!this._initialView && observer) {
      this._initialView = true;
      if (phase !== "recording") await this.globe.flyToObserver(observer);
    }
    this._syncRecordingFocus(watcher, satellites, observer);
  }

  _passNorad(pass, satellites) {
    if (!pass) return null;
    if (pass.norad_id) return pass.norad_id;
    return satellites?.find((s) => s.name === pass.satellite)?.norad_id ?? null;
  }

  _renderRecordingState(watcher) {
    const statusCard = document.getElementById("status-card");
    const progressWrap = document.getElementById("recording-progress-wrap");
    const progressLabel = document.getElementById("recording-progress-label");
    const progressBar = document.getElementById("recording-progress-bar");
    const phase = watcher?.phase;
    const isRecording = phase === "recording" && watcher?.recording;
    const isDecoding = phase === "decoding";

    statusCard?.classList.toggle("recording", isRecording);
    statusCard?.classList.toggle("decoding", isDecoding);

    if (progressWrap && progressLabel && progressBar) {
      if (isRecording) {
        progressWrap.hidden = false;
        const elapsed = watcher.recording.elapsed_s;
        const remaining = watcher.recording.ends_in_s;
        const total = Math.max(1, elapsed + remaining);
        progressLabel.textContent = `Capture progress · ${Math.round((elapsed / total) * 100)}%`;
        progressBar.style.width = `${Math.min(100, (elapsed / total) * 100)}%`;
        progressBar.style.animation = "none";
      } else if (isDecoding) {
        progressWrap.hidden = false;
        progressLabel.textContent = "Decoder running";
        progressBar.style.width = "35%";
        progressBar.style.animation = "";
      } else {
        progressWrap.hidden = true;
        progressBar.style.width = "0%";
      }
    }
  }

  _syncRecordingFocus(watcher, satellites, observer) {
    const phase = watcher?.phase;
    if (phase !== "recording") {
      // The watcher releases the SDR to ADS-B before offline decoding starts.
      // A fast decode can finish between updates. Ignore connection losses.
      if (this._stationReturnPending && observer &&
          ["decoding", "handoff", "waiting", "idle"].includes(phase)) {
        this._stationReturnPending = false;
        this._autoFocusKey = null;
        void this.globe.goHome(observer);
      }
      return;
    }

    this._stationReturnPending = true;
    const pass = watcher?.active_pass;
    if (!pass) return;

    const norad = this._passNorad(pass, satellites);
    if (!norad) return;

    const key = `${norad}:${pass.aos}`;

    if (this._autoFocusKey !== key) {
      this._autoFocusKey = key;
      void this.globe.selectSatellite(norad, { follow: true });
      this._syncFollowUi();
    }
  }

  _renderMetrics(watcher) {
    const el = document.getElementById("status-metrics");
    if (!watcher) {
      el.innerHTML = "";
      return;
    }
    const items = [
      ["Queued", watcher.queued_passes ?? "—"],
      ["Backend", watcher.backend ?? "—"],
    ];
    if (watcher.recording) {
      items.push(["Elapsed", mmss(watcher.recording.elapsed_s)]);
      items.push(["Ends in", mmss(watcher.recording.ends_in_s)]);
    }
    el.innerHTML = items
      .map(
        ([label, value]) =>
          `<div class="metric"><div class="label">${label}</div><div class="value">${value}</div></div>`,
      )
      .join("");
  }

  _resolveNextPass(nextPass, watcher, schedule) {
    const phase = watcher?.phase;
    const active = watcher?.active_pass;
    const livePhase =
      phase === "recording" || phase === "decoding" || phase === "waiting";

    if (livePhase && active) {
      return active;
    }

    let p = nextPass || watcher?.next_pass;
    if (!p && schedule?.length) {
      const now = Date.now();
      p = schedule
        .filter((s) => new Date(s.los).getTime() > now)
        .sort((a, b) => new Date(a.aos) - new Date(b.aos))[0];
    }

    return p || nextPass;
  }

  _renderNextPass(nextPass, watcher, schedule) {
    const el = document.getElementById("next-pass");
    const cardWrap = document.getElementById("next-pass-card");
    const p = this._resolveNextPass(nextPass, watcher, schedule);
    if (!p) {
      cardWrap?.classList.remove("connected");
      el.innerHTML = '<p class="empty">No upcoming passes in horizon</p>';
      return;
    }
    const norad = this._passNorad(p, this.globe.lastData?.satellites);
    const follow = this.globe.getFollowNorad();
    const selected = norad != null && follow === norad;
    const phase = watcher?.phase;
    const isConnected =
      phase === "recording" && watcher?.active_pass?.satellite === p.satellite;
    const isDecoding =
      phase === "decoding" && watcher?.active_pass?.satellite === p.satellite;
    cardWrap?.classList.toggle("connected", isConnected);
    const now = Date.now();
    const overhead = new Date(p.aos).getTime() <= now && new Date(p.los).getTime() > now;
    const timingLine = overhead
      ? `Overhead now · LOS <span class="highlight">${formatLocal(p.los)}</span>`
      : `AOS <span class="highlight">${formatLocal(p.aos)}</span> (${aosCountdown(p.aos)})`;
    const statusBadge = isConnected
      ? '<span class="connected-badge">RECORDING</span>'
      : isDecoding
        ? " ◉ DECODING"
        : overhead
          ? " ◉ OVERHEAD"
          : "";
    const cls = [
      "pass-card",
      "selectable",
      selected ? "selected" : "",
      isConnected ? "connected" : "",
      isDecoding ? "decoding" : "",
    ]
      .filter(Boolean)
      .join(" ");
    el.innerHTML = `
      <div class="${cls}" data-norad="${norad ?? ""}" data-sat="${p.satellite}" role="button" tabindex="0">
        <div class="name">${p.satellite}${statusBadge}</div>
        <div>${timingLine}</div>
        <div>Max el <span class="highlight">${p.max_elevation_deg}°</span> · ${p.duration_s}s · ${p.freq_mhz} MHz</div>
        <div>${p.decoder} · ${p.direction}</div>
        <div class="focus-hint">View spacecraft in 3D</div>
      </div>`;
  }

  _renderSchedule(schedule, watcher) {
    const el = document.getElementById("schedule-list");
    if (!schedule?.length) {
      el.innerHTML = '<p class="empty">No schedule data</p>';
      return;
    }
    const activeName = watcher?.active_pass?.satellite;
    const follow = this.globe.getFollowNorad();
    el.innerHTML = schedule
      .slice(0, 12)
      .map((p) => {
        const sat = this.globe.lastData?.satellites?.find((s) => s.name === p.satellite);
        const cls = [
          "schedule-item",
          p.status,
          p.satellite === activeName ? "active" : "",
          sat && sat.norad_id === follow ? "selected" : "",
        ].join(" ");
        return `
        <div class="${cls}" data-norad="${sat?.norad_id ?? ""}" data-sat="${p.satellite}">
          <span class="el-badge">${p.max_elevation_deg}°</span>
          <span>${p.satellite}<br><small>${formatLocal(p.aos)}${p.window ? ` · ${p.window}` : ""}</small></span>
          <span class="sat-meta">${p.status}</span>
        </div>`;
      })
      .join("");

    el.querySelectorAll(".schedule-item[data-norad]").forEach((node) => {
      if (!node.dataset.norad) return;
      node.addEventListener("click", () => {
        this._selectSat(parseInt(node.dataset.norad, 10));
      });
    });
  }

  _selectSat(norad) {
    this._view("passes");
    this.globe.selectSatellite(norad, { follow: true });
    this._syncFollowUi();
  }

  _selectAircraft(icao) {

    this._view("aircraft");
    this.globe.selectAircraft(icao, { follow: true });
    this._syncFollowUi();
  }

  _syncFollowUi() {
    const norad = this.globe.getFollowNorad();
    const icao = this.globe.getFollowIcao();
    document
      .querySelectorAll(".sat-item, .schedule-item, .pass-card.selectable, .aircraft-item")
      .forEach((n) => n.classList.remove("selected"));
    if (norad != null) {
      document.querySelectorAll(`[data-norad="${norad}"]`).forEach((n) => n.classList.add("selected"));
    }
    if (icao) {
      document.querySelectorAll("[data-icao]").forEach((n) => {
        if (n.dataset.icao === icao) n.classList.add("selected");
      });
    }
    this._aircraftDetail(this.globe.lastData?.adsb?.aircraft?.find((a) => a.icao === icao));
    this._updateDiagnostics();
  }

  _updateDiagnostics() {
    const id = this.view === "aircraft" && this.globe.getFollowIcao();
    const data = this.globe.lastData;
    this.diagnostics.update(id, data?.adsb, data?.observer, this.globe.aircraftEntities?.get(id)?._climb);
  }

  _renderSatellites(sats) {
    const el = document.getElementById("sat-list");
    if (!sats?.length) {
      el.innerHTML = '<p class="empty">No satellites</p>';
      return;
    }
    // A running server may still have the previous page template in memory.
    const panel = el.closest("[data-panel]");
    if (!panel.id) {
      panel.id = "spacecraft";
      panel.querySelector("h2").innerHTML = 'Spacecraft · 3D <small>Select to follow</small>';
      document.getElementById("next-pass-card").before(panel);
    }
    const follow = this.globe.getFollowNorad();
    const craft = new Map(sats.map(s => [s.norad_id, s]));
    const ids = Array.from(craft.keys()).join(",");
    if (el.dataset.ids !== ids || !el.querySelector("button")) {
      el.replaceChildren();
      el.dataset.ids = ids;
      for (const id of craft.keys()) {
        const node = document.createElement("button");
        node.type = "button";
        node.className = "sat-item";
        node.dataset.norad = id;
        node.innerHTML = '<img alt=""><span><strong></strong><small></small></span>';
        node.addEventListener("click", () => this._selectSat(id));
        el.append(node);
      }
    }
    for (const node of el.children) {
      const s = craft.get(Number(node.dataset.norad));
      const model = typeof SatTrackSatellites !== "undefined" && SatTrackSatellites.resolve(s);
      const img = node.querySelector("img");
      const src = (model?.uri || "/static/satellites/generic.glb").replace(".glb", ".png");
      if (img.getAttribute("src") !== src) img.src = src;
      node.classList.toggle("selected", s.norad_id === follow);
      node.title = `Follow ${model?.name || s.name} · ${s.decoder} · ${s.freq_mhz} MHz`;
      node.querySelector("strong").textContent = s.name;
      const meta = node.querySelector("small");
      meta.textContent = `${Math.round(s.alt_km)} km · ${s.elevation_deg.toFixed(1)}°`;
      meta.classList.toggle("above", s.visible);
    }
  }

  _aircraftDetail(ac) {
    const detail = document.getElementById("aircraft-detail");
    detail.hidden = !ac;
    if (!ac) return;
    const info = SatTrackAircraft.resolve(ac);
    const match = {
      type: "Type-specific model", family: "Family substitute",
      category: "Category substitute", unknown: "Generic model",
    }[info.match];
    const title = document.createElement("strong");
    title.textContent = [ac.callsign || ac.icao, ac.type_code].filter(Boolean).join(" · ");
    const name = document.createElement("div");
    name.textContent = ac.model || (info.match === "type" ? info.name : "Unidentified aircraft");
    const source = document.createElement("small");
    const entity = this.globe.aircraftEntities.get(ac.icao);
    const rate = ac.vertical_speed_m_s ?? entity?._climb;
    const climb = Number.isFinite(rate) ? " · " + (rate > 0 ? "+" : "") + Math.round(rate * 196.85) + " ft/min" : "";
    source.textContent = match + (info.match !== "type" ? " · " + info.name : "") + climb;
    detail.replaceChildren(title, name, source);
  }

  _renderAdsb(adsb, config) {
    const pill = document.getElementById("adsb-pill");
    const statusEl = document.getElementById("adsb-status");
    const listEl = document.getElementById("aircraft-list");
    const link = document.getElementById("kismet-map-link");

    const enabled = adsb?.enabled ?? config?.kismet?.enabled;
    if (!enabled) {
      pill.textContent = "adsb off";
      pill.className = "pill adsb-pill offline";
      statusEl.textContent = "Kismet ADS-B integration disabled in config.json";
      listEl.innerHTML = "";
      this._pathSelection();
      if (link) link.style.display = "none";
      return;
    }

    if (link) {
      link.href = adsb?.gui_url || config?.kismet?.gui_url || "#";
      link.style.display = adsb?.gui_url ? "inline" : "none";
    }

    const svc = adsb?.service_up;
    const svcNote = svc === false && !adsb?.online ? " (Kismet service stopped)" : "";

    if (adsb?.replay) {
      pill.textContent = "adsb " + adsb.count;
      pill.className = "pill adsb-pill";
      statusEl.textContent = "Recorded · " + adsb.count + " aircraft";
    } else if (adsb?.online && adsb.count > 0) {
      pill.textContent = `adsb ${adsb.count}`;
      pill.className = "pill adsb-pill live";
      statusEl.textContent = `Live from Kismet · ${adsb.count} aircraft${adsb.raw_devices ? ` (${adsb.raw_devices} in map feed)` : ""}${svcNote}`;
    } else if (adsb?.online && adsb.raw_devices > 0) {
      pill.textContent = `adsb 0`;
      pill.className = "pill adsb-pill live";
      statusEl.textContent = adsb.stale ? "Waiting for recent aircraft positions" :
        `Kismet returned ${adsb.raw_devices} devices but none with a position lock${svcNote}`;
    } else if (adsb?.online) {
      pill.textContent = "adsb 0";
      pill.className = "pill adsb-pill live";
      statusEl.textContent = `Kismet connected — no aircraft in range${svcNote}`;
    } else {
      pill.textContent = "adsb down";
      pill.className = "pill adsb-pill offline";
      statusEl.textContent = adsb?.auth_required
        ? "Kismet or its proxy requires authentication. Check the station credentials."
        : adsb?.error
          ? `Kismet unreachable: ${adsb.error}${svcNote}`
          : `Waiting for Kismet ADS-B feed${svcNote}`;
    }

    const planes = adsb?.aircraft || [];
    const followIcao = this.globe.getFollowIcao();
    if (!planes.length) {
      listEl.innerHTML = '<p class="empty">No aircraft tracked</p>';
      this._pathSelection();
      return;
    }

    this._aircraftDetail(planes.find((ac) => ac.icao === followIcao));
    // Keep buttons mounted across feed ticks so clicks and keyboard focus
    // survive rapid position updates, even on slower WebGL devices.
    const previous = new Map(Array.from(listEl.querySelectorAll("button[data-icao]"),
      item => [item.dataset.icao, item]));
    listEl.querySelector(".empty")?.remove();
    for (const ac of planes) {
      const info = SatTrackAircraft.resolve(ac);
      const item = previous.get(ac.icao) || document.createElement("button");
      previous.delete(ac.icao);
      item.type = "button";
      item.className = "aircraft-item" + (ac.icao === followIcao ? " selected" : "");
      item.dataset.icao = ac.icao;
      const callsign = document.createElement("span");
      callsign.className = "callsign";
      callsign.textContent = ac.callsign || ac.icao;
      const model = document.createElement("span");
      model.textContent = ac.model || (info.match === "type" ? info.name : "Unknown type");
      const meta = document.createElement("small");
      meta.textContent = [
        ac.alt_ft != null ? Math.round(ac.alt_ft).toLocaleString() + " ft" : "—",
        ac.speed_kts != null ? Math.round(ac.speed_kts) + " kt" : null,
        ac.heading != null ? Math.round(ac.heading) + "°" : null,
        ac.fix_age_s >= 8 ? "est. " + Math.floor(ac.fix_age_s) + "s" : null,
      ].filter(Boolean).join(" · ");
      model.append(document.createElement("br"), meta);
      const type = document.createElement("span");
      type.className = "sat-meta";
      type.textContent = ac.type_code || "—";
      item.replaceChildren(callsign, model, type);
      item.onclick = () => this._selectAircraft(ac.icao);
      if (!item.isConnected) {
        const row = document.createElement("div");
        row.className = "aircraft-row";
        const label = document.createElement("label");
        const toggle = document.createElement("input");
        toggle.type = "checkbox";
        toggle.onchange = () => {
          this.globe.pathOverrides.set(ac.icao, toggle.checked);
          this._pathSelection();
          this.globe._syncPaths(this.globe.lastData?.adsb);
          this.globe.viewer.scene.requestRender();
        };
        label.append(toggle);
        row.append(item, label);
        listEl.append(row);
      }
      const toggle = item.parentElement.querySelector("input");
      toggle.checked = this.globe.pathEnabled(ac.icao);
      toggle.title = "Flight path for " + (ac.callsign || ac.icao);
      toggle.setAttribute("aria-label", toggle.title);
    }
    for (const item of previous.values()) item.parentElement.remove();
    this._pathSelection();
  }

  _setupPathControls() {
    const master = document.getElementById("aircraft-paths");
    const button = this.trailButton = document.createElement("button");
    button.id = "globe-trails-btn";
    button.type = "button";
    button.innerHTML = '<svg viewBox="0 0 24 24"><circle cx="4" cy="18" r="2"/><path d="M6 18h7a4 4 0 0 0 0-8h-2a3 3 0 1 1 0-6h7M17 1l4 3-4 3"/></svg>Trails';
    document.getElementById("globe-light-btn").before(button);
    try { this.globe.pathsOn = localStorage.getItem("sattrack-paths") !== "off"; } catch {}
    const setAll = enabled => {
      this.globe.pathsOn = enabled;
      this.globe.pathOverrides.clear();
      try { localStorage.setItem("sattrack-paths", enabled ? "on" : "off"); } catch {}
      document.querySelectorAll(".aircraft-row input").forEach(input => input.checked = enabled);
      this._pathSelection();
      this.globe._syncPaths(this.globe.lastData?.adsb);
      this.globe.viewer.scene.requestRender();
    };
    if (master) master.onchange = () => setAll(master.checked);
    button.onclick = () => setAll(button.getAttribute("aria-pressed") !== "true");
    this._pathSelection();
  }

  _pathSelection() {
    const master = document.getElementById("aircraft-paths");
    const boxes = [...document.querySelectorAll(".aircraft-row input")];
    const count = boxes.filter(box => box.checked).length;
    const checked = boxes.length ? count === boxes.length : this.globe.pathsOn;
    const mixed = count > 0 && count < boxes.length;
    if (master) {
      master.checked = checked;
      master.indeterminate = mixed;
    }
    this.trailButton.setAttribute("aria-pressed", mixed ? "mixed" : String(checked));
    this.trailButton.title = checked ? "Hide aircraft trails" : "Show all aircraft trails";
    this.trailButton.setAttribute("aria-label", this.trailButton.title);
  }

  _renderTelemetry(telemetry) {
    const statsEl = document.getElementById("telemetry-stats");
    const capEl = document.getElementById("capture-list");
    const stats = telemetry?.stats || {};
    statsEl.innerHTML = Object.entries(stats)
      .map(
        ([k, v]) =>
          `<div class="metric"><div class="label">${k.replace(/_/g, " ")}</div><div class="value">${v ?? "—"}</div></div>`,
      )
      .join("");

    const caps = telemetry?.recent_captures || [];
    if (!caps.length) {
      capEl.innerHTML = '<p class="empty">No captures yet</p>';
      return;
    }
    capEl.innerHTML = caps
      .map(
        (c) => `
      <div class="capture-item">
        <span class="${c.ok ? "ok" : "fail"}">${c.ok ? "✓" : "✗"}</span>
        <span>${c.satellite}<br><small>${formatLocal(c.aos)}</small></span>
        <span class="sat-meta">score ${c.quality_score ?? "—"}</span>
      </div>`,
      )
      .join("");
  }

  _renderLegend(sats, adsb) {
    const el = document.getElementById("legend");
    const satBits = (sats || [])
      .map(
        (s) =>
          `<span class="legend-item"><span class="legend-dot" style="background:${s.color}"></span>${s.name.split(" ")[0]}</span>`,
      )
      .join("");
    const adsbBit =
      adsb?.count > 0
        ? `<span class="legend-item"><span class="legend-dot" style="background:#fbbf24"></span>ADS-B (${adsb.count})</span>`
        : `<span class="legend-item"><span class="legend-dot" style="background:#fbbf24"></span>ADS-B</span>`;
    el.innerHTML = satBits + adsbBit;
  }
}

class AircraftDiagnostics {
  constructor() {
    this.pass = document.getElementById("monitor");
    this.box = document.createElement("section");
    this.box.hidden = true;
    this.box.className = "monitor aircraft-rx";
    this.box.setAttribute("aria-label", "Aircraft reception and flight data");
    this.box.innerHTML = `
      <header><span class="monitor-state">ADS-B</span><span class="heard"></span>
        <button type="button" aria-label="Minimize diagnostics" aria-expanded="true">−</button></header>
      <div class="monitor-info"><strong></strong><span class="type"></span></div>
      <div class="rx-body">
        <div class="rx-chart" role="img"></div>
        <div class="rx-caption"><span></span><span></span></div>
        <dl></dl>
      </div>
      <footer><span></span><span></span></footer>`;
    this.pass.after(this.box);
    this.toggle = this.box.querySelector("button");
    this.toggle.onclick = () => this.collapse(!this.box.classList.contains("collapsed"));
    this.chart = this.box.querySelector(".rx-chart");
  }

  collapse(value) {
    this.box.classList.toggle("collapsed", value);
    this.toggle.textContent = value ? "+" : "−";
    this.toggle.setAttribute("aria-expanded", String(!value));
    this.toggle.setAttribute("aria-label", (value ? "Expand" : "Minimize") + " diagnostics");
  }

  update(id, feed, station, climb) {
    if (this.id !== id) {
      this.id = id;
      this.last = null;
      this.collapse(false);
    }
    const current = id && feed?.aircraft?.find(a => a.icao === id);
    if (current) this.last = current;
    const ac = this.last;
    this.box.hidden = !ac;
    this.pass.classList.toggle("showing-aircraft", !!ac);
    if (!ac) return;
    const put = (selector, value) => { this.box.querySelector(selector).textContent = value; };
    const rx = ac.reception || {};
    const bins = rx.counts;
    const age = rx.heard && rx.end ? Math.max(0, rx.end - rx.heard) : null;
    const fmt = (n, unit) => Number.isFinite(n) ? Math.round(n).toLocaleString() + unit : "—";
    put(".monitor-state", "ADS-B · " + (ac.callsign || id));
    put(".heard", !current || feed.online === false ? "Contact lost" :
      age != null ? "Heard " + age + "s ago" : "Fix " + fmt(ac.fix_age_s, "s ago"));
    put("strong", ac.model || ac.type_code || "Aircraft");
    put(".type", id);
    const total = bins?.reduce((a, b) => a + b, 0);
    const peak = bins ? Math.max(1, ...bins) : 1;
    this.chart.replaceChildren();
    if (bins) {
      for (const [i, count] of bins.entries()) {
        const bar = document.createElement("i");
        bar.style.height = count ? count / peak * 100 + "%" : "0";
        bar.title = (59 - i) + "s ago · " + count + " packets";
        this.chart.append(bar);
      }
    } else this.chart.textContent = "Packet history unavailable";
    this.chart.setAttribute("aria-label", bins ? total + " packets in 60 seconds" : this.chart.textContent);
    put(".rx-caption span:first-child", "Packets / second · 60 s");
    put(".rx-caption span:last-child", fmt(total, " received"));
    let range;
    if (station) {
      const rad = Math.PI / 180;
      const h = Math.sin((ac.lat - station.lat) * rad / 2) ** 2 +
        Math.cos(station.lat * rad) * Math.cos(ac.lat * rad) * Math.sin((ac.lon - station.lon) * rad / 2) ** 2;
      range = 6880.13 * Math.asin(Math.sqrt(Math.min(1, h)));
    }
    const rate = ac.vertical_speed_m_s ?? climb;
    const fields = [
      ["Altitude", fmt(ac.alt_ft, " ft")], ["Speed", fmt(ac.speed_kts, " kt")],
      ["Track", fmt(ac.heading, "°")], ["Ground range", Number.isFinite(range) ? range.toFixed(1) + " NM" : "—"],
      [ac.vertical_speed_m_s == null ? "Est. climb" : "Climb", fmt(rate * 196.85, " ft/min")],
      rx.rssi != null || rx.dbm != null
        ? ["Signal", rx.rssi != null ? fmt(rx.rssi, " RSSI") : fmt(rx.dbm, " dBm")]
        : ["Total packets", fmt(rx.total, "")],
    ];
    this.box.querySelector("dl").replaceChildren(...fields.map(([label, value]) => {
      const cell = document.createElement("div");
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = label;
      dd.textContent = value;
      cell.append(dt, dd);
      return cell;
    }));
    put("footer span:first-child", ac.operator || ac.type_code || "ADS-B");
    put("footer span:last-child", ac.lat.toFixed(4) + "°, " + ac.lon.toFixed(4) + "°");
  }
}

new PassMonitor();
new Dashboard();
