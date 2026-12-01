"""
tobii_g2_sync.py  -  Tobii Pro Glasses 2: SD-Aufnahme  <->  Video  <->  LSL

Verbindet drei Zeitachsen ueber die gemeinsame Brillen-Uhr (ts, Mikrosekunden):

    Video-Zeit  --(vts-Pakete der SD-Aufnahme)-->  Brillen-Zeit ts
    Brillen-Zeit ts  --(Kanal 0 der Bridge-Streams im XDF)-->  LSL-Zeit

Aufruf:
    python tobii_g2_sync.py --sd livedata.json.gz --xdf session.xdf
    python tobii_g2_sync.py --sd livedata.json.gz --xdf session.xdf --video fullstream.mp4 --out rec004

Ergebnis (CSV, Trennzeichen Komma):
    <out>_gaze.csv     SD-Blickdaten (vollstaendig, ohne WLAN-Verluste) mit t_lsl und t_video
    <out>_gyro.csv     SD-Gyro mit t_lsl und t_video
    <out>_accel.csv    SD-Accel mit t_lsl und t_video
    <out>_markers.csv  jeder LSL-Marker mit Brillen-Zeit und Video-Zeit (mm:ss.fff)

Als Modul:
    from tobii_g2_sync import load_sd, Sync
    sd = load_sd("livedata.json.gz"); sync = Sync.from_files(sd, "session.xdf")
    sync.video_to_lsl(201.4)      # Sekunde 201.4 im Video -> LSL-Zeit
    sync.lsl_to_video(13097.2)    # LSL-Zeit -> Sekunde im Video
"""
import argparse
import csv
import gzip
import json
import shutil
import subprocess

import numpy as np
import pyxdf

GAZE_LAYOUT = {  # gleiche Kanalbelegung wie im Bridge-Stream TobiiG2_Gaze
    "gp": (1, 2), "gp3": (3, 3),
    "pc_left": (6, 3), "pc_right": (9, 3),
    "pd_left": (12, 1), "pd_right": (13, 1),
    "gd_left": (14, 3), "gd_right": (17, 3),
}
GAZE_LABELS = ["ts_glasses", "gp_x", "gp_y", "gp3_x", "gp3_y", "gp3_z",
               "pc_l_x", "pc_l_y", "pc_l_z", "pc_r_x", "pc_r_y", "pc_r_z",
               "pd_l", "pd_r",
               "gd_l_x", "gd_l_y", "gd_l_z", "gd_r_x", "gd_r_y", "gd_r_z"]
TOBII_STREAMS = ["TobiiG2_Gaze", "TobiiG2_Gyro", "TobiiG2_Accel"]


# ---------------------------------------------------------------------------
# SD-Daten laden
# ---------------------------------------------------------------------------
def load_sd(path):
    """Liest livedata.json.gz und liefert Arrays (ts immer in Mikrosekunden, int64)."""
    rows = [json.loads(line) for line in gzip.open(path, "rt") if line.strip()]

    frames = {}                      # ts -> 20 Werte (Kanal 0 = ts in s)
    imu = {"gy": [], "ac": []}
    vts, sig, events = [], [], []
    for r in rows:
        ts, ok = r["ts"], r.get("s", 1) == 0
        if "type" in r:                  # Events per POST /api/events (z. B. weitergeleitete Marker)
            events.append(r)
        elif "vts" in r:
            vts.append((ts, r["vts"]))
        elif "sig" in r:
            sig.append((ts, r["sig"], r.get("dir", "")))
        elif "gy" in r or "ac" in r:
            k = "gy" if "gy" in r else "ac"
            imu[k].append([ts] + (r[k] if ok else [np.nan] * 3))
        else:
            for key in ("gp", "gp3", "pc", "pd", "gd"):
                if key in r:
                    name = key if key in ("gp", "gp3") else f"{key}_{r.get('eye')}"
                    start, n = GAZE_LAYOUT[name]
                    f = frames.setdefault(ts, [ts / 1e6] + [np.nan] * 19)
                    val = r[key] if isinstance(r[key], list) else [r[key]]
                    f[start:start + n] = val if ok else [np.nan] * n
    gaze_ts = np.array(sorted(frames), dtype=np.int64)
    return {
        "gaze_ts": gaze_ts,
        "gaze": np.array([frames[t] for t in gaze_ts]),
        "gyro": np.array(sorted(imu["gy"]), dtype=float),
        "accel": np.array(sorted(imu["ac"]), dtype=float),
        "vts": np.array(sorted(vts), dtype=np.int64),
        "sig": sig,
        "events": events,
    }


