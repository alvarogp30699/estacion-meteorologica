import urllib.request
r = urllib.request.urlopen(urllib.request.Request("https://aerobiologia.cat/api/v0/forecast/tarragona/es/xml", headers={"User-Agent": "Mozilla/5.0 estacion-meteorologica"}), timeout=25)
b = r.read().decode("utf-8", "replace"); print(len(b)); print(b[:6000])
