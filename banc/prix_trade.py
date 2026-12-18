# Prix des uniques par le site d'échange officiel (poe.ninja ne les donne pas pour PoE2), avec :
#  - un cache à la journée : un unique déjà vérifié aujourd'hui n'est jamais redemandé (fichier prix_uniques.json) ;
#  - une file d'attente : une seule requête à la fois, jamais deux fois le même unique ;
#  - un limiteur prudent : les limites sont lues dans les réponses de GGG (X-Rate-Limit-*), et on n'en utilise
#    que la MOITIÉ, car elles sont partagées avec ton navigateur (même adresse IP) ; au moins 8 s entre deux
#    recherches ; en cas de refus (429), on s'arrête le temps demandé, et cette pause est gardée sur le disque.
import json, os, queue, re, statistics, threading, time, urllib.error, urllib.parse, urllib.request

SITE = "https://www.pathofexile.com/api/trade2/"
LANGUE = "en"                # les noms (objets, stats) dépendent de la langue du site : caches séparés par langue

def regler_site(racine, langue):
    global SITE, LANGUE
    SITE, LANGUE = racine.rstrip("/") + "/api/trade2/", langue

# ---------- partage entre plusieurs PC (même adresse IP = mêmes limites chez GGG) ----------
# Un dossier partagé sur le réseau local : caches communs (ce qu'un PC a cherché sert aux autres) et limiteur commun
# (tous les LootOverlay de la maison comptent ensemble). Vide = chaque PC pour soi.
PARTAGE = [None]

def regler_partage(dossier):
    PARTAGE[0] = dossier if dossier and os.path.isdir(dossier) else None
    return PARTAGE[0]

class verrou_fichier:
    """Verrou entre PC : un fichier '.lock' créé en exclusif dans le dossier partagé. Un verrou de plus de 10 s
    (PC éteint en plein milieu) est considéré abandonné."""
    def __init__(self, nom):
        self.f = os.path.join(PARTAGE[0], nom + ".lock") if PARTAGE[0] else None
    def __enter__(self):
        if not self.f:
            return self
        fin = time.time() + 5
        while time.time() < fin:
            try:
                os.close(os.open(self.f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)); self.pris = True
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.f) > 10:
                        os.remove(self.f)
                except OSError:
                    pass
                time.sleep(.03)
            except OSError:
                break
        self.pris = False                                  # dossier injoignable : on continue sans verrou
        return self
    def __exit__(self, *a):
        if self.f and getattr(self, "pris", False):
            try: os.remove(self.f)
            except OSError: pass

def ecrire_json(f, d):
    """Écriture d'un seul coup (fichier temporaire puis remplacement) : un autre PC ne lit jamais un fichier à moitié écrit."""
    tmp = "%s.%d.tmp" % (f, os.getpid())
    with open(tmp, "w", encoding="utf-8") as h:
        json.dump(d, h, ensure_ascii=False)
    os.replace(tmp, f)

def fichier(dossier, nom):
    """'trade_stats.json' -> 'trade_stats_fr.json' (un cache par langue), dans le dossier partagé s'il y en a un."""
    b, e = os.path.splitext(nom)
    return os.path.join(PARTAGE[0] or dossier, "%s_%s%s" % (b, LANGUE, e))
UA = {"User-Agent": "loot-overlay/1.0"}
ECART_RECHERCHE = 8.0      # secondes minimum entre deux recherches
MARGE = 0.5                # part des limites de GGG qu'on s'autorise (par défaut)
PART_FOND = 0.2            # prix en fond (uniques survolés...) : 20 % des limites PAR PC ; deux PC sur la même
                           # adresse IP (mêmes limites chez GGG) = 40 %, il en reste 60 % pour ton navigateur
PART_MANUEL = 0.6          # Alt+E (tu attends le résultat) : jusqu'à 60 % ; il reste toujours 40 % pour ton navigateur
# unique « naturel » : non corrompu, sans chasse ajoutée (donc sans rune), sans qualité -> le vrai prix de l'objet
# variantes « runiques » d'une base, rares et bien plus chères : anglais (préfixe) ou français (suffixe)
RE_VARIANTE = re.compile(r"\b(?:Runemastered|Runeforged|Runeborn)\b|runeforg[ée]|runoma[iî]tris", re.I)
FILTRES_NATUREL = {"misc_filters": {"filters": {"corrupted": {"option": "false"}}},
                   "equipment_filters": {"filters": {"rune_sockets": {"max": 0}}},
                   "type_filters": {"filters": {"quality": {"max": 0}}}}
