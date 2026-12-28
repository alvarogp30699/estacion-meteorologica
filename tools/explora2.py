# Exploración temporal de fuentes (se borra después)
import urllib.request, json, re, ssl
from datetime import datetime, timedelta, timezone
def g(u, n=700):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 estacion-meteorologica"}), timeout=25)
        b = r.read().decode("utf-8", "replace")
        print("OK", r.status, u, len(b)); print(b[:n].replace("\n", " ")); return b
    except Exception as e:
        print("ERR", u, e); return ""
now = datetime.now(timezone.utc)
ts = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S"); te = now.strftime("%Y-%m-%dT%H:%M:%S")
print("== IOC nivel del mar")
b = g("https://www.ioc-sealevelmonitoring.org/service.php?query=stationlist&showall=all", 50)
for m in re.finditer(r'\{[^{}]*"Code":"([^"]+)"[^{}]*"Location":"([^"]*)"[^{}]*\}', b):
    if any(x in m.group(0).lower() for x in ["tarrag", "barcel", "castell", "valencia"]): print(m.group(0)[:300])
for c in ["tarr", "tarr2", "tarra", "trgn"]:
    g("https://www.ioc-sealevelmonitoring.org/service.php?query=data&code=%s&timestart=%s&timestop=%s&format=json" % (c, ts, te), 300)
print("== Open-Meteo marine nivel")
g("https://marine-api.open-meteo.com/v1/marine?latitude=41.07&longitude=1.20&hourly=sea_level_height_msl&forecast_days=2&timezone=UTC", 500)
print("== Portus")
for u in ["https://portus.puertos.es/portussvr/api/estaciones/hist/?locale=es",
          "https://portus.puertos.es/portussvr/api/lastData/station/3758?locale=es"]:
    g(u, 400)
print("== Sismos EMSC")
g("https://www.seismicportal.eu/fdsnws/event/1/query?format=json&lat=41.07&lon=1.14&maxradius=2&limit=5&orderby=time", 900)
print("== IGN")
g("https://www.ign.es/web/ign/portal/ultimos-terremotos/-/ultimos-terremotos/get30dias", 400)
print("== METAR Reus")
g("https://aviationweather.gov/api/data/metar?ids=LERS&format=json&hours=2", 900)
print("== Polen")
b = g("https://aerobiologia.cat/pia/es/", 200)
print(sorted(set(re.findall(r'(?:href|src)="([^"]*(?:api|json|ajax|nivell|level|dades|data)[^"]*)"', b)))[:40])
b = g("https://aerobiologia.cat/pia/ca/", 100)
print(sorted(set(re.findall(r'(?:href|src)="([^"]+)"', b)))[:80])
