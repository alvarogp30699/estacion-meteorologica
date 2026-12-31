import json, urllib.request, urllib.parse
def g(u, n=4000):
    try:
        b = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read().decode("utf-8", "replace")
        print("OK", u[:120], len(b)); return b
    except Exception as e:
        print("ERR", u[:120], e); return ""
b = g("https://hebe.icm.csic.es/erddap/tabledap/allDatasets.csv?datasetID,title,minLatitude,minLongitude,maxTime")
for l in b.splitlines():
    if "BUOY" in l.upper() or "BOIA" in l.upper(): print(l[:200])
q = urllib.parse.quote('platform_code,platform_type,latitude,longitude&latitude>=40.4&latitude<=42.6&longitude>=0.2&longitude<=3.4&time>=2026-12-20T00:00:00Z&distinct()', safe='&=,>()<:')
b = g("https://erddap.emodnet-physics.eu/erddap/tabledap/EP_ERD_INT_TEMP_AL_TS_NRT.csv?" + q)
print(b[:3000])
b = g("https://erddap.emodnet-physics.eu/erddap/tabledap/allDatasets.csv?datasetID,title")
for l in b.splitlines():
    if "NRT" in l and ("TEMP" in l or "VHM0" in l or "WAVE" in l.upper()): print(l[:160])
