# SatTrack v2.4.1

Automated satellite ground station + live 3D dashboard. Tracks ISS, weather
sats, and amateur radio birds, records passes with an RTL-SDR, and shows
everything on a globe in your browser — including nearby aircraft from Kismet.

See the [changelog](CHANGELOG.md) for release history. The dashboard and
API read the current version from `VERSION`.

### Versioning

Each completed change gets one semantic version bump and a dated changelog
entry. Use `patch` for fixes and maintenance, `minor` for compatible new
features, and `major` for breaking changes. For example, after fixing a bug,
run these commands from the repository root.

```bash
python scripts/bump_version.py patch "Fixed an incorrect timestamp in traffic replay."
python scripts/bump_version.py --check
```

The helper updates `VERSION`, the README heading and the changelog. Review
the entry before committing. It does not commit, tag, push or restart SatTrack.

### Running from a production Git checkout

Use the directory containing `run.py` and `VERSION` as the repository root.
Keep the station's credentials, `config.json`, recordings, optional `recovered/`
archive, logs and Python environment local. Back these up separately. Git
does not restore ignored files. Avoid cleanup commands that remove ignored
files on an operating station.

For a PM2 installation, use the account that started SatTrack. Check
`pm2 list` and `pm2 describe <id>` for the working directory, interpreter
and arguments. One `python run.py` process runs both the dashboard and
recorder. With separate processes, run one `watch` and one `serve`.
Keep PM2 file watching off so writing captures cannot restart the app.
Do not start a second recorder through systemd.

After configuring a Git remote, pull changes between passes. Use the actual
PM2 process ID or name in place of `<id>`. Restart both IDs for a split setup.

```bash
git status --short
git pull --ff-only
pm2 restart <id>
curl -fsS http://127.0.0.1:8082/api/health
```

If dependencies change, update them with the same interpreter PM2 uses.
Save the process list with `pm2 save` after changing the PM2 setup.

## Upgrading an existing receiver

From the updated checkout on the Linux station, use the Python environment
configured for the watcher and dashboard. The standard installation uses
`.venv`. Keep the existing `config.json`, captures and telemetry.

```bash
.venv/bin/python -m pip install -r requirements.txt
bash scripts/install_meteor_demod.sh
.venv/bin/python run.py doctor
# For systemd installations only, between passes after the decoder finishes
sudo systemctl restart satwatch sattrack-serve
curl -fsS http://127.0.0.1:8082/api/health
```

Check that the health response matches `VERSION` and reload the dashboard. Both services must see the
same capture directory and `SATTRACK_DATA` directory. If the machine uses a
different interpreter, install the dependencies there. Restarting the watcher
during a recording can interrupt that pass.

Run one watcher per receiver. Stop any older foreground `python run.py` or
`python run.py watch` before starting the system services. SatTrack
holds a process lock in the shared data directory for the entire watcher
session. Older processes do not honor it and can interrupt the receiver.

### Kismet behind nginx

Set `kismet.url` to the HTTPS base URL, including any proxy path prefix.
The station uses that address for the ADS-B map feed and the browser map link.
The hostname must resolve from both the receiver and browser. Before restarting
an existing installation, check the Kismet result in `python run.py doctor`.
The map endpoint must return JSON directly, without an interactive sign-in redirect.

Use the configured username and password for HTTP Basic authentication, or a
Kismet API key for cookie authentication. The server keeps credentials out of
request URLs. The browser map opens with its own login session. If nginx supplies
the upstream credentials, set `kismet.proxy_auth` to `true`. SatTrack then skips
the stored login and API key when requesting the feed.
The installer preserves an existing proxy URL unless `KISMET_URL` overrides it.

### Watching a pass

The lower-left monitor opens automatically when recording begins. Select
the expand control or the image for a larger view. Escape restores it.
The camera follows the satellite during recording and returns to Station
view when the receiver is released to ADS-B, even while decoding continues.
Minimizing lasts until the next recording. The latest completed image or
waveform stays available between passes and after reloading the page.

