import json, urllib.request, urllib.parse
B = "https://analisi.transparenciacatalunya.cat/resource/tasf-thgu.json?"
for q in [{"$limit": "3", "$order": "data DESC"},
          {"$select": "nom_estacio,codi_eoi,municipi,latitud,longitud,count(*)", "$where": "municipi like '%Vila-seca%' OR municipi like '%Tarragona%' OR municipi like '%Salou%' OR municipi like '%Cambrils%' OR municipi like '%Constant%' OR municipi like '%Reus%'", "$group": "nom_estacio,codi_eoi,municipi,latitud,longitud", "$limit": "50"},
          {"$where": "municipi like '%Vila-seca%'", "$order": "data DESC", "$limit": "8"}]:
    try:
        with urllib.request.urlopen(B + urllib.parse.urlencode(q), timeout=40) as r:
            print(json.dumps(json.load(r), ensure_ascii=False)[:3000])
    except Exception as e:
        print("ERR", q, e)
for u in ["https://air-quality-api.open-meteo.com/v1/air-quality?latitude=41.0765&longitude=1.1414&hourly=european_aqi,pm10,pm2_5,nitrogen_dioxide,ozone,sulphur_dioxide,dust&past_days=92&forecast_days=1"]:
    try:
        with urllib.request.urlopen(u, timeout=40) as r:
            d = json.load(r); print("OM", len(d["hourly"]["time"]), d["hourly"]["time"][0], {k: v[:3] for k, v in d["hourly"].items() if k != "time"})
    except Exception as e:
        print("ERR OM", e)
