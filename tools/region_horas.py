#!/usr/bin/env python3
"""IA por horas de la provincia de Tarragona: temperatura, viento y rachas de cada hora en las ~41 estaciones
de Meteocat de la provincia, aprendiendo cómo fallan los 4 modelos según la hora del día, la altura, la
distancia al mar y la posición → region_h.json (la app la aplica por horas en cualquier punto de la provincia
cerca de una estación).

Datos (todo sin clave):
- Medido: lecturas semihorarias de la XEMA (datos abiertos, nzvn-apee), pasadas a horas UTC.
- Previsto: archivo de previsiones por horas de Open-Meteo (previous-runs, lo previsto el día antes).
Se guarda un fichero por día en datos/region_h/obs y datos/region_h/prev (así cada día solo se añade un
fichero nuevo y el repositorio no crece de más). Se rellena hacia atrás desde INICIO poco a poco.
"""
import zlib, json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone, date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import MODELOS, NOMBRE, mae, sklearn, sinop, pesos  # noqa: E402

# REGION=tarragona (41 estaciones) o REGION=cataluna (toda Cataluña): mismo programa, otra carpeta
ZONA = os.environ.get("REGION", "tarragona")
CONF = {"tarragona": ("region_h", "region_h.json", "region", date(2026, 7, 1)),
        "cataluna": ("region_h_cat", "region_h_cat.json", "region_cat", date(2026, 9, 1))}[ZONA]
D = os.path.join("datos", CONF[0])
OUT = CONF[1]
UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
INICIO = CONF[3]          # Tarragona: medio año hacia atrás; Cataluña: 4 meses (son muchas más estaciones)
if os.environ.get("HORAS_DESDE_DIAS"):  # el relleno aparte (relleno.yml) va hacia atrás hasta un año entero
    INICIO = min(INICIO, date.today() - timedelta(days=int(os.environ["HORAS_DESDE_DIAS"])))
GUARDA_DIAS = 365
T0 = time.time()
LIMITE_S = int(os.environ.get("LIMITE_MIN", "6")) * 60
# variables de la XEMA (lecturas cada 30 min): temperatura, viento y racha (a varias alturas según la estación)
V_T, V_W, V_G = ["32"], ["30", "48", "46"], ["50", "53", "56"]
VARS_H = ("temperature_2m", "wind_speed_10m", "wind_gusts_10m", "relative_humidity_2m", "wind_direction_10m", "precipitation", "shortwave_radiation")
QUES = ("t", "w", "g", "h", "u", "v", "p", "r")
V_H, V_D, V_P, V_R = ["33"], ["31", "49", "47"], ["35"], ["36"]  # 36: radiación solar global (W/m²)  # humedad relativa y dirección del viento (misma altura que la velocidad)


def leer(url, t=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=t) as r:
        return json.load(r)


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":"))


def por_dia(carpeta):
    out = {}
    if os.path.isdir(carpeta):
        for f in sorted(os.listdir(carpeta)):
            out[f[:10]] = cargar(os.path.join(carpeta, f), {})
    return out


ahora = datetime.now(timezone.utc)
hoy = ahora.date()
est = cargar(os.path.join(D, "estado.json"), {})
if est.get("dia") == hoy.isoformat() and est.get("completo") and est.get("sin") == 6 and not os.environ.get("HORAS_DESDE_DIAS"):
    print("IA por horas de la provincia: ya hecha hoy")
    sys.exit(0)
ests = cargar(os.path.join("datos", CONF[2], "estaciones.json"), [])
if not ests:
    print("IA por horas: faltan las estaciones de la IA provincial")
    sys.exit(0)
IDS = [e["id"] for e in ests]
POS = {e["id"]: e for e in ests}

# ------------------------------------------------ cola de días por rellenar (medido y previsto)
OBS_D, PREV_D = os.path.join(D, "obs"), os.path.join(D, "prev")
def formato_nuevo(ruta, comas):
    """¿el archivo ya trae humedad y dirección? (se mira solo la primera fila: cuántos valores tiene)"""
    try:
        with open(ruta, encoding="utf-8") as f:
            ini = f.read(600)
        a = ini.index(":[", ini.index(":{") + 2) + 2
        return ini[a:ini.index("]", a)].count(",") >= comas
    except Exception:
        try:
            return open(ruta, encoding="utf-8").read(5).strip() in ("{}", "")  # día sin datos: no se repite
        except Exception:
            return False


