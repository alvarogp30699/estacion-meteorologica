#!/usr/bin/env python3
"""Observaciones de la estación de Meteocat (XEMA) más cercana a casa → xema.json (mismo formato que observacion.json).

Necesita el secreto METEOCAT_API_KEY. El plan gratuito da 750 consultas al mes a la XEMA,
así que se pide como mucho una vez cada XEMA_CADA_MIN minutos (70 por defecto: ~640 al mes)
y nunca más de XEMA_MAX_MES. El gasto se apunta en meteocat_estado.json.
"""
import json, math, os, sys, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CLAVE = os.environ.get("METEOCAT_API_KEY", "").strip()
LAT = float(os.environ.get("LAT", "41.0765"))
LON = float(os.environ.get("LON", "1.1414"))
FORZAR = os.environ.get("XEMA_ESTACION", "").strip()          # código de estación si quieres fijarla (p. ej. "VQ")
CADA = int(os.environ.get("XEMA_CADA_MIN", "70"))
MAXMES = int(os.environ.get("XEMA_MAX_MES", "700"))
OUT = os.environ.get("SALIDA", "xema.json")
ESTADO = os.environ.get("ESTADO", "meteocat_estado.json")
TZ = ZoneInfo("Europe/Madrid")
BASE = "https://api.meteo.cat/xema/v1"
# acrónimos de Meteocat → campo propio
ACR = {"T": "temp", "HR": "hum", "P": "pres", "PPT": "rain", "VV10": "wind", "DV10": "dir", "VVx10": "gust"}


def leer_estado():
    try:
        return json.load(open(ESTADO, encoding="utf-8"))
    except Exception:
        return {}


def guardar_estado(e):
    with open(ESTADO, "w", encoding="utf-8") as f:
        json.dump(e, f, ensure_ascii=False, indent=1)


