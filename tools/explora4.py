import json, urllib.request, urllib.parse
def g(ds, p, n=1500):
    u = "https://analisi.transparenciacatalunya.cat/resource/%s.json?%s" % (ds, urllib.parse.urlencode(p))
    try:
        b = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read().decode()
        print("OK", ds, len(b)); print(b[:n])
    except Exception as e:
        print("ERR", ds, e)
g("yqwd-vj5e", {"$limit": 3})
g("yqwd-vj5e", {"$select": "count(*)", "$where": "nom_estat_ema='Operativa'"}, 300)
g("7bvh-jvq2", {"$limit": 5})
g("7bvh-jvq2", {"$select": "codi_variable, count(*)", "$where": "codi_estacio='XE'", "$group": "codi_variable"}, 2000)
g("4fb2-n3yi", {"$limit": 5})
