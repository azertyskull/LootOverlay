# Vérif. de prix (Alt+E) : survole un objet (inventaire, stash, sol...), Alt+E.
# Le texte de l'objet (copie du jeu) est découpé en lignes de stats, toutes cochées, cherchées à ~90 % de leur valeur
# sur le site d'échange officiel ; la liste va de la moins chère à la plus chère ; l'œil ouvre l'objet du vendeur
# à côté du tien pour comparer. Mêmes garde-fous que les uniques : limiteur partagé, cache du jour.
import json, math, os, queue, re, sys, threading, time, urllib.parse, webbrowser
import tkinter as tk
import prix_trade
from prix_trade import SITE, RECHERCHE, FETCH, requete, donnees_du_jour, aujourdhui, lire_json

FOND, BORD, GRIS, TEXTE, OR, VERT, ROUGE = "#0e0e12", "#4a3a1c", "#8a8f98", "#e6e2d6", "#f2c14e", "#7fd77f", "#ff7b72"
LIGNE, SURVOL = "#16161c", "#1f1f28"
RARETE = {"Unique": "#d98a3a", "Rare": "#f2e27a", "Magic": "#8888ff", "Normal": "#c8c8c8", "Currency": "#cbb57c",
          "Gem": "#1ba29b"}
POURCENT = 0.9                       # les stats sont cherchées à 90 % de la valeur de ton objet
MAX_ANNONCES = 20                    # 2 pages de 10 au plus : lisible, et peu de requêtes
ECART_MANUEL = 2.0                  # tes recherches à toi : 2 s mini entre deux (les limites de GGG restent la règle)
SUFFIXES = {"implicit": "implicit", "rune": "rune", "augmented": "rune", "enchant": "enchant", "enchanted": "enchant",
            "crafted": "crafted", "fractured": "fractured", "desecrated": "desecrated"}
RE_NOMBRE = re.compile(r"[+-]?\d+(?:[.,]\d+)?")                     # « 1.5 » (anglais) ou « 1,5 » (français)
RE_PLAGE = re.compile(r"\((-?[\d.]+)[-—–](-?[\d.]+)\)")          # copie avancée : "+35(30-39) to maximum Life"
RE_BALISE = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")              # annonces : "[Resistances|Fire Resistance]"

def sans_focus(w):
    """La fenêtre ne prend jamais le focus (même quand on clique dedans) : le jeu le garde, et ne ferme donc pas
    le stash / l'inventaire (PoE2 ferme ses panneaux quand il perd le focus)."""
    import ctypes
    u = ctypes.windll.user32
    w.update_idletasks()
    h = u.GetParent(w.winfo_id())
    u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) | 0x08000000 | 0x80)   # NOACTIVATE + TOOLWINDOW

def propre(t):
    return RE_BALISE.sub(r"\1", t or "").strip()

def modele(t):
    """'+35 to maximum Life' -> '# to maximum life' (comparaison sans les nombres)."""
    t = t.replace("’", "'").replace("‘", "'")                 # apostrophe typographique du jeu = droite du site
    return re.sub(r"\s+", " ", RE_NOMBRE.sub("#", t)).strip().lower()

def nombres(t):
    return [float(x.replace(",", ".")) for x in RE_NOMBRE.findall(t)]

# ---------- lecture du texte copié ----------
# libellés du texte copié, en anglais ou en français (« Rareté : Rare », apostrophe droite ou typographique)
_A = "['’]"
LIB = {"classe": r"(?:Item Class|Classe d%sobjets?)" % _A, "rarete": r"(?:Rarity|Raret[ée])",
       "ilvl": r"(?:Item Level|Niveau (?:d%s|de l%s)objet)" % (_A, _A), "pile": r"(?:Stack Size|Taille de (?:la )?pile)",
       "qualite": r"(?:Quality|Qualit[ée])", "ar": r"(?:Armour|Armure)", "ev": r"(?:Evasion Rating|[ÉE]vasion)",
       "es": r"(?:Energy Shield|Bouclier d%s[ée]nergie)" % _A, "chasses": r"(?:Sockets|Ch[aâ]sses|Emplacements)",
       "aps": r"(?:Attacks per Second|Attaques par seconde)", "block": r"(?:Block chance|Chance de blocage)",
       "spirit": r"(?:Spirit|Esprit)", "crit": r"(?:Critical Hit Chance|Chance de coup critique)", "phys": r"(?:Physical Damage|D[ée]g[aâ]ts physiques)",
       "ele": r"(?:Elemental Damage|Fire Damage|Cold Damage|Lightning Damage|D[ée]g[aâ]ts [ée]l[ée]mentaires"
           r"|D[ée]g[aâ]ts de (?:feu|froid|foudre))", "chaos": r"(?:Chaos Damage|D[ée]g[aâ]ts de chaos)"}

def _champ(cle, t, rx=r"(.+)$"):
    return re.search(r"^\s*%s\s*:\s*%s" % (LIB[cle], rx), t, re.M | re.I)

def lire_objet(texte):
    """Texte de Ctrl+C / Ctrl+Alt+C (jeu en anglais ou en français) -> dict, ou None si ce n'est pas un objet."""
    import langue
    if not langue.est_objet(texte):
        return None
    t = texte.replace("\r", "")
    sections = [[l.strip() for l in s.strip().split("\n") if l.strip()] for s in t.split("--------")]
    tete = sections[0]
    o = {"classe": "", "rarete": langue.rarete(t), "nom": "", "base": "", "ilvl": 0, "lignes": [], "texte": t,
         "corrompu": any(re.search(r"^\s*%s\s*$" % c, t, re.M) for c in langue.CORROMPU)}
    i = 0
    for k, l in enumerate(tete):
        m = re.match(r"^\s*%s\s*:\s*(.+)$" % LIB["classe"], l, re.I)
        if m: o["classe"] = m.group(1).strip()
        if langue.RE_RARETE.match(l): i = k
    noms = tete[i + 1:]
    o["nom"] = noms[0] if noms else ""
    o["base"] = noms[1] if len(noms) > 1 else o["nom"]
    m = _champ("ilvl", t, r"(\d+)")
    o["ilvl"] = int(m.group(1)) if m else 0
    o["pile"] = langue.pile(t)
    m = _champ("qualite", t, r"\+?(\d+)\s*%")
    o["qualite"] = int(m.group(1)) if m else 0
    # bases à craft : défense (qualité comprise, telle qu'affichée) et nombre de chasses
    o["defense"] = {}
    for cle in ("ar", "ev", "es"):
        m = _champ(cle, t, r"(\d+)")
        if m:
            o["defense"][cle] = int(m.group(1))
    m = _champ("chasses", t)
    o["chasses"] = len(re.findall(r"\b[A-Za-z]\b", m.group(1))) if m else 0
    # autres propriétés qui fixent la valeur : blocage (boucliers), Esprit, critique et vitesse locaux (armes)
    o["props"] = {}
    for cle in ("block", "spirit", "crit", "aps"):
        m = _champ(cle, t, r"\+?([\d.,]+)")
        if m:
            o["props"][cle] = float(m.group(1).replace(",", "."))
    # armes : DPS (dégâts moyens x attaques par seconde), comme le site d'échange le calcule
    aps = _champ("aps", t, r"([\d.,]+)")
    if aps:
        def moyenne(ligne):
            return sum((int(a) + int(b)) / 2 for a, b in re.findall(r"(\d+)-(\d+)", ligne))
        def total(cle):
            return sum(moyenne(m.group(1)) for m in re.finditer(r"^\s*%s\s*:\s*(.+)$" % LIB[cle], t, re.M | re.I))
        phys, ele, chaos = total("phys"), total("ele"), total("chaos")
        a = float(aps.group(1).replace(",", "."))
        o["dps"] = {"dps": round((phys + ele + chaos) * a, 1), "pdps": round(phys * a, 1), "edps": round(ele * a, 1)}
    # lignes de stats : tout ce qui suit « Item Level / Niveau d'objet » (avant : exigences, propriétés)
    apres = False
    for s in sections[1:]:
        if any(re.match(r"^\s*%s\s*:" % LIB["ilvl"], l, re.I) for l in s):
            apres = True
            continue
        if not apres:
            continue
        genre = None
        sec_ok = False
        for l in s:
            if l.startswith("{"):                                  # en-tête de la copie avancée
                genre = langue.genre_mod(l) or "explicit"
                continue
            if l.startswith(langue.A_IGNORER) or l.startswith("("):
                continue
            g = genre or "explicit"
            m = re.search(r"\s*\(([^()]+)\)\s*$", l)
            if m and langue.genre_mod(m.group(1)):
                g = langue.genre_mod(m.group(1)); l = l[:m.start()]
            l = RE_PLAGE.sub("", l).strip()
            if l and l[0].islower() and o["lignes"] and o["lignes"][-1]["genre"] == g and sec_ok:
                o["lignes"][-1]["texte"] += " " + l           # suite de la stat précédente (texte sur 2 lignes)
            elif l:
                o["lignes"].append({"texte": l, "genre": g})
            sec_ok = bool(l)
    return o

# ---------- correspondance avec les stats du site ----------
# châsses qu'on peut AJOUTER avec l'Orbe de l'artificier, par catégorie du site d'échange.
# Sources : maxroll (runes-and-soul-cores, mai 2026) : torse 2, armes à deux mains 2, armes à une main 1, casques /
# gants / bottes 1, boucliers et focus 1 ; poe2db (Artificer's Orb) : « arme martiale, baguette, bâton ou armure ».
# Au drop : très rarement +1 au-delà (cartes de haut niveau) ; corruption : +1 au-delà possible (maxroll).
# None = inconnu (non confirmé par une source).
SOCKETS = {
    "weapon.claw": (1, "sûr"), "weapon.dagger": (1, "sûr"), "weapon.onesword": (1, "sûr"), "weapon.oneaxe": (1, "sûr"),
    "weapon.onemace": (1, "sûr"), "weapon.spear": (1, "sûr"), "weapon.flail": (1, "sûr"), "weapon.wand": (1, "sûr"),
    "weapon.twosword": (2, "sûr"), "weapon.twoaxe": (2, "sûr"), "weapon.twomace": (2, "sûr"), "weapon.warstaff": (2, "sûr"),
    "weapon.bow": (2, "sûr"), "weapon.crossbow": (2, "sûr"), "weapon.staff": (2, "sûr"),
    "weapon.sceptre": (None, "inconnu"), "weapon.talisman": (None, "inconnu"), "weapon.rod": (None, "inconnu"),
    "weapon.trap": (None, "inconnu"), "weapon.unarmed": (None, "inconnu"),
    "armour.helmet": (1, "sûr"), "armour.chest": (2, "sûr"), "armour.gloves": (1, "sûr"), "armour.boots": (1, "sûr"),
    "armour.shield": (1, "sûr"), "armour.towershield": (1, "sûr"), "armour.targe": (1, "sûr"), "armour.crestshield": (1, "sûr"),
    "armour.focus": (1, "sûr"), "armour.buckler": (None, "inconnu"), "armour.quiver": (0, "guide"),
    "accessory.amulet": (0, "sûr"), "accessory.ring": (0, "sûr"), "accessory.belt": (0, "sûr"),
    "jewel": (0, "sûr"), "flask.life": (0, "sûr"), "flask.mana": (0, "sûr"), "flask.charm": (0, "sûr"),
}

def sockets_ajoutables(categorie):
    """-> (nombre ajoutable ou None, statut) ; une catégorie inconnue de la table : (None, "inconnu")."""
    return SOCKETS.get(categorie or "", (None, "inconnu"))

def _q20(v, q, inc):
    """Valeur ramenée à 20 % de qualité, comme le site d'échange : v × (1 + 0,2 + inc) / (1 + q + inc)."""
    if q >= 20 or not v:
        return v
    return round(v * (1.2 + inc) / (1 + q / 100 + inc))

def _inc_local(o, mots):
    """Somme des « % increased » locaux qui touchent cette propriété (pour la ramener à 20 % de qualité)."""
    tot = 0.0
    for l in o["lignes"]:
        t = l["texte"].lower()
        if "increased" in t or "augmentation" in t:
            if any(m in t for m in mots) and "global" not in t:
                n = nombres(l["texte"])
                if n:
                    tot += n[0] / 100
    return tot

# ---------- pseudo-stats (comme le site d'échange) : les stats qui s'ADDITIONNENT, toutes sources confondues ----------
# (implicite, explicite, fracturée, désacralisée, craftée, rune, enchantement). Une résistance au feu à 30 % peut venir
# d'un mod « feu », d'un « feu et froid » ou d'un « toutes les résistances » : la recherche par mod ratait les autres.
_P = "pseudo.pseudo_total_"
PSEUDO_SOURCES = {
    "#% to fire resistance": [("fire_resistance", 1), ("elemental_resistance", 1)],
    "#% to cold resistance": [("cold_resistance", 1), ("elemental_resistance", 1)],
    "#% to lightning resistance": [("lightning_resistance", 1), ("elemental_resistance", 1)],
    "#% to fire and cold resistances": [("fire_resistance", 1), ("cold_resistance", 1), ("elemental_resistance", 2)],
    "#% to fire and lightning resistances": [("fire_resistance", 1), ("lightning_resistance", 1), ("elemental_resistance", 2)],
    "#% to cold and lightning resistances": [("cold_resistance", 1), ("lightning_resistance", 1), ("elemental_resistance", 2)],
    "#% to all elemental resistances": [("fire_resistance", 1), ("cold_resistance", 1), ("lightning_resistance", 1),
                                        ("elemental_resistance", 3)],
    "#% to chaos resistance": [("chaos_resistance", 1)],
    "# to maximum life": [("life", 1)],
    "# to maximum mana": [("mana", 1)],
    "# to strength": [("strength", 1)], "# to dexterity": [("dexterity", 1)], "# to intelligence": [("intelligence", 1)],
    "# to strength and dexterity": [("strength", 1), ("dexterity", 1)],
    "# to strength and intelligence": [("strength", 1), ("intelligence", 1)],
    "# to dexterity and intelligence": [("dexterity", 1), ("intelligence", 1)],
    "# to all attributes": [("strength", 1), ("dexterity", 1), ("intelligence", 1)],
}
PSEUDO_NOMS = {"elemental_resistance": "+#% total Elemental Resistance", "chaos_resistance": "+#% total to Chaos Resistance",
               "life": "+# total maximum Life", "mana": "+# total maximum Mana", "strength": "+# total to Strength",
               "dexterity": "+# total to Dexterity", "intelligence": "+# total to Intelligence"}
GENRES_PSEUDO = ("explicit", "implicit", "fractured", "desecrated", "crafted", "rune", "enchant")

def pseudos(lignes):
    """[{'texte', 'genre'}] -> ({id pseudo: total}, {index de ligne: [ids pseudo]})."""
    tot, src = {}, {}
    for i, l in enumerate(lignes):
        if l.get("genre") not in GENRES_PSEUDO:
            continue
        m = modele(l["texte"])
        m = _VERS_EN.get(m, m)
        m = m.lstrip("+")
        if m not in PSEUDO_SOURCES:
            continue
        v = nombres(l["texte"])
        if not v:
            continue
        for cle, k in PSEUDO_SOURCES[m]:
            tot[_P + cle] = tot.get(_P + cle, 0) + v[0] * k
            src.setdefault(i, []).append(_P + cle)
    return tot, src

