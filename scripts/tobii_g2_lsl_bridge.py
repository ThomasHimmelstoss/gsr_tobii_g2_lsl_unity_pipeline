"""
tobii_g2_lsl_bridge.py
======================
Bridge: Tobii Pro Glasses 2 (Live-Datenstrom) -> Lab Streaming Layer (LSL)

Arbeitsteilung im Labor:
  - Tobii Controller:  kalibrieren + SD-Aufnahme starten/stoppen (Video fuer Pro Lab)
  - diese Bridge:      liest parallel live mit und schickt alles an den LabRecorder

Erzeugte LSL-Streams
  TobiiG2_Gaze    50 Hz, 20 Kanaele  (1 Sample = 1 Eyetracking-Frame)
  TobiiG2_Gyro    ~92 Hz, 4 Kanaele  (ts_glasses + x/y/z in deg/s)
  TobiiG2_Accel   ~104 Hz, 4 Kanaele (ts_glasses + x/y/z in m/s^2)
  TobiiG2_Events  unregelmaessig, Text (Video-Zeitbezug pts/vts, Sync-Port sig, Infos)
  TobiiG2_Clock   1 Hz, 3 Kanaele (Diagnose: schnellstes Paket je Sekunde; LSL-Zeitstempel
                  = Ankunft; ts_glasses, d_min = Ankunft - Brillen-Zeit, offset_used)
                  -> tobii_g2_sync.py passt damit offline die Uhren-Beziehung neu an

Kanal 0 jedes numerischen Streams = Zeitstempel der BRILLEN-Uhr in Sekunden.
Dieselbe Uhr steht in den Rohdaten auf der SD-Karte -> damit laesst sich das Video
spaeter exakt auf die LSL-Zeit umrechnen (Videobild -> Brillen-Zeit -> LSL-Zeit).

LSL-Zeitstempel: nicht "Ankunftszeit", sondern Brillen-Zeit + geschaetzter Uhren-Versatz.
  Versatz = Minimum von (Ankunftszeit - Brillen-Zeit) ueber die letzten 60 s,
  geglaettet (max. 1 ms Aenderung pro Sekunde).
  Idee: Das schnellste Paket hatte die kleinste WLAN-Verzoegerung; Pakete, die laenger
  unterwegs waren, verfaelschen den Zeitstempel so nicht (kein WLAN-Jitter im Stream).
  Weil das Minimum laufend neu bestimmt wird, wird auch die Uhren-Drift mitgefuehrt.

Optional: --forward-markers  leitet jeden Eintrag der genannten Marker-Streams (ohne Namen:
LabMarkers) als Event an die Brille
weiter (landet dann in der SD-Aufnahme = zweiter Sync-Weg, wie bei der Neon-Bridge).
Die Bridge wartet auf den Stream 'LabMarkers' - Startreihenfolge egal.

Aufruf:  python tobii_g2_lsl_bridge.py [--forward-markers [STREAM ...]]
         z. B.   python tobii_g2_lsl_bridge.py --forward-markers LabMarkers UnityMarkers
Beenden: Strg+C
Voraussetzung: pip install pylsl ; Laptop im WLAN der Recording Unit
"""

import argparse
import heapq
import json
import socket
import threading
import time
import urllib.request
import uuid
from collections import deque

from pylsl import StreamInfo, StreamInlet, StreamOutlet, local_clock, resolve_byprop

IP, PORT = "192.168.71.50", 49152

# Aufbau eines Gaze-Samples: Name -> (Startindex, Anzahl Werte)
GAZE_LAYOUT = {
    "gp": (1, 2), "gp3": (3, 3),
    "pc_left": (6, 3), "pc_right": (9, 3),
    "pd_left": (12, 1), "pd_right": (13, 1),
    "gd_left": (14, 3), "gd_right": (17, 3),
}
GAZE_LABELS = (["ts_glasses", "gp_x", "gp_y", "gp3_x", "gp3_y", "gp3_z",
                "pc_l_x", "pc_l_y", "pc_l_z", "pc_r_x", "pc_r_y", "pc_r_z",
                "pd_l", "pd_r",
                "gd_l_x", "gd_l_y", "gd_l_z", "gd_r_x", "gd_r_y", "gd_r_z"])
