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


def leer_dias():
    try:
        return json.load(open(OUT, encoding="utf-8")).get("days") or {}
    except Exception:
        return {}


DIAS_NUEVOS = {}
SECUNDARIAS = [c.strip() for c in os.environ.get("XEMA_SECUNDARIAS", "U6").split(",") if c.strip()]  # U6: Vinyols i els Arcs - Cambrils
OTRAS = os.path.join("datos", "meteocat_otras.json")


def secundarias(vm, est, ahora):
    """Una vez al día, el día anterior completo de las otras estaciones cercanas (máx/mín y lluvia).
    Sirve para estimar lo que pasa en Salou (entre Tarragona y Cambrils) y entrenar la IA con eso."""
    loc = ahora.astimezone(TZ)
    ayer = loc.date() - timedelta(days=1)
    if loc.hour < 2 or est.get("ultima_sec") == loc.date().isoformat() or est.get("xema", 0) > MAXMES - 40:
        return
    try:
        O = json.load(open(OTRAS, encoding="utf-8"))
    except Exception:
        O = {}
    inv = {v: k for k, v in vm.items()}
    cerca = {c["codi"]: c for c in est.get("cerca") or []}
    for cod in SECUNDARIAS:
        e = O.setdefault(cod, {"nom": (cerca.get(cod) or {}).get("nom", cod), "km": (cerca.get(cod) or {}).get("km"), "tdays": {}})
        if ayer.isoformat() in e["tdays"]:
            continue
        temps, lluvia, tiempos_t = [], 0.0, []
        for f in sorted({ayer, ayer + timedelta(days=1)}):
            if f > loc.date():
                continue
            try:
                datos = pedir("/estacions/mesurades/%s/%04d/%02d/%02d" % (cod, f.year, f.month, f.day), est)
            except Exception as ex:
                print("Secundaria", cod, f, "falló:", ex)
                continue
            for e2 in datos if isinstance(datos, list) else [datos]:
                for v in e2.get("variables") or []:
                    campo = vm.get(int(v.get("codi", -1)))
                    for l in v.get("lectures") or []:
                        if l.get("valor") is None or l.get("estat") in ("N", "T") or fecha(l["data"]).astimezone(TZ).date() != ayer:
                            continue
                        if campo == "temp":
                            temps.append(l["valor"]); tiempos_t.append(l["data"])
                        elif campo == "rain":
                            lluvia += l["valor"]
        # control: si la máxima o la mínima se separan más de 6° de las de Tarragona ese día, el día no se guarda
        try:
            tg = (json.load(open(OUT, encoding="utf-8")).get("tdays") or {}).get(ayer.isoformat()) or {}
        except Exception:
            tg = {}
        if temps and tg.get("tmin") is not None and (abs(min(temps) - tg["tmin"]) > 6 or abs(max(temps) - tg["tmax"]) > 6):
            print("Secundaria", cod, ayer, "descartada: no cuadra con Tarragona", min(temps), max(temps), tg)
            temps = []
        if len(temps) >= 40:  # al menos 20 h de las 24
            i_mx, i_mn = temps.index(max(temps)), temps.index(min(temps))
            e["tdays"][ayer.isoformat()] = {"tmax": max(temps), "tmin": min(temps), "rain": round(lluvia, 1), "n": len(temps),
                                            "t_max": tiempos_t[i_mx], "t_min": tiempos_t[i_mn]}
            print("Secundaria", e["nom"], ayer, e["tdays"][ayer.isoformat()])
        e["tdays"] = dict(sorted(e["tdays"].items())[-800:])
    est["ultima_sec"] = loc.date().isoformat()
    os.makedirs("datos", exist_ok=True)
    with open(OTRAS, "w", encoding="utf-8") as fo:
        json.dump(O, fo, ensure_ascii=False, separators=(",", ":"))


