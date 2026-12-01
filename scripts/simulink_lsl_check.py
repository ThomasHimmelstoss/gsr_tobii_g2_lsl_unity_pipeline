"""
simulink_lsl_check.py
=====================
Sucht die LSL-Streams aus dem Simulink-Modell (GSR + Tobii), nimmt sie eine
Weile auf und prueft, was WIRKLICH ankommt:

  - effektive Samplerate (Samples pro Sekunde laut LSL-Zeitstempeln)
  - Abstaende zwischen Zeitstempeln (Jitter, groesste Luecke)
  - Anteil "doppelter" Samples (Zeile identisch mit der vorherigen = sample-and-hold)
  - Update-Rate je Kanal: wie oft sich ein Wert pro Sekunde wirklich AENDERT
    -> das ist die echte Datenrate dahinter, egal wie oft Simulink sendet
  - optional: Verzoegerungstest (Enter druecken + sofort Kopf schuetteln)

Aufruf:
  python simulink_lsl_check.py                 # 60 s aufnehmen
  python simulink_lsl_check.py --sec 120       # 120 s
Waehrend der Aufnahme: Enter druecken und SOFORT kraeftig den Kopf schuetteln
-> das Skript misst die Zeit bis zum Ausschlag im Gyro (inkl. eurer Reaktionszeit,
   also v. a. zum VERGLEICHEN: Anfang vs. nach 10 Minuten).

Voraussetzung: pip install pylsl numpy
"""

import argparse
import threading
import time

import numpy as np
from pylsl import StreamInlet, local_clock, resolve_streams

# Kanalbelegung des Tobii-Streams (25 Kanaele, Reihenfolge = Ausgaenge des g.tec-Blocks)
TOBII_CH = (["pc_r_x", "pc_r_y", "pc_r_z", "pc_l_x", "pc_l_y", "pc_l_z",
             "pd_r", "pd_l",
             "gd_r_x", "gd_r_y", "gd_r_z", "gd_l_x", "gd_l_y", "gd_l_z",
             "gp_x", "gp_y", "gp3_x", "gp3_y", "gp3_z",
             "gy_x", "gy_y", "gy_z", "ac_x", "ac_y", "ac_z"])
# Gruppen fuer die Zusammenfassung: Name -> Kanalindizes
TOBII_GROUPS = {
    "Pupillenmitte": range(0, 6), "Pupillendurchm.": range(6, 8),
    "Blickrichtung": range(8, 14), "Blickpunkt 2D": range(14, 16),
    "Blickpunkt 3D": range(16, 19), "Gyroskop": range(19, 22),
    "Beschleunigung": range(22, 25),
}


def pick_streams():
    """Alle LSL-Streams im Netz auflisten und die Simulink-Streams auswaehlen."""
    print("Suche LSL-Streams (3 s) ...")
    infos = resolve_streams(wait_time=3.0)
    if not infos:
        raise SystemExit("Keine LSL-Streams gefunden - laeuft das Simulink-Modell?")
    print(f"\n{'Nr':>3}  {'Name':<45}{'Typ':<12}{'Kanaele':>8}{'Rate':>8}  Host")
    for i, s in enumerate(infos):
        print(f"{i:>3}  {s.name():<45}{s.type():<12}{s.channel_count():>8}"
              f"{s.nominal_srate():>8.0f}  {s.hostname()}")
    # Vorschlag: die beiden Streams aus dem Simulink-Modell (Namen wie in den LSL-Send-Bloecken);
    # falls die Namen nicht passen: Streams mit 1 Kanal (GSR) und 25 Kanaelen (Tobii)
    wanted = ("1ch_Nautilus_GSR_data_stream", "TobiiPro2_data_stream")
    guess = [i for i, s in enumerate(infos) if s.name() in wanted] or \
            [i for i, s in enumerate(infos) if s.channel_count() in (1, 25)]
    raw = input(f"\nWelche Streams aufnehmen? Nummern mit Leerzeichen "
                f"[Enter = {' '.join(map(str, guess))}]: ").strip()
    idx = [int(x) for x in raw.split()] if raw else guess
    return [infos[i] for i in idx]


def record(inlet, store, stop):
    """Laeuft in eigenem Thread: holt Daten in Bloecken ab, bis stop gesetzt ist."""
    while not stop.is_set():
        data, ts = inlet.pull_chunk(timeout=0.2)
        if ts:
            store["x"].extend(data)
            store["t"].extend(ts)