def preparer(o, stats):
    """Catégorie, lignes de propriétés (défenses à 20 % de qualité, DPS, blocage, Esprit, critique, vitesse,
    châsses, qualité) et identifiants de stats du site : sur place. Chaque propriété est cochable (filtre local)."""
    o["categorie"] = stats.categorie(o["classe"])
    local = (o["categorie"] or "").startswith(("weapon", "armour"))
    if not any(l.get("genre") == "prop" for l in o["lignes"]):
        q = o.get("qualite", 0)
        props = []
        fr = prix_trade.LANGUE == "fr"
        NOMS_FR = {"Total DPS (q20)": "DPS total (q20)", "Physical DPS (q20)": "DPS physique (q20)",
                   "Elemental DPS": "DPS élémentaire", "Armour (q20)": "Armure (q20)", "Evasion Rating (q20)": "Évasion (q20)",
                   "Energy Shield (q20)": "Bouclier d'énergie (q20)", "Block chance": "Chance de blocage", "Spirit": "Esprit",
                   "Critical Hit Chance": "Chance de coup critique", "Attacks per Second": "Attaques par seconde",
                   "Sockets": "Châsses", "Quality": "Qualité"}
        def ajoute(id_, nom, v, exact=False, entier=True):
            nom = NOMS_FR.get(nom, nom) if fr else nom
            if v:
                props.append({"texte": "%s: %s" % (nom, ("%d" % v) if entier else ("%g" % v)), "genre": "prop", "id": id_,
                              "val": v, "min": v if exact else minimum(v, POURCENT), "exact": exact})
        if o.get("dps"):
            pd = _q20(o["dps"].get("pdps"), q, _inc_local(o, ("physical damage", "dégâts physiques")))
            ed = o["dps"].get("edps") or 0
            ajoute("prop.dps", "Total DPS (q20)", round((pd or 0) + ed + (o["dps"]["dps"] - (o["dps"].get("pdps") or 0) - ed), 1), entier=False)
            ajoute("prop.pdps", "Physical DPS (q20)", pd, entier=False)
            ajoute("prop.edps", "Elemental DPS", ed, entier=False)
        noms_def = {"ar": ("Armour", ("armour", "armure")), "ev": ("Evasion Rating", ("evasion", "évasion")),
                    "es": ("Energy Shield", ("energy shield", "bouclier d"))}
        for cle, (nom, mots) in noms_def.items():
            if cle in o.get("defense", {}):
                ajoute("prop." + cle, nom + " (q20)", _q20(o["defense"][cle], q, _inc_local(o, mots)))
        pr = o.get("props", {})
        ajoute("prop.block", "Block chance", pr.get("block"), entier=False)
        ajoute("prop.spirit", "Spirit", pr.get("spirit"))
        if o.get("dps"):
            ajoute("prop.crit", "Critical Hit Chance", pr.get("crit"), entier=False)
            ajoute("prop.aps", "Attacks per Second", pr.get("aps"), entier=False)
        if o.get("chasses"):
            ajoute("prop.rune_sockets", "Sockets", o["chasses"], exact=True)
        if q:
            ajoute("prop.quality", "Quality", q, exact=True)
        o["lignes"] = props + o["lignes"]
    if not any(l.get("genre") == "pseudo" for l in o["lignes"]):
        tot, src = pseudos(o["lignes"])
        nouv = []
        for cle, nom in PSEUDO_NOMS.items():
            v = tot.get(_P + cle)
            # une pseudo n'apporte quelque chose que si elle additionne PLUSIEURS sources (sinon c'est la stat elle-même)
            n_src = sum(1 for ids in src.values() if _P + cle in ids)
            if v and n_src >= 1:
                officiel = getattr(stats, "textes", {}).get(_P + cle) or nom       # texte du site, dans la langue du jeu
                nouv.append({"texte": officiel.replace("#", "%g" % v, 1), "genre": "pseudo", "id": _P + cle, "val": v,
                             "min": minimum(v, POURCENT), "sources": n_src})
        for i, ids in src.items():                         # ses sources : comptées dans la pseudo, pas en double
            o["lignes"][i]["dans_pseudo"] = True
        k = sum(1 for l in o["lignes"] if l.get("genre") == "prop")
        o["lignes"] = o["lignes"][:k] + nouv + o["lignes"][k:]
    n_aj, sur = sockets_ajoutables(o["categorie"])
    o["socket_drop"] = bool(n_aj is not None and not o.get("corrompu") and (o.get("chasses") or 0) > n_aj)
    for l in o["lignes"]:
        if l.get("genre") == "prop":
            continue
        t = stats.trouver(l["texte"], l["genre"], local)
        if t:
            l["id"], v = t
            if v is not None and v > 0:
                l["val"] = v
                l["min"] = minimum(v, POURCENT)
    return o

# stats d'arme déjà comptées dans son DPS (dégâts ajoutés, % de dégâts physiques, vitesse d'attaque)
RE_DANS_DPS = re.compile(r"^adds # to # (physical|fire|cold|lightning|chaos) damage$|^#% increased physical damage$"
                         r"|^#% increased attack speed$")

def choix_initial(o):
    """Ce qu'Alt+E coche au départ : toutes les stats reconnues (pas les runes ni le DPS physique / élémentaire seul) ;
    objet blanc : mode Chance (aucune stat) ou Craft (chasses + défense)."""
    blanc = o["rarete"] == "Normal"
    props = any(l.get("genre") == "prop" for l in o["lignes"])
    mode = ("craft" if props else "chance") if blanc else None
    # propriétés cochées d'office : DPS, défenses, blocage, Esprit ; châsses seulement si elles sont rares (drop)
    hors = {"prop.pdps", "prop.edps", "prop.crit", "prop.aps", "prop.quality"}
    if not o.get("socket_drop"):
        hors.add("prop.rune_sockets")
    lignes = [bool(l.get("id")) and not blanc and l.get("genre") != "rune" and l.get("id") not in hors
              and not l.get("dans_pseudo") for l in o["lignes"]]
    cat = o.get("categorie") or ""
    if not blanc and o["rarete"] != "Unique" and not cat.startswith("jewel"):
        # comme un joueur qui cherche : seulement ce qui fait le prix. Les stats mineures (vie par mort, seuil
        # d'étourdissement, précision…) et l'implicite de la base restent dans la comparaison, pas dans la recherche :
        # exiger les 7 stats ne trouvait que l'objet lui-même et 1 ou 2 annonces trop chères.
        arme = cat.startswith("weapon") and any(l.get("id") == "prop.dps" for l in o["lignes"])
        def compte(i, l):
            if not lignes[i] or l.get("genre") == "implicit":
                return False
            if arme and l.get("genre") != "prop" and RE_DANS_DPS.search(modele(l["texte"])):
                return False                               # déjà dans le DPS de l'arme
            return True
        cands = [i for i, l in enumerate(o["lignes"]) if compte(i, l)]
        forts = [i for i in cands if o["lignes"][i].get("genre") == "prop" or poids(o["lignes"][i]) >= 1.5]
        if not arme and len([i for i in forts if o["lignes"][i].get("genre") != "prop"]) < 2:
            # (une arme a déjà son DPS : il résume l'essentiel, on n'ajoute pas de stats mineures)
            # peu de stats majeures : les 3 plus importantes
            reste = sorted((i for i in cands if i not in forts), key=lambda i: -poids(o["lignes"][i]))
            forts += reste[:max(0, 3 - len([i for i in forts if o["lignes"][i].get("genre") != "prop"]))]
        lignes = [i in forts for i in range(len(o["lignes"]))]
    if blanc:
        lignes = [mode == "craft" and l.get("genre") == "prop" and l.get("id") != "prop.quality" for l in o["lignes"]]
    return {"lignes": lignes, "base": blanc, "ilvl": blanc and bool(o.get("ilvl")), "mode": mode, "corrompu": True}

def parcourir(recherches, etapes, combien=10, a_moi=lambda a: False, continuer=lambda: True, avant=lambda k, note: None):
    """Les paliers d'Alt+E : on s'arrête dès ASSEZ annonces (d'autres joueurs), sinon on élargit en gardant
    les annonces déjà trouvées. -> (corps, résultat, note) ou None si interrompu."""
    cumul, c = [], None
    for k, (corps, note) in enumerate(etapes):
        if not continuer():
            return None
        avant(k, note)
        c = recherches.chercher(corps, combien)
        if k and cumul:                            # annonces des étapes précédentes (les plus proches) d'abord
            vus = {a.get("id") for a in cumul}
            c = dict(c, annonces=cumul + [a for a in c["annonces"] if a.get("id") not in vus],
                     total=max(c["total"], len(cumul)))
        cumul = c["annonces"]
        autres = [a for a in c["annonces"] if not a_moi(a)]
        # au moins 2 annonces avec tes stats : ce sont les vraies comparables (élargir mélangerait des objets
        # moins bons : un joyau à 3 bons mods vaut bien moins que le même à 4) ; sinon on élargit et on garde tout
        if len(autres) >= ASSEZ or k == len(etapes) - 1:
            return corps, c, note
    return None

class Stats:
    def __init__(self, dossier):
        st = donnees_du_jour(dossier, "trade_stats.json", "data/stats")
        _traduire_poids(dossier, st)
        self.index, self.alts = {}, {}
        self.textes = {}                                   # id -> texte officiel dans la langue du jeu (pseudo...)
        for g in st:
            for e in g["entries"]:
                self.textes.setdefault(e["id"], e["text"])
                if e.get("option"):
                    continue
                m = modele(e["text"].replace("\n", " "))
                prem = self.index.setdefault(g["id"], {}).setdefault(m, e["id"])
                if prem != e["id"]:
                    # même texte, plusieurs stats sur le site (ex. « #% increased Critical Hit Chance » : globale ET
                    # locale d'arme) : on ne sait pas laquelle porte l'objet -> la recherche accepte l'une OU l'autre
                    self.alts.setdefault(prem, [prem]).append(e["id"])
        fi = donnees_du_jour(dossier, "trade_filters.json", "data/filters")
        self.categories = {}
        for f in fi:
            for x in f["filters"]:
                if x["id"] == "category":
                    self.categories = {o["text"].lower(): o["id"] for o in x["option"]["options"] if o["id"]}

    def categorie(self, classe):
        """« Rings » / « Anneaux » / « Bâtons de combat » -> catégorie du site d'échange (anglais ou français)."""
        c = classe.lower().strip()
        rempl = {"quarterstaves": "quarterstaff", "staves": "staff", "foci": "focus", "body armours": "body armour",
                 "jewels": "any jewel", "one hand maces": "one-handed mace", "two hand maces": "two-handed mace",
                 "one hand swords": "one-handed sword", "two hand swords": "two-handed sword",
                 "one hand axes": "one-handed axe", "two hand axes": "two-handed axe", "precursor tablets": "tablet",
                 "waystones": "waystone", "shields": "any shield"}
        sing = " ".join(re.sub(r"(?:s|x)$", "", w) for w in c.split())          # pluriel : chaque mot (français)
        for essai in (rempl.get(c), c, sing, c[:-1] if c.endswith("s") else None, c[:-2] if c.endswith("es") else None):
            if essai and essai in self.categories:
                return self.categories[essai]
        import difflib
        proche = difflib.get_close_matches(sing, list(self.categories), n=1, cutoff=.85)
        return self.categories[proche[0]] if proche else None

    def trouver(self, ligne, genre, local):
        """-> (id de stat, valeur) ou None."""
        t = ligne
        vals = nombres(t)
        v = sum(vals) / len(vals) if vals else None              # "Adds 10 to 20" : le site prend la moyenne
        for g in ([genre, "explicit"] if genre != "explicit" else ["explicit"]):
            idx = self.index.get(g, {})
            tl = t.lower().replace("’", "'")              # l'OCR lit les info-bulles en majuscules
            neg = (tl.replace("reduced", "increased") if "reduced" in tl else
                   re.sub(r"de réduction d(?:e |u |es |e l')", lambda m: "d'augmentation " + m.group(0)[13:], tl)
                   if "de réduction" in tl else None)               # « 10% de Réduction de X » = −10% d'Augmentation de X
            for txt, signe in ((t, 1), (neg, -1) if neg else (None, 1)):
                if not txt:
                    continue
                m = modele(txt)
                for cle in ((m + " (local)", m) if local else (m, m + " (local)")):
                    if cle in idx:
                        return idx[cle], (v * signe if v is not None else None)
        return None

# ---------- recherche ----------
def minimum(v, pourcent):
    m = v * pourcent
    return math.floor(m) if float(v).is_integer() else round(m, 1)

def construire(o, stats, choix, pourcent=POURCENT, au_moins=None):
    """choix : {'lignes': [bool], 'base': bool, 'ilvl': bool}. -> corps de la requête de recherche.
    au_moins : N -> l'objet doit avoir au moins N des stats cochées (pas forcément toutes)."""
    # blanc (chance / craft) : achat immédiat uniquement ; sinon toutes les annonces (achat direct compris)
    q = {"status": {"option": "securable" if o["rarete"] == "Normal" else "any"}, "filters": {}}
    if o["rarete"] == "Unique":
        q["name"], q["type"] = o["nom"], o["base"]
    elif choix.get("base") or not o.get("categorie") or (o.get("categorie") or "").startswith("jewel"):
        q["type"] = o["base"]                              # un joyau se compare à un joyau du même type
    if o["rarete"] != "Unique" and o.get("categorie"):
        q["filters"]["type_filters"] = {"filters": {"category": {"option": o["categorie"]}}}
    if o["rarete"] in ("Rare", "Magic", "Normal"):
        q["filters"].setdefault("type_filters", {"filters": {}})["filters"]["rarity"] = {
            "option": "normal" if o["rarete"] == "Normal" else "nonunique"}
    if choix.get("ilvl") and o["ilvl"]:
        q["filters"].setdefault("type_filters", {"filters": {}})["filters"]["ilvl"] = {"min": o["ilvl"]}
    if choix.get("corrompu") and o["rarete"] != "Unique":   # corrompu comme le tien (une châsse de corruption ≠ de drop)
        q["filters"].setdefault("misc_filters", {"filters": {}})["filters"]["corrupted"] = {
            "option": "true" if o.get("corrompu") else "false"}
    if o["rarete"] == "Unique" and not o.get("corrompu") and not o.get("chasses") and not o.get("qualite"):
        # unique naturel : comparé à des exemplaires naturels (non corrompus, sans chasse ni qualité)
        for g, f in prix_trade.FILTRES_NATUREL.items():
            for k, val in f["filters"].items():
                q["filters"].setdefault(g, {"filters": {}})["filters"][k] = dict(val)
    filtres = []
    for l, on in zip(o["lignes"], choix["lignes"]):
        if on and l.get("id", "").startswith("prop."):     # châsses, défenses, DPS, blocage, Esprit, critique...
            mini = l["val"] if l.get("exact") else minimum(l["val"], pourcent)
            groupe = "type_filters" if l["id"] == "prop.quality" else "equipment_filters"
            q["filters"].setdefault(groupe, {"filters": {}})["filters"][l["id"][5:]] = {"min": mini}
            continue
        if on and l.get("id"):
            f = {"id": l["id"]}
            if l.get("val") is not None:
                f["value"] = {"min": minimum(l["val"], pourcent)}
            filtres.append(f)
    if filtres:
        alts = getattr(stats, "alts", {}) if stats else {}
        if au_moins:
            q["stats"] = [{"type": "count", "value": {"min": au_moins}, "filters": filtres}]
        else:
            simples = [f for f in filtres if f["id"] not in alts]
            q["stats"] = [{"type": "and", "filters": simples}] if simples else []
            for f in filtres:                              # stat ambiguë : l'une OU l'autre de ses versions
                if f["id"] in alts:
                    q["stats"].append({"type": "count", "value": {"min": 1},
                                       "filters": [dict(f, id=i) for i in alts[f["id"]]]})
    return {"query": q, "sort": {"price": "asc"}}