NAN = float("nan")


# ---------------------------------------------------------------------------
# LSL-Streams anlegen
# ---------------------------------------------------------------------------
def make_outlet(name, stype, labels, rate, fmt="double64"):
    """Legt einen LSL-Stream an und schreibt die Kanalnamen in die Beschreibung."""
    info = StreamInfo(name, stype, len(labels), rate, fmt, f"{name}_{IP}")
    chans = info.desc().append_child("channels")
    for lab in labels:
        chans.append_child("channel").append_child_value("label", lab)
    info.desc().append_child_value("source", "Tobii Pro Glasses 2 via tobii_g2_lsl_bridge.py")
    return StreamOutlet(info)


# ---------------------------------------------------------------------------
# Uhren-Versatz Brille -> LSL (laufendes Minimum, in 1-s-Eimern fuer Tempo)
# ---------------------------------------------------------------------------
class OffsetEstimator:
    """Versatz Brillen-Uhr -> LSL-Uhr.
    1) Rohwert: Minimum von (Ankunft - Brillen-Zeit) ueber die letzten 60 s
       (je laenger das Fenster, desto sicherer ist ein "schnelles" Paket dabei).
    2) Geglaettet: der ausgegebene Versatz darf sich hoechstens um 1 ms pro Sekunde
       aendern. Echte Uhren-Drift (~0,01 ms/s) folgt er muehelos, kurzzeitige
       Spruenge des Rohwerts (WLAN) gelangen so nicht in die Zeitstempel."""

    def __init__(self, window_s=60, max_slew_s_per_s=0.001, on_bucket=None):
        self.buckets = deque(maxlen=window_s)   # Minimum je vergangener Sekunde
        self.cur_sec, self.cur_min = None, None
        self.cur_pkt = None                     # (Ankunft, Brillen-Zeit) des schnellsten Pakets
        self.smooth = None                      # geglaetteter Versatz (s)
        self.slew = max_slew_s_per_s
        self.on_bucket = on_bucket              # Rueckruf je abgeschlossener Sekunde (Diagnose)

    def update(self, arrival, ts_glasses):
        d = arrival - ts_glasses                # Versatz + WLAN-Verzoegerung
        sec = int(arrival)
        if sec != self.cur_sec:                 # neue Sekunde -> alten Eimer ablegen
            if self.cur_min is not None:
                self.buckets.append(self.cur_min)
                raw = min(self.buckets)
                if self.smooth is None or len(self.buckets) < 10:
                    self.smooth = raw               # Einlaufphase (erste 10 s): direkt uebernehmen
                else:                           # hoechstens 1 ms pro Sekunde nachziehen
                    step = max(-self.slew, min(self.slew, raw - self.smooth))
                    self.smooth += step
                if self.on_bucket:
                    self.on_bucket(*self.cur_pkt, self.cur_min, self.smooth)
            self.cur_sec, self.cur_min, self.cur_pkt = sec, d, (arrival, ts_glasses)
        elif d < self.cur_min:
            self.cur_min, self.cur_pkt = d, (arrival, ts_glasses)

    def offset(self):
        if self.smooth is None:                 # erste Sekunde: noch kein Eimer fertig
            return self.cur_min
        return self.smooth


