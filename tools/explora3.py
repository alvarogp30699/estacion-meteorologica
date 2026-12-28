import json, os, urllib.request
K = os.environ.get("AEMET_API_KEY", "").strip()
def g(u):
    r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40).read()
    try: return json.loads(r.decode("utf-8"))
    except Exception: return json.loads(r.decode("latin-1"))
m = g("https://opendata.aemet.es/opendata/api/observacion/convencional/datos/estacion/0016A?api_key=" + K)
d = g(m["datos"])
for o in sorted(d, key=lambda o: o["fint"])[-5:]:
    print({k: o.get(k) for k in ["fint", "ubi", "lat", "lon", "ta", "tamin", "tamax", "ts", "tpr", "hr", "vv", "vmax", "dv"]})
for x in g("https://aviationweather.gov/api/data/metar?ids=LERS&format=json&hours=5"):
    print(x["reportTime"], x["rawOb"])
