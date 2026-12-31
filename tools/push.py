#!/usr/bin/env python3
"""Avisos al móvil con ntfy (app gratuita ntfy para iPhone/Android; te suscribes a un «tema»).

El tema va en el secreto NTFY_TOPIC del repositorio (si no está, no se envía nada).
Avisa una sola vez de cada cosa (datos/push_estado.json):
- aviso de AEMET nuevo (amarillo, naranja o rojo) para la zona
- empieza a llover cerca de Salou (el radar ve lluvia encima de Tarragona/Cambrils/Constantí)
- rachas medidas de 70 km/h o más en Tarragona o Cambrils
- helada prevista para mañana (mínima de 1° o menos), aviso a las 20 h
- terremoto de magnitud 3 o más a menos de 100 km
- niebla medida en el aeropuerto de Reus
"""
import json, os, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Madrid")
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
EP = os.path.join("datos", "push_estado.json")
URL = "https://alvarogp30699.github.io/estacion-meteorologica/"


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


ahora = datetime.now(timezone.utc)
loc = ahora.astimezone(TZ)
E = cargar(EP, {})
enviados = E.setdefault("enviados", {})
pend = []


def avisar(clave, titulo, texto, prioridad=3, etiquetas="", horas=24):
    """una vez por clave (y otra vez solo pasadas «horas»)"""
    t = enviados.get(clave)
    if t and ahora - datetime.fromisoformat(t) < timedelta(hours=horas):
        return
    pend.append((clave, titulo, texto, prioridad, etiquetas))


# 1) avisos de AEMET
NIV = {"amarillo": (3, "warning"), "naranja": (4, "warning,orange_circle"), "rojo": (5, "rotating_light")}
for a in cargar("avisos.json", {}).get("alerts", []):
    try:
        if datetime.fromisoformat(a["expires"]) < ahora:
            continue
    except Exception:
        pass
    p, tag = NIV.get(a.get("level"), (3, "warning"))
    ini = a.get("onset", "")[:16].replace("T", " ")
    avisar("aemet|%s|%s|%s" % (a.get("level"), a.get("event"), a.get("onset")), "Aviso %s: %s" % (a.get("level"), a.get("event")),
           "%s. Desde %s.%s" % (a.get("detail") or a.get("headline") or "", ini, (" " + a["instruction"]) if a.get("instruction") else ""), p, tag, horas=48)

# 2) empieza a llover cerca (radar encima de las estaciones de al lado)
R = cargar(os.path.join("datos", "radar_estaciones.json"), {})
if R:
    k = sorted(R)[-1]
    if ahora - datetime.fromisoformat(k.replace("Z", "+00:00")) < timedelta(minutes=40):
        f = R[k]
        cerca = [f.get(c, 0) for c in ("XE", "U6", "VQ")]
        if max(cerca) >= 0.5:
            mm = max(cerca)
            avisar("lluvia", "Lloviendo cerca de Salou", "El radar ve lluvia %s encima de Tarragona/Cambrils (%.1f mm/h)." % ("fuerte" if mm >= 10 else ("moderada" if mm >= 2.5 else "débil"), mm), 4 if mm >= 10 else 3, "umbrella", horas=4)

# 3) rachas fuertes medidas
for s in cargar("estaciones.json", {}).get("stations", []):
    if s.get("id") in ("XE", "U6") and (s.get("gust") or 0) >= 70:
        try:
            reciente = ahora - datetime.fromisoformat(s["t"].replace("Z", "+00:00")) < timedelta(hours=3)
        except Exception:
            reciente = False
        if reciente:
            avisar("rachas|" + loc.date().isoformat(), "Rachas de %d km/h" % round(s["gust"]), "Medido en %s a las %s." % (s["name"].split(" - ")[0], s["t"][11:16]), 4, "dash")

# 4) helada mañana (aviso por la tarde)
M = cargar("mos.json", {})
if 19 <= loc.hour <= 22:
    man = (loc.date() + timedelta(days=1)).isoformat()
    for d in M.get("days", []):
        if d.get("date") == man and d.get("min") is not None and d["min"] <= 1:
            avisar("helada|" + man, "Helada esta noche", "Mínima prevista en Salou: %.1f°." % d["min"], 3, "snowflake")

# 5) terremoto cercano
X = cargar("extras.json", {})
for q in (X.get("sismos") or {}).get("list", []):
    try:
        if q.get("mag", 0) >= 3 and q.get("km", 999) <= 100 and ahora - datetime.fromisoformat(q["t"].replace("Z", "+00:00")) < timedelta(hours=6):
            avisar("sismo|" + q["t"], "Terremoto de magnitud %.1f" % q["mag"], "A %d km de Salou (%s), %d km de profundidad." % (q["km"], q.get("region", ""), q.get("depth", 0)), 4, "earth_africa", horas=9999)
    except Exception:
        pass

# 6) niebla medida
v = X.get("visib") or {}
if v.get("fog"):
    try:
        if ahora - datetime.fromisoformat(v["t"].replace("Z", "+00:00")) < timedelta(hours=1):
            avisar("niebla|" + loc.date().isoformat(), "Niebla", "Visibilidad de %d m en el aeropuerto de Reus." % round(v["km"] * 1000), 3, "fog")
    except Exception:
        pass

if not pend:
    print("Avisos al móvil: nada nuevo")
elif not TOPIC:
    print("Avisos al móvil: falta el secreto NTFY_TOPIC (no se envía):", [p[1] for p in pend])
else:
    for clave, titulo, texto, prio, tags in pend:
        try:
            cuerpo = {"topic": TOPIC, "title": titulo, "message": texto, "priority": prio, "click": URL,
                      "tags": [t for t in tags.split(",") if t]}
            req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(cuerpo).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=20).read()
            enviados[clave] = ahora.isoformat(timespec="seconds")
            print("Avisos al móvil: enviado «%s»" % titulo)
        except Exception as e:
            print("Avisos al móvil: falló «%s»: %s" % (titulo, e))
    # limpieza
    lim = (ahora - timedelta(days=30)).isoformat()
    E["enviados"] = {k: t for k, t in enviados.items() if t >= lim}
    os.makedirs("datos", exist_ok=True)
    json.dump(E, open(EP, "w", encoding="utf-8"), ensure_ascii=False)
