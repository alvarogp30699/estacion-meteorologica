#!/usr/bin/env python3
"""Corrección estadística de la previsión (MOS, «Model Output Statistics») → mos.json

Aprende, con lo que midió la estación de AEMET (historial.json) y lo que preveían el día antes cuatro
modelos (archivo «previous runs» de Open-Meteo), cómo fallan los modelos aquí, y corrige la máxima y la
mínima de los próximos días combinando los cuatro. Se reentrena una vez al día (desde las 5:00).
Solo se usa si en la prueba con los últimos 60 días mejora al mejor modelo por separado.
Python puro (sin numpy): regresión lineal con regularización (ridge).
"""
import json, math, os, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LAT = os.environ.get("LAT", "41.0765")
LON = os.environ.get("LON", "1.1414")
TZ = ZoneInfo("Europe/Madrid")
OUT = "mos.json"
MODELOS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "meteofrance_seamless"]
NOMBRE = {"ecmwf_ifs025": "ECMWF (europeo)", "gfs_seamless": "GFS (EE. UU.)", "icon_seamless": "ICON (alemán)",
          "meteofrance_seamless": "Météo-France"}
PRUEBA = 60      # días finales que se reservan para comprobar si mejora
LAMBDA = 3.0     # regularización


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def horarias(base, variables, extra):
    q = {"latitude": LAT, "longitude": LON, "hourly": ",".join(variables), "models": ",".join(MODELOS),
         "timezone": "Europe/Madrid"}
    q.update(extra)
    return get(base + "?" + urllib.parse.urlencode(q))["hourly"]


