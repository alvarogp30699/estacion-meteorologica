#!/usr/bin/env python3
"""Calidad del aire, polen y calima → aire.json (lo que lee la app)

- Previsión: modelo europeo CAMS (Open-Meteo Air Quality), contaminantes hora a hora, polen y polvo del Sáhara.
- Medido: estación oficial de la Generalitat en Vila-seca (IES Vila-seca, XVPCA, datos abiertos). La
  Generalitat publica con unos días de retraso, así que sirve para guardar el historial y entrenar la IA.
- IA: aprende cómo falla el modelo en cada contaminante comparándolo con lo medido en Vila-seca y corrige
  el «ahora» y las próximas 72 h. Solo se aplica si en la prueba acierta más que el modelo.

Guarda en datos/: aire_medido.json (Vila-seca hora a hora) y aire_prevision.json (lo que preveía el modelo).
"""
import json, math, os, sys, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
LAT, LON = os.environ.get("LAT", "41.0765"), os.environ.get("LON", "1.1414")
TZ = ZoneInfo("Europe/Madrid")
ESTACION = os.environ.get("AIRE_ESTACION", "43171002")  # Vila-seca (IES Vila-seca)
OUT = "aire.json"
MED = os.path.join("datos", "aire_medido.json")
PRE = os.path.join("datos", "aire_prevision.json")
# contaminante: (nombre en la Generalitat, variable de Open-Meteo)
CONT = {"o3": ("O3", "ozone"), "no2": ("NO2", "nitrogen_dioxide"), "pm10": ("PM10", "pm10"),
        "pm25": ("PM2.5", "pm2_5"), "so2": ("SO2", "sulphur_dioxide")}
POLEN = {"alder_pollen": "Aliso", "birch_pollen": "Abedul", "grass_pollen": "Gramíneas", "mugwort_pollen": "Artemisa",
         "olive_pollen": "Olivo", "ragweed_pollen": "Ambrosía"}
POLEN_UMBRAL = {"alder_pollen": (10, 100), "birch_pollen": (10, 100), "grass_pollen": (10, 50), "mugwort_pollen": (10, 50),
                "olive_pollen": (50, 200), "ragweed_pollen": (10, 50)}
# índice europeo de calidad del aire (EEA): límites superiores de cada nivel, en µg/m³
EAQI = {"pm25": [10, 20, 25, 50, 75], "pm10": [20, 40, 50, 100, 150], "no2": [40, 90, 120, 230, 340],
        "o3": [50, 100, 130, 240, 380], "so2": [100, 200, 350, 500, 750]}
NIVEL = ["Buena", "Razonable", "Regular", "Mala", "Muy mala", "Extremadamente mala"]


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, obj, compacto=True):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":") if compacto else None, indent=None if compacto else 1)


def nivel(c, v):
    if v is None:
        return None
    for i, lim in enumerate(EAQI[c]):
        if v < lim:
            return i
    return 5


def cams(extra):
    q = {"latitude": LAT, "longitude": LON, "timezone": "UTC",
         "hourly": ",".join([v for _, v in CONT.values()] + ["european_aqi", "dust"] + list(POLEN))}
    q.update(extra)
    return get("https://air-quality-api.open-meteo.com/v1/air-quality?" + urllib.parse.urlencode(q))["hourly"]


def medido_generalitat(desde, hasta):
    """Vila-seca hora a hora → {hora UTC: {o3, no2, …}} (la hora es la de inicio del periodo)."""
    out = {}
    w = "codi_eoi='%s' AND data >= '%sT00:00:00' AND data <= '%sT00:00:00'" % (ESTACION, desde.isoformat(), hasta.isoformat())
    filas = get("https://analisi.transparenciacatalunya.cat/resource/tasf-thgu.json?" +
                urllib.parse.urlencode({"$where": w, "$limit": "50000"}), timeout=90)
    inv = {g: c for c, (g, _) in CONT.items()}
    for f in filas:
        c = inv.get(f.get("contaminant"))
        if not c:
            continue
        dia = date.fromisoformat(f["data"][:10])
        for h in range(1, 25):
            v = f.get("h%02d" % h)
            if v in (None, ""):
                continue
            t = datetime(dia.year, dia.month, dia.day, h - 1, tzinfo=TZ).astimezone(timezone.utc)
            out.setdefault(t.strftime("%Y-%m-%dT%H:00Z"), {})[c] = float(v)
    return out


