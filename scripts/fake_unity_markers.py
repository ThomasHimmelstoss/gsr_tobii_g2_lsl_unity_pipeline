"""
fake_unity_markers.py  -  Ersatz fuer Unity beim Testen der Kette

Sendet einen Marker-Stream wie spaeter Unity (Name/Typ wie im Unity-Beispiel)
und alle paar Sekunden einen Test-Marker. Am besten auf dem UNITY-PC starten,
dann wird auch der Weg ueber das Netzwerk (zweiter Rechner) mitgetestet.

Aufruf:
    python fake_unity_markers.py                # Name UnityMarkers, alle 5 s
    python fake_unity_markers.py --name SimEvents --every 3
"""
import argparse
import time

from pylsl import StreamInfo, StreamOutlet, local_clock


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="UnityMarkers")
    ap.add_argument("--every", type=float, default=5.0, help="Abstand der Marker in s")
    args = ap.parse_args()

    info = StreamInfo(args.name, "Markers", 1, 0, "string", f"{args.name}_fake")
    outlet = StreamOutlet(info)
    print(f"Sende Stream '{args.name}' (Typ Markers). Strg+C beendet.")
    n = 0
    try:
        while True:
            time.sleep(args.every)
            n += 1
            marker = f"fake_event_{n:03d}"
            outlet.push_sample([marker], local_clock())
            print(f"  {time.strftime('%H:%M:%S')}  {marker}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
