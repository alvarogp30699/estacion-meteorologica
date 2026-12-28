#!/usr/bin/env python3
"""IA de los datos extra (una vez al día) → añade a extras.json las claves nivel_ia, niebla_ia y polen_ia

Guarda cada día lo que preveía el modelo y lo compara con lo medido para aprender cómo falla:
- Nivel del mar: previsión de Open-Meteo (marea + temporal) y presión/viento previstos frente al
  mareógrafo de Tarragona → corrige la curva de las próximas 72 h.
- Niebla: visibilidad, humedad, temperatura de rocío, viento y nubes bajas previstos en Reus frente a lo
  que dice el METAR del aeropuerto → probabilidad de niebla hora a hora (mejor que la visibilidad del modelo).
- Polen: lo que prevé el modelo europeo (CAMS) frente al nivel que mide cada semana la Xarxa Aerobiològica
  → nivel de polen previsto ajustado a lo que de verdad se mide en Tarragona.

Cada parte solo se aplica si, probada con días que no ha visto, acierta más que el modelo.
Archivos en datos/: nivel_prevision.json, niebla_prevision.json, polen_comparacion.json (y se amplían
nivel_mar.json y visibilidad.json con datos antiguos la primera vez).
"""
import csv, io, json, math, os, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import elegir, mae  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
OUT = "extras.json"
NIV = os.path.join("datos", "nivel_mar.json")
NIVP = os.path.join("datos", "nivel_prevision.json")
VIS = os.path.join("datos", "visibilidad.json")
VISP = os.path.join("datos", "niebla_prevision.json")
POL = os.path.join("datos", "polen_xac.json")
POLC = os.path.join("datos", "polen_comparacion.json")
UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
MAR = (41.08, 1.21)     # puerto de Tarragona
REUS = (41.147, 1.167)  # aeropuerto de Reus


def leer(url, timeout=90):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, obj):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def ciclo(t):
    doy = t.timetuple().tm_yday
    return [math.sin(2 * math.pi * t.hour / 24), math.cos(2 * math.pi * t.hour / 24),
            math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)]


def tz(k):
    return datetime.fromisoformat(k.replace("Z", "+00:00"))


ahora = datetime.now(timezone.utc)
hoy = ahora.astimezone(TZ).date()
out = cargar(OUT, {})
estado = out.get("ia_estado") or {}
if estado.get("dia") == hoy.isoformat() and "ahora_ia" in out and (estado.get("xema_abierta") or estado.get("xema_intento") == hoy.isoformat()) and os.environ.get("EXTRAS_IA_FORZAR") != "1":
    print("IA de extras: ya hecha hoy")
    sys.exit(0)


def archivar(path, url_base, campos, relleno_dias=92):
    """Guarda la previsión de hoy por plazo (d0 hoy, d1 mañana, d2 pasado). La primera vez guarda
    también los últimos ~3 meses (como d0) para poder entrenar desde el primer día."""
    A = cargar(path, {})
    primera = not A
    extra = "&past_days=%d&forecast_days=1" % relleno_dias if primera else "&forecast_days=3"
    d = json.loads(leer(url_base + extra))
    h = d["hourly"]
    for i, t in enumerate(h["time"]):
        k = t + "Z"
        dia_loc = tz(k).astimezone(TZ).date()
        lead = (dia_loc - hoy).days
        if primera:
            lead = 0
        if lead < 0 or lead > 2:
            continue
        fila = {c: h[c][i] for c in campos}
        if any(v is None for v in fila.values()):
            continue
        A.setdefault(k, {})["d%d" % lead] = fila
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:00Z")
    A = {k: v for k, v in sorted(A.items()) if k >= lim}
    guardar(path, A)
    print("Archivo", path, "·", len(A), "horas", "(primera vez: relleno de %d días)" % relleno_dias if primera else "")
    return A


def actual(url_base, campos):
    d = json.loads(leer(url_base + "&forecast_days=3"))
    h = d["hourly"]
    return {t + "Z": {c: h[c][i] for c in campos} for i, t in enumerate(h["time"]) if all(h[c][i] is not None for c in campos)}