# ---------------------------------------------------------------------------
# Zeit-Umrechnung
# ---------------------------------------------------------------------------
def lower_envelope_fit(x, y):
    """Gerade an die UNTERKANTE einer Punktwolke (Moon et al. 1999, "Estimation and removal
    of clock skew from network delay measurements"): die Gerade, die unter ALLEN Punkten liegt
    und dabei so hoch wie moeglich ist. Loesung = die Kante der unteren konvexen Huelle,
    die ueber dem mittleren x liegt. Physikalischer Grund: kein Paket kann schneller als
    die Mindestlaufzeit ankommen, also gibt es keine "zu tiefen" Ausreisser."""
    o = np.argsort(x)
    x, y = np.asarray(x, float)[o], np.asarray(y, float)[o]
    hull = []
    for p in zip(x, y):                       # untere konvexe Huelle (monotone chain)
        while len(hull) >= 2 and ((hull[-1][0] - hull[-2][0]) * (p[1] - hull[-2][1])
                                  - (hull[-1][1] - hull[-2][1]) * (p[0] - hull[-2][0])) <= 0:
            hull.pop()
        hull.append(p)
    xm = x.mean()
    for (x1, y1), (x2, y2) in zip(hull[:-1], hull[1:]):
        if x1 <= xm <= x2:
            a = (y2 - y1) / (x2 - x1)
            return a, y1 - a * x1
    a, b = np.polyfit(x, y, 1)                # Notfall (sollte nicht vorkommen)
    return a, b + np.min(y - (a * x + b))


class Sync:
    def __init__(self, vts, ts_live_s, t_lsl, clock=None):
        # Video <-> Brille: pro vts-Paket gilt  ts = vts + versatz
        self.vts_ts = vts[:, 0].astype(float)
        self.vts_off = (vts[:, 0] - vts[:, 1]).astype(float)
        self.live_range = (ts_live_s.min(), ts_live_s.max())
        if clock is not None and len(clock) >= 60:
            # Beste Methode: Unterkante von (Ankunft - Brillen-Zeit) ueber die ganze Session
            ts_c, d_c = clock[:, 0], clock[:, 1]
            a_d, b_d = lower_envelope_fit(ts_c, d_c)
            self.a, self.b, self.method = 1 + a_d, b_d, "Unterkante TobiiG2_Clock"
            self.clock_res_ms = (d_c - (a_d * ts_c + b_d)) * 1e3
        else:
            # Ersatz (aeltere Aufnahmen ohne Clock-Stream): Gerade durch die Bridge-Zeitstempel
            self.a, self.b = np.polyfit(ts_live_s, t_lsl, 1)
            self.method = "Gerade durch Bridge-Zeitstempel"
            self.clock_res_ms = None
        # Abweichung der live vergebenen Bridge-Zeitstempel von der Umrechnung
        res = t_lsl - (self.a * ts_live_s + self.b)
        self.res_ms = res * 1e3
        self.res_std_ms, self.res_max_ms = res.std() * 1e3, np.abs(res).max() * 1e3

    @classmethod
    def from_files(cls, sd, xdf_path):
        streams, _ = pyxdf.load_xdf(xdf_path, dejitter_timestamps=False)
        by_name = {s["info"]["name"][0]: s for s in streams}
        ts_all, lsl_all = [], []
        for name in TOBII_STREAMS:
            if name in by_name and len(by_name[name]["time_stamps"]):
                ts_all.append(by_name[name]["time_series"][:, 0])
                lsl_all.append(by_name[name]["time_stamps"])
        if not ts_all:
            raise SystemExit("Keine TobiiG2-Streams im XDF gefunden.")
        clock = None
        if "TobiiG2_Clock" in by_name and len(by_name["TobiiG2_Clock"]["time_stamps"]):
            c = by_name["TobiiG2_Clock"]
            # Spalten: ts_glasses, d_min (aus der LSL-Ankunftszeit neu berechnet)
            clock = np.column_stack([c["time_series"][:, 0], c["time_stamps"] - c["time_series"][:, 0]])
        sync = cls(sd["vts"], np.concatenate(ts_all), np.concatenate(lsl_all), clock)
        sync.streams = by_name
        return sync

    # ts in Sekunden (Brillen-Uhr)
    def ts_to_lsl(self, ts_s):
        return self.a * np.asarray(ts_s) + self.b

    def lsl_to_ts(self, t_lsl):
        return (np.asarray(t_lsl) - self.b) / self.a

    def ts_to_video(self, ts_s):
        ts_us = np.asarray(ts_s) * 1e6
        return (ts_us - np.interp(ts_us, self.vts_ts, self.vts_off)) / 1e6

    def video_to_ts(self, t_video_s):
        # Versatz ist (praktisch) konstant -> eine Iteration reicht
        guess = np.asarray(t_video_s) * 1e6 + self.vts_off[0]
        return (np.asarray(t_video_s) * 1e6 + np.interp(guess, self.vts_ts, self.vts_off)) / 1e6

    def video_to_lsl(self, t_video_s):
        return self.ts_to_lsl(self.video_to_ts(t_video_s))

    def lsl_to_video(self, t_lsl):
        return self.ts_to_video(self.lsl_to_ts(t_lsl))


