# AnimeZone — Pipeline Data (Data_Update)

Scraper du catalogue Anime-Sama → `animezone.db` (+ `animezone.json`) publiées
sur HuggingFace `TheRealSkyline/animezone-catalog`, avec **patchs incrémentaux**
pour l'app.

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
