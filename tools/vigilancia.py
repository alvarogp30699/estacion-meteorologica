#!/usr/bin/env python3
"""Vigilancia en vivo de las IA → vigilancia.json

Cada IA decide si se usa con su prueba de los últimos 60 días. Esto añade un seguro: con la comparación real
de cada día (lo que predijo frente a lo medido), si en las últimas 2 semanas una IA falla más que los modelos,
se marca como apagada (la app deja de usarla y lo dice en el diagnóstico). Vuelve a encenderse sola cuando
deja de fallar más.
"""
import json, os
from datetime import datetime, date, timedelta, timezone

VENTANA, MIN_DIAS, MARGEN = 14, 10, 0.1
hoy = datetime.now(timezone.utc).date()
desde = (hoy - timedelta(days=VENTANA)).isoformat()


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def veredicto(nombre, e_ia, e_mod, dias):
    r = {"days": dias, "mae_ia": None if e_ia is None else round(e_ia, 2), "mae_model": None if e_mod is None else round(e_mod, 2), "off": False}
    if dias >= MIN_DIAS and e_ia is not None and e_mod is not None and e_ia > e_mod + MARGEN:
        r["off"] = True
    print("Vigilancia %s: %d días · IA ±%s · modelos ±%s%s" % (nombre, dias, r["mae_ia"], r["mae_model"], " → APAGADA" if r["off"] else ""))
    return r


out = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "window": VENTANA}

def medir(desde, hasta):
    """error de la IA y de los modelos entre dos fechas (hasta sin incluir) en Salou, plazos, provincia y Cataluña"""
    R = {}
    # Salou: la app (IA) frente al modelo, a 0–1 días y a 2–4 días (plazos)
    V = cargar("verificacion.json", {}).get("days", {})
    for nombre, leads in (("salou", (0, 1)), ("plazos", (2, 3, 4))):
        ei, em, dias = [], [], set()
        for d_, x in V.items():
            if d_ < desde or d_ >= hasta or not x.get("real"):
                continue
            for L in leads:
                m, p = x.get("m%d" % L), x.get("p%d" % L)
                if not m or not p:
                    continue
                for q in ("max", "min"):
                    if None not in (m.get(q), p.get(q), x["real"].get(q)):
                        ei.append(abs(m[q] - x["real"][q])); em.append(abs(p[q] - x["real"][q])); dias.add(d_)
        R[nombre] = (sum(ei) / len(ei) if ei else None, sum(em) / len(em) if em else None, len(dias))

    # provincia y Cataluña: lo que predijo cada estación el día antes frente a lo medido
    for nombre, carp in (("provincia", "region"), ("cataluna", "region_cat")):
        VR = cargar(os.path.join("datos", carp, "verif.json"), {})
        OBS = {}
        od = os.path.join("datos", carp, "obs")
        for f in sorted(os.listdir(od)) if os.path.isdir(od) else []:
            if f[:7] >= desde[:7]:
                for k, v in cargar(os.path.join(od, f), {}).items():
                    OBS.setdefault(k, {}).update(v)
        ei, em, dias = [], [], set()
        for d_, est in VR.items():
            if d_ < desde or d_ >= hasta:
                continue
            for sid, x in est.items():
                m1, o = x.get("m1"), (OBS.get(sid) or {}).get(d_)
                if not m1 or not o:
                    continue
                for j in (0, 1):
                    if j < len(m1) and m1[j] and o[j] is not None and m1[j][0] is not None and m1[j][1] is not None:
                        ei.append(abs(m1[j][0] - o[j])); em.append(abs(m1[j][1] - o[j])); dias.add(d_)
        R[nombre] = (sum(ei) / len(ei) if ei else None, sum(em) / len(em) if em else None, len(dias))
    return R


M = medir(desde, hoy.isoformat())
for nombre in ("salou", "plazos", "provincia", "cataluna"):
    out[nombre] = veredicto(nombre, *M[nombre])

# resumen semanal: la semana pasada (lunes a domingo) y el historial de semanas
lunes = hoy - timedelta(days=hoy.weekday())
ini, fin = (lunes - timedelta(days=7)).isoformat(), lunes.isoformat()
S = medir(ini, fin)
sem = {"desde": ini, "hasta": (lunes - timedelta(days=1)).isoformat()}
for k, (ei, em, n) in S.items():
    sem[k] = {"days": n, "mae_ia": None if ei is None else round(ei, 2), "mae_model": None if em is None else round(em, 2)}
HS = cargar(os.path.join("datos", "semanas.json"), {})
HS[ini] = sem
HS = dict(sorted(HS.items())[-52:])
json.dump(HS, open(os.path.join("datos", "semanas.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
out["semana"] = sem
A = medir(lunes.isoformat(), hoy.isoformat())
out["esta_semana"] = {"desde": lunes.isoformat(), **{k: {"days": n, "mae_ia": None if ei is None else round(ei, 2), "mae_model": None if em is None else round(em, 2)} for k, (ei, em, n) in A.items()}}
out["semanas"] = [HS[k] for k in sorted(HS)[-8:]]
print("Semana %s → %s: %s" % (sem["desde"], sem["hasta"], {k: (v["mae_ia"], v["mae_model"], v["days"]) for k, v in sem.items() if isinstance(v, dict)}))

json.dump(out, open("vigilancia.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