# ---------------------------------------------------------------------------
# Pruefungen
# ---------------------------------------------------------------------------
def compare_live_vs_sd(sd, sync):
    """Sind Live-Daten (XDF) und SD-Daten dieselben Samples mit derselben Uhr?"""
    print("\nVergleich Live-Strom (XDF) <-> SD-Karte")
    pairs = [("TobiiG2_Gaze", sd["gaze_ts"], sd["gaze"][:, 1:3], slice(1, 3)),
             ("TobiiG2_Gyro", sd["gyro"][:, 0].astype(np.int64), sd["gyro"][:, 1:4], slice(1, 4)),
             ("TobiiG2_Accel", sd["accel"][:, 0].astype(np.int64), sd["accel"][:, 1:4], slice(1, 4))]
    for name, sd_ts, sd_val, cols in pairs:
        if name not in sync.streams:
            continue
        x = sync.streams[name]["time_series"]
        live_ts = np.round(x[:, 0] * 1e6).astype(np.int64)
        idx = {t: i for i, t in enumerate(sd_ts)}
        hit = [(i, idx[t]) for i, t in enumerate(live_ts) if t in idx]
        diff = [np.nanmax(np.abs(x[i, cols] - sd_val[j])) for i, j in hit
                if not np.all(np.isnan(x[i, cols])) and not np.all(np.isnan(sd_val[j]))]
        in_win = np.sum((sd_ts >= live_ts.min()) & (sd_ts <= live_ts.max()))
        print(f"  {name:14s} live {len(live_ts):6d} | davon auf SD gefunden {len(hit):6d} | "
              f"groesste Wert-Abweichung {max(diff) if diff else float('nan'):.4g} | "
              f"SD-Samples im selben Zeitraum {in_win} (fehlen live: {in_win - len(hit)})")