FILTRES_NON_CORROMPU = {"misc_filters": {"filters": {"corrupted": {"option": "false"}}}}
# uniques qui tombent TOUJOURS corrompus (The Adorned, bijou du Trialmaster) : chercher sans exclure les corrompus
TOUJOURS_CORROMPUS = {"The Adorned"}

def cle_prix(nom, base):
    """Clé du cache des prix d'uniques. Les toujours-corrompus ont leur propre clé (« |tc ») : l'ancienne recherche
    qui les excluait (0 résultat, gardé dans le cache du jour) ne bloque plus la nouvelle."""
    return "%s|%s%s" % (nom, base, "|tc" if nom in TOUJOURS_CORROMPUS else "")
MAX_CANDIDATS = 8          # une base avec plus d'uniques possibles que ça : pas de recherche (trop de requêtes)

def aujourdhui():
    return time.strftime("%Y-%m-%d")

class Limiteur:
    """Une politique de GGG (recherche ou fetch). etat : [(nombre, fenêtre en s, max)] de la dernière réponse.
    Avec un dossier partagé, l'état est mis en commun entre les PC : dernière réponse de GGG vue par n'importe
    lequel, pause imposée, et requêtes envoyées depuis par les autres."""
    # règles de GGG connues (annoncées dans les réponses) : appliquées dès le démarrage, avant la 1re réponse
    REGLES_CONNUES = {"recherche": [(0, 10, 5), (0, 60, 15), (0, 300, 30), (0, 21600, 600)],
                      "fetch": [(0, 4, 12), (0, 12, 16), (0, 300, 50), (0, 21600, 1000)]}

    def __init__(self, ecart=0.0, nom=""):
        self.ecart, self.dernier, self.lu, self.bloque = ecart, 0.0, 0.0, 0.0
        self.regles = list(self.REGLES_CONNUES.get(nom, []))
        self.nom, self.envois = nom, []
        self._lu_partage = (0.0, {})
        self.f_bloque, self.noter_journal = None, lambda m: None

    def garder_pause(self, dossier, journal=None):
        """La pénalité de GGG est gardée sur le disque : un redémarrage n'y renvoie pas de requête."""
        self.f_bloque = os.path.join(dossier, "pause_%s.json" % self.nom)
        if journal:
            self.noter_journal = journal
        self.bloque = max(self.bloque, lire_json(self.f_bloque).get("bloque", 0.0))

    def _partage(self, frais=False):
        """État commun (relu au plus 1 fois par seconde, sauf frais=True)."""
        if not PARTAGE[0]:
            return {}
        t, d = self._lu_partage
        if frais or time.time() - t > 1:
            d = lire_json(os.path.join(PARTAGE[0], "limiteur.json")).get(self.nom, {})
            self._lu_partage = (time.time(), d)
        return d

    def _vue(self, frais=False):
        """(dernier, regles, lu, bloque, envois) : le local fusionné avec l'état commun."""
        p = self._partage(frais)
        dernier = max(self.dernier, p.get("dernier", 0.0))
        bloque = max(self.bloque, p.get("bloque", 0.0))
        if p.get("lu", 0.0) > self.lu:
            regles, lu = [tuple(r) for r in p.get("regles", [])], p["lu"]
        else:
            regles, lu = self.regles, self.lu
        envois = sorted(set(self.envois) | set(p.get("envois", [])))
        return dernier, regles, lu, bloque, envois

    def attente(self, ecart=None, frais=False, part=MARGE):
        """Secondes à attendre avant la prochaine requête (0 = on peut y aller).
        ecart : écart minimum voulu depuis la dernière requête. part : part des limites de GGG autorisée
        (fond 30 %, Alt+E 60 %) : le fond ne peut jamais bloquer un Alt+E."""
        now = time.time()
        dernier, regles, lu, bloque, envois = self._vue(frais)
        a = max(0.0, bloque - now, dernier + (self.ecart if ecart is None else ecart) - now)
        for n, fenetre, mx in regles:
            depuis = sum(1 for t in envois if t > lu and t > now - fenetre)   # envoyées depuis la dernière réponse
            compte = n + depuis
            seuil = max(1, int(mx * part))
            if compte + 1 > seuil:
                # au plus juste : on sait quand NOS requêtes sortent de la fenêtre ; il en faut (compte+1-seuil)
                a_liberer = compte + 1 - seuil
                miennes = sorted(t for t in envois if t > now - fenetre)
                if len(miennes) >= a_liberer:
                    a = max(a, miennes[a_liberer - 1] + fenetre - now)
                else:                                      # le reste vient d'ailleurs (navigateur) : fenêtre entière
                    a = max(a, lu + fenetre - now)
        return a

    def bloque_total(self):
        return max(self.bloque, self._partage().get("bloque", 0.0))

    def reserver(self, ecart=None, part=MARGE):
        """Avec un dossier partagé : prend son tour sous verrou (deux PC ne partent jamais en même temps).
        -> 0 si c'est bon, sinon le temps à attendre."""
        if not PARTAGE[0]:
            return 0.0
        with verrou_fichier("limiteur"):
            a = self.attente(ecart, frais=True, part=part)
            if a > 0:
                return a
            now = time.time()
            self.dernier = now
            self._ecrire(lambda e: (e.__setitem__("dernier", max(e.get("dernier", 0.0), now)),
                                    e.__setitem__("envois", [t for t in e.get("envois", []) if t > now - 300] + [now])))
        return 0.0

    def _ecrire(self, modif):
        try:
            f = os.path.join(PARTAGE[0], "limiteur.json")
            tout = lire_json(f)
            e = tout.setdefault(self.nom, {})
            modif(e)
            ecrire_json(f, tout)
            self._lu_partage = (time.time(), e)
        except OSError:
            pass

    def noter(self, entetes, code):
        now = time.time()
        self.dernier = self.lu = now
        self.envois = [t for t in self.envois if t > now - 21600] + [now - 0.001]
        try:
            regles = [tuple(map(int, r.split(":"))) for r in entetes.get("X-Rate-Limit-Ip", "").split(",") if r]
            etats = [tuple(map(int, r.split(":"))) for r in entetes.get("X-Rate-Limit-Ip-State", "").split(",") if r]
            self.regles = [(e[0], r[1], r[0]) for r, e in zip(regles, etats)]
            for r, e in zip(regles, etats):
                if e[2] > 0:                                # GGG nous a mis en pause
                    self.bloque = max(self.bloque, now + e[2])
        except ValueError:
            pass
        if code == 429:
            self.bloque = max(self.bloque, now + max(60, int(entetes.get("Retry-After", "60") or 60)))
        if self.bloque > now + 1:                          # pénalité : notée et gardée (journal + disque)
            self.noter_journal("site d'échange (%s) : pénalité %d s, code %s, règles %s, état %s, envois 10 s/60 s/300 s : %d/%d/%d" % (
                self.nom, self.bloque - now, code, entetes.get("X-Rate-Limit-Ip"), entetes.get("X-Rate-Limit-Ip-State"),
                sum(1 for t in self.envois if t > now - 10), sum(1 for t in self.envois if t > now - 60),
                sum(1 for t in self.envois if t > now - 300)))
            if self.f_bloque:
                try: ecrire_json(self.f_bloque, {"bloque": self.bloque})
                except OSError: pass
        if PARTAGE[0]:                                     # on partage ce que GGG vient de dire
            def maj(e):
                if now >= e.get("lu", 0.0):
                    e["lu"], e["regles"] = now, [list(r) for r in self.regles]
                e["bloque"] = max(e.get("bloque", 0.0), self.bloque)
                e["dernier"] = max(e.get("dernier", 0.0), now)
            with verrou_fichier("limiteur"):
                self._ecrire(maj)

