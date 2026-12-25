# AnimeZone — Pipeline Data (Data_Update)

Scraper du catalogue Anime-Sama → `animezone.db` (+ `animezone.json`) publiées
sur HuggingFace `TheRealSkyline/animezone-catalog`, avec **patchs incrémentaux**
pour l'app.

## V2.23 — résolution `lien:<id>` durcie (1er run réel, CI du 25/12)

Premier run V2.22 : les fiches du nouveau template `oe-` tombent sur le
mécanisme d'épisodes `bdd` et l'endpoint `/api/lien.php` échouait
**systématiquement, sans statut visible** (fiche « Tensai Ouji no Akaji »).
Cause : `get()` retentait en silence sur « corps < 100 o » (403/404/200-vide
indistinguables d'une panne réseau) × 3 retries internes × 3 externes =
**jusqu'à 9 requêtes/ref (~30 s)**, soit ~100 min perdues par page bloquée.

Fixes V2.23 :
- `get_raw()` — 1 requête brute : le **vrai statut HTTP** + snippet du corps
  sont loggés (1× par page) → le prochain run tranche définitivement entre
  403 firewall / 429 rate-limit / jeton refusé / réponse vide ;
- **session épinglée** — lien.php part sur la même session cloudscraper
  (cookies PHP) que la page qui a émis le jeton ;
- **headers XHR** + redirects non suivis (fork link_resolver.py) ;
- **3 tentatives HTTP max/ref** (429 → backoff 5·n s) au lieu de 9 ;
- **fail-fast** — 3 échecs consécutifs = endpoint bloqué pour la page,
  refs restantes abandonnées d'un bloc (page pourrie : < 2 min) ;
- **refresh du jeton** (1×) si l'API signale un jeton expiré ;
- `run_scrape.py` : `--mode` déclaré (warning CI supprimé).
- 8 tests unitaires nouveaux (fake client) → suite : **55 tests**.

## Vue d'ensemble du pipeline (V2.20)

```
GitHub Actions (daily 04:00)
  └─ run_scrape.py
       ├─ [tests parseurs]  → fail-fast si régression/rédésign
       ├─ scrap.py --mode incremental --pull
       │    ├─ find_site_url : CANARY fiche (anti-piège redirect-home)
       │    ├─ fetch_all_catalogues : pagination complète, filtre webtoons
       │    ├─ sélection incrémentale : nouvelles fiches + rotation 7 jours
       │    ├─ détection fiche morte (anti-écrasement par du vide)
       │    └─ healthcheck quantitatif (chute >40 % épisodes = échec)
       ├─ (échec) → scrap_experimental.py (curl_cffi → playwright → proxys → relais)
       └─ (succès + --push)
            ├─ download animezone.db + manifest.json publiés (HF)
            ├─ generate_update.py → updates/update_<from>_<to>.sqlite.gz
            └─ push : animezone.db + state + manifest v2 + updates/
```

App Android : `DBUpdater` télécharge **le patch** (quelques centaines de Ko)
si une chaîne de patchs relie sa version locale à la version distante ;
sinon il retombe sur la DB complète (~44 Mo), comme avant.

## V2.22 — bug « 0 saison » RÉSOLU (cause confirmée par dumps réels)

Problème constaté : ~29 % du catalogue (548/1873 fiches au state du
2026-12-25, dont rick-et-morty, fool-night, ben-10, batman…) renvoient
**0 saison** alors que le site les affiche. État des lieux (25/12) :
- arcane : OK dans le state (2 saisons / 18 épisodes, conservées) ;
- rick-et-morty et fool-night : 0 saison depuis leur dernier scrape ;
- le pattern `panneauAnime` fonctionne ENCORE pour ~70 % des fiches
  (197/265 re-scrapées le 24-12) — le mécanisme de base n'est pas mort ;
- la DB publiée contient ~2150 saisons / 37619 épisodes (les gardes
  anti-corruption V2.20 conservent l'existant) → le full download est sain.

### Cause racine (confirmée le 25/12 par dumps view-source réels)

anime-sama migre ses fiches vers un **nouveau template** (classes `oe-`,
`oePanneau`/`panneauAnime` définis inline). Dans ce template, le 2e argument
de `panneauAnime()` n'est **plus une URL absolue** mais un **chemin relatif**
résolu côté navigateur par :

```js
var lien = /^(https?:)?\//.test(url) ? url : OE_BASE + url;
OE_BASE = "/catalogue/<slug>/";          // ex. panneauAnime("Saison 1", "saison1/vostfr")
```

→ Rick et Morty pointe désormais vers `/catalogue/rick-et-morty/saison1/vostfr`
(sous-chemin `saison1` **sans tiret**, nouveau schéma d'URL). V2.20 ne
reconstruisait pas ces chemins → 0 saison sur toute fiche migrée. Arcane
(ancien template, URLs absolues) continuait de passer → d'où le mélange OK/KO.
Preuves sur les dumps : rick-et-morty = 12 `panneauAnime` réels
(saison1..9 + oav + oav2 + saison1hs), fool-night = 1 saison anime + scans.
Bonus découvert : la description « Voir plus » en base = le bouton
`oe-voir-plus` avalé par l'ancienne extraction synopsis.

### Fixes V2.22 (sur le parseur multi-couches V2.21 : S1 panneau, S2 renommé,
S3 liens statiques + auto-diag `diagnostics/auto_*.html`)

1. `add_season` reconstruit les **chemins relatifs** (`base_url + chemin`,
   formes `saison1/vostfr`, `/catalogue/…`, absolues) — validé sur les
   dumps : **12/12 rick-et-morty, 1/1 fool-night**, leurres
   `/*panneauAnime("nom","url")*/` filtrés. Fixtures réelles committées
   (`tests/fixtures/fiche_*_oe.html`) + 13 tests (47 au total).
2. Synopsis : `<p id="synopsisText">` lu via BeautifulSoup, bouton
   `oe-voir-plus` exclu partout (fiche + carte catalogue).
3. **Épisodes du nouveau template** : fallback `<script data-source="bdd">`
   sur les pages saison (var epsN, token epsJeton, refs `lien:<id>` résolues
   via `/api/lien.php?j=&l=` avec Referer + budget + pacing — mécanisme du
   fork anime-sama_api du 23/12). `episodes.js` reste prioritaire (prouvé).
   Quirk répliqué : sans `epsOrdreFinal`, les 2 premiers players de chaque
   ligne sont échangés par le site → annulé.
4. **Diag pages saison** : saison listée mais 0 épisode extrait → dump
   `diagnostics/auto_season_<slug>.html` → le prochain run tranchera tout
   format d'épisodes inconnu, sans redemander de dump manuel.
5. **Priorisation M6** : `select_incremental` passe les fiches à 0 saison
   en tête de rotation (budget inchangé) → ~267 fiches KO par run,
   **bug corrigé en ~3 runs CI** au lieu de ~15 jours de rotation.

## Les 3 problèmes résolus par V2.20

### 1. « On ne scrape pas tous les animes » — CAUSE RACINE
Mesures du 2026-12-25 :
- `anime-sama.fr` est **DNS-mort** ;
- `anime-sama.to` (1er domaine testé avant) redirige `/catalogue/...` vers la
  **home** de `anime-sama.tv` SANS conserver le chemin ;
- `anime-sama.tv` est le vrai site (fiches OK).
La home passe le test « page vivante » → le scraper scrapait la HOME en
croyant que c'est le catalogue : 546 fiches à 0 épisode (29 %) et des mois de
nouveautés hors home perdues.

Fixes : `.tv` en tête de liste + **canary fiche** (`naruto-shippuden`,
`one-piece`) exigé pour valider un domaine + migration one-shot du state vers
le host canonique (réécriture URLs + anime_id, mapping conservé) + détection
de fiche morte pendant le run (>30 % non conformes = abort).

Les ~830 fiches du site absentes de la DB sont les **webtoons/scans**
(filtrés volontairement : l'app est un lecteur vidéo) — `--include-webtoons`
les garde si besoin.

### 2. Résilience au redesign d'anime-sama
- Parseurs en cascade : design 2024 (`catalog-card`) → design 2025
  (`as-carte-*`) → **générique** (liens `/catalogue/<slug>/`, structure d'URL
  stable indépendante du design) ;
- **Tests unitaires sur fixtures HTML** (`tests/test_parsers.py`, 29 tests) :
  exécutés AVANT chaque run CI (fail-fast) ;
- Détection quantitative : healthcheck `catalogue_total / animes_total /
  episodes_total` vs run précédent (state.run_history) — chute >40 % des
  épisodes = run en échec, DB jamais poussée ;
- Dumps `debug_catalogue_*.html` / `debug_block_*.html` en artefacts CI pour
  adapter les sélecteurs avec la vraie page.

### 3. Patchs incrémentaux (taille pour le user)
- `generate_update.py` compare la DB nouvellement générée avec la DB publiée
  précédente (téléchargée de HF avant push) ;
- Sortie : `updates/update_<from>_<to>.sqlite.gz` (fiches ajoutées/modifiées
  uniquement + tables `patch_meta`/`patch_replace_ids`/`patch_removed_ids`/
  `patch_renames`) + résumé JSON + **manifest v2** (`schema_version: 2`,
  `patches: [{from, to, file, sha256, bytes}]`) ;
- Chaîne de patchs : l'app saute plusieurs versions en appliquant les patchs
  consécutifs ; trou dans la chaîne → fallback DB complète ;
- Merge côté app : ATTACH + transaction unique (requêtes validées par
  `scripts/test_patch_e2e.py` côté data), backup `.bak` avant, restauration
  en cas d'échec, remap `patch_renames` des données user (favoris,
  téléchargements, progression) ;
- Mesuré : saut complet v1→1871 fiches = 10 Mo au lieu de 44 Mo ; patchs
  quotidiens = quelques centaines de Ko.

## Fichiers

| Fichier | Rôle |
| --- | --- |
| `scrap.py` | Scraper principal (V2.20 : canary, migration state, incrémental, healthcheck) |
| `scrap_experimental.py` | Fallback anti-Cloudflare (cascade curl_cffi/playwright/proxys/relais) |
| `run_scrape.py` | Lanceur : tests → scrap → fallback → patchs → push |
| `generate_update.py` | Génération des patchs incrémentaux + manifest v2 |
| `tests/test_parsers.py` | 29 tests parseurs sur fixtures (résilience redesign) |
| `tests/fixtures/` | HTML authentiques : catalogue 2024/2025, redesign, fiches, episodes.js |
| `state.json` | Cache persistant (fiches + données, run_history, canonical_host) |

## Usage

```bash
# Run complet quotidien (incrémental par défaut)
python run_scrape.py --push --pull --hf $HF_TOKEN

# Test rapide
python scrap.py --max-animes 3 --mode incremental

# Re-scrape complet ponctuel
python run_scrape.py --mode full --push --pull --hf $HF_TOKEN

# Regénérer la DB depuis le state sans scraper
python scrap.py --no-scrap

# Générer les patchs manuellement
python generate_update.py --prev animezone_prev.db --new animezone.db \
    --from-version <db_version_HF> --to-version $(date +%s) \
    --updates-dir updates/ --manifest manifest.json

# Tests
python3 -m unittest discover -s tests -v
```

## Variables utiles

| Variable | Défaut | Rôle |
| --- | --- | --- |
| `SAMA_DELAY` | 0.8 | pacing entre requêtes (anti-ban) |
| `SAMA_POOL` | 2 | sessions parallèles |
| `PROXY_URL` | — | route toutes les sessions via un proxy |
| `SAMA_COOLDOWN` | 60 | cooldown après firewall dur CF |

Options scraper : `--mode incremental|full`, `--rotation-days 7`,
`--max-per-run N`, `--include-webtoons`.
