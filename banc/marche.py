# Estimation d'Alt+E : une recherche LARGE au départ, toutes les annonces gardées en entier, puis tout se fait en
# local (cocher une stat filtre les annonces déjà reçues : aucune nouvelle requête).
#   1. nettoyage : annonces récentes, une par vendeur, aberrants écartés (Tukey sur log du prix)
#   2. quantiles : prix de vente ≈ P20 des annonces propres ; fourchette P10–P40 ; n
#   3. confiance : intervalle de P20 par statistiques d'ordre (loi binomiale B(n ; 0,2))
#   4. trop peu d'annonces (n < 8) : régression quantile (P20) log(prix) = base + Σ poids × stat, « ~estimé »
# Les poids viennent d'une table par classe d'objet (a priori raisonnable), apprise à chaque recherche.
import json, math, os, re, time

N_MIN = 8                 # en dessous : pas assez d'annonces pour des quantiles honnêtes -> régression
JOURS = 3                 # annonces de moins de 3 jours (élargi à 7 si trop peu)
TAU = 0.2                 # prix de vente ≈ 20e centile : ce qui part, pas ce qui reste en vitrine

# ---------- nettoyage ----------
def age_jours(iso):
    try:
        t = time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        return (time.time() - t) / 86400
    except Exception:
        return 0.0

def nettoyer(points):
    """points : [{'prix': div, 'vendeur': str, 'age': jours, 'immediat': bool, ...}] -> (gardés, note).
    Récents (≤ 3 j, sinon 7), achat immédiat de préférence, la moins chère par vendeur, Tukey sur log(prix)."""
    note = []
    p = [x for x in points if x.get("prix") and x["prix"] > 0]
    for j in (JOURS, 7, 10 ** 6):
        r = [x for x in p if x.get("age", 0) <= j]
        if len(r) >= N_MIN or j == 10 ** 6:
            if j != JOURS:
                note.append("annonces jusqu'à %s" % ("%d j" % j if j < 10 ** 6 else "plus anciennes"))
            p = r
            break
    imm = [x for x in p if x.get("immediat")]
    if len(imm) >= N_MIN:
        p = imm
    par_vendeur = {}
    for x in sorted(p, key=lambda x: x["prix"]):
        par_vendeur.setdefault(x.get("vendeur") or id(x), x)       # un vendeur = une annonce (la moins chère)
    p = list(par_vendeur.values())
    if len(p) >= 4:
        lg = sorted(math.log(x["prix"]) for x in p)
        q1, q3 = quantile(lg, .25), quantile(lg, .75)
        iqr = q3 - q1
        bas, haut = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        avant = len(p)
        p = [x for x in p if bas <= math.log(x["prix"]) <= haut]
        if len(p) < avant:
            note.append("%d prix aberrant%s écarté%s" % ((avant - len(p),) + (("s", "s") if avant - len(p) > 1 else ("", ""))))
    return sorted(p, key=lambda x: x["prix"]), note

def quantile(valeurs_triees, q):
    """Quantile par interpolation linéaire (valeurs déjà triées)."""
    v = valeurs_triees
    if not v:
        return None
    k = (len(v) - 1) * q
    i = int(math.floor(k))
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * (k - i)

def intervalle_quantile(n, q=TAU, conf=.9):
    """Rangs (0-based) [l, u] des statistiques d'ordre qui encadrent le quantile q avec ≥ 90 % de confiance :
    P(X(l+1) ≤ Q ≤ X(u+1)) = F(u) − F(l), F = loi binomiale B(n ; q). Le plus étroit. None si n est trop petit."""
    if n < 3:
        return None
    F, c = [], 0.0
    for i in range(n + 1):
        c += math.comb(n, i) * q ** i * (1 - q) ** (n - i)
        F.append(c)
    meilleur = None
    for l in range(0, n):
        for u in range(l + 1, n):
            if F[u] - F[l] >= conf:
                if meilleur is None or u - l < meilleur[1] - meilleur[0]:
                    meilleur = (l, u)
                break
    return meilleur

def resume(prix_tries):
    """-> {'n', 'p10', 'p20', 'p40', 'ic': (bas, haut) ou None} sur des prix triés (en div)."""
    n = len(prix_tries)
    r = {"n": n, "p10": quantile(prix_tries, .1), "p20": quantile(prix_tries, TAU), "p40": quantile(prix_tries, .4), "ic": None}
    rangs = intervalle_quantile(n)
    if rangs:
        r["ic"] = (prix_tries[rangs[0]], prix_tries[rangs[1]])
    return r

