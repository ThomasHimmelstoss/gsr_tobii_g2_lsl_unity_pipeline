"""
lsl_list_streams.py  -  Welche LSL-Streams sind im Netz sichtbar?

Zeigt Name, Typ, Rechner, Kanaele, Format, Rate und Quelle-ID jedes Streams.
Damit findet man z. B. den genauen Namen des Unity-Marker-Streams fuer
    python tobii_g2_lsl_bridge.py --forward-markers LabMarkers <Unity-Name>

Mit --watch NAME werden die Samples dieses Streams live angezeigt
(inkl. Zeitkorrektur zum Laptop, wenn der Stream von einem anderen Rechner kommt).

Aufruf:
    python lsl_list_streams.py
    python lsl_list_streams.py --watch UnityMarkers
"""
import argparse
import time

from pylsl import StreamInlet, local_clock, resolve_byprop, resolve_streams

FMT = {1: "float32", 2: "double64", 3: "string", 4: "int32", 5: "int16", 6: "int8", 7: "int64"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=float, default=3.0, help="Suchzeit in s (Standard 3)")
    ap.add_argument("--watch", metavar="NAME", help="Samples dieses Streams live anzeigen")
    args = ap.parse_args()

    streams = resolve_streams(wait_time=args.wait)
    print(f"{len(streams)} Stream(s) gefunden:\n")
    print(f"{'Name':<32}{'Typ':<14}{'Rechner':<18}{'Kan.':>5}  {'Format':<9}{'Rate':>8}  Quelle-ID")
    for s in sorted(streams, key=lambda s: (s.hostname(), s.name())):
        rate = "unregelm." if s.nominal_srate() == 0 else f"{s.nominal_srate():g} Hz"
        print(f"{s.name():<32}{s.type():<14}{s.hostname():<18}{s.channel_count():>5}  "
              f"{FMT.get(s.channel_format(), s.channel_format()):<9}{rate:>8}  {s.source_id()}")
    print("\nMarker-Streams erkennt man an Typ 'Markers' bzw. Format string.")

    if args.watch:
        found = resolve_byprop("name", args.watch, timeout=5)
        if not found:
            print(f"\nStream '{args.watch}' nicht gefunden.")
            return
        inlet = StreamInlet(found[0])
        corr = inlet.time_correction(timeout=5)
        print(f"\nLese '{args.watch}' von {found[0].hostname()} "
              f"(Uhrenversatz zum Laptop: {corr * 1e3:+.2f} ms). Strg+C beendet.")
        try:
            while True:
                sample, t = inlet.pull_sample(timeout=1.0)
                if sample is None:
                    continue
                lag = (local_clock() - (t + corr)) * 1e3
                print(f"  {time.strftime('%H:%M:%S')}  {sample}   (angekommen {lag:.1f} ms nach Zeitstempel)")
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
