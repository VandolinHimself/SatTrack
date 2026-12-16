/* global Cesium */
// Model coordinates are metres, right +X, up +Y, nose -Z. See /static/aircraft/NOTICE.txt.
globalThis.SatTrackAircraft = (() => {
  "use strict";
  // Only these local filenames can be resolved. Never use an ADS-B field as a URL.
  const models = new Map();
  function register(code, length, name) {
    models.set(code, Object.freeze({ code, length, name, uri: `/static/aircraft/${code}.glb` }));
  }

  register("A318", 31.67, "Airbus A318");
  register("A319", 33.85, "Airbus A319");
  register("A320", 37.62, "Airbus A320");
  register("A321", 44.49, "Airbus A321");
  register("A332", 58.37, "Airbus A330-200");
  register("A333", 64.27, "Airbus A330-300");
  register("A343", 64.22, "Airbus A340-300");
  register("A359", 67.05, "Airbus A350-900");
  register("A388", 72.67, "Airbus A380-800");
  register("A3ST", 55.56, "Airbus Beluga");
  register("AT45", 22.75, "ATR 42-500");
  register("AT72", 27.16, "ATR 72");
  register("B407", 13.05, "Bell 407");
  register("B462", 28.31, "BAe 146-200");
  register("B703", 45.63, "Boeing 707-300");
  register("B736", 33.18, "Boeing 737-600");
  register("B737", 35.0, "Boeing 737-700");
  register("B738", 39.38, "Boeing 737-800");
  register("B739", 40.64, "Boeing 737-900");
  register("B744", 70.6, "Boeing 747-400");
  register("B748", 76.56, "Boeing 747-8");
  register("B752", 47.23, "Boeing 757-200");
  register("B753", 53.46, "Boeing 757-300");
  register("B762", 50.38, "Boeing 767-200");
  register("B763", 54.94, "Boeing 767-300");
  register("B764", 61.22, "Boeing 767-400");
  register("B772", 64.45, "Boeing 777-200");
  register("B773", 74.42, "Boeing 777-300");
  register("B77W", 73.86, "Boeing 777-300ER");
  register("B788", 56.58, "Boeing 787-8");
  register("B789", 65.79, "Boeing 787-9");
  register("BCS1", 35.03, "Airbus A220-100");
  register("BCS3", 38.2, "Airbus A220-300");
  register("BE20", 13.33, "Beechcraft King Air 200");
  register("C172", 7.71, "Cessna 172 Skyhawk");
  register("C182", 8.57, "Cessna 182 Skylane");
  register("C208", 12.6, "Cessna Caravan");
  register("C310", 9.65, "Cessna 310");
  register("C421", 11.02, "Cessna 421");
  register("C55B", 14.36, "Cessna Citation Bravo");
  register("CL60", 21.62, "Bombardier Challenger 604");
  register("CRJ2", 26.56, "Bombardier CRJ200");
  register("CRJ7", 32.55, "Bombardier CRJ700");
  register("CRJ9", 36.39, "Bombardier CRJ900");
  register("DA42", 8.55, "Diamond DA42");
  register("DH8C", 25.69, "De Havilland Dash 8-300");
  register("DH8D", 33.04, "De Havilland Dash 8-400");
  register("DHC4", 22.1, "De Havilland Caribou");
  register("DR40", 6.96, "Robin DR400");
  register("E145", 29.86, "Embraer ERJ 145");
  register("E170", 29.8, "Embraer E170");
  register("E190", 36.22, "Embraer E190");
  register("E195", 38.54, "Embraer E195");
  register("E35L", 25.7, "Embraer Legacy");
  register("E75L", 30.82, "Embraer E175");
  register("EC35", 11.84, "Airbus Helicopters EC135");
  register("FK9", 5.84, "B&F FK9");
  register("GAZL", 10.62, "Aérospatiale Gazelle");
  register("GLID", 6.8, "Centrair Pégase");
  register("MD11", 61.61, "McDonnell Douglas MD-11");
  register("P28A", 6.97, "Piper Cherokee");
  register("PA18", 6.73, "Piper Super Cub");
  register("PA22", 6.27, "Piper Tri-Pacer");
  register("PA32", 8.37, "Piper Cherokee Six");
  register("PC12", 14.4, "Pilatus PC-12");
  register("PC21", 9.88, "Pilatus PC-21");
  register("SF34", 19.65, "Saab 340");
  register("SR22", 7.91, "Cirrus SR22");
  register("T134", 41.58, "Tupolev Tu-134");

  // SatTrack's own models, built by scripts/build_aircraft_models.py.
  register("B37M", 35.6, "Boeing 737 MAX 7");
  register("B38M", 39.5, "Boeing 737 MAX 8");
  register("B39M", 42.1, "Boeing 737 MAX 9");
  register("B3XM", 43.8, "Boeing 737 MAX 10");
  register("A19N", 33.84, "Airbus A319neo");
  register("A20N", 37.57, "Airbus A320neo");
  register("A21N", 44.51, "Airbus A321neo");
  register("A306", 54.08, "Airbus A300-600");
  register("A310", 46.66, "Airbus A310");
  register("A338", 58.82, "Airbus A330-800");
  register("A339", 63.66, "Airbus A330-900");
  register("A35K", 73.79, "Airbus A350-1000");
  register("B78X", 68.28, "Boeing 787-10");
  register("B77L", 63.73, "Boeing 777-200LR");
  register("E120", 20, "Embraer EMB 120 Brasília");
  register("C25A", 14.53, "Cessna Citation CJ2");
  register("C25B", 15.59, "Cessna Citation CJ3");
  register("C25C", 16.26, "Cessna Citation CJ4");
  register("C56X", 16, "Cessna Citation Excel");
  register("C680", 19.3, "Cessna Citation Sovereign");
  register("C68A", 18.97, "Cessna Citation Latitude");
  register("C700", 22.3, "Cessna Citation Longitude");
  register("C750", 22.04, "Cessna Citation X");
  register("CL30", 20.92, "Bombardier Challenger 300");
  register("CL35", 20.92, "Bombardier Challenger 350");
  register("E50P", 12.82, "Embraer Phenom 100");
  register("E55P", 15.91, "Embraer Phenom 300");
  register("FA20", 17.15, "Dassault Falcon 20");
  register("FA50", 18.52, "Dassault Falcon 50");
  register("F900", 20.21, "Dassault Falcon 900");
  register("F2TH", 20.23, "Dassault Falcon 2000");
  register("FA7X", 23.38, "Dassault Falcon 7X");
  register("FA8X", 24.46, "Dassault Falcon 8X");
  register("GLF4", 26.92, "Gulfstream IV");
  register("GLF5", 29.39, "Gulfstream V");
  register("GLF6", 30.41, "Gulfstream G650");
  register("GLEX", 30.3, "Bombardier Global Express");
  register("LJ35", 14.83, "Learjet 35");
  register("LJ45", 17.68, "Learjet 45");
  register("LJ60", 17.89, "Learjet 60");
  register("C150", 7.29, "Cessna 150");
  register("C152", 7.34, "Cessna 152");
  register("C72R", 8.23, "Cessna 172RG Cutlass");
  register("C77R", 8.43, "Cessna Cardinal RG");
  register("C82S", 8.84, "Cessna Turbo Skylane");
  register("C206", 8.61, "Cessna Stationair");
  register("C210", 8.59, "Cessna Centurion");
  register("PA44", 8.4, "Piper Seminole");
  register("PA34", 8.72, "Piper Seneca");
  register("P28R", 7.62, "Piper Arrow");
  register("BE35", 8.05, "Beechcraft Bonanza V-tail");
  register("BE36", 8.38, "Beechcraft Bonanza 36");
  register("BE55", 8.53, "Beechcraft Baron 55");
  register("BE58", 9.09, "Beechcraft Baron 58");
  register("SR20", 7.92, "Cirrus SR20");
  register("S22T", 7.92, "Cirrus SR22T");
  register("P06T", 8.7, "Tecnam P2006T");
  register("RV7", 6.17, "Van’s RV-7");
  register("RV8", 6.4, "Van’s RV-8");
  register("RV10", 7.47, "Van’s RV-10");
  register("DA40", 8.06, "Diamond DA40");

  register("C550", 14.39, "Cessna Citation II");
  register("C560", 14.91, "Cessna Citation Ultra");
  register("G280", 20.37, "Gulfstream G280");
  register("E550", 20.74, "Embraer Praetor 600");
  register("E545", 19.69, "Embraer Praetor 500");
  register("GA5C", 27.79, "Gulfstream G500");
  register("GA6C", 29.29, "Gulfstream G600");
  register("GL5T", 29.5, "Bombardier Global 5000");
  register("GL7T", 33.88, "Bombardier Global 7500");
  register("PC24", 16.85, "Pilatus PC-24");
  register("B712", 37.8, "Boeing 717-200");
  register("MD88", 45.06, "McDonnell Douglas MD-88");
  register("E135", 26.33, "Embraer ERJ 135");
  register("E45X", 29.87, "Embraer ERJ 145XR");
  register("TWEN", 7.97, "Tecnam P2010 Twenty Ten");
  register("PA46", 8.81, "Piper Malibu");
  register("P46T", 9.02, "Piper Meridian");
  register("FDCT", 6.21, "Flight Design CT");
  register("RV4", 6.17, "Van’s RV-4");
  register("SIRA", 6.61, "Tecnam P2002 Sierra");
  register("BE33", 8.18, "Beechcraft Debonair");
  register("AA5", 6.7, "Grumman AA-5 Tiger");
  register("PA24", 7.62, "Piper Comanche");
  register("PA23", 9.52, "Piper Aztec");
  register("P210", 8.59, "Cessna Pressurized Centurion");
  register("T210", 8.59, "Cessna Turbo Centurion");
  register("T206", 8.61, "Cessna Turbo Stationair");
  register("RV6", 6.12, "Van’s RV-6");
  register("RV9", 6.25, "Van’s RV-9");
  register("RV12", 6.05, "Van’s RV-12");
  register("C177", 8.43, "Cessna Cardinal");
  register("C82R", 8.59, "Cessna Skylane RG");
  register("PA38", 7.04, "Piper Tomahawk");
  register("PA31", 9.94, "Piper Navajo");
  register("P32R", 8.44, "Piper Lance");
  register("DV20", 7.18, "Diamond Katana");
  register("DA62", 9.19, "Diamond DA62");
  register("B06", 11.82, "Bell 206 JetRanger");
  register("R22", 8.74, "Robinson R22");
  register("R44", 11.66, "Robinson R44");
  register("R66", 11.66, "Robinson R66");
  register("AS50", 12.94, "Airbus AS350 Écureuil");
  register("B429", 13.11, "Bell 429");
  register("B505", 12.93, "Bell 505");

  register("H25B", 15.6, "Hawker 800");
  register("H25C", 16.42, "Hawker 1000");
  register("C500", 13.26, "Cessna Citation I");
  register("C501", 13.26, "Cessna Citation I/SP");
  register("C25M", 12.98, "Cessna Citation M2");
  register("HDJT", 12.99, "HondaJet");
  register("LJ40", 16.93, "Learjet 40");
  register("ASTR", 16.94, "Gulfstream G100");
  register("BE40", 14.76, "Beechjet 400");
  register("PRM1", 14.02, "Premier I");
  register("BE9L", 10.82, "Beechcraft King Air 90");
  register("B350", 14.22, "Beechcraft King Air 350");
  register("M20P", 8.15, "Mooney M20");
  register("CH7A", 6.7, "Aeronca Champion");
  register("CH7B", 6.91, "Bellanca Citabria");
  register("BL8", 6.93, "Bellanca Decathlon");
  register("BL17", 8.03, "Bellanca Viking");
  register("C140", 6.55, "Cessna 140");
  register("C180", 7.85, "Cessna 180 Skywagon");
  register("C185", 7.97, "Cessna 185 Skywagon");
  register("C82T", 8.59, "Cessna Turbo Skylane RG");
  register("C425", 10.94, "Cessna Conquest I");
  register("TBM7", 10.65, "Daher TBM 700");
  register("TBM9", 10.736, "Daher TBM 900");
  register("SF50", 9.42, "Cirrus Vision Jet");
  register("PTS1", 4.72, "Pitts S-1 Special");
  register("J5", 6.86, "Piper Cub Cruiser");
  register("GB1", 6.99, "GameBird GB1");
  register("K100", 10.67, "Daher Kodiak 100");
  register("BE23", 7.62, "Beechcraft Sundowner");
  register("P208", 6.93, "Tecnam P2008");
  register("P28S", 7.77, "Piper Turbo Arrow");
  register("SLG2", 6.69, "Sling 2");
  register("VL3", 6.24, "Aveko VL3");
  register("COL3", 7.62, "Cessna 350 Corvalis");
  register("COL4", 7.72, "Cessna 400 Corvalis TT");
  register("PIAT", 6.5, "Pipistrel Alpha Trainer");
  register("PISI", 6.6, "Pipistrel Sinus");
  register("SW4", 18.09, "Fairchild Swearingen Metro");
  register("MU2", 11.95, "Mitsubishi MU-2");
  register("A119", 13.01, "AgustaWestland AW119 Koala");
  register("B412", 17.1, "Bell 412");
  register("H500", 9.4, "Hughes 500");
  register("EC45", 13.03, "Eurocopter EC145");
  register("EC30", 12.64, "Eurocopter EC130");
  register("G2CA", 8.05, "Guimbal Cabri G2");

  const families = new Map();
  for (const [representative, variants] of Object.entries({
    A306: "A30B",
    A343: "A342 A345 A346",
    AS50: "AS55",
    AT45: "AT43 AT44 AT46",
    AT72: "AT73 AT75 AT76",
    B06: "B206",
    B350: "B300",
    B412: "B212 B205",
    B462: "B461 B463 RJ70 RJ85 RJ1H",
    B703: "B701 B720",
    B736: "B732 B735",
    B737: "B733 B734",
    B744: "B741 B742 B743 B74R B74S BLCF",
    B77W: "B778 B779",
    BE20: "BE10 BE30 B100 B200",
    BE9L: "BE9T C90",
    C172: "C162 C170 C175",
    C206: "C205 C207",
    C25A: "C510 C525",
    C310: "C303 C320 C335 C340",
    C421: "C402 C404 C411 C414 C441",
    C550: "C551",
    C680: "C650",
    CL60: "CL65",
    CRJ2: "CRJ1",
    CRJ9: "CRJX",
    DH8C: "DH8A DH8B",
    E190: "E290",
    E195: "E295",
    E75L: "E75S E275",
    EC35: "EC55",
    EC45: "H145",
    F2TH: "FA6X",
    FA20: "FA10",
    GLF4: "GLF2 GLF3",
    GLF6: "GA7C GA8C",
    H25B: "H25A",
    LJ35: "LJ23 LJ24 LJ25 LJ28 LJ31",
    LJ45: "LJ70 LJ75",
    LJ60: "LJ55 LJ85",
    M20P: "M20T",
    MD88: "MD81 MD82 MD83 MD87 MD90",
    P28A: "P28B P28T P28U",
    PA18: "J3 J4 PA11 PA12 PA14 PA16",
    PA32: "P32T",
    PA46: "M600 M700",
    PTS1: "PTS2",
    R44: "R44T R44P",
    RV7: "RV3 RV14",
  })) {
    for (const variant of variants.split(" ")) families.set(variant, representative);
  }

  function category(ac, code) {
    const cls = String(ac.type_class || "").toUpperCase();
    const heavy = ac.wake_category === "H" || ac.wake_category === "J";
    if (cls.startsWith("H") || cls.startsWith("G")) return cls[1] === "2" ? "EC35" : "B407";
    if (cls === "L0-") return "GLID";
    // Same class, but different planforms.
    if (/^(BE24|BE23|M20.|RV\d+|VL3|COL[34])$/.test(code)) return "P28A";
    if (/^(H25.|BE40|G150|GALX|ASTR|PRM1|HDJT|EA50)$/.test(code)) return "C25C";
    switch (cls.slice(1)) {
      case "1P": return "C172";
      case "2P": return "BE55";
      case "1T": return "PC12";
      case "2T": return ac.wake_category === "L" ? "BE20" : "AT72";
      case "4T": return "DHC4";
      case "1J": return "C25A";
      case "2J": return heavy ? "B772" : ac.wake_category === "L" ? "C25A" : "E190";
      case "3J": return heavy ? "MD11" : "FA50";
      case "4J": return heavy ? "B744" : "B462";
      default: return null;
    }
  }

  function resolve(ac) {
    const reported = String(ac.type_code || ac.model || "").trim().toUpperCase();
    let code = reported;
    let match = code === "GLID" ? "category" : "type";
    if (!models.has(code)) {
      code = families.get(reported);
      match = "family";
    }
    if (!code) {
      code = category(ac, reported);
      match = "category";
    }
    if (!code) {
      // No positive identification. Use a representative mesh without inventing a type.
      code = Number(ac.speed_kts) > 280 || Number(ac.alt_m) > 6500 ? "B738" : "C172";
      match = "unknown";
    }
    return { ...models.get(code), match };
  }

  const rotor = new Set("A119 AS50 B06 B407 B412 B429 B505 EC30 EC35 EC45 G2CA H500 R22 R44 R66".split(" "));
  const clamp = (v, limit) => Math.max(-limit, Math.min(limit, v));
  const angle = (a, b) => ((a - b + 540) % 360) - 180;

  // Estimate velocity only from independent fixes, never from animation frames.
  function measure(ent, ac, now, ground) {
    const prev = ent._fix;
    const stamp = ac.position_ts || now / 1000;
    const moved = !prev || prev.lat !== ac.lat || prev.lon !== ac.lon;
    const fresh = moved || prev.alt !== ac.alt_m || (ac.position_ts && stamp > prev.stamp);
    const heli = ac.type_class?.startsWith("H") || rotor.has(resolve(ac).code);
    const airborne = ac.alt_m > ground + 35;
    let speed = ac.speed_m_s ?? (Number.isFinite(ac.speed_kts) ? ac.speed_kts * .514444 : null);
    let course = ac.heading;
    const dt = prev ? stamp - prev.stamp : 0;
    let vertical = ac.vertical_speed_m_s;
    if (!Number.isFinite(vertical) && Number.isFinite(ac.vertical_rate_fpm)) vertical = ac.vertical_rate_fpm * .00508;
    if (prev && dt >= .4 && dt < 90 && fresh) {
      const east = (ac.lon - prev.lon) * 111320 * Math.cos(ac.lat * Math.PI / 180);
      const north = (ac.lat - prev.lat) * 111132;
      const distance = Math.hypot(east, north);
      if (distance > 8 && distance / dt < 400) {
        const bearing = (Math.atan2(east, north) * 180 / Math.PI + 360) % 360;
        if (!Number.isFinite(course) || Math.abs(angle(course, bearing)) > 40) course = bearing;
        if (!(speed > 0) && !(heli && speed === 0)) speed = distance / dt;
        ent._bearing = bearing;
      }
      if (!Number.isFinite(vertical) && Number.isFinite(ac.alt_m) && Number.isFinite(prev.alt)) {
        const measured = (ac.alt_m - prev.alt) / dt;
        if (Math.abs(measured) <= 45) vertical = measured;
      }
    }
    if (fresh) ent._fix = {lat: ac.lat, lon: ac.lon, alt: ac.alt_m, stamp, now};
    if (course === 0 && Number.isFinite(ent._bearing) && Math.abs(angle(0, ent._bearing)) > 40)
      course = ent._bearing;
    if (Number.isFinite(vertical) && (fresh || Number.isFinite(ac.vertical_speed_m_s))) {
      ent._climb = clamp(vertical, 35);
    }
    ent._rotor = heli;
    if (speed > 0 || (speed === 0 && (heli || !airborne))) ent._speed = speed;
    ent._course = Number.isFinite(course) ? course : ent._bearing ?? ent._course;
    return fresh;
  }

  function update(entity, ac, position, selected, now = performance.now()) {
    const model = resolve(ac);
    if (entity._airframe !== model.code) {
      entity._airframe = model.code;
      entity.model = new Cesium.ModelGraphics({
        uri: model.uri, scale: 1, runAnimations: false,
        // Show a legible silhouette at map scale and true dimensions when close.
        maximumScale: 80000 / model.length,
      });
      entity._airframeSelected = undefined;
    }
    if (entity._airframeSelected !== selected) {
      entity._airframeSelected = selected;
      entity.model.minimumPixelSize = selected ? 64 : 44;
      entity.model.silhouetteColor = Cesium.Color.fromCssColorString(selected ? "#63e5ff" : "#deefff");
      entity.model.silhouetteSize = selected ? 1.5 : .65;
    }
    if (Number.isFinite(ac.heading)) {
      entity._trackDegrees = ac.heading;
      entity._displayHeading ??= ac.heading;
    }
    if (!entity._flight) orient(entity, position, now);
    return model;
  }

  function orient(entity, position, now) {
    const target = entity._trackDegrees ?? 0;
    const current = entity._displayHeading ?? target;
    const delta = angle(target, current);
    const dt = Math.max(0, Math.min(1, (now - (entity._attitudeTime ?? now)) / 1000));
    entity._attitudeTime = now;
    const speed = Math.max(0, entity._speed || 0);
    const limit = Math.min(35, Math.max(5, 450 / Math.max(speed, 1)));
    const step = Math.sign(delta) * Math.min(Math.abs(delta) * (1 - Math.exp(-dt / .65)), limit * dt);
    const remaining = Math.abs(delta - step);
    if (entity._trackDegrees != null) {
      entity._displayHeading = remaining < .02 ? target : (current + step + 360) % 360;
    }
    // Approximate coordinated bank from ground speed and angular velocity.
    // The model nose is -X, so negative Cesium roll lowers the right wing.
    const rate = dt ? Cesium.Math.toRadians(step / dt) : 0;
    const bank = speed < 18 ? 0 : -clamp(Math.atan(speed * rate / 9.81), .52);
    const previous = entity._bank ?? 0;
    entity._bank = previous + (bank - previous) * (1 - Math.exp(-dt / .55));
    const pitch = speed < 8 || entity._rotor ? 0 : clamp(Math.atan2(entity._vertical || 0, speed), .31);
    entity._pitch = (entity._pitch || 0) + (pitch - (entity._pitch || 0)) * (1 - Math.exp(-dt / .9));
    entity._turning = remaining >= .02 || Math.abs(entity._bank) > .001 || Math.abs(pitch - entity._pitch) > .0001;
    if (!entity._turning) entity._bank = 0;
    const heading = Cesium.Math.toRadians((entity._displayHeading ?? 0) + 90);
    entity.orientation = Cesium.Transforms.headingPitchRollQuaternion(
      position, new Cesium.HeadingPitchRoll(heading, -entity._pitch, entity._bank),
    );
  }

  return Object.freeze({ resolve, update, orient, measure });
})();
