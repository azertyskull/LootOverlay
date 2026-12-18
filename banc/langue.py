# Langue du jeu (anglais / français) : tout ce qui dépend du texte affiché ou copié par le jeu.
# 'auto' lit la langue dans la config du jeu (poe2_production_Config.ini, section [LANGUAGE]).
import os, re

INIS = [os.path.join(os.path.expanduser("~"), d, "My Games", "Path of Exile 2", "poe2_production_Config.ini")
        for d in ("OneDrive\\Documents", "Documents", "OneDrive\\Documenti", "OneDrive\\Dokumente")]
SITES = {"en": "https://www.pathofexile.com", "fr": "https://fr.pathofexile.com"}
OCR = {"en": "en-US", "fr": "fr-FR"}
NOMS = {"auto": "Auto", "en": "English", "fr": "Français"}
COURANTE = ["en"]

def langue_du_jeu():
    for f in INIS:
        try:
            t = open(f, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        m = re.search(r"^\[LANGUAGE\][^\[]*?^language=(\w+)", t, re.M | re.S)
        if m:
            return "fr" if m.group(1).lower().startswith("fr") else "en"
    return "en"

def choisir(reglage):
    """reglage : 'auto', 'en' ou 'fr' -> langue effective."""
    return langue_du_jeu() if reglage in (None, "", "auto") else reglage

def regler(l):
    """Applique la langue partout : site d'échange, OCR."""
    COURANTE[0] = l if l in SITES else "en"
    import prix_trade, ocr_sol
    prix_trade.regler_site(SITES[COURANTE[0]], COURANTE[0])
    ocr_sol.regler_ocr(OCR[COURANTE[0]])

def site():
    return SITES[COURANTE[0]]

# ---------- texte copié (Ctrl+C) ----------
RE_RARETE = re.compile(r"^\s*(?:Rarity|Raret[ée])\s*:\s*(.+?)\s*$", re.M)
RE_CLASSE = re.compile(r"^\s*(?:Item Class|Classe d'objets?|Classe d’objets?)\s*:\s*(.+?)\s*$", re.M)
RE_ILVL = re.compile(r"^\s*(?:Item Level|Niveau (?:d'|d’|de l'|de l’)objet)\s*:\s*(\d+)", re.M)
RE_PILE = re.compile(r"(?:Stack Size|Taille de (?:la )?pile)\s*:\s*([\d\s., \xa0]+)/")
RARETES = {"magic": "Magic", "magique": "Magic", "normal": "Normal", "normale": "Normal", "rare": "Rare",
           "unique": "Unique", "gem": "Gem", "gemme": "Gem", "currency": "Currency", "monnaie": "Currency",
           "objet monétaire": "Currency", "objets monétaires": "Currency"}
CORROMPU = ("Corrupted", "Corrompu", "Corrompue")
A_IGNORER = CORROMPU + ("Note:", "Note :", "Unidentified", "Non identifié", "Non identifiée", "Mirrored", "Dupliqué",
                        "Sanctified", "Sanctifié",
                        # texte d'usage (joyaux, charmes…) : pas une stat
                        "Place into", "Right click", "Right-click", "Placez", "Placer dans", "Clic droit", "Faites un clic droit")
RARETE_AFFICHEE = {"fr": {"Magic": "Magique", "Normal": "Normal", "Rare": "Rare", "Unique": "Unique", "Gem": "Gemme",
                          "Currency": "Monnaie"}}

def est_objet(texte):
    return bool(texte) and RE_RARETE.search(texte) is not None

def rarete(texte):
    m = RE_RARETE.search(texte or "")
    return RARETES.get(m.group(1).strip().lower(), m.group(1).strip()) if m else ""

def pile(texte):
    m = RE_PILE.search(texte or "")
    return max(1, int(re.sub(r"\D", "", m.group(1)))) if m and re.sub(r"\D", "", m.group(1)) else 1

def genre_mod(mot):
    """'implicit' / 'implicite' / 'fracturé'... -> genre de stat du site d'échange, ou None."""
    m = (mot or "").lower()
    for cles, g in ((("implicit",), "implicit"), (("rune", "augment"), "rune"), (("enchant",), "enchant"),
                    (("fractur",), "fractured"), (("craft", "façonn", "faconn", "artisan"), "crafted"),
                    (("desecrat", "profan"), "desecrated")):
        if any(c in m for c in cles):
            return g
    return None

# ---------- journal du jeu (Client.txt) ----------
RE_NIV = re.compile(r"\] : (\S+) \(([^)]+)\) (?:is now level|a atteint le niveau) (\d+)")
RE_MORT = re.compile(r"\] : (\S+) (?:has been slain|a été tuée?|a été vaincue?|est morte?)\.")
NIVEAU_MOTS = ("is now level", "a atteint le niveau")
# « X has joined the area » n'est écrit que pour les AUTRES joueurs : ce n'est donc jamais ton perso
RE_GROUPE = re.compile(r"\] : (\S+) (?:has joined the area|has left the area|a rejoint la zone|a quitté la zone)\.")
GROUPE_MOTS = ("joined the area", "left the area", "a rejoint la zone", "a quitté la zone")
RE_SESSION = re.compile(r"\[\w+ Client (\d+)\]")      # n° du processus du jeu : une session de jeu

# ---------- panneaux à ignorer pour les prix à l'écran (titres, sans accents, en minuscules) ----------
PANNEAUX_GAUCHE = ("stash", "guild stash", "sell", "purchase", "currency exchange", "merchant", "trade", "buy", "vendor",
                   "coffre", "coffre de guilde", "vendre", "acheter", "marchand", "echange", "echange de devises",
                   "bureau de change")
PANNEAUX_DROITE = ("inventory", "inventaire")