Live sound plays in the dashboard during recording. If the browser blocks
autoplay, click **Sound off** to enable playback. Click again to mute future
passes in this browser. FM and APRS play the receiver audio. **RF audio**
on live Meteor passes is the audible variation in signal strength, which
can sound like static even when image decoding works. Audio stops when
recording ends.

Selecting an aircraft replaces the pass preview with its reception and
flight data. The bars show packets received each second over the last
minute, with the most recent second on the right. Kismet supplies packet
counts but may omit signal strength. In that case the panel shows the
device's total packet count. Select Passes to restore the pass preview.

* **Meteor LRPT** uses `rtl_sdr`, [meteor_demod](https://github.com/dbdexter-dev/meteor_demod)
  and [meteor_decode](https://github.com/dbdexter-dev/meteor_decode) in the default
  `capture.satdump_mode = "auto"` mode with decoding enabled. Leave
  `capture.backend` unset or null. This path bypasses broken SatDump plugins.
  A preview job checks for new symbols every eight seconds. First image timing
  depends on signal lock and decoder speed. At 1.024 MS/s with either 137.1
  or 137.9 MHz configured, one radio listens to both channels simultaneously.
  The first channel producing an image supplies the preview. Set
  `capture.meteor_dual_channel` to `false` for single-channel reception.
  Allow up to 130 MB of temporary symbol storage per locked channel for
  a 15-minute pass at 72 ksymbols/s. The monitor distinguishes searching
  for lock, receiving symbols, and decoded frames. Until image packets arrive,
  the monitor shows measured RF power across frequency and time. This waterfall
  never counts as satellite imagery. When dual-channel OQPSK reception produces
  no preview, up to 12 seconds of mid-pass I/Q per channel are saved for a
  second attempt at 80 ksymbols/s after the SDR is released. These clips use
  at most 12.3 MB together per pass. The final PNG is archived at native resolution.
* **APT and SSTV** use partial audio snapshots when their respective decoders
  are installed. Some decoders need a complete frame before producing an image.
  Explicit SatDump live mode can preview LRPT when it writes intermediate CADUs.
  Explicit offline mode records the full I/Q file and decodes after the pass.
* **Voice, APRS and telemetry** show a waveform sampled from the growing
  recording. The plot scales to the visible signal. The RMS level in dBFS and
  time span appear below it. Before an image arrives the scope also shows any
  available audio or I/Q. Empty and dry-run recordings never generate a signal.
* The monitor reads `/api/monitor` and a revision-specific image URL. Previews
  are limited to 2,560 pixels per side. These endpoints share the dashboard's
  access controls. Anyone with dashboard access can see the current or last
  pass. The recording directory and original audio are not mounted as web files.

### Browsing images and replaying passes

**Archive ↗** opens `/archive` in a separate browser tab. Search by satellite
or UTC date (`YYYY-MM-DD`). The newest passes appear first. Use **Replays only**
to find passes with recorded previews. Choose an image from the menu when
the decoder saved multiple channels or composites. **1:1** shows the delivered
image at its pixel size. The archive viewer limits the long side to 4,096 pixels.
Original files stay in the capture directory.

**Replay** shows the saved decoder frames in order, then the finished image.
The slider seeks by frame. Speeds from 1× to 32× scale the intervals between
previews. Elapsed times start with the preview worker. For an older pass with
only a final image, **Reveal** progressively uncovers that image. Its original
reception timing is unavailable.

The watcher stores up to 160 distinct JPEG previews in each pass's `.replay`
folder, using at most 31.25 MiB per pass. The catalog refreshes on demand
with a 20-second cache. It indexes readable images in timestamped pass folders.
If the final decode fails, a valid preview remains available as a partial image.
Recordings in progress, simulations, RF plots and audio-only passes are excluded.
To include a second local archive, set `capture.recovered_dir` to its directory.
Use the same pass folder names as the recorder. A filename ending in
`_unverified.png` marks a noisy recovery without confirmed image content.
An empty catalog is normal before
the first successful image decode. Anyone with dashboard access can browse
the image archive. Apply the same access restrictions to `/archive` and
`/api/archive` as the rest of the dashboard.

### Aircraft flight paths

Aircraft trails are on by default in live view and replay. Use **Trails**
beside the globe's **Earth** button or **Aircraft → All flight paths** to
toggle them. The browser remembers this setting. Use the checkbox beside
an individual aircraft to adjust the current view without changing camera
follow. Click a trail to follow its aircraft.

Each line starts at the first available ADS-B fix for that contact. It
includes earlier fixes from the traffic archive even if you opened the
dashboard mid-flight. If history is unavailable, the browser draws trails
from the fixes it receives. A short connector follows the moving model
between fixes. The selected path is cyan. The display smooths brief altitude
spikes without changing the recorded data. Gaps longer than 12 seconds between
observations start a new path. Paths leave the globe with their aircraft.
Use replay to revisit a flight up to its last recorded position.

### Replaying ADS-B traffic

The bottom-center timeline starts in **Live** mode. It shows up to an hour
of activity across all recordings. Press **Play** to replay the last five
minutes or click the activity chart to seek. Each bar shows the peak aircraft
count in that time slice.

Choose **Range** (the calendar on small screens). Set **Start** and **End**
in your browser's local time or choose the most recent 15 minutes, 1 hour,
6 hours, 24 hours or 7 days. **Apply range** loads the first available
observation in that window. Press **Play** to start playback.
Use the slider or 30-second buttons to seek. Play at ½× to 25× and select
an aircraft to follow it and inspect its recorded diagnostics.

Replay shows aircraft only. The globe interpolates between recorded fixes.
Playback skips gaps longer than 12 seconds and stops at the end of the
chosen range. **Go live** restores current traffic, spacecraft
and the pass monitor. Recording continues independently during replay.

The dashboard saves successful Kismet polls even without a browser open.
It keeps seven days of compressed snapshots in `traffic.db` in the SatTrack
data directory. This includes aircraft identifiers, positions, flight data
and reception statistics. Anyone with dashboard access can browse this
history. Protect the dashboard and its API together. Storage varies with
traffic volume. Earlier aggregate type counts cannot reconstruct flights.

### Globe, satellites and aircraft

**Station** returns to the receiver. **Earth** zooms out to the globe. The
sun control switches to solar lighting and shows historical city lights at
orbital distances. Regional views stream [Esri World Imagery](https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer)
and [Terrain 3D](https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer).
Available imagery detail varies by location. Global textures are NASA Earth
Observatory's [Blue Marble, July 2004](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry/)
and [Black Marble, 2016](https://science.nasa.gov/earth/earth-observatory/earth-at-night/maps/).
These basemaps are separate from images received by the station. CesiumJS
loads from jsDelivr.

Select a spacecraft on the globe or in **Passes → Spacecraft · 3D** to follow it. Scroll to
zoom, drag to release the camera, or use **Station** or **Earth** to return.
SatTrack selects original display models for all five configured NORAD IDs,
including optional targets. The models approximate external geometry and are
enlarged for visibility. The forward axis follows Earth-fixed orbital motion.
Actual attitude, solar array angles and antenna deployment are not in the TLE.
New, unmatched NORAD IDs use a generic spacecraft.

Run `python scripts/build_satellite_models.py` to rebuild the spacecraft.
Design references include NASA's [ISS truss](https://www.nasa.gov/international-space-station/integrated-truss-structure/)
and [solar arrays](https://www.nasa.gov/image-article/solar-arrays-international-space-station-2/),
the [Meteor-M configuration](https://www-cdn.eumetsat.int/files/2020-04/pdf_conf_p46_s1_03_asmus_v.pdf#page=6),
and AMSAT's [AO-91](https://www.amsat.org/two-way-satellites/ao-91/),
[SO-50](https://www.amsat.org/two-way-satellites/so-50-satellite-information/)
and [AO-73](https://amsat-uk.org/wp-content/uploads/2015/07/s1p01funcubev09.pdf#page=6) references.

Select an aircraft on the globe or in **Aircraft** to follow it. The camera
flies toward the moving target. Select another aircraft or satellite during
the flight to redirect it from the current view, or drag to release it. SatTrack
uses the Kismet type designator, a local Mode S address lookup and recognizable
model names. Aircraft are enlarged at map scale. Close views show model
proportions in neutral paint. The details identify a type-specific model,
family or category substitute, or generic substitute for unknown aircraft.
SatTrack estimates movement from ground speed, track and successive fixes.
The model steers toward corrections and banks into turns. Pitch approximates
the flight path from vertical speed or altitude changes. Neither angle is
measured aircraft attitude. Helicopters can hover. Estimates are marked after
eight seconds, and positions expire after one minute. When a followed aircraft
drops out, the camera follows its estimated path for ten more seconds before
returning to Station view.

The library includes 220 local GLB files, with 219 type-specific aircraft and
a generic glider. Of these, 151 are original SatTrack display meshes and 69
come from FlightGear-derived collections. Keep the [model credits](sattrack/web/static/aircraft/NOTICE.txt),
license and corresponding sources with the files. Rebuild the original
meshes with `python scripts/build_aircraft_models.py`.

The offline [Mictronics aircraft database](https://github.com/Mictronics/aircraft-database)
export 536 supplies 440,024 address mappings and 2,793 type descriptions under
[ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/). The dashboard loads
only the requested meshes. Refresh the index with
`python scripts/update_aircraft_registry.py`, then restart the dashboard.

Regional evaluation used twelve [ADS-B Exchange history samples](https://www.adsbexchange.com/data-products/sample-data/)
from December 1, 2026, two hours apart, within 85 nautical miles of the station.
Of 1,493 airborne observations, 1,452 matched a type-specific mesh (97.3%),
one used a family substitute, 19 used a category substitute, and 21 were
unidentified. This covers 173 of the 184 identified types. Counts include
repeat observations. The evaluation data is neither bundled nor queried at runtime.

SatTrack counts aircraft types in one map sample per minute. The local
`aircraft-types.db` stores aggregate counts only. To review which models are
most useful at your station, run one of these commands.

```bash
python -m sattrack.aircraft_history                   # accumulated counts
python -m sattrack.aircraft_history --kismet          # retained Kismet devices
python -m sattrack.aircraft_history /path/to/logs     # closed .kismet files, read-only
```

### Verification

```bash
python -m unittest discover -s tests -v
node --test tests/*.test.cjs
```

The optional native replay tests use `SATTRACK_TEST_LRPT_WAV` for a 16-bit
stereo Meteor M2 QPSK recording and `SATTRACK_TEST_APT_WAV` for an APT audio
recording. They run with the relevant decoders installed and need no SDR.

---

## Quick start (any Linux + RTL-SDR)

Plug in your RTL-SDR dongle, then copy/paste **one command**:

```bash
curl -fsSL https://raw.githubusercontent.com/luciuswayne/SatTrack/main/scripts/bootstrap.sh | bash
```

That clones the repo to `~/SatTrack`, installs **everything** (RTL-SDR tools,
Kismet + ADS-B capture, decoders, Python deps), asks where your antenna is,
sets up services, and starts the dashboard.

Open **http://YOUR-BOX-IP:8082/** in any browser on your network.

### What happens during install

| Step | What gets installed / configured |
|------|----------------------------------|
| **1 — System deps** | `rtl-sdr`, `sox`, `direwolf`, `noaa-apt`, Meteor live decoders, `satdump`, **Kismet + `kismet-capture-rtladsb`**, RTL-SDR udev rules, Python venv |
| **2 — Location** | Your ground-station coordinates (address, city, ZIP, or lat/lon) |
| **3 — Kismet** | ADS-B source on your RTL-SDR, login password, SDR handoff config |
| **4 — Services** | `kismet`, `satwatch`, `sattrack-serve` systemd units |
| **5 — Verify** | `python run.py doctor` — confirms dongle + Kismet + decoders |

**Kismet is installed in step 1**, not as a separate manual step. The installer
adds the [official Kismet apt repository](https://www.kismetwireless.net/packages/)
on Debian/Ubuntu when needed (baseline distros often lack a current build),
installs `kismet-capture-rtladsb` for RTL-SDR aircraft tracking, and writes
`/etc/kismet/kismet_site.conf` with the ADS-B source.

### Supported distros

Debian, Ubuntu, Kali, Raspberry Pi OS, Fedora, Arch, openSUSE — anything with
`apt`, `dnf`, `pacman`, or `zypper`. No Kali-specific assumptions.

---

## Step-by-step (if you prefer)

```bash
# 1. Get the code
git clone https://github.com/luciuswayne/SatTrack.git ~/SatTrack
cd ~/SatTrack

# 2. Install everything (RTL-SDR, Kismet, decoders, location, services)
bash scripts/install.sh

# 3. Start and open the dashboard
bash scripts/start.sh
```

---

## What install.sh installs

| Component | Purpose | When |
|-----------|---------|------|
| **rtl-sdr** | Tune the dongle during satellite passes | Step 1 |
| **Kismet + kismet-capture-rtladsb** | ADS-B aircraft on the dashboard map | Step 1 (packages) + Step 3 (config) |
| **sox** | Audio processing for FM captures | Step 1 |
| **direwolf** | APRS/packet decode (ISS, etc.) | Step 1 |
| **noaa-apt** | NOAA weather satellite image decode | Step 1 |
| **meteor_demod + meteor_decode** | Live LRPT preview and final image | Step 1 |
| **satdump** | Meteor LRPT and other live pipelines | Step 1 (apt or build from source) |
| **gr-satellites** | Amateur telemetry (Debian/Ubuntu, built from source) | Step 1 |
| **Python venv** | Skyfield predictions, FastAPI web dashboard | Step 1 |

Kismet shares the dongle with SatTrack: Kismet runs ADS-B most of the time;
SatTrack stops Kismet only during a satellite pass, then starts it again.

---

## Observation location

The install script asks where your ground station is. You can enter:

| Option | Example | Notes |
|--------|---------|-------|
| Street address | `123 Main St, Dallas TX` | Geocoded automatically |
| City, ZIP, or area code | `Plano TX`, `75074`, or `214` | No coordinate lookup needed |
| GPS coordinates | `33.0198, -96.6989` | Optional, for advanced users |

Re-run anytime: `python scripts/set_observer_location.py`

---

## Scripts

| Script | Purpose |
|--------|---------|
| `scripts/bootstrap.sh` | One command: clone + install + start |
| `scripts/install.sh` | Install all deps, Kismet, location, services |
| `scripts/start.sh` | Start services and print dashboard URL |
| `scripts/configure.sh` | Optional: change Kismet creds, location, services |
| `scripts/download.sh` | Clone/update repo only |

---

## Manual commands

```bash
source .venv/bin/activate
python run.py doctor          # check SDR + config
python run.py passes          # next 24h of passes
python run.py                 # dashboard + auto-monitoring
python run.py serve           # dashboard only
```

Service logs (after install):

```bash
journalctl -u satwatch -f         # capture daemon
journalctl -u sattrack-serve -f   # web dashboard
journalctl -u kismet -f           # ADS-B / Wi-Fi
```

---

## Windows / dev (no SDR)

```bash
pip install -r requirements.txt
cp config.example.json config.json
python scripts/set_observer_location.py
python run.py serve
```

Runs in dry-run mode without an RTL-SDR — predictions and the dashboard still work.

### Public URL (reverse proxy)

Canonical hostname: **https://sattrack.luciuswayne.com/** (Cloudflare Tunnel or nginx → `:8082`).

1. Add a tunnel public hostname `sattrack.luciuswayne.com` → `http://127.0.0.1:8082` (see `scripts/reverse-proxy/cloudflare-tunnel-ingress.example.yml`).
2. Run `bash scripts/check_sattrack_proxy.sh` on the ground-station host.
3. Restart the dashboard after code updates (`pm2 restart …` or `systemctl restart sattrack-serve`).

Localhost uses WebSockets with an HTTP fallback. Remote dashboards use
`/api/dashboard` and fetch `/api/tracks` as the orbits update. Allow
`/api/monitor` and `/api/monitor/image/*` through the proxy without caching.

---

## Hardware

- RTL-SDR USB dongle (one dongle shared with Kismet)
- VHF/UHF antenna for satellites; 1090 MHz for ADS-B via Kismet
- Any supported Linux host (not Kali-specific)

---

## License

Public RF monitoring only — amateur satellites, weather imagery, ADS-B.
Decode and archive what you're licensed to receive in your jurisdiction.
