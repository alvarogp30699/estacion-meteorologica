import urllib.request, re
def g(u, n=3000):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 estacion-meteorologica"}), timeout=25)
        b = r.read().decode("iso-8859-1", "replace")
        print("OK", r.status, u, len(b), r.headers.get("Content-Type")); return b
    except Exception as e:
        print("ERR", u, e); return ""
b = g("https://aerobiologia.cat/pia/es/api")
t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", b, flags=re.S); t = re.sub(r"<[^>]+>", " ", t); t = re.sub(r"\s+", " ", t)
i = t.find("API"); print(t[i:i+4000])
print(sorted(set(re.findall(r'https?://[^"\'<> ]*api[^"\'<> ]*', b)))[:30])
b = g("https://aerobiologia.cat/pia/ca/rss-xac"); print(b[:2500])