# ---------- filtre local ----------
def filtrer(points, criteres, base=None, ilvl=None, corrompu=None):
    """criteres : [(id de stat, minimum)] cochés -> annonces qui les ont toutes (valeur ≥ minimum).
    corrompu : True / False -> seulement les annonces dans le même état (None : peu importe)."""
    out = []
    for x in points:
        if base and x.get("base") != base:
            continue
        if corrompu is not None and bool(x.get("corrompu")) != corrompu:
            continue
        if ilvl and (x.get("ilvl") or 0) < ilvl:
            continue
        f = x.get("stats", {})
        if all(sid in f and (mn is None or f[sid] is None or f[sid] >= mn) for sid, mn in criteres):
            out.append(x)
    return out

# ---------- régression quantile hédonique ----------
def ajuster(points, mes_stats, a_priori, tau=TAU, lam=4.0, iters=600):
    """log(prix) = b + Σ w_s · x_s, x_s = valeur de l'annonce / TA valeur (1 = autant que toi ; 0 = absente).
    Ajustée au 20e centile (perte « pinball »), tirée vers l'a priori (lam) : peu d'annonces -> poids prudents.
    -> (b, {stat: w}) ; prédiction pour ton objet = b + Σ w_s (toutes tes stats à 1)."""
    ids = [s for s in mes_stats if mes_stats[s]]
    if not points or not ids:
        return None
    X = [[min(3.0, (x["stats"].get(s) or 0) / mes_stats[s]) if x["stats"].get(s) is not None else 0.0 for s in ids]
         for x in points]
    y = [math.log(x["prix"]) for x in points]
    w0 = [a_priori.get(s, .1) for s in ids]
    w = list(w0)
    b = quantile(sorted(y), tau)
    n = len(points)
    pas = .05
    for it in range(iters):
        gb, gw = 0.0, [0.0] * len(ids)
        for xi, yi in zip(X, y):
            r = yi - (b + sum(wj * xj for wj, xj in zip(w, xi)))
            g = -tau if r > 0 else (1 - tau)              # dérivée de la perte pinball
            gb += g
            for j, xj in enumerate(xi):
                gw[j] += g * xj
        b -= pas * gb / n
        for j in range(len(ids)):
            w[j] -= pas * (gw[j] / n + lam / n * (w[j] - w0[j]))
            w[j] = max(-.5, min(3.0, w[j]))
        if it == iters // 2:
            pas *= .4
    return b, dict(zip(ids, w))

def predire(modele):
    b, w = modele
    return math.exp(b + sum(w.values()))

# ---------- table de poids par classe d'objet (fichier de données, apprise au fil des recherches) ----------
URL_POIDS = "https://raw.githubusercontent.com/azertyskull/LootOverlay/main/donnees/poids_stats.json"

def telecharger_poids(dossier):
    """La table publiée sur GitHub (mise à jour sans nouvel exe), relue au plus toutes les 6 h."""
    import urllib.request
    f = os.path.join(dossier, "poids_stats.json")
    try:
        if os.path.exists(f) and time.time() - os.path.getmtime(f) < 6 * 3600:
            return
        d = json.load(urllib.request.urlopen(urllib.request.Request(URL_POIDS, headers={"User-Agent": "loot-overlay/1.0"}),
                                             timeout=15))
        if isinstance(d.get("stats"), dict):
            json.dump(d, open(f, "w", encoding="utf-8"), separators=(",", ":"))
    except Exception:
        pass
class Poids:
    """poids_stats.json (publié avec l'outil, mis à jour sur GitHub) : a priori par stat, et par catégorie.
    poids_appris.json (ce PC) : moyenne glissante des poids appris par la régression, par catégorie."""
    def __init__(self, dossier, dossiers_lecture):
        self.f_appris = os.path.join(dossier, "poids_appris.json")
        self.table = {}
        for d in dossiers_lecture:
            try:
                self.table = json.load(open(os.path.join(d, "poids_stats.json"), encoding="utf-8")); break
            except Exception:
                continue
        try:
            self.appris = json.load(open(self.f_appris, encoding="utf-8"))
        except Exception:
            self.appris = {}

    def a_priori(self, categorie, sid, defaut):
        a = self.appris.get(categorie or "", {}).get(sid)
        if a:
            return a[0]
        c = self.table.get("categories", {}).get(categorie or "", {}).get(sid)
        if c is not None:
            return c
        return self.table.get("stats", {}).get(sid, defaut)

    def apprendre(self, categorie, poids, n):
        """Moyenne glissante pondérée par le nombre d'annonces (une recherche à 40 annonces compte plus qu'à 10)."""
        d = self.appris.setdefault(categorie or "", {})
        for sid, w in poids.items():
            v, m = d.get(sid, [w, 0])
            m2 = min(200, m + n)
            d[sid] = [(v * m + w * n) / (m + n) if m + n else w, m2]
        try:
            json.dump(self.appris, open(self.f_appris, "w", encoding="utf-8"))
        except OSError:
            pass
