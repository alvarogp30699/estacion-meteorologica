#!/usr/bin/env python3
"""Situación sinóptica de cada día para las IA → datos/sinoptico.json (y sinoptico.py como módulo).

Para que las IA «vean» borrascas, anticiclones, DANAs y masas de aire:
- presión a nivel del mar en 5 puntos alrededor de Cataluña (Salou, golfo de Vizcaya, Argelia, golfo de
  León/Cerdeña y Portugal) → gradientes norte–sur y este–oeste (de dónde sopla el viento general, si hay
  borrasca al norte, baja en Argelia que da levante, etc.)
- temperatura a 850 hPa (~1.500 m) en Salou: la masa de aire (polar, africana…)
- altura de 500 hPa en Salou: DANAs y vaguadas en altura
- tendencia de la presión (hoy menos ayer)
De cada cosa se guarda lo que preveía el modelo europeo 1…7 días antes (archivo de Open-Meteo, para
aprender) y la previsión actual (para predecir). Si el archivo no trae las variables en altura, se usan
solo las presiones.
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Madrid")
F = os.path.join("datos", "sinoptico.json")
PUNTOS = [("salou", 41.08, 1.14), ("vizcaya", 44.0, -3.0), ("argelia", 36.8, 3.0), ("leon", 42.0, 6.0), ("portugal", 39.5, -9.0)]
MODELO = "ecmwf_ifs025"
PLAZOS = list(range(1, 8))
NR = 7   # [p salou, p vizcaya, p argelia, p león, p portugal, t850, z500]


def get(url, t=150):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=t) as r:
                return json.load(r)
        except Exception as e:
            if i == 3 or "400" in str(e):
                raise
            print("  reintento", i + 1, e); time.sleep(10 * (i + 1))


def cargar():
    try:
        return json.load(open(F, encoding="utf-8"))
    except Exception:
        return {}


def rasgos(S, d_, k):
    """rasgos sinópticos del día d_ previsto con k días de antelación (None si no hay)."""
    a = (S.get("arch", {}).get(d_) or {}).get(str(k)) if k >= 1 else None
    if k == 0 or a is None:
        a = (S.get("prev") or {}).get(d_) if k <= 7 else None
    if not a or a[0] is None:
        return None
    ay = (S.get("arch", {}).get((date.fromisoformat(d_) - timedelta(days=1)).isoformat()) or {}).get(str(k)) or (S.get("prev") or {}).get((date.fromisoformat(d_) - timedelta(days=1)).isoformat())
    tend = a[0] - ay[0] if ay and ay[0] is not None else 0.0
    alt = S.get("altura", True)  # si el archivo no trae altura, tampoco se usa al predecir (mismos rasgos)
    t850 = a[5] if alt and a[5] is not None else 0.0
    z500 = (a[6] - 5600) / 10.0 if alt and a[6] is not None else 0.0
    return [a[0] - 1013, a[1] - a[2], a[3] - a[4], t850, z500, tend]


N_RASGOS = 6
NOMBRES = ["presión", "gradiente N–S", "gradiente E–O", "T 850 hPa", "altura 500 hPa", "tendencia de presión"]


def diario(h, sufijo, n_loc, con_altura):
    """{fecha: [p por punto…, t850, z500]} (medias diarias en hora local)."""
    out = {}
    hs = h if isinstance(h, list) else [h]
    for li, loc in enumerate(hs[:n_loc]):
        hh = loc["hourly"]
        acc = {}
        for i, t in enumerate(hh["time"]):
            d_ = t[:10]
            v = (hh.get("pressure_msl" + sufijo) or [None] * (i + 1))[i]
            s = acc.setdefault(d_, [[], [], []])
            if v is not None: s[0].append(v)
            if li == 0 and con_altura:
                for j, n in ((1, "temperature_850hPa"), (2, "geopotential_height_500hPa")):
                    w = (hh.get(n + sufijo) or [None] * (i + 1))[i]
                    if w is not None: s[j].append(w)
        for d_, s in acc.items():
            fila = out.setdefault(d_, [None] * NR)
            if len(s[0]) >= 12: fila[li] = round(sum(s[0]) / len(s[0]), 1)
            if li == 0:
                if len(s[1]) >= 12: fila[5] = round(sum(s[1]) / len(s[1]), 1)
                if len(s[2]) >= 12: fila[6] = round(sum(s[2]) / len(s[2]), 0)
    return out


def main():
    T0 = time.time()
    ahora = datetime.now(timezone.utc)
    hoy = ahora.astimezone(TZ).date()
    S = cargar()
    arch = S.get("arch") or {}
    con_altura = S.get("altura_pr", True)   # ¿el archivo de previsiones trae variables en altura?
    lat = ",".join(str(p[1]) for p in PUNTOS); lon = ",".join(str(p[2]) for p in PUNTOS)
    # 1) archivo (lo previsto 1…7 días antes), desde 2025
    ini = date(2025, 1, 1)
    if arch:
        ini = max(ini, date.fromisoformat(max(arch)) - timedelta(days=3))
    fin = hoy - timedelta(days=1)
    a_ = ini
    while a_ <= fin and time.time() - T0 < 240:
        b_ = min(a_ + timedelta(days=90), fin)
        vars_ = ["pressure_msl_previous_day%d" % k for k in PLAZOS]
        if con_altura:
            vars_ += ["%s_previous_day%d" % (n, k) for n in ("temperature_850hPa", "geopotential_height_500hPa") for k in PLAZOS]
        q = {"latitude": lat, "longitude": lon, "hourly": ",".join(vars_), "models": MODELO, "timezone": "Europe/Madrid",
             "start_date": a_.isoformat(), "end_date": b_.isoformat()}
        try:
            h = get("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))
        except Exception as e:
            if con_altura and "400" in str(e):
                print("Sinóptico: el archivo no tiene variables en altura; solo presiones"); con_altura = False; continue
            print("Sinóptico: archivo falló", a_, b_, e); break
        for k in PLAZOS:
            for d_, fila in diario(h, "_previous_day%d" % k, len(PUNTOS), con_altura).items():
                arch.setdefault(d_, {})[str(k)] = fila
        # ¿trae algo en altura? (si viene todo vacío, se deja de pedir)
        if con_altura and not any((v.get("1") or [None] * NR)[5] is not None for d2, v in arch.items() if a_.isoformat() <= d2 <= b_.isoformat()):
            print("Sinóptico: el archivo devuelve la altura vacía; solo presiones"); con_altura = False
        print("Sinóptico: archivo", a_, b_)
        a_ = b_ + timedelta(days=1)
        json.dump({"arch": arch, "prev": S.get("prev", {}), "altura_pr": con_altura, "altura": False}, open(F, "w", encoding="utf-8"), separators=(",", ":"))
    # 1b) el archivo de previsiones no guarda las variables en altura: se toman del archivo histórico de
    #     previsiones (lo que el modelo daba para ese mismo día) y se usan para todos los plazos
    falta = sorted(d_ for d_, v in arch.items() if (v.get("1") or [None] * NR)[5] is None)
    if falta and time.time() - T0 < 300:
        a0, b0 = date.fromisoformat(falta[0]), date.fromisoformat(falta[-1])
        while a0 <= b0 and time.time() - T0 < 300:
            b1 = min(a0 + timedelta(days=180), b0)
            q = {"latitude": PUNTOS[0][1], "longitude": PUNTOS[0][2], "hourly": "temperature_850hPa,geopotential_height_500hPa",
                 "models": MODELO, "timezone": "Europe/Madrid", "start_date": a0.isoformat(), "end_date": b1.isoformat()}
            try:
                hh = get("https://historical-forecast-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))["hourly"]
                acc = {}
                for i, t in enumerate(hh["time"]):
                    for j, n in ((0, "temperature_850hPa"), (1, "geopotential_height_500hPa")):
                        w = (hh.get(n) or [None] * (i + 1))[i]
                        if w is not None:
                            acc.setdefault(t[:10], [[], []])[j].append(w)
                for d_, (t8, z5) in acc.items():
                    if d_ in arch and len(t8) >= 12 and len(z5) >= 12:
                        for k in arch[d_]:
                            arch[d_][k][5] = round(sum(t8) / len(t8), 1); arch[d_][k][6] = round(sum(z5) / len(z5), 0)
                print("Sinóptico: altura del archivo histórico", a0, b1)
            except Exception as e:
                print("Sinóptico: archivo histórico de altura falló", e); break
            a0 = b1 + timedelta(days=1)
    # 2) previsión actual (hoy y los próximos 7 días)
    prev = S.get("prev", {})
    try:
        q = {"latitude": lat, "longitude": lon, "hourly": "pressure_msl,temperature_850hPa,geopotential_height_500hPa", "models": MODELO,
             "timezone": "Europe/Madrid", "forecast_days": 8, "past_days": 1}
        prev = diario(get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)), "", len(PUNTOS), True)
        print("Sinóptico: previsión de %d días" % len(prev))
    except Exception as e:
        print("Sinóptico: previsión falló", e)
    # la altura se usa como rasgo solo si el archivo la tiene casi toda (si no, entrenar y predecir no casarían)
    n_alt = sum(1 for v in arch.values() if (v.get("1") or [None] * NR)[5] is not None)
    altura = n_alt >= 0.9 * max(1, len(arch))
    json.dump({"arch": arch, "prev": prev, "altura_pr": con_altura, "altura": altura, "updated": ahora.isoformat(timespec="seconds")},
              open(F, "w", encoding="utf-8"), separators=(",", ":"))
    d0 = hoy.isoformat()
    r = rasgos({"arch": arch, "prev": prev}, d0, 0)
    if r:
        print("Sinóptico hoy:", ", ".join("%s %.1f" % (n, v) for n, v in zip(NOMBRES, r)))


if __name__ == "__main__":
    main()
