#!/usr/bin/env python3
"""Datos extra medidos → extras.json (lo que lee la app)

- Polen medido: Xarxa Aerobiològica de Catalunya (PIA-UAB), captador de Tarragona. Niveles de la semana
  (medidos) y tendencia prevista. Licencia CC BY-NC-SA 4.0: la app enlaza a aerobiologia.cat.
- Nivel del mar: mareógrafo del puerto de Tarragona (REDMAR, Puertos del Estado, vía IOC Sea Level
  Monitoring), cada minuto. Se compara con su media de 30 días y con la previsión (marea + temporal).
- Terremotos: catálogo EMSC (incluye los del IGN) a menos de ~200 km.
- Visibilidad y niebla: METAR del aeropuerto de Reus (cada 30 min).

Guarda en datos/: polen_xac.json (cada semana), nivel_mar.json (hora a hora), visibilidad.json.
Cada parte va por separado: si una fuente falla, se conserva lo último que dio.
"""
import json, math, os, re, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

LAT, LON = float(os.environ.get("LAT", "41.0765")), float(os.environ.get("LON", "1.1414"))
OUT = "extras.json"
POL = os.path.join("datos", "polen_xac.json")
NIV = os.path.join("datos", "nivel_mar.json")
VIS = os.path.join("datos", "visibilidad.json")
UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}


def leer(url, timeout=40):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, obj, compacto=True):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":") if compacto else None, indent=None if compacto else 1)