def paliers(o, stats, choix):
    """Recherches de la plus précise à la plus large : on s'arrête à la première qui trouve des annonces."""
    out, vus = [], set()
    def ajoute(corps, note):
        k = json.dumps(corps, sort_keys=True)
        if k not in vus:
            vus.add(k); out.append((corps, note))
    ajoute(construire(o, stats, choix), "")
    c2 = dict(choix, base=o["rarete"] == "Normal", ilvl=False)   # un blanc garde toujours sa base
    retire = "niveau / base retirés · " if (choix.get("base") or choix.get("ilvl")) else ""
    n = sum(1 for l, on in zip(o["lignes"], choix["lignes"]) if on and l.get("id") and not l["id"].startswith("prop."))
    # au plus 4 recherches : exacte (90 %), toutes tes stats à 70 %, puis une stat de moins, puis deux (cache du jour)
    if n >= 2:
        ajoute(construire(o, stats, c2, pourcent=.7), retire + "toutes tes stats, à 70 %")
        ajoute(construire(o, stats, c2, pourcent=.8, au_moins=n - 1), retire + "stats à 80 %% · au moins %d sur %d" % (n - 1, n))
    else:
        ajoute(construire(o, stats, c2, pourcent=.8), retire + "stats à 80 %")
    if n >= 3:
        ajoute(construire(o, stats, c2, pourcent=.8, au_moins=n - 2), retire + "stats à 80 %% · au moins %d sur %d" % (n - 2, n))
    if o["rarete"] == "Unique":
        ajoute(construire(o, stats, dict(c2, lignes=[False] * len(o["lignes"]))), "nom seul, sans les stats")
    return out

class Recherches:
    """Recherches + annonces, avec le cache du jour (même recherche le même jour = aucune requête).
    Avec un dossier partagé, le cache est commun à tous les PC : une recherche faite par l'un sert aux autres."""
    def __init__(self, dossier, ligue):
        self.f = prix_trade.fichier(dossier, "recherches_du_jour.json")
        self.ligue = ligue
        self.cache = lire_json(self.f)
        if self.cache.get("date") != aujourdhui():
            self.cache = {"date": aujourdhui(), "r": {}}
        self.verrou = threading.Lock()

    def _fusionner(self, d):
        if d.get("date") == self.cache["date"]:
            for k, v in d.get("r", {}).items():
                mien = self.cache["r"].get(k)
                if not mien or len(v.get("annonces", [])) > len(mien.get("annonces", [])):
                    self.cache["r"][k] = v

    def _sauver(self):
        with prix_trade.verrou_fichier("recherches"), self.verrou:
            self._fusionner(lire_json(self.f))             # ce que les autres PC ont cherché entre-temps
            r = self.cache["r"]
            for k in list(r)[:max(0, len(r) - 500)]:           # on garde les 500 dernières
                del r[k]
            try: prix_trade.ecrire_json(self.f, self.cache)
            except OSError: pass

    def chercher(self, corps, combien=10, part=None):
        """-> {'id', 'total', 'ids', 'annonces': [...]}. Utilise le cache si la même recherche a déjà été faite
        (par ce PC ou par un autre, avec un dossier partagé)."""
        cle = json.dumps(corps, sort_keys=True)
        with self.verrou:
            if self.cache.get("date") != aujourdhui():          # après minuit : les recherches d'hier ne servent plus
                self.cache = {"date": aujourdhui(), "r": {}}
            c = self.cache["r"].get(cle)
        if not c and prix_trade.PARTAGE[0]:
            d = lire_json(self.f)
            with self.verrou:
                self._fusionner(d)
                c = self.cache["r"].get(cle)
        if not c:
            s = requete(RECHERCHE, prix_trade.SITE + "search/poe2/" + urllib.parse.quote(self.ligue), corps,
                        ecart=ECART_MANUEL, attendre_blocage=False, part=part or prix_trade.PART_MANUEL)
            c = {"id": s.get("id"), "total": s.get("total", 0), "ids": s.get("result", [])[:100], "annonces": []}
        while len(c["annonces"]) < min(combien, len(c["ids"])):
            lot = c["ids"][len(c["annonces"]):len(c["annonces"]) + 10]
            f = requete(FETCH, prix_trade.SITE + "fetch/%s?query=%s" % (",".join(lot), c["id"]), attendre_blocage=False,
                        part=part or prix_trade.PART_MANUEL)
            c["annonces"] += [r for r in f.get("result", []) if r]
            if not f.get("result"):
                break
        with self.verrou:
            self.cache["r"].pop(cle, None); self.cache["r"][cle] = c
        self._sauver()
        return c

def valeur_ligne(t):
    v = nombres(t)
    return sum(v) / len(v) if v else None

def ecart(mien, sien):
    """Écart en % entre ta stat et la sienne, TOUJOURS rapporté à ta valeur (la référence, c'est ton objet) :
    22 chez toi, 30 chez lui -> -36 % de ton côté, +36 % du sien. Borné à ±200 % (une stat ne fausse pas la moyenne)."""
    if mien is None or sien is None or mien == 0:
        return None
    return max(-200.0, min(200.0, (mien - sien) / abs(mien) * 100))

# poids des stats dans l'estimation : ce qui fait vraiment le prix compte plus (texte du site, sans les nombres)
POIDS = [
    (r"^total dps", 5.0),                                # armes : le DPS total résume tout le reste
    (r"^(physical|elemental) dps", 2.0),
    (r"per enemy killed|on kill", 0.5),
    (r"^leech|^leeches", 1.0),                           # « Leeches x% of Physical Damage as Mana » n'est pas des dégâts
    (r"to level of all", 4.0),
    (r"physical damage|attack speed|cast speed|spirit|movement speed", 3.0),
    (r"critical", 2.5),
    (r"adds # to # (fire|cold|lightning|chaos)|increased (elemental|fire|cold|lightning|chaos|spell) damage|maximum life$"
     r"|maximum energy shield|all elemental resistances", 2.0),
    (r"resistance|rarity of items", 1.5),
    (r"evasion|armour|energy shield|sockets", 2.0),
    (r"to (strength|dexterity|intelligence|all attributes)|maximum mana|leech", 1.0),
    (r"life on kill|mana on kill|per enemy hit|life regeneration|mana regeneration", 0.6),
    (r"accuracy|stun|thorns|knockback|reduced attribute requirements|freeze|shock|ignite|bleed|poison", 0.5),
    (r"light radius|item quantity", 0.2),
]
VALEUR_ABSENTE = 60.0     # une stat présente d'un seul côté compte comme ±60 % (multiplié par son poids)

# jeu en français : les poids sont écrits en anglais ; même identifiant de stat dans les deux langues,
# donc « # de vie maximale » -> « # to maximum life » via le fichier de stats anglais
_VERS_EN = {}
def _traduire_poids(dossier, st_local):
    _VERS_EN.clear()
    if prix_trade.LANGUE == "en":
        return
    en = None
    for f in (os.path.join(prix_trade.PARTAGE[0] or dossier, "trade_stats_en.json"), os.path.join(dossier, "trade_stats_en.json")):
        try:
            en = json.load(open(f, encoding="utf-8")).get("result"); break
        except Exception:
            pass
    if not en:                                           # pas encore de fichier anglais : on le télécharge une fois
        import langue; lg = prix_trade.LANGUE; site = langue.SITES.get(lg, langue.SITES["en"])
        try:
            import langue; prix_trade.regler_site(langue.SITES["en"], "en")
            en = donnees_du_jour(dossier, "trade_stats.json", "data/stats")
        except Exception:
            en = []
        finally:
            prix_trade.regler_site(site, lg)
    texte_en = {e["id"]: e["text"] for g in en for e in g["entries"]}
    for g in st_local:
        for e in g["entries"]:
            if e["id"] in texte_en:
                _VERS_EN.setdefault(modele(e["text"]), modele(texte_en[e["id"]]))

def poids(ligne):
    if ligne.get("genre") == "rune":
        return 0.3                                       # se change en remplaçant la rune
    m = modele(ligne["texte"])
    m = _VERS_EN.get(m, m)
    for rx, w in POIDS:
        if re.search(rx, m):
            return w
    return 1.0

# ---------- objets enchâssés (runes, soul cores...) : ils ont leur propre prix et se changent ----------
_EFFETS = {}
def charger_effets(dossier):
    """runes_effets.json : effet exact (en minuscules) -> nom(s) de l'objet enchâssable (données RePoE)."""
    if not _EFFETS:
        _EFFETS.update(lire_json(os.path.join(dossier, "runes_effets.json")).get("effets", {}))
    return _EFFETS

def mes_enchasses(o, effets):
    """Tes lignes « (rune) » -> [(nom, nombre)]. Deux runes identiques s'additionnent dans une seule ligne :
    on essaie aussi la valeur divisée par 2, 3... (jusqu'au nombre de chasses)."""
    out = {}
    for l in o["lignes"]:
        if l.get("genre") != "rune" or l["texte"].lower().startswith("bonded"):
            continue
        t = l["texte"].strip().lower()
        noms = effets.get(t)
        k = 1
        if not noms:
            v = nombres(l["texte"])
            for div_ in range(2, max(2, o.get("chasses") or 3) + 1):
                if v and all(abs(x / div_ - round(x / div_)) < 1e-6 for x in v):
                    essai = t
                    for x in v:
                        essai = essai.replace(("%g" % abs(x)), ("%g" % abs(x / div_)), 1)
                    if effets.get(essai):
                        noms, k = effets[essai], div_
                        break
        if noms and len(noms) == 1:
            out[noms[0]] = max(out.get(noms[0], 0), k)
    return list(out.items())

def enchasses_annonce(it):
    """Objets enchâssés d'une annonce : [noms] (donnés par le site d'échange)."""
    return [propre(x.get("typeLine") or x.get("baseType") or "") for x in (it.get("socketedItems") or [])
            if x.get("typeLine") or x.get("baseType")]

def comparer(mes, ses, tous_mes=None):
    """mes : tes stats prises en compte ; ses : celles de l'annonce ; tous_mes : toutes tes stats (même décochées).
    -> ({modèle: écart en % pour TES stats communes}, écart moyen PONDÉRÉ (+ = ton objet mieux), nb de tes stats
    qu'il n'a pas). Une stat que tu as et pas lui compte +60 %, une stat qu'il a et pas toi compte −60 %,
    chacune avec son poids (une stat majeure manquante pèse lourd, une mineure presque rien)."""
    mes = [l for l in mes if l.get("genre") != "rune"]          # les runes se changent : chiffrées à part
    ses = [l for l in ses if l.get("genre") != "rune"]
    sien = {}
    for l in ses:
        sien.setdefault(modele(l["texte"]), (valeur_ligne(l["texte"]), l))
    tous = {modele(l["texte"]) for l in (tous_mes if tous_mes is not None else mes) if l.get("genre") != "rune"}
    par, manque, somme, total = {}, 0, 0.0, 0.0
    for l in mes:
        m, v = modele(l["texte"]), valeur_ligne(l["texte"])
        if v is None:
            continue
        w = poids(l)
        if m not in sien:
            manque += 1
            somme += w * VALEUR_ABSENTE; total += w
            continue
        e = ecart(v, sien[m][0])
        if e is not None:
            par[m] = e
            somme += w * e; total += w
    for m, (v, l) in sien.items():                      # ses stats en plus : contre toi
        # (ses lignes de propriétés -DPS, défense- ne comptent que si j'ai les miennes : sinon c'est ma lecture qui manque)
        if m not in tous and v is not None and l.get("genre") not in ("enchant", "prop"):
            w = poids(l)
            somme -= w * VALEUR_ABSENTE; total += w
    return par, (somme / total if total else None), manque

def ressemblance(mes, ses):
    """Part des stats IMPORTANTES en commun (pondérées), de 0 à 1 : deux objets peuvent avoir un écart moyen
    proche de 0 sans se ressembler (une dague 100 % froid contre une dague physique)."""
    def poids_de(lignes):
        return {modele(l["texte"]): poids(l) for l in lignes if l.get("genre") not in ("rune", "implicit", "enchant")}
    mm, ss = poids_de(mes), poids_de(ses)
    commun = sum(w for m, w in mm.items() if m in ss)
    return 2 * commun / ((sum(mm.values()) + sum(ss.values())) or 1)

def estimer(d, e, manque=0):
    """Prix de TON objet d'après une annonce : son prix corrigé par ton écart pondéré avec elle
    (+30 % de mieux sur une annonce à 5 ex -> ~6,5 ex). Les stats en plus de chaque côté sont déjà dans l'écart."""
    if d is None or e is None:
        return None
    g = max(-80.0, min(100.0, e))
    return d * (1 + g / 100), g

def plafond(points):
    """points : [(prix en div, ton écart en %)]. Une annonce aussi bonne ou MEILLEURE que ton objet fixe un plafond :
    ton objet ne peut pas valoir plus qu'elle, moins ton retard (-110 % sur une annonce à 1 div -> ~0,2 div).
    -> (plafond en div, True si ton objet est moins bon que TOUTES les annonces) ou (None, False)."""
    p, tous_mieux = None, bool(points)
    for d, g in points:
        if g is None or d is None:
            tous_mieux = False
            continue
        if g <= 0:
            v = d * (1 + max(-80.0, g) / 100)
            p = v if p is None else min(p, v)
        if g >= 0:
            tous_mieux = False
    return p, tous_mieux

def texte_ecart(e):
    return "=" if e is not None and abs(e) < 0.5 else ("%+.0f %%" % e).replace("-", "−")

def couleur_ecart(e):
    return GRIS if e is None or abs(e) < 2 else VERT if e > 0 else ROUGE

