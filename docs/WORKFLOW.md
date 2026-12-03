# Tobii Pro Glasses 2 – recording & synchronisation workflow (LSL / LabRecorder / Pro Lab)

Status 01.12.2026: **complete and validated on real hardware** (6 test sessions, 27.11.–01.12.). Closed loop: Unity / lab markers → LSL → LabRecorder **and** → glasses SD card; glasses data → LSL; SD data + scene video → LSL time; AOIs in Tobii Pro Lab.

Scripts referenced below are in `scripts/`, the Unity sender in `unity/`, the GSR Simulink model in `simulink/`.

---

## 1. The golden rule (read this first)

1. **Start everything that produces LSL streams first** (Simulink GSR, Tobii bridge, `lab_markers.py`, Unity, Neon …). Every stream must be visible in the LabRecorder (*Update*) before you record – a stream started later is **not** in the XDF.
2. When everything is ready: **LabRecorder → Record.**
3. **Then** start the recording in the **Tobii Controller**.
4. Measurement.
5. **Stop the Controller recording first, directly afterwards stop the LabRecorder.**
6. Everything else (Simulink, Unity, bridge, marker script …) can be stopped afterwards in any order.

**Why:** the LabRecorder recording must always **enclose** the Controller (SD) recording – first in, last out. Then everything on the SD card (gaze data, video, forwarded markers) is also covered by the XDF and can be converted to LSL time without extrapolation. Stopping the Controller before the LabRecorder does not endanger the XDF (the glasses write to SD independently).

**Markers that should also land on the SD card / in Pro Lab must be sent while the Controller recording runs** (e.g. "Test End" *before* stopping the Controller).

---

## 2. What the setup delivers

| Data | Where | Time base |
|---|---|---|
| Gaze 2D/3D, pupil centre/diameter, gaze direction per eye (50 Hz) | LSL `TobiiG2_Gaze` (live) + SD `livedata.json.gz` | LSL / glasses clock |
| Gyro (~92 Hz), accelerometer (~104 Hz) | LSL `TobiiG2_Gyro`, `TobiiG2_Accel` + SD | LSL / glasses clock |
| Scene video 1920×1080, 25 fps | SD `fullstream.mp4` | glasses clock (`vts`) |
| GSR (g.Nautilus, 250 Hz) | LSL `1ch_Nautilus_GSR_data_stream` (Simulink) | LSL |
| Lab markers / Unity markers | LSL `LabMarkers`, `UnityMarkers` (or `UnitySim_Markers`) **and** SD events (forwarded by the bridge) | LSL + glasses clock (`ets`) |
| AOI metrics | Tobii Pro Lab (from SD card) | Pro Lab time (0 = data start) |

---

## 3. Components and scripts

| File | Runs on | Purpose |
|---|---|---|
| `scripts/tobii_g2_lsl_bridge.py` | recording laptop | Reads the glasses live stream (UDP) → LSL streams `TobiiG2_Gaze/_Gyro/_Accel/_Events/_Clock`; optionally forwards marker streams to the glasses SD recording. |
| `scripts/lab_markers.py` | recording laptop | Type markers by hand → LSL `LabMarkers` (+ `LabMarkers_PCClock`: pair LSL time / PC unix time every 60 s). Own, Tobii-specific version (no EEG montage metadata). |
| `unity/LslMarkerSender.cs` | Unity | Minimal Unity marker sender (`UnityMarkers`, source_id `unity_simulation`); `LslMarkerSender.Send("event")` from any script; auto test markers every 3 s (switch off in Inspector); duplicate copies disable themselves. Needs package **LSL4Unity** (`https://github.com/labstreaminglayer/LSL4Unity.git`). |
| `scripts/lsl_list_streams.py` | any PC | Lists all LSL streams in the network (name, type, host, format, rate, source_id); `--watch NAME` shows samples live incl. clock offset. First check when a stream "is missing". |
| `scripts/tobii_g2_sync.py` | offline | SD data + XDF → LSL time and video time; checks that SD file and XDF belong together; exports CSVs; lists SD events. Also a Python module (`Sync`). |
| `scripts/tobii_g2_gaze_range_test.py` | offline | Validity per marker segment (gaze point / 3D point / each eye), gaze angles, head motion, plot. Needs `tobii_g2_sync.py` next to it. |
| `scripts/tobii_g2_rate_check.py` | recording laptop | Measures the true glasses rates from the live UDP stream (diagnostics). |
| `scripts/fake_unity_markers.py` | any PC | Stand-in for Unity (sends `UnityMarkers` every N s) – for testing without Unity. |
| `scripts/simulink_lsl_check.py` | recording laptop | Diagnostics for LSL streams from Simulink (rates, duplicates). |
| `simulink/` | recording laptop | GSR model (g.Nautilus → LSL), without the g.tec Tobii block. |

