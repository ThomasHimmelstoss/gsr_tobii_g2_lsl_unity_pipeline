"""
tobii_g2_gaze_range_test.py  -  Was liefert die Brille, wenn man weit nach aussen schaut?

Frage: Verschwindet der Blickpunkt im Controller nur, weil er ausserhalb des Szenenvideos
liegt - oder misst die Brille dann gar nichts mehr?

Auswertung je Abschnitt zwischen zwei LabMarkers (Marker = Beginn eines Abschnitts,
der naechste Marker beendet ihn), getrennt nach Datentyp:
    gp   2D-Blickpunkt im Szenenvideo (0..1)      -> "wird im Controller gezeichnet"
    gp3  3D-Blickpunkt (Schnitt beider Blickstrahlen)
    gd   Blickrichtung je Auge (Einheitsvektor)   -> "Auge wird getrackt"
    pc/pd Pupillenmitte / Pupillendurchmesser je Auge
Gelesen wird die SD-Datei (vollstaendig, mit Original-Statuscodes); die Marker kommen
aus dem XDF und werden ueber tobii_g2_sync.py in Brillen-Zeit umgerechnet.

Aufruf:
    python tobii_g2_gaze_range_test.py --sd livedata.json.gz --xdf session.xdf [--out gaze_range]
Ergebnis: Tabelle in der Konsole, <out>_segments.csv, <out>.png
"""
import argparse
import collections
import csv
import gzip
import json

import numpy as np

from tobii_g2_sync import Sync, load_sd

PARTS = ["gp", "gp3", "gd_left", "gd_right", "pd_left", "pd_right", "pc_left", "pc_right"]


def load_frames(path):
    """Je Frame (ts) und Datentyp: (Status, Werte). Status 0 = gueltig."""
    frames = collections.defaultdict(dict)
    for line in gzip.open(path, "rt"):
        r = json.loads(line)
        for k in ("gp", "gp3", "gd", "pd", "pc"):
            if k in r:
                name = k if k in ("gp", "gp3") else f"{k}_{r.get('eye')}"
                frames[r["ts"]][name] = (r.get("s", 1), r[k])
    ts = np.array(sorted(frames), dtype=np.int64)
    status = {p: np.array([frames[t].get(p, (-1, None))[0] for t in ts]) for p in PARTS}
    val = {}
    for p, n in (("gp", 2), ("gp3", 3), ("gd_left", 3), ("gd_right", 3)):
        val[p] = np.array([frames[t][p][1] if status[p][i] == 0 else [np.nan] * n
                           for i, t in enumerate(ts)], dtype=float)
    return ts, status, val