def km(lat, lon):
    r = math.radians
    a = math.sin(r(lat - LAT) / 2) ** 2 + math.cos(r(LAT)) * math.cos(r(lat)) * math.sin(r(lon - LON) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def toca(prev, clave, minutos):
    t = (prev.get(clave) or {}).get("_leido")
    return not t or datetime.now(timezone.utc) - datetime.fromisoformat(t) >= timedelta(minutes=minutos)


ahora = datetime.now(timezone.utc)
prev = cargar(OUT, {})
out = dict(prev)


# ---------------------------------------------------------------- polen medido (XAC)
def polen():
    x = ET.fromstring(leer("https://aerobiologia.cat/api/v0/forecast/tarragona/es/xml"))
    nombres = {}
    for el in x.iter():
        # definición de cada tipo: <URTI nombre-común="Parietaria">Urticaceae</URTI>
        if el.attrib and re.fullmatch(r"[A-Z]{4}", el.tag) and (el.text or "").strip():
            v = list(el.attrib.values())[0]
            nombres.setdefault(el.tag, v)
    rep = x.find(".//report") if x.find(".//report") is not None else x
    cur, fc = rep.find("current"), rep.find("forecast")
    ini, fin = rep.findtext("date/start"), rep.findtext("date/end")
    tipos = []
    for grupo, es_espora in (("pollens", False), ("spores", True)):
        g = cur.find(grupo) if cur is not None else None
        if g is None:
            continue
        for el in g:
            try:
                lv = int((el.text or "").strip())
            except ValueError:
                continue
            tr = (fc.findtext(grupo + "/" + el.tag) if fc is not None else None) or "="
            tipos.append({"code": el.tag, "name": nombres.get(el.tag, el.tag), "lvl": lv, "trend": tr.strip(), "spore": es_espora})
    if not tipos:
        raise ValueError("sin niveles")
    pol = [t for t in tipos if not t["spore"]]
    top = max(pol, key=lambda t: t["lvl"]) if pol else None
    hist = cargar(POL, {})
    hist[ini] = {t["code"]: t["lvl"] for t in tipos}
    guardar(POL, dict(sorted(hist.items())[-200:]), compacto=False)
    return {"_leido": ahora.isoformat(timespec="seconds"), "start": ini, "end": fin, "station": "Tarragona",
            "types": sorted(tipos, key=lambda t: (t["spore"], -t["lvl"], t["name"])),
            "max_lvl": top["lvl"] if top else 0, "main": top["name"] if top and top["lvl"] > 0 else None,
            "url": "https://aerobiologia.cat/pia/es/forecast/tarragona", "weeks": len(hist)}


if toca(prev, "polen", 360):
    try:
        out["polen"] = polen()
        print("Polen medido (XAC Tarragona):", out["polen"]["start"], "máx", out["polen"]["max_lvl"], out["polen"]["main"])
    except Exception as e:
        print("Polen XAC: sin datos:", e)


# ---------------------------------------------------------------- nivel del mar (mareógrafo de Tarragona)
def nivel():
    hist = cargar(NIV, {})
    dias = 30 if len(hist) < 24 * 20 else 2
    ini = (ahora - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%S")
    q = urllib.parse.urlencode({"query": "data", "code": "tarr", "timestart": ini,
                                "timestop": ahora.strftime("%Y-%m-%dT%H:%M:%S"), "format": "json"})
    d = json.loads(leer("https://www.ioc-sealevelmonitoring.org/service.php?" + q, 90))
    por_hora, ult = {}, None
    for r in d:
        v, t = r.get("slevel"), r.get("stime")
        if v is None or not t or r.get("sensor") not in (None, "rad", "prs", "enc", "bub", "flt"):
            continue
        if not -5 < v < 10:
            continue
        k = t[:13].replace(" ", "T") + ":00Z"
        por_hora.setdefault(k, []).append(v)
        ult = (t, v)
    nuevos = 0
    for k, vs in por_hora.items():
        if len(vs) >= 20:  # hora con datos suficientes
            nuevos += k not in hist
            hist[k] = round(sum(vs) / len(vs), 3)
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:00Z")
    hist = {k: v for k, v in sorted(hist.items()) if k >= lim}
    guardar(NIV, hist)
    if not ult:
        raise ValueError("sin lecturas")
    # «lo normal»: media de los últimos 30 días (quita la referencia arbitraria del sensor)
    lim30 = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H:00Z")
    ult30 = [v for k, v in hist.items() if k >= lim30]
    media = sum(ult30) / len(ult30)
    # previsión (marea + efecto del viento y la presión) del modelo de Open-Meteo, en el mismo punto
    fc = []
    try:
        m = json.loads(leer("https://marine-api.open-meteo.com/v1/marine?latitude=41.08&longitude=1.21"
                            "&hourly=sea_level_height_msl&past_days=2&forecast_days=3&timezone=UTC"))
        for t, v in zip(m["hourly"]["time"], m["hourly"]["sea_level_height_msl"]):
            if v is not None:
                fc.append({"t": t + "Z", "cm": round(v * 100, 1)})
    except Exception as e:
        print("Previsión del nivel del mar: sin datos:", e)
    lim48 = (ahora - timedelta(hours=48)).strftime("%Y-%m-%dT%H:00Z")
    horas = [{"t": k, "cm": round((v - media) * 100, 1)} for k, v in hist.items() if k >= lim48]
    # error medio de la previsión en las últimas 48 h (para saber cuánto fiarse)
    fcd = {f["t"]: f["cm"] for f in fc}
    pares = [(h["cm"], fcd[h["t"]]) for h in horas if h["t"] in fcd]
    # el modelo usa otra referencia de altura: se alinea con lo medido y se guarda cuánto se desvía después
    sesgo = sum(a - b for a, b in pares) / len(pares) if len(pares) >= 12 else None
    err = round(sum(abs(a - b - sesgo) for a, b in pares) / len(pares), 1) if sesgo is not None else None
    if sesgo is None:
        fc = []
    else:
        fc = [{"t": f["t"], "cm": round(f["cm"] + sesgo, 1)} for f in fc]
    print("Nivel del mar: %d horas nuevas · %d en total · ahora %+.0f cm" % (nuevos, len(hist), (ult[1] - media) * 100))
    return {"_leido": ahora.isoformat(timespec="seconds"), "t": ult[0].replace(" ", "T") + "Z",
            "cm": round((ult[1] - media) * 100, 1), "days": round(len(ult30) / 24, 1), "hours": horas,
            "fc": [f for f in fc if f["t"] >= lim48], "fc_err": err, "station": "Puerto de Tarragona"}


if toca(prev, "nivel", 25):
    try:
        out["nivel"] = nivel()
    except Exception as e:
        print("Nivel del mar: sin datos:", e)


# ---------------------------------------------------------------- terremotos (EMSC)
def sismos():
    q = urllib.parse.urlencode({"format": "json", "lat": LAT, "lon": LON, "maxradius": 1.8, "minmag": 1.0,
                                "starttime": (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S"),
                                "orderby": "time", "limit": 60})
    d = json.loads(leer("https://www.seismicportal.eu/fdsnws/event/1/query?" + q))
    lista = []
    for f in d.get("features", []):
        p = f["properties"]
        dist = km(p["lat"], p["lon"])
        if dist > 200 or p.get("mag") is None:
            continue
        lista.append({"t": p["time"][:19] + "Z", "mag": round(p["mag"], 1), "km": round(dist),
                      "depth": round(abs(p.get("depth") or 0)), "region": (p.get("flynn_region") or "").title(),
                      "lat": round(p["lat"], 3), "lon": round(p["lon"], 3), "auth": p.get("auth")})
    print("Terremotos a menos de 200 km (30 días):", len(lista))
    return {"_leido": ahora.isoformat(timespec="seconds"), "list": lista, "source": "EMSC / IGN"}


if toca(prev, "sismos", 25):
    try:
        out["sismos"] = sismos()
    except Exception as e:
        print("Terremotos: sin datos:", e)


# ---------------------------------------------------------------- visibilidad y niebla (METAR de Reus)
def visibilidad():
    d = json.loads(leer("https://aviationweather.gov/api/data/metar?ids=LERS&format=json&hours=24"))
    hist = cargar(VIS, {})
    lista = []
    for m in d:
        raw = m.get("rawOb") or ""
        t = m.get("reportTime", "")[:16] + "Z"
        if "CAVOK" in raw:
            v = 10.0
        else:
            g = re.search(r"\s(\d{4})(?:NDV)?\s", raw.split(" RMK")[0])
            if g:
                v = 10.0 if g.group(1) == "9999" else int(g.group(1)) / 1000.0
            else:
                s = str(m.get("visib", "")).replace("+", "")
                try:
                    v = min(10.0, float(s) * 1.609)
                except ValueError:
                    continue
        wx = m.get("wxString") or ""
        lista.append({"t": t, "km": round(v, 2), "wx": wx, "temp": m.get("temp"), "raw": raw})
        hist[t] = [round(v, 2), wx, m.get("temp")]
    lista.sort(key=lambda x: x["t"])
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:%MZ")
    guardar(VIS, {k: v for k, v in sorted(hist.items()) if k >= lim})
    if not lista:
        raise ValueError("sin METAR")
    u = lista[-1]
    niebla = u["km"] < 1 or "FG" in u["wx"]
    print("Visibilidad en Reus:", u["t"], u["km"], "km", u["wx"], "· niebla" if niebla else "")
    return {"_leido": ahora.isoformat(timespec="seconds"), "t": u["t"], "km": u["km"], "wx": u["wx"], "fog": niebla,
            "mist": (not niebla) and (u["km"] < 5 or "BR" in u["wx"]), "raw": u["raw"],
            "temp": u["temp"], "hours": [{"t": x["t"], "km": x["km"], "temp": x["temp"]} for x in lista], "station": "Aeropuerto de Reus"}


if toca(prev, "visib", 25):
    try:
        out["visib"] = visibilidad()
    except Exception as e:
        print("Visibilidad: sin datos:", e)

out["updated"] = ahora.isoformat(timespec="seconds")
guardar(OUT, out)