tiene_o = {f[:10] for f in os.listdir(OBS_D) if formato_nuevo(os.path.join(OBS_D, f), 6)} if os.path.isdir(OBS_D) else set()
tiene_p = {f[:10] for f in os.listdir(PREV_D) if formato_nuevo(os.path.join(PREV_D, f), 27)} if os.path.isdir(PREV_D) else set()
dias = []
d_ = INICIO
while d_ < hoy:
    dias.append(d_.isoformat()); d_ += timedelta(days=1)
recientes = set(dias[-2:])  # los últimos 2 días se rehacen (llegan lecturas tarde)
falta_o = [d for d in reversed(dias) if d not in tiene_o or (d in recientes and est.get("obs_dia") != hoy.isoformat())]
falta_p = [d for d in reversed(dias) if d not in tiene_p]


def hora_de(t):
    """lectura semihoraria (UTC) → hora UTC a la que corresponde (la que termina)"""
    dt = datetime.fromisoformat(t[:19])
    if dt.minute or dt.second:
        dt = dt.replace(minute=0, second=0) + timedelta(hours=1)
    return dt.strftime("%Y-%m-%dT%H")


# 1) medido: de 5 en 5 días, todas las estaciones
hechos_o = 0
while falta_o and time.time() - T0 < LIMITE_S * 0.45:
    tramo = sorted(falta_o[:5 if len(IDS) <= 60 else 3])
    a, b = tramo[0], (date.fromisoformat(tramo[-1]) + timedelta(days=1)).isoformat()
    filas, ok = [], True
    for k in range(0, len(IDS), 14):
        if time.time() - T0 > LIMITE_S * 0.6:
            ok = False; break
        off = 0
        while True:
            try:
                r = leer("https://analisi.transparenciacatalunya.cat/resource/nzvn-apee.json?" + urllib.parse.urlencode({
                    "$select": "codi_estacio, codi_variable, data_lectura, valor_lectura",
                    "$where": "codi_estacio in(%s) AND data_lectura > '%sT00:00:00' AND data_lectura <= '%sT00:00:00' AND codi_variable in(%s)" % (
                        ",".join("'%s'" % i for i in IDS[k:k + 14]), a, b, ",".join("'%s'" % v for v in V_T + V_W + V_G + V_H + V_D + V_P + V_R)),
                    "$limit": 50000, "$offset": off}), 90)
            except Exception as e:
                print("Medido por horas: falló", a, e); ok = False; break
            filas += r
            if len(r) < 50000:
                break
            off += 50000
        if not ok:
            break
    if not ok:
        break
    H = {}
    for r in filas:
        c, v, t = r["codi_estacio"], str(r["codi_variable"]), r["data_lectura"]
        x = float(r["valor_lectura"])
        h = hora_de(t)
        s = H.setdefault(h[:10], {}).setdefault(c, {}).setdefault(h[11:13], {})
        if v in V_T and t[14:16] == "00":
            s["t"] = x
        elif v in V_W and t[14:16] == "00":
            pr = V_W.index(v)
            if pr <= s.get("wp", 9):
                s["w"], s["wp"] = round(x * 3.6, 1), pr
        elif v in V_R:
            # radiación media de la hora (la de las :30 y la de las :00 que la cierra)
            s["rs"] = s.get("rs", 0.0) + x; s["rn"] = s.get("rn", 0) + 1
        elif v in V_P:
            s["p"] = round(s.get("p", 0.0) + x, 1)  # lluvia de cada media hora: se suma la hora
        elif v in V_H and t[14:16] == "00":
            s["h"] = x
        elif v in V_D and t[14:16] == "00":
            pr = V_D.index(v)
            if pr <= s.get("dp", 9):
                s["d"], s["dp"] = x, pr
        elif v in V_G:
            pr = V_G.index(v)
            if pr < s.get("gp", 9):
                s["g"], s["gp"] = round(x * 3.6, 1), pr
            elif pr == s.get("gp"):
                s["g"] = max(s["g"], round(x * 3.6, 1))
    for dd in tramo:
        dia = {}
        for c, hh in H.get(dd, {}).items():
            dia[c] = {k: [v.get("t"), v.get("w"), v.get("g"), v.get("h"), v.get("d"), v.get("p"), (round(v["rs"] / v["rn"]) if v.get("rn") else None)] for k, v in hh.items()}
        guardar(os.path.join(OBS_D, dd + ".json"), dia)
        falta_o.remove(dd); hechos_o += 1