def rellenar_dias(st, vm, est, ahora):
    """Lluvia de los días recientes que la estación de AEMET dejó sin dato (máx. 4 consultas por vez)."""
    try:
        hist = json.load(open("historial.json", encoding="utf-8")).get("days") or {}
    except Exception:
        return
    hoy = ahora.astimezone(TZ).date()
    ya = leer_dias()
    cod_ppt = [k for k, v in vm.items() if v == "rain"]
    if not cod_ppt or est.get("xema", 0) > MAXMES - 60:
        return
    hechos = 0
    for i in range(10, 0, -1):
        dia = hoy - timedelta(days=i)
        k = dia.isoformat()
        if k in ya or k in DIAS_NUEVOS or (hist.get(k) or {}).get("rain") is not None or hechos >= 4:
            continue
        total, vistos = 0.0, 0
        for f in sorted({dia, dia + timedelta(days=1)}):  # el día local cae entre dos días UTC
            try:
                datos = pedir("/estacions/mesurades/%s/%04d/%02d/%02d" % (st["codi"], f.year, f.month, f.day), est)
            except Exception as e:
                print("Relleno", k, "falló:", e)
                continue
            for e2 in datos if isinstance(datos, list) else [datos]:
                for v in e2.get("variables") or []:
                    if int(v.get("codi", -1)) not in cod_ppt:
                        continue
                    for l in v.get("lectures") or []:
                        if l.get("valor") is not None and fecha(l["data"]).astimezone(TZ).date() == dia:
                            total += l["valor"]; vistos += 1
        hechos += 1
        if vistos:
            DIAS_NUEVOS[k] = round(total, 1)
            print("Relleno de lluvia", k, DIAS_NUEVOS[k], "mm")


