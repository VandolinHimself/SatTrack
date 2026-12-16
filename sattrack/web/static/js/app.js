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
if (typeof SatTrackAircraft === "undefined") loadModelLibrary("aircraft-models");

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
      if (entityId.startsWith("adsb-") && !entityId.includes("trail")) {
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
    if (typeof SatTrackAircraft === "undefined") return;
    const seen = new Set();
    const now = performance.now();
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
        this.aircraftEntities.set(ac.icao, ent);
        setEntityPosition(ent, pos);
      }
      // Interpolate only between received fixes. No indefinite extrapolation
      // when the receiver stops reporting an aircraft or hands off the SDR.
      if (!Cesium.Cartesian3.equals(ent._destination, pos)) {
        const start = ent._posProp.getValue();
        const distance = Cesium.Cartesian3.distance(start, pos);
        const interval = now - (ent._fixTime ?? now);
        ent._destination = pos;
        ent._fixTime = now;
        if (distance > 2 && distance < 12000 && interval < 30000) {
          ent._motion = { start, now, duration: Math.min(10000, Math.max(500, interval)) };
          this._animatePositions();
        } else {
          ent._motion = null;
          setEntityPosition(ent, pos);
        }
      }
      SatTrackAircraft.update(ent, ac, pos, selected);
      ent.name = label;
      ent.label.show = !selected || this.userNavigated;
      ent.label.text = [label, ac.type_code].filter(Boolean).join(" · ");
      ent.label.fillColor = color;

      let trail = this.aircraftTrails.get(ac.icao);
      if (ac.heading != null) {
        const len = Math.min(18000, Math.max(4000, (ac.speed_m_s || 120) * 30));
        const rad = Cesium.Math.toRadians(ac.heading);
        const dLat = Cesium.Math.toDegrees(len / 6378137) * Math.cos(rad);
        const dLon = Cesium.Math.toDegrees(len / 6378137) * Math.sin(rad) /
          Math.max(0.01, Math.cos(Cesium.Math.toRadians(ac.lat)));
        const tail = Cesium.Cartesian3.fromDegrees(ac.lon - dLon, ac.lat - dLat, height);
        if (!trail) {
          trail = this.viewer.entities.add({
            id: "adsb-trail-" + ac.icao,
            polyline: {
              positions: [tail, pos], width: 1.5, material: color.withAlpha(0.55),
              arcType: Cesium.ArcType.NONE,
              distanceDisplayCondition: new Cesium.DistanceDisplayCondition(1000, 1000000),
            },
          });
          this.aircraftTrails.set(ac.icao, trail);
        }
        trail.show = true;
        ent._tailOffset = Cesium.Cartesian3.subtract(tail, pos, new Cesium.Cartesian3());
        this._positionTrail(ent, trail, ent._posProp.getValue());
      } else if (trail) {
        trail.show = false;
      }
    }
    for (const [icao, ent] of this.aircraftEntities) {
      if (seen.has(icao)) continue;
      if (this.followIcao === icao) {
        this.followIcao = null;
        this.viewer.trackedEntity = this.viewer.selectedEntity = undefined;
        document.getElementById("follow-hint").classList.remove("visible");
        this._notifyFollowChange();
      }
      this.viewer.entities.remove(ent);
      this.aircraftEntities.delete(icao);
      const trail = this.aircraftTrails.get(icao);
      if (trail) this.viewer.entities.remove(trail);
      this.aircraftTrails.delete(icao);
    }
  }

  _positionTrail(ent, trail, pos) {
    const tail = Cesium.Cartesian3.add(pos, ent._tailOffset, new Cesium.Cartesian3());
    setPolylinePositions(trail, [tail, pos]);
  }

  _animatePositions() {
    if (this._animationPending) return;
    this._animationPending = true;
    requestAnimationFrame((now) => {
      this._animationPending = false;
      let moving = false;
      for (const [icao, ent] of [...this.aircraftEntities, ...this.satEntities]) {
        const motion = ent._motion;
        if (!motion) continue;
        const t = Math.min(1, Math.max(0, (now - motion.now) / motion.duration));
        const pos = Cesium.Cartesian3.lerp(motion.start, ent._destination, t, new Cesium.Cartesian3());
        setEntityPosition(ent, pos);
        const trail = this.aircraftTrails.get(icao);
        if (trail?.show) this._positionTrail(ent, trail, pos);
        if (t === 1) ent._motion = null;
        else moving = true;
      }
      this._followSpacecraft();
      this._followAircraft();
      this.viewer.scene.requestRender();
      if (moving) this._animatePositions();
    });
  }

  _followSpacecraft() {
    if (this.userNavigated || this.followNorad == null || !this._satOffset) return;
    const ent = this.satEntitiesByNorad.get(this.followNorad);
    if (!ent?.show) return;
    const camera = this.viewer.camera;
    camera.lookAt(ent._posProp.getValue(), this._satOffset);
    camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
  }

  _followAircraft() {
    if (this.userNavigated || !this.followIcao || !this._airOffset) return;
    const ent = this.aircraftEntities.get(this.followIcao);
    if (!ent?.show) return;
    // The last ADS-B fix can be kilometres ahead of the rendered aircraft.
    // Look at exactly the same interpolated position the model uses.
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
      this.viewer.camera.cancelFlight();
      this._satOffset = offset;
      this.userNavigated = false;
      this._followSpacecraft();
      this._showFollowHint(model.name);
    }
    if (this.lastData) await this.update(this.lastData);
    this._notifyFollowChange();
    return norad;
  }

  async selectAircraft(icao, { follow = true } = {}) {
    await this._ensureReady();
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
        Cesium.Math.toRadians((ac.heading ?? 0) - 35), Cesium.Math.toRadians(-23), range,
      );
      this.viewer.trackedEntity = undefined;
      this.viewer.selectedEntity = undefined;
      this.viewer.camera.cancelFlight();
      this.userNavigated = false;
      this._followAircraft();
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
    if (this._renderPending) return;
    this._renderPending = true;
    requestAnimationFrame(() => {
      this._renderPending = false;
      const payload = this._pendingData;
      if (payload) void this._renderFrame(payload);
    });
  }

  _setConn(ok) {
    const pill = document.getElementById("conn-pill");
    pill.textContent = ok ? "live" : "reconnecting";
    pill.className = `pill ${ok ? "connected" : "disconnected"}`;
  }

  _startClock() {
    const tick = () => {
      document.getElementById("utc-clock").textContent = formatUtc(new Date().toISOString());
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

  async _renderFrame(data) {
    data = { ...data, watcher: this._stableWatcher(data.watcher) };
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
        (this._renderTick === 1 || this._adsbAt !== adsb?.updated_at)) {
      this._adsbAt = adsb?.updated_at;
      this._renderAdsb(adsb, config);
    }

    await this.globe.update(data);
    if (!this._initialView && observer) {
      this._initialView = true;
      if (!isLive) await this.globe.flyToObserver(observer);
    }
    this._syncRecordingFocus(watcher, satellites);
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

  _syncRecordingFocus(watcher, satellites) {
    const phase = watcher?.phase;
    const isLive = phase === "recording" || phase === "decoding";

    if (!isLive) {
      this._autoFocusKey = null;
      return;
    }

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
    source.textContent = match + (info.match !== "type" ? " · " + info.name : "");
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
      if (link) link.style.display = "none";
      return;
    }

    if (link) {
      link.href = adsb?.gui_url || config?.kismet?.gui_url || "#";
      link.style.display = adsb?.gui_url ? "inline" : "none";
    }

    const svc = adsb?.service_up;
    const svcNote = svc === false && !adsb?.online ? " (Kismet service stopped)" : "";

    if (adsb?.online && adsb.count > 0) {
      pill.textContent = `adsb ${adsb.count}`;
      pill.className = "pill adsb-pill live";
      statusEl.textContent = `Live from Kismet · ${adsb.count} aircraft${adsb.raw_devices ? ` (${adsb.raw_devices} in map feed)` : ""}${svcNote}`;
    } else if (adsb?.online && adsb.raw_devices > 0) {
      pill.textContent = `adsb 0`;
      pill.className = "pill adsb-pill live";
      statusEl.textContent = `Kismet returned ${adsb.raw_devices} devices but none with a position lock${svcNote}`;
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
      ].filter(Boolean).join(" · ");
      model.append(document.createElement("br"), meta);
      const type = document.createElement("span");
      type.className = "sat-meta";
      type.textContent = ac.type_code || "—";
      item.replaceChildren(callsign, model, type);
      item.onclick = () => this._selectAircraft(ac.icao);
      if (!item.isConnected) listEl.append(item);
    }
    for (const item of previous.values()) item.remove();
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

new PassMonitor();
new Dashboard();
