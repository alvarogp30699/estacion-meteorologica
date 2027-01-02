#!/usr/bin/env python3
"""Datos abiertos de Meteocat (XEMA) en el portal de la Generalitat: sin clave y sin gastar el cupo.

1) Una vez: historia hora a hora desde 2025 de Tarragona (XE) y Cambrils (U6)
   → datos/horas_meteocat.json (rellena huecos), datos/horas_cambrils.json y datos/dias_xema.json
   (máx/mín/lluvia por día local de cada una). Con esto la IA aprende de Salou desde el primer día.
2) Cada ejecución: últimas lecturas de las estaciones de alrededor → estaciones.json (mapa en directo,
   radiación solar de Constantí). Si Tarragona trae una lectura más nueva que xema.json, la pone al día.

Dataset: analisi.transparenciacatalunya.cat «Dades meteorològiques de la XEMA» (nzvn-apee), en UTC.
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone, date
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Madrid")
URL = "https://analisi.transparenciacatalunya.cat/resource/nzvn-apee.json?"
UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
EST = os.path.join("datos", "xema_abierta_estado.json")
HM = os.path.join("datos", "horas_meteocat.json")
HC = os.path.join("datos", "horas_cambrils.json")
DX = os.path.join("datos", "dias_xema.json")
OUT = "estaciones.json"
# códigos de variable de la XEMA (el viento puede estar a 10, 6 o 2 m según la estación)
VAR = {"32": "temp", "33": "hum", "34": "pres", "35": "rain", "36": "rad",
       "30": "wind", "48": "wind6", "46": "wind2", "31": "dir", "49": "dir6", "47": "dir2",
       "50": "gust", "53": "gust6", "56": "gust2"}
INICIO = "2025-01-01T00:00:00"


def leer(params, timeout=180):
    with urllib.request.urlopen(urllib.request.Request(URL + urllib.parse.urlencode(params), headers=UA), timeout=timeout) as r:
        return json.load(r)


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o, compacto=True):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":") if compacto else None)


def hora(s):
    return s[:13] + ":00Z"


def unir(f, base, pref):
    """f: {campo: valor} con variantes de altura; se queda con la de 10 m si está"""
    for a, b in (("wind", ("wind", "wind6", "wind2")), ("dir", ("dir", "dir6", "dir2")), ("gust", ("gust", "gust6", "gust2"))):
        for k in b:
            if f.get(k) is not None:
                base[a] = f[k]
                break
    for k in ("temp", "hum", "pres", "rain", "rad", "tmax", "tmin"):
        if f.get(k) is not None:
            base[k] = f[k]
    return base


def historia(codi):
    """hora a hora desde INICIO (lecturas de 30 min agregadas aquí): media, máx, mín y suma por variable"""
    out = {}
    tiene = set()
    for cod, campo in VAR.items():
        base_c = campo.rstrip("62")
        if base_c in tiene and campo != base_c:
            continue  # ya hay viento a 10 m: no hace falta el de 6 o 2 m
        filas = []
        try:
            off = 0
            while True:
                d = leer({"$select": "data_lectura, valor_lectura",
                          "$where": "codi_estacio='%s' AND codi_variable='%s' AND data_lectura >= '%s'" % (codi, cod, INICIO),
                          "$order": "data_lectura", "$limit": 50000, "$offset": off})
                filas += d
                if len(d) < 50000:
                    break
                off += 50000
        except Exception as e:
            print("  %s var %s falló: %s" % (codi, cod, e))
            continue
        if not filas:
            continue
        tiene.add(base_c)
        por = {}
        for r in filas:
            try:
                por.setdefault(hora(r["data_lectura"]), []).append(float(r["valor_lectura"]))
            except (KeyError, ValueError):
                continue
        for k, vs in por.items():
            f = out.setdefault(k, {})
            a = sum(vs) / len(vs)
            if campo == "rain":
                f["rain"] = round(sum(vs), 1)
            elif campo.startswith("gust"):
                f[campo] = round(max(vs) * 3.6, 1)
            elif campo == "temp":
                f["temp"] = round(vs[-1], 1); f["tmax"] = round(max(vs), 1); f["tmin"] = round(min(vs), 1)
            elif campo.startswith("dir"):
                f[campo] = round(vs[-1])
            elif campo.startswith("wind"):
                f[campo] = round(a * 3.6, 1)  # m/s → km/h
            else:
                f[campo] = round(a, 1)
        print("  %s %s: %d lecturas, %d horas" % (codi, campo, len(filas), len(por)))
    return {k: unir(v, {}, "") for k, v in out.items()}


def dias(horas):
    """máx/mín/lluvia por día local (solo días con al menos 22 horas)"""
    por = {}
    for k, v in horas.items():
        d = datetime.fromisoformat(k.replace("Z", "+00:00")).astimezone(TZ).date().isoformat()
        por.setdefault(d, []).append(v)
    out = {}
    for d, vs in por.items():
        tx = [v.get("tmax", v.get("temp")) for v in vs if v.get("temp") is not None]
        tn = [v.get("tmin", v.get("temp")) for v in vs if v.get("temp") is not None]
        if len(tx) >= 22:
            r = [v["rain"] for v in vs if v.get("rain") is not None]
            g = [v["gust"] for v in vs if v.get("gust") is not None]
            out[d] = {"tmax": max(tx), "tmin": min(tn), "rain": round(sum(r), 1) if len(r) >= 22 else None,
                      "gust": max(g) if g else None, "n": len(tx)}
    return out


ahora = datetime.now(timezone.utc)
est = cargar(EST, {})
meteo = cargar("meteocat_estado.json", {})
cerca = meteo.get("cerca") or []

# ---------------------------------------------------------------- 1) historia (una vez, y cada día los últimos días)
hoy = ahora.astimezone(TZ).date().isoformat()
if est.get("historia") != hoy:
    global_ini = INICIO
    if est.get("historia"):  # ya hecha: cada día solo los últimos 3 días
        INICIO = (ahora - timedelta(days=3)).strftime("%Y-%m-%dT00:00:00")
    DXd = cargar(DX, {})
    for codi, path in (("XE", HM), ("U6", HC)):
        print("Datos abiertos: historia de", codi, "desde", INICIO[:10])
        h = historia(codi)
        if not h:
            print("  sin datos de", codi)
            continue
        A = cargar(path, {})
        nuevas = 0
        for k, v in h.items():
            if k not in A:
                A[k] = v; nuevas += 1
            else:
                for c, x in v.items():
                    A[k].setdefault(c, x)
        guardar(path, dict(sorted(A.items())))
        dd = dias(A)
        DXd.setdefault(codi, {}).update(dd)
        print("  %s: %d horas nuevas · %d en total · %d días completos" % (codi, nuevas, len(A), len(dd)))
    if DXd.get("XE"):
        guardar(DX, DXd)
        est["historia"] = hoy

# ---------------------------------------------------------------- 2) estaciones de alrededor, ahora
lista = [c for c in cerca if c.get("km", 99) <= 30][:10]
# todas las estaciones de la provincia de Tarragona (las de la IA provincial), para el mapa
try:
    import math as _m
    def _km(a, b, c, d):
        r = _m.radians
        x = _m.sin(r(c - a) / 2) ** 2 + _m.cos(r(a)) * _m.cos(r(c)) * _m.sin(r(d - b) / 2) ** 2
        return 6371 * 2 * _m.asin(_m.sqrt(x))
    ya = {c["codi"] for c in lista}
    # provincia de Tarragona y, además, toda Cataluña (las de la IA de Cataluña)
    for e in cargar(os.path.join("datos", "region", "estaciones.json"), []) + cargar(os.path.join("datos", "region_cat", "estaciones.json"), []):
        if e["id"] not in ya:
            ya.add(e["id"])
            lista.append({"codi": e["id"], "nom": e["name"], "lat": e["lat"], "lon": e["lon"], "alt": e.get("alt"),
                          "km": round(_km(41.0765, 1.1414, e["lat"], e["lon"]), 1)})
except Exception as e_:
    print("Estaciones de la provincia: falló", e_)
if lista:
    codis = ",".join("'%s'" % c["codi"] for c in lista)
    medianoche = datetime.combine(ahora.astimezone(TZ).date(), datetime.min.time(), TZ).astimezone(timezone.utc)
    desde = min(medianoche, ahora - timedelta(hours=27)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        # por grupos de 40 estaciones (el límite de filas por consulta no da para todas a la vez)
        d = []
        for g0 in range(0, len(lista), 40):
            cg = ",".join("'%s'" % c["codi"] for c in lista[g0:g0 + 40])
            try:
                d += leer({"$select": "codi_estacio, codi_variable, data_lectura, valor_lectura",
                           "$where": "codi_estacio in(%s) AND data_lectura >= '%s' AND codi_variable in(%s)" % (cg, desde, ",".join("'%s'" % c for c in VAR)),
                           "$order": "data_lectura", "$limit": 50000}, 120)
            except Exception as e_g:
                print("  grupo de estaciones", g0, "falló:", e_g)
        d.sort(key=lambda r: r["data_lectura"])
        por = {}
        for r in d:
            c, campo = r["codi_estacio"], VAR.get(str(r["codi_variable"]))
            if not campo:
                continue
            t = r["data_lectura"][:16] + "Z"
            v = float(r["valor_lectura"])
            s = por.setdefault(c, {"last": {}, "rain_today": 0.0, "tmax": None, "tmin": None, "rad_today": 0.0, "temps": []})
            if campo.startswith("wind") or campo.startswith("gust"):
                v = round(v * 3.6, 1)
            if campo == "rain" and t >= medianoche.strftime("%Y-%m-%dT%H:%MZ"):
                s["rain_today"] = round(s["rain_today"] + v, 1)
            if campo == "rad" and t >= medianoche.strftime("%Y-%m-%dT%H:%MZ"):
                s["rad_today"] += v * 1800 / 1e6  # W/m² en 30 min → MJ/m²
            if campo == "temp" and t >= medianoche.strftime("%Y-%m-%dT%H:%MZ"):
                s["tmax"] = v if s["tmax"] is None else max(s["tmax"], v)
                s["tmin"] = v if s["tmin"] is None else min(s["tmin"], v)
            if campo == "temp":
                s["temps"].append([t, v])
            if campo == "rain":
                s.setdefault("rains", []).append([t, v])
            if campo == "rad":
                s.setdefault("rads", []).append([t, round(v)])
            s["last"][campo] = (t, v)
        sal = []
        for c in lista:
            s = por.get(c["codi"])
            if not s or "temp" not in s["last"]:
                continue
            f = {k: v[1] for k, v in s["last"].items()}
            o = unir(f, {"id": c["codi"], "name": c["nom"], "km": c["km"], "lat": c["lat"], "lon": c["lon"], "alt": c.get("alt")}, "")
            o["t"] = s["last"]["temp"][0]
            o["rain_today"] = s["rain_today"]
            o["tmax"], o["tmin"] = s["tmax"], s["tmin"]
            # tendencia de la última hora
            tt = [x for x in s["temps"] if x[0] >= (datetime.fromisoformat(o["t"].replace("Z", "+00:00")) - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%MZ")]
            if len(tt) >= 2:
                o["trend"] = round(tt[-1][1] - tt[0][1], 1)
            # temperatura de las últimas 26 h (para comparar en el gráfico de 24 h)
            lim26 = (ahora - timedelta(hours=26)).strftime("%Y-%m-%dT%H:%MZ")
            if c["codi"] in ("XE", "U6"):  # solo hacen falta para Salou (gráfico de 24 h); así el archivo pesa menos
                o["hist"] = [x for x in s["temps"] if x[0] >= lim26]
            if "rad" in s["last"]:
                o["rad_today"] = round(s["rad_today"], 1)
                pass
            o.pop("rad", None) if "rad" not in s["last"] else None
            sal.append(o)
        # últimas 26 h de cada estación (temperatura y lluvia cada media hora), para el gráfico de 24 h
        # cuando estás fuera de casa: va en su propio archivo y la app solo lo pide al abrir ese gráfico
        lim26 = (ahora - timedelta(hours=26)).strftime("%Y-%m-%dT%H:%MZ")
        hist = {}
        for o in sal:
            s_ = por.get(o["id"]) or {}
            # una por hora (la de en punto) y la última; la lluvia, sumada por horas: así el archivo pesa poco
            tt_ = [[x[0], x[1]] for x in s_.get("temps", []) if x[0] >= lim26 and x[0][14:16] == "00"]
            ul = [x for x in s_.get("temps", []) if x[0] >= lim26]
            if ul and (not tt_ or ul[-1][0] != tt_[-1][0]):
                tt_.append([ul[-1][0], ul[-1][1]])
            rr_ = {}
            for x in s_.get("rains", []):
                if x[0] >= lim26 and x[1]:
                    k_ = x[0][:13] + ":00Z"; rr_[k_] = round(rr_.get(k_, 0) + x[1], 1)
            if len(tt_) >= 8:
                hist[o["id"]] = {"name": o["name"], "lat": o["lat"], "lon": o["lon"], "t": tt_, "r": sorted(rr_.items())}
        guardar("estaciones_hist.json", {"updated": ahora.isoformat(timespec="seconds"), "stations": hist})
        guardar(OUT, {"updated": ahora.isoformat(timespec="seconds"), "stations": sal,
                      "source": "Meteocat (XEMA, datos abiertos de la Generalitat)"})
        print("Estaciones en directo: %d de %d" % (len(sal), len(lista)), ", ".join("%s %s°" % (o["id"], o.get("temp")) for o in sal[:12]))
        # Tarragona más nueva que la consulta con clave → se pone al día xema.json
        xe = next((o for o in sal if o["id"] == "XE"), None)
        X = cargar("xema.json", {})
        if xe and X.get("time"):
            tx = datetime.fromisoformat(X["time"])
            to = datetime.fromisoformat(xe["t"].replace("Z", "+00:00"))
            if to > tx:
                for k_o, k_x in (("temp", "temp"), ("hum", "hum"), ("wind", "wind"), ("gust", "gust"), ("dir", "dir"), ("pres", "pressure")):
                    if xe.get(k_o) is not None:
                        X[k_x] = xe[k_o]
                X["time"] = to.isoformat()
                X["rain_today"] = xe["rain_today"]
                X["rain_last30"] = xe.get("rain")
                X["live_source"] = "datos abiertos"
                guardar("xema.json", X, compacto=False)
                print("xema.json puesto al día con datos abiertos:", to.isoformat())
    except Exception as e:
        print("Estaciones en directo: falló:", e)

guardar(EST, est, compacto=False)
