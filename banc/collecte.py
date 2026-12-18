# Banc d'essai d'Alt+E, collecte sur GitHub Actions (rien sur le PC des joueurs).
# Chaque passage collecte quelques catégories (les plus anciennes d'abord), annonces les plus RÉCENTES (tri par date),
# objets de fin de jeu (ilvl >= 75). Limites du site d'échange respectées (en-têtes X-Rate-Limit, Retry-After).
# Vie privée : seul l'OBJET est gardé ; le vendeur devient un pseudonyme illisible (HMAC avec une clé secrète),
# utile seulement pour « une annonce par vendeur » ; nom de coffre, message de chuchotement… sont retirés.
import hashlib, hmac, json, os, sys, time, urllib.error, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prix_trade as pt

LIGUE = "Conquerors of Wraeclast"
DOSSIER = os.path.join("donnees", "banc")
ANNONCES = 80
PAR_PASSAGE = int(os.environ.get("BANC_PAR_PASSAGE", "6"))
CLE = (os.environ.get("CLE_PSEUDO") or "").encode()
CATEGORIES = [(c, "rare") for c in (
    "weapon.claw", "weapon.dagger", "weapon.onesword", "weapon.oneaxe", "weapon.onemace", "weapon.spear", "weapon.flail",
    "weapon.twosword", "weapon.twoaxe", "weapon.twomace", "weapon.warstaff", "weapon.bow", "weapon.crossbow",
    "weapon.wand", "weapon.sceptre", "weapon.staff", "armour.helmet", "armour.chest", "armour.gloves", "armour.boots",
    "armour.shield", "armour.buckler", "armour.focus", "armour.quiver", "accessory.amulet", "accessory.ring",
    "accessory.belt", "jewel", "flask.life", "flask.charm")] + \
    [(c, "normal") for c in ("armour.chest", "armour.helmet", "armour.gloves", "armour.boots")]

def pseudo(nom):
    return hmac.new(CLE, (nom or "").encode(), hashlib.sha256).hexdigest()[:12] if nom else None

def anonymiser(a):
    L, it = a.get("listing") or {}, dict(a.get("item") or {})
    for k in ("id", "note", "forum_note", "league", "verified", "icon"):
        it.pop(k, None)
    return {"item": it,
            "listing": {"price": L.get("price"), "indexed": L.get("indexed"), "fee": L.get("fee"),
                        "account": {"name": pseudo((L.get("account") or {}).get("name"))}}}

def main():
    if not CLE:
        raise SystemExit("clé de pseudonymisation absente (secret CLE_EXPORT)")
    os.makedirs(DOSSIER, exist_ok=True)
    def age(c):
        f = os.path.join(DOSSIER, "%s_%s.json" % c)
        return os.path.getmtime(f) if os.path.exists(f) else 0
    for cat, rarete in sorted(CATEGORIES, key=age)[:PAR_PASSAGE]:        # les plus anciennes (ou absentes) d'abord
        q = {"query": {"status": {"option": "any"}, "filters": {"type_filters": {"filters": {
            "category": {"option": cat}, "rarity": {"option": rarete}, "ilvl": {"min": 75}}}}},
             "sort": {"indexed": "desc"}}
        try:
            s = pt.requete(pt.RECHERCHE, pt.SITE + "search/poe2/" + urllib.parse.quote(LIGUE), q, ecart=20)
            ids, annonces = s.get("result", [])[:ANNONCES], []
            for i in range(0, len(ids), 10):
                r = pt.requete(pt.FETCH, pt.SITE + "fetch/%s?query=%s" % (",".join(ids[i:i + 10]), s["id"]), ecart=3)
                annonces += [anonymiser(a) for a in r.get("result", []) if a and (a.get("listing") or {}).get("price")]
            json.dump({"categorie": cat, "rarete": rarete, "total": s.get("total"),
                       "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "annonces": annonces},
                      open(os.path.join(DOSSIER, "%s_%s.json" % (cat, rarete)), "w", encoding="utf-8"),
                      ensure_ascii=False, separators=(",", ":"))
            print(cat, rarete, "total", s.get("total"), "gardées", len(annonces), flush=True)
        except urllib.error.HTTPError as e:
            if e.code == 429:                              # trop de requêtes : on attend ce que le site demande, puis on arrête
                attente = int((e.headers or {}).get("Retry-After") or 60)
                print(cat, rarete, "limite du site atteinte : arrêt de ce passage (le site demande %d s)" % attente, flush=True)
                break                                      # le passage suivant reprendra ici (catégories les plus anciennes)
            print(cat, rarete, "ERREUR", repr(e), flush=True)
            time.sleep(60)
        except Exception as e:
            print(cat, rarete, "ERREUR", repr(e), flush=True)
            time.sleep(60)
        time.sleep(30)                                     # machines GitHub partagées : on reste très en dessous des limites

if __name__ == "__main__":
    main()