# ---------------------------------------------------------------------------
# Kurz zurueckhalten und zeitlich sortiert ausgeben
# ---------------------------------------------------------------------------
class ReorderBuffer:
    """WLAN kann Pakete vertauschen. Jedes Sample wird hier ca. 60 ms gehalten und dann
    in der Reihenfolge der Brillen-Zeit an LSL gegeben -> Zeitstempel immer aufsteigend.
    Pakete, die noch spaeter kommen, werden verworfen und als 'zu spaet' gezaehlt."""

    def __init__(self, outlet, to_lsl, hold_us=60_000):
        self.outlet, self.to_lsl, self.hold = outlet, to_lsl, hold_us
        self.heap, self.seq = [], 0
        self.newest, self.last_out = 0, -1
        self.last_lsl = float("-inf")          # zuletzt vergebener LSL-Zeitstempel
        self.n_out, self.n_late = 0, 0

    def add(self, ts, sample):
        if ts <= self.last_out:                 # Nachzuegler: Platz schon vergeben
            self.n_late += 1
            return
        heapq.heappush(self.heap, (ts, self.seq, sample))
        self.seq += 1
        self.newest = max(self.newest, ts)
        self.flush(self.newest - self.hold)

    def flush(self, older_than_us):
        while self.heap and self.heap[0][0] < older_than_us:
            ts, _, sample = heapq.heappop(self.heap)
            t_lsl = max(self.to_lsl(ts), self.last_lsl + 1e-6)   # nie rueckwaerts
            self.outlet.push_sample(sample, timestamp=t_lsl)
            self.last_lsl = t_lsl
            self.last_out = ts
            self.n_out += 1


# ---------------------------------------------------------------------------
# Live-Strom abonnieren
# ---------------------------------------------------------------------------
def keep_alive(sock, stop):
    """Ohne Keep-Alive (jede Sekunde) hoert die Brille auf zu senden."""
    msg = json.dumps({"type": "live.data.unicast", "key": str(uuid.uuid4()),
                      "op": "start"}).encode()
    while not stop.is_set():
        try:
            sock.sendto(msg, (IP, PORT))
        except OSError as e:
            print(f"Keep-Alive fehlgeschlagen ({e}) - WLAN verbunden?")
        stop.wait(1.0)


FMT = {1: "float32", 2: "double64", 3: "string", 4: "int32", 5: "int16", 6: "int8", 7: "int64"}


