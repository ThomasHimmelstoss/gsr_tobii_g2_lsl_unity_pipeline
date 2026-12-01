"""
tobii_g2_rate_check.py
======================
Misst die ECHTE Samplingrate der Tobii Pro Glasses 2 - direkt aus dem
Live-Datenstrom der Recording Unit, nicht aus der Doku.

Idee (wie damals bei der Neon):
  1. Wir melden uns per UDP beim Live-Datenstrom der Recording Unit an.
  2. Jedes Datenpaket hat einen Zeitstempel "ts" von der Uhr der Brille (Mikrosekunden).
  3. Pro Datentyp (Blickpunkt, Pupille, Gyro, ...) zaehlen wir die Pakete
     und schauen uns die Abstaende zwischen den ts-Werten an.
  -> Daraus ergibt sich die tatsaechliche Rate, plus Luecken und Doppelte.

Voraussetzungen:
  - Laptop ist im WLAN der Recording Unit (Brille erreichbar unter 192.168.71.50)
  - Simulink-Modell und Tobii Controller sind GESCHLOSSEN (damit nur wir lauschen)
  - Brille auf dem Kopf (sonst liefert sie zwar Pakete, aber mit Fehlerstatus)

Aufruf:
  python tobii_g2_rate_check.py            # 30 s messen
  python tobii_g2_rate_check.py --sec 60   # 60 s messen

Hinweis: Das Protokoll (UDP-Port 49152, Keep-Alive-Nachricht) stammt aus der
Glasses-2-API, wie sie auch das Open-Source-Paket TobiiGlassesPyController nutzt.
Falls nach 5 s keine Pakete ankommen, bricht das Skript mit einem Hinweis ab.
"""

import argparse
import json
import socket
import statistics
import threading
import time
import urllib.request
import uuid
from collections import defaultdict

IP = "192.168.71.50"   # feste Adresse der Recording Unit im eigenen WLAN
PORT = 49152           # UDP-Port fuer Live-Daten der Glasses 2

# Datentypen im Live-Strom. Jedes Paket enthaelt genau einen davon als Schluessel.
# pc/pd/gd gibt es je Auge -> wir haengen "_left"/"_right" an.
DATA_KEYS = ["gp", "gp3", "pc", "pd", "gd", "gy", "ac", "pts", "vts", "sig", "ets"]
NAMES = {
    "gp": "Blickpunkt 2D", "gp3": "Blickpunkt 3D", "pc": "Pupillenmitte",
    "pd": "Pupillendurchmesser", "gd": "Blickrichtung", "gy": "Gyroskop",
    "ac": "Beschleunigung", "pts": "Video-Zeitbezug", "vts": "Video-Zeitbezug 2",
    "sig": "Sync-Port", "ets": "Event",
}


def get_json(path):
    """HTTP-GET auf die REST-API der Brille, Antwort als dict (oder None)."""
    try:
        with urllib.request.urlopen(f"http://{IP}{path}", timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        print(f"  (konnte {path} nicht lesen: {e})")
        return None


def keep_alive(sock, stop_event):
    """Schickt jede Sekunde eine Keep-Alive-Nachricht.
    Ohne die hoert die Brille nach kurzer Zeit auf, uns Daten zu senden."""
    msg = json.dumps({"type": "live.data.unicast",
                      "key": str(uuid.uuid4()), "op": "start"}).encode()
    while not stop_event.is_set():
        sock.sendto(msg, (IP, PORT))
        stop_event.wait(1.0)


def packet_type(d):
    """Welcher Datentyp steckt in diesem Paket? z. B. 'gp' oder 'pd_left'."""
    for k in DATA_KEYS:
        if k in d:
            return f"{k}_{d['eye']}" if "eye" in d else k
    return "unbekannt"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", type=float, default=30, help="Messdauer in Sekunden")
    args = ap.parse_args()

    # --- 1) Was ist laut Brille eingestellt? -------------------------------
    print("Konfiguration der Brille:")
    conf = get_json("/api/system/conf")
    if conf:
        # sys_et_freq = eingestellte Eyetracking-Frequenz (50 oder 100 Hz)
        print(f"  eingestellte Eyetracking-Frequenz: {conf.get('sys_et_freq', 'nicht gefunden')}")

    # --- 2) Live-Strom abonnieren ------------------------------------------
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(5.0)
    stop = threading.Event()
    threading.Thread(target=keep_alive, args=(sock, stop), daemon=True).start()

    ts = defaultdict(list)        # Datentyp -> Liste der Brillen-Zeitstempel (us)
    bad = defaultdict(int)        # Datentyp -> Anzahl Pakete mit Fehlerstatus s != 0
    print(f"\nMesse {args.sec:.0f} s ...")
    t_end = time.perf_counter() + args.sec
    try:
        while time.perf_counter() < t_end:
            try:
                raw, _ = sock.recvfrom(4096)
            except socket.timeout:
                print("Keine Daten seit 5 s - WLAN verbunden? Simulink/Controller geschlossen?")
                return
            # Meist ein JSON pro Paket; zur Sicherheit zeilenweise zerlegen
            for line in raw.decode(errors="ignore").splitlines():
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "ts" not in d:
                    continue
                typ = packet_type(d)
                ts[typ].append(d["ts"])
                if d.get("s", 0) != 0:   # s = Status; 0 heisst gueltig
                    bad[typ] += 1
    finally:
        stop.set()
        sock.close()

    # --- 3) Auswertung pro Datentyp -----------------------------------------
    # Rate = (Anzahl - 1) / (letzter ts - erster ts)   -> echte Rate laut Brillen-Uhr
    # Median-Abstand: typischer Abstand zweier Samples (robust gegen Ausreisser)
    # Luecken: Abstand > 1,5 x Median  -> mindestens ein Sample fehlt
    # Doppelte: gleicher ts zweimal    -> dasselbe Sample mehrfach empfangen
    print(f"\n{'Datentyp':<22}{'Name':<22}{'Anzahl':>7}{'Rate Hz':>9}"
          f"{'Median ms':>11}{'Luecken':>9}{'Doppelt':>9}{'ungueltig':>11}")
    for typ in sorted(ts):
        t = sorted(ts[typ])
        if len(t) < 3:
            continue
        dt = [(b - a) / 1000 for a, b in zip(t, t[1:])]       # Abstaende in ms
        dur_s = (t[-1] - t[0]) / 1e6
        rate = (len(t) - 1) / dur_s if dur_s > 0 else float("nan")
        med = statistics.median([x for x in dt if x > 0] or [0])
        gaps = sum(1 for x in dt if med and x > 1.5 * med)
        dups = sum(1 for x in dt if x == 0)
        name = NAMES.get(typ.split("_")[0], "")
        print(f"{typ:<22}{name:<22}{len(t):>7}{rate:>9.2f}{med:>11.2f}"
              f"{gaps:>9}{dups:>9}{bad[typ]:>11}")

    print("\nLesehilfe: Rate ~50 oder ~100 Hz = Eyetracking-Takt. Gyro/Beschleunigung "
          "koennen einen eigenen Takt haben.\nViele 'ungueltig' bei Blick/Pupille = "
          "Brille nicht auf oder Augen nicht erkannt.")


if __name__ == "__main__":
    main()