# UN SEUL limiteur par politique pour tout l'outil : les limites de GGG valent pour toute l'adresse IP
RECHERCHE, FETCH = Limiteur(ECART_RECHERCHE, "recherche"), Limiteur(1.0, "fetch")
VERROU_RESEAU = threading.Lock()      # une seule requête au site d'échange à la fois, tous modules confondus

class Bloque(Exception):
    """Le site d'échange nous fait patienter : aucune requête n'est envoyée (elle rallongerait la pénalité)."""
    def __init__(self, reste):
        super().__init__("bloqué %d s" % reste); self.reste = reste

def bloque_pour():
    """Secondes de blocage imposé par GGG qu'il reste (0 si aucun)."""
    return max(0.0, max(RECHERCHE.bloque_total(), FETCH.bloque_total()) - time.time())

def requete(lim, url, corps=None, ecart=None, stop=None, attendre_blocage=True, part=MARGE):
    """Attend son tour (limiteur), puis fait la requête. Lève une exception en cas d'erreur / refus.
    attendre_blocage=False : pendant un blocage de GGG, on abandonne tout de suite (Bloque) au lieu d'attendre."""
    if not attendre_blocage and bloque_pour() > 0:
        raise Bloque(bloque_pour())
    with VERROU_RESEAU:
        if not attendre_blocage and bloque_pour() > 0:
            raise Bloque(bloque_pour())
        while True:
            w = lim.attente(ecart, part=part)
            if w <= 0:
                w = lim.reserver(ecart, part=part)          # dossier partagé : on prend son tour entre PC
                if w <= 0:
                    break
            if stop is not None and stop():
                raise InterruptedError
            if not attendre_blocage and bloque_pour() > 0:
                raise Bloque(bloque_pour())
            time.sleep(min(.5, w))
        req = urllib.request.Request(url, data=json.dumps(corps).encode() if corps else None,
                                     headers=dict(UA, **({"Content-Type": "application/json"} if corps else {})))
        try:
            r = urllib.request.urlopen(req, timeout=20)
            lim.noter(r.headers, r.status)
            return json.load(r)
        except urllib.error.HTTPError as e:
            lim.noter(e.headers, e.code)
            raise