# ======================================================== nivel del mar
def nivel_ia():
    # 1) más historia del mareógrafo la primera vez (90 días, por tramos de 30)
    hist = cargar(NIV, {})
    if not estado.get("nivel_relleno"):
        for tramo in range(3, 0, -1):
            a = ahora - timedelta(days=30 * tramo)
            b = a + timedelta(days=30)
            q = urllib.parse.urlencode({"query": "data", "code": "tarr", "timestart": a.strftime("%Y-%m-%dT%H:%M:%S"),
                                        "timestop": b.strftime("%Y-%m-%dT%H:%M:%S"), "format": "json"})
            try:
                d = json.loads(leer("https://www.ioc-sealevelmonitoring.org/service.php?" + q, 180))
            except Exception as e:
                print("Relleno del mareógrafo falló:", e)
                continue
            ph = {}
            for r in d:
                v, t = r.get("slevel"), r.get("stime")
                if v is not None and t and -5 < v < 10:
                    ph.setdefault(t[:13].replace(" ", "T") + ":00Z", []).append(v)
            for k, vs in ph.items():
                if len(vs) >= 20 and k not in hist:
                    hist[k] = round(sum(vs) / len(vs), 3)
        guardar(NIV, dict(sorted(hist.items())))
        estado["nivel_relleno"] = True
        print("Mareógrafo: %d horas guardadas" % len(hist))
    # 2) previsión del modelo (nivel + presión y viento en el mismo punto), guardada por plazo
    base_mar = ("https://marine-api.open-meteo.com/v1/marine?latitude=%s&longitude=%s&hourly=sea_level_height_msl&timezone=UTC" % MAR)
    base_met = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&hourly=pressure_msl,wind_speed_10m,wind_direction_10m&timezone=UTC" % MAR)
    P1 = archivar(NIVP.replace(".json", "_mar.json"), base_mar, ["sea_level_height_msl"])
    P2 = archivar(NIVP.replace(".json", "_met.json"), base_met, ["pressure_msl", "wind_speed_10m", "wind_direction_10m"])

    def rasgos(m, w, lead, t):
        u = w["wind_speed_10m"] * math.cos(math.radians(w["wind_direction_10m"]))
        v = w["wind_speed_10m"] * math.sin(math.radians(w["wind_direction_10m"]))
        return [m["sea_level_height_msl"] * 100, w["pressure_msl"] - 1013, u, v, lead] + ciclo(t)

    # objetivo: nivel medido respecto a su media de los 30 días anteriores (igual que en la app)
    claves = sorted(hist)
    vals = [hist[k] for k in claves]
    medias, suma, ini = {}, 0.0, 0
    for i, k in enumerate(claves):
        suma += vals[i]
        while tz(claves[ini]) < tz(k) - timedelta(days=30):
            suma -= vals[ini]; ini += 1
        n = i - ini + 1
        if n >= 24 * 10:
            medias[k] = suma / n
    filas = []
    for k in claves:
        if k not in medias or k not in P1 or k not in P2:
            continue
        for lead in (0, 1, 2):
            m, w = P1[k].get("d%d" % lead), P2[k].get("d%d" % lead)
            if m and w:
                filas.append((k, rasgos(m, w, lead, tz(k)), (hist[k] - medias[k]) * 100))
                break
    dias = len({r[0][:10] for r in filas})
    res = {"days": dias, "need": 20}
    if dias < 20:
        print("IA nivel del mar: aprendiendo", res)
        return res
    npr = min(24 * 14, len(filas) // 4)
    ent, pru = filas[:-npr], filas[-npr:]
    # lo que hace la app sin IA: la previsión del modelo desplazada a la media
    off = sum(r[2] - r[1][0] for r in ent) / len(ent)
    base = mae([r[1][0] + off for r in pru], [r[2] for r in pru])
    f, metodo, e_ia, cand = elegir(ent, pru, filas)
    res.update({"mae_ia": round(e_ia, 1), "mae_model": round(base, 1), "method": metodo, "use": e_ia < base})
    if e_ia < base:
        A, B = actual(base_mar, ["sea_level_height_msl"]), actual(base_met, ["pressure_msl", "wind_speed_10m", "wind_direction_10m"])
        fc = []
        for k in sorted(A):
            if k in B and k >= (ahora - timedelta(hours=48)).strftime("%Y-%m-%dT%H:00Z"):
                lead = max(0, (tz(k).astimezone(TZ).date() - hoy).days)
                fc.append({"t": k, "cm": round(f(rasgos(A[k], B[k], min(lead, 2), tz(k))), 1)})
        res["fc"] = fc
    print("IA nivel del mar:", {k: v for k, v in res.items() if k != "fc"})
    return res


# ======================================================== niebla
def niebla_ia():
    vis = cargar(VIS, {})
    # historia de METAR de Reus la primera vez (archivo de la Universidad de Iowa, 1 año)
    if not estado.get("niebla_relleno"):
        a = ahora - timedelta(days=365)
        q = urllib.parse.urlencode({"station": "LERS", "data": ["vsby", "wxcodes"], "year1": a.year, "month1": a.month, "day1": a.day,
                                    "year2": ahora.year, "month2": ahora.month, "day2": ahora.day, "tz": "Etc/UTC",
                                    "format": "onlycomma", "latlon": "no", "missing": "M", "trace": "T", "report_type": "3"}, doseq=True)
        try:
            txt = leer("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + q, 240).decode("utf-8", "replace")
            n = 0
            for r in csv.DictReader(io.StringIO(txt)):
                try:
                    v = min(10.0, float(r["vsby"]) * 1.609)
                except (ValueError, KeyError):
                    continue
                k = r["valid"].replace(" ", "T")[:16] + "Z"
                if k not in vis:
                    vis[k] = [round(v, 2), "" if r.get("wxcodes") in (None, "M") else r["wxcodes"]]
                    n += 1
            guardar(VIS, dict(sorted(vis.items())))
            print("METAR de Reus: %d lecturas antiguas añadidas · %d en total" % (n, len(vis)))
        except Exception as e:
            print("Relleno de METAR falló:", e)
        estado["niebla_relleno"] = True
    campos = ["visibility", "relative_humidity_2m", "dew_point_2m", "temperature_2m", "wind_speed_10m", "cloud_cover_low"]
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&hourly=" % REUS) + ",".join(campos) + "&timezone=UTC"
    P = archivar(VISP, url, campos)
    # objetivo: ¿hubo niebla (menos de 1 km o FG) en esa hora?
    obs = {}
    for k, (v, wx) in vis.items():
        h = k[:13] + ":00Z"
        f = 1 if (v < 1.0 or "FG" in (wx or "")) else 0
        obs[h] = max(obs.get(h, 0), f)

    def rasgos(p, lead, t):
        return [math.log10(max(50.0, p["visibility"])), p["relative_humidity_2m"], p["temperature_2m"] - p["dew_point_2m"],
                p["wind_speed_10m"], p["cloud_cover_low"], lead] + ciclo(t)

    filas = []
    for k in sorted(P):
        if k not in obs:
            continue
        for lead in (0, 1, 2):
            p = P[k].get("d%d" % lead)
            if p:
                filas.append((k, rasgos(p, lead, tz(k)), obs[k]))
                break
    dias, casos = len({r[0][:10] for r in filas}), sum(r[2] for r in filas)
    res = {"days": dias, "need": 30, "fog_hours": casos}
    if dias < 30 or casos < 8:
        print("IA niebla: aprendiendo", res)
        return res
    npr = min(24 * 21, len(filas) // 4)
    ent, pru = filas[:-npr], filas[-npr:]
    # lo que hace la app sin IA: niebla si el modelo da menos de 1 km
    base = sum(((1.0 if 10 ** r[1][0] < 1000 else 0.0) - r[2]) ** 2 for r in pru) / len(pru)
    f, metodo, e_ia, cand = elegir(ent, pru, filas, clf=True)
    res.update({"brier_ia": round(e_ia, 4), "brier_model": round(base, 4), "method": metodo, "use": e_ia < base})
    if e_ia < base:
        A = actual(url, campos)
        prob = {}
        for k in sorted(A):
            if ahora - timedelta(hours=1) <= tz(k) <= ahora + timedelta(hours=48):
                lead = max(0, (tz(k).astimezone(TZ).date() - hoy).days)
                prob[k] = round(f(rasgos(A[k], min(lead, 2), tz(k))), 3)
        res["prob"] = prob
    print("IA niebla:", {k: v for k, v in res.items() if k != "prob"})
    return res


# ======================================================== polen
CAMS_XAC = {"grass_pollen": "GRAM", "olive_pollen": "OLEA", "mugwort_pollen": "ARTE"}


def polen_ia():
    xac = cargar(POL, {})
    C = cargar(POLC, {})
    # media y máximo semanal del modelo europeo para cada semana medida (archivo de CAMS)
    faltan = [s for s in xac if s not in C]
    for s in faltan[-60:]:
        ini = datetime.fromisoformat(s).date()
        fin = min(ini + timedelta(days=6), hoy)
        if fin < ini:
            continue
        try:
            d = json.loads(leer("https://air-quality-api.open-meteo.com/v1/air-quality?latitude=41.12&longitude=1.24&hourly=" +
                                ",".join(CAMS_XAC) + "&start_date=%s&end_date=%s&timezone=UTC" % (ini.isoformat(), fin.isoformat())))
            fila = {}
            for c in CAMS_XAC:
                v = [x for x in d["hourly"][c] if x is not None]
                if v:
                    fila[c] = [round(sum(v) / len(v), 2), round(max(v), 2)]
            C[s] = fila
        except Exception as e:
            print("CAMS semana", s, "falló:", e)
    guardar(POLC, dict(sorted(C.items())))
    res = {}
    for c, code in CAMS_XAC.items():
        filas = []
        for s in sorted(xac):
            if code in xac[s] and c in (C.get(s) or {}):
                t = datetime.fromisoformat(s + "T12:00:00+00:00")
                filas.append((s, [C[s][c][0], C[s][c][1]] + ciclo(t)[2:], xac[s][code]))
        r = {"weeks": len(filas), "need": 20}
        if len(filas) >= 20:
            npr = max(4, len(filas) // 4)
            ent, pru = filas[:-npr], filas[-npr:]
            f, metodo, e_ia, _ = elegir(ent, pru, filas)
            # sin IA: nivel según los umbrales generales del modelo
            base = mae([min(4, int(r_[1][1] >= 10) + int(r_[1][1] >= 50) + int(r_[1][1] >= 200)) for r_ in pru], [r_[2] for r_ in pru])
            r.update({"mae_ia": round(e_ia, 2), "mae_model": round(base, 2), "method": metodo, "use": e_ia < base})
            if e_ia < base:
                r["_f"] = f
        res[c] = r
    # nivel previsto (0–4) para los próximos días con la corrección
    aire = cargar("aire.json", {})
    dias = []
    for d in aire.get("days", []):
        lv = {}
        for c, r in res.items():
            f = r.get("_f")
            v = (d.get("pollen") or {})
            nombre = {"grass_pollen": "Gramíneas", "olive_pollen": "Olivo", "mugwort_pollen": "Artemisa"}[c]
            if f and nombre in v:
                t = datetime.fromisoformat(d["date"] + "T12:00:00+00:00")
                lv[nombre] = max(0, min(4, round(f([v[nombre] / 2, v[nombre]] + ciclo(t)[2:]))))
        if lv:
            dias.append({"date": d["date"], "lvl": lv})
    for r in res.values():
        r.pop("_f", None)
    print("IA polen:", res)
    return {"types": res, "days": dias}


# ======================================================== temperatura «ahora» entre lecturas
def ahora_ia():
    """Meteocat da la temperatura con 45–75 min de retraso; el METAR de Reus sale cada 30 min casi al
    momento. Aprende cuánto cambia la temperatura en Tarragona cuando cambia en Reus (de día y de noche)
    para estimar la de ahora a partir de la última medida de Tarragona."""
    vis = cargar(VIS, {})
    if not estado.get("metar_t_relleno"):
        a = ahora - timedelta(days=120)
        q = urllib.parse.urlencode({"station": "LERS", "data": "tmpf", "year1": a.year, "month1": a.month, "day1": a.day,
                                    "year2": ahora.year, "month2": ahora.month, "day2": ahora.day, "tz": "Etc/UTC",
                                    "format": "onlycomma", "latlon": "no", "missing": "M", "report_type": "3"})
        try:
            txt = leer("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + q, 240).decode("utf-8", "replace")
            n = 0
            for r in csv.DictReader(io.StringIO(txt)):
                try:
                    tc = round((float(r["tmpf"]) - 32) / 1.8)
                except (ValueError, KeyError):
                    continue
                k = r["valid"].replace(" ", "T")[:16] + "Z"
                fila = vis.get(k) or [None, ""]
                if len(fila) < 3 or fila[2] is None:
                    vis[k] = [fila[0], fila[1], tc]; n += 1
            guardar(VIS, dict(sorted(vis.items())))
            print("METAR de Reus: temperatura añadida a %d lecturas" % n)
            estado["metar_t_relleno"] = True
        except Exception as e:
            print("Relleno de temperatura METAR falló:", e)
    M = {k[:13] + ":00Z": v[2] for k, v in vis.items() if len(v) >= 3 and v[2] is not None and k[14:16] == "00"}
    T = {k: v["temp"] for k, v in cargar(os.path.join("datos", "horas_meteocat.json"), {}).items() if (v or {}).get("temp") is not None}
    # historia de Tarragona de los datos abiertos de la Generalitat (XEMA, sin gastar consultas de la clave)
    TH = os.path.join("datos", "tarragona_temp.json")
    H = cargar(TH, {})
    if not estado.get("xema_abierta") or len(H) < 24 * 20:
        estado["xema_intento"] = hoy.isoformat()
        desde = (ahora - timedelta(days=120)).strftime("%Y-%m-%dT00:00:00")
        q = urllib.parse.urlencode({"codi_estacio": "XE", "codi_variable": "32", "$where": "data_lectura > '%s'" % desde,
                                    "$limit": 50000, "$order": "data_lectura"})
        try:
            d = json.loads(leer("https://analisi.transparenciacatalunya.cat/resource/nzvn-apee.json?" + q, 240))
            raw = {}
            for r in d:
                k = r["data_lectura"][:16]
                if k[14:16] == "00":
                    raw[k] = float(r["valor_lectura"])
            # la hora de la Generalitat puede venir en hora local o UTC: se elige la que cuadra con lo ya guardado
            mejor, desp = None, 0
            for h_ in (0, -1, -2, 1):
                com = [(abs(raw[k] - T[(datetime.fromisoformat(k) + timedelta(hours=h_)).strftime("%Y-%m-%dT%H:00Z")]))
                       for k in raw if (datetime.fromisoformat(k) + timedelta(hours=h_)).strftime("%Y-%m-%dT%H:00Z") in T]
                if len(com) >= 12:
                    e = sum(com) / len(com)
                    if mejor is None or e < mejor:
                        mejor, desp = e, h_
            print("XEMA datos abiertos: %d lecturas · desfase %+d h (error %s)" % (len(raw), desp, None if mejor is None else round(mejor, 2)))
            if mejor is not None and mejor < 0.6:
                for k, v in raw.items():
                    H[(datetime.fromisoformat(k) + timedelta(hours=desp)).strftime("%Y-%m-%dT%H:00Z")] = v
                guardar(TH, dict(sorted(H.items())))
                estado["xema_abierta"] = True
        except Exception as e:
            print("XEMA datos abiertos falló:", e)
    for k, v in H.items():
        T.setdefault(k, v)
    filas = []
    for k in sorted(T):
        t0 = tz(k)
        for L in (1, 2, 3):
            k2 = (t0 + timedelta(hours=L)).strftime("%Y-%m-%dT%H:00Z")
            if k2 in T and k in M and k2 in M:
                hl = (t0 + timedelta(hours=L)).astimezone(TZ).hour
                noche = 1.0 if (hl >= 19 or hl < 8) else 0.0
                dm = M[k2] - M[k]
                filas.append((k, [dm, dm * noche, L * noche, L * (1 - noche)], T[k2] - T[k]))
    dias = len({r[0][:10] for r in filas})
    res = {"days": dias, "need": 10}
    if dias < 10:
        print("IA temperatura ahora: aprendiendo", res)
        return res
    npr = max(30, len(filas) // 4)
    ent, pru = filas[:-npr], filas[-npr:]

    def mco(F):
        k = len(F[0][1])
        A = [[sum(f[1][a] * f[1][b] for f in F) + (0.5 if a == b else 0) for b in range(k)] for a in range(k)]
        v = [sum(f[1][a] * f[2] for f in F) for a in range(k)]
        for c in range(k):
            p = max(range(c, k), key=lambda r: abs(A[r][c]))
            A[c], A[p] = A[p], A[c]; v[c], v[p] = v[p], v[c]
            for r in range(c + 1, k):
                m = A[r][c] / A[c][c]
                for j in range(c, k):
                    A[r][j] -= m * A[c][j]
                v[r] -= m * v[c]
        x = [0.0] * k
        for c in range(k - 1, -1, -1):
            x[c] = (v[c] - sum(A[c][j] * x[j] for j in range(c + 1, k))) / A[c][c]
        return x
    co = mco(ent)
    pred = lambda x: sum(a * b for a, b in zip(co, x))
    e_ia = mae([pred(r[1]) for r in pru], [r[2] for r in pru])
    e_pers = mae([0.0] * len(pru), [r[2] for r in pru])
    co = mco(filas)
    res.update({"coef": [round(c, 3) for c in co], "mae_ia": round(e_ia, 2), "mae_persist": round(e_pers, 2), "use": e_ia < e_pers * 0.9, "n": len(filas)})
    print("IA temperatura ahora:", res)
    return res


for clave, fn in (("nivel_ia", nivel_ia), ("niebla_ia", niebla_ia), ("polen_ia", polen_ia), ("ahora_ia", ahora_ia)):
    try:
        out[clave] = fn()
    except Exception as e:
        print(clave, "falló:", e)

# historial de terremotos (se acumula: el catálogo solo da 30 días)
try:
    S = cargar(os.path.join("datos", "sismos.json"), {})
    for e in (out.get("sismos") or {}).get("list", []):
        S[e["t"]] = e
    guardar(os.path.join("datos", "sismos.json"), dict(sorted(S.items())))
    print("Terremotos guardados:", len(S))
except Exception as e:
    print("Historial de terremotos falló:", e)

estado["dia"] = hoy.isoformat()
out["ia_estado"] = estado
guardar(OUT, out)