def por_hora(h, sufijo):
    """{hora UTC 'YYYY-MM-DDTHH:00Z': {"t": [por modelo], "w": [...], "c": media nubes}} desde horas locales."""
    out = {}
    for i, t in enumerate(h["time"]):
        utc = datetime.fromisoformat(t).replace(tzinfo=TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        tt, ww, cc, pp, gg, hr, pr, cp, uu, vv = [], [], [], [], [], [], [], [], [], []
        for m in MODELOS:
            def v_(n):
                arr = h.get(n + sufijo + "_" + m)
                return arr[i] if arr else None
            a, w, c, p, g = v_("temperature_2m"), v_("wind_speed_10m"), v_("cloud_cover"), v_("precipitation"), v_("wind_gusts_10m")
            tt.append(a); ww.append(w); pp.append(p); gg.append(g)
            if c is not None: cc.append(c)
            for n, lst in (("relative_humidity_2m", hr), ("pressure_msl", pr), ("cape", cp)):
                x = v_(n)
                if x is not None: lst.append(x)
            dr = v_("wind_direction_10m")
            if dr is not None and w is not None:
                uu.append(w * math.sin(math.radians(dr))); vv.append(w * math.cos(math.radians(dr)))
        med = lambda l, d: sum(l) / len(l) if l else d
        if sum(1 for x in tt if x is not None) >= 2:
            out[utc] = {"t": tt, "w": ww, "p": pp, "g": gg, "c": med(cc, 50.0), "loc": t,
                        "x": [med(hr, 70.0), med(pr, 1015.0), 0.0, med(cp, 0.0), med(uu, 0.0), med(vv, 0.0)]}
    return out


def rasgos_hora(k, e, que):
    vals = {"temp": e["t"], "wind": e["w"], "gust": e.get("g"), "rain": e.get("p")}[que]
    if not vals:
        return None
    ok = [v for v in vals if v is not None]
    if len(ok) < 2:
        return None
    media = sum(ok) / len(ok)
    x = [v if v is not None else media for v in vals]
    hora = int(e["loc"][11:13]); doy = date.fromisoformat(e["loc"][:10]).timetuple().tm_yday
    wm = [v for v in e["w"] if v is not None]
    if que == "rain":
        x = [math.log1p(max(0.0, v)) for v in x] + [sum(1 for v in ok if v >= 0.1) / len(ok)]
    x += [e["c"], sum(wm) / len(wm) if wm else 10.0, math.sin(2 * math.pi * hora / 24), math.cos(2 * math.pi * hora / 24),
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + list(e.get("x") or [70.0, 1015.0, 0.0, 0.0, 0.0, 0.0])
    return x + sinop(e["loc"][:10])


def por_dia(h, sufijo):
    """{fecha: {modelo: {"max","min","nub","vto"}}} a partir de las series horarias."""
    out = {}
    for i, t in enumerate(h["time"]):
        d = t[:10]
        for m in MODELOS:
            tt = h.get("temperature_2m" + sufijo + "_" + m)
            if not tt or tt[i] is None:
                continue
            e = out.setdefault(d, {}).setdefault(m, {"t": [], "c": [], "w": [], "p": [], "g": [], "u": [], "v": [], "hr": [], "pr": [], "cp": []})
            for n, k2 in (("relative_humidity_2m", "hr"), ("pressure_msl", "pr"), ("cape", "cp")):
                arr = h.get(n + sufijo + "_" + m)
                if arr and arr[i] is not None: e[k2].append(arr[i])
            e["t"].append(tt[i])
            c = h.get("cloud_cover" + sufijo + "_" + m); w = h.get("wind_speed_10m" + sufijo + "_" + m)
            p = h.get("precipitation" + sufijo + "_" + m); g = h.get("wind_gusts_10m" + sufijo + "_" + m)
            dr = h.get("wind_direction_10m" + sufijo + "_" + m)
            if c and c[i] is not None: e["c"].append(c[i])
            if w and w[i] is not None: e["w"].append(w[i])
            if p and p[i] is not None: e["p"].append(p[i])
            if g and g[i] is not None: e["g"].append(g[i])
            if dr and dr[i] is not None and w and w[i] is not None:
                e["u"].append(w[i] * math.sin(math.radians(dr[i]))); e["v"].append(w[i] * math.cos(math.radians(dr[i])))
    res = {}
    for d, ms in out.items():
        for m, e in ms.items():
            if len(e["t"]) >= 20:
                res.setdefault(d, {})[m] = {"max": max(e["t"]), "min": min(e["t"]),
                                            "nub": sum(e["c"]) / len(e["c"]) if e["c"] else None,
                                            "vto": sum(e["w"]) / len(e["w"]) if e["w"] else None,
                                            "vmax": max(e["w"]) if e["w"] else None,
                                            "lluvia": sum(e["p"]) if len(e["p"]) >= 20 else None,
                                            "racha": max(e["g"]) if e["g"] else None,
                                            "u": sum(e["u"]) / len(e["u"]) if e["u"] else None,
                                            "v": sum(e["v"]) / len(e["v"]) if e["v"] else None,
                                            "hr": sum(e["hr"]) / len(e["hr"]) if e["hr"] else None,
                                            "pr": sum(e["pr"]) / len(e["pr"]) if e["pr"] else None,
                                            "dp": e["pr"][-1] - e["pr"][0] if len(e["pr"]) >= 2 else None,
                                            "cape": max(e["cp"]) if e["cp"] else None}
    return res


_SIN = None


def sinop(d):
    """Situación sinóptica del día (borrascas, masa de aire, DANAs): lo previsto el día antes si está en el
    archivo; si no (días futuros), la previsión actual. Siempre 6 valores (ceros si no hay)."""
    global _SIN
    if _SIN is None:
        try:
            import sinoptico as _s
            _SIN = (_s, _s.cargar())
        except Exception:
            _SIN = (None, {})
    mod, S = _SIN
    r = mod.rasgos(S, d[:10], 1) if mod and S else None
    return r if r else [0.0] * 6


def extras(dia):
    """Humedad, presión, tendencia de la presión, inestabilidad (CAPE) y viento medio (componentes): media de los modelos."""
    out = []
    for k, defecto in (("hr", 70.0), ("pr", 1015.0), ("dp", 0.0), ("cape", 0.0), ("u", 0.0), ("v", 0.0)):
        vs = [dia[m][k] for m in dia if dia[m].get(k) is not None]
        out.append(sum(vs) / len(vs) if vs else defecto)
    return out


REGIMENES = ("terral", "levante", "calma", "sur")


def regimen(dia):
    """Situación del día según el viento medio que prevén los modelos:
    terral/mestral (del NO-N, seco), levante (del E-NE), calma (poco viento: marinada de día, inversión de noche), sur."""
    us = [dia[m]["u"] for m in dia if dia[m].get("u") is not None]
    vs = [dia[m]["v"] for m in dia if dia[m].get("v") is not None]
    if not us:
        return "calma"
    u, v = sum(us) / len(us), sum(vs) / len(vs)
    vel = math.hypot(u, v)
    dr = (math.degrees(math.atan2(u, v)) + 360) % 360
    if vel < 7:
        return "calma"
    if dr >= 270 or dr <= 20:
        return "terral"
    if 30 <= dr <= 140:
        return "levante"
    return "sur"


def rasgos(d, dia, que):
    """Vector de entrada: valor de cada modelo (si falta, la media de los demás), nubes, viento y época del año."""
    vals = {m: dia[m][que] for m in MODELOS if m in dia}
    if len(vals) < 2:
        return None
    media = sum(vals.values()) / len(vals)
    x = [vals.get(m, media) for m in MODELOS]
    nubs = [dia[m]["nub"] for m in dia if dia[m]["nub"] is not None]
    vtos = [dia[m]["vto"] for m in dia if dia[m]["vto"] is not None]
    doy = date.fromisoformat(d).timetuple().tm_yday
    mods = list(x)
    x += [sum(nubs) / len(nubs) if nubs else 50.0, sum(vtos) / len(vtos) if vtos else 10.0,
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + extras(dia)
    # situación (terral, levante, calma) y peso de cada modelo según la situación
    r = regimen(dia)
    ind = [1.0 if r == g else 0.0 for g in REGIMENES[:3]]
    x += ind + [m_ * ind[0] for m_ in mods] + [m_ * ind[1] for m_ in mods] + [m_ * ind[2] for m_ in mods]
    return x + sinop(d)


def rasgos_lluvia(d, dia):
    ps = [dia[m]["lluvia"] for m in MODELOS if m in dia and dia[m].get("lluvia") is not None]
    if len(ps) < 2:
        return None
    media = sum(ps) / len(ps)
    x = [math.log1p(dia[m]["lluvia"]) if m in dia and dia[m].get("lluvia") is not None else math.log1p(media) for m in MODELOS]
    nubs = [dia[m]["nub"] for m in dia if dia[m].get("nub") is not None]
    doy = date.fromisoformat(d).timetuple().tm_yday
    x += [sum(1 for p in ps if p >= 1) / len(ps), sum(nubs) / len(nubs) if nubs else 50.0,
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + extras(dia)
    return x + sinop(d)


def rasgos_racha(d, dia):
    gs = {m: dia[m]["racha"] for m in MODELOS if m in dia and dia[m].get("racha") is not None}
    if len(gs) < 2:
        return None
    media = sum(gs.values()) / len(gs)
    x = [gs.get(m, media) for m in MODELOS]
    vs = [dia[m]["vmax"] for m in dia if dia[m].get("vmax") is not None]
    us = [dia[m]["u"] for m in dia if dia[m].get("u") is not None]
    ws = [dia[m]["v"] for m in dia if dia[m].get("v") is not None]
    doy = date.fromisoformat(d).timetuple().tm_yday
    x += [sum(vs) / len(vs) if vs else media / 1.6, sum(us) / len(us) if us else 0.0, sum(ws) / len(ws) if ws else 0.0,
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + extras(dia)
    return x + sinop(d)


def logistica(X, y, iters=600, lr=0.3, l2=0.01):
    """Regresión logística (descenso de gradiente) con variables tipificadas; devuelve la probabilidad."""
    n, k = len(X), len(X[0])
    mu = [sum(r[j] for r in X) / n for j in range(k)]
    sd = [max(1e-6, math.sqrt(sum((r[j] - mu[j]) ** 2 for r in X) / n)) for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in X]
    w = [0.0] * k; b = 0.0
    for _ in range(iters):
        gw = [0.0] * k; gb = 0.0
        for zi, yi in zip(Z, y):
            p = 1 / (1 + math.exp(-max(-30, min(30, b + sum(a * c for a, c in zip(w, zi))))))
            e = p - yi; gb += e
            for j in range(k):
                gw[j] += e * zi[j]
        b -= lr * gb / n
        w = [w[j] - lr * (gw[j] / n + l2 * w[j]) for j in range(k)]
    return lambda x: 1 / (1 + math.exp(-max(-30, min(30, b + sum(w[j] * (x[j] - mu[j]) / sd[j] for j in range(k))))))


def ajustar(X, y, pw=None):
    """Ridge con variables tipificadas (y pesos por fila, opcionales); devuelve una función de predicción."""
    n, k = len(X), len(X[0])
    pw = pw or [1.0] * n
    sw = sum(pw)
    mu = [sum(r[j] for r in X) / n for j in range(k)]
    sd = [max(1e-6, math.sqrt(sum((r[j] - mu[j]) ** 2 for r in X) / n)) for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in X]
    ym = sum(p * v for p, v in zip(pw, y)) / sw
    esc = n / sw
    A = [[esc * sum(pw[i] * Z[i][a] * Z[i][b] for i in range(n)) + (LAMBDA if a == b else 0) for b in range(k)] for a in range(k)]
    v = [esc * sum(pw[i] * Z[i][a] * (y[i] - ym) for i in range(n)) for a in range(k)]
    # eliminación de Gauss
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(A[r][c]))
        A[c], A[p] = A[p], A[c]; v[c], v[p] = v[p], v[c]
        for r in range(c + 1, k):
            f = A[r][c] / A[c][c]
            for cc in range(c, k):
                A[r][cc] -= f * A[c][cc]
            v[r] -= f * v[c]
    w = [0.0] * k
    for c in range(k - 1, -1, -1):
        w[c] = (v[c] - sum(A[c][cc] * w[cc] for cc in range(c + 1, k))) / A[c][c]
    return lambda x: ym + sum(w[j] * (x[j] - mu[j]) / sd[j] for j in range(k))


_SK = None


def sklearn():
    """scikit-learn si está o se puede instalar; si no, None (se usan solo las regresiones)."""
    global _SK
    if _SK is None:
        try:
            import sklearn.ensemble  # noqa
            _SK = sklearn.ensemble
        except Exception:
            import subprocess, sys, site, importlib
            for extra in (["--user"], ["--break-system-packages"], ["--user", "--break-system-packages"], []):
                r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet"] + extra + ["scikit-learn"],
                                   capture_output=True, text=True, timeout=240)
                print("pip", " ".join(extra) or "(sin opciones)", "→", r.returncode, (r.stderr or "")[-200:].strip())
                if r.returncode == 0:
                    break
            try:
                sys.path.append(site.getusersitepackages())
                importlib.invalidate_caches()
            except Exception:
                pass
            try:
                import sklearn.ensemble  # noqa
                _SK = sklearn.ensemble
            except Exception as e:
                print("Sin scikit-learn:", e)
                _SK = False
    return _SK or None


VIDA_MEDIA = 365.0  # días: lo de hace un año pesa la mitad que lo de ayer (los modelos cambian de versión)


def pesos(filas):
    """peso de cada fila según su antigüedad (la clave de la fila empieza por la fecha)."""
    hoy_ = date.today()
    out = []
    for r in filas:
        try:
            edad = (hoy_ - date.fromisoformat(str(r[0])[:10])).days
            out.append(0.5 ** (max(0, edad) / VIDA_MEDIA))
        except Exception:
            out.append(1.0)
    return out


def elegir(ent, pru, todas, clf=False):
    """Prueba regresión, árboles de decisión (gradient boosting) y la media de los dos; devuelve
    (predicción con todos los datos, método, error en la prueba). Los días recientes pesan más."""
    Xe, ye = [r[1] for r in ent], [r[2] for r in ent]
    we, wt = pesos(ent), pesos(todas)
    Xp, yp = [r[1] for r in pru], [r[2] for r in pru]
    err = (lambda pr: float(sum((float(a) - b) ** 2 for a, b in zip(pr, yp)) / len(yp))) if clf else (lambda pr: float(mae([float(v) for v in pr], yp)))
    lin = logistica(Xe, ye) if clf else ajustar(Xe, ye, we)
    p_lin = [lin(x) for x in Xp]
    cand = {"regresión": err(p_lin)}
    sk = sklearn()
    p_arb = None
    if sk and len(ent) >= 150:
        try:
            if clf:
                m = sk.HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20, l2_regularization=1.0)
                m.fit(Xe, ye, sample_weight=we); p_arb = list(m.predict_proba(Xp)[:, 1]) if len(set(ye)) > 1 else None
            else:
                m = sk.HistGradientBoostingRegressor(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20, l2_regularization=1.0)
                m.fit(Xe, ye, sample_weight=we); p_arb = list(m.predict(Xp))
        except Exception as e:
            print("Árboles fallaron:", e)
        if p_arb is not None:
            cand["árboles"] = err(p_arb)
            cand["media"] = err([(a + b) / 2 for a, b in zip(p_lin, p_arb)])
    metodo = min(cand, key=cand.get)
    X, y = [r[1] for r in todas], [r[2] for r in todas]
    f_lin = (logistica(X, y) if clf else ajustar(X, y, wt)) if metodo != "árboles" else None
    f_arb = None
    if metodo != "regresión":
        m = (sk.HistGradientBoostingClassifier if clf else sk.HistGradientBoostingRegressor)(
            max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20, l2_regularization=1.0)
        m.fit(X, y, sample_weight=wt)
        f_arb = (lambda x: float(m.predict_proba([x])[0][1])) if clf else (lambda x: float(m.predict([x])[0]))
    if metodo == "regresión":
        f = f_lin
    elif metodo == "árboles":
        f = f_arb
    else:
        f = lambda x: (f_lin(x) + f_arb(x)) / 2
    return f, metodo, float(cand[metodo]), {k: round(float(v), 3) for k, v in cand.items()}


def mae(a, b):
    return sum(abs(p - q) for p, q in zip(a, b)) / len(a)


def _xa():
    """¿hay ya historia de Tarragona de los datos abiertos?"""
    try:
        return len(json.load(open(os.path.join("datos", "dias_xema.json"), encoding="utf-8")).get("XE") or {}) >= 60
    except Exception:
        return False


def main():
    ahora = datetime.now(timezone.utc)
    loc = ahora.astimezone(TZ)
    try:
        prev = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        prev = {}
    # también se reentrena al momento si la versión guardada no tiene aún lluvia y rachas
    try:
        _bo = json.load(open(os.path.join("datos", "horas_boya.json"), encoding="utf-8")).get("_relleno")
    except Exception:
        _bo = False
    forzar = (_bo and ((prev.get("sea") or {}).get("sst") or {}).get("days", 0) < 30) or os.environ.get("MOS_FORZAR") == "1" or (_xa() and not prev.get("xa")) or "rain" not in prev or "hsalou" not in prev or prev.get("sin") != 2 or "gust" not in prev or "method" not in ((prev.get("metrics") or {}).get("max") or {})
    if not forzar and prev.get("trainedOn") == loc.date().isoformat():
        print("MOS ya entrenado hoy")
        return
    if not forzar and loc.hour < 5:
        print("MOS: se entrena a partir de las 5:00")
        return

    global T0
    T0 = __import__("time").time()
    H = json.load(open("historial.json", encoding="utf-8"))
    obs = {d: v for d, v in H["days"].items()
           if v.get("tmax") is not None and v.get("tmin") is not None and (v.get("src") == "aemet" or (v.get("n") or 0) >= 22)}
    estacion, archivo = H.get("station"), "aemet"
    reus = obs
    # máximas y mínimas de Meteocat (Tarragona, más cerca de casa): cuando haya bastantes, cada noche se
    # prueba aprender con Reus o con Tarragona y se queda la que mejor acierte lo medido en Tarragona
    td = {}
    DXA_N = 0
    try:
        X = json.load(open("xema.json", encoding="utf-8"))
        td = {d: v for d, v in (X.get("tdays") or {}).items() if d < loc.date().isoformat() and v.get("tmax") is not None}
        # historia de los datos abiertos de Meteocat (desde 2025, sin gastar consultas)
        try:
            DXA = json.load(open(os.path.join("datos", "dias_xema.json"), encoding="utf-8"))
        except Exception:
            DXA = {}
        DXA_N = len(DXA.get("XE") or {})
        for d, v in (DXA.get("XE") or {}).items():
            if d < loc.date().isoformat() and v.get("tmax") is not None:
                td.setdefault(d, v)
        print("IA: Meteocat tiene", len(td), "días de máx/mín")
        # Salou queda entre Tarragona y Cambrils: si hay días de las dos, se usa la media como «Salou»
        try:
            O = json.load(open(os.path.join("datos", "meteocat_otras.json"), encoding="utf-8"))
            cam = dict((DXA.get("U6") or {}))
            cam.update((O.get("U6") or {}).get("tdays") or {})
            cam = {d: v for d, v in cam.items() if d < loc.date().isoformat() and v.get("tmax") is not None}
            comunes = [d for d in td if d in cam]
            if len(comunes) >= 60:
                td = {d: {"tmax": round((td[d]["tmax"] + cam[d]["tmax"]) / 2, 1), "tmin": round((td[d]["tmin"] + cam[d]["tmin"]) / 2, 1)} for d in comunes}
                X = dict(X, station="Salou (media de Tarragona y Cambrils)")
                print("IA: se usa la media de Tarragona y Cambrils (", len(td), "días )")
            else:
                print("IA: Cambrils tiene", len(cam), "días en común con Tarragona; hacen falta 60 para usar la media")
        except Exception as e2:
            print("Sin Cambrils:", e2)
    except Exception as e:
        X = {}
        print("Sin días de Meteocat:", e)

    # 1) lo que preveían los modelos el día antes, desde que hay archivo (por tramos de ~4 meses)
    ini = max(date(2025, 1, 1), min(date.fromisoformat(d) for d in obs))
    fin = loc.date() - timedelta(days=1)
    BASE_VARS = ["temperature_2m", "cloud_cover", "wind_speed_10m", "precipitation", "wind_gusts_10m", "wind_direction_10m",
                 "relative_humidity_2m", "pressure_msl", "cape"]
    variables = [v + "_previous_day1" for v in BASE_VARS]
    # caché en datos/: cada noche solo se descargan los días nuevos (y se rehacen los 3 últimos)
    CACHE = os.path.join("datos", "prevision_archivo.json")
    try:
        C = json.load(open(CACHE, encoding="utf-8"))
        if C.get("vars") != variables:
            C = {}
    except Exception:
        C = {}
    prevision = C.get("dias") or {}
    prev_h = C.get("horas") or {}
    rehacer = _xa() and not prev.get("xa")
    if rehacer:
        print("Historia nueva de Meteocat: se vuelve a descargar el archivo horario de previsiones")
    if prevision and not rehacer:
        ini = max(ini, date.fromisoformat(max(prevision)) - timedelta(days=3))
    a = ini
    while a <= fin:
        b = min(a + timedelta(days=90), fin)
        for intento in (1, 2):
            try:
                h = horarias("https://previous-runs-api.open-meteo.com/v1/forecast", variables,
                             {"start_date": a.isoformat(), "end_date": b.isoformat()})
                print("Archivo de previsiones", a, b, "descargado", round(__import__("time").time() - T0), "s")
                prevision.update(por_dia(h, "_previous_day1"))
                prev_h.update(por_hora(h, "_previous_day1"))
                break
            except Exception as e:
                print("Fallo del archivo de previsiones", a, b, "(intento %d):" % intento, e)
                if "400" in str(e) and "cape_previous_day1" in variables:  # si el archivo no tiene CAPE, se sigue sin él
                    variables.remove("cape_previous_day1"); BASE_VARS.remove("cape")
        a = b + timedelta(days=1)
    # se guardan las horas solo de los últimos 400 días (son las que sirven para la IA por horas)
    lim_h = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:00Z")
    utiles = set()
    for f in ("horas_aemet.json", "horas_meteocat.json"):
        try:
            utiles.update(json.load(open(os.path.join("datos", f), encoding="utf-8")).keys())
        except Exception:
            pass
    # solo se guardan las horas en las que hay algo medido con lo que comparar
    prev_h_guardar = {k: v for k, v in prev_h.items() if k >= lim_h and k in utiles}
    os.makedirs("datos", exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as fo:
        json.dump({"vars": variables, "dias": {d: {m: {k2: (round(v2, 2) if isinstance(v2, float) else v2) for k2, v2 in mv.items()} for m, mv in dv.items()} for d, dv in prevision.items()},
                   "horas": prev_h_guardar}, fo, separators=(",", ":"))
    dias = sorted(d for d in prevision if d in obs)
    print("Días para aprender:", len(dias), "de", len(obs), "medidos")
    if len(dias) < 120:
        print("Pocos días para entrenar; no se genera corrección")
        return

    res = {"station": estacion, "trainedOn": loc.date().isoformat(), "n": len(dias), "xa": bool(DXA_N),
           "models": [NOMBRE[m] for m in MODELOS], "metrics": {}, "days": []}
    modelos_finales = {}

    def filas_de(o, lista, que):
        fs = [(d, rasgos(d, prevision[d], que), o[d]["t" + que]) for d in lista if d in prevision and d in o]
        return [f for f in fs if f[1] is not None]

    def evaluar(f, pru):
        real = [r[2] for r in pru]
        return mae([f(r[1]) for r in pru], real)

    # ¿con qué estación se aprende? (solo se compara cuando Tarragona tiene al menos 60 días)
    dias_t = sorted(d for d in td if d in prevision)
    opciones = {"Reus": (reus, H.get("station"), "aemet")}
    if len(dias_t) >= 60:
        nt = min(PRUEBA, len(dias_t) // 3)
        prueba_t, antes_t = dias_t[-nt:], dias_t[:-nt]
        puntos = {}
        cerca = "Salou" if "media" in str(X.get("station")) else "Tarragona"
        for nombre, o in (("Reus", reus), (cerca, td)):
            if nombre != "Reus" and len(antes_t) < 90:
                continue
            ent_d = [d for d in sorted(o) if d < prueba_t[0]]
            err = 0
            for que in ("max", "min"):
                ent = filas_de(o, ent_d, que)
                if len(ent) < 60:
                    err = None
                    break
                err += evaluar(ajustar([r[1] for r in ent], [r[2] for r in ent]), filas_de(td, prueba_t, que))
            if err is not None:
                puntos[nombre] = round(err / 2, 2)
        print("IA: error medio en Tarragona (últimos", nt, "días) aprendiendo con:", puntos)
        res["compare"] = {"test_days": nt, "error": puntos, "target": X.get("station")}
        if cerca in puntos and puntos[cerca] < puntos.get("Reus", 99):
            opciones = {cerca: (td, X.get("station"), "meteocat")}
    _, (obs, estacion, archivo) = list(opciones.items())[0]
    res["station"] = estacion
    dias = sorted(d for d in prevision if d in obs)
    res["n"] = len(dias)
    # objetivo de la prueba final: lo medido en Tarragona si hay suficiente, si no la propia estación
    for que in ("max", "min"):
        filas = filas_de(obs, dias, que)
        if len(dias_t) >= 60:
            nt = min(PRUEBA, len(dias_t) // 3)
            pru = filas_de(td, dias_t[-nt:], que)
            ent = [r for r in filas if r[0] < dias_t[-nt]]
        else:
            ent, pru = filas[:-PRUEBA], filas[-PRUEBA:]
        f_fin, metodo, _, cands = elegir(ent, pru, filas)
        # para medir el acierto con datos que no ha visto, el mismo método entrenado sin la prueba
        f, _, _, _ = elegir(ent, pru, ent)
        real = [r[2] for r in pru]
        mos = [f(r[1]) for r in pru]
        crudo = {m: mae([r[1][i] for r in pru], real) for i, m in enumerate(MODELOS)}
        media = mae([sum(r[1][:len(MODELOS)]) / len(MODELOS) for r in pru], real)
        mejor = min(crudo, key=crudo.get)
        res["metrics"][que] = {"method": metodo, "methods": cands, "mae_mos": round(mae(mos, real), 2), "mae_best": round(crudo[mejor], 2),
                               "best": NOMBRE[mejor], "mae_mean": round(media, 2),
                               "mae_models": {NOMBRE[m]: round(v, 2) for m, v in crudo.items()},
                               "bias_mos": round(sum(p - q for p, q in zip(mos, real)) / len(real), 2),
                               "test_days": len(pru)}
        # acierto por situación (qué modelo va mejor con terral, levante, calma...)
        regs = {}
        for r_, p_ in zip(pru, mos):
            g = regimen(prevision[r_[0]])
            e = regs.setdefault(g, {"n": 0, "ia": 0.0, "m": {m: 0.0 for m in MODELOS}})
            e["n"] += 1; e["ia"] += abs(p_ - r_[2])
            for i, m in enumerate(MODELOS):
                e["m"][m] += abs(r_[1][i] - r_[2])
        res["metrics"][que]["regimes"] = {g: {"days": e["n"], "mae_ia": round(e["ia"] / e["n"], 2),
                                              "best": NOMBRE[min(e["m"], key=e["m"].get)], "mae_best": round(min(e["m"].values()) / e["n"], 2)}
                                          for g, e in regs.items() if e["n"] >= 3}
        print(que, res["metrics"][que])
        modelos_finales[que] = f_fin  # con todos los datos
    res["use"] = all(res["metrics"][q]["mae_mos"] < res["metrics"][q]["mae_best"] for q in ("max", "min"))

    # IA por horas (temperatura y viento) cuando el archivo horario tenga al menos 30 días
    horas_mod = {}
    try:
        A = json.load(open(os.path.join("datos", "horas_%s.json" % archivo), encoding="utf-8"))
    except Exception:
        A = {}
    try:
        AM = json.load(open(os.path.join("datos", "horas_meteocat.json"), encoding="utf-8"))
    except Exception:
        AM = {}
    # Salou: por horas también se aprende con la media de Tarragona y Cambrils (como la máxima y la mínima)
    if archivo == "meteocat" and "media" in str(estacion):
        try:
            AC = json.load(open(os.path.join("datos", "horas_cambrils.json"), encoding="utf-8"))
            A2, nm = {}, 0
            for k, v in A.items():
                c = AC.get(k)
                if c:
                    w = dict(v)
                    for campo in ("temp", "wind", "gust"):
                        if v.get(campo) is not None and c.get(campo) is not None:
                            w[campo] = round((v[campo] + c[campo]) / 2, 2)
                    A2[k] = w; nm += 1
            if nm >= 24 * 60:
                A = A2
                res["hsalou"] = nm
                print("IA por horas: se aprende con la media de Tarragona y Cambrils (", nm, "horas )")
        except Exception as e:
            print("IA por horas: sin Cambrils:", e)
    res.setdefault("hsalou", 0)
    res["sin"] = 2
    res["hourly"] = {"pairs": 0, "need": 24 * 30}
    # la lluvia por horas, siempre de Meteocat (el pluviómetro de Reus no registra)
    for que, campo, fuente in (("temp", "temp", A), ("wind", "wind", A), ("gust", "gust", A), ("rain", "rain", AM)):
        filas = []
        for k in sorted(fuente):
            if k in prev_h and fuente[k].get(campo) is not None:
                x = rasgos_hora(k, prev_h[k], que)
                if x is not None:
                    y = fuente[k][campo]
                    filas.append((k, x, (1 if y >= 0.2 else 0) if que == "rain" else y))
        if que != "rain":
            res["hourly"]["pairs"] = max(res["hourly"]["pairs"], len(filas))
        lluviosas = sum(r[2] for r in filas) if que == "rain" else 0
        if len(filas) < 24 * 30 or (que == "rain" and lluviosas < 40):
            if que == "rain":
                res["hourly"]["rain_hours"] = lluviosas
            continue
        nprueba = min(24 * 30 if que == "rain" else 24 * 14, len(filas) // 4)
        ent, pru = filas[:-nprueba], filas[-nprueba:]
        clf = que == "rain"
        f_fin, metodo, e_ia, cands = elegir(ent, pru, filas, clf=clf)
        if clf:
            base = sum((r[1][len(MODELOS)] - r[2]) ** 2 for r in pru) / len(pru)  # fracción de modelos que dan lluvia
            mejor = "modelos"
        else:
            crudo = {m: mae([r[1][i] for r in pru], [r[2] for r in pru]) for i, m in enumerate(MODELOS)}
            mejor = min(crudo, key=crudo.get); base = crudo[mejor]; mejor = NOMBRE[mejor]
        res["hourly"][que] = {"mae_mos": round(e_ia, 3 if clf else 2), "mae_best": round(base, 3 if clf else 2), "best": mejor,
                              "method": metodo, "test_hours": len(pru), "use": e_ia < base}
        print("Horas", que, res["hourly"][que])
        if e_ia < base:
            horas_mod[que] = f_fin

    # Cuánto dura el error del modelo: si ahora la estación mide X° más que el modelo, ¿cuánto de esa
    # diferencia sigue dentro de 1, 2… 12 horas? Se aprende por separado con calma y con viento.
    try:
        def err(k):
            o = A.get(k); e = prev_h.get(k)
            if not o or o.get("temp") is None or not e:
                return None
            ts = [v for v in e["t"] if v is not None]
            return o["temp"] - sum(ts) / len(ts) if ts else None
        claves = sorted(k for k in A if k in prev_h)
        muestras = []  # (clave, régimen, e0, [e1..e12])
        for k in claves:
            t0 = datetime.fromisoformat(k.replace("Z", "+00:00"))
            e0s = [err((t0 - timedelta(hours=j)).strftime("%Y-%m-%dT%H:00Z")) for j in range(3)]
            e0s = [x for x in e0s if x is not None]
            if len(e0s) < 2:
                continue
            e0 = sum(e0s) / len(e0s)
            w0 = A[k].get("wind")
            futs = [err((t0 + timedelta(hours=L)).strftime("%Y-%m-%dT%H:00Z")) for L in range(1, 13)]
            muestras.append((k, "calm" if (w0 is None or w0 < 10) else "wind", e0, futs))
        res["persist"] = {"samples": len(muestras), "need": 24 * 30}
        if len(muestras) >= 24 * 30:
            npr = 24 * 14
            ent, pru = muestras[:-npr], muestras[-npr:]
            def coefs(lista):
                c = {}
                for reg in ("calm", "wind"):
                    fila = []
                    for L in range(12):
                        num = sum(m[2] * m[3][L] for m in lista if m[1] == reg and m[3][L] is not None)
                        den = sum(m[2] * m[2] for m in lista if m[1] == reg and m[3][L] is not None)
                        fila.append(round(max(0.0, min(1.2, num / den)), 2) if den > 1 else round(max(0.0, 1 - (L + 1) / 12), 2))
                    c[reg] = fila
                return c
            ce = coefs(ent)
            e_ia, e_reg, n_ = 0.0, 0.0, 0
            for m in pru:
                for L in range(12):
                    if m[3][L] is None:
                        continue
                    e_ia += abs(m[3][L] - ce[m[1]][L] * m[2]); e_reg += abs(m[3][L] - max(0, 1 - (L + 1) / 12) * m[2]); n_ += 1
            if n_:
                res["persist"].update(coefs(muestras))
                res["persist"].update({"mae_ia": round(e_ia / n_, 2), "mae_rule": round(e_reg / n_, 2), "use": e_ia < e_reg})
                print("Persistencia del error:", res["persist"])
    except Exception as e:
        print("Persistencia falló:", e)

    # IA del mar: olas y temperatura del agua de la previsión frente a lo que midió la boya de Tarragona
    try:
        BO = json.load(open(os.path.join("datos", "horas_boya.json"), encoding="utf-8"))
        MP = json.load(open(os.path.join("datos", "mar_prevision.json"), encoding="utf-8"))
        def rasgos_mar(k, f, lead, var):
            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
            doy = t.timetuple().tm_yday
            x = [f[var], lead, math.sin(2 * math.pi * t.hour / 24), math.cos(2 * math.pi * t.hour / 24),
                 math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)]
            if var == "wh":
                dr = f.get("wdir")
                x += [math.sin(math.radians(dr)) if dr is not None else 0.0, math.cos(math.radians(dr)) if dr is not None else 0.0,
                      f.get("wper") or 4.0]
            return x
        res["sea"] = {}
        modelos_mar = {}
        for var in ("wh", "sst"):
            filas = []
            for k in sorted(BO):
                if k.startswith("_") or BO[k].get(var) is None or k not in MP:
                    continue
                for lead in (0, 1, 2):
                    f = MP[k].get("d%d" % lead)
                    if f and f.get(var) is not None:
                        filas.append((k, rasgos_mar(k, f, lead, var), BO[k][var]))
            dias_ = len({r[0][:10] for r in filas})
            res["sea"][var] = {"days": dias_, "need": 30}
            if dias_ < 30:
                continue
            npr = max(48, len(filas) // 5)
            ent, pru = filas[:-npr], filas[-npr:]
            f_fin, metodo, e_ia, _ = elegir(ent, pru, filas)
            base = mae([r[1][0] for r in pru], [r[2] for r in pru])
            res["sea"][var].update({"mae_ia": round(e_ia, 2), "mae_model": round(base, 2), "method": metodo, "use": e_ia < base})
            print("Mar", var, res["sea"][var])
            if e_ia < base:
                modelos_mar[var] = f_fin
        if modelos_mar:
            ahora_k = ahora.strftime("%Y-%m-%dT%H:00Z")
            res["sea_hours"] = []
            for k in sorted(k2 for k2 in MP if not k2.startswith("_") and k2 >= ahora_k):
                fila = {"t": k}
                for lead in (0, 1, 2):
                    f = MP[k].get("d%d" % lead)
                    if not f:
                        continue
                    for var, fn in modelos_mar.items():
                        if f.get(var) is not None and var not in fila:
                            fila[var] = round(max(0.0, fn(rasgos_mar(k, f, lead, var))), 2)
                    break
                res["sea_hours"].append(fila)
    except Exception as e:
        print("IA del mar:", e)

    print("Temperatura lista", round(__import__("time").time() - T0), "s")
    # IA de lluvia (¿llueve ≥ 1 mm? y cuánto) y de rachas máximas, con lo medido día a día
    lluvia_mod, racha_mod = None, None
    try:
        obs_r = {}
        for d, v in H["days"].items():
            r = v.get("rain")
            # el pluviómetro de Reus dejó de registrar a mediados de diciembre de 2026: esos ceros no valen
            if r is None or (v.get("rain_src") != "Meteocat" and d >= "2026-12-14" and not r):
                continue
            obs_r[d] = max(0.0, r)
        filas = [(d, rasgos_lluvia(d, prevision[d]), obs_r[d]) for d in sorted(obs_r) if d in prevision]
        filas = [f for f in filas if f[1] is not None]
        if len(filas) >= 200:
            ent, pru = filas[:-120], filas[-120:]   # 4 meses de prueba: los días de lluvia son pocos
            bin_ = lambda L: [(r[0], r[1], 1 if r[2] >= 1 else 0) for r in L]
            log_ = lambda L: [(r[0], r[1], math.log1p(r[2])) for r in L]
            fp_fin, met_p, brier_ia, cand_p = elegir(bin_(ent), bin_(pru), bin_(filas), clf=True)
            brier_mod = sum((r[1][len(MODELOS)] - (1 if r[2] >= 1 else 0)) ** 2 for r in pru) / len(pru)
            fa_e, _, _, _ = elegir(log_(ent), log_(pru), log_(ent))
            fa_fin, met_a, _, _ = elegir(log_(ent), log_(pru), log_(filas))
            mm_ia = mae([max(0, math.expm1(fa_e(r[1]))) for r in pru], [r[2] for r in pru])
            mm_mod = mae([math.expm1(sum(r[1][:len(MODELOS)]) / len(MODELOS)) for r in pru], [r[2] for r in pru])
            dias_lluvia = sum(1 for r in pru if r[2] >= 1)
            res["rain"] = {"brier_ia": round(brier_ia, 3), "brier_models": round(brier_mod, 3), "mae_mm_ia": round(mm_ia, 2),
                           "mae_mm_models": round(mm_mod, 2), "test_days": len(pru), "rain_days": dias_lluvia,
                           "use": brier_ia < brier_mod, "method": met_p, "methods": cand_p}
            print("Lluvia:", res["rain"])
            if brier_ia < brier_mod:
                lluvia_mod = (fp_fin, fa_fin, mm_ia < mm_mod)
    except Exception as e:
        print("IA de lluvia falló:", e)
    try:
        # la racha «de Salou» es la media de las de Tarragona y Cambrils (lo mismo con lo que se verifica);
        # antes se aprendía con la del aeropuerto de Reus, que es más ventoso, y por eso la IA se pasaba unos 8 km/h
        obs_g = {}
        try:
            DG = json.load(open(os.path.join("datos", "dias_xema.json"), encoding="utf-8"))
            for d, a_ in (DG.get("XE") or {}).items():
                b_ = (DG.get("U6") or {}).get(d)
                if b_ and a_.get("gust") is not None and b_.get("gust") is not None and (a_.get("n") or 24) >= 22 and (b_.get("n") or 24) >= 22 and d < loc.date().isoformat():
                    obs_g[d] = (a_["gust"] + b_["gust"]) / 2
        except Exception as eg:
            print("Rachas de Salou: sin datos de Meteocat", eg)
        if len(obs_g) < 200:
            obs_g = {d: v["gust"] for d, v in H["days"].items() if v.get("gust") is not None and (v.get("src") == "aemet" or (v.get("n") or 0) >= 22)}
        else:
            print("Rachas: se aprende con la media de Tarragona y Cambrils (%d días)" % len(obs_g))
        filas = [(d, rasgos_racha(d, prevision[d]), obs_g[d]) for d in sorted(obs_g) if d in prevision]
        filas = [f for f in filas if f[1] is not None]
        if len(filas) >= 200:
            ent, pru = filas[:-PRUEBA], filas[-PRUEBA:]
            fg_fin, met_g, g_ia, cand_g = elegir(ent, pru, filas)
            real = [r[2] for r in pru]
            crudo = {m: mae([r[1][i] for r in pru], real) for i, m in enumerate(MODELOS)}
            mejor = min(crudo, key=crudo.get)
            res["gust"] = {"mae_ia": round(g_ia, 1), "mae_best": round(crudo[mejor], 1), "best": NOMBRE[mejor],
                           "test_days": len(pru), "use": g_ia < crudo[mejor], "method": met_g, "methods": cand_g}
            print("Rachas:", res["gust"])
            if g_ia < crudo[mejor]:
                racha_mod = fg_fin
    except Exception as e:
        print("IA de rachas falló:", e)

    print("Lluvia y rachas listas", round(__import__("time").time() - T0), "s")
    # 2) previsión corregida para hoy y los próximos 7 días
    try:
        h = horarias("https://api.open-meteo.com/v1/forecast", BASE_VARS, {"forecast_days": "8"})
        fut = por_dia(h, "")
        if horas_mod:
            futh = por_hora(h, "")
            ahora_k = ahora.strftime("%Y-%m-%dT%H:00Z")
            res["hours"] = []
            for k in sorted(futh):
                if k < ahora_k:
                    continue
                fila = {"t": k}
                for que, f in horas_mod.items():
                    x = rasgos_hora(k, futh[k], que)
                    if x is not None:
                        v = f(x)
                        if que == "rain":
                            fila["rain_prob"] = round(100 * max(0.0, min(1.0, v)))
                        else:
                            fila[que] = round(max(0.0, v) if que in ("wind", "gust") else v, 1)
                res["hours"].append(fila)
                if len(res["hours"]) >= 72:
                    break
        for d in sorted(fut):
            if d < loc.date().isoformat():
                continue
            fila = {"date": d, "regime": regimen(fut[d])}
            for que in ("max", "min"):
                x = rasgos(d, fut[d], que)
                if x is None:
                    continue
                fila[que] = round(modelos_finales[que](x), 1)
                fila["raw_" + que] = round(sum(x[:len(MODELOS)]) / len(MODELOS), 1)
            if lluvia_mod:
                xr = rasgos_lluvia(d, fut[d])
                if xr is not None:
                    fila["rain_prob"] = round(100 * lluvia_mod[0](xr))
                    if lluvia_mod[2]:
                        fila["rain_mm"] = round(max(0.0, math.expm1(lluvia_mod[1](xr))), 1)
            if racha_mod:
                xg = rasgos_racha(d, fut[d])
                if xg is not None:
                    fila["gust"] = round(max(0.0, racha_mod(xg)))
                    fila["raw_gust"] = round(sum(xg[:len(MODELOS)]) / len(MODELOS))
            res["days"].append(fila)
    except Exception as e:
        print("Fallo de la previsión actual:", e)
    res["updated"] = ahora.replace(microsecond=0).isoformat()
    with open(OUT, "w", encoding="utf-8") as fo:
        json.dump(res, fo, ensure_ascii=False, indent=1)
    print("MOS listo · se usa:", res["use"], "·", res["days"][:3])


if __name__ == "__main__":
    main()
