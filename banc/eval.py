# Banc d'essai d'Alt+E sur GitHub Actions, HORS LIGNE (aucune requête au site d'échange) : estimation à l'aveugle.
# Pour chaque annonce collectée, son prix est caché et estimé d'après les AUTRES annonces de la catégorie ; on mesure
# si le vrai prix tombe dans la fourchette et sa largeur. Résultat : donnees/fiabilite.json, lu par Alt+E.
import glob, json, math, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verif_prix as v, marche

CACHE = os.path.abspath("cache_banc")          # listes officielles du site (stats), téléchargées une fois par passage

def monnaies():
    """Valeurs en divines, depuis les prix poe.ninja publiés dans le dépôt (donnees/prix_ninja.json)."""
    d = json.load(open(os.path.join("donnees", "prix_ninja.json"), encoding="utf-8"))
    cur = d["echange"]["Currency"]
    vals = {l["id"]: l.get("primaryValue") or 0 for l in cur.get("lines", [])}
    ids = {i["id"]: vals.get(i["id"], 0) for i in cur.get("items", [])}
    ids["divine"] = 1.0
    noms = {}
    for c in d["echange"].values():
        vv = {l["id"]: l.get("primaryValue") or 0 for l in c.get("lines", [])}
        for i in c.get("items", []):
            noms[i["name"].lower()] = vv.get(i["id"], 0)
    return {k: x for k, x in ids.items() if x}, noms

def stats_cles(points, mini=.08, maxi=40):
    """Stats présentes sur au moins 8 % des annonces de la catégorie (les plus fréquentes d'abord)."""
    c = {}
    for x in points:
        for s in x["stats"]:
            c[s] = c.get(s, 0) + 1
    return [s for s, n in sorted(c.items(), key=lambda kv: -kv[1]) if n >= mini * len(points)][:maxi]

def matrice(points, cles):
    return np.array([[math.log1p(max(0.0, x["stats"].get(s) or 0.0)) for s in cles] + [1.0] for x in points])

def ridge(X, y, lam=1.0):
    A = X.T @ X + lam * np.eye(X.shape[1]); A[-1, -1] -= lam          # pas de pénalité sur la constante
    return np.linalg.solve(A, X.T @ y)

def huber(X, y, lam=1.0, delta=.7, iters=30):
    """Régression robuste (Huber, moindres carrés repondérés) : un prix aberrant pèse peu."""
    w = ridge(X, y, lam)
    for _ in range(iters):
        r = y - X @ w
        pw = np.where(np.abs(r) <= delta, 1.0, delta / np.maximum(np.abs(r), 1e-9))
        A = X.T @ (X * pw[:, None]) + lam * np.eye(X.shape[1]); A[-1, -1] -= lam
        w = np.linalg.solve(A, X.T @ (pw * y))
    return w

def choisir(X, y, k):
    """Les k colonnes (hors constante) les plus liées au prix sur les données d'ENTRAÎNEMENT."""
    c = []
    for j in range(X.shape[1] - 1):
        xj = X[:, j]
        c.append(abs(np.corrcoef(xj, y)[0, 1]) if xj.std() > 0 else 0.0)
    return sorted(range(len(c)), key=lambda j: -c[j])[:k] + [X.shape[1] - 1]

def extras(points):
    """Niveau d'objet et nombre de mods (explicites) : ils comptent aussi dans le prix."""
    return np.array([[math.log(max(1, x.get("ilvl") or 75)),
                      sum(1 for s in x["stats"] if s.startswith(("explicit", "desecrated", "fractured")))] for x in points])

def predire_cv(points, X, y, mode, k=5, graine=1):
    n = len(points)
    ordre = np.random.default_rng(graine).permutation(n)
    plis = [ordre[i::k] for i in range(k)]
    pred = np.zeros(n)
    for test in plis:
        train = np.setdiff1d(ordre, test)
        if mode == "M1":
            w = ridge(X[train], y[train]); pred[test] = X[test] @ w
            continue
        cols = choisir(X[train], y[train], 6)
        Xc = X[:, cols]
        w = ridge(Xc[train], y[train], 3.0) if mode == "M2" else huber(Xc[train], y[train], 3.0)
        pred[test] = Xc[test] @ w
    return pred

