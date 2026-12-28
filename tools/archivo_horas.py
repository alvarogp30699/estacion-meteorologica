#!/usr/bin/env python3
"""Archivo horario de lo medido (temperatura, viento, rachas) para entrenar la IA por horas.

Guarda en datos/horas_<estación>.json las horas de observacion.json (AEMET) y xema.json (Meteocat).
Clave = hora UTC en la que termina la medida. La app no carga estos archivos (solo los usa la IA).
"""
import json, os
from datetime import datetime, timedelta, timezone

DIR = "datos"
DIAS = 400


def fecha(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def guardar(nombre, horas, desplaza_min):
    if not horas:
        return
    os.makedirs(DIR, exist_ok=True)
    p = os.path.join(DIR, "horas_%s.json" % nombre)
    try:
        A = json.load(open(p, encoding="utf-8"))
    except Exception:
        A = {}
    for h in horas:
        if h.get("temp") is None:
            continue
        t = (fecha(h["t"]) + timedelta(minutes=desplaza_min)).astimezone(timezone.utc)
        if t.minute:  # solo horas en punto
            continue
        fila = {"temp": h.get("temp"), "wind": h.get("wind"), "gust": h.get("gust"), "rain": h.get("rain"),
                "hum": h.get("hum"), "pres": h.get("pres"), "dir": h.get("dir")}
        A[t.strftime("%Y-%m-%dT%H:00Z")] = {k: v for k, v in fila.items() if v is not None}
    lim = (datetime.now(timezone.utc) - timedelta(days=DIAS)).strftime("%Y-%m-%dT%H:00Z")
    A = {k: v for k, v in sorted(A.items()) if k >= lim}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(A, f, separators=(",", ":"))
    print("Archivo", nombre, ":", len(A), "horas")


def boya():
    """Boya de Tarragona: temperatura del agua y olas por horas (la boya solo da las últimas 36 h)."""
    try:
        B = json.load(open("boya.json", encoding="utf-8"))
    except Exception as e:
        print("Boya:", e)
        return
    os.makedirs(DIR, exist_ok=True)
    p = os.path.join(DIR, "horas_boya.json")
    try:
        A = json.load(open(p, encoding="utf-8"))
    except Exception:
        A = {}
    for h in B.get("hours") or []:
        if h.get("temp") is None:
            continue
        k = fecha(h["t"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        A.setdefault(k, {})["sst"] = round(h["temp"], 2)
    if B.get("wave_h") is not None and B.get("wave_time"):
        k = fecha(B["wave_time"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        A.setdefault(k, {}).update({"wh": B["wave_h"], "wdir": B.get("wave_dir"), "wper": B.get("wave_t")})
    lim = (datetime.now(timezone.utc) - timedelta(days=DIAS)).strftime("%Y-%m-%dT%H:00Z")
    A = {k: v for k, v in sorted(A.items()) if k >= lim}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(A, f, separators=(",", ":"))
    print("Archivo boya:", len(A), "horas")


def main():
    boya()
    # arranque: las ~96 h que ya guarda historial.json (Reus)
    try:
        H = json.load(open("historial.json", encoding="utf-8")).get("hours") or {}
        guardar("aemet", [dict(v, t=k) for k, v in H.items()], 0)
    except Exception as e:
        print("Historial:", e)
    try:
        guardar("aemet", json.load(open("observacion.json", encoding="utf-8")).get("hours"), 0)
    except Exception as e:
        print("AEMET:", e)
    try:
        # en la XEMA la hora marca el inicio de la hora: se guarda la temperatura de la lectura de en punto
        # como la de esa hora (es la misma convención que usa el modelo para el valor instantáneo)
        guardar("meteocat", json.load(open("xema.json", encoding="utf-8")).get("hours"), 0)
    except Exception as e:
        print("Meteocat:", e)


if __name__ == "__main__":
    main()
