# V2.26 — Anti-fuite scans sur la route fragment.php (audit indépendant)

**Date : 2026-12-26 — audit de la V2.25 (code + comparaison fork TMCooper)**

## Le défaut trouvé

La V2.25 posait `categories=set()` sur les cartes `.as-carte[data-url]` :
le filtre scans/webtoons de `_fetch_catalogue_fragment`
(`cats & {"Anime","Film"}`) ne pouvait **rien exclure** — un ensemble vide
n'intersecte rien. Or le fork TMCooper montre que le thème porte le **type
de chaque carte dans des badges** `as-badge` (« Anime », « Film », « Scans »,
« Webtoon », « Autres », défaut « Anime » sans badge, cf. `top_level.py`
`Type = Literal[...]`). Conséquence si la vraie grille est du markup
`.as-carte` : les ~774 fiches scans filtrées par la pagination legacy
entraient au catalogue → state → **DB de l'app** (`animes_full` = tout le
state ; une entrée 0 saison est écrite telle quelle — 548 fiches 0 saison
sont déjà en DB ainsi).

## Fixes V2.26

- **Badges lus** : `categories` rempli depuis les `as-badge` (textes
  inconnus — langues VF/VOSTFR… — ignorés, pas de type inventé) ;
- **Sans badge** : heuristique slug d'URL (`-scan…`, `/scans/`, `webtoon`)
  → « Scans » ; sinon « Anime » (convention du fork) ;
- Le filtre commun existant fait le reste, compteur `scans_filtered` inclus ;
- `+6 tests` (badges Anime/Scans/Film, badge langue ignoré, slug sans
  badge, défaut Anime, `--include-webtoons`, test bout-en-bout d'anti-fuite)
  → suite : **71 tests OK**.
- Le fichier `v2.25.patch` est conservé pour traçabilité.

# V2.25 — Route AJAX du catalogue `/catalogue/fragment.php` (JSON)

**Date : 2026-12-25 (minuit → 1h30, session « chasse à l'API »)**

## Quoi de neuf

Le catalogue complet est maintenant récupéré via la **route AJAX du front-end**
au lieu des 56 pages HTML complètes :

```
GET /catalogue/fragment.php?page=N
→ {"liste": "<html des cartes>", "total": <int total de fiches>, "pagination": "..."}
```

- ~48 fiches/page → **~39 requêtes JSON légères** au lieu de 56 pages HTML
  complètes (moins d'octets, moins de CF, parsing réduit à la grille).
- **Fin de pagination exacte** par le champ `total` : plus d'heuristiques
  (input[max], détection de boucle, pages vides).
- Cartes avec attributs structurés (`data-nom` / `data-url` / `data-img`)
  quand le fragment les porte ; sinon délégation aux parseurs historiques
  (cascade 2024 → 2025 → générique) **inchangés**.
- Bonus découvert dans la même chasse : `fragment.php?page=1&search=X` est la
  **recherche SQL native** du site (titres principaux + alternatifs) — utile
  pour l'app (recherche instantanée côté AnimeZone) et pour un futur mode
  « une seule fiche » du scraper.

## Provenance de la découverte

- Backend en prod du fork `TMCooper/AnimeSamaApi` (GPL-3.0) : parse
  `r.json()['liste']`, calcule `(total + 47) // 48` pages, lit les cartes
  `.as-carte[data-nom|data-url|data-img]` et interroge `fragment.php…&search=`.
- JS front du thème (observé sur un clone à base de code commune) :
  `get-data.php` / `merge-data.php` = **état utilisateur** (favoris, watchlist,
  history) — pas le catalogue ; `template-php/defaut/fetch.php` = autocomplétion
  de recherche (HTML).
- Non vérifiable depuis une IP datacenter (Cloudflare 403 dur) : la route est
  **auto-testée à chaque run** — voir contrat ci-dessous.

## Changements (scrap.py)

- Constantes `_FRAG_PER_PAGE = 48`, `_FRAG_MAX_PAGES = 400` (garde-fou).
- `_parse_fragment_cards()` : attributs data-* → fiches ; sinon délégation
  `parse_catalogue_page()` (les 3 générations de markup restent gérées).
- `_fragment_page()` : 1 requête → dict, `None` si non-JSON / HTML (redirect
  home, challenge CF) / liste vide.
- `_fetch_catalogue_fragment()` : pagination complète pilotée par `total`,
  dédoublonnage par URL, mêmes règles de filtre scans/webtoons que la boucle
  legacy (V2.16/V2.20).
- `fetch_all_catalogues()` : **fragment d'abord, fallback legacy ensuite** —
  le code HTML paginé existant est inchangé et sert de filet.

## Contrat de fallback (sécurité)

Tout écart → `_fetch_catalogue_fragment` renvoie `None` → la pagination HTML
legacy (comportement V2.24) prend le relais **sans perte** :

- route absente ou renvoyant du HTML (redesign, redirect home, CF challenge) ;
- `total` absent, non numérique ou ≤ 0 ;
- page illisible **en milieu de course** (on ne livre jamais un catalogue tronqué) ;
- 0 carte parsée sur une page.

## Tests

`tests/test_catalogue_fragment.py` — 10 tests, tous verts :
happy path (total → 3 pages → 100 fiches, 3 requêtes), `max_animes`,
contrat de fallback (HTML, vide, total manquant, page manquante, bascule
legacy complète), délégation markup générique, jonction d'URLs relatives.
Aucune dépendance nouvelle ; suites existantes (51 + 4 tests) inchangées et OK.

## Vérification attendue en CI

- `V2.25 fragment.php : total=… → N pages JSON` en tête de run → **route active**.
- `V2.25 : fragment.php indisponible — pagination HTML legacy` → route morte,
  comportement strictement identique à V2.24 (aucune régression possible).
