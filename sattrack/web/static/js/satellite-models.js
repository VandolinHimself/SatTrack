/* global Cesium */
"use strict";

const SatTrackSatellites = (() => {
  // Enlarge small buses enough to inspect them without sub-metre clipping.
  const types = {
    25544: ["International Space Station", 1, 210],
    57166: ["Meteor-M No. 2-3", 5, 135],
    43017: ["RadFxSat · Fox-1B", 85, 103],
    27607: ["SaudiSat-1C", 75, 115],
    39444: ["FUNcube-1", 90, 104],
    generic: ["Generic spacecraft", 6, 126],
  };
  function resolve(sat) {
    const key = Object.hasOwn(types, sat.norad_id) ? sat.norad_id : "generic";
    const [name, scale, viewRange] = types[key];
    return { name, scale, viewRange, uri: "/static/satellites/" + key + ".glb" };
  }
  function update(entity, sat, pos, emphasis) {
    const info = resolve(sat);
    if (entity._craft !== info.uri) {
      entity._craft = info.uri;
      entity.model = new Cesium.ModelGraphics({
        uri: info.uri, scale: info.scale, maximumScale: info.scale * 32000,
        runAnimations: false, silhouetteColor: Cesium.Color.fromCssColorString(sat.color || "#d4e7ff"),
      });
    }
    entity.model.minimumPixelSize = emphasis ? 58 : 42;
    entity.model.silhouetteSize = emphasis ? 1.1 : 0.6;
    // Local +Y is nadir-opposite and -Z is the orbital ground-track tangent.
    // This is a viewing convention. The TLE does not encode spacecraft attitude.
    entity.orientation = Cesium.Transforms.headingPitchRollQuaternion(pos,
      new Cesium.HeadingPitchRoll(Cesium.Math.toRadians((sat.heading_deg ?? 0) + 90), 0, 0));
  }
  return Object.freeze({ resolve, update });
})();
