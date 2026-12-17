# SatTrack changelog

Versions are listed newest first. Dates refer to project changes in Git.

## v2.4.1 — 2026-12-17

- Updated the station's Kismet connection to https://kismet.luciuswayne.com.

## v2.4.0 — 2026-12-16

- Made aircraft trails visible by default, fixed disappearing lines during motion and added a Trails button to the globe.

## v2.3.0 — 2026-12-16

- Added 25× ADS-B replay speed and earlier loading of upcoming traffic at high speeds.

## v2.2.0 — 2026-12-16

- Choose a start and end time for ADS-B replay or use a preset. Playback skips receiver gaps across recordings.

## v2.1.0 — 2026-12-16

- Added full ADS-B flight paths with all-aircraft and individual toggles in live view and replay.

## v2.0.2 — 2026-12-16

- Added a changelog and a release helper that updates and checks SatTrack's version across the project.

## v2.0.1 — 2026-12-16

- Added seven days of ADS-B history with a bottom-center timeline. The globe
  starts live and supports time selection, variable-speed replay, aircraft
  following and recorded diagnostics.
- Added live radio audio and a Meteor signal monitor with a persistent mute control.
- Added per-aircraft packet activity, flight details and station range to the pass monitor.
- Smoothed aircraft movement, bank, pitch and camera transitions. A followed
  aircraft can coast for ten seconds through a brief signal dropout.
- Restored the station view after a lost aircraft or a receiver handoff back to ADS-B.

## v1.1.2 — 2026-12-16

- Added the live pass monitor, recording waveforms, partial image recovery
  and a browser for replaying imaged passes.
- Added high-resolution Earth imagery, 3D spacecraft and aircraft models,
  and live ADS-B tracking through Kismet.