URL_PRIX_GITHUB = "https://raw.githubusercontent.com/azertyskull/LootOverlay/main/donnees/prix_ninja.json"
_PRIX_GH = {"lu": 0.0, "d": None}

def prix_github(ligue, age_max=7200):
    """Prix poe.ninja republiés toutes les heures sur le GitHub de LootOverlay (une seule source pour tous les PC).
    Relu au plus toutes les 20 min ; None s'il est absent, d'une autre ligue ou vieux de plus de 2 h."""
    if time.time() - _PRIX_GH["lu"] > 1200:
        _PRIX_GH["lu"] = time.time()
        try:
            _PRIX_GH["d"] = json.load(urllib.request.urlopen(urllib.request.Request(URL_PRIX_GITHUB, headers=UA), timeout=15))
        except Exception:
            pass
    d = _PRIX_GH["d"]
    if not d or d.get("ligue") != ligue or time.time() - d.get("t", 0) > age_max:
        return None
    return d

_VERS_LANGUE = {}

def uniques_vers_langue(dossier):
    """(nom, base) anglais en minuscules -> (nom, base) dans la langue du jeu, d'après les deux listes officielles du
    site d'échange (alignées par catégorie, comme pour les info-bulles en anglais chez un joueur en français)."""
    if _VERS_LANGUE or LANGUE == "en":
        return _VERS_LANGUE
    import difflib
    try:
        loc = donnees_du_jour(dossier, "trade_items.json", "data/items")
        en = lire_json(os.path.join(PARTAGE[0] or dossier, "trade_items_en.json")).get("result", [])
    except Exception:
        return _VERS_LANGUE
    rv = re.compile(r"Runemastered|Runeforged|Runeborn|runoma|runeforg", re.I)
    def uniques(r, cid):
        c = next((c for c in r if c.get("id") == cid), None)
        return [e for e in (c["entries"] if c else []) if e.get("flags", {}).get("unique") and e.get("name")]
    def forme(L):
        return [(bool(rv.search(e["type"])), i > 0 and e["name"] == L[i - 1]["name"]) for i, e in enumerate(L)]
    for c in en:
        E, F = uniques(en, c.get("id")), uniques(loc, c.get("id"))
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, forme(E), forme(F), autojunk=False).get_opcodes():
            if op == "equal":
                for e, l in zip(E[i1:i2], F[j1:j2]):
                    _VERS_LANGUE[(e["name"].lower(), e["type"].lower())] = (l["name"], l["type"])
    return _VERS_LANGUE

def delai_estime(devant=0, part=PART_FOND):
    """Secondes estimées avant qu'une recherche en fond ait son prix : le tour du limiteur (règles de GGG lues
    dans ses réponses, pénalité Retry-After comprise) + les recherches devant elle dans la file + ~2 s (recherche et
    annonces). Sert au compte à rebours affiché au survol."""
    a = max(RECHERCHE.attente(2.0, part=part), FETCH.attente(part=part), bloque_pour())
    pas = max([fenetre / max(1, int(mx * part)) for _, fenetre, mx in RECHERCHE.regles if fenetre <= 300] or [10.0])
    return a + devant * pas + 2.0

def lire_json(f):
    try:
        return json.load(open(f, encoding="utf-8"))
    except Exception:
        return {}

def donnees_du_jour(dossier, nom, chemin):
    """data/items, data/stats, data/filters du site d'échange : 1 requête par jour au plus, sinon le fichier d'hier."""
    f = fichier(dossier, nom)
    d = lire_json(f)
    if d.get("date") != aujourdhui() and bloque_pour() <= 0:      # pendant un blocage : la liste d'hier suffit
        try:
            r = json.load(urllib.request.urlopen(urllib.request.Request(SITE + chemin, headers=UA), timeout=20))
            d = {"date": aujourdhui(), "result": r["result"]}
            ecrire_json(f, d)
        except Exception:
            pass
    return d.get("result", [])