def wait_for_enter(markers, stop):
    """Jeder Enter-Druck = Markerzeitpunkt (LSL-Uhr) fuer den Verzoegerungstest."""
    while not stop.is_set():
        input()
        markers.append(local_clock())
        print(f"  Marker {len(markers)} gesetzt - jetzt Kopf schuetteln!")


def analyse(name, t, x):
    """Kennzahlen eines Streams ausgeben."""
    n, ch = x.shape
    dur = t[-1] - t[0]
    dt = np.diff(t) * 1000                                   # Abstaende in ms
    dup = np.mean(np.all(x[1:] == x[:-1], axis=1)) * 100     # % identische Folgezeilen
    upd = (np.diff(x, axis=0) != 0).sum(axis=0) / dur       # Wertwechsel pro s je Kanal
    print(f"\n=== {name}  ({ch} Kanaele, {n} Samples, {dur:.1f} s) ===")
    print(f"  effektive Rate:     {(n - 1) / dur:8.2f} Hz")
    print(f"  Abstand Median:     {np.median(dt):8.2f} ms   95%: {np.percentile(dt, 95):.2f} ms"
          f"   max: {dt.max():.2f} ms")
    print(f"  doppelte Samples:   {dup:8.1f} %   (identisch mit vorheriger Zeile)")
    print(f"  NaN-Anteil:         {np.mean(np.isnan(x)) * 100:8.1f} %")
    if ch == 25:
        print("  Update-Rate je Gruppe (echte neue Werte pro Sekunde):")
        for g, idx in TOBII_GROUPS.items():
            print(f"    {g:<17}{np.mean(upd[list(idx)]):8.1f} Hz")
    else:
        print(f"  Update-Rate:        {np.mean(upd):8.1f} Hz (Mittel ueber Kanaele)")


def lag_test(t, x, markers):
    """Zeit vom Enter-Druck bis zum ersten deutlichen Gyro-Ausschlag."""
    gyro = np.linalg.norm(x[:, 19:22], axis=1)              # Betrag der Drehrate (deg/s)
    print("\n=== Verzoegerungstest (Enter -> Gyro-Ausschlag) ===")
    for k, m in enumerate(markers, 1):
        before = gyro[(t > m - 1.0) & (t <= m)]               # 1 s Ruhe vor dem Marker
        thr = (np.median(before) if before.size else 0) + 60  # Schwelle: Ruhe + 60 deg/s
        after = np.where((t > m) & (gyro > thr))[0]
        if after.size:
            print(f"  Marker {k}: {(t[after[0]] - m) * 1000:7.0f} ms")
        else:
            print(f"  Marker {k}: kein Ausschlag gefunden (staerker schuetteln?)")
    print("  (enthaelt eure Reaktionszeit, ca. 200-400 ms -> Werte untereinander vergleichen)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", type=float, default=60, help="Aufnahmedauer in Sekunden")
    args = ap.parse_args()

    infos = pick_streams()
    inlets = [StreamInlet(s, max_buflen=60) for s in infos]
    stores = [{"x": [], "t": []} for _ in infos]
    markers, stop = [], threading.Event()

    for inl, st in zip(inlets, stores):
        threading.Thread(target=record, args=(inl, st, stop), daemon=True).start()
    threading.Thread(target=wait_for_enter, args=(markers, stop), daemon=True).start()

    print(f"\nNehme {args.sec:.0f} s auf. Fuer den Verzoegerungstest: Enter + Kopf schuetteln.")
    time.sleep(args.sec)
    stop.set()
    time.sleep(0.5)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    for s, inl, st in zip(infos, inlets, stores):
        if len(st["t"]) < 3:
            print(f"\n{s.name()}: keine Daten empfangen.")
            continue
        # Zeitkorrektur: rechnet Stream-Zeit auf die lokale LSL-Uhr um (lokal ~0)
        t = np.asarray(st["t"]) + inl.time_correction()
        x = np.asarray(st["x"], dtype=float)
        analyse(s.name(), t, x)
        if x.shape[1] == 25 and markers:
            lag_test(t, x, markers)
        np.savez(f"lsl_check_{stamp}_{x.shape[1]}ch.npz", t=t, x=x,
                 markers=np.asarray(markers))   # Rohdaten fuer spaetere Analysen
    print(f"\nRohdaten gespeichert als lsl_check_{stamp}_*.npz")


if __name__ == "__main__":
    main()