Python: `pip install -r requirements.txt`. Optional for the video check: FFmpeg (`ffprobe`).

---

## 4. One-time setup

- **Tobii Pro Glasses Controller:** if the installer hangs after *Next*, install the bundle with `TobiiProGlassesController.exe /passive /log install.log`. In the Controller create a project/participant as usual.
- **Network on the recording laptop:**
  - **Internal WLAN → Recording Unit WLAN** (SSID = serial number, password `TobiiGlasses`, RU = `192.168.71.50`).
  - **Lab network (LSL from other PCs, e.g. the Unity PC) → LAN cable.** Reason: lab WLAN and RU WLAN were both on 2.4 GHz channel 1 → collisions, DHCP failures, 25 % ping loss (USB WLAN stick useless). Disable "connect automatically" for the lab WLAN.
  - g.Nautilus radio on network channel 25 (2475 MHz) – no overlap with WLAN channel 1.
- **Firewall:** LSL needs UDP/TCP ports 16571–16604 between PCs; allow Python, Unity and LabRecorder on private networks (Windows asks at first start).
- **Unity:** Package Manager → *+* → *Add package from git URL* → `https://github.com/labstreaminglayer/LSL4Unity.git` (needs Git; otherwise download ZIP → *Add package from disk* → `package.json`). Put `LslMarkerSender.cs` in `Assets`, attach it **once** to an empty GameObject.
- **Tobii Pro Lab:** **25.19** is used. Tobii: from 25.19 Pro Glasses 2 is "no longer supported; functionality may degrade". Import, assisted mapping and metrics worked on 30.11.; fallback: previous release (April 2025).
- **SD card** may contain other people's recordings – never delete anything on it.

---

## 5. Session procedure (detailed)