def forward_markers(stop, clock, name="LabMarkers"):
    """Optional: Marker-Stream -> Event in der Brille (POST /api/events).
    Sucht so lange nach dem Stream `name`, bis er da ist - die Startreihenfolge
    (Bridge, lab_markers.py, Unity) ist also egal. Funktioniert auch fuer Streams
    von anderen Rechnern im Netz (z. B. Unity-PC): time_correction() rechnet deren
    Uhr auf die Laptop-Uhr um."""
    print(f"Marker-Weiterleitung: warte auf Stream '{name}' ...")
    found = []
    while not found and not stop.is_set():
        found = resolve_byprop("name", name, timeout=5)
    if stop.is_set():
        return
    info = found[0]
    # Nur echte Marker-Streams (Text) weiterleiten. Ein Zahlen-Stream (z. B. 50 Hz
    # Simulationsdaten) wuerde sonst jedes Sample als Event an die Brille schicken.
    if info.channel_format() != 3:   # 3 = cf_string
        rate = "unregelmaessig" if info.nominal_srate() == 0 else f"{info.nominal_srate():g} Hz"
        print(f"WARNUNG: '{name}' ist kein Marker-Stream ({info.channel_count()} Kanal/Kanaele, "
              f"Format {FMT.get(info.channel_format(), info.channel_format())}, {rate}) - "
              f"wird NICHT an die Brille weitergeleitet. Ins XDF kommt er ueber den LabRecorder.")
        return
    inlet = StreamInlet(info)
    # Uhrenabgleich zum Sender einmal vorab anstossen: der erste Aufruf von
    # time_correction() dauert einige 100 ms - sonst verzoegert er den ersten Marker
    # (frueher ~0,7 s beim ersten LabMarker; ets war trotzdem korrekt).
    try:
        inlet.time_correction(timeout=5)
    except Exception:
        pass
    print(f"Marker-Weiterleitung: '{name}' gefunden (Rechner {info.hostname()}, "
          f"{info.channel_count()} Kanal/Kanaele, Format {FMT.get(info.channel_format(), info.channel_format())}).")
    # Ohne Proxy-Suche (Windows sucht sonst beim ersten Aufruf nach einem Proxy -> ~0,7 s)
    # und mit einer Aufwaerm-Anfrage, damit schon der erste Marker schnell ankommt.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(f"http://{IP}/api/system/status", timeout=2).read()
    except Exception as e:
        print(f"Marker-Weiterleitung: Brille gerade nicht erreichbar ({e}) - versuche es bei jedem Marker.")
    print(f"Marker-Weiterleitung aktiv ({name} -> Brille).")
    while not stop.is_set():
        sample, t_marker = inlet.pull_sample(timeout=0.5)
        if sample is None:
            continue
        text = " | ".join(str(v) for v in sample)        # mehrkanalige Marker zusammenfassen
        event = {"type": name, "tag": text}
        off = clock.offset()
        if off is not None:
            # ets = Markerzeit in Brillen-Zeit (us). Die Brille stempelt zusaetzlich 'ts'
            # beim Eintreffen; ts - ets = Laufzeit der Nachricht.
            t_lsl = t_marker + inlet.time_correction(timeout=1)
            event["ets"] = int(round((t_lsl - off) * 1e6))
        body = json.dumps(event).encode()
        req = urllib.request.Request(f"http://{IP}/api/events", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            opener.open(req, timeout=2).read()
            print(f"   Marker an Brille [{name}]: '{text}'")
        except Exception as e:
            print(f"Marker [{name}] '{text}' nicht an Brille gesendet: {e}")


# ---------------------------------------------------------------------------
# Hauptschleife
# ---------------------------------------------------------------------------
def main():
    global IP                              # --ip ueberschreibt die Standardadresse
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default=IP, help="Adresse der Recording Unit (Standard 192.168.71.50)")
    ap.add_argument("--forward-markers", nargs="*", default=None, metavar="STREAM",
                    help="Marker-Streams als Events in die SD-Aufnahme der Brille schreiben. "
                         "Ohne Namen: LabMarkers. Beispiel: --forward-markers LabMarkers UnityMarkers")
    args = ap.parse_args()
    IP = args.ip

    gaze_out = make_outlet("TobiiG2_Gaze", "Gaze", GAZE_LABELS, 50)
    gyro_out = make_outlet("TobiiG2_Gyro", "IMU", ["ts_glasses", "gy_x", "gy_y", "gy_z"], 0)
    acc_out = make_outlet("TobiiG2_Accel", "IMU", ["ts_glasses", "ac_x", "ac_y", "ac_z"], 0)
    ev_out = make_outlet("TobiiG2_Events", "Markers", ["event"], 0, fmt="string")
    # Diagnose: je Sekunde das schnellste Paket (Zeitstempel = seine Ankunft in LSL-Zeit).
    # Damit laesst sich offline die Uhren-Beziehung ueber die ganze Session neu anpassen.
    clk_out = make_outlet("TobiiG2_Clock", "ClockOffset",
                          ["ts_glasses", "d_min", "offset_used"], 1)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(1.0)
    stop = threading.Event()
    threading.Thread(target=keep_alive, args=(sock, stop), daemon=True).start()

    def push_clock(arrival, ts_glasses, d_min, offset_used):
        clk_out.push_sample([ts_glasses, d_min, offset_used], timestamp=arrival)

    clock = OffsetEstimator(on_bucket=push_clock)
    if args.forward_markers is not None:
        for name in (args.forward_markers or ["LabMarkers"]):
            threading.Thread(target=forward_markers, args=(stop, clock, name), daemon=True).start()

    def lsl_time(ts_us):
        """Brillen-Zeit (us) -> LSL-Zeit (s)."""
        return ts_us / 1e6 + clock.offset()

    gaze = ReorderBuffer(gaze_out, lsl_time)
    gyro = ReorderBuffer(gyro_out, lsl_time)
    acc = ReorderBuffer(acc_out, lsl_time)
    events = ReorderBuffer(ev_out, lsl_time)
    bufs = {"gaze": gaze, "gyro": gyro, "acc": acc, "events": events}
    frames = {}                 # Brillen-ts (us) -> halbfertiges Gaze-Sample
    newest_eye_ts = 0           # juengster gesehener Eyetracking-Zeitstempel (us)
    last_report, last_data = time.time(), time.time()
    reported = dict.fromkeys(bufs, 0)
    ev_out.push_sample([json.dumps({"bridge": "start"})])
    print("Bridge laeuft. Streams: TobiiG2_Gaze / _Gyro / _Accel / _Events / _Clock. Strg+C beendet.")

    def finish_frames(older_than_us):
        """Gaze-Frames, zu denen keine Teile mehr kommen, an den Gaze-Puffer geben."""
        for ts in sorted(k for k in frames if k < older_than_us):
            gaze.add(ts, frames.pop(ts))

    try:
        while True:
            try:
                raw, _ = sock.recvfrom(4096)
            except socket.timeout:
                if time.time() - last_data > 3:
                    print("Seit 3 s keine Daten - Brille an / WLAN verbunden?")
                    last_data = time.time()
                continue
            arrival = local_clock()
            last_data = time.time()
            for line in raw.decode(errors="ignore").splitlines():
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = d.get("ts")
                if ts is None:
                    continue
                clock.update(arrival, ts / 1e6)
                valid = d.get("s", 0) == 0          # s = Status, 0 = gueltig

                # --- Eyetracking-Teile zu einem Frame zusammensetzen ----------
                # Jeder Teil (Blickpunkt, Pupille links, ...) kommt als eigenes Paket,
                # alle Teile eines Frames tragen denselben Zeitstempel ts.
                key = next((k for k in ("gp", "gp3", "pc", "pd", "gd") if k in d), None)
                if key:
                    if ts <= gaze.last_out:          # Frame schon ausgegeben -> zu spaet
                        gaze.n_late += 1
                        continue
                    name = f"{key}_{d['eye']}" if "eye" in d else key
                    start, n = GAZE_LAYOUT[name]
                    frame = frames.setdefault(ts, [ts / 1e6] + [NAN] * 19)
                    val = d[key] if isinstance(d[key], list) else [d[key]]
                    frame[start:start + n] = val if valid else [NAN] * n   # ungueltig -> NaN
                    newest_eye_ts = max(newest_eye_ts, ts)
                    finish_frames(newest_eye_ts - 40_000)  # Frame fertig nach 40 ms
                # --- IMU ------------------------------------------------------
                elif "gy" in d:
                    gyro.add(ts, [ts / 1e6] + (d["gy"] if valid else [NAN] * 3))
                elif "ac" in d:
                    acc.add(ts, [ts / 1e6] + (d["ac"] if valid else [NAN] * 3))
                # --- Video-Zeitbezug, Sync-Port, Events als Text --------------
                elif any(k in d for k in ("pts", "vts", "sig", "ets")):
                    events.add(ts, [json.dumps(d)])

            if time.time() - last_report >= 10:       # Lebenszeichen alle 10 s
                dt = time.time() - last_report
                rates = "  ".join(f"{k}: {(b.n_out - reported[k]) / dt:5.1f}/s"
                                  for k, b in bufs.items())
                late = sum(b.n_late for b in bufs.values())
                print(f"  {rates}   zu spaet verworfen: {late}"
                      f"   Versatz Brille->LSL: {clock.offset():.4f} s")
                reported = {k: b.n_out for k, b in bufs.items()}
                last_report = time.time()
    except KeyboardInterrupt:
        print("\nBeende Bridge ...")
    finally:
        finish_frames(float("inf"))
        for b in bufs.values():
            b.flush(float("inf"))
        ev_out.push_sample([json.dumps({"bridge": "stop"})])
        stop.set()
        sock.close()


if __name__ == "__main__":
    main()