def ritmo(est, ahora):
    """Minutos entre consultas: se reparten las que quedan este mes (guardando 60 de reserva para
    rellenos y estaciones secundarias). Nunca menos de 30 (la XEMA da un dato cada 30 min) ni más de CADA."""
    usadas = est.get("xema", 0) if est.get("mes") == ahora.strftime("%Y-%m") else 0
    if ahora.month == 12:
        fin = datetime(ahora.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        fin = datetime(ahora.year, ahora.month + 1, 1, tzinfo=timezone.utc)
    quedan = MAXMES - 60 - usadas
    horas = max(1.0, (fin - ahora).total_seconds() / 3600)
    if quedan <= 0:
        return CADA
    return int(max(30, min(CADA, 60 * horas / quedan)))


def main():
    if not CLAVE and len(sys.argv) < 2:
        print("Sin METEOCAT_API_KEY: se omite la XEMA")
        return
    est = leer_estado()
    ahora = datetime.now(timezone.utc)
    ult = est.get("ultima_xema")
    cada = ritmo(est, ahora)
    if len(sys.argv) < 2 and ult and ahora - fecha(ult) < timedelta(minutes=cada - 3):
        print("XEMA consultada hace poco; se espera para no gastar consultas")
        return
    # se consulta justo cuando ya debería estar publicada una lectura nueva (Meteocat publica con retraso):
    # el retraso se aprende de las consultas anteriores (el menor visto ≈ lo que tarda en publicar)
    lags = est.get("lags") or []
    ul = est.get("ultima_lectura")
    if len(sys.argv) < 2 and ul and len(lags) >= 5 and ult and ahora - fecha(ult) < timedelta(minutes=cada + 40):
        espera = fecha(ul) + timedelta(minutes=30 + min(lags))
        if ahora < espera:
            print("XEMA: la próxima lectura se publicará hacia las", espera.strftime("%H:%MZ"), "; se espera")
            return
    try:
        if len(sys.argv) > 1:  # prueba local: python tools/xema.py dia.json  (necesita meteocat_estado.json con estacion y vars)
            datos = json.load(open(sys.argv[1], encoding="utf-8"))
            st, vm = est["estacion"], {int(k): v for k, v in est["vars"].items()}
        else:
            if not est.get("cerca"):
                try:
                    lista = pedir("/estacions/metadades?estat=ope&data=" + datetime.now(timezone.utc).strftime("%Y-%m-%dZ"), est)
                    cerca = []
                    for s2 in lista:
                        c2 = s2.get("coordenades") or {}
                        if c2.get("latitud") is None:
                            continue
                        dkm = km(LAT, LON, c2["latitud"], c2["longitud"])
                        if dkm <= 30:
                            cerca.append({"codi": s2["codi"], "nom": s2.get("nom"), "km": round(dkm, 1), "alt": s2.get("altitud"),
                                          "lat": c2["latitud"], "lon": c2["longitud"]})
                    est["cerca"] = sorted(cerca, key=lambda x: x["km"])
                    print("Estaciones XEMA a menos de 30 km:", est["cerca"])
                except Exception as e:
                    print("No se pudo listar estaciones:", e)
            st = elegir_estacion(est)
            vm = variables(est)
            rellenar_dias(st, vm, est, ahora)
            secundarias(vm, est, ahora)
            d = ahora - timedelta(minutes=75)  # el día de la última lectura publicada (evita pedir un día aún vacío a las 00 UTC)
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
    if len(sys.argv) < 2 and tiempos:
        ultima = fecha(tiempos[-1])
        if not est.get("ultima_lectura") or ultima > fecha(est["ultima_lectura"]):
            est["lags"] = (est.get("lags") or [])[-29:] + [round((ahora - ultima).total_seconds() / 60)]
        else:
            est["consultas_sin_novedad"] = est.get("consultas_sin_novedad", 0) + 1
        est["ultima_lectura"] = ultima.isoformat()
        guardar_estado(est)
        print("XEMA: última lectura", ultima.strftime("%H:%MZ"), "· retraso al consultar", round((ahora - ultima).total_seconds() / 60), "min · retrasos vistos", est["lags"][-8:])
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
                                 "medias": len(lst), "dir": primero.get("dir"), "pres": primero.get("pres")}
    lista = sorted(horas.values(), key=lambda h: h["t"])
    lista = [h for h in lista if ahora - fecha(h["t"]) < timedelta(hours=26)]

    u = conv(por_t[tiempos[-1]])
    corto = st["nom"].split(" - ")[0].strip() or st["nom"]
    dias = leer_dias()
    dias.update(DIAS_NUEVOS)
    dias[hoy.isoformat()] = round(lluvia, 1)
    dias = dict(sorted(dias.items())[-60:])
    # máxima y mínima diarias de Meteocat, para poder entrenar la IA con esta estación más adelante
    try:
        tdias = json.load(open(OUT, encoding="utf-8")).get("tdays") or {}
    except Exception:
        tdias = {}
    tt = [o["temp"] for t2 in tiempos for o in [conv(por_t[t2])] if o.get("temp") is not None and fecha(t2).astimezone(TZ).date() == hoy]
    if tt:
        prev_d = tdias.get(hoy.isoformat()) or {}
        tdias[hoy.isoformat()] = {"tmax": max(tt + ([prev_d["tmax"]] if prev_d.get("tmax") is not None else [])),
                                  "tmin": min(tt + ([prev_d["tmin"]] if prev_d.get("tmin") is not None else []))}
    tdias = dict(sorted(tdias.items())[-800:])
    res = {"station": corto, "days": dias, "tdays": tdias, "station_full": st["nom"], "id": st["codi"], "source": "Meteocat (XEMA)", "km": st.get("km"),
           "hours": lista, "time": fecha(tiempos[-1]).isoformat(),
           "temp": u.get("temp"), "hum": u.get("hum"), "wind": u.get("wind"), "gust": u.get("gust"), "dir": u.get("dir"),
           "pressure": u.get("pres"), "rain_1h": None, "rain_last30": u.get("rain"), "rain_today": round(lluvia, 1),
           "updated": ahora.replace(microsecond=0).isoformat()}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("XEMA", st["nom"], res["time"], res["temp"], "°C · consultas este mes:", est.get("xema"))


if __name__ == "__main__":
    main()