0. Hardware: RU on, glasses on RU (HDMI), laptop on RU WLAN + lab LAN cable, SD card in RU, apply GSR + gel.
1. **Simulink GSR model** start (start gtec Suite -> g.HIsys -> Select "GSR_LSL" simulink model -> g.Nautilus → `1ch_Nautilus_GSR_data_stream`, without the g.tec Tobii block).
2. **Bridge:** `python tobii_g2_lsl_bridge.py --forward-markers LabMarkers UnityMarkers`
   (list every marker stream that should also go to the SD card, e.g. the simulator's `UnitySim_Markers`; without names only `LabMarkers`). **Only text (marker) streams are forwarded** – a numeric stream such as `UnitySim_Data` (13 ch @ 50 Hz) is refused with a warning, because every sample would become an event on the glasses; record it via the LabRecorder only. Console must show `Marker-Weiterleitung aktiv (… -> Brille)` for each stream and rates ~50 / ~92 / ~104 Hz every 10 s. Order relative to the marker senders does not matter – the bridge waits for them.
3. **Marker senders:** `python lab_markers.py`; Unity (Play).
4. **Controller:** participant, calibration (participant looks at the card centre at 0.8–1.2 m during the 2–5 s after start).
5. **LabRecorder:** *Update* → check that all streams are listed and ticked (`TobiiG2_Gaze`, `_Gyro`, `_Accel`, `_Events`, `_Clock`, GSR, `LabMarkers`, `LabMarkers_PCClock`, Unity streams …) → **Record**. Bridge should have run ≥ 30 s by now (normally automatic).
6. **Controller: start recording.**
7. Measurement. Plausibility markers: head shake + marker at start and end. Each forwarded marker prints `Marker an Brille [stream]: '…'`.
8. End marker → **Controller: stop recording** → **LabRecorder: Stop.**
9. Stop the rest: bridge (Ctrl+C), `lab_markers.py` (`q`), Unity, Simulink.
10. **Data:** note Controller recording name ↔ participant ↔ XDF. Copy the recording folder from the SD card (`projects/<id>/recordings/<id>/segments/1/` → `livedata.json.gz`, `fullstream.mp4`) into the session folder next to the XDF (for our scripts). For Pro Lab, import from the SD card itself (section 9). **Recorded data never goes into this repository.**
11. **After the Experiment:** Make sure to turn off all devices (tobii, gsr sensor, g.tec amplifier - and put them to charge (tobii battery to charging station, gsr sensor check battery by light color, g.tec amplifier put on inductive charging station)

---

## 6. Offline: SD data / video → LSL time

```
python tobii_g2_sync.py --sd <folder>\livedata.json.gz --xdf <session>.xdf --markers LabMarkers UnityMarkers [--video <folder>\fullstream.mp4] [--out <prefix>]
```

- **Always pass all marker streams with `--markers`** (default only `LabMarkers`).
- Aborts with an error if SD file and XDF are not from the same recording (compares gyro values; needed because the glasses clock restarts at every power-up, so time ranges of different recordings overlap).
- Console report: drift glasses↔PC, WLAN latency, error of the live bridge timestamps, live-vs-SD comparison, every SD event with video time, latency and "SD minus XDF".
- Output: `<prefix>_gaze.csv`, `_gyro.csv`, `_accel.csv` (SD data with `t_lsl`, `t_video`), `_markers.csv` (every marker with glasses time and video time mm:ss.fff; "ausserhalb" = outside the video).
- **Use the SD data as master** for analysis (complete; the live stream loses 0.25–0.7 % of samples over WLAN). The live stream is for real time and serves as clock bridge.
- Module use: `from tobii_g2_sync import load_sd, Sync; sync = Sync.from_files(load_sd(sd), xdf); sync.video_to_lsl(t)`, `sync.lsl_to_video(t)`.

---

## 7. Stream and data reference

| Stream | Rate | Channels |
|---|---|---|
| `TobiiG2_Gaze` | 50 Hz | 0 ts_glasses (s) · 1–2 gaze point 2D (0–1 in scene video, x 0 = left, y 0 = top) · 3–5 gaze point 3D (mm) · 6–11 pupil centre L/R · 12–13 pupil diameter L/R (mm) · 14–19 gaze direction L/R (unit vectors) |
| `TobiiG2_Gyro` | ~92 Hz irregular | 0 ts_glasses · 1–3 deg/s |
| `TobiiG2_Accel` | ~104 Hz irregular | 0 ts_glasses · 1–3 m/s² |
| `TobiiG2_Events` | irregular, string | JSON: `pts`/`vts` (video time), `sig` (sync-port pulses, 1 s high every ~10 s), events (`type`/`tag`/`ets`), bridge start/stop |
| `TobiiG2_Clock` | 1 Hz | fastest packet per second (LSL timestamp = arrival): ts_glasses, d_min, offset used online – basis for the offline clock fit |

- Invalid samples (status ≠ 0) → NaN (on SD: status code + zeros). Every glasses sample exactly once; monotone timestamps.
- `gd` coordinates: x positive = left, y up, z forward.
- **Gaze range** (test 30.11., `docs/gaze_range_map.png`): the scene video covers about −38…+37° horizontally and −20…+27° vertically (eye-in-head). Outside it the gaze point (`gp`, `gp3`) is invalid, but the eyes are still measured (horizontally to ~±55–65°, up to ~+60°) → "ring disappears in the Controller" = gaze outside the video, not tracking loss. **Exception down:** below ~−35° both eyes are lost (eye cameras sit low / eyelid). Driving simulator (5.6 min natural behaviour, `docs/driving_simulator_gaze_map.png`): 90 % gaze point in video, 7 % outside (almost all downward: wheel/hands), no tracking loss ≥ 0.5 s; lateral glances are made with the head.
- Measured rates: eye tracking 50 Hz (`sys_et_freq`), gyro/accelerometer on their own clocks.

---

## 8. Timing and synchronisation – how it works and how good it is

- **Glasses clock** (`ts`, µs) is shared by live stream, SD data and video (`ts − vts` exactly constant per recording). Data start 0.3–0.8 s before video second 0.
- **Online (bridge):** LSL timestamp = glasses time + offset; offset = fastest packet over 60 s, slew-limited. Error vs. offline fit: mean +0.7 … +3.5 ms, max ≤ 15 ms (only in the first ~15 s) – fine for real time.
- **Offline (`tobii_g2_sync.py`):** line through the **lower envelope** of (arrival − glasses time) from `TobiiG2_Clock` (convex hull, Moon et al. 1999). Drift glasses↔PC 1–9 ppm, different every day → fitted per session. Typical WLAN latency ~20 ms above the envelope, fast packets are rare (hence no simple online minimum). See `docs/clock_and_video_sync_check.png`.
- **Markers on the SD card:** the bridge sends each marker with `ets` = marker time in glasses time; the RU stamps `ts` on arrival (`ts − ets` = latency, median ~28 ms, outliers up to 350 ms – irrelevant because `ets` is used). SD marker vs. XDF marker after offline mapping: **−0.4 … −0.7 ms (LabMarkers), mean −0.65 ms, range −3.8 … +0.3 ms (122 Unity markers, session 6).** First marker per stream used to take ~0.7 s (first clock handshake) → bridge now pre-warms it (01.12., not yet hardware-tested).
- **Other PCs (Unity PC):** LSL measures the clock offset between PCs (LabRecorder stores it, pyxdf corrects it on loading; the bridge uses `time_correction()` when forwarding). In session 6 Unity ran on the recording laptop itself – cross-PC path still to confirm.
- **Video ↔ data:** scene-video motion vs. gyro: agreement within ~1 frame (video leads by ~56 ms; camera vs. IMU delay not separable without external reference).
- **Unity:** a marker is stamped when the Unity code runs; the frame appears on screen typically 1–3 frames later (measure once with a photodiode if reaction times matter).

---

## 9. Tobii Pro Lab – AOI analysis (25.19)

**Idea:** AOIs are drawn on a fixed **snapshot**; gaze lives in the moving scene video; **assisted mapping** transfers each fixation onto the snapshot. Without mapping the AOIs stay empty.

1. **Import:** SD card in card reader → new project, type **Glasses** → *Import → Glasses Recording* → select the **`.ttgp` file on the SD card** → tick only your recording. (Copies of `livedata.json.gz`/video are not enough for Pro Lab.)
2. **Snapshot:** open recording → *Gaze data → Snapshots* → *Show snapshot* on → **+** → image. Photo from the driver's head position with the normal lens (1×) or a sharp video frame; better one snapshot per monitor/region (angled monitors are not one plane). Draw AOIs in the snapshot tab (polygon), name them right away. **Overlapping AOIs are counted twice** (e.g. HUD inside centre monitor). Do not draw AOIs in the recording's own AOI tab (keyframes – manual alternative).
3. **Gaze filter:** *Gaze data → Settings* → **Tobii I-VT (Attention)** (with *Raw* there are no fixations and no mapping).
4. **Assisted mapping:** timeline *Entire Recording* → play marker to start → pull the **yellow handle** to cover the section (= mapping interval) → **right-click on it or "…" above the timeline → Run assisted mapping** (progress: *Activities* top right; ~1 min per min). A custom TOI alone does not start mapping.
5. **Check:** row *Mapped gaze data chart* (similarity per fixation; threshold under *Snapshots*, default 70). Spot-check side monitors, fast head turns, over-exposed frames; correct by clicking the right spot on the snapshot. Moving monitor content and auto-exposure make mapping on the screens harder (main argument for marker-based mapping, e.g. AprilTags).
6. **Times of interest:** mapping creates a snapshot TOI automatically (use it). Custom TOIs can only anchor on RecordingStart/End, SyncPortIn, snapshot interval events (+ offset). Forwarded markers appear under *Events* as **"Logged live Event"** (correct times) but cannot anchor TOIs in 25.19. Pro Lab time 0 = data start (0.42 s before video second 0 in session 5). Future option: TTL pulse into the RU sync-in → `SyncPortInHigh` events usable as TOI anchors.
7. **Tags:** snapshot tab → *Tags → Create and edit Tags* → tag group(s), one tag per AOI, **rename tags** (default `Tag1…`).
8. **Metrics visualizations:** metrics **without "Binned"** for one value per AOI; *X-axis = AOI tag group*. Colours follow the axis position, not the AOI colours (harmless).
9. **Metrics Export** (dropdown next to *Analyze*): recording, TOI, AOIs, metrics → xlsx, one row per AOI (e.g. total/average duration of fixations, whole fixations, visits, number of visits, time to first fixation). Per-sample export (*Data Export*, tsv, "AOI hit") can be brought to LSL time via `tobii_g2_sync.py` (time base to be checked).

---

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Stream missing in LabRecorder | Sender not running or started after *Record* → *Update*; check with `lsl_list_streams.py`; firewall (ports 16571–16604); wrong network (lab via LAN cable). |
| Bridge: "Seit 3 s keine Daten" | Glasses not connected / laptop not on RU WLAN. The bridge keeps trying – no restart needed. |
| Marker not on SD / not in Pro Lab | Sent while no Controller recording ran (end marker after stop); stream name not passed to `--forward-markers`; bridge console shows `nicht an Brille gesendet`. |
| Bridge: "ist kein Marker-Stream … wird NICHT an die Brille weitergeleitet" | A numeric data stream was passed to `--forward-markers` – remove it there; tick it in the LabRecorder instead. |
| Every Unity marker arrives several times | `LslMarkerSender` attached more than once → Hierarchy search `t:LslMarkerSender`, keep one (current version disables duplicates). |
| Unity: error about `UnityEngine.Input` | New Input System only – handled in current script (test key M only with legacy input). |
| `tobii_g2_sync.py`: "stammen nicht aus derselben Aufnahme" | Wrong `livedata.json.gz` / XDF pair. |
| Controller: calibration timeout, flapping connection | WLAN collision → lab via cable, RU WLAN alone on the internal adapter. |
| Controller: "Error while starting the new recording" | Orphan recording still open on the RU → stop it or restart the RU. |
| Pro Lab: no "Run assisted mapping" | Gaze filter on Raw, or no mapping interval (yellow handle) selected. |

---

## 11. Validation summary

| Session | Date | Content | Key results |
|---|---|---|---|
| 1 | 27.11. | bridge v1, 160 s | 49.90 / 92.1 / 103.6 Hz, GSR 250.00 Hz; SD clock = live clock (all samples identical); video ↔ LSL confirmed in VLC; LabRecorder started late → wrapping rule. |
| 2 | 27.11. | bridge v2 | online offset steps (rare fast packets); forwarding off → fixed. |
| 3 | 27.11. | v3, 10 min | marker forwarding works; clock stream + hull fit (drift +9.1 ppm); video ↔ gyro within ~1 frame. |
| 4 | 30.11. | gaze range test | camera window vs. eye tracking range (section 7). |
| 5 | 30.11. | driving simulator, 5.6 min | 90 % gaze in video, no tracking loss; Pro Lab import/mapping/metrics worked. |
| 6 | 01.12. | full loop with Unity, 384 s | all 11 streams recorded (GSR 250.00 Hz, gaze 49.93 Hz); 127 Unity markers in XDF (3.002 s apart), all 122 sent during the SD recording on the SD card; SD vs. XDF −0.65 ms mean; drift +5.2 ppm; online bridge error +0.65 ± 0.92 ms. |

---

## 12. Why not the g.tec Simulink Tobii block

Needs special study/participant names on the SD card, WLAN only, starts recordings itself and leaves them open after crashes; fixed sample time 1/2560 s → with the Nautilus at 250 Hz the base step becomes 15.6 µs → slower than real time → Nautilus `Error (101)`; with workarounds (1/2500 + rate transition) the g.tec LSL block has only one outlet per model (GSR and Tobii rows interleaved), the block drops data (26–44 Hz instead of 50) and loses the glasses timestamps. → Python bridge instead; Simulink only for GSR.

---

## 13. Open

- Confirm the cross-PC marker path with the real simulator (`UnitySim_Markers`; meaning of `UnitySim_Data`, 13 ch @ 50 Hz) and the pre-warmed first marker.
- Pro Lab details: mapping quality on side monitors/wheel, snapshot per monitor, HUD cut out of the centre-monitor AOI, per-sample export → LSL time.
- Optional: TTL from Unity into RU sync-in (markers as Pro Lab TOI anchors); photodiode for Unity display latency; external reference for the video–gyro lag.
- Sync cable RU 3.5 mm → g.Nautilus (do not build yourself – 3.3 V vs. biosignal inputs).