def mesure(y, pred, cible=.95):
    r = y - pred
    a = (1 - cible) / 2
    couv, larg = 0, []
    for i in range(len(r)):
        ri = np.delete(r, i)
        lo, hi = np.quantile(ri, a), np.quantile(ri, 1 - a)
        couv += lo <= r[i] <= hi
        larg.append(math.exp(hi - lo))
    return couv / len(r), float(np.median(larg)), 1 - np.var(r) / np.var(y)

def comparer_modeles(points):
    y = np.array([math.log(x["prix"]) for x in points])
    cles = stats_cles(points)
    X = matrice(points, cles)
    X4 = np.hstack([X[:, :-1], extras(points), X[:, -1:]])
    out = {}
    for mode, M in (("M1", X), ("M2", X), ("M3", X), ("M4", X4)):
        out[mode] = mesure(y, predire_cv(points, M, y, "M3" if mode == "M4" else mode))
    return out

def evaluer(points, k=5, cible=.95, graine=1):
    """-> dict de mesures (validation croisée k plis)."""
    n = len(points)
    rng = np.random.default_rng(graine)
    ordre = rng.permutation(n)
    plis = [ordre[i::k] for i in range(k)]
    y = np.array([math.log(x["prix"]) for x in points])
    cles = stats_cles(points)
    X = matrice(points, cles)
    pred = np.zeros(n)
    for test in plis:
        train = np.setdiff1d(ordre, test)
        w = ridge(X[train], y[train])
        pred[test] = X[test] @ w
    r = y - pred                                            # erreurs hors échantillon (validation croisée)
    # fourchette conforme : quantiles des erreurs des AUTRES annonces (sans la sienne)
    a = (1 - cible) / 2
    couv, larg = 0, []
    for i in range(n):
        ri = np.delete(r, i)
        lo, hi = np.quantile(ri, a), np.quantile(ri, 1 - a)
        couv += lo <= r[i] <= hi
        larg.append(math.exp(hi - lo))
    # sans modèle (prix de la catégorie seulement), même règle : la largeur de référence
    lo0, hi0 = np.quantile(y, a), np.quantile(y, 1 - a)
    # moteur actuel : comparables (tes 4 stats les plus « lourdes » à 90 %) -> P10–P40
    couv_a, n_a, larg_a = 0, 0, []
    for i, x in enumerate(points):
        autres = points[:i] + points[i + 1:]
        mes = sorted(((s, val) for s, val in x["stats"].items() if s in cles and val),
                     key=lambda sv: -abs(sv[1]))[:4]
        garde = marche.filtrer(autres, [(s, val * .9) for s, val in mes])
        res = marche.resume(sorted(p["prix"] for p in garde))
        if res["n"] >= marche.N_MIN:
            n_a += 1
            couv_a += res["p10"] <= x["prix"] <= res["p40"]
            larg_a.append(res["p40"] / max(1e-9, res["p10"]))
    r2 = 1 - np.var(r) / np.var(y) if np.var(y) else 0
    return {"n": n, "stats": len(cles), "couv95": couv / n, "larg95": float(np.median(larg)),
            "larg_sans_modele": math.exp(hi0 - lo0), "r2": float(r2),
            "moteur_n": n_a, "moteur_couv": (couv_a / n_a) if n_a else None,
            "moteur_larg": float(np.median(larg_a)) if larg_a else None}

def main():
    os.makedirs(CACHE, exist_ok=True)
    prix_id, prix_noms = monnaies()
    st = v.Stats(CACHE)
    sortie = {"date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "categories": {}}
    for f in sorted(glob.glob(os.path.join("donnees", "banc", "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        pts = v.points_annonces(d["annonces"], st, d["categorie"], prix_id, prix_noms)
        propres, _ = marche.nettoyer(pts)
        cle = "%s_%s" % (d["categorie"], d["rarete"])
        if len(propres) < 15:
            sortie["categories"][cle] = {"n": len(propres), "trop_peu": True, "collecte": d["date"]}
            continue
        m = evaluer(propres)
        sortie["categories"][cle] = {"n": m["n"], "collecte": d["date"],
            "moteur_couverture": m["moteur_couv"], "moteur_largeur": m["moteur_larg"], "moteur_n": m["moteur_n"],
            "modele_couverture95": m["couv95"], "modele_largeur95": m["larg95"], "r2": m["r2"],
            "largeur_sans_modele": m["larg_sans_modele"]}
        print(cle, json.dumps(sortie["categories"][cle]), flush=True)
    json.dump(sortie, open(os.path.join("donnees", "fiabilite.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
