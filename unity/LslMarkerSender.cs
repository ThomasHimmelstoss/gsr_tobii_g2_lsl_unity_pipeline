// LslMarkerSender.cs  -  Unity: Ereignisse als LSL-Marker senden
//
// Voraussetzung: Paket LSL4Unity im Projekt
//   (Window > Package Manager > + > Add package from git URL >
//    https://github.com/labstreaminglayer/LSL4Unity.git)
//
// Verwendung:
//   1. Skript auf ein leeres GameObject in der Szene legen (z. B. "LSL").
//   2. Play druecken: alle `interval` Sekunden geht automatisch ein Test-Marker raus
//      (unity_test_001, unity_test_002, ...). Taste M sendet zusaetzlich "test_M".
//   3. Aus anderen Skripten spaeter:  LslMarkerSender.Send("brake_start");
//
// Name muss zur Bridge passen:
//   python tobii_g2_lsl_bridge.py --forward-markers LabMarkers UnityMarkers

using System.Collections;
using UnityEngine;
using LSL;

public class LslMarkerSender : MonoBehaviour
{
    [Header("LSL-Stream")]
    public string streamName = "UnityMarkers";
    public string streamType = "Markers";
    public string sourceId = "unity_simulation";   // fest lassen -> LabRecorder findet den Stream nach Neustart wieder

    [Header("Test-Marker")]
    public bool autoSend = true;      // im Inspector abschaltbar
    public float interval = 3f;       // Sekunden zwischen den Test-Markern

    private static StreamOutlet outlet;
    private int counter = 0;

    void Awake()
    {
        // Nur EIN Sender pro Szene: liegt das Skript mehrfach in der Szene, schaltet sich
        // jede weitere Kopie ab (sonst geht jeder Marker mehrfach raus).
        if (outlet != null)
        {
            Debug.LogWarning($"LslMarkerSender liegt mehrfach in der Szene - Kopie auf '{name}' wird deaktiviert.");
            enabled = false;
            return;
        }

        Application.runInBackground = true;   // weiterlaufen, auch wenn das Unity-Fenster nicht im Fokus ist

        // 1 Kanal, unregelmaessige Rate (0.0), Text
        var info = new StreamInfo(streamName, streamType, 1, 0.0, channel_format_t.cf_string, sourceId);
        outlet = new StreamOutlet(info);
        Debug.Log($"LSL-Marker-Stream '{streamName}' gestartet (source_id {sourceId}).");
    }

    IEnumerator Start()
    {
        if (!enabled) yield break;   // deaktivierte Kopie sendet nichts
        while (true)
        {
            yield return new WaitForSecondsRealtime(interval);
            if (autoSend)
            {
                counter++;
                Send($"unity_test_{counter:000}");
            }
        }
    }

    // Sendet sofort; Zeitstempel = LSL-Uhr in diesem Moment.
    public static void Send(string marker)
    {
        if (outlet == null) { Debug.LogWarning("LSL-Outlet noch nicht bereit: " + marker); return; }
        outlet.push_sample(new string[] { marker });
        Debug.Log("LSL-Marker: " + marker);
    }

    void Update()
    {
#if ENABLE_LEGACY_INPUT_MANAGER
        // Testtaste M (nur mit dem alten Input-System; in neuen Unity-6-Projekten
        // ist oft nur das neue Input-System aktiv -> dann einfach die Auto-Marker nutzen)
        if (Input.GetKeyDown(KeyCode.M)) Send("test_M");
#endif
    }

    void OnDestroy()
    {
        if (enabled) outlet = null;   // nur der aktive Sender gibt das Outlet frei
    }
}