def check_same_recording(sd, sync):
    """Gehoeren SD-Datei und XDF zusammen? Die Brillen-Uhr beginnt nach jedem Einschalten
    neu, Zeitbereiche verschiedener Aufnahmen koennen sich also ueberschneiden.
    Darum wird der INHALT verglichen: gleiche Zeitstempel muessen gleiche Gyro-Werte haben."""
    if "TobiiG2_Gyro" not in sync.streams:
        return
    x = sync.streams["TobiiG2_Gyro"]["time_series"]
    live = {int(round(t * 1e6)): v for t, v in zip(x[:, 0], x[:, 1:4])}
    sd_g = sd["gyro"]
    common = [(live[int(r[0])], r[1:4]) for r in sd_g if int(r[0]) in live]
    same = sum(np.allclose(a, b, atol=1e-6, equal_nan=True) for a, b in common)
    if len(common) < 50 or same < 0.95 * len(common):
        raise SystemExit(f"FEHLER: livedata.json.gz und XDF stammen nicht aus derselben Aufnahme "
                         f"({same} von {len(common)} gemeinsamen Zeitstempeln mit gleichen Werten). "
                         f"Richtigen Aufnahme-Ordner gewaehlt?")
    print(f"  Zuordnung geprueft: {same} gemeinsame Gyro-Samples mit identischen Werten -> gleiche Aufnahme")


def video_info(path):
    if not shutil.which("ffprobe"):
        print("  ffprobe nicht gefunden - Video-Pruefung uebersprungen")
        return None
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=start_time,duration,avg_frame_rate,nb_frames",
                          "-of", "json", path], capture_output=True, text=True)
    return json.loads(out.stdout)["streams"][0]