est["obs_dia"] = hoy.isoformat()
print("Medido por horas: %d días nuevos, faltan %d" % (hechos_o, len(falta_o)))

# 2) previsto (archivo previous-runs): de 10 en 10 días, de 10 en 10 estaciones
hechos_p = 0
while falta_p and time.time() - T0 < LIMITE_S * 0.8:
    tramo = sorted(falta_p[:10 if len(IDS) <= 60 else 4])
    a, b = tramo[0], tramo[-1]
    P, ok = {}, True
    for k in range(0, len(IDS), 10):
        if time.time() - T0 > LIMITE_S * 0.9:  # no empezar otro grupo si no da tiempo (el tramo se repite en la próxima vuelta)
            ok = False; break
        ids = IDS[k:k + 10]
        q = {"latitude": ",".join(str(POS[i]["lat"]) for i in ids), "longitude": ",".join(str(POS[i]["lon"]) for i in ids),
             "hourly": ",".join(v + "_previous_day1" for v in VARS_H),
             "models": ",".join(MODELOS), "timezone": "GMT", "start_date": a, "end_date": b}
        h = None
        for intento in range(3):
            try:
                h = leer("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), 90); break
            except Exception as e:
                print("Previsto por horas: fallo %d (%s)" % (intento + 1, e)); time.sleep(8)
        if h is None:
            ok = False; break
        for i, loc in zip(ids, h if isinstance(h, list) else [h]):
            hh = loc["hourly"]
            for n, t in enumerate(hh["time"]):
                g = lambda var, m: (hh.get(var + "_previous_day1_" + m) or [None] * (n + 1))[n]
                fila = [g(var, m) for var in VARS_H for m in MODELOS]
                if fila[0] is None and fila[1] is None:
                    continue
                P.setdefault(t[:10], {}).setdefault(i, {})[t[11:13]] = [None if x is None else round(x, 1) for x in fila]
        time.sleep(1)
    if not ok:
        break
    for dd in tramo:
        guardar(os.path.join(PREV_D, dd + ".json"), P.get(dd, {}))
        falta_p.remove(dd); hechos_p += 1
print("Previsto por horas: %d días nuevos, faltan %d" % (hechos_p, len(falta_p)))

# se borran los días muy antiguos
lim = (hoy - timedelta(days=GUARDA_DIAS)).isoformat()
for carp in (OBS_D, PREV_D):
    for f in (os.listdir(carp) if os.path.isdir(carp) else []):
        if f[:10] < lim:
            os.remove(os.path.join(carp, f))


if os.environ.get("HORAS_DESDE_DIAS"):  # el relleno solo descarga; la IA se entrena en la descarga normal
    est["cola_anual"] = max(len(falta_o), len(falta_p))
    guardar(os.path.join(D, "estado.json"), est)
    print("Relleno por horas: faltan %d días (%d s)" % (est["cola_anual"], time.time() - T0))
    sys.exit(0)

# ------------------------------------------------ 3) entrenar
def media(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def rasgos(e, fila, hora, dd, que):
    t, w, g = fila[0:4], fila[4:8], fila[8:12]
    if any(x is None for x in t) or any(x is None for x in w):
        return None
    gm = media(g)
    if gm is None:
        return None
    g = [gm if x is None else x for x in g]  # el archivo de ECMWF no trae rachas
    if que == "r":
        if len(fila) < 28:
            return None
        rr = fila[24:28]
        rm = media(rr)
        if rm is None or rm < 20:  # solo horas de día
            return None
        base = [rm if x is None else x for x in rr]
    elif que == "p":
        if len(fila) < 24:
            return None
        pr = fila[20:24]
        pm = media(pr)
        if pm is None:
            return None
        pr = [pm if x is None else x for x in pr]
        base = [sum(1.0 for x in pr if x >= 0.2) / 4.0] + pr[:3]  # la primera: cuántos modelos dan lluvia (es la «probabilidad del modelo»)
        hr = fila[12:16] if len(fila) >= 16 else [None] * 4
        hm = media(hr)
        base = base + [max(pr), hm if hm is not None else 70.0]
    elif que in ("h", "u", "v"):
        if len(fila) < 20:
            return None
        hr, dr = fila[12:16], fila[16:20]
        if que == "h":
            hm = media(hr)
            if hm is None:
                return None
            base = [hm if x is None else x for x in hr]
        else:
            fn = math.sin if que == "u" else math.cos
            comp = [None if d_ is None else w_ * fn(math.radians(d_)) for w_, d_ in zip(w, dr)]
            cm = media(comp)
            if cm is None:
                return None
            base = [cm if x is None else x for x in comp]
    else:
        base = {"t": t, "w": w, "g": g}[que]
    hr = 2 * math.pi * int(hora) / 24
    doy = 2 * math.pi * date.fromisoformat(dd).timetuple().tm_yday / 365.25
    alt, co = e.get("alt", 100) / 100.0, min(e.get("coast", 20), 80) / 10.0
    sn = sinop(dd)  # borrascas, masa de aire, DANAs (igual que las otras IA)
    return base + [sum(base) / 4, sum(t) / 4, sum(w) / 4, gm, math.sin(hr), math.cos(hr), math.sin(doy), math.cos(doy),
                   alt, co, e["lat"], e["lon"], sum(t) / 4 * alt, sum(w) / 4 * co] + sn + [sn[1] / (1 + co), sn[2] / (1 + co), sn[3] * alt]


OB, PR = por_dia(OBS_D), por_dia(PREV_D)
F = {q: [] for q in QUES}
# con un año entero de Cataluña son millones de horas: se aprende con una muestra fija de las horas antiguas
# (las 2 últimas semanas, que sirven de prueba, se quedan enteras) para no quedarse sin memoria
PASO = max(1, int(math.ceil(len(PR) * len(IDS) * 24 / 320000.0)))
reciente = (hoy - timedelta(days=16)).isoformat()
for dd, pdia in PR.items():
    odia = OB.get(dd) or {}
    for i, horas in pdia.items():
        e = POS.get(i)
        if not e or i not in odia:
            continue
        for hh, fila in horas.items():
            if PASO > 1 and dd < reciente and (zlib.crc32((dd + hh + i).encode()) % PASO):
                continue
            o = odia[i].get(hh)
            if not o:
                continue
            for j, que in enumerate(("t", "w", "g")):
                if o[j] is None:
                    continue
                x = rasgos(e, fila, hh, dd, que)
                if x is not None:
                    F[que].append((dd + "T" + hh + "|" + i, x, o[j]))
            if len(o) >= 7 and o[6] is not None:
                x = rasgos(e, fila, hh, dd, "r")
                if x is not None:
                    F["r"].append((dd + "T" + hh + "|" + i, x, o[6]))
            if len(o) >= 6 and o[5] is not None:
                x = rasgos(e, fila, hh, dd, "p")
                if x is not None:
                    F["p"].append((dd + "T" + hh + "|" + i, x, 1 if o[5] >= 0.2 else 0))
            if len(o) >= 5:
                if o[3] is not None:
                    x = rasgos(e, fila, hh, dd, "h")
                    if x is not None:
                        F["h"].append((dd + "T" + hh + "|" + i, x, o[3]))
                if o[1] is not None and o[4] is not None:
                    for que, fn in (("u", math.sin), ("v", math.cos)):
                        x = rasgos(e, fila, hh, dd, que)
                        if x is not None:
                            F[que].append((dd + "T" + hh + "|" + i, x, o[1] * fn(math.radians(o[4]))))
n_dias = len({f[0][:10] for f in F["t"]})
print("IA por horas de la provincia: %d horas-estación de temperatura (%d días)" % (len(F["t"]), n_dias))
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "metrics": {}, "days_learned": n_dias,
       "pending_days": max(len(falta_o), len(falta_p)), "stations": {}}
sk = sklearn()
modelos = {}
NOMQ = {"r": "radiación solar (sol y nubes)", "t": "temperatura", "w": "viento", "g": "rachas", "h": "humedad", "u": "viento (componente este)", "v": "viento (componente norte)"}
PRU = {}
MODELOS_UV = {}
prev_res = cargar(OUT, {})
saltar = prev_res.get("trainedOn") == hoy.isoformat() and prev_res.get("stations") and max(len(falta_o), len(falta_p)) > 3 and est.get("sin") == 6
if saltar:
    prev_res["pending_days"] = max(len(falta_o), len(falta_p))
    guardar(OUT, prev_res)
    guardar(os.path.join(D, "estado.json"), est)
    print("IA por horas ya entrenada hoy: esta vuelta solo descarga (%d s)" % (time.time() - T0))
    sys.exit(0)
if n_dias >= 30 and sk:
    corte = (hoy - timedelta(days=14)).isoformat()
    ocultas = set(IDS[::5])
    for que in QUES:
        if que == "p":
            continue  # la lluvia va aparte (probabilidad, no cantidad)
        L = sorted(F[que])
        ent = [f for f in L if f[0][:10] < corte]
        pru = [f for f in L if f[0][:10] >= corte]
        if len(pru) < 500 or len(ent) < 2000:
            continue
        cols = [k for k, m in enumerate(MODELOS) if not (que == "g" and m.startswith("ecmwf"))]
        errs = {MODELOS[k]: mae([f[1][k] for f in ent], [f[2] for f in ent]) for k in cols}
        mejor = min(errs, key=errs.get); kb = MODELOS.index(mejor)
        base = mae([f[1][kb] for f in pru], [f[2] for f in pru])
        mk = lambda: sk.HistGradientBoostingRegressor(max_iter=300, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0)
        if len(ent) > 250000:  # Cataluña: se entrena con una muestra para no pasarse de tiempo
            paso = len(ent) // 250000 + 1
            ent = ent[::paso]
        m = mk(); m.fit([f[1] for f in ent], [f[2] for f in ent], sample_weight=pesos(ent))
        pp_ = [float(v) for v in m.predict([f[1] for f in pru])]
        PRU[que] = {f[0]: (p_, f) for p_, f in zip(pp_, pru)}
        e_ia = float(mae(pp_, [f[2] for f in pru]))
        ent2 = [f for f in ent if f[0][14:] not in ocultas]
        pru2 = [f for f in pru if f[0][14:] in ocultas]
        e_new = b_new = None
        if len(pru2) >= 200:
            m2 = mk(); m2.fit([f[1] for f in ent2], [f[2] for f in ent2], sample_weight=pesos(ent2))
            e_new = float(mae([float(v) for v in m2.predict([f[1] for f in pru2])], [f[2] for f in pru2]))
            b_new = mae([f[1][kb] for f in pru2], [f[2] for f in pru2])
        LL = L[::len(L) // 300000 + 1] if len(L) > 300000 else L
        mf = mk(); mf.fit([f[1] for f in LL], [f[2] for f in LL], sample_weight=pesos(LL))
        usa = bool(e_ia < base)
        res["metrics"][que] = {"name": NOMQ[que], "best": NOMBRE[mejor], "mae_best": round(base, 2), "mae_ia": round(e_ia, 2),
                               "unseen_mae_best": None if b_new is None else round(b_new, 2), "unseen_mae_ia": None if e_new is None else round(e_new, 2),
                               "test_hours": len(pru), "use": usa, "unseen_ok": bool(e_new is not None and e_new < b_new)}
        modelos[que] = mf if usa else None
        MODELOS_UV[que] = mf
        print("IA por horas %s: mejor modelo %s ±%.2f → IA ±%.2f · sitios no vistos %s → %s" % (
            NOMQ[que], NOMBRE[mejor], base, e_ia, None if b_new is None else round(b_new, 2), None if e_new is None else round(e_new, 2)))
    # lluvia por horas: probabilidad de que llueva (≥ 0,2 mm en la hora), frente a cuántos modelos la dan
    Lp = sorted(F["p"])
    entp = [f for f in Lp if f[0][:10] < corte]; prup = [f for f in Lp if f[0][:10] >= corte]
    if len(entp) >= 2000 and len(prup) >= 500 and sum(f[2] for f in prup) >= 20:
        mkc = lambda: sk.HistGradientBoostingClassifier(max_iter=250, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0)
        if len(entp) > 250000:
            entp = entp[::len(entp) // 250000 + 1]
        mc = mkc(); mc.fit([f[1] for f in entp], [f[2] for f in entp], sample_weight=pesos(entp))
        pp_ = mc.predict_proba([f[1] for f in prup])[:, 1]
        b_ia = float(sum((a_ - f[2]) ** 2 for a_, f in zip(pp_, prup)) / len(prup))
        b_mod = float(sum((f[1][0] - f[2]) ** 2 for f in prup) / len(prup))
        LLp = Lp[::len(Lp) // 300000 + 1] if len(Lp) > 300000 else Lp
        mcf = mkc(); mcf.fit([f[1] for f in LLp], [f[2] for f in LLp], sample_weight=pesos(LLp))
        usa_p = b_ia < b_mod
        res["metrics"]["p"] = {"name": "lluvia por horas", "mae_best": round(b_mod, 4), "mae_ia": round(b_ia, 4), "brier": True,
                               "test_hours": len(prup), "rain_hours": int(sum(f[2] for f in prup)), "use": bool(usa_p), "unseen_ok": True}
        modelos["p"] = mcf if usa_p else None
        print("IA por horas lluvia (¿lloverá esa hora?): modelos %.4f → IA %.4f (Brier, %d horas con lluvia en la prueba)" % (b_mod, b_ia, res["metrics"]["p"]["rain_hours"]))
    else:
        print("IA por horas lluvia: aprendiendo (%d horas, %d con lluvia en la prueba)" % (len(Lp), sum(f[2] for f in prup)))
    # dirección del viento: error en grados (horas con ≥ 8 km/h medidos), IA frente a la dirección media de los modelos
    modelos["d"] = None
    if "u" in PRU and "v" in PRU:
        def ang(a, b):
            d_ = abs(a - b) % 360
            return min(d_, 360 - d_)
        em_, ei_ = [], []
        for k_, (pu, fu) in PRU["u"].items():
            if k_ not in PRU["v"]:
                continue
            pv, fv = PRU["v"][k_]
            if math.hypot(fu[2], fv[2]) < 8 or math.hypot(fu[1][4], fv[1][4]) < 1:
                continue
            do = math.degrees(math.atan2(fu[2], fv[2]))
            em_.append(ang(math.degrees(math.atan2(fu[1][4], fv[1][4])), do)); ei_.append(ang(math.degrees(math.atan2(pu, pv)), do))
        if len(em_) >= 300:
            usa_d = sum(ei_) < sum(em_)
            res["metrics"]["d"] = {"name": "dirección del viento", "mae_best": round(sum(em_) / len(em_)), "mae_ia": round(sum(ei_) / len(ei_)), "test_hours": len(em_), "use": bool(usa_d)}
            print("IA por horas dirección del viento: modelos ±%d° → IA ±%d° (%d horas)" % (res["metrics"]["d"]["mae_best"], res["metrics"]["d"]["mae_ia"], len(em_)))
            if usa_d:
                modelos["d"] = (MODELOS_UV.get("u"), MODELOS_UV.get("v"))
    for q_ in ("u", "v"):
        res["metrics"].pop(q_, None)
        modelos[q_] = None
else:
    print("IA por horas de la provincia: aprendiendo (hacen falta 30 días con medido y previsto; hay %d)" % n_dias)

# 4) previsión de las próximas 72 h: diferencia IA − media de los modelos, por estación y hora
if any(modelos.values()):
    t0 = ahora.replace(minute=0, second=0, microsecond=0)
    res["start"] = t0.strftime("%Y-%m-%dT%H:00Z")
    for k in range(0, len(IDS), 20):
        ids = IDS[k:k + 20]
        q = {"latitude": ",".join(str(POS[i]["lat"]) for i in ids), "longitude": ",".join(str(POS[i]["lon"]) for i in ids),
             "hourly": ",".join(VARS_H), "models": ",".join(MODELOS), "timezone": "GMT", "forecast_days": 4}
        h = None
        for intento in range(4):
            try:
                h = leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)); break
            except Exception as e:
                print("Previsión por horas: fallo %d (%s)" % (intento + 1, e)); time.sleep(15 * (intento + 1))
        if h is None:
            continue
        for i, loc in zip(ids, h if isinstance(h, list) else [h]):
            hh = loc["hourly"]; e = POS[i]
            out = {"t": [], "w": [], "g": [], "h": [], "d": [], "p": [], "r": []}
            X = {q: [] for q in QUES}
            for n, t in enumerate(hh["time"]):
                if t + ":00Z" < res["start"]:
                    continue
                if len(X["t"]) >= 72:
                    break
                g = lambda var, m: (hh.get(var + "_" + m) or [None] * (n + 1))[n]
                fila = [g(var, m) for var in VARS_H for m in MODELOS]
                for que in QUES:
                    X[que].append(rasgos(e, fila, t[11:13], t[:10], que))
            for que in ("t", "w", "g", "h", "r"):
                mdl = modelos.get(que)
                ok_x = [x for x in X[que] if x is not None]
                if mdl is None or not ok_x:
                    continue
                pr = iter(mdl.predict(ok_x))
                out[que] = [None if x is None else round(float(next(pr)) - x[4], 1) for x in X[que]]
            # lluvia: probabilidad (%) de que llueva en cada hora
            if modelos.get("p") is not None:
                okp = [x for x in X["p"] if x is not None]
                if okp:
                    prp = iter(modelos["p"].predict_proba(okp)[:, 1])
                    out["p"] = [None if x is None else int(round(100 * float(next(prp)))) for x in X["p"]]
            # dirección: giro (grados) de la IA respecto a la dirección media de los modelos
            if modelos.get("d") and modelos["d"][0] is not None and modelos["d"][1] is not None:
                xu, xv = X["u"], X["v"]
                okk = [n for n in range(len(xu)) if xu[n] is not None and n < len(xv) and xv[n] is not None]
                if okk:
                    pu = modelos["d"][0].predict([xu[n] for n in okk]); pv = modelos["d"][1].predict([xv[n] for n in okk])
                    dd_ = [None] * len(xu)
                    for n, a_, b_ in zip(okk, pu, pv):
                        gi = math.degrees(math.atan2(a_, b_)) - math.degrees(math.atan2(xu[n][4], xv[n][4]))
                        dd_[n] = int(round((gi + 180) % 360 - 180))
                    out["d"] = dd_
            res["stations"][i] = {k2: v for k2, v in out.items() if any(z is not None for z in v)}
    print("Previsión por horas: %d estaciones" % len(res["stations"]))
    if res["stations"]:
        est["dia"] = hoy.isoformat()
        est["completo"] = not falta_o and not falta_p
        est["sin"] = 6
    else:
        # sin previsión (Open-Meteo no responde): se mantiene la anterior y se reintenta en la próxima vuelta
        res["stations"], res["start"] = prev_res.get("stations", {}), prev_res.get("start")
        res["trainedOn"] = None
guardar(os.path.join(D, "estado.json"), est)
if res["metrics"] or not os.path.exists(OUT):
    guardar(OUT, res)
print("IA por horas de la provincia lista en %d s" % (time.time() - T0))