def angles(gd):
    """Blickrichtung -> horizontaler / vertikaler Winkel in Grad (Kopf-Koordinaten der Brille)."""
    return (np.degrees(np.arctan2(gd[:, 0], gd[:, 2])),
            np.degrees(np.arctan2(gd[:, 1], gd[:, 2])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sd", required=True)
    ap.add_argument("--xdf", required=True)
    ap.add_argument("--markers", default="LabMarkers")
    ap.add_argument("--out", default="gaze_range")
    args = ap.parse_args()

    sd = load_sd(args.sd)
    sync = Sync.from_files(sd, args.xdf)
    ts, status, val = load_frames(args.sd)
    t = ts / 1e6

    # Blickwinkel: Mittel beider Augen, sonst das gueltige Auge
    gd = np.where(np.isnan(val["gd_left"]), val["gd_right"],
                  np.where(np.isnan(val["gd_right"]), val["gd_left"], (val["gd_left"] + val["gd_right"]) / 2))
    az, el = angles(gd)
    gyro = sd["gyro"]
    gy_t, gy_mag = gyro[:, 0] / 1e6, np.linalg.norm(gyro[:, 1:4], axis=1)

    ms = sync.streams[args.markers]
    marks = [(v[0], float(sync.lsl_to_ts(tt))) for v, tt in zip(ms["time_series"], ms["time_stamps"])]
    marks = [m for m in marks if t[0] <= m[1] <= t[-1]]       # nur Marker waehrend der SD-Aufnahme
    bounds = marks + [("(Ende)", t[-1])]

    rows = []
    print(f"\n{'Abschnitt':<22}{'Dauer':>6} | {'gp':>5}{'gp3':>6}{'Auge L':>8}{'Auge R':>8} |"
          f"{'horiz. 2/98%':>16}{'vert. 2/98%':>16} | {'gp x min/max':>14}{'gp y min/max':>14} | Kopf")
    for (name, t0), (_, t1) in zip(bounds[:-1], bounds[1:]):
        m = (t >= t0) & (t < t1)
        if m.sum() < 5:
            continue
        ok = {p: np.mean(status[p][m] == 0) * 100 for p in PARTS}
        eye_l = np.mean((status["gd_left"][m] == 0) & (status["pd_left"][m] == 0)) * 100
        eye_r = np.mean((status["gd_right"][m] == 0) & (status["pd_right"][m] == 0)) * 100
        gpv = val["gp"][m]
        g = (gy_t >= t0) & (gy_t < t1)
        head = np.nanpercentile(gy_mag[g], 90) if g.any() else np.nan
        codes = collections.Counter()
        for p in PARTS:
            codes.update(f"{p}:{c}" for c in status[p][m] if c != 0)
        r = dict(segment=name, t_start_video=float(sync.ts_to_video(t0)), dauer_s=t1 - t0,
                 gp_ok=ok["gp"], gp3_ok=ok["gp3"], auge_l_ok=eye_l, auge_r_ok=eye_r,
                 horiz_min=np.nanpercentile(az[m], 2) if np.isfinite(az[m]).any() else np.nan,
                 horiz_max=np.nanpercentile(az[m], 98) if np.isfinite(az[m]).any() else np.nan,
                 vert_min=np.nanpercentile(el[m], 2) if np.isfinite(el[m]).any() else np.nan,
                 vert_max=np.nanpercentile(el[m], 98) if np.isfinite(el[m]).any() else np.nan,
                 gp_x_min=np.nanmin(gpv[:, 0]) if np.isfinite(gpv).any() else np.nan,
                 gp_x_max=np.nanmax(gpv[:, 0]) if np.isfinite(gpv).any() else np.nan,
                 gp_y_min=np.nanmin(gpv[:, 1]) if np.isfinite(gpv).any() else np.nan,
                 gp_y_max=np.nanmax(gpv[:, 1]) if np.isfinite(gpv).any() else np.nan,
                 kopf_p90_deg_s=head,
                 statuscodes=" ".join(f"{k}x{v}" for k, v in codes.most_common(6)))
        rows.append(r)
        print(f"{name[:21]:<22}{r['dauer_s']:5.1f}s | {r['gp_ok']:4.0f}%{r['gp3_ok']:5.0f}%{eye_l:7.0f}%{eye_r:7.0f}% |"
              f"{r['horiz_min']:7.1f}/{r['horiz_max']:5.1f}° {r['vert_min']:7.1f}/{r['vert_max']:5.1f}° |"
              f"{r['gp_x_min']:6.2f}/{r['gp_x_max']:5.2f}  {r['gp_y_min']:6.2f}/{r['gp_y_max']:5.2f}  | {head:4.0f}°/s")

    print("\nLesehilfe:")
    print("  Auge L/R  = Anteil Frames, in denen Blickrichtung UND Pupille dieses Auges gueltig sind")
    print("  gp        = Anteil Frames mit Blickpunkt im Video (das, was der Controller zeichnet)")
    print("  Auge hoch, gp niedrig  -> Augen werden gemessen, nur der Blickpunkt im Video fehlt")
    print("  Auge niedrig           -> die Brille misst das Auge selbst nicht mehr")
    print("  Kopf = 90. Perzentil Drehrate; ueber ~20 °/s hat sich der Kopf mitbewegt")
    print("  Winkel: 2. und 98. Perzentil (einzelne Ausreisser ignoriert)")
    print("  Winkel: Vorzeichen in den Abschnitten 'rechts'/'oben' ablesen (Koordinaten der Brille)")

    with open(f"{args.out}_segments.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\ngeschrieben: {args.out}_segments.csv")
    plot(args.out, t, az, el, val, status, marks, sync)


def plot(out, t, az, el, val, status, marks, sync):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    B, O, INK, MUTED, GRID = "#257de0", "#f47230", "#1f1f1f", "#6b6b6b", "#e6e6e6"
    tv = sync.ts_to_video(t)
    fig, ax = plt.subplots(3, 1, figsize=(13, 9.5), sharex=True, gridspec_kw={"height_ratios": [1.2, 1, 0.8]})
    ax[0].plot(tv, az, color=B, lw=1.2, label="horizontal")
    ax[0].plot(tv, el, color=O, lw=1.2, label="vertikal")
    ax[0].set_ylabel("Blickwinkel aus gd (°)")
    ax[0].set_title("1  Blickrichtung der Augen (unabhängig vom Video)", loc="left", color=INK, pad=34)
    ax[1].axhspan(0, 1, color=GRID, alpha=.6, lw=0)
    ax[1].plot(tv, val["gp"][:, 0], color=B, lw=1.2, label="gp x")
    ax[1].plot(tv, val["gp"][:, 1], color=O, lw=1.2, label="gp y")
    ax[1].set_ylabel("gp (0–1 = Videobild)")
    ax[1].set_title("2  Blickpunkt im Szenenvideo (grau = Bildbereich)", loc="left", color=INK)
    rows = [("gp", "gp"), ("gp3", "gp3"), ("Auge L", "gd_left"), ("Auge R", "gd_right")]
    for i, (lab, p) in enumerate(rows):
        bad = status[p] != 0
        ax[2].scatter(tv[bad], np.full(bad.sum(), i), s=6, color=INK, marker="|")
    ax[2].set_yticks(range(len(rows)), [r[0] for r in rows])
    ax[2].set_ylim(-0.7, len(rows) - 0.3)
    ax[2].set_title("3  Ungültige Frames (Strich = Status ≠ 0)", loc="left", color=INK)
    ax[2].set_xlabel("Video-Zeit (s)")
    for a in ax:
        a.grid(axis="y", color=GRID, lw=.8)
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        for name, tm in marks:
            a.axvline(float(sync.ts_to_video(tm)), color=MUTED, lw=.8, ls="--")
    for name, tm in marks:
        ax[0].text(float(sync.ts_to_video(tm)), 1.01, name, rotation=45, fontsize=8, color=MUTED,
                   transform=ax[0].get_xaxis_transform(), ha="left", va="bottom")
    ax[0].legend(frameon=False, loc="lower right", fontsize=9)
    ax[1].legend(frameon=False, loc="lower right", fontsize=9)
    fig.tight_layout()
    fig.savefig(f"{out}.png", dpi=120)
    print(f"geschrieben: {out}.png")


if __name__ == "__main__":
    main()
