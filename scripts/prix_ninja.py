# Récupère les prix PoE2 publiés par poe.ninja et les écrit dans donnees/prix_ninja.json (lancé toutes les heures
# par GitHub Actions). LootOverlay lit ce fichier en premier : une seule source pour tout le monde.
import json, os, time, urllib.parse, urllib.request

LIGUE = "Conquerors of Wraeclast"
UA = {"User-Agent": "loot-overlay/1.0"}
ECHANGE = ["Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems", "Essences", "SoulCores",
           "Idols", "Runes", "Ritual", "Expedition", "Delirium", "Breach", "Verisium", "Forgemarks"]
UNIQUES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueJewels", "UniqueFlasks", "UniqueCharms",
           "UniqueTablets"]

def lire(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30))

sortie = {"t": time.time(), "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "ligue": LIGUE,
          "echange": {}, "uniques": {}, "images": {}}   # images : nom en minuscules -> adresse de l'icône
for t in ECHANGE:
    try:
        d = lire("https://poe.ninja/poe2/api/economy/exchange/current/overview?league=%s&type=%s"
                 % (urllib.parse.quote(LIGUE), t))
    except Exception as e:
        print("échange", t, e); continue
    for i in d.get("items", []):
        if i.get("image"):
            sortie["images"][i["name"].lower()] = i["image"]
    sortie["echange"][t] = {"items": [{"id": i["id"], "name": i["name"]} for i in d.get("items", [])],
                            "lines": [{"id": l["id"], "primaryValue": l["primaryValue"]} for l in d.get("lines", [])],
                            "core": {"rates": d.get("core", {}).get("rates", {})}}
for t in UNIQUES:
    try:
        d = lire("https://poe.ninja/poe2/api/economy/stash/current/item/overview?league=%s&type=%s"
                 % (urllib.parse.quote(LIGUE), t))
    except Exception as e:
        print("uniques", t, e); continue
    for l in d.get("lines", []):
        if l.get("corrupted") or not l.get("name") or not l.get("baseType"):
            continue
        k = "%s|%s" % (l["name"].lower(), l["baseType"].lower())
        if l.get("icon"):
            sortie["images"].setdefault(l["name"].lower(), l["icon"])
        v = [float(l.get("primaryValue") or 0), int(l.get("listingCount") or 0)]
        if k not in sortie["uniques"] or v[1] > sortie["uniques"][k][1]:
            sortie["uniques"][k] = v
if not sortie["echange"] and not sortie["uniques"]:
    raise SystemExit("poe.ninja injoignable : fichier inchangé")
os.makedirs("donnees", exist_ok=True)
json.dump(sortie, open("donnees/prix_ninja.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("ok", len(sortie["echange"]), "types d'échange,", len(sortie["uniques"]), "uniques")