def depuis(iso):
    try:
        t = time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        s = time.time() - t
    except Exception:
        return ""
    return "%d min" % (s // 60) if s < 3600 else "%d h" % (s // 3600) if s < 86400 else "%d j" % (s // 86400)

def lignes_annonce(item):
    out = []
    for cle, g in (("enchantMods", "enchant"), ("runeMods", "rune"), ("implicitMods", "implicit"),
                   ("fracturedMods", "fractured"), ("explicitMods", "explicit"), ("desecratedMods", "desecrated"),
                   ("craftedMods", "crafted")):
        for m in item.get(cle, []) or []:
            if isinstance(m, dict):                 # format PoE2 : {"description", "mods": [{"tier": "P6", ...}]}
                tiers = [x.get("tier") for x in m.get("mods", []) if x.get("tier")]
                out.append({"texte": propre(m.get("description")), "genre": g, "palier": "/".join(tiers)})
            else:
                out.append({"texte": propre(m), "genre": g})
    for p in item.get("properties") or []:                 # défense de l'objet du vendeur
        n, vals = propre(p.get("name")), p.get("values") or []
        if n in ("Armour", "Evasion Rating", "Energy Shield") and vals and vals[0]:
            out.append({"texte": "%s: %s" % (n, re.sub(r"[^\d]", "", str(vals[0][0])) or "0"), "genre": "prop"})
    if item.get("sockets"):
        out.append({"texte": "Sockets: %d" % len(item["sockets"]), "genre": "prop"})
    ext = item.get("extended") or {}
    for cle, nom in (("dps", "Total DPS"), ("pdps", "Physical DPS"), ("edps", "Elemental DPS")):
        if ext.get(cle):
            out.append({"texte": "%s: %s" % (nom, round(ext[cle], 1)), "genre": "prop"})
    return out

def achetable(a):
    """Annonce qu'on peut vraiment acheter : achat immédiat (frais en or), ou vendeur en ligne."""
    L = a.get("listing", {})
    return bool(L.get("fee")) or (L.get("account") or {}).get("online") not in (False, None)

ASSEZ = 4      # annonces avec TES stats : à partir de 2, ce sont les vraies comparables, on n'élargit pas
MARCHE_EPAIS = 10   # en dessous, les prix demandés sont souvent rêvés : jamais plus de 2x la moins chère comparable

def calculer(o, mes, annonces, prix_id, prix_noms, dossier, chance=False):
    """L'estimation d'Alt+E, utilisable partout (fenêtre Alt+E, survol des uniques chers) :
    annonces qui RESSEMBLENT à ton objet, prix sans leurs objets enchâssés, chacune corrigée par ton écart pondéré,
    médiane = « prix courant » ; sous l'annonce aussi bonne ou meilleure la moins chère = « vente rapide » ;
    puis la valeur de tes propres objets enchâssés ajoutée. -> dict ou None (aucune annonce utilisable)."""
    def nu(a):
        p = a.get("listing", {}).get("price") or {}
        d = prix_id.get(p.get("currency"))
        if not d:
            return None
        runes = sum(prix_noms.get(n.lower(), 0) or 0 for n in enchasses_annonce(a.get("item", {})))
        return max(0.0, p.get("amount", 0) * d - runes)
    chasse = mes_enchasses(o, charger_effets(dossier))
    val_runes = sum((prix_noms.get(n.lower(), 0) or 0) * k for n, k in chasse)
    if chance:                                            # base blanche à chance : simplement la moins chère
        vals = [nu(a) for a in annonces]
        vals = [v for v in vals if v is not None]
        return {"est": min(vals), "rapide": None, "note": "", "chasse": [], "runes": 0.0} if vals else None
    cands, pts = [], []
    # vendeur hors ligne sans achat immédiat : il ne répondra pas, son prix bas n'est pas un vrai prix
    joignables = [a for a in annonces if achetable(a)]
    if len(joignables) >= 2:
        annonces = joignables
    for a in annonces:
        ses = lignes_annonce(a.get("item", {}))
        _, moy, _ = comparer(mes, ses, tous_mes=o["lignes"])
        v_nu = nu(a)
        pts.append((v_nu, moy))
        if v_nu is None or moy is None:
            continue
        cands.append((ressemblance(o["lignes"], ses), v_nu, moy))
    proches = [x for x in cands if x[0] >= .6] or sorted(cands, key=lambda x: -x[0])[:3]
    ests = sorted(estimer(vn, moy)[0] for _, vn, moy in proches)
    if not ests:
        return None
    # médiane des annonces qui ressemblent ; marché mince (< 10) : les prix demandés sont souvent rêvés
    # (joyau identique : 14 ex, 14 ex, 1 div, 1 div, 2 div -> médiane 1 div, faux) : jamais plus de 2x la moins chère
    # 30e centile, pas la médiane : les annonces bien placées partent vite, celles qui restent sont souvent trop chères
    # (anneau : 36, 36, 50 ex puis une file à 1 div -> la médiane disait 205 ex)
    est = ests[int(round(.3 * (len(ests) - 1)))]
    if len(ests) < MARCHE_EPAIS:
        est = min(est, 2 * ests[0])
    haut, pire = plafond(pts)
    # une annonce MEILLEURE que ton objet à bas prix plafonne le prix courant : personne ne paie 4x plus cher
    # un objet moins bon (gants : meilleurs à 6,9 ex, courant disait 27 ex). 2x de marge : elle partira vite.
    if haut is not None:
        est = min(est, 2 * haut)
    rapide = haut if haut is not None and haut < est else None
    # prix patient : la moins chère des annonces aussi bonnes ou meilleures que ton objet, corrigée par ton écart.
    # Tu ne vendras pas plus cher qu'elle ; affiché seulement s'il est nettement au-dessus du prix courant
    patient = haut if haut is not None and haut > est * 1.3 else None
    return {"est": est + val_runes, "rapide": (rapide + val_runes) if rapide is not None else None,
            "patient": (patient + val_runes) if patient is not None else None,
            "note": "moins bon que toutes les annonces" if pire else "", "chasse": chasse, "runes": val_runes,
            # fourchette : de la vente rapide au prix courant (médiane) ; jamais la plus chère des annonces
            "bas": min(ests[0], rapide if rapide is not None else ests[0]) + val_runes, "haut": est + val_runes}

def points_annonces(annonces, stats, categorie, prix_id, prix_noms):
    """Annonces du site -> points de marché : prix (sans les runes serties), vendeur, âge, achat immédiat, base,
    niveau, état corrompu et stats lues (mods, pseudo, défenses, propriétés). Utilisé par Alt+E ET par le banc d'essai."""
    import marche
    local = (categorie or "").startswith(("weapon", "armour"))
    props = {"Total DPS": "prop.dps", "Physical DPS": "prop.pdps", "Elemental DPS": "prop.edps", "Armour": "prop.ar",
             "Evasion Rating": "prop.ev", "Energy Shield": "prop.es", "Sockets": "prop.rune_sockets"}
    out = []
    for a in annonces:
        L, it = a.get("listing", {}), a.get("item", {})
        p = L.get("price") or {}
        d = prix_id.get(p.get("currency"))
        if not d:
            continue
        runes = sum(prix_noms.get(nm.lower(), 0) or 0 for nm in enchasses_annonce(it))
        f = {}
        lignes = lignes_annonce(it)
        for l in lignes:
            if l["genre"] == "prop":
                m = re.match(r"(Total DPS|Physical DPS|Elemental DPS|Armour|Evasion Rating|Energy Shield|Sockets): ([\d.]+)", l["texte"])
                if m:
                    f[props[m.group(1)]] = float(m.group(2))
                continue
            t = stats.trouver(l["texte"], l["genre"], local)
            if t:
                f[t[0]] = t[1]
        f.update(pseudos(lignes)[0])                       # pseudo-stats de l'annonce, calculées comme les tiennes
        ext = it.get("extended") or {}
        for k in ("ar", "ev", "es"):                       # défenses données par le site (à 20 % de qualité)
            if ext.get(k):
                f["prop." + k] = float(ext[k])
        for pr in it.get("properties") or []:
            nm, vals = propre(pr.get("name")), pr.get("values") or []
            if not vals or not vals[0]:
                continue
            n = re.findall(r"[\d.]+", str(vals[0][0]))
            if not n:
                continue
            cle = {"Block chance": "prop.block", "Spirit": "prop.spirit", "Critical Hit Chance": "prop.crit",
                   "Attacks per Second": "prop.aps", "Quality": "prop.quality"}.get(nm)
            if cle:
                f[cle] = float(n[0])
        out.append({"annonce": a, "prix": max(1e-6, p.get("amount", 0) * d - runes), "corrompu": bool(it.get("corrupted")),
                    "vendeur": (L.get("account") or {}).get("name"), "age": marche.age_jours(L.get("indexed", "")),
                    "immediat": bool(L.get("fee")), "base": propre(it.get("baseType") or it.get("typeLine") or ""),
                    "ilvl": it.get("ilvl"), "stats": f})
    return out

# ---------- fenêtres ----------
class Fenetre:
    """La petite fenêtre de vérif. de prix. Une seule à la fois : Alt+E sur un autre objet la remplace."""
    def __init__(self, racine, dossier, ligue, monnaie_fn, icones):
        """monnaie_fn() -> (prix_id {id: div}, ex_par_div, prix {nom minuscule: div})."""
        self.r, self.dossier, self.ligue, self.monnaie_fn = racine, dossier, ligue, monnaie_fn
        self.stats = None
        self.recherches = Recherches(dossier, ligue)
        self.f_comptes = os.path.join(dossier, "mon_compte.txt")    # tes comptes (ce PC seulement)
        try:
            self.comptes = {l.strip().split("#")[0].lower() for l in open(self.f_comptes, encoding="utf-8") if l.strip()}
        except OSError:
            self.comptes = set()
        self.res = queue.Queue()
        self.w = self.oeil = None
        self.imgs = {}
        for k, p in (icones or {}).items():
            if p:
                try: self.imgs[k] = tk.PhotoImage(file=p)
                except Exception: pass
        self.jeton = 0
        self.r.after(100, self._recevoir)

    # --- ouverture ---
    def ouvrir(self, texte, x, y):
        o = lire_objet(texte)
        if not o:
            return False
        self.fermer()
        self.o, self.x, self.y = o, x, y
        prix_id, ex_div, prix = self.monnaie_fn()
        self.ex_div = ex_div
        # monnaie, fragment, rune... : le prix poe.ninja suffit, aucune requête au site d'échange
        v = prix.get(o["base"].lower()) or prix.get(o["nom"].lower())
        if v is not None and o["rarete"] not in ("Rare", "Magic", "Unique"):
            self._construire(ninja=v)
            return True
        self._construire(ninja=None)
        threading.Thread(target=self._preparer, daemon=True).start()
        return True

    def _preparer(self):
        try:
            if not self.stats or getattr(self, "jour_stats", None) != aujourdhui():
                self.stats = Stats(self.dossier)            # liste des stats du site : rechargée chaque jour
                self.jour_stats = aujourdhui()
            preparer(self.o, self.stats)
            self.res.put(("pret", self.o))
        except Exception as e:
            self.res.put(("erreur", "Données du site d'échange indisponibles (%s)" % type(e).__name__))

    def _construire(self, ninja):
        o = self.o
        self.w = w = tk.Toplevel(self.r)
        w.withdraw()                                       # construite cachée : jamais de focus, même une seconde
        w.overrideredirect(True); w.attributes("-topmost", True); w.configure(bg=BORD)
        self.cadre = c = tk.Frame(w, bg=FOND); c.pack(fill="both", expand=True, padx=1, pady=1)
        # en-tête
        h = tk.Frame(c, bg=FOND); h.pack(fill="x", padx=10, pady=(8, 0))
        coul = RARETE.get(o["rarete"], TEXTE)
        tk.Label(h, text=o["nom"], bg=FOND, fg=coul, font=("Segoe UI Semibold", 11), anchor="w").pack(side="left")
        x = tk.Label(h, text="✕", bg=FOND, fg=GRIS, font=("Segoe UI Symbol", 10), cursor="hand2")
        x.pack(side="right"); x.bind("<Button-1>", lambda e: self.fermer())
        sous = " · ".join(s for s in (o["base"] if o["base"] != o["nom"] else "", o["classe"],
                                       "niv. %d" % o["ilvl"] if o["ilvl"] else "",
                                       "%d châsse%s" % (o["chasses"], "s" if o["chasses"] > 1 else "") if o.get("chasses") else "",
                                       "qualité %d %%" % o["qualite"] if o.get("qualite") else "",
                                       "corrompu" if o["corrompu"] else "") if s)
        tk.Label(c, text=sous, bg=FOND, fg=GRIS, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=10)
        for wd in (c, h):
            wd.bind("<ButtonPress-1>", self._prendre); wd.bind("<B1-Motion>", self._glisser)
        tk.Frame(c, bg=BORD, height=1).pack(fill="x", padx=10, pady=(6, 4))
        if ninja is not None:
            self._ligne_ninja(c, ninja)
        else:
            self.zone_stats = tk.Frame(c, bg=FOND); self.zone_stats.pack(fill="x", padx=6)
            tk.Label(self.zone_stats, text="Lecture des stats…", bg=FOND, fg=GRIS, font=("Segoe UI", 8)).pack(anchor="w", padx=4)
            tk.Frame(c, bg=BORD, height=1).pack(fill="x", padx=10, pady=(6, 4))
            self.etat = tk.Label(c, text="", bg=FOND, fg=GRIS, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=340)
            self.etat.pack(fill="x", padx=10)
            self.liste = tk.Frame(c, bg=FOND); self.liste.pack(fill="x", padx=6, pady=(2, 0))
            b = tk.Frame(c, bg=FOND); b.pack(fill="x", padx=10, pady=(4, 8))
            self.plus = self._lien(b, "Rechercher plus", self._plus); self.plus.pack(side="left")
            self._lien(b, "Ouvrir sur le site ↗", self._site).pack(side="right")
        sans_focus(w)
        self._placer()
        w.deiconify()
        self._souris = self._bouton_bas()           # le bouton déjà enfoncé à l'ouverture ne compte pas
        self.r.after(40, self._surveiller_clics)

    def _lien(self, parent, texte, fn):
        l = tk.Label(parent, text=texte, bg=FOND, fg=GRIS, font=("Segoe UI", 8, "underline"), cursor="hand2")
        l.bind("<Button-1>", lambda e: fn())
        l.bind("<Enter>", lambda e: l.config(fg=OR)); l.bind("<Leave>", lambda e: l.config(fg=GRIS))
        return l

    def _ligne_ninja(self, c, div):
        prix_id, ex_div, _ = self.monnaie_fn()
        q = self.o.get("pile", 1)
        f = tk.Frame(c, bg=FOND); f.pack(fill="x", padx=10, pady=(2, 10))
        tk.Label(f, text="Prix poe.ninja", bg=FOND, fg=GRIS, font=("Segoe UI", 8)).pack(anchor="w")
        self._prix(f, div, ex_div, gros=True).pack(anchor="w")
        if q > 1:
            tk.Label(f, text="la pile de %d : %s" % (q, self._texte(div * q)), bg=FOND, fg=TEXTE,
                     font=("Segoe UI", 9)).pack(anchor="w")

    def _unite(self, div):
        """La bonne unité pour lire un montant : ex sous 1 chaos, chaos sous 1 divine, puis divines.
        -> (monnaie, montant, abréviation)."""
        prix_id, ex_div, _ = self.monnaie_fn()
        chaos_div = prix_id.get("chaos") or (1 / 30)          # valeur d'1 chaos en divines
        if div >= 1:
            return "divine", div, "div"
        if div >= chaos_div:
            return "chaos", div / chaos_div, "chaos"
        return "exalted", div * ex_div, "ex"

    def _prix_vente(self, div):
        """Prix à mettre en vente : un ENTIER, dans la plus grosse monnaie où l'arrondi reste à 5 % près
        (1,7 div -> 51 chaos ; 3,02 div -> 3 div ; 0,4 chaos -> 3 ex). -> (monnaie, entier, abréviation)."""
        prix_id, ex_div, _ = self.monnaie_fn()
        chaos_div = prix_id.get("chaos") or (1 / 30)
        for m, v, a in (("divine", div, "div"), ("chaos", div / chaos_div, "chaos"), ("exalted", div * ex_div, "ex")):
            if v >= 1 and abs(round(v) - v) / v <= .05:
                return m, int(round(v)), a
        return "exalted", max(1, int(round(div * ex_div))), "ex"

    def _texte(self, div):
        m, v, a = self._unite(div)
        return "%s %s" % (fmt(v), a)

    def _prix(self, parent, div, ex_div, gros=False):
        """Valeur avec l'icône, dans l'unité lisible (ex, puis chaos, puis div) : la même partout dans la fenêtre."""
        bg = parent["bg"]
        f = tk.Frame(parent, bg=bg)
        monnaie, montant, _ = self._unite(div)
        if monnaie in self.imgs:
            tk.Label(f, image=self.imgs[monnaie], bg=bg).pack(side="left")
        tk.Label(f, text=fmt(montant) + ("" if monnaie in self.imgs else " " + {"divine": "div", "exalted": "ex"}.get(monnaie, monnaie)),
                 bg=bg, fg=couleur(div * ex_div), font=("Segoe UI Semibold", 13 if gros else 11)).pack(side="left", padx=(3, 0))
        return f

    def _demande(self, parent, p, div, ex_div, gros=False):
        """Le vrai prix du vendeur (icône de sa monnaie + montant), puis « ≈ X ex » ou « ≈ X div »."""
        bg = parent["bg"]
        f = tk.Frame(parent, bg=bg)
        cur, q = p.get("currency", "?"), p.get("amount", 0) or 0
        if cur in self.imgs:
            tk.Label(f, image=self.imgs[cur], bg=bg).pack(side="left")
            txt = "%g" % q
        else:
            txt = "%g %s" % (q, cur)
        tk.Label(f, text=txt, bg=bg, fg=couleur((div or 0) * ex_div), font=("Segoe UI Semibold", 13 if gros else 10)
                 ).pack(side="left", padx=(3, 0))
        if div is not None:
            m, v, a = self._unite(div)
            approx = "" if m == cur else "≈ %s %s" % (fmt(v), a)  # déjà dans la bonne unité : rien à ajouter
            if approx:
                tk.Label(f, text=approx, bg=bg, fg=GRIS, font=("Segoe UI", 8)).pack(side="left", padx=(5, 0))
        return f

    # --- stats cochées ---
    def _stats_pretes(self):
        o = self.o
        for wd in self.zone_stats.winfo_children(): wd.destroy()
        blanc = o["rarete"] == "Normal"                    # objet blanc : c'est la base qui compte, pas les stats
        self.choix = choix_initial(o)
        self._majs = {}
        puces = tk.Frame(self.zone_stats, bg=FOND); puces.pack(fill="x", padx=4, pady=(0, 4))
        if blanc:
            # Chance : la base blanche la moins chère. Craft : chasses et défense comparées (achat immédiat).
            self._modes = {}
            for m, t in (("chance", "Chance"), ("craft", "Craft")):
                lab = tk.Label(puces, text=t, bg=LIGNE, fg=GRIS, font=("Segoe UI Semibold", 8), padx=8, pady=1, cursor="hand2")
                lab.pack(side="left", padx=(0, 4)); lab.bind("<Button-1>", lambda e, m=m: self._mode(m))
                self._modes[m] = lab
            tk.Label(puces, text="achat immédiat", bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).pack(side="left", padx=(2, 8))
        elif o["rarete"] != "Unique" and o.get("categorie"):
            self._puce(puces, "Même base : %s" % o["base"], "base")
        if o["ilvl"] and o["rarete"] != "Unique":
            self._puce(puces, "Niveau ≥ %d" % o["ilvl"], "ilvl")
        if o["rarete"] != "Unique":
            self._puce(puces, "Corrompu" if o.get("corrompu") else "Non corrompu", "corrompu")
        if not o["lignes"]:
            tk.Label(self.zone_stats, text="Aucune stat : recherche sur le nom / la base", bg=FOND, fg=GRIS,
                     font=("Segoe UI", 8)).pack(anchor="w", padx=4)
        for i, l in enumerate(o["lignes"]):
            self._ligne_stat(i, l)
        if blanc:
            self._mode(self.choix["mode"], lancer=False)
        self._placer()
        if blanc and self.choix.get("mode") == "chance":
            self._lancer()                                 # base à chance : la moins chère, comme avant
        else:
            self._echantillon()                            # UNE recherche, puis tout en local (Craft compris)

    def _mode(self, m, lancer=True):
        """Base blanche : Chance (aucun critère, la moins chère) ou Craft (chasses + défense cochées)."""
        self.choix["mode"] = m
        for i, l in enumerate(self.o["lignes"]):
            self.choix["lignes"][i] = (m == "craft" and l.get("genre") == "prop")
            if i in self._majs:
                self._majs[i]()
        for k, lab in self._modes.items():
            lab.config(bg=BORD if k == m else LIGNE, fg=OR if k == m else GRIS)
        if lancer:
            if m == "craft":
                self.points = None; self._echantillon()
            else:
                self._lancer(attente=300)

    def _puce(self, parent, texte, cle):
        l = tk.Label(parent, text=texte, bg=LIGNE, fg=GRIS, font=("Segoe UI", 8), padx=6, pady=1, cursor="hand2")
        l.pack(side="left", padx=(0, 4))
        def maj():
            on = self.choix[cle]
            l.config(bg=BORD if on else LIGNE, fg=OR if on else GRIS)
        def bascule(e):
            self.choix[cle] = not self.choix[cle]; maj(); self._changer()
        l.bind("<Button-1>", bascule); maj()

    def _ligne_stat(self, i, l):
        f = tk.Frame(self.zone_stats, bg=LIGNE, cursor="hand2" if l.get("id") else "")
        f.pack(fill="x", pady=1)
        case = tk.Label(f, bg=LIGNE, font=("Segoe UI Symbol", 9), width=2)
        case.pack(side="left", padx=(4, 2))
        g = {"implicit": "impl.", "rune": "rune", "enchant": "ench.", "fractured": "frac.", "desecrated": "désac.",
             "crafted": "craft", "prop": "base", "pseudo": "pseudo", "corrupted": "corr.", "explicit": "expl."}.get(l["genre"], "")
        if l.get("dans_pseudo"):
            g += " · dans pseudo"
        txt = tk.Label(f, text=l["texte"], bg=LIGNE, font=("Segoe UI", 9), anchor="w")
        txt.pack(side="left", fill="x", expand=True)
        droite = tk.Label(f, bg=LIGNE, fg=GRIS, font=("Segoe UI", 8))
        droite.pack(side="right", padx=(4, 6))
        if g:
            tk.Label(f, text=g, bg=LIGNE, fg="#5c6068", font=("Segoe UI", 7)).pack(side="right")
        def maj():
            if not l.get("id"):
                case.config(text="·", fg="#3a3d44"); txt.config(fg="#5c6068"); droite.config(text="pas sur le site")
                return
            on = self.choix["lignes"][i]
            case.config(text="■" if on else "□", fg=OR if on else GRIS)
            txt.config(fg=TEXTE if on else GRIS)
            droite.config(text=("≥ %s" % ("%d" % l["min"] if l.get("genre") == "prop" else fmt(l["min"])))
                          if on and l.get("min") is not None else "")
        def bascule(e):
            if l.get("id"):
                self.choix["lignes"][i] = not self.choix["lignes"][i]; maj(); self._changer()
        self._majs[i] = maj
        for wd in (f, case, txt, droite):
            wd.bind("<Button-1>", bascule)
            wd.bind("<Enter>", lambda e: [x.config(bg=SURVOL) for x in (f, case, txt, droite)])
            wd.bind("<Leave>", lambda e: [x.config(bg=LIGNE) for x in (f, case, txt, droite)])
        maj()

    # --- recherche (thread) ---
    def _lancer(self, attente=0, combien=10):
        """Petit délai après un clic : plusieurs clics rapides = une seule recherche."""
        self.jeton += 1
        j = self.jeton
        self.combien = combien
        self.etat.config(text="Recherche…", fg=GRIS)
        self.r.after(attente, lambda: j == self.jeton and threading.Thread(
            target=self._chercher, args=(j, paliers(self.o, self.stats, self.choix), combien), daemon=True).start())

    def _chercher(self, j, etapes, combien):
        """Aucune annonce ? On élargit tout seul, étape par étape (une recherche chacune, cache du jour compris)."""
        try:
            def avant(k, note):
                if k:
                    self.res.put(("elargit", (j, note)))
                w = RECHERCHE.attente(ECART_MANUEL, part=prix_trade.PART_MANUEL)
                if w > 3:
                    self.res.put(("attente", (j, w)))
            r = parcourir(self.recherches, etapes, combien, a_moi=self._a_moi,
                          continuer=lambda: j == self.jeton, avant=avant)
            if r:
                corps, c, note = r
                self.res.put(("resultat", (j, corps, c, note)))
        except prix_trade.Bloque as e:
            self.res.put(("erreur", "Bloqué par le site d'échange : réessaie dans %d s (aucune requête envoyée)" % math.ceil(e.reste)))
        except Exception as e:
            code = getattr(e, "code", None)
            msg = ("Site d'échange : trop de demandes, pause %d s" % prix_trade.bloque_pour()) if code == 429 else \
                  "Site d'échange indisponible (%s)" % (code or type(e).__name__)
            self.res.put(("erreur", msg))

    def _plus(self):
        """La seule autre requête possible, et seulement sur ce clic : une recherche AVEC les stats cochées (le
        marché des objets comme le tien, souvent absents des moins chers de la recherche large), ajoutée à l'échantillon."""
        if self.o["rarete"] == "Normal" and self.choix.get("mode") == "chance":
            if getattr(self, "dernier", None) and self.combien < MAX_ANNONCES and \
                    len(self.dernier[2]["annonces"]) < len(self.dernier[2]["ids"]):
                self._lancer(combien=self.combien + 10)
            return
        if getattr(self, "points", None) is None:
            return
        self._echantillon(precise=True)

    # --- estimation locale (marche.py) : une recherche large, puis filtre / quantiles / régression en local ---
    ECHANTILLON = 50          # annonces récupérées par recherche (5 lots de 10)

    def _changer(self):
        chance = self.o["rarete"] == "Normal" and self.choix.get("mode") == "chance"
        if chance:
            self._lancer(attente=900)
            return
        if getattr(self, "points", None) is not None:
            self._recalculer()

    def _echantillon(self, precise=False):
        self.jeton += 1
        j = self.jeton
        self.etat.config(text="Recherche des annonces…" if not precise else "Recherche des objets comme le tien…", fg=GRIS)
        o, ch = self.o, self.choix
        cle = [i for i, (l, on) in enumerate(zip(o["lignes"], ch["lignes"])) if on and l.get("id")]
        n = len([i for i in cle if not o["lignes"][i]["id"].startswith("prop.")])
        # échantillon honnête : TON marché = les objets qui ont toutes tes stats clés (à 70 %), triés par prix
        # croissant : leurs moins chers sont tes vrais concurrents. Trop peu ? une seule fois : toutes sauf une.
        if precise:      # tes stats cochées, à 90 % : les objets aussi bons que le tien
            essais = [construire(o, self.stats, ch)]
        else:
            blanc = o["rarete"] == "Normal"
            large = dict(ch, base=blanc, ilvl=ch.get("ilvl") if blanc else False)
            # d'abord les objets AUSSI BONS que le tien (90 %) : leurs moins chers sont tes vrais concurrents ;
            # trop peu (< 15) : on élargit à 70 %, puis 50 %, puis sans ta stat la plus faible
            essais = [construire(o, self.stats, large), construire(o, self.stats, large, pourcent=.7),
                      construire(o, self.stats, large, pourcent=.5)]
            expl = [i for i in cle if not o["lignes"][i]["id"].startswith("prop.")]
            if len(expl) >= 2:                             # sans ta stat la plus faible (au poids)
                faible = min(expl, key=lambda i: poids(o["lignes"][i]))
                sans = dict(large, lignes=[on and i != faible for i, on in enumerate(ch["lignes"])])
                essais.append(construire(o, self.stats, sans, pourcent=.7))
        def fil():
            try:
                w = RECHERCHE.attente(ECART_MANUEL, part=prix_trade.PART_MANUEL)
                if w > 3:
                    self.res.put(("attente", (j, w)))
                c = None
                for corps in essais:                       # au plus 4 recherches, seulement à l'ouverture
                    c2 = self.recherches.chercher(corps, self.ECHANTILLON)
                    if c:                                  # on garde les annonces des essais plus précis
                        vus = {a.get("id") for a in c["annonces"]}
                        c2 = dict(c2, annonces=c["annonces"] + [a for a in c2["annonces"] if a.get("id") not in vus])
                    c = c2
                    if c.get("total", 0) >= 15 or j != self.jeton:
                        break
                self.res.put(("echantillon", (j, corps, c, precise)))
            except prix_trade.Bloque as e:
                self.res.put(("erreur", "Bloqué par le site d'échange : réessaie dans %d s (aucune requête envoyée)" % math.ceil(e.reste)))
            except Exception as e:
                code = getattr(e, "code", None)
                self.res.put(("erreur", ("Site d'échange : trop de demandes, pause %d s" % prix_trade.bloque_pour()) if code == 429
                              else "Site d'échange indisponible (%s)" % (code or type(e).__name__)))
        threading.Thread(target=fil, daemon=True).start()

    def _points(self, annonces):
        """Annonces -> points (prix sans leurs runes, vendeur, âge, achat immédiat, base, niveau, stats lues)."""
        prix_id, ex_div, prix_noms = self.monnaie_fn()
        return points_annonces([a for a in annonces if not self._a_moi(a)], self.stats, self.o.get("categorie"),
                               prix_id, prix_noms)

    def _recalculer(self):
        """Filtre LOCAL des annonces déjà reçues selon ce qui est coché, puis quantiles / intervalle / régression."""
        import marche
        o, ch = self.o, self.choix
        coches = [l for l, on in zip(o["lignes"], ch["lignes"]) if on and l.get("id")]
        criteres = [(l["id"], l.get("min")) for l in coches]
        propres, note = marche.nettoyer(self.points)
        garde = marche.filtrer(propres, criteres, base=o["base"] if ch.get("base") else None,
                               ilvl=o["ilvl"] if ch.get("ilvl") else None,
                               corrompu=bool(o.get("corrompu")) if ch.get("corrompu") else None)
        res = marche.resume([x["prix"] for x in garde])
        mes = {l["id"]: l["val"] for l in coches if l.get("val")}
        estime = None
        if res["n"] < marche.N_MIN and len(propres) >= 4 and mes:
            if not getattr(self, "_poids", None):
                self._poids = marche.Poids(self.dossier, [self.dossier, getattr(sys, "_MEIPASS", ""),
                                                          os.path.dirname(os.path.abspath(__file__))])
            cat = o.get("categorie")
            ap = {sid: self._poids.a_priori(cat, sid, .15) for sid in mes}
            mod = marche.ajuster(propres, mes, ap)
            if mod:
                estime = marche.predire(mod)
        self._afficher_marche(garde, res, estime, note, len(propres))

    def _garder_annonces(self, points):
        """Les annonces de chaque Alt+E servent à apprendre (poids, jeu de test à l'aveugle), sans requête en plus.
        Anonymisées : ni vendeur, ni identifiant d'annonce ; seulement prix, âge, base, niveau, état et stats."""
        import hashlib
        cat = self.o.get("categorie") or "inconnu"
        d = os.path.join(self.dossier, "apprentissage")
        try:
            os.makedirs(d, exist_ok=True)
            f = os.path.join(d, "%s_%s.jsonl" % (cat, "normal" if self.o["rarete"] == "Normal" else "rare"))
            vus = set()
            if os.path.exists(f):
                for l in open(f, encoding="utf-8"):
                    try: vus.add(json.loads(l).get("h"))
                    except Exception: pass
            with open(f, "a", encoding="utf-8") as out:
                for x in points:
                    a = x["annonce"]
                    h = hashlib.sha1(str(a.get("id")).encode()).hexdigest()[:12]      # pour ne pas compter 2 fois
                    if h in vus:
                        continue
                    out.write(json.dumps({"h": h, "prix": round(x["prix"], 6), "age": round(x["age"], 2),
                                          "immediat": x["immediat"], "base": x["base"], "ilvl": x["ilvl"],
                                          "corrompu": x.get("corrompu"), "stats": x["stats"],
                                          "jour": time.strftime("%Y-%m-%d")}) + "\n")
        except OSError:
            pass

    def _apprendre(self):
        """Après chaque recherche large : les poids de cette classe d'objet sont ajustés sur ses annonces."""
        import marche
        self._garder_annonces(self.points)
        marche.telecharger_poids(self.dossier)           # table de poids à jour (GitHub, au plus 1 fois par jour)
        self._poids = None
        propres, _ = marche.nettoyer(self.points)
        mes = {l["id"]: l["val"] for l in self.o["lignes"] if l.get("id") and l.get("val") and l.get("genre") != "rune"}
        if len(propres) < 15 or not mes:
            return
        if not getattr(self, "_poids", None):
            self._poids = marche.Poids(self.dossier, [self.dossier, getattr(sys, "_MEIPASS", ""),
                                                      os.path.dirname(os.path.abspath(__file__))])
        cat = self.o.get("categorie")
        mod = marche.ajuster(propres, mes, {sid: self._poids.a_priori(cat, sid, .15) for sid in mes})
        if mod:
            self._poids.apprendre(cat, mod[1], len(propres))

    def _site(self):
        if getattr(self, "dernier", None) and self.dernier[2].get("id"):
            webbrowser.open("https://www.pathofexile.com/trade2/search/poe2/%s/%s" % (
                urllib.parse.quote(self.ligue), self.dernier[2]["id"]))

    def _recevoir(self):
        try:
            while True:
                genre, d = self.res.get_nowait()
                if not self.w:
                    continue
                if genre == "pret" and d is self.o:
                    self._stats_pretes()
                elif genre == "attente" and d[0] == self.jeton:
                    self.etat.config(text="Recherche dans %d s (limites du site d'échange)…" % math.ceil(d[1]))
                elif genre == "elargit" and d[0] == self.jeton:
                    self.etat.config(text="Peu d'annonces, j'élargis : %s…" % d[1], fg=OR)
                elif genre == "resultat" and d[0] == self.jeton:
                    self.dernier = d; self._afficher(d[2], d[3])
                elif genre == "echantillon" and d[0] == self.jeton:
                    j, corps, c, precise = d
                    self.dernier = (j, corps, c, "")
                    nouveaux = self._points(c["annonces"])
                    if precise and getattr(self, "points", None):
                        vus = {x["annonce"].get("id") for x in self.points}
                        self.points += [x for x in nouveaux if x["annonce"].get("id") not in vus]
                    else:
                        self.points = nouveaux
                        self.total_large = c.get("total", 0)
                        threading.Thread(target=self._apprendre, daemon=True).start()
                    self._recalculer()
                elif genre == "erreur":
                    if hasattr(self, "etat"): self.etat.config(text=d, fg=ROUGE)
        except queue.Empty:
            pass
        self.r.after(100, self._recevoir)

    def _afficher(self, c, note=""):
        prix_id, ex_div, _ = self.monnaie_fn()
        for wd in self.liste.winfo_children(): wd.destroy()
        tout = c["annonces"]
        autres = [a for a in tout if not self._a_moi(a)]
        n_moi = len(tout) - len(autres)
        c = dict(c, annonces=autres, total=max(0, c["total"] - n_moi))   # tes annonces ne comptent pas
        if c["annonces"]:
            mes = self._mes_lignes()
            _, _, prix_noms = self.monnaie_fn()
            chance = self.o["rarete"] == "Normal" and getattr(self, "choix", {}).get("mode") == "chance"
            res = calculer(self.o, mes, c["annonces"], prix_id, prix_noms, self.dossier, chance)
            r = (res["est"], 0.0) if res else None
            rapide = res["rapide"] if res else None
            note_plafond = res["note"] if res else ""
            chasse = res["chasse"] if res else mes_enchasses(self.o, charger_effets(self.dossier))
            val_runes = res["runes"] if res else 0.0
            if r:
                est, g = r
                fond = "#1b1a14"
                box = tk.Frame(self.liste, bg=fond, highlightbackground=BORD, highlightthickness=1)
                box.pack(fill="x", padx=2, pady=(2, 6))
                l1 = tk.Frame(box, bg=fond); l1.pack(fill="x", padx=8, pady=6)
                def ligne_prix(parent, titre, v, gros):
                    """Un prix à coller dans l'onglet de vente : entier, dans la bonne monnaie ; sous 1 ex : invendable."""
                    tk.Label(parent, text=titre, bg=fond, fg=OR if gros else GRIS,
                             font=("Segoe UI Semibold", 9 if gros else 8)).pack(side="left")
                    pv = tk.Frame(parent, bg=fond); pv.pack(side="right")
                    if v * ex_div < 1:
                        tk.Label(pv, text="Invendable", bg=fond, fg=ROUGE, font=("Segoe UI Semibold", 13 if gros else 10)).pack(side="left")
                        return
                    m, n, a = self._prix_vente(v)
                    if m in self.imgs:
                        tk.Label(pv, image=self.imgs[m], bg=fond).pack(side="left")
                    tk.Label(pv, text="%d %s" % (n, a), bg=fond, fg=couleur(v * ex_div),
                             font=("Segoe UI Semibold", 13 if gros else 10)).pack(side="left", padx=(3, 0))
                patient = res.get("patient") if res else None
                if patient is not None and self._prix_vente(patient) != self._prix_vente(est):
                    lp = tk.Frame(box, bg=fond); lp.pack(fill="x", padx=8, pady=(6, 0))
                    ligne_prix(lp, "Prix patient", patient, False)
                    l1.pack_configure(pady=(2, 6)); l1.pack_forget(); l1.pack(fill="x", padx=8, pady=(2, 6))
                if rapide is not None and self._prix_vente(rapide) != self._prix_vente(est):
                    ligne_prix(l1, "Prix courant", est, True)
                    l2 = tk.Frame(box, bg=fond); l2.pack(fill="x", padx=8, pady=(0, 6))
                    ligne_prix(l2, "Vente rapide", rapide, False)
                else:
                    ligne_prix(l1, "Prix courant" if patient is not None else "Prix estimé de ton objet", est, True)
                if chasse:
                    det = ", ".join(("%d× %s" % (k, n) if k > 1 else n) for n, k in chasse)
                    tk.Label(box, text="dont enchâssés %s : %s" % (self._texte(val_runes) if val_runes else "(sans prix)", det),
                             bg=fond, fg=GRIS, font=("Segoe UI", 8), anchor="w", justify="left",
                             wraplength=330).pack(fill="x", padx=8, pady=(0, 4))
                if note_plafond:
                    tk.Label(box, text=note_plafond, bg=fond, fg=ROUGE, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8, pady=(0, 6))
            e = tk.Frame(self.liste, bg=FOND); e.pack(fill="x", padx=4, pady=(2, 1))
            tk.Label(e, text="prix", bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).pack(side="left")
            tk.Label(e, text="ton objet vs l'annonce", bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).pack(side="right", padx=(0, 34))
        def val(a):
            p = a.get("listing", {}).get("price") or {}
            d = prix_id.get(p.get("currency"))
            return p.get("amount", 0) * d if d else None
        vals = [val(a) for a in c["annonces"]]
        connus = sorted(v for v in vals if v is not None)
        if not c["total"]:
            self.etat.config(text=("Seule annonce trouvée : la tienne." if n_moi else
                                   "Aucune annonce, même en élargissant : objet rare ou très cher."), fg=OR)
        else:
            med = connus[len(connus) // 2] if connus else None
            t = "%d annonce%s · moins chère %s · médiane %s" % (
                c["total"], "s" if c["total"] > 1 else "", self._texte(connus[0]) if connus else "?",
                self._texte(med) if med else "?")
            moins_chere = min((av for av in zip(c["annonces"], vals) if av[1] is not None), key=lambda av: av[1], default=None)
            if moins_chere:
                _, moy, manque = comparer(self._mes_lignes(), lignes_annonce(moins_chere[0].get("item", {})), tous_mes=self.o["lignes"])
                if moy is not None:
                    t += "\nTon objet vs la moins chère : %s%s" % (texte_ecart(moy), " (+%d stat en plus)" % manque if manque else "")
            if n_moi:
                t += "\n%d annonce%s à toi, non comptée%s" % (n_moi, "s" if n_moi > 1 else "", "s" if n_moi > 1 else "")
            if note:
                t += "\nÉlargi automatiquement : " + note
            self.etat.config(fg=OR if note else TEXTE, text=t)
        # de la moins chère à la plus chère, en valeur réelle (le site trie avec ses propres taux) ; les tiennes grisées
        for a, v in sorted(((a, val(a)) for a in tout), key=lambda av: (av[1] is None, av[1] or 0))[:MAX_ANNONCES]:
            self._ligne_annonce(a, v, ex_div, a_moi=a not in autres)
        reste = min(len(c["ids"]), MAX_ANNONCES) - len(tout)
        self.plus.config(text="Plus de résultats" if reste > 0 else "")
        self._placer()

    def _afficher_marche(self, garde, res, estime, note, n_propres):
        """Prix de vente ≈ P20 des annonces qui correspondent à ce qui est coché, fourchette P10–P40 et n,
        intervalle de confiance du P20 ; trop peu d'annonces : estimation par régression, marquée « ~estimé »."""
        import marche
        prix_id, ex_div, prix_noms = self.monnaie_fn()
        for wd in self.liste.winfo_children(): wd.destroy()
        chasse = mes_enchasses(self.o, charger_effets(self.dossier))
        val_runes = sum((prix_noms.get(nm.lower(), 0) or 0) * k for nm, k in chasse)
        fond = "#1b1a14"
        box = tk.Frame(self.liste, bg=fond, highlightbackground=BORD, highlightthickness=1)
        box.pack(fill="x", padx=2, pady=(2, 6))
        def ligne(titre, v, gros, couleur_titre=None):
            l = tk.Frame(box, bg=fond); l.pack(fill="x", padx=8, pady=(6 if gros else 0, 2))
            tk.Label(l, text=titre, bg=fond, fg=couleur_titre or (OR if gros else GRIS),
                     font=("Segoe UI Semibold", 9 if gros else 8)).pack(side="left")
            pv = tk.Frame(l, bg=fond); pv.pack(side="right")
            if v * ex_div < 1:
                tk.Label(pv, text="Invendable", bg=fond, fg=ROUGE, font=("Segoe UI Semibold", 13 if gros else 10)).pack(side="left")
                return
            m, n, a = self._prix_vente(v)
            if m in self.imgs:
                tk.Label(pv, image=self.imgs[m], bg=fond).pack(side="left")
            tk.Label(pv, text="%d %s" % (n, a), bg=fond, fg=couleur(v * ex_div),
                     font=("Segoe UI Semibold", 13 if gros else 10)).pack(side="left", padx=(3, 0))
        def texte(t, coul=GRIS):
            tk.Label(box, text=t, bg=fond, fg=coul, font=("Segoe UI", 8), anchor="w", justify="left",
                     wraplength=330).pack(fill="x", padx=8, pady=(0, 2))
        if res["n"] >= marche.N_MIN:
            ligne("Prix de vente (P20)", res["p20"] + val_runes, True)
            texte("fourchette %s – %s  (n=%d)" % (self._texte(res["p10"] + val_runes), self._texte(res["p40"] + val_runes), res["n"]), TEXTE)
            if res["ic"]:
                texte("fiable à 90 %% entre %s et %s" % (self._texte(res["ic"][0] + val_runes), self._texte(res["ic"][1] + val_runes)))
            else:
                texte("intervalle large : encore peu d'annonces")
        elif estime is not None:
            ligne("~estimé", estime + val_runes, True, OR)
            texte("pas assez d'annonces avec ces stats (n=%d) : estimation d'après les %d annonces reçues et le poids "
                  "de chaque stat" % (res["n"], n_propres), OR)
        else:
            texte("pas assez de données (n=%d)" % res["n"], OR)
        if chasse:
            det = ", ".join(("%d× %s" % (k, nm) if k > 1 else nm) for nm, k in chasse)
            texte("dont enchâssés %s : %s" % (self._texte(val_runes) if val_runes else "(sans prix)", det))
        o = self.o
        n_aj, sur = sockets_ajoutables(o.get("categorie"))
        if o.get("socket_drop"):
            texte("★ châsse de drop : %d châsses sans corruption (on ne peut en ajouter que %d%s) — rare et recherché"
                  % (o["chasses"], n_aj, "" if sur == "sûr" else ", d'après un guide"), OR)
        elif o.get("chasses") and n_aj is None:
            texte("châsses : règle inconnue pour cette classe (pas de source fiable)", GRIS)
        elif o.get("chasses") and o.get("corrompu") and n_aj is not None and o["chasses"] > n_aj:
            texte("châsse en plus par corruption : l'objet ne se crafte plus", GRIS)
        if o["rarete"] == "Normal":
            # base de craft : où se placent ses défenses parmi les MÊMES bases en vente (centile)
            meme = [x for x in self.points if x.get("base") == o["base"]]
            notes = []
            for cle in ("prop.ar", "prop.ev", "prop.es"):
                mien = next((l["val"] for l in o["lignes"] if l.get("id") == cle), None)
                vals = [x["stats"][cle] for x in meme if x["stats"].get(cle)]
                if mien and len(vals) >= 5:
                    c = 100.0 * sum(1 for v in vals if v <= mien) / len(vals)
                    notes.append((cle, c))
            if notes:
                noms = {"prop.ar": "armure", "prop.ev": "évasion", "prop.es": "bouclier d'énergie"}
                texte("défenses : " + ", ".join("%s meilleure que %d %% des bases en vente" % (noms[k], c) for k, c in notes), TEXTE)
                if min(c for _, c in notes) >= 90 and (o.get("ilvl") or 0) >= 75 and \
                        (o.get("qualite", 0) >= 10 or (o.get("chasses") or 0) >= (n_aj or 1)):
                    texte("Base de craft ★ : défenses au top, bon niveau d'objet, qualité / châsses", OR)
        # honnêteté de l'échantillon : la recherche trie par prix croissant ; si le marché est plus grand que ce
        # qu'on a reçu, les objets chers (souvent les meilleurs) n'y sont pas -> les prix peuvent être sous-estimés
        total = getattr(self, "total_large", 0)
        info = []
        if total > len(self.points):
            info.append("échantillon : les %d moins chères sur %d — un objet très au-dessus du lot peut valoir plus "
                        "(« Rechercher plus » cherche avec tes stats)" % (len(self.points), total))
        info += note
        self.etat.config(text="\n".join(info) if info else "%d annonces reçues · cocher une stat ne relance pas de recherche" % len(self.points),
                         fg=GRIS)
        e = tk.Frame(self.liste, bg=FOND); e.pack(fill="x", padx=4, pady=(2, 1))
        tk.Label(e, text="prix", bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).pack(side="left")
        tk.Label(e, text="ton objet vs l'annonce", bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).pack(side="right", padx=(0, 34))
        lignes = garde if garde else marche.nettoyer(self.points)[0]
        for x in lignes[:MAX_ANNONCES]:
            self._ligne_annonce(x["annonce"], x["prix"], ex_div)
        self.plus.config(text="Rechercher plus")
        self._placer()

    def _identique(self, it):
        """L'annonce est-elle EXACTEMENT ton objet (nom, base, niveau, toutes les stats) ?"""
        o = self.o
        if propre(it.get("name")) != o["nom"] and propre(it.get("typeLine")) != o["nom"]:
            return False
        if it.get("ilvl") and o["ilvl"] and it.get("ilvl") != o["ilvl"]:
            return False
        mes = sorted(modele(l["texte"]) + str(nombres(l["texte"])) for l in o["lignes"] if l.get("genre") != "prop")
        ses = sorted(modele(l["texte"]) + str(nombres(l["texte"])) for l in lignes_annonce(it) if l.get("genre") != "prop")
        return bool(mes) and mes == ses

    def _a_moi(self, a):
        """Annonce de toi : compte connu, ou objet identique au tien (le compte est alors retenu pour la suite)."""
        nom = (a.get("listing", {}).get("account", {}).get("name") or "")
        cle = nom.split("#")[0].lower()
        if cle and cle in self.comptes:
            return True
        if self._identique(a.get("item", {})):
            if cle:
                self.comptes.add(cle)
                try:
                    with open(self.f_comptes, "a", encoding="utf-8") as f:
                        f.write(nom + "\n")
                except OSError:
                    pass
            return True
        return False

    def _mes_lignes(self):
        """Mes stats prises en compte pour comparer : celles cochées (toutes si les choix ne sont pas encore prêts)."""
        ch = getattr(self, "choix", None)
        return [l for i, l in enumerate(self.o["lignes"]) if not ch or ch["lignes"][i]] or self.o["lignes"]

    def _ligne_annonce(self, a, div, ex_div, a_moi=False):
        L, it = a.get("listing", {}), a.get("item", {})
        p = L.get("price") or {}
        f = tk.Frame(self.liste, bg="#101014" if a_moi else LIGNE); f.pack(fill="x", pady=1)
        self._demande(f, p, div, ex_div).pack(side="left", padx=(6, 0), pady=1)
        oeil = tk.Label(f, text="👁", bg=f["bg"], fg=GRIS, font=("Segoe UI Emoji", 10), cursor="hand2")
        oeil.pack(side="right", padx=(2, 6))
        oeil.bind("<Button-1>", lambda e: self._voir(a, div, ex_div))
        oeil.bind("<Enter>", lambda e: oeil.config(fg=OR)); oeil.bind("<Leave>", lambda e: oeil.config(fg=GRIS))
        _, moy, manque = comparer(self._mes_lignes(), lignes_annonce(it), tous_mes=self.o["lignes"])
        t = texte_ecart(moy) if moy is not None else "?"
        if manque:
            t += " +%d" % manque
        if a_moi:
            tk.Label(f, text="ton annonce", bg=f["bg"], fg="#6b707a", width=11, anchor="e",
                     font=("Segoe UI", 8)).pack(side="right", padx=(4, 2))
        else:
            tk.Label(f, text=t, bg=LIGNE, fg=couleur_ecart(moy if moy is not None else 0), width=8, anchor="e",
                     font=("Segoe UI Semibold", 9)).pack(side="right", padx=(4, 2))
        info = " · ".join(s for s in ("niv. %s" % it.get("ilvl") if it.get("ilvl") else "", depuis(L.get("indexed", "")),
                                       (L.get("account", {}).get("name") or "")[:12]) if s)
        tk.Label(f, text=info, bg=f["bg"], fg="#6b707a" if a_moi else GRIS, font=("Segoe UI", 8)).pack(side="right")

    # --- l'œil : l'objet du vendeur à côté du tien ---
    def _voir(self, a, div, ex_div):
        if self.oeil:
            self.oeil.destroy()
        it, L = a.get("item", {}), a.get("listing", {})
        self.oeil = w = tk.Toplevel(self.r)
        w.withdraw()
        w.overrideredirect(True); w.attributes("-topmost", True); w.configure(bg=BORD)
        c = tk.Frame(w, bg=FOND); c.pack(fill="both", expand=True, padx=1, pady=1)
        h = tk.Frame(c, bg=FOND); h.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(h, text="Comparer", bg=FOND, fg=TEXTE, font=("Segoe UI Semibold", 10)).pack(side="left")
        x = tk.Label(h, text="✕", bg=FOND, fg=GRIS, font=("Segoe UI Symbol", 10), cursor="hand2")
        x.pack(side="right"); x.bind("<Button-1>", lambda e: (w.destroy(), setattr(self, "oeil", None)))
        cols = tk.Frame(c, bg=FOND); cols.pack(fill="both", padx=10, pady=(0, 10))
        lignes_sien = lignes_annonce(it)
        mien = {modele(l["texte"]): valeur_ligne(l["texte"]) for l in self.o["lignes"]}
        sien = {}
        for l in lignes_sien:
            sien.setdefault(modele(l["texte"]), valeur_ligne(l["texte"]))
        def colonne(col, titre, nom, base, ilvl, lignes, autre, prix_div=None):
            f = tk.Frame(cols, bg=FOND); f.grid(row=0, column=col, sticky="nw", padx=(0 if col == 0 else 18, 0))
            tk.Label(f, text=titre, bg=FOND, fg=GRIS, font=("Segoe UI", 8)).pack(anchor="w")
            tk.Label(f, text=nom, bg=FOND, fg=RARETE.get(it.get("rarity"), TEXTE) if col else RARETE.get(self.o["rarete"], TEXTE),
                     font=("Segoe UI Semibold", 10)).pack(anchor="w")
            if base and base != nom:
                tk.Label(f, text=base, bg=FOND, fg=TEXTE, font=("Segoe UI", 9)).pack(anchor="w")
            bas = tk.Frame(f, bg=FOND); bas.pack(anchor="w", fill="x")
            if prix_div is not None:
                self._demande(bas, L.get("price") or {}, prix_div, ex_div).pack(side="left", padx=(0, 8))
            tk.Label(bas, text="niv. %s" % ilvl if ilvl else "", bg=FOND, fg=GRIS, font=("Segoe UI", 8)).pack(side="left")
            tk.Frame(f, bg=BORD, height=1).pack(fill="x", pady=(4, 0))
            g = tk.Frame(f, bg=FOND); g.pack(anchor="w", fill="x")
            g.columnconfigure(0, weight=1)
            rang = 0
            for k, l in enumerate(lignes):
                m, v = modele(l["texte"]), valeur_ligne(l["texte"])
                if l.get("genre") == "rune":
                    e = None                                   # objet enchâssé : compté à part, pas une stat
                elif m not in autre:
                    e = None
                elif col == 0:
                    e = ecart(v, autre[m])                         # ta colonne : toi par rapport à lui
                else:
                    e = ecart(autre[m], v)                         # sa colonne : même écart, signe inversé
                    e = -e if e is not None else None
                fg = "#6b707a" if l.get("genre") == "rune" else TEXTE if m not in autre else couleur_ecart(e) if e is not None else GRIS
                if k:                                              # séparation discrète entre deux stats
                    tk.Frame(g, bg="#1e1f27", height=1).grid(row=rang, column=0, columnspan=3, sticky="ew"); rang += 1
                tk.Label(g, text=l["texte"], bg=FOND, fg=fg, font=("Segoe UI", 9), anchor="w", justify="left",
                         wraplength=250).grid(row=rang, column=0, sticky="w", pady=2)
                tk.Label(g, text=l.get("palier", ""), bg=FOND, fg="#5c6068", font=("Segoe UI", 7)).grid(row=rang, column=1, padx=(4, 0))
                tk.Label(g, text=("enchâssé" if l.get("genre") == "rune" else texte_ecart(e) if e is not None else
                                  ("absent chez l'autre" if m not in autre else "")),
                         bg=FOND, fg=couleur_ecart(e) if e is not None else "#5c6068",
                         font=("Segoe UI Semibold" if e is not None else "Segoe UI", 8 if e is not None else 7)).grid(
                             row=rang, column=2, sticky="e", padx=(8, 0))
                rang += 1
        colonne(0, "Ton objet", self.o["nom"], self.o["base"], self.o["ilvl"], self.o["lignes"], sien)
        colonne(1, "Annonce de %s · %s" % ((L.get("account", {}).get("name") or "?")[:16], depuis(L.get("indexed", ""))),
                propre(it.get("name")) or propre(it.get("typeLine")), propre(it.get("typeLine")), it.get("ilvl"),
                lignes_sien, mien, prix_div=div or 0)
        _, moy, manque = comparer(self._mes_lignes(), lignes_sien, tous_mes=self.o["lignes"])
        if moy is not None:
            tk.Label(c, text="En moyenne, ton objet : %s%s" % (texte_ecart(moy), "  ·  +%d stat qu'il n'a pas" % manque if manque else ""),
                     bg=FOND, fg=couleur_ecart(moy), font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=10, pady=(0, 2))
        w.update_idletasks()
        X = self.w.winfo_x() + self.w.winfo_width() + 6
        if X + w.winfo_reqwidth() > self.r.winfo_screenwidth():
            X = max(0, self.w.winfo_x() - w.winfo_reqwidth() - 6)
        w.geometry("+%d+%d" % (X, self.w.winfo_y()))
        sans_focus(w)
        w.deiconify()

    # --- divers ---
    def _placer(self):
        """Au milieu de l'écran (recentrée quand elle s'agrandit avec les résultats), sauf si tu l'as déplacée."""
        w = self.w
        w.update_idletasks()
        W, H = self.r.winfo_screenwidth(), self.r.winfo_screenheight()
        larg = max(380, min(520, self.cadre.winfo_reqwidth() + 2)); haut = self.cadre.winfo_reqheight() + 2
        x = (W - larg) // 2
        y = max(10, min((H - haut) // 2, H - haut - 10))
        if getattr(self, "deplace", False):
            x, y = w.winfo_x(), w.winfo_y()
        w.geometry("%dx%d+%d+%d" % (larg, haut, x, y))

    def _prendre(self, e):
        self.dx, self.dy = e.x_root - self.w.winfo_x(), e.y_root - self.w.winfo_y()
    def _glisser(self, e):
        self.deplace = True
        self.w.geometry("+%d+%d" % (e.x_root - self.dx, e.y_root - self.dy))

    def fermer(self):
        self.jeton += 1
        for w in (self.oeil, self.w):
            if w:
                try: w.destroy()
                except tk.TclError: pass
        self.w = self.oeil = None
        self.deplace = False
        self.dernier = None

    @staticmethod
    def _bouton_bas():
        import ctypes
        k = ctypes.windll.user32.GetAsyncKeyState
        return bool((k(0x01) | k(0x02) | k(0x04)) & 0x8000)          # gauche, droit ou milieu

    def _dedans(self, x, y):
        for w in (self.w, self.oeil):
            try:
                if w and w.winfo_viewable() and w.winfo_rootx() <= x < w.winfo_rootx() + w.winfo_width() \
                        and w.winfo_rooty() <= y < w.winfo_rooty() + w.winfo_height():
                    return True
            except tk.TclError:
                pass
        return False

    def _surveiller_clics(self):
        """Un clic ailleurs (dans le jeu ou n'importe où) ferme la fenêtre de prix et la comparaison.
        La fenêtre ne prend jamais le focus (sinon le jeu ferme le stash) : on regarde donc la souris directement.
        Le clic, lui, arrive normalement au jeu."""
        if not self.w:
            return
        bas = self._bouton_bas()
        if bas and not self._souris:
            import ctypes
            from ctypes import wintypes
            p = wintypes.POINT(); ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
            if not self._dedans(p.x, p.y):
                self.fermer()
                return
        self._souris = bas
        self.r.after(40, self._surveiller_clics)

    def ouverte(self):
        return self.w is not None

def fmt(x):
    return "%.0f" % x if x >= 10 else "%.1f" % x if x >= 1 else "%.2f" % x

def couleur(ex):
    return "#ff6fd0" if ex >= 100 else "#ffa03a" if ex >= 20 else "#e9dcae" if ex >= 3 else TEXTE

# ---------- journal (petit fichier texte à côté de l'exe, pour comprendre un souci) ----------
JOURNAL = [None]
def noter(msg):
    if not JOURNAL[0]:
        return
    try:
        if os.path.exists(JOURNAL[0]) and os.path.getsize(JOURNAL[0]) > 200000:
            os.replace(JOURNAL[0], JOURNAL[0] + ".old")
        with open(JOURNAL[0], "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass

# ---------- raccourci Alt+E (jeu au premier plan seulement) ----------
def ecouter_alt_e(stop, declenche, jeu_au_premier_plan, echap=lambda: None):
    """Crochet clavier : Alt+E dans le jeu est gardé pour l'outil (le jeu ne le reçoit pas) et lance declenche().
    Ailleurs (autres fenêtres), Alt+E passe normalement."""
    import ctypes
    from ctypes import wintypes
    u, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    class KB(ctypes.Structure):
        _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]
    PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    u.CallNextHookEx.restype = ctypes.c_ssize_t
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, PROC, wintypes.HINSTANCE, wintypes.DWORD]
    u.SetWindowsHookExW.restype = wintypes.HHOOK
    k32.GetModuleHandleW.restype = wintypes.HMODULE     # sinon l'adresse 64 bits est tronquée et le crochet échoue
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    garde = [False]
    def proc(n, wp, lp):
        if n == 0:
            kb = ctypes.cast(lp, ctypes.POINTER(KB)).contents
            if kb.vk == 0x1B and wp in (0x100, 0x104) and jeu_au_premier_plan():
                echap()                                                      # Échap passe quand même au jeu
            if kb.vk == 0x45 and not (kb.flags & 0x10):                     # E, pas une touche simulée
                if wp in (0x100, 0x104):                                     # appui
                    alt = u.GetAsyncKeyState(0x12) & 0x8000
                    ctrl = u.GetAsyncKeyState(0x11) & 0x8000
                    if alt and not ctrl and jeu_au_premier_plan():
                        if not garde[0]:
                            evenements.append("Alt+E capté (E gardé, le jeu ne le reçoit pas)")
                            declenche()
                        garde[0] = True
                        return 1
                elif garde[0]:                                               # relâchement du E gardé
                    garde[0] = False
                    return 1
        return u.CallNextHookEx(None, n, wp, lp)
    evenements = []                    # écrits hors du crochet (il doit répondre vite à Windows)
    cb = PROC(proc)
    h = u.SetWindowsHookExW(13, cb, k32.GetModuleHandleW(None), 0)
    if not h:
        noter("ERREUR : raccourci Alt+E non installé (code Windows %d)" % k32.GetLastError())
        return False
    noter("raccourci Alt+E installé")
    msg = wintypes.MSG()
    while not stop.is_set():
        if u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg)); u.DispatchMessageW(ctypes.byref(msg))
        else:
            while evenements:
                noter(evenements.pop(0))
            time.sleep(0.005)
    u.UnhookWindowsHookEx(h)
    noter("raccourci Alt+E retiré")
    return True

def copier_objet():
    """Un seul Ctrl+C envoyé au jeu : la fonction 'copier l'objet survolé' du jeu, rien d'autre, une fois par Alt+E.
    Alt est d'abord relâché pour le jeu : avec Alt tenu, PoE2 ne prend pas Ctrl+Alt+C pour une copie et voit
    juste 'C' (= panneau du personnage chez toi), ce qui fermait le stash. Petites pauses : le jeu lit les touches
    image par image, il doit voir Ctrl enfoncé AVANT le C."""
    import ctypes
    u = ctypes.windll.user32
    for vk in (0x12, 0xA4, 0xA5):                       # Alt, Alt gauche, Alt droit : relâchés pour le jeu
        u.keybd_event(vk, 0, 2, 0)
    time.sleep(0.03)
    u.keybd_event(0x11, 0, 0, 0); time.sleep(0.03)
    u.keybd_event(0x43, 0, 0, 0); time.sleep(0.03)
    u.keybd_event(0x43, 0, 2, 0); time.sleep(0.02)
    u.keybd_event(0x11, 0, 2, 0)

# ---------- alerte au milieu de l'écran : le site d'échange nous fait patienter ----------
class Alerte:
    """Message centré, par-dessus le jeu, avec le temps à attendre avant la prochaine recherche.
    Ne prend pas le focus, laisse passer les clics. Reste VISIBLE 2,5 s (le temps de lire), puis s'efface vite."""
    VISIBLE, FONDU = 2.5, 0.3

    def __init__(self, racine):
        self.r, self.w, self.fin, self.cache_a = racine, None, 0.0, 0.0

    def montrer(self, fin):
        self.fin = max(self.fin, fin)
        self.cache_a = time.time() + self.VISIBLE           # (re)montrée : encore 2,5 s à l'écran
        if self.w:
            self.w.attributes("-alpha", 0.96)
        if not self.w:
            import ctypes
            self.w = w = tk.Toplevel(self.r)
            w.withdraw(); w.overrideredirect(True); w.attributes("-topmost", True); w.configure(bg=ROUGE)
            c = tk.Frame(w, bg="#1a0f10"); c.pack(fill="both", expand=True, padx=2, pady=2)
            h = tk.Frame(c, bg="#1a0f10"); h.pack(padx=22, pady=(14, 2))
            tk.Label(h, text="⚠", bg="#1a0f10", fg=ROUGE, font=("Segoe UI Symbol", 18)).pack(side="left", padx=(0, 10))
            tk.Label(h, text="Site d'échange : trop de demandes", bg="#1a0f10", fg=TEXTE,
                     font=("Segoe UI Semibold", 13)).pack(side="left")
            self.compte = tk.Label(c, bg="#1a0f10", fg=OR, font=("Segoe UI Semibold", 22))
            self.compte.pack(padx=22)
            tk.Label(c, text="avant de pouvoir refaire une recherche", bg="#1a0f10", fg=GRIS,
                     font=("Segoe UI", 9)).pack(padx=22, pady=(0, 14))
            sans_focus(w)
            u = ctypes.windll.user32
            hwnd = u.GetParent(w.winfo_id())
            w.attributes("-alpha", 0.96)          # rend la fenêtre « calque » (sinon invisible avec les clics traversants)
            u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x20)               # les clics traversent
            w.update_idletasks()
            W, H = self.r.winfo_screenwidth(), self.r.winfo_screenheight()
            w.geometry("+%d+%d" % ((W - w.winfo_reqwidth()) // 2, int(H * 0.42) - w.winfo_reqheight() // 2))
            w.deiconify()
            self._tic()

    def _tic(self):
        if not self.w:
            return
        now = time.time()
        reste = int(math.ceil(self.fin - now))
        if reste <= 0 or now >= self.cache_a + self.FONDU:
            self.w.destroy(); self.w = None
            return
        if now >= self.cache_a:                                      # fondu rapide
            self.w.attributes("-alpha", max(0.0, 0.96 * (1 - (now - self.cache_a) / self.FONDU)))
            self.r.after(30, self._tic)
            return
        self.compte.config(text="%d:%02d" % (reste // 60, reste % 60))
        self.r.after(200, self._tic)

def blocage_en_cours():
    """Fin du blocage imposé par le site d'échange (429 ou pénalité annoncée), 0 s'il n'y en a pas."""
    fin = max(RECHERCHE.bloque, FETCH.bloque)
    return fin if fin > time.time() + 1 else 0.0


# ---------- estimation automatique (en fond) des uniques chers survolés ----------
def fourchette(bas, haut, prix_id, ex_div):
    """« 6–30 » en entiers, dans UNE monnaie où les DEUX bornes se lisent (jamais « 0–1 div » : le plus bas
    décide de la monnaie). Une seule valeur si les deux se confondent. -> (monnaie, texte)."""
    unites = (("divine", 1.0), ("chaos", prix_id.get("chaos") or 1 / 30), ("exalted", 1 / ex_div))
    m, u = next(((m, u) for m, u in unites if bas / u >= 1), unites[-1])
    n_bas, n_haut = max(1, int(round(bas / u))), max(1, int(round(haut / u)))
    if n_bas >= n_haut:
        return m, str(n_haut)
    return m, "%d–%d" % (n_bas, n_haut)

def prix_vente(div, prix_id, ex_div):
    """Prix entier à mettre en vente (même règle que la fenêtre Alt+E). -> (monnaie, entier)."""
    chaos_div = prix_id.get("chaos") or (1 / 30)
    for m, v in (("divine", div), ("chaos", div / chaos_div), ("exalted", div * ex_div)):
        if v >= 1 and abs(round(v) - v) / v <= .05:
            return m, int(round(v))
    return "exalted", max(1, int(round(div * ex_div)))

class EstimationAuto:
    """Unique identifié de plus de 20 div survolé : ses stats lues dans l'info-bulle sont chiffrées EN FOND, avec la
    même estimation qu'Alt+E (stats pondérées, annonces qui ressemblent, médiane). Une fois par objet et par jour,
    avec la part « fond » du limiteur (ne bloque jamais tes Alt+E)."""
    def __init__(self, dossier, ligue, monnaie_fn, noter=lambda m: None):
        self.dossier, self.ligue, self.monnaie_fn, self.noter = dossier, ligue, monnaie_fn, noter
        # verrou RÉENTRANT : demander() relit la dernière estimation en tenant déjà le verrou
        self.res, self.file, self.verrou = {}, queue.Queue(), threading.RLock()
        self.pause = lambda: False
        self.jour, self.stats, self.rech, self.comptes = None, None, None, set()
        # marché d'un unique (nom, base) -> annonces : UNE recherche par unique et par jour. Les stats lues ne
        # changent pas la requête (aucun filtre de stat) ; une autre lecture OCR du même objet ne relance donc rien
        self.marches, self.jour_marches = {}, None
        # résultats gardés sur le disque pour la journée : après un redémarrage, ni calcul ni requête
        self.f = prix_trade.fichier(dossier, "estimations_auto.json")
        d = lire_json(self.f)
        if d.get("date") == aujourdhui() and d.get("v") == 5:      # v5 : marché réel (naturels les moins chers)
            self.res = {tuple(json.loads(k)): v for k, v in d.get("r", {}).items()}
            self.jour = aujourdhui()
        try:
            self.comptes = {l.strip().split("#")[0].lower() for l in open(os.path.join(dossier, "mon_compte.txt"),
                                                                           encoding="utf-8") if l.strip()}
        except OSError:
            pass

    def _signature(self, lignes):
        """Les seules VRAIES stats lues (reconnues par le site, avec leur valeur) : le texte voisin de l'info-bulle
        (« 1206 Tribute », planque...) et les petites variations de l'OCR ne changent pas l'objet."""
        if not self.stats or getattr(self, "jour_stats", None) != aujourdhui():
            self.stats, self.jour_stats = Stats(self.dossier), aujourdhui()
            self.rech = Recherches(self.dossier, self.ligue)
        sig = set()
        for l in lignes:
            t = self.stats.trouver(l, "explicit", True)
            if t and t[1] is not None:
                sig.add("%s=%g" % (t[0], round(t[1], 1)))
        return frozenset(sig)

    def demander(self, nom, base, lignes):
        """-> [bas, prix, haut] en div si connu, None sinon (calcul lancé en fond, une seule fois par objet).
        Une lecture PARTIELLE (une stat ratée par l'OCR) réutilise l'estimation déjà faite pour cet objet."""
        if self.jour != aujourdhui():
            with self.verrou:
                self.res.clear()
            self.jour = aujourdhui()
        sig = self._signature(lignes)                      # peut être vide (stats illisibles) : prix du marché seul
        cle = (nom, base, "|".join(sorted(sig)))
        with self.verrou:
            # la lecture la plus COMPLÈTE de cet objet fait foi : une lecture partielle (stat ratée par l'OCR)
            # reprend son résultat, ou attend qu'il soit prêt, sans jamais lancer son propre calcul
            plus_complets = [(len(s_.split("|")) if s_ else 0, v) for (n, b, s_), v in self.res.items()
                             if n == nom and b == base and sig <= set(s_.split("|") if s_ else [])]
            faits = [x for x in plus_complets if isinstance(x[1], list)]
            if faits:
                return max(faits, key=lambda x: x[0])[1]
            if plus_complets:                              # déjà en calcul (lui ou un plus complet)
                return self.dernier(nom, base)
            self.res[cle] = None
        self.file.put((cle, nom, base, list(lignes)))
        return self.dernier(nom, base)

    def dernier(self, nom, base):
        """Dernière estimation faite pour cet unique : le badge la garde pendant un recalcul (pas de saut)."""
        with self.verrou:
            vus = [v for (n, b, _), v in self.res.items() if n == nom and b == base and isinstance(v, list)]
        return vus[-1] if vus else None

    def boucle(self, stop):
        while not stop.is_set():
            try:
                cle, nom, base, lignes = self.file.get(timeout=.5)
            except queue.Empty:
                continue
            if self.pause():                               # Marché ouvert : aucune recherche, redemandé plus tard
                with self.verrou:
                    self.res.pop(cle, None)
                continue
            try:
                v = self._estimer(nom, base, lignes)
            except Exception as e:
                v = None
                self.noter("estimation auto (%s) : %r" % (nom, e))
            with self.verrou:
                self.res[cle] = v if v is not None else "?"
                faits = {json.dumps(list(k)): x for k, x in self.res.items() if x is not None}
            try:
                with prix_trade.verrou_fichier("estimations_auto"):
                    d = lire_json(self.f)
                    autres = d.get("r", {}) if d.get("date") == aujourdhui() and d.get("v") == 5 else {}
                    autres.update(faits)                  # garde aussi ce que les autres PC ont estimé
                    prix_trade.ecrire_json(self.f, {"date": aujourdhui(), "r": autres, "v": 5})
            except OSError:
                pass

    def _estimer(self, nom, base, lignes):
        if not self.stats or getattr(self, "jour_stats", None) != aujourdhui():
            self.stats, self.jour_stats = Stats(self.dossier), aujourdhui()
            self.rech = Recherches(self.dossier, self.ligue)
        texte = "Rarity: Unique\n%s\n%s\n--------\nItem Level: 1\n--------\n%s" % (nom, base, "\n".join(lignes))
        o = lire_objet(texte)
        o["categorie"] = None
        for l in o["lignes"]:
            t = self.stats.trouver(l["texte"], l["genre"], True)
            if t:
                l["id"], val = t
                if val is not None and val > 0:
                    l["val"] = val; l["min"] = minimum(val, POURCENT)
        o["lignes"] = [l for l in o["lignes"] if l.get("id")]          # seulement ce qui a été bien lu
        # UNE recherche : les exemplaires NATURELS les moins chers de cet unique, quels que soient leurs jets (le vrai
        # marché) ; chacun corrigé par ton écart pondéré avec lui (+100 % au plus). Les quelques annonces aux jets
        # parfaits sont souvent affichées très cher et ne se vendent pas : on ne part plus d'elles.
        corps = construire(o, self.stats, {"lignes": [False] * len(o["lignes"]), "base": False, "ilvl": False})
        if self.jour_marches != aujourdhui():
            self.marches, self.jour_marches = {}, aujourdhui()
        c = self.marches.get((nom, base))
        if c is None:                                      # en fond : la part « fond » du limiteur, jamais celle d'Alt+E
            c = self.rech.chercher(corps, 10, part=prix_trade.PART_FOND)
            self.marches[(nom, base)] = c
        autres = [a for a in c["annonces"]
                  if (a.get("listing", {}).get("account", {}).get("name") or "").split("#")[0].lower() not in self.comptes]
        prix_id, ex_div, prix_noms = self.monnaie_fn()
        if not autres:
            return None
        mes = [l for l in o["lignes"] if l.get("genre") != "rune"]
        if mes:
            r = calculer(o, mes, autres, prix_id, prix_noms, self.dossier)
            if r:
                self.noter("estimation auto %s : %.2f div, de %.2f à %.2f" % (nom, r["est"], r["bas"], r["haut"]))
                return [r["bas"], r["est"], r["haut"]]
        vals = sorted(v for v in (((a.get("listing", {}).get("price") or {}).get("amount", 0) *
                                   (prix_id.get((a.get("listing", {}).get("price") or {}).get("currency")) or 0)) for a in autres) if v)
        if not vals:
            return None
        med = vals[len(vals) // 2]
        return [vals[0], med, med]                          # stats illisibles : du moins cher à la médiane