def main():
    ahora = datetime.now(timezone.utc)
    loc = ahora.astimezone(TZ)
    prev = cargar(OUT, {})
    nuevo_dia = prev.get("dia") != loc.date().isoformat()
    if not nuevo_dia and prev.get("updated") and "idx" in ((prev.get("hours") or [{}])[0]) and ahora - datetime.fromisoformat(prev["updated"]) < timedelta(minutes=55):
        print("Aire: consultado hace poco")
        return
    M = cargar(MED, {})
    P = cargar(PRE, {})

    # 1) lo medido en Vila-seca (una vez al día; la primera vez, los últimos 120 días para poder aprender ya)
    if nuevo_dia:
        try:
            desde = loc.date() - timedelta(days=10 if M else 120)
            nm = medido_generalitat(desde, loc.date())
            M.update(nm)
            lim = (ahora - timedelta(days=800)).strftime("%Y-%m-%dT%H:00Z")
            M = {k: v for k, v in sorted(M.items()) if k >= lim}
            guardar(MED, M)
            print("Aire medido en Vila-seca:", len(nm), "horas nuevas ·", len(M), "en total · última", max(M) if M else None)
        except Exception as e:
            print("Generalitat falló:", e)

    # 2) previsión del modelo (cada hora); una vez al día se guarda para aprender (d0, d1, d2 = antelación)
    try:
        h = cams({"forecast_days": 4, "past_days": 1})
    except Exception as e:
        print("CAMS falló:", e)
        return
    tiempos = [t[:13] + ":00Z" for t in h["time"]]
    if nuevo_dia:
        for i, k in enumerate(tiempos):
            dia = datetime.fromisoformat(h["time"][i]).replace(tzinfo=timezone.utc).astimezone(TZ).date()
            lead = (dia - loc.date()).days
            if 0 <= lead <= 2:
                P.setdefault(k, {})["d%d" % lead] = {c: h[v][i] for c, (_, v) in CONT.items() if h[v][i] is not None}
        # la primera vez: los últimos 92 días del modelo (su análisis) para poder entrenar desde hoy
        if not P.get("_relleno"):
            try:
                hp = cams({"past_days": 92, "forecast_days": 1})
                for i, t in enumerate(hp["time"]):
                    k = t[:13] + ":00Z"
                    if k < tiempos[0]:
                        P.setdefault(k, {}).setdefault("d0", {c: hp[v][i] for c, (_, v) in CONT.items() if hp[v][i] is not None})
                P["_relleno"] = True
            except Exception as e:
                print("Relleno del modelo falló:", e)
        lim = (ahora - timedelta(days=800)).strftime("%Y-%m-%dT%H:00Z")
        P = {k: v for k, v in sorted(P.items()) if k.startswith("_") or k >= lim}
        guardar(PRE, P)

    # 3) IA por contaminante (una vez al día)
    ia = prev.get("ia") or {}
    modelos = {}
    if nuevo_dia or not prev.get("ia"):
        try:
            from mos import elegir, mae
            ia = {}
            for c in CONT:
                filas = []
                for k in sorted(M):
                    if c not in M[k] or k not in P:
                        continue
                    for lead in (0, 1, 2):
                        f = P[k].get("d%d" % lead)
                        if f and f.get(c) is not None:
                            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
                            doy = t.timetuple().tm_yday
                            x = [f[c], lead, math.sin(2 * math.pi * t.hour / 24), math.cos(2 * math.pi * t.hour / 24),
                                 math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + \
                                [f.get(o, 0.0) for o in CONT if o != c]
                            filas.append((k, x, M[k][c]))
                            break
                dias = len({r[0][:10] for r in filas})
                ia[c] = {"days": dias, "need": 30}
                if dias < 30:
                    continue
                npr = min(24 * 21, len(filas) // 4)
                ent, pru = filas[:-npr], filas[-npr:]
                f_fin, metodo, e_ia, _ = elegir(ent, pru, filas)
                base = mae([r[1][0] for r in pru], [r[2] for r in pru])
                ia[c].update({"mae_ia": round(e_ia, 1), "mae_model": round(base, 1), "method": metodo, "use": e_ia < base})
                if e_ia < base:
                    modelos[c] = f_fin
                print("IA aire", c, ia[c])
        except Exception as e:
            print("IA del aire falló:", e)

    # 4) lo que ve la app: ahora y próximas 72 h (corregido por la IA si mejora), polen y calima por días
    # la corrección se calcula una vez al día (con todos los datos) y se guarda hora a hora para el resto del día
    corr = {} if modelos else (prev.get("corr") or {})
    if modelos:
        for i, k in enumerate(tiempos):
            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
            doy = t.timetuple().tm_yday
            base = {c: h[v][i] for c, (_, v) in CONT.items()}
            for c, fm in modelos.items():
                if base.get(c) is None:
                    continue
                x = [base[c], 0, math.sin(2 * math.pi * t.hour / 24), math.cos(2 * math.pi * t.hour / 24),
                     math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + [base.get(o) or 0.0 for o in CONT if o != c]
                corr.setdefault(k, {})[c] = round(max(0.0, fm(x)), 1)
    idx_ahora = max([i for i, k in enumerate(tiempos) if k <= ahora.strftime("%Y-%m-%dT%H:00Z")] or [0])
    # valores corregidos desde 23 h antes (las partículas se valoran con la media de 24 h, como el índice europeo)
    vals = {}
    for i in range(max(0, idx_ahora - 23), min(len(tiempos), idx_ahora + 72)):
        k = tiempos[i]
        fila = {}
        for c, (_, v) in CONT.items():
            x = h[v][i]
            if x is None:
                continue
            if (corr.get(k) or {}).get(c) is not None:
                x = corr[k][c]
            fila[c] = x
        vals[i] = fila

    def indice(c, v):
        """posición continua en la escala (0 = limpio, 20 por cada nivel)"""
        lims = [0] + EAQI[c]
        for j in range(1, len(lims)):
            if v < lims[j]:
                return 20 * (j - 1 + (v - lims[j - 1]) / (lims[j] - lims[j - 1]))
        return 100.0

    horas = []
    for i in range(idx_ahora, min(len(tiempos), idx_ahora + 72)):
        k = tiempos[i]
        fila = {"t": k}
        ev = {}
        for c in CONT:
            if vals[i].get(c) is None:
                continue
            fila[c] = round(vals[i][c], 1)
            if c in ("pm10", "pm25"):
                serie = [vals[j][c] for j in range(i - 23, i + 1) if j in vals and vals[j].get(c) is not None]
                ev[c] = sum(serie) / len(serie)
            else:
                ev[c] = vals[i][c]
        if ev:
            ix = {c: indice(c, v) for c, v in ev.items()}
            fila["main"] = max(ix, key=ix.get)
            fila["idx"] = round(min(100.0, ix[fila["main"]]), 1)
            fila["lvl"] = max(nivel(c, v) for c, v in ev.items())
        else:
            fila["lvl"] = None
            fila["main"] = None
        fila["dust"] = h["dust"][i]
        horas.append(fila)
    dias = {}
    for i, k in enumerate(tiempos):
        d = datetime.fromisoformat(h["time"][i]).replace(tzinfo=timezone.utc).astimezone(TZ).date().isoformat()
        if d < loc.date().isoformat():
            continue
        e = dias.setdefault(d, {"date": d, "dust": 0.0, "pollen": {}})
        if h["dust"][i] is not None:
            e["dust"] = max(e["dust"], h["dust"][i])
        for p, nom in POLEN.items():
            v = h.get(p, [None] * len(tiempos))[i]
            if v is not None:
                e["pollen"][p] = max(e["pollen"].get(p, 0.0), v)
    for e in dias.values():
        e["lvl"] = max([x["lvl"] for x in horas if x["t"] >= e["date"] and x["lvl"] is not None and
                        datetime.fromisoformat(x["t"].replace("Z", "+00:00")).astimezone(TZ).date().isoformat() == e["date"]] or [None]) if horas else None
        lv = 0; quien = None
        for p, v in e["pollen"].items():
            l = 2 if v >= POLEN_UMBRAL[p][1] else (1 if v >= POLEN_UMBRAL[p][0] else 0)
            if l > lv or (l == lv and quien is None and v > 0):
                lv, quien = l, p
        e["pollen_lvl"] = lv
        e["pollen_main"] = POLEN.get(quien) if lv else None
        e["pollen"] = {POLEN[p]: round(v, 1) for p, v in e["pollen"].items()}
        e["dust"] = round(e["dust"], 1)
    ultimo = max(M) if M else None
    res = {"updated": ahora.replace(microsecond=0).isoformat(), "dia": loc.date().isoformat(),
           "now": horas[0] if horas else None, "hours": horas, "days": [dias[d] for d in sorted(dias)][:4],
           "levels": NIVEL, "ia": ia, "corrected": sorted({c for v in corr.values() for c in v}),
           "corr": {k: v for k, v in corr.items() if k >= tiempos[idx_ahora]},
           "station": "Vila-seca (IES Vila-seca)", "measured_last": {"t": ultimo, **M[ultimo]} if ultimo else None,
           "source": "CAMS (Copernicus) vía Open-Meteo · medido: XVPCA, Generalitat de Catalunya"}
    # si hoy no se ha reentrenado, se conserva la corrección de la última vez (se vuelve a aplicar mañana)
    guardar(OUT, res, compacto=False)
    print("Aire ahora:", res["now"], "· corregidos:", res["corrected"])


if __name__ == "__main__":
    main()