def pedir(ruta, est):
    mes = datetime.now(timezone.utc).strftime("%Y-%m")
    if est.get("mes") != mes:
        est.update({"mes": mes, "xema": 0, "pred": 0})
    if est.get("xema", 0) >= MAXMES:
        raise RuntimeError("límite mensual de la XEMA alcanzado (%d)" % est["xema"])
    est["xema"] = est.get("xema", 0) + 1
    req = urllib.request.Request(BASE + ruta, headers={"X-Api-Key": CLAVE, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def km(a, b, c, d):
    p = math.pi / 180
    x = (d - b) * p * math.cos((a + c) / 2 * p)
    return math.hypot(x, (c - a) * p) * 6371


def elegir_estacion(est):
    """Estación operativa más cercana (se guarda; solo se busca una vez)."""
    if est.get("estacion") and (not FORZAR or est["estacion"]["codi"] == FORZAR):
        return est["estacion"]
    lista = pedir("/estacions/metadades?estat=ope&data=" + datetime.now(timezone.utc).strftime("%Y-%m-%dZ"), est)
    mejor, dmin = None, 1e9
    for s in lista:
        c = s.get("coordenades") or {}
        if c.get("latitud") is None:
            continue
        d = km(LAT, LON, c["latitud"], c["longitud"])
        if (FORZAR and s.get("codi") == FORZAR) or (not FORZAR and d < dmin):
            mejor, dmin = s, d
            if FORZAR:
                break
    if not mejor:
        raise RuntimeError("no se encontró la estación")
    c = mejor["coordenades"]
    est["estacion"] = {"codi": mejor["codi"], "nom": mejor.get("nom", mejor["codi"]), "lat": c["latitud"], "lon": c["longitud"],
                       "alt": mejor.get("altitud") or 0, "km": round(dmin, 1)}
    print("Estación XEMA:", est["estacion"])
    return est["estacion"]


def variables(est):
    if est.get("vars"):
        return {int(k): v for k, v in est["vars"].items()}
    m = {}
    for v in pedir("/variables/mesurades/metadades", est):
        if v.get("acronim") in ACR:
            m[int(v["codi"])] = ACR[v["acronim"]]
    est["vars"] = {str(k): v for k, v in m.items()}
    return m


def fecha(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main():
    if not CLAVE and len(sys.argv) < 2:
        print("Sin METEOCAT_API_KEY: se omite la XEMA")
        return
    est = leer_estado()
    ahora = datetime.now(timezone.utc)
    ult = est.get("ultima_xema")
    if len(sys.argv) < 2 and ult and ahora - fecha(ult) < timedelta(minutes=CADA - 3):
        print("XEMA consultada hace poco; se espera para no gastar consultas")
        return
    try:
        if len(sys.argv) > 1:  # prueba local: python tools/xema.py dia.json  (necesita meteocat_estado.json con estacion y vars)
            datos = json.load(open(sys.argv[1], encoding="utf-8"))
            st, vm = est["estacion"], {int(k): v for k, v in est["vars"].items()}
        else:
            st = elegir_estacion(est)
            vm = variables(est)
            d = ahora
            datos = pedir("/estacions/mesurades/%s/%04d/%02d/%02d" % (st["codi"], d.year, d.month, d.day), est)
            est["ultima_xema"] = ahora.replace(microsecond=0).isoformat()
    finally:
        if len(sys.argv) < 2:
            guardar_estado(est)

    # lecturas por hora (la XEMA da cada 30 min; nos quedamos con las de en punto)
    por_t = {}
    for estacion in datos if isinstance(datos, list) else [datos]:
        for v in estacion.get("variables") or []:
            campo = vm.get(int(v.get("codi", -1)))
            if not campo:
                continue
            for l in v.get("lectures") or []:
                if l.get("valor") is None or l.get("estat") in ("N", "T"):  # N: no válida, T: pendiente
                    continue
                por_t.setdefault(l["data"], {})[campo] = l["valor"]
    if not por_t:
        print("La XEMA no devolvió lecturas")
        return
    tiempos = sorted(por_t, key=fecha)
    hoy = ahora.astimezone(TZ).date()

    def conv(r):
        o = dict(r)
        for k in ("wind", "gust"):
            if o.get(k) is not None:
                o[k] = round(o[k] * 3.6, 1)  # m/s → km/h
        if o.get("pres") is not None and o.get("temp") is not None:
            # presión a nivel del mar (fórmula hipsométrica)
            o["pres"] = round(o["pres"] * math.exp((st.get("alt") or 0) / (29.27 * (o["temp"] + 273.15))), 1)
        return o

    # horas (en punto), uniendo con las que ya había para tener 24 h
    horas = {}
    try:
        for h in json.load(open(OUT, encoding="utf-8")).get("hours", []):
            horas[h["t"]] = h
    except Exception:
        pass
    lluvia = 0.0
    # se agrupa por horas: la XEMA da lecturas de 30 min (la hora de la lectura es el inicio del periodo),
    # así que cada hora suma la lluvia de sus dos medias horas y guarda la máxima/mínima de las dos
    cubos = {}
    for t in tiempos:
        f = fecha(t)
        o = conv(por_t[t])
        if f.astimezone(TZ).date() == hoy and o.get("rain") is not None:
            lluvia += o["rain"]
        cubos.setdefault(f.replace(minute=0, second=0), []).append((f, o))
    for hk, lst in cubos.items():
        lst.sort(key=lambda x: x[0])
        temps = [o["temp"] for _, o in lst if o.get("temp") is not None]
        rains = [o["rain"] for _, o in lst if o.get("rain") is not None]
        gusts = [o["gust"] for _, o in lst if o.get("gust") is not None]
        primero = lst[0][1]
        horas[hk.isoformat()] = {"t": hk.isoformat(), "temp": primero.get("temp"),
                                 "tmax": max(temps) if temps else None, "tmin": min(temps) if temps else None,
                                 "rain": round(sum(rains), 1) if rains else None, "hum": primero.get("hum"),
                                 "wind": primero.get("wind"), "gust": max(gusts) if gusts else None,
                                 "medias": len(lst)}
    lista = sorted(horas.values(), key=lambda h: h["t"])
    lista = [h for h in lista if ahora - fecha(h["t"]) < timedelta(hours=26)]

    u = conv(por_t[tiempos[-1]])
    corto = st["nom"].split(" - ")[0].strip() or st["nom"]
    res = {"station": corto, "station_full": st["nom"], "id": st["codi"], "source": "Meteocat (XEMA)", "km": st.get("km"),
           "hours": lista, "time": fecha(tiempos[-1]).isoformat(),
           "temp": u.get("temp"), "hum": u.get("hum"), "wind": u.get("wind"), "gust": u.get("gust"), "dir": u.get("dir"),
           "pressure": u.get("pres"), "rain_1h": None, "rain_today": round(lluvia, 1),
           "updated": ahora.replace(microsecond=0).isoformat()}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("XEMA", st["nom"], res["time"], res["temp"], "°C · consultas este mes:", est.get("xema"))


if __name__ == "__main__":
    main()