class PrixUniques:
    def __init__(self, dossier, ligue, valeur_monnaie):
        """valeur_monnaie(id) -> valeur en divines d'une monnaie du site d'échange ("exalted", "chaos"...) ou None."""
        self.f_prix = fichier(dossier, "prix_uniques.json")
        self.f_liste = fichier(dossier, "uniques_liste.json")
        # uniques vendables / invendables (moins de 1 chaos), retenus 7 jours : un invendable n'est plus recherché
        self.f_statut = fichier(dossier, "uniques_vendables.json")
        self.statut = lire_json(self.f_statut)
        self.ligue, self.valeur_monnaie = ligue, valeur_monnaie
        self.recherche, self.fetch = RECHERCHE, FETCH
        self.file, self.en_cours = queue.Queue(), set()
        self.verrou = threading.Lock()
        self.cache = lire_json(self.f_prix)
        if self.cache.get("date") != aujourdhui() or self.cache.get("v") != 3:
            self.cache = {"date": aujourdhui(), "prix": {}, "v": 3}     # v3 : naturels, fourchette jusqu'à la médiane
        # « aucune annonce » : revérifié à chaque lancement (une recherche ratée ne bloque pas toute la journée)
        self.cache["prix"] = {k: v for k, v in self.cache["prix"].items() if v is not None}
        self.recherche.bloque = max(self.recherche.bloque, self.cache.get("bloque", 0.0))
        self.par_nom, self.par_texte, self.par_base = {}, {}, {}
        self.vers_en = {}                                  # (nom, base) du jeu -> (nom, base) anglais (poe.ninja)
        self.ninja, self.f_ninja = {}, os.path.join(dossier, "ninja_uniques.json")
        self._charger_liste()
        self._charger_ninja()

    def _sauver(self):
        """Enregistre, en fusionnant avec ce que les autres PC ont trouvé (dossier partagé)."""
        with verrou_fichier("prix_uniques"), self.verrou:
            d = lire_json(self.f_prix)
            if d.get("date") == self.cache["date"] and d.get("v") == self.cache.get("v"):
                for k, v in d.get("prix", {}).items():
                    if v is not None or k not in self.cache["prix"]:
                        self.cache["prix"].setdefault(k, v)
                for k, v in d.get("plage", {}).items():
                    self.cache.setdefault("plage", {}).setdefault(k, v)
            self.cache["bloque"] = max(self.recherche.bloque, d.get("bloque", 0.0) if d.get("date") == self.cache["date"] else 0)
            try: ecrire_json(self.f_prix, self.cache)
            except OSError: pass

    def _nouveau_jour(self):
        """Après minuit, les prix d'hier ne servent plus : le cache repart à zéro, même sans redémarrer l'outil."""
        if self.cache.get("date") != aujourdhui():
            with self.verrou:
                self.cache = {"date": aujourdhui(), "prix": {}, "v": 3}
            self.en_cours.clear()

    def _relire(self):
        """Prix trouvés entre-temps par les autres PC (au plus toutes les 3 s)."""
        self._nouveau_jour()
        if not PARTAGE[0] or time.time() - getattr(self, "_relu", 0) < 3:
            return
        self._relu = time.time()
        d = lire_json(self.f_prix)
        if d.get("date") == self.cache["date"]:
            with self.verrou:
                for k, v in d.get("prix", {}).items():
                    if v is not None:
                        self.cache["prix"].setdefault(k, v)

    # ---- liste des uniques (nom + base), 1 requête par jour au plus ----
    def _charger_liste(self):
        items = donnees_du_jour(os.path.dirname(self.f_liste), "trade_items.json", "data/items")
        d = {"uniques": [(e["name"], e["type"]) for c in items for e in c["entries"]
                         if e.get("flags", {}).get("unique") and e.get("name")]}
        self.variantes = {}                                # un même nom existe parfois en plusieurs bases
        for nom, base in d.get("uniques", []):
            self.variantes.setdefault(nom.lower(), []).append((nom, base))
            self.par_texte[("%s %s" % (nom, base)).lower()] = (nom, base)
            self.par_base.setdefault(base.lower(), []).append((nom, base))
        for k, vs in self.variantes.items():
            # par défaut la version NORMALE (pas « Runemastered / Runeforged… », variantes rares et bien plus chères)
            vs.sort(key=lambda nb: (bool(RE_VARIANTE.search(nb[1])), len(nb[1])))
            self.par_nom[k] = vs[0]
        if LANGUE != "en":
            self._ajouter_noms_anglais(items)
        self.cles_noms = list(self.par_texte) + list(self.par_nom)     # listes fixes : l'index OCR reste en mémoire
        self.cles_bases = list(self.par_base)

    def _ajouter_noms_anglais(self, items_loc):
        """Jeu en français : l'info-bulle montre parfois le nom de l'unique EN ANGLAIS (« THE WANDERER / LEATHER VEST »)
        alors que la copie Ctrl+C donne « Le Vagabond / Tunique en cuir ». On reconnaît donc aussi les noms anglais,
        traduits vers le nom français pour la recherche. Correspondance : les deux listes du site d'échange (anglaise
        et française) sont dans le même ordre par catégorie, à quelques variantes près ; on les aligne sur leur forme
        (variante runeforgée / runomaîtrisée ? même unique que la ligne d'avant ?), pas sur les noms."""
        import difflib
        dossier = PARTAGE[0] or os.path.dirname(self.f_liste)
        f = os.path.join(dossier, "trade_items_en.json")
        d = lire_json(f)
        if d.get("date") != aujourdhui() and bloque_pour() <= 0:
            try:
                r = json.load(urllib.request.urlopen(urllib.request.Request(
                    "https://www.pathofexile.com/api/trade2/data/items", headers=UA), timeout=20))
                d = {"date": aujourdhui(), "result": r["result"]}
                ecrire_json(f, d)
            except Exception:
                pass
        items_en = d.get("result", [])
        rv = re.compile(r"Runemastered|Runeforged|Runeborn|runoma|runeforg", re.I)
        def uniques(r, cid):
            c = next((c for c in r if c.get("id") == cid), None)
            return [e for e in (c["entries"] if c else []) if e.get("flags", {}).get("unique") and e.get("name")]
        def forme(L):
            return [(bool(rv.search(e["type"])), i > 0 and e["name"] == L[i - 1]["name"]) for i, e in enumerate(L)]
        for c in items_en:
            E, F = uniques(items_en, c.get("id")), uniques(items_loc, c.get("id"))
            sm = difflib.SequenceMatcher(None, forme(E), forme(F), autojunk=False)
            for op, i1, i2, j1, j2 in sm.get_opcodes():
                if op != "equal":
                    continue
                for e, l in zip(E[i1:i2], F[j1:j2]):
                    nb = (l["name"], l["type"])
                    self.vers_en[nb] = (e["name"], e["type"])
                    self.par_texte.setdefault(("%s %s" % (e["name"], e["type"])).lower(), nb)
                    if l["name"].lower() in self.par_nom:
                        self.par_nom.setdefault(e["name"].lower(), self.par_nom[l["name"].lower()])
                        self.variantes.setdefault(e["name"].lower(), self.variantes.get(l["name"].lower(), []))
                    bases = self.par_base.setdefault(e["type"].lower(), [])
                    if nb not in bases:
                        bases.append(nb)

    # ---- prix des uniques publiés par poe.ninja : toute la liste en une requête par type, toutes les heures ----
    TYPES_NINJA = ("UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueJewels", "UniqueFlasks",
                   "UniqueCharms", "UniqueTablets")

    def _charger_ninja(self, forcer=False):
        """(nom, base) anglais en minuscules -> (prix en div, nombre d'annonces). Aucune requête au site d'échange."""
        d = lire_json(self.f_ninja)
        if d.get("ligue") == self.ligue and (time.time() - d.get("t", 0) < 3600) and not forcer:
            self.ninja = {tuple(k.split("|")): tuple(v) for k, v in d.get("p", {}).items()}
            return
        gh = prix_github(self.ligue)                       # d'abord la copie publiée sur GitHub
        if gh and gh.get("uniques"):
            self.ninja = {tuple(k.split("|")): tuple(v) for k, v in gh["uniques"].items()}
            try: ecrire_json(self.f_ninja, {"ligue": self.ligue, "t": gh["t"], "p": gh["uniques"]})
            except OSError: pass
            return
        p = {}
        for t in self.TYPES_NINJA:
            try:
                url = ("https://poe.ninja/poe2/api/economy/stash/current/item/overview?league=%s&type=%s"
                       % (urllib.parse.quote(self.ligue), t))
                r = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20))
            except Exception:
                continue
            for l in r.get("lines", []):
                if l.get("corrupted") or not l.get("name") or not l.get("baseType"):
                    continue
                k = "%s|%s" % (l["name"].lower(), l["baseType"].lower())
                if k not in p or l.get("listingCount", 0) > p[k][1]:
                    p[k] = (float(l.get("primaryValue") or 0), int(l.get("listingCount") or 0))
        if p:
            try: ecrire_json(self.f_ninja, {"ligue": self.ligue, "t": time.time(), "p": p})
            except OSError: pass
            self.ninja = {tuple(k.split("|")): tuple(v) for k, v in p.items()}
        elif d.get("p"):                                   # poe.ninja injoignable : on garde l'ancienne liste
            self.ninja = {tuple(k.split("|")): tuple(v) for k, v in d["p"].items()}

    def prix_ninja(self, nom, base, min_annonces=3):
        """Prix poe.ninja (en div) de cet unique, ou None (inconnu, ou trop peu d'annonces pour s'y fier)."""
        if time.time() - getattr(self, "_ninja_t", 0) > 3600:
            self._ninja_t = time.time()
            threading.Thread(target=self._charger_ninja, daemon=True).start()
        n, b = self.vers_en.get((nom, base), (nom, base))
        v = self.ninja.get((n.lower(), b.lower()))
        return v[0] if v and v[1] >= min_annonces and v[0] > 0 else None

    def variante(self, nom, lignes):
        """Le bon (nom, base) d'après l'info-bulle : la base qui y est écrite (« Gothic Quarterstaff ») ;
        sinon la version normale. Évite de prendre la variante Runemastered (10x plus chère) pour l'objet normal."""
        vs = self.variantes.get(nom.lower(), [])
        if len(vs) <= 1:
            return vs[0] if vs else None
        norm = lambda t: re.sub(r"[^a-z]", "", (t or "").lower())
        lus = {norm(l) for l in lignes}
        for n, b in sorted(vs, key=lambda nb: -len(nb[1])):          # la base la plus longue d'abord
            if norm(b) in lus:
                return (n, b)
        return vs[0]

    def candidats(self, cle):
        """Clé reconnue à l'écran -> [(nom, base)] possibles."""
        if cle in self.par_texte: return [self.par_texte[cle]]
        if cle in self.par_nom: return [self.par_nom[cle]]
        return self.par_base.get(cle, [])

    # ---- prix ----
    JOURS_STATUT = 7

    def plage(self, nom, base):
        """(plus bas, plus haut) des exemplaires naturels lus pour cet unique, ou None."""
        with self.verrou:
            p = self.cache.get("plage", {}).get("%s|%s" % (nom, base))
        return tuple(p) if p else None

    def invendable(self, nom, base):
        """Unique classé invendable (moins de 1 chaos) depuis moins de 7 jours ?"""
        e = self.statut.get("%s|%s" % (nom, base))
        if not e or e.get("vendable") or nom in TOUJOURS_CORROMPUS:
            return False
        try:
            return (time.time() - time.mktime(time.strptime(e["date"], "%Y-%m-%d"))) < self.JOURS_STATUT * 86400
        except Exception:
            return False

    def _classer(self, nom, base, v):
        """Retient si l'unique se vend (au moins 1 chaos) ou pas, pour les 7 prochains jours."""
        chaos = self.valeur_monnaie("chaos") or (1 / 30)
        self.statut["%s|%s" % (nom, base)] = {"vendable": bool(v is not None and v >= chaos), "date": aujourdhui()}
        try:
            with verrou_fichier("uniques_vendables"):
                d = lire_json(self.f_statut); d.update(self.statut); self.statut = d
                ecrire_json(self.f_statut, d)
        except OSError:
            pass

    def estimation(self, candidats, plancher=0.0):
        """[(nom, base)] -> (min, max) en divines, 'attente' si une recherche est en file, None si pas de prix.
        plancher : on ne garde que les uniques qui valent au moins ça (en div), ex. 1 ex pour les bases à chance."""
        vals, attente = [], False
        if len(candidats) > MAX_CANDIDATS:
            return "inconnu"          # trop d'uniques possibles sur cette base : « ? » plutôt que rien
        self._relire()
        for nom, base in candidats:
            k = cle_prix(nom, base)
            if self.invendable(nom, base) and k not in self.cache["prix"]:
                vals.append(0.0)                           # connu invendable : pas de recherche, compté à 0
                continue
            pn = self.prix_ninja(nom, base)
            if pn is not None:                             # poe.ninja : aucune recherche au site d'échange
                vals.append(pn)
                continue
            with self.verrou:
                connu = k in self.cache["prix"]
                v = self.cache["prix"].get(k)
            if connu:
                if v is not None: vals.append(v)
            else:
                attente = True
                if k not in self.en_cours:
                    self.en_cours.add(k); self.file.put((nom, base))
        if attente:
            return "attente"          # une fourchette partielle serait trompeuse : on attend tous les candidats
        if not vals and plancher <= 0:
            return "inconnu"          # aucune annonce pour aucun des uniques possibles
        vals = [v for v in vals if v >= plancher]
        return (min(vals), max(vals)) if vals else None

    def prix_blanc(self, base):
        """Base pour Orb of Chance : prix de la base BLANCHE la moins chère en achat immédiat (en div),
        'attente' si la recherche est en file, None si aucune annonce. 1 recherche par base et par jour."""
        k = "blanc|%s" % base
        self._relire()
        with self.verrou:
            connu, v = k in self.cache["prix"], self.cache["prix"].get(k)
        if connu:
            return v
        if k not in self.en_cours:
            self.en_cours.add(k); self.file.put(("__blanc__", base))
        return "attente"

    def boucle(self, stop, actif):
        """Thread : traite la file une recherche à la fois, seulement tant que l'option est active."""
        while not stop.is_set():
            try:
                nom, base = self.file.get(timeout=.5)
            except queue.Empty:
                continue
            k = ("blanc|%s" % base) if nom == "__blanc__" else cle_prix(nom, base)
            self._relu = 0; self._relire()                 # un autre PC l'a peut-être déjà cherché
            with self.verrou:
                deja = self.cache["prix"].get(k) is not None
            if deja:
                self.en_cours.discard(k)
                continue
            if stop.is_set() or not actif():
                self.en_cours.discard(k)              # redemandé plus tard si l'objet est revu
                continue
            try:
                if nom == "__blanc__":
                    v = self._chercher_blanc(base, lambda: stop.is_set() or not actif())
                else:
                    self._plage_trouvee = None
                    v = self._chercher(nom, base, lambda: stop.is_set() or not actif())
                    self._classer(nom, base, v)
                    if self._plage_trouvee:
                        with self.verrou:
                            self.cache.setdefault("plage", {})[k] = list(self._plage_trouvee)
            except Exception:
                self.en_cours.discard(k); self._sauver()
                continue                               # erreur réseau / refus : pas de prix en cache, retenté plus tard
            with self.verrou:
                self.cache["prix"][k] = v
            self.en_cours.discard(k)
            self._sauver()

    def _chercher_blanc(self, base, arret):
        """La base blanche la moins chère, achat immédiat uniquement (comme Alt+E en mode Chance)."""
        q = {"query": {"status": {"option": "securable"}, "type": base,
                       "filters": {"type_filters": {"filters": {"rarity": {"option": "normal"}}}}},
             "sort": {"price": "asc"}}
        s = requete(RECHERCHE, SITE + "search/poe2/" + urllib.parse.quote(self.ligue), q, stop=arret, part=PART_FOND, ecart=2.0)
        ids = s.get("result", [])[:5]
        if not ids:
            return None
        f = requete(FETCH, SITE + "fetch/%s?query=%s" % (",".join(ids), s["id"]), part=PART_FOND)
        vals = []
        for r in f.get("result", []):
            p = (r or {}).get("listing", {}).get("price") or {}
            d = self.valeur_monnaie(p.get("currency"))
            if d and p.get("amount"):
                vals.append(p["amount"] * d)
        return min(vals) if vals else None

    def _chercher(self, nom, base, arret):
        """Médiane des 10 annonces les moins chères (en ligne, non corrompues), en divines. None si aucune."""
        # toutes les annonces : sur PoE2 beaucoup se vendent en achat direct même vendeur hors ligne
        # (en ligne seulement : Headhunter = 0 annonce au lieu de 109)
        filtres = {} if nom in TOUJOURS_CORROMPUS else json.loads(json.dumps(FILTRES_NATUREL))
        q = {"query": {"status": {"option": "any"}, "name": nom, "type": base, "filters": filtres},
             "sort": {"price": "asc"}}
        s = requete(RECHERCHE, SITE + "search/poe2/" + urllib.parse.quote(self.ligue), q, stop=arret, part=PART_FOND, ecart=2.0)
        if not s.get("result") and nom not in TOUJOURS_CORROMPUS:   # aucun exemplaire naturel : non corrompus
            q["query"]["filters"] = json.loads(json.dumps(FILTRES_NON_CORROMPU))
            s = requete(RECHERCHE, SITE + "search/poe2/" + urllib.parse.quote(self.ligue), q, stop=arret, part=PART_FOND, ecart=2.0)
        ids = s.get("result", [])[:10]
        if not ids:
            return None
        f = requete(FETCH, SITE + "fetch/%s?query=%s" % (",".join(ids), s["id"]), part=PART_FOND)
        vals = []
        for r in f.get("result", []):
            p = (r or {}).get("listing", {}).get("price") or {}
            d = self.valeur_monnaie(p.get("currency"))
            if d and p.get("amount"):
                vals.append(p["amount"] * d)
        if vals:
            # du moins cher au prix MÉDIAN (le plus cher est souvent un vendeur trop gourmand, pas un vrai prix)
            self._plage_trouvee = (min(vals), statistics.median(vals))
        return statistics.median(vals) if vals else None
