# g.tec GSR + Tobii Pro Glasses 2 + Unity Driving Simulation ↔ LSL pipeline

Records Tobii Pro Glasses 2 gaze/IMU data, GSR (g.Nautilus via Simulink) and event markers (lab markers, Unity) with Lab Streaming Layer, writes the markers additionally into the glasses' SD recording, and converts SD data / scene video to LSL time offline.

**Full documentation:** [`docs/WORKFLOW.md`](docs/WORKFLOW.md)

## The golden rule

1. Start everything that produces LSL streams (Simulink GSR, bridge, marker scripts, Unity …) – each stream must be visible in the LabRecorder.
2. **LabRecorder → Record.**
3. **Tobii Controller → start recording.**
4. Measurement (end marker *before* step 5).
5. **Controller → stop**, directly afterwards **LabRecorder → stop.**
6. Stop everything else.

The LabRecorder recording must always enclose the Controller (SD) recording.

## Repository layout

```
scripts/     Python tools (bridge, offline sync, diagnostics)
unity/       LslMarkerSender.cs + minimal Unity test project
simulink/    GSR model (g.Nautilus -> LSL)
docs/        WORKFLOW.md + validation figures
```

## Quick start

```
pip install -r requirements.txt

# recording laptop (on the glasses WLAN, lab network via cable)
python scripts/tobii_g2_lsl_bridge.py --forward-markers LabMarkers UnityMarkers
python scripts/lsl_list_streams.py            # what is visible in the network?

# offline
python scripts/tobii_g2_sync.py --sd <folder>/livedata.json.gz --xdf <session>.xdf --markers LabMarkers UnityMarkers
```

Recorded data (`.xdf`, `.mp4`, `livedata.json.gz`, exports) is excluded via `.gitignore` and must never be committed.
