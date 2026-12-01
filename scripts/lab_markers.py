"""
lab_markers.py  -  Marker per Tastatur -> LSL (Tobii-Glasses-2-Pipeline)

Streams:
  LabMarkers          Text-Marker (unregelmaessig) - was du eintippst
  LabMarkers_PCClock  alle 60 s ein Wertepaar [LSL-Zeit, PC-Uhrzeit (Unix s)]
                      -> damit laesst sich spaeter jede LSL-Zeit in Uhrzeit umrechnen

Die Tobii-Bridge leitet LabMarkers an die Brille weiter, wenn sie mit
--forward-markers LabMarkers gestartet wurde (landet dann auch auf der SD-Karte).

Aufruf:  python lab_markers.py
Bedienung: Marker eintippen + Enter, 'q' + Enter beendet.
"""
import threading
import time

from pylsl import StreamInfo, StreamOutlet, local_clock

CLOCK_INTERVAL_S = 60


def make_outlets():
    markers = StreamOutlet(StreamInfo("LabMarkers", "Markers", 1, 0, "string", "lab_markers_tobii"))
    info = StreamInfo("LabMarkers_PCClock", "ClockPairs", 2, 0, "double64", "lab_markers_tobii_clock")
    chans = info.desc().append_child("channels")
    for label in ("lsl_time_s", "pc_unix_s"):
        chans.append_child("channel").append_child_value("label", label)
    return markers, StreamOutlet(info)


def clock_loop(outlet, stop):
    while not stop.is_set():
        t_lsl, t_pc = local_clock(), time.time()
        outlet.push_sample([t_lsl, t_pc], t_lsl)
        stop.wait(CLOCK_INTERVAL_S)


def main():
    markers, clock = make_outlets()
    stop = threading.Event()
    threading.Thread(target=clock_loop, args=(clock, stop), daemon=True).start()
    print("Marker-Stream 'LabMarkers' laeuft (+ 'LabMarkers_PCClock').")
    print("Marker eintippen + Enter (z. B. 'session_start'), 'q' zum Beenden.\n")
    try:
        while True:
            text = input("> ").strip()
            if text.lower() == "q":
                break
            if not text:
                continue
            markers.push_sample([text], local_clock())
            print(f"   Marker '{text}' gesendet ({time.strftime('%H:%M:%S')})")
    except (KeyboardInterrupt, EOFError):
        pass
    stop.set()
    print("Beendet.")


if __name__ == "__main__":
    main()