def fmt_video(t):
    if not np.isfinite(t):
        return ""
    sign = "-" if t < 0 else ""
    t = abs(t)
    return f"{sign}{int(t // 60):02d}:{t % 60:06.3f}"


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def write_csv(path, header, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow([f"{v:.6f}" if isinstance(v, float) else v for v in r])
    print(f"  geschrieben: {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sd", required=True, help="livedata.json.gz aus der SD-Aufnahme")
    ap.add_argument("--xdf", required=True, help="XDF mit den TobiiG2-Streams der Bridge")
    ap.add_argument("--video", help="optional: fullstream.mp4 derselben Aufnahme")
    ap.add_argument("--out", default="tobii_sync", help="Praefix fuer die CSV-Dateien")
    ap.add_argument("--markers", nargs="+", default=["LabMarkers"], help="Namen der Marker-Streams im XDF")
    args = ap.parse_args()

    sd = load_sd(args.sd)
    sync = Sync.from_files(sd, args.xdf)
    sd_t0, sd_t1 = sd["gaze_ts"][0] / 1e6, sd["gaze_ts"][-1] / 1e6
    lo, hi = sync.live_range
    check_same_recording(sd, sync)

    print("SD-Aufnahme")
    print(f"  Brillen-Zeit {sd_t0:.3f} .. {sd_t1:.3f} s  (Dauer {sd_t1 - sd_t0:.1f} s), "
          f"{len(sd['gaze_ts'])} Gaze-Frames, {len(sd['gyro'])} Gyro, {len(sd['accel'])} Accel")
    print("\nVideo <-> Brille (vts)")
    print(f"  Versatz ts - vts: {sync.vts_off.min() / 1e6:.6f} .. {sync.vts_off.max() / 1e6:.6f} s "
          f"(Spannweite {np.ptp(sync.vts_off) / 1e3:.3f} ms)")
    print(f"  Video-Sekunde 0 = Brillen-Zeit {sync.video_to_ts(0.0):.6f} s")
    print(f"\nBrille <-> LSL  (Methode: {sync.method})")
    print(f"  Gangunterschied der Uhren {(sync.a - 1) * 1e6:+.2f} ppm")
    if sync.clock_res_ms is not None:
        q = np.percentile(sync.clock_res_ms, [50, 90])
        print(f"  Schnellstes Paket je Sekunde liegt ueber der Unterkante: Median {q[0]:.1f} ms, "
              f"90 % unter {q[1]:.1f} ms")
    print(f"  Live vergebene Bridge-Zeitstempel minus Umrechnung: Mittel {sync.res_ms.mean():+.2f} ms, "
          f"Std {sync.res_std_ms:.2f} ms, max |{sync.res_max_ms:.2f}| ms")
    print(f"  XDF enthaelt Bridge-Daten von Brillen-Zeit {lo:.1f} bis {hi:.1f} s")
    outside = np.mean((sd["gaze_ts"] / 1e6 < lo) | (sd["gaze_ts"] / 1e6 > hi))
    if outside > 0:
        print(f"  ACHTUNG: {outside * 100:.0f} % der SD-Daten liegen ausserhalb dieses Zeitraums -> "
              f"dort ist die LSL-Zeit hochgerechnet (extrapoliert).")

    compare_live_vs_sd(sd, sync)

    if sd["events"]:
        print("\nEvents in der SD-Aufnahme (POST /api/events)")
        lsl_markers = {}
        for name in args.markers:
            if name in sync.streams:
                for v, t in zip(sync.streams[name]["time_series"], sync.streams[name]["time_stamps"]):
                    lsl_markers.setdefault(v[0], []).append(t)
        for e in sd["events"]:
            t_ev = e.get("ets", e["ts"]) / 1e6          # ets = Markerzeit, ts = Eintreffen
            line = (f"  Video {fmt_video(float(sync.ts_to_video(t_ev)))}  {e.get('type')} "
                    f"'{e.get('tag', '')}'")
            if "ets" in e:
                line += f" | Laufzeit ts-ets {(e['ts'] - e['ets']) / 1e3:.1f} ms"
            if e.get("tag") in lsl_markers:   # gleichnamige Marker: den zeitlich naechsten nehmen
                cand = np.asarray(sync.lsl_to_ts(np.array(lsl_markers[e["tag"]])), float)
                diff = (t_ev - cand[np.argmin(np.abs(cand - t_ev))]) * 1e3
                line += f" | SD minus XDF {diff:+.1f} ms"
            print(line)

    if args.video:
        info = video_info(args.video)
        if info:
            dur = float(info.get("duration", "nan"))
            print(f"\nVideo {args.video}: start_time {info.get('start_time')} s, Dauer {dur:.3f} s, "
                  f"Bildrate {info.get('avg_frame_rate')}, Frames {info.get('nb_frames')}")
            print(f"  letztes vts-Paket bei Video-Sekunde {sd['vts'][-1, 1] / 1e6:.3f} "
                  f"(sollte kurz vor dem Videoende liegen)")

    print("\nExport")
    g = sd["gaze"]
    write_csv(f"{args.out}_gaze.csv", ["t_lsl", "t_video"] + GAZE_LABELS,
              ([float(sync.ts_to_lsl(r[0])), float(sync.ts_to_video(r[0]))] + list(r) for r in g))
    for key, name in (("gyro", "gy"), ("accel", "ac")):
        d = sd[key]
        write_csv(f"{args.out}_{key}.csv", ["t_lsl", "t_video", "ts_glasses", f"{name}_x", f"{name}_y", f"{name}_z"],
                  ([float(sync.ts_to_lsl(r[0] / 1e6)), float(sync.ts_to_video(r[0] / 1e6)), r[0] / 1e6] + list(r[1:])
                   for r in d))

    markers = []
    for name, s in sync.streams.items():
        if name not in args.markers or s["info"]["channel_format"][0] != "string":
            continue
        for val, t in zip(s["time_series"], s["time_stamps"]):
            ts = float(sync.lsl_to_ts(t))
            tv = float(sync.ts_to_video(ts))
            in_video = 0 <= tv <= sd["vts"][-1, 1] / 1e6 + 1
            markers.append([name, val[0], t, ts, tv, fmt_video(tv) if in_video else "ausserhalb"])
    if markers:
        print("\nMarker -> Video")
        for m in markers:
            print(f"  {m[5]:>11s}  {m[1][:60]}")
        write_csv(f"{args.out}_markers.csv",
                  ["stream", "marker", "t_lsl", "ts_glasses", "t_video_s", "t_video_mmss"], markers)


if __name__ == "__main__":
    main()
