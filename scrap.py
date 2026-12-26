#!/usr/bin/env python3
r"""Scraper Anime-Sama (anime-sama.tv) avec cloudscraper.

V2.26 — Anti-fuite scans sur la route fragment.php (audit du 2026-12-26) :
  La V2.25 posait categories=set() sur les cartes .as-carte[data-url] → le
  filtre scans/webtoons (cats & {"Anime","Film"}) n'excluait RIEN en mode
  fragment : ~774 fiches scans seraient entrées au catalogue → state → DB
  (animes_full = tout le state, l'entrée 0 saison est écrite telle quelle).
  FIXES :
    - badges .as-badge du thème lus (« Anime »/« Film »/« Scans »/« Webtoon »/
      « Autres », fork top_level.py) → categories rempli, filtre commun
      rétabli (compteur scans_filtered inclus) ;
    - sans badge : heuristique slug (-scan…, /scans/, webtoon) → « Scans »,
      sinon « Anime » (convention du fork) ;
    - +4 tests (badges, slug, défaut Anime, --include-webtoons).

V2.24 — Run qui FINIT toujours + speed-up ×3 (CI du 2026-12-25, run #205) :
  OBSERVATIONS CI (run 205, annulé au cap 6 h à 90 %, 1 632 ép. perdus) :
    1. Budget de rotation (264 fiches × 91 s) ≈ 6 h 40 > cap job 360 min →
       le run ne finit JAMAIS → rien n'est pushé → le pool 0 saison ne se
       vide pas → mêmes 264 fiches le lendemain (deadlock).
    2. 263 fiches « 0 saison » en tête de rotation CHAQUE jour, dont la
       majorité des échecs sont des films/manga sans saisons légitimes
       (Goodbye Eri, Gunnm, Ichi the Witch...) → re-scrapés tous les jours
       pour rien, et la rotation des fiches saines n'a plus aucun créneau.
    3. lien.php : 93 429, 131 refs abandonnées ; après « endpoint bloqué »
       la page SUIVANTE re-429 instantanément (pas de cooldown global) et
       2 langues résolvent en parallèle (double flux = 429 en rafale).
    4. LANG_IDS_TO_FETCH = 11 langues testées par SEASON via gather, alors
       que le template oe- (majoritaire) met la langue DANS l'URL de saison
       (« saison1/vostfr ») → 10 GET sur 11 = 404 inutiles. Miraculous :
       8 saisons × 11 GET au lieu de 8 → 15 min pour une fiche.
  FIXES :
    - DEADLINE (V2.24-F1) : --deadline-minutes (env SAMA_DEADLINE_MINUTES,
      défaut 280) — la boucle s'arrête PROPREMENT avant la fin du budget
      temps (marge = max(90 s, 1,3 × temps moyen/fiche)) → la DB est
      écrite depuis le state complet et le push a TOUJOURS lieu. Un run
      ne peut plus être tué par le cap : on pousse un sur-ensemble du
      state précédent, la rotation reprend au prochain run.
    - QUARANTAINE (V2.24-F2) : compteur zero_fail par fiche (state) ;
      dès SAMA_ZERO_STRIKES échecs consécutifs sans saison (défaut 3),
      la fiche passe en fin de rotation pendant SAMA_QUARANTINE_DAYS
      (défaut 14 j) → films/manga sortent du pool quotidien, les fiches
      saines reçoivent enfin des créneaux. Guérison → compteur remis à 0.
    - lien.php COOLDOWN GLOBAL (V2.24-F3) : après un fail-fast, plus AUCUNE
      résolution pendant SAMA_LIEN_COOLDOWN (défaut 90 s) au lieu d'enchaîner
      la page suivante qui re-429 ; résolutions SÉRIALISÉES (lock asyncio)
      pour ne plus marteler l'API avec 2 flux parallèles.
    - SKIP LANGUES (V2.24-F4) : si l'URL de saison se termine déjà par une
      langue (template oe-), on ne fetch QUE cette URL (1 GET au lieu de
      11) ; les saisons sans langue dans l'URL (template historique) gardent
      la sonde des 11 langues.

V2.25 — Route AJAX du catalogue /catalogue/fragment.php (JSON léger) :
  Découverte 2026-12 (backend d'un fork actif en prod + JS front du thème) :
  le front pagine le catalogue en JSON — GET fragment.php?page=N renvoie
  {"liste": "<html cartes>", "total": <int>, "pagination": ...} (~48 fiches/
  page) et fragment.php?page=1&search=X est la recherche SQL native du site.
  ~39 requêtes JSON au lieu de 56 pages HTML complètes, parsing de grille
  (cartes avec data-nom/data-url/data-img, sinon délégation aux parseurs
  historiques). CONTRAT : tout écart (route absente, format inattendu,
  page illisible) → None → fallback pagination HTML legacy INTACT. La route
  peut disparaître à tout redesign sans casser le run.

V2.23 — Résolution lien:<id> durcie (1er run réel V2.22, CI du 2026-12-25) :
  OBSERVATION CI : fiche « Tensai Ouji no Akaji » (template oe-) → /api/lien.php
    échoue systématiquement (« Échec définitif après 3 retries ») SANS statut
    loggé. Cause : le get() historique retente en silence sur « corps < 100 o »
    (403/404/200-vide non distinguables d'une panne réseau), et le couple
    (boucle externe ×3) × (retries internes ×3) = jusqu'à 9 requêtes/ref,
    ~30 s par ref en échec → 200 refs = ~100 min perdus par page bloquée.
  FIXES :
    - get_raw() : 1 requête brute (statut + corps) sans heuristiques — la
      résolution API voit le VRAI statut HTTP (snippet du corps loggé 1×
      par page) → le prochain run tranche : 403 firewall, 429 rate-limit,
      jeton refusé ou réponse vide.
    - Session épinglée : lien.php part sur la MÊME session cloudscraper
      (cookies PHP/cf) que la page de saison qui a émis le jeton — le fork
      anime-sama_api, qui fonctionne, est mono-session par construction.
    - Headers XHR (X-Requested-With, Accept JSON, Sec-Fetch-Dest empty /
      Mode cors) + redirects NON suivis (fork : une 3xx = erreur).
    - Retries démultipliés supprimés : 3 tentatives HTTP MAX par ref
      (backoff), 429 → attente 5·n s. Coût d'un ref en échec : ~9 s.
    - Fail-fast : 3 échecs consécutifs (4xx/3xx, corps non JSON, erreur JSON)
      = endpoint bloqué pour cette page → refs restantes abandonnées d'un
      bloc avec log récapitulatif (page pourrie : < 2 min au lieu de ~100).
    - Erreur JSON type « jeton expiré/invalide » → 1 refresh du jeton :
      re-GET de la page, ré-extraction epsJeton, 2e passe (fork : 1 seul).
    - run_scrape.py : --mode déclaré → plus de warning CI « Arguments non
      reconnus : ['--mode', 'incremental'] ».

V2.22 — Fix « 0 saison » CONFIRMÉ par dumps HTML réels (fournis par
l'utilisateur le 2026-12-25 : rick-et-morty.html, fool-night.html, view-source
des fiches) + anticipation du nouveau mécanisme d'épisodes :
  CAUSE RACINE DU BUG M6 (100 % identifiée, plus d'hypothèse) :
    anime-sama migre ses fiches vers un NOUVEAU template (classes « oe- »,
    fonctions oePanneau/panneauAnime/panneauScan définies inline). Dans ce
    template, l'2e argument de panneauAnime() n'est PLUS une URL absolue
    mais un CHEMIN RELATIF résolu par :
        var lien = /^(https?:)?\//.test(url) ? url : OE_BASE + url;
        OE_BASE = "/catalogue/<slug>/";
    → ex. panneauAnime("Saison 1", "saison1/vostfr") sur la fiche
      /catalogue/rick-et-morty/ pointe vers
      /catalogue/rick-et-morty/saison1/vostfr (NOUVEAU schéma d'URL :
      sous-chemin « saison1 » SANS tiret, et non plus
      /catalogue/<slug>-saison-1/vostfr). V2.20 reconstruisait
      base_url+chemin — mais son extraction synopsis avalait le bouton
      « Voir plus » et son auto-diag ne couvrait pas les pages saison.
    PREUVES (dumps réels) : rick-et-morty = 12 panneauAnime réels
    (saison1..9 + oav + oav2 + saison1hs) ; fool-night = 1 saison anime
    + panneauScan exclu ; arcane (ancien template, URLs absolues) passe
    depuis toujours → d'où le mélange OK/KO observé.
  FIXES :
    - parse_seasons_from_page V2.21 (S1/S2/S3, chemins relatifs supportés)
      validé sur les dumps réels : 12/12 rick-et-morty, 1/1 fool-night,
      leurres /*panneauAnime("nom","url")*/ filtrés.
    - Synopsis de fiche : <p id="synopsisText"> (nouveau template) lu via
      BeautifulSoup ; bouton .oe-voir-plus exclu ; fallback regex ancien
      template conservé (et « Voir plus » rejeté comme valeur).
    - Synopsis carte catalogue : fallback éléments class *synopsis* sans
      bouton « Voir plus » (le template oe- remplace synopsis-content).
    - Épisodes nouveau template : les pages saison du template oe- peuvent
      embarquer <script data-source="bdd"> (var epsN=[...], token epsJeton,
      valeurs directes https OU références lien:<id> à résoudre via
      GET /api/lien.php?j=<token>&l=<id> — mécanisme confirmé par le fork
      anime-sama_api du 2026-12-23). fetch_season_lang_page renvoie
      désormais (html, js, players_bdd) : episodes.js d'abord (mécanisme
      historique, proven direct : arcane du jour), bdd en fallback,
      résolution lien:<id> séquentielle bornée + cache + 429 honoré
      (Retry-After). parse_players_from_js étendu aux double-quotes.
    - Diag pages saison : fiche avec saisons listées mais 0 épisode
      extrait → dump diagnostics/auto_season_<slug>.html (borné) pour
      trancher sans redemander de dump à l'utilisateur.

V2.20 — Fix catalogue incomplet (diagnostic du 2026-12-25, mesures réelles) :
  CAUSE RACINE du « on ne scrape pas tous les animes » :
    - anime-sama.fr est DNS-MORT (EAI_AGAIN depuis tous les réseaux testés).
    - anime-sama.to redirige /catalogue/... vers la HOME d'anime-sama.tv
      SANS conserver le chemin (302 → /transfert/ → .tv/).
    - anime-sama.tv est le VRAI site (fiches répondent correctement).
    - DOMAIN_LIST testait .to en PREMIER ; la home .tv passe _page_alive
      (elle contient "anime-sama" + des liens /catalogue/) → find_site_url
      retenait un domaine qui RÉPOND MAIS NE SERT QUE LA HOME → le
      « catalogue » d'un run = ~48 fiches de la home ; les pages fiche
      fetchées sur .to redirigeaient aussi vers la home → 0 saisons.
      Résultat : 546 fiches du state à 0 épisode (29 %) et des mois de
      nouveautés hors home perdues.
  FIXES :
    - DOMAIN_LIST réordonnée : .tv canonique en premier (.to/.eu retirés :
      .to ne sert plus les fiches, .eu est DNS-mort).
    - find_site_url valide maintenant l'IDENTITÉ D'UNE FICHE (canary) :
      GET /catalogue/naruto-shippuden/ doit renvoyer une page contenant le
      slug ET un marqueur de fiche (panneau*/saison-/film/) — la home est
      REJETÉE. Un domaine qui répond mais ne sert pas les fiches = mort.
    - Migration one-shot du state : toutes les URLs .to/.fr/... sont
      réécrites vers le host canonique (anime_id recalculés, mapping
      old→new conservé dans state.id_migration ; côté app le remap
      title_normalized du DBUpdater suit automatiquement).
    - Détection de fiche morte pendant le run : si la page reçue pour une
      fiche ne contient pas le slug (piège redirect-home), l'entrée du
      state n'est PAS écrasée + compteur stale ; > 30 % de stale → run
      aborté (exit 1, push state seul) AVANT de polluer la DB.
    - Healthcheck quantitatif par run : catalogue_total / animes_total /
      episodes_total comparés au run précédent (state.run_history) ;
      chute > 40 % des épisodes = échec (pas de push DB trompeur).
    - Scraping INCRÉMENTAL par défaut (--mode incremental) : nouvelles
      fiches du catalogue + rotation des fiches les plus anciennes
      (--rotation-days 7) → ~1/7 du catalogue par run, run CI ~100× plus
      court, exposition Cloudflare divisée. --mode full = ancien
      comportement. La DB/JSON générés contiennent TOUJOURS tout le state.
    - Titres/synopsis unescaped (&quot; → ") dans le catalogue ET les
      fiches (20 titres étaient stockés avec des entités HTML brutes).
    - --include-webtoons : les fiches badge Webtoon/Scans sont filtrées par
      défaut (l'app est un lecteur vidéo — elles n'ont pas d'épisodes) ;
      l'option les garde pour un catalogue exhaustif.

V2.17 — Anti-ban Cloudflare + observabilité (conclusions du diagnostic
Codespace du 2026-10-28, IP 20.227.141.209 / AS8075 Microsoft) :
  - LE SITE N'A PAS CHANGÉ de structure : /catalogue/?search= = 200 +
    48 liens /catalogue/<slug>/, pages anime (panneauAnime) et saisons
    (episodes.js) intactes. Le blocage CI est 100 % IP/réputation : les
    IP des runners GitHub Actions sont pré-flaggées par Cloudflare
    (bloc dur "Attention Required" ~4,5 Ko, non résolvable côté IP).
  - Même une IP PROPRE se fait bannir après ~25 requêtes rapides
    (episodes.js → 403 en 65 ms) → pacing par défaut relevé :
    SAMA_DELAY=0.8 s (avant 0.3) et SAMA_POOL=2 sessions (avant 4).
  - Referer + Sec-Fetch sur les .js (episodes.js filtré sans Referer).
  - Firewall dur CF ("Attention Required"/error code 1020) : cooldown
    unique SAMA_COOLDOWN (60 s) puis skip immédiat — retry même IP
    inutile (avant : 3 retries × 5-15 s par URL = temps perdu).
  - Scan anti-challenge-déguisé : page < 8 Ko à marqueurs CF servie
    avec status 200 = bloc/challenge (les vraies pages font 40-600 Ko).
  - _dump_block_once : la PREMIÈRE page bloc/challenge est sauvée
    (debug_block_*.html) et loguée (300 premiers octets) → le prochain
    run CI montrera EXACTEMENT ce que le runner reçoit.
  - find_site_url : toute réponse non valide est expliquée (trop petite
    / marqueurs CF / sans identité anime-sama) + dumpée.
  - PROXY_URL (env) : route toutes les sessions via un proxy → le
    contournement fiable quand l'IP du runner est pré-flaggée.

V2.16 — Fix « Aucun domaine Anime-Sama accessible » après redesign oct. 2026 :
  - Détection de domaine design-INDÉPENDANTE : on ne compte plus
    'class="card-title"' (marqueur disparu avec le redesign) mais on valide
    que la page répond, n'est pas un challenge Cloudflare, et s'identifie
    comme anime-sama (nom du site / liens /catalogue/).
  - Domaine canonique résolu via l'URL FINALE après redirection (les
    miroirs .si/.tv/.org redirigent vers .to) → URLs stables → anime_id
    stables, quel que soit le domaine qui répond.
  - Domaines DNS-morts (.eu) détectés → skip immédiat, zéro retry.
  - parse_catalogue_page : fallback générique si les classes strictes
    (catalog-card/card-title) disparaissent + dump debug_catalogue_*.html
    pour adapter les sélecteurs depuis l'artefact CI.
  - Garde anti-corruption : si le redesign casse la détection de saisons,
    les saisons précédentes du state sont CONSERVÉES (jamais écrasées par
    des données vides).
  - Fix faux succès : échec → exit 1 + push de state.json seul (jamais
    d'une DB partielle). run_scrape/CI voient enfin l'échec.

V2.15 — Stable anime_id via hash MD5 de l'URL.
  - anime_id = int.from_bytes(md5(url).digest()[:4], 'big')
  - Avant : compteur séquentiel (next_anime_id) → IDs instables entre runs
  - Maintenant : même URL → même anime_id à JAMAIS, peu importe l'ordre de scrap
  - Les données user (continue_watching, favoris, downloads, progress) restent
    valides à travers tous les refresh DB
  - La table `discover` n'est plus remplie par ce script — l'app la hardcode
    et résout par titre au runtime (voir AnimeDao.getDiscover)

Compatibilité avec DB existante :
  - Les anciens anime_id (1, 2, 3...) ne matcheront plus les nouveaux.
  - C'est attendu : les données user_data.db anciennes deviennent invalides.
  - L'utilisateur peut les clearer manuellement (croix sur "Continue Watching",
    bouton "Supprimer tous les favoris" dans Settings si dispo).
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata
from ast import literal_eval
from collections import Counter
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlparse

import cloudscraper
from bs4 import BeautifulSoup
from tqdm.auto import tqdm
from huggingface_hub import HfApi, hf_hub_download, whoami
from huggingface_hub.utils import EntryNotFoundError, RepositoryNotFoundError

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("cloudscraper").setLevel(logging.WARNING)
log = logging.getLogger("scrap")

# V2.17 — pacing anti-ban réglable par variables d'environnement :
#   SAMA_DELAY    délai de base entre 2 requêtes d'un même worker (s)
#   SAMA_POOL     nb de sessions parallèles (2 × 0,8 s ≈ 2,5 req/s max)
#   SAMA_COOLDOWN pause unique appliquée au 1er firewall CF détecté (s)
#   PROXY_URL     proxy HTTP(S) ex "http://user:pass@host:port" — contourne
#                 définitivement l'IP-flag des runners Actions si fourni
REQUEST_DELAY = float(os.environ.get("SAMA_DELAY", "0.8"))
CF_BAN_COOLDOWN = int(os.environ.get("SAMA_COOLDOWN", "60"))
PROXY_URL = os.environ.get("PROXY_URL", "").strip()

# V2.24-F1 — deadline du run : la boucle de scraping s'arrête PROPREMENT
# avant la fin du budget temps job (GH Actions cap 360 min par défaut) pour
# que l'écriture DB + le push aient TOUJOURS lieu. 0 = pas de deadline.
DEADLINE_MINUTES = int(os.environ.get("SAMA_DEADLINE_MINUTES", "280"))
# V2.24-F2 — quarantaine des fiches 0 saison récidivistes :
#   SAMA_ZERO_STRIKES    échecs consécutifs (re-scrape sans saison) avant
#                        quarantaine (films/manga sans saisons légitimes)
#   SAMA_QUARANTINE_DAYS durée de mise au placard (re-test quand même)
ZERO_STRIKES = int(os.environ.get("SAMA_ZERO_STRIKES", "3"))
QUARANTINE_DAYS = int(os.environ.get("SAMA_QUARANTINE_DAYS", "14"))

# V2.17 — marqueurs CF recherchés dans les PETITES pages (< 8 Ko) servies
# avec status 200 (les vraies pages anime-sama font 40-600 Ko ; les pages
# de bloc CF font 4-6 Ko et les challenges 8-20 Ko selon la version).
RE_CF_SMALL = re.compile(
    r"challenge-platform|cf_chl_[a-z_]*|cf-turnstile|cf-browser-verification"
    r"|just a moment|attention required|you have been blocked"
    r"|error code: ?\d{4}|checking your browser|verifying you are human",
    re.IGNORECASE,
)

SCHEMA = """
CREATE TABLE anime (
    anime_id             INTEGER PRIMARY KEY,
    title                TEXT NOT NULL,
    title_normalized     TEXT NOT NULL,
    original_title       TEXT,
    alternative_titles   TEXT,
    description          TEXT,
    image                TEXT,
    image_url            TEXT,
    year                 INTEGER,
    status               TEXT,
    rating               REAL,
    featured             INTEGER DEFAULT 0,
    has_episodes         INTEGER DEFAULT 0,
    seasons_fetched      INTEGER DEFAULT 0,
    languages            TEXT,
    raw_json             TEXT NOT NULL
);
CREATE TABLE genre (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT UNIQUE NOT NULL,
    name_normalized  TEXT UNIQUE NOT NULL
);
CREATE TABLE anime_genre (
    anime_id  INTEGER NOT NULL,
    genre_id  INTEGER NOT NULL,
    PRIMARY KEY (anime_id, genre_id),
    FOREIGN KEY (anime_id) REFERENCES anime(anime_id),
    FOREIGN KEY (genre_id) REFERENCES genre(id)
);
CREATE TABLE season (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    anime_id      INTEGER NOT NULL,
    season_number INTEGER NOT NULL,
    name          TEXT,
    UNIQUE (anime_id, season_number, name),
    FOREIGN KEY (anime_id) REFERENCES anime(anime_id)
);
CREATE TABLE episode (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    season_id      INTEGER NOT NULL,
    episode_number INTEGER NOT NULL,
    title          TEXT,
    description    TEXT,
    duration       TEXT,
    languages      TEXT,
    UNIQUE (season_id, episode_number),
    FOREIGN KEY (season_id) REFERENCES season(id)
);
CREATE TABLE episode_url (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL,
    language     TEXT NOT NULL,
    url          TEXT NOT NULL,
    url_position INTEGER NOT NULL,
    host         TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES episode(id)
);
CREATE TABLE discover (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    position     INTEGER NOT NULL,
    anime_id     INTEGER,
    title        TEXT,
    description  TEXT,
    image        TEXT,
    rating       REAL,
    has_episodes INTEGER DEFAULT 0,
    raw_json     TEXT NOT NULL
);
CREATE INDEX idx_anime_title_norm    ON anime(title_normalized);
CREATE INDEX idx_anime_year          ON anime(year);
CREATE INDEX idx_anime_rating        ON anime(rating);
CREATE INDEX idx_anime_has_episodes  ON anime(has_episodes);
CREATE INDEX idx_genre_name_norm     ON genre(name_normalized);
CREATE INDEX idx_anime_genre_genre   ON anime_genre(genre_id);
CREATE INDEX idx_anime_genre_anime   ON anime_genre(anime_id);
CREATE INDEX idx_season_anime        ON season(anime_id);
CREATE INDEX idx_episode_season      ON episode(season_id);
CREATE INDEX idx_episode_url_ep      ON episode_url(episode_id);
CREATE INDEX idx_episode_url_host    ON episode_url(host);
CREATE INDEX idx_episode_url_lang    ON episode_url(episode_id, language);
"""

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# V2.20 — ordre = fiabilité MESURÉE (déc. 2026) : .tv est le canonique réel
# (les fiches /catalogue/<slug>/ répondent dessus), .si/.org redirigent vers
# la home de .tv (piège : ils « répondent » mais ne servent pas les fiches),
# .to = redirect home, .fr = DNS-mort, .eu = DNS-mort.
# find_site_url valide chaque domaine avec un CANARY (identité fiche) — un
# domaine qui répond mais ne sert pas les fiches est rejeté.
DOMAIN_LIST = [
    "https://anime-sama.tv/",
    "https://anime-sama.si/",
    "https://anime-sama.org/",
]

# V2.20 — fiches canary pour le test d'identité des domaines : des fiches
# STABLES (existantes depuis des années, présentes dans le state avec des
# épisodes). Un domaine vivant doit servir ces fiches avec leur contenu.
CANARY_SLUGS = ["naruto-shippuden", "one-piece"]


def _looks_like_anime_page(html: str, slug: str) -> bool:
    """V2.20 — vrai si `html` est bien la FICHE <slug> (pas la home, pas un
    challenge). Design-indépendant :
      - page anime-sama vivante (_page_alive),
      - le slug demandé apparaît dans la page (title/canonical/contenu),
      - la page contient un marqueur de fiche (panneau*/lien saison/film) —
        la HOME ne contient jamais /saison- ni panneau.
    """
    if not _page_alive(html):
        return False
    low = html.lower()
    if slug not in low:
        return False
    return bool(re.search(
        r'panneau(?:anime|film)|/saison-\d|/film/|"saison|\bsaison \d', low))


def canonical_host() -> str:
    """Host canonique attendu (V2.20) — sert à la migration du state."""
    return urlparse(DOMAIN_LIST[0]).netloc  # anime-sama.tv

# Marqueurs des designs 2024-2025 (cards du catalogue). Utilisés uniquement
# pour l'observabilité (log + dump debug) — plus pour la décision de vie/mort.
# as-carte-oeuvre / as-drapeau = design 2025 (dumps du run du 2026-11-28).
CARD_MARKERS = ['class="card-title"', "catalog-card", "card-base",
                "as-carte-oeuvre", "as-drapeau"]


# ==================================================================
# V2.15 — Stable anime_id via hash MD5 de l'URL
# V2.15.4 — Masque 0x7FFFFFFF pour garantir un ID dans la plage Int signé
#           Java/Kotlin (max 2^31 - 1 = 2 147 483 647). Avant ce masque,
#           ~50% des anime_id dépassaient Int.MAX_VALUE et causaient un
#           overflow silencieux côté app → "Anime non trouvé".
# ==================================================================
def stable_anime_id(url: str) -> int:
    """
    Calcule un anime_id déterministe à partir de l'URL source.

    - 4 premiers octets du MD5 de l'URL normalisée (sans trailing slash)
    - V2.15.4 : masque `& 0x7FFFFFFF` → 31 bits, IDs entre 0 et 2^31-1
      (tient dans un Int signé Java/Kotlin, évite l'overflow côté app)
    - Même URL → même ID, peu importe l'ordre de scrap ou l'état du state
    - Collisions : négligeables avec 31 bits pour ~1300 animes
      (proba ~ 1e-7 d'avoir une collision avec 1300 entrées sur 2e9 espace)
    """
    if not url:
        return 0
    # Normaliser l'URL : strip trailing slash, lowercase le host
    norm_url = url.rstrip("/").strip()
    try:
        parsed = urlparse(norm_url)
        if parsed.netloc:
            norm_url = f"{parsed.scheme}://{parsed.netloc.lower()}{parsed.path}"
            if parsed.query:
                norm_url += f"?{parsed.query}"
    except Exception:
        pass

    digest = hashlib.md5(norm_url.encode("utf-8")).digest()
    # V2.15.4 : & 0x7FFFFFFF → garantit un ID positif dans la plage Int Java
    anime_id = int.from_bytes(digest[:4], "big") & 0x7FFFFFFF
    # Éviter l'ID 0 (réservé pour "non trouvé")
    if anime_id == 0:
        anime_id = 1
    return anime_id


def normalize(s: str) -> str:
    if not s:
        return ""
    s = s.lower().strip()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s


def extract_host(url: str) -> str:
    if not url:
        return "unknown"
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        return "unknown"
    if "vidmoly" in host:        return "vidmoly"
    if "sendvid" in host:        return "sendvid"
    if "sibnet" in host:         return "sibnet"
    if "vk.com" in host:         return "vk"
    if "doodstream" in host or "dood." in host: return "doodstream"
    if "streamtape" in host:     return "streamtape"
    if "streamwish" in host or "streamz" in host: return "streamwish"
    if "smoothpre" in host or "vidhide" in host: return "streamwish"
    if "mega.nz" in host or "mega.co.nz" in host: return "mega"
    if "youtube" in host:        return "youtube"
    if "tune" in host or "hydrax" in host: return "hydrax"
    if "uqload" in host:         return "uqload"
    # v2.6 — nouveaux hosts anime-sama (2025) : embeds "modernes"
    if "ansembed" in host:       return "ansembed"
    if "embed4me" in host:       return "embed4me"
    if "oneupload" in host:      return "oneupload"
    if "movearnpre" in host:     return "movearnpre"
    if "myvi" in host:           return "myvi"
    return host or "unknown"


# Ordre de lecture des lecteurs, demandé par l'utilisateur (2025-09-26) :
#   1. ansembed   (le remplaçant de vidmoly — même format d'embed)
#   2. embed4me
#   3. sibnet
#   4. sendvid
# Tout le reste suit en conservant son ordre d'origine (tri stable).
PLAYER_PRIORITY = ["ansembed", "embed4me", "sibnet", "sendvid"]


def player_sort_key(item: dict) -> int:
    """Clé de tri d'une URL player selon PLAYER_PRIORITY (matching par contient)."""
    h = item.get("host", "")
    for i, p in enumerate(PLAYER_PRIORITY):
        if p in h:
            return i
    return len(PLAYER_PRIORITY)


def fix_image_url(url: str) -> str:
    if not url:
        return url
    # 1) CDN statically.io -> raw.githubusercontent (ancien comportement)
    url = url.replace(
        "cdn.statically.io/gh/Anime-Sama/IMG/img",
        "raw.githubusercontent.com/Anime-Sama/IMG/img",
    )
    # 2) v2.6 — le catalogue anime-sama sert maintenant des THUMBNAILS basse
    #    résolution dans ses cards : /contenu/thumb/<slug>.webp (~5-45 Ko).
    #    Le poster pleine résolution existe dans le même repo GitHub :
    #    /contenu/<slug>.jpg (~100 Ko - 1.6 Mo). On réécrit vers le poster
    #    pour que les cards de l'app affichent la qualité d'origine.
    #    (Vérifié le 2025-09-26 : 25/25 posters HD présents sur échantillon)
    url = re.sub(
        r"/contenu/thumb/([^/]+)\.webp$",
        r"/contenu/\1.jpg",
        url,
    )
    return url


def remove_some_js_comments(string: str) -> str:
    string = re.sub(r"\/\*[\W\w]*?\*\/", "", string)
    return re.sub(r"<!--[\W\w]*?-->", "", string)


def split_and_strip(string: str, delimiters) -> list[str]:
    if isinstance(delimiters, str):
        return [part.strip() for part in string.split(delimiters)]
    string_list = [string]
    for delimiter in delimiters:
        string_list = sum((part.split(delimiter) for part in string_list), [])
    return [part.strip() for part in string_list]


class ScraperClient:
    """Pool de sessions cloudscraper pour bypass Cloudflare + parallélisme.

    V2.17 : POOL_SIZE=2 par défaut (env SAMA_POOL) — 4 sessions × 0,3 s
    équivalaient à ~13 req/s, un pattern de bot qui déclenche le firewall
    CF au bout de quelques centaines de requêtes. 2 × 0,8 s ≈ 2,5 req/s.
    PROXY_URL (env) route toutes les sessions via un proxy HTTP/S.
    """

    POOL_SIZE = int(os.environ.get("SAMA_POOL", "2"))

    def __init__(self):
        proxies = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None
        self._sessions = []
        for _ in range(self.POOL_SIZE):
            s = cloudscraper.create_scraper(
                browser={"browser": "chrome", "platform": "windows", "mobile": False}
            )
            if proxies:
                s.proxies = proxies
            self._sessions.append(s)
        self._session_idx = 0
        self._session_lock = asyncio.Lock()
        self.req_count = 0
        self._concurrency = asyncio.Semaphore(self.POOL_SIZE)
        self._banned_cooldown_done = False

    async def _get_session(self):
        async with self._session_lock:
            session = self._sessions[self._session_idx]
            self._session_idx = (self._session_idx + 1) % self.POOL_SIZE
            return session

    async def get(self, url: str, *, retry: int = 3,
                  referer: str | None = None,
                  meta: dict | None = None,
                  extra_headers: dict | None = None,
                  session=None) -> str:
        async with self._concurrency:
            last_status: int | None = None
            for attempt in range(retry):
                # V2.17 — jitter ±30 % : plus humain qu'un délai fixe
                await asyncio.sleep(REQUEST_DELAY * random.uniform(0.7, 1.3))
                try:
                    # V2.23 — session épinglable (affinité page→API : le jeton
                    # lien.php est présumé lié à la session PHP qui a servi la
                    # page ; le fork, mono-session, le fait naturellement)
                    sess = session if session is not None else await self._get_session()
                    if meta is not None:
                        meta["session"] = sess
                    headers = {
                        "User-Agent": USER_AGENT,
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
                    }
                    # V2.17 — Referer/Sec-Fetch sur les assets (.js) : le diag
                    # Codespace montre episodes.js → 403 firewall sans Referer
                    # (le HTML passe). Mimique navigateur minimale.
                    if referer:
                        headers["Referer"] = referer
                        headers["Sec-Fetch-Site"] = "same-origin"
                        if ".js" in url:
                            headers["Sec-Fetch-Dest"] = "script"
                            headers["Sec-Fetch-Mode"] = "no-cors"
                    if extra_headers:
                        headers.update(extra_headers)
                    resp = await asyncio.to_thread(
                        sess.get,
                        url,
                        headers=headers,
                        timeout=30,
                    )
                    self.req_count += 1
                    last_status = resp.status_code
                    # V2.20 — expose l'URL FINALE (après redirects HTTP) :
                    # permet à l'appelant de détecter le piège redirect-home
                    if meta is not None:
                        try:
                            meta["final_url"] = str(resp.url)
                        except Exception:
                            pass
                    if resp.status_code in (429, 500, 502, 503, 504):
                        wait = 2 ** attempt + random.uniform(0, 1)
                        log.warning("HTTP %d sur %s — retry dans %.1fs", resp.status_code, url, wait)
                        await asyncio.sleep(wait)
                        continue
                    text = resp.text
                    title_match = re.search(r"<title>([^<]+)</title>", text[:6000], re.IGNORECASE)
                    title = title_match.group(1).lower() if title_match else ""
                    # V2.17 — CF sert parfois challenge/bloc AVEC status 200.
                    # Une vraie page anime-sama fait 40-600 Ko : une page < 8 Ko
                    # à marqueurs CF est un bloc/challenge déguisé, même title OK.
                    small = text[:8000].lower() if len(text) < 8000 else ""
                    soft_challenge = ("just a moment" in title
                                      or "challenge-platform" in small
                                      or "cf_chl_" in small
                                      or "cf-turnstile" in small
                                      or "checking your browser" in small
                                      or "verifying you are human" in small)
                    hard_block = ("attention required" in title
                                  or "error code:" in title
                                  or "you have been blocked" in small)
                    # V2.17 — firewall DUR ("Attention Required", error 1020) :
                    # IP bannie, PAS un challenge résolvable → cooldown unique
                    # (un ban par taux peut retomber) puis skip immédiat.
                    if hard_block:
                        _dump_block_once(text, url)
                        if not self._banned_cooldown_done:
                            self._banned_cooldown_done = True
                            log.error("🔥 Firewall CF (IP bannie) sur %s — "
                                      "cooldown unique %ds puis reprise (IP Actions "
                                      "souvent pré-flaggée ; PROXY_URL propre = "
                                      "contournement fiable)", url, CF_BAN_COOLDOWN)
                            await asyncio.sleep(CF_BAN_COOLDOWN)
                            continue
                        log.error("Firewall CF persistant sur %s — skip "
                                  "(retry même IP inutile, le fallback "
                                  "expérimental escaladera)", url)
                        return ""
                    if soft_challenge:
                        _dump_block_once(text, url)
                        wait = 5 + attempt * 5
                        log.warning("Challenge Cloudflare sur %s — retry dans %ds", url, wait)
                        await asyncio.sleep(wait)
                        continue
                    if ".js" in url:
                        if len(text) < 30 and "eps" not in text:
                            await asyncio.sleep(2)
                            continue
                    else:
                        if len(text) < 100 and "Page introuvable" not in text:
                            await asyncio.sleep(2)
                            continue
                    return text
                except Exception as e:
                    # V2.16 — échec DNS = déterministe (domaine mort) : retry
                    # inutile (economisait ~13 s/run sur .eu, 3 retries × backoff)
                    msg = str(e).lower()
                    if ("name or service not known" in msg
                            or "getaddrinfo failed" in msg
                            or "nodename nor servname" in msg
                            or "no address associated" in msg):
                        host = urlparse(url).netloc or url
                        log.error("DNS introuvable pour %s — domaine mort, skip", host)
                        return ""
                    wait = 2 ** attempt + random.uniform(0, 1)
                    log.warning("Erreur réseau sur %s: %s — retry dans %.1fs", url, e, wait)
                    await asyncio.sleep(wait)
            log.error("Échec définitif après %d retries (dernier statut HTTP %s) : %s",
                      retry, last_status if last_status is not None else "n/a", url)
            return ""

    async def get_raw(self, url: str, *, referer: str | None = None,
                      extra_headers: dict | None = None,
                      session=None,
                      allow_redirects: bool = False) -> tuple[int | None, str]:
        """V2.23 — UNE requête brute pour les endpoints API (lien.php).

        Retourne (statut HTTP, corps) sans retries ni heuristiques anti-CF :
        l'appelant voit le VRAI statut et décide (le get() historique
        retentait en silence sur « corps < 100 o », rendant un 403 API
        indistinguable d'une panne réseau). Pacing + sémaphore conservés.
        """
        async with self._concurrency:
            await asyncio.sleep(REQUEST_DELAY * random.uniform(0.7, 1.3))
            try:
                sess = session if session is not None else await self._get_session()
                headers = {
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
                }
                if referer:
                    headers["Referer"] = referer
                    headers["Sec-Fetch-Site"] = "same-origin"
                if extra_headers:
                    headers.update(extra_headers)
                resp = await asyncio.to_thread(
                    sess.get, url, headers=headers, timeout=30,
                    allow_redirects=allow_redirects,
                )
                self.req_count += 1
                return resp.status_code, resp.text
            except Exception as e:
                log.warning("get_raw %s : %s", url, e)
                return None, ""

    def close(self):
        for session in self._sessions:
            try:
                session.close()
            except Exception:
                pass

    async def get_with_meta(self, url: str, *, retry: int = 3,
                            referer: str | None = None) -> tuple[str, str]:
        """V2.20 — comme get() mais retourne (text, url_finale_effective).

        L'URL finale permet de détecter le PIÈGE REDIRECT-HOME : une fiche
        /catalogue/<slug>/ dont la réponse finale a changé de chemin
        (ex. .to → home .tv) est une fiche morte/indisponible — le contenu
        reçu ne correspond PAS à la fiche demandée.
        Aucune requête supplémentaire : get() expose resp.url via meta.
        """
        meta: dict = {}
        text = await self.get(url, retry=retry, referer=referer, meta=meta)
        return text, meta.get("final_url", "")


# ------------------------------------------------------------------
# V2.16 — Détection de domaine design-indépendante
# ------------------------------------------------------------------
def _is_cf_challenge(text: str) -> bool:
    """V2.18 — challenge CF UNIQUEMENT si page petite (< 8 Ko) ou titre CF.

    V2.16 appliquait les marqueurs à la PAGE ENTIÈRE : or CF injecte désormais
    <script src="/cdn-cgi/challenge-platform/..."> dans TOUTES les pages
    servies (Bot Fight Mode / challenge déjà résolu) → le marqueur apparaît
    dans les vraies pages 200 de 300-600 Ko et _page_alive les rejetait
    (run du 2026-11-28 : la page rejetée portait le vrai titre
    « Catalogue | Anime-Sama » + 48 cartes as-carte-* → faux positif).
    Règle alignée sur ScraperClient.get (V2.17) : marqueurs structurels
    (challenge-platform, cf_chl_, cf-turnstile...) = challenge UNIQUEMENT si
    page < 8 Ko (les vraies pages font 40-600 Ko, les pages CF 4-20 Ko) ;
    les titres de challenge (« Just a moment », « Attention Required »)
    restent disqualifiants quelle que soit la taille.
    """
    if not text:
        return False
    t = text[:8000].lower()
    if "just a moment" in t or "attention required" in t:
        return True
    if len(text) >= 8000:
        return False
    return ("challenge-platform" in t or "cf_chl_" in t
            or "cf-turnstile" in t or "cf-browser-verification" in t
            or "checking your browser" in t
            or "verifying you are human" in t)


def _page_alive(html: str) -> bool:
    """Vrai si `html` est une vraie page anime-sama, INDÉPENDAMMENT du design.

    L'ancien test comptait 'class=\"card-title\"' : le redesign d'oct. 2026 a
    fait disparaître ce marqueur de la page /catalogue/?search= → tous les
    domaines semblaient morts alors que le site répondait parfaitement
    (logs du 2026-10-28 : chaque domaine répond en ~1 s, zéro challenge CF,
    mais 0 marqueur → « Aucun domaine accessible »).

    Nouveau critère : page non vide (> 3 Ko), pas un challenge Cloudflare,
    et identifiable comme anime-sama (nom du site ou liens /catalogue/).
    """
    if not html or len(html) < 3000:
        return False
    if _is_cf_challenge(html):
        return False
    low = html.lower()
    return ("anime-sama" in low) or ("/catalogue/" in low)


def _dump_debug_html(html: str, tag: str):
    """Sauve un échantillon HTML + résumé des classes CSS présentes.

    Objectif : si le design re-change, le prochain run CI produit un artefact
    debug_catalogue_<host>.html + la liste des classes les plus fréquentes
    directement dans les logs → on adapte parse_catalogue_page sans deviner.
    """
    try:
        fn = f"debug_catalogue_{tag}.html"
        with open(fn, "w", encoding="utf-8", errors="replace") as f:
            f.write(html[:300_000])
        title_m = re.search(r"<title>([^<]+)</title>", html, re.IGNORECASE)
        classes: dict[str, int] = {}
        for m in re.findall(r'class="([^"]{2,120})"', html):
            for cl in m.split():
                if len(cl) > 40:   # hash/hash-classes tailwind → bruit
                    continue
                classes[cl] = classes.get(cl, 0) + 1
        top = sorted(classes.items(), key=lambda kv: -kv[1])[:25]
        log.warning("  DEBUG title=%r", title_m.group(1) if title_m else "(aucun)")
        log.warning("  DEBUG classes les plus fréquentes : %s",
                    ", ".join(f"{c}({n})" for c, n in top))
        log.warning("  → échantillon sauvé : %s (adapter parse_catalogue_page "
                    "si les sélecteurs stricts ne trouvent plus rien)", fn)
    except Exception:
        pass


_BLOCK_DUMPED = False


def _dump_block_once(text: str, url: str):
    """V2.17 — sauve UNE fois la première page bloc/challenge CF rencontrée.

    Objectif : le prochain run CI montre dans ses logs (300 premiers octets)
    et en artefact (debug_block_*.html) EXACTEMENT ce que l'IP du runner
    reçoit — plus jamais de « inaccessible » sans preuve. Le diagnostic
    Codespace a montré le bloc dur type : title "Attention Required! |
    Cloudflare", ~4,5 Ko, "error code: 1010/1020".
    """
    global _BLOCK_DUMPED
    if _BLOCK_DUMPED or not text:
        return
    _BLOCK_DUMPED = True
    try:
        host = (urlparse(url).netloc or "site").replace(".", "_")
        fn = f"debug_block_{host}.html"
        with open(fn, "w", encoding="utf-8", errors="replace") as f:
            f.write(text[:200_000])
        log.error("🔥 PAGE CF CAPTURÉE → %s | head: %r",
                  fn, text[:300].replace("\n", " "))
    except Exception:
        pass


def _resolve_canonical(client, test_url: str, fallback: str) -> str:
    """Suit la redirection du test et retourne l'ORIGINE finale.

    Les miroirs .si/.tv/.org redirigent /catalogue/?search= vers .to :
    scraper depuis l'origine finale garantit des URLs identiques quel que
    soit le domaine qui a répondu → anime_id stables (hash MD5 de l'URL).
    Sans ça, un run via .si générerait des IDs différents de tous les
    précédents → catalogue entier « nouveau » côté app.
    """
    try:
        resp = client._sessions[0].get(test_url, allow_redirects=True, timeout=30)
        u = str(resp.url)
        p = urlparse(u)
        if p.netloc:
            return f"{p.scheme}://{p.netloc}/"
    except Exception as e:
        log.warning("Résolution canonique impossible (%s: %s) — usage de %s",
                    type(e).__name__, e, fallback)
    return fallback


async def find_site_url(client: ScraperClient) -> str | None:
    """V2.20 — trouve un domaine vivant par CANARY : la fiche de contrôle
    doit être servie avec SON contenu (slug présent + marqueur fiche).

    Pourquoi ce changement : un domaine qui répond 200 mais ne sert que la
    HOME (ex. .to fin 2026 : redirect /catalogue/... → home .tv) passe le
    test V2.16 (page anime-sama vivante) et fait tout le run sur une page
    fausse : catalogue = 48 fiches de la home, pages fiche = 0 saisons.
    Le canary fiche rejette ce cas design-indépendamment.
    """
    debug_dumped = False
    log.info("Recherche du domaine actif (canary fiche : %s) ...",
             ", ".join(CANARY_SLUGS))
    for url in DOMAIN_LIST:
        log.info("Test domaine %s ...", url)
        ok_slugs = 0
        dump_done = False
        for slug in CANARY_SLUGS:
            test_url = url + f"catalogue/{slug}/"
            html = await client.get(test_url)
            if _looks_like_anime_page(html, slug):
                ok_slugs += 1
                continue
            if html and not dump_done:
                why = []
                if len(html) < 3000:
                    why.append(f"page trop petite ({len(html)} o)")
                if _is_cf_challenge(html):
                    why.append("marqueurs challenge CF")
                low = html.lower()
                if slug not in low:
                    why.append(f"fiche '{slug}' absente du contenu "
                               "(redirect home ?)")
                elif not re.search(r'panneau(?:anime|film)|/saison-\d|/film/',
                                   low):
                    why.append("page vivante mais sans marqueur de fiche")
                log.warning("  ✗ %s : canary '%s' échoué (%s)", url, slug,
                            " + ".join(why) or "raison inconnue")
                _dump_debug_html(html, urlparse(url).netloc.replace(".", "_")
                                 + "_canary")
                dump_done = True
                debug_dumped = True
        if ok_slugs == len(CANARY_SLUGS):
            log.info("  ✓ Domaine actif : %s (canary %d/%d OK)", url,
                     ok_slugs, len(CANARY_SLUGS))
            return url
        log.warning("  ✗ %s : canary %d/%d — domaine rejeté", url,
                    ok_slugs, len(CANARY_SLUGS))

    # Dernier recours historique (V2.16) : un domaine "vivant" sans canary OK.
    # V2.20 : ce fallback NE DOIT PAS scrapper (piège home) → on abandonne
    # franchement ; le fallback expérimental (curl_cffi/proxys) prendra le
    # relais dans run_scrape avec ses propres canaries.
    if not debug_dumped:
        log.error("Aucun domaine ne sert correctement les fiches canary")
    log.error("Aucun domaine Anime-Sama valide (canary fiches échoués)")
    return None


def parse_catalogue_page(html: str, site_url: str) -> list[dict]:
    results = []
    soup = BeautifulSoup(html, "lxml")
    flag_to_lang = {"JP": "VOSTFR", "FR": "VF", "EN": "VASTFR", "CN": "VCN", "KR": "VKR", "QC": "VQC"}
    flag_png_to_lang = {"jp": "VOSTFR", "fr": "VF", "en": "VASTFR", "cn": "VCN", "kr": "VKR", "qc": "VQC"}

    cards = soup.find_all("div", class_="shrink-0 catalog-card card-base")
    for card in cards:
        link_tag = card.find("a", href=True)
        if not link_tag:
            continue
        url = link_tag["href"]
        if url.startswith("/"):
            url = site_url.rstrip("/") + url
        if not url.endswith("/"):
            url += "/"

        img_tag = card.find("img")
        image_url = img_tag.get("src", "") if img_tag else ""
        name = ""
        title_tag = card.find("h2", class_="card-title")
        if title_tag:
            # V2.20 — unescape : 20 titres stockés avec &quot;/&amp; bruts
            name = unescape(title_tag.get_text(strip=True))
        elif img_tag:
            name = unescape(img_tag.get("alt", "")).strip()

        alt_tag = card.find("p", class_="alternate-titles")
        alt_names_str = unescape(alt_tag.get_text(strip=True)) if alt_tag else ""
        alternative_names = [n.strip() for n in alt_names_str.split(",") if n.strip()] if alt_names_str else []

        genres = []
        for g_tag in card.find_all("span", class_="genre-tag"):
            g = g_tag.get_text(strip=True)
            if g and g != "…":
                genres.append(g)

        categories_str = ""
        info_values = card.find_all("p", class_="info-value")
        if info_values:
            categories_str = info_values[0].get_text(strip=True)
        categories_clean = set()
        for cat in [c.strip() for c in categories_str.split(",") if c.strip()]:
            cl = cat.lower()
            if cl.startswith("anime"):
                categories_clean.add("Anime")
            elif cl.startswith("scan"):
                categories_clean.add("Scans")
            elif cl in ("film", "films"):
                categories_clean.add("Film")
            elif cl.startswith("autre"):
                categories_clean.add("Autres")

        languages = set()
        has_jp = False
        has_fr = False
        for flag_tag in card.find_all("span", class_="lang-flag"):
            flag = (flag_tag.get("title") or "").strip().upper()
            if flag == "JP":
                has_jp = True
            elif flag == "FR":
                has_fr = True
            elif flag in flag_to_lang:
                languages.add(flag_to_lang[flag])
        if not has_jp and not has_fr and not languages:
            for img in card.find_all("img", class_="flag-icon"):
                src = img.get("src", "")
                flag_match = re.search(r"flag_([a-z]+)\.png", src)
                if flag_match:
                    flag = flag_match.group(1).lower()
                    if flag == "jp":
                        has_jp = True
                    elif flag == "fr":
                        has_fr = True
                    elif flag in flag_png_to_lang:
                        languages.add(flag_png_to_lang[flag])
        if has_fr:
            languages.add("VF")
        if has_jp:
            if has_fr:
                languages.add("VOSTFR")
            else:
                languages.add("VJSTFR")

        synopsis = ""
        syn_tag = card.find("div", class_="synopsis-content")
        if syn_tag:
            synopsis = unescape(syn_tag.get_text(strip=True))
        else:
            # V2.22 — template oe- : pas de .synopsis-content ; on accepte
            # tout élément dont la classe parle de synopsis, bouton
            # "Voir plus" exclu (sinon description="Voir plus" en base).
            for cand in card.find_all(
                ["div", "p"], class_=re.compile(r"synopsis", re.IGNORECASE)
            ):
                for b in cand.find_all(["button", "script", "style"]):
                    b.decompose()
                t = unescape(cand.get_text(" ", strip=True)).strip()
                if t and t.lower() != "voir plus":
                    synopsis = t
                    break

        results.append({
            "url": url,
            "image_url": image_url,
            "name": name,
            "alternative_names": alternative_names,
            "genres": genres,
            "categories": categories_clean,
            "languages": languages,
            "synopsis": synopsis,
        })
    if not results:
        # V2.19 — design 2025 (as-carte-*), classes authentiques capturées
        # dans les dumps du run du 2026-11-28 (page servie en 200)
        results = _parse_catalogue_2025(html, site_url)
    if not results:
        # V2.16 — le redesign a pu renommer les classes des cards :
        # on tente l'extraction générique par liens /catalogue/<slug>/
        results = _parse_catalogue_generic(html, site_url)
    return results


def _lang_from_flaglike(text: str) -> str | None:
    """V2.19 — token langue -> libellé DB. 'vostfr' testé AVANT 'vf' AVANT 'fr'
    (les sous-chaînes se recouvrent : 'vostfr' contient 'fr')."""
    t = (text or "").lower()
    if not t:
        return None
    for token, lang in (("vostfr", "VOSTFR"), ("vost", "VOSTFR"),
                        ("vf", "VF"), ("jp", "VOSTFR"), ("fr", "VF"),
                        ("vqc", "VQC"), ("vcn", "VCN"), ("vkr", "VKR"),
                        ("va", "VASTFR")):
        if token in t:
            return lang
    return None


def _parse_catalogue_2025(html: str, site_url: str) -> list[dict]:
    """V2.19 — parser du design 2025 (classes as-carte-* / as-drapeau / as-badge-*).

    Classes authentiques issues des dumps debug_catalogue_* du run du
    2026-11-28 (page /catalogue/ authentique servie en 200 par le runner) :
    as-carte-oeuvre(48), as-carte-lien(48), as-carte-titre(48),
    as-carte-image(48), as-carte-badges(48), as-carte-texte(48),
    as-drapeau(58), as-badge-anime(32), as-badge-webtoon(16).
    Le markup INTERNE des cartes n'est pas observable dans le dump (liste de
    classes seulement) → extraction défensive : nom (as-carte-titre / img
    alt / texte du lien), image (img src|data-src, sinon CDN jsdelivr),
    catégorie (as-badge-anime|webtoon), langues (as-drapeau : title/alt/
    src/texte des descendants). Dégradation silencieuse : 0 carte -> le
    fallback générique prend le relais.
    """
    out: list[dict] = []
    seen: set[str] = set()
    soup = BeautifulSoup(html, "lxml")
    for card in soup.find_all(class_="as-carte-oeuvre"):
        link = card.find("a", class_="as-carte-lien", href=True) \
            or card.find("a", href=True)
        if not link:
            continue
        href = urljoin(site_url, link["href"].strip())
        p = urlparse(href)
        m = re.fullmatch(r"/catalogue/([^/?#]+)", p.path.rstrip("/"))
        if not m:
            continue
        slug = m.group(1)
        if not slug or slug.lower() in ("page", "search"):
            continue
        url = f"{p.scheme}://{p.netloc}/catalogue/{slug}/"
        if url in seen:
            continue
        seen.add(url)

        name = ""
        title_tag = card.find(class_="as-carte-titre")
        if title_tag:
            name = title_tag.get_text(strip=True)
        img = None
        if not name:
            img = card.find("img")
            if img:
                name = (img.get("alt") or img.get("title") or "").strip()
        if not name:
            name = link.get_text(strip=True)
        if not name:
            name = slug.replace("-", " ").title()

        image_url = ""
        img_zone = card.find(class_="as-carte-image") or card
        img = img_zone.find("img")
        if img:
            image_url = img.get("src") or img.get("data-src") or ""
            if image_url:
                image_url = urljoin(site_url, image_url)
        if not image_url:
            image_url = (f"https://cdn.jsdelivr.net/gh/Anime-Sama/IMG@img"
                         f"/contenu/{slug}.jpg")

        categories_clean = set()
        if card.find(class_="as-badge-webtoon"):
            categories_clean.add("Webtoon")
        elif card.find(class_="as-badge-anime"):
            categories_clean.add("Anime")

        languages = set()
        for flag in card.find_all(class_="as-drapeau"):
            img_el = flag if flag.name == "img" else flag.find("img")
            candidates = [flag.get("title", ""), flag.get("alt", ""),
                          flag.get_text(strip=True)]
            if img_el:
                candidates += [img_el.get("title", ""), img_el.get("alt", ""),
                               img_el.get("src", ""), img_el.get("data-src", "")]
            for cand in candidates:
                lang = _lang_from_flaglike(cand)
                if lang:
                    languages.add(lang)
                    break

        out.append({
            "url": url,
            "image_url": image_url,
            "name": name,
            "alternative_names": [],
            "genres": [],
            "categories": categories_clean,
            "languages": languages,
            "synopsis": "",
        })
    return out


def _parse_catalogue_generic(html: str, site_url: str) -> list[dict]:
    """V2.16 — fallback générique si les classes strictes ont disparu.

    Extrait tous les liens /catalogue/<slug>/ de la page (structure d'URL
    stable du site, indépendante du design) et reconstruit des fiches
    minimales : nom (img alt / h2 / h3 / texte / slug) et image (src de la
    card, sinon reconstruction via le CDN jsdelivr utilisé partout :
    cdn.jsdelivr.net/gh/Anime-Sama/IMG@img/contenu/<slug>.jpg).

    Limites assumées : genres/langues/synopsis/catégories vides — les fiches
    seront enrichies au prochain scrap avec les bons sélecteurs. Mieux vaut
    un catalogue sans genres qu'un run entièrement mort.
    """
    out: list[dict] = []
    seen: set[str] = set()
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = urljoin(site_url, a["href"].strip())
        p = urlparse(href)
        # rstrip("/") : les liens du site sont de la forme /catalogue/<slug>/
        m = re.fullmatch(r"/catalogue/([^/?#]+)", p.path.rstrip("/"))
        if not m:
            continue
        slug = m.group(1)
        if not slug or slug.lower() in ("page", "search"):
            continue
        url = f"{p.scheme}://{p.netloc}/catalogue/{slug}/"
        if url in seen:
            continue
        seen.add(url)

        name = ""
        img = a.find("img")
        if img:
            name = (img.get("alt") or "").strip()
        if not name:
            h = a.find(["h2", "h3", "p"])
            if h:
                name = h.get_text(strip=True)
        if not name:
            name = a.get_text(strip=True)
        if not name:
            name = slug.replace("-", " ").title()

        image_url = (img.get("src") or "").strip() if img else ""
        if not image_url:
            image_url = f"https://cdn.jsdelivr.net/gh/Anime-Sama/IMG@img/contenu/{slug}.jpg"

        out.append({
            "url": url,
            "image_url": image_url,
            "name": name,
            "alternative_names": [],
            "genres": [],
            "categories": set(),   # inconnues → le filtre Anime/Film les garde
            "languages": set(),
            "synopsis": "",
        })
    if out:
        log.warning("parse_catalogue_page : 0 carte via sélecteurs stricts → "
                    "fallback générique : %d fiches (genres/catégories vides, "
                    "adapter les sélecteurs via debug_catalogue_*.html)", len(out))
    return out


# =====================================================================
# V2.25 — Route AJAX du catalogue : /catalogue/fragment.php
# =====================================================================
_FRAG_PER_PAGE = 48   # observé sur le site (fork : (total + 47) // 48)
_FRAG_MAX_PAGES = 400  # garde-fou anti-boucle (~1 850 fiches → 39 pages)
# V2.26 — valeurs de type portées par les badges .as-badge (fork : Type =
# Literal["Anime", "Film", "Scans", "Webtoon", "Autres"]) ; les autres textes
# de badge (langues VF/VOSTFR…) sont ignorés pour ne pas corrompre le type.
_FRAG_TYPE_BADGES = {"anime", "film", "scans", "scan", "webtoon", "autres", "manga"}


def _parse_fragment_cards(liste_html: str, site_url: str) -> list[dict]:
    """Parse la grille HTML « liste » renvoyée par fragment.php.

    Les cartes du fragment peuvent porter leurs données en attributs
    (data-nom/data-url/data-img, markup compact .as-carte) OU reprendre
    le markup des pages catalogue historiques : on tente les attributs
    puis on délègue à parse_catalogue_page (cascade 2024 → 2025 → générique).
    """
    soup = BeautifulSoup(liste_html, "lxml")
    results: list[dict] = []
    for card in soup.select(".as-carte[data-url]"):
        link = (card.get("data-url") or "").strip()
        if not link:
            continue
        url = urljoin(site_url, link)
        if not url.endswith("/"):
            url += "/"
        name = unescape((card.get("data-nom") or card.get_text(strip=True) or "").strip())
        image_url = urljoin(site_url, (card.get("data-img") or "").strip())
        # V2.26 — TYPES DE CARTE (anti-fuite scans) : le thème porte le type
        # dans des badges .as-badge (« Anime », « Film », « Scans »,
        # « Webtoon », « Autres » — fork top_level.py : badges → types, défaut
        # « Anime » si aucun badge). V2.25 ignorait ces badges et posait
        # categories=set() → le filtre scans/webtoons de
        # _fetch_catalogue_fragment (cats & {"Anime","Film"}) n'excluait
        # RIEN : ~774 fiches scans seraient entrées au state puis en DB
        # (l'entrée 0 saison est écrite telle quelle dans la DB).
        # Fix : badges lus ; sans badge, heuristique sur le slug d'URL
        # (-scan…, /scans/, webtoon) → « Scans » ; sinon « Anime » (fork).
        cats: set[str] = set()
        for el in card.find_all(class_=True):
            cls = el.get("class") or []
            if any(c.startswith("as-badge") for c in cls):
                t = (el.get_text(strip=True) or "").strip()
                if t.lower() in _FRAG_TYPE_BADGES:
                    cats.add(t.lower())
        if not cats:
            if re.search(r"-scan(?:/|$)|/scans?/|webtoon", url.lower()):
                cats = {"scans"}      # sera filtré par la règle commune
            else:
                cats = {"anime"}      # convention du fork (badge absent)
        results.append({
            "url": url,
            "image_url": image_url,
            "name": name,
            "alternative_names": [],
            "genres": [],
            "categories": {c.title() for c in cats},
            "languages": set(),
            "synopsis": "",
        })
    if results:
        return results
    return parse_catalogue_page(liste_html, site_url)


async def _fragment_page(
    client: ScraperClient, site_url: str, page: int,
) -> dict | None:
    """1 requête fragment.php → {"liste": ..., "total": ...}.

    None si la route n'existe plus (redirect home = HTML), renvoie du
    non-JSON (challenge CF), ou une liste vide : c'est le signal de
    bascule vers la pagination HTML legacy.
    """
    raw = await client.get(
        f"{site_url}catalogue/fragment.php?page={page}",
        referer=f"{site_url}catalogue/",
        extra_headers={
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    liste = data.get("liste")
    if not isinstance(liste, str) or not liste.strip():
        return None
    return {"liste": liste, "total": data.get("total")}


async def _fetch_catalogue_fragment(
    client: ScraperClient, site_url: str, max_animes: int | None,
    include_webtoons: bool,
) -> list[dict] | None:
    """Catalogue complet via la route AJAX fragment.php.

    CONTRAT STRICT : retourne None dès qu'un élément ne colle pas
    (total invalide, page illisible, 0 carte) → l'appelant bascule sur la
    pagination HTML legacy sans perte, plutôt que de livrer un catalogue
    tronqué.
    """
    first = await _fragment_page(client, site_url, 1)
    if not first:
        return None
    try:
        total = int(first["total"])
    except (TypeError, ValueError):
        log.warning("V2.25 fragment.php : total absent/non numérique — fallback HTML")
        return None
    if total <= 0:
        return None
    max_pages = min((total + _FRAG_PER_PAGE - 1) // _FRAG_PER_PAGE, _FRAG_MAX_PAGES)
    log.info("V2.25 fragment.php : total=%d → %d pages JSON", total, max_pages)

    all_catalogues: list[dict] = []
    seen_urls: set[str] = set()
    scans_filtered = 0
    for page in range(1, max_pages + 1):
        if max_animes and len(all_catalogues) >= max_animes:
            break
        frag = first if page == 1 else await _fragment_page(client, site_url, page)
        if not frag:
            log.warning("V2.25 fragment.php : page %d illisible — fallback HTML", page)
            return None
        page_entries = _parse_fragment_cards(frag["liste"], site_url)
        if not page_entries:
            log.warning("V2.25 fragment.php : page %d sans carte — fallback HTML", page)
            return None
        for cat in page_entries:
            if cat["url"] in seen_urls:
                continue
            seen_urls.add(cat["url"])
            cats = cat.get("categories", set())
            # Mêmes règles que la boucle legacy (V2.16/V2.20) : cats vide =
            # inconnues → on garde ; filtre webtoons/scans sauf --include-webtoons.
            if not include_webtoons and cats and not (cats & {"Anime", "Film"}):
                scans_filtered += 1
                continue
            all_catalogues.append(cat)
        if page % 10 == 0:
            log.info("V2.25 fragment : %d/%d pages (%d fiches)", page, max_pages, len(all_catalogues))

    if not all_catalogues:
        return None
    log.info("V2.25 fragment.php : %d fiches (%d scans filtrés)", len(all_catalogues), scans_filtered)
    if max_animes:
        all_catalogues = all_catalogues[:max_animes]
    return all_catalogues


async def fetch_all_catalogues(
    client: ScraperClient, site_url: str, max_animes: int | None = None,
    include_webtoons: bool = False,
) -> list[dict]:
    log.info("Récupération du catalogue complet depuis %scatalogue/ ...", site_url)
    # V2.25 — route AJAX JSON d'abord (~40 requêtes légères au lieu de 56
    # pages HTML complètes) ; tout écart → pagination legacy ci-dessous,
    # inchangée. Le catalogue livré ne peut être ni tronqué ni vide.
    fragment_entries = await _fetch_catalogue_fragment(
        client, site_url, max_animes, include_webtoons)
    if fragment_entries is not None:
        return fragment_entries
    log.info("V2.25 : fragment.php indisponible — pagination HTML legacy")
    all_catalogues: list[dict] = []
    seen_urls: set[str] = set()
    page = 1
    scans_filtered = 0
    consecutive_empty = 0  # Sécurité anti-boucle

    while True:
        if max_animes and len(all_catalogues) >= max_animes:
            break
        html = await client.get(f"{site_url}catalogue/?page={page}")
        if not html:
            log.error("Page %d : erreur — arrêt", page)
            break

        soup = BeautifulSoup(html, "lxml")
        empty_marker = soup.find("p", class_="text-white font-bold text-2xl h-96 p-5")
        if empty_marker:
            log.info("Page %d : page vide — fin du catalogue", page)
            break

        page_catalogues = parse_catalogue_page(html, site_url)
        if not page_catalogues:
            log.info("Page %d : 0 animes — fin", page)
            break

        new_count = 0
        new_urls_this_page = 0
        for cat in page_catalogues:
            # Vérifier si l'URL est un doublon
            is_new_url = cat["url"] not in seen_urls
            if is_new_url:
                new_urls_this_page += 1
                seen_urls.add(cat["url"])

            cats = cat.get("categories", set())
            # V2.16 — cats VIDE = catégories inconnues (fallback générique) :
            # on GARDE la fiche au lieu de la jeter (sinon tout le catalogue
            # serait filtré en "scans" après un redesign). On ne filtre que
            # les fiches explicitement classées hors Anime/Film.
            # V2.20 — --include-webtoons : par défaut, les fiches Webtoon/Scans
            # sont filtrées (l'app est un lecteur vidéo) ; l'option les garde.
            if not include_webtoons and cats and not (cats & {"Anime", "Film"}):
                scans_filtered += 1
                continue

            if is_new_url:
                all_catalogues.append(cat)
                new_count += 1

        log.info("Page %d : %d nouveaux (%d total, %d scans filtrés)", page, new_count, len(all_catalogues), scans_filtered)

        # ===== NOUVELLES CONDITIONS D'ARRÊT =====
        # 1) La page ne contenait que des URLs déjà vues → on boucle
        if new_urls_this_page == 0:
            log.info("Page %d : 0 nouvel URL — pagination bouclée, arrêt", page)
            break

        # 2) Sécurité : si on enchaîne 10 pages sans aucun nouvel anime, on stoppe
        if new_count == 0:
            consecutive_empty += 1
            if consecutive_empty >= 10:
                log.info("Page %d : 10 pages consécutives sans nouvel anime — arrêt", page)
                break
        else:
            consecutive_empty = 0
        # ========================================

        page += 1

    if max_animes:
        all_catalogues = all_catalogues[:max_animes]
    log.info("Catalogue : %d animes (%d scans filtrés)", len(all_catalogues), scans_filtered)
    return all_catalogues


LANG_IDS_TO_FETCH = ["vostfr", "vf", "vf1", "vf2", "va", "vcn", "vj", "vkr", "vqc", "vo", "var"]
# V2.24-F4 — langues sondees SYSTEMATIQUEMENT pour chaque saison. Les 7 autres
# (vf1/vf2/vcn/vj/vkr/vo/var) ne sont sondees que si detectees sur la fiche
# (voir _LANG_TOKEN_RE) ou porte par un panneau — 11 sondes/saison dont 7-9
# 404 coutaient ~10 s par saison au run 205 (Miraculous : 88 GET au lieu de 8).
_CORE_PROBE_LANGS = {"vostfr", "vf", "vqc", "va"}
LANG_ID_TO_NAME = {
    "vostfr": "VOSTFR", "vf": "VF", "vf1": "VF", "vf2": "VF",
    "va": "VASTFR", "vcn": "VCN", "vj": "VJSTFR", "vkr": "VKR",
    "vqc": "VQC", "vo": "VO", "var": "VAR",
}


async def fetch_anime_page(client: ScraperClient, url: str) -> tuple[str, str]:
    """V2.20 — retourne (html, url_finale) pour la détection redirect-home."""
    return await client.get_with_meta(url)


# ── V2.21/22 — regex partagées du parseur de saisons multi-couches ──
_SEASON_URL_SUFFIX_RE = re.compile(r"/?(?:vostfr|vf\d*|va|vcn|vj|vkr|vqc|vo|var)/?$")
# V2.24-F4 — version CAPTURANTE du suffixe langue : pour connaitre la langue
# portee par un panneau AVANT le strip (ex. "saison1/vostfr" → "vostfr").
_SEASON_URL_HAS_LANG = re.compile(
    r"(vostfr|vf\d*|va|vcn|vj|vkr|vqc|vo|var)/?$", re.IGNORECASE)
# V2.24-F4 — langues DETECTABLES sur une fiche (précedées de /, - ou " et
# suivies de /, " ou )) : "saison1/vostfr", "film-vostfr", "scan/vf".
# Sert à sonder les langues exotiques réellement présentes sur la fiche
# (vkr/vcn/...) au lieu de les tester toutes (404 quasi certains).
_LANG_TOKEN_RE = re.compile(
    r'[/\-"](vostfr|vf\d*|va|vcn|vj|vkr|vqc|vo|var)[/"]', re.IGNORECASE)
_PANNEAU_RE = re.compile(
    r"(panneau\w*)\s*\(\s*([\"'])(.*?)\2\s*,\s*([\"'])(.*?)\4\s*\)"
)

# ── V2.22 — mécanisme d'épisodes « bdd » du nouveau template oe- ──
# <script data-source="bdd"> var epsJeton="..."; var eps1=[...];
# Valeurs : URL directe https://... OU référence "lien:<id>" résolue via
# GET /api/lien.php?j=<epsJeton>&l=<id> (référence : fork anime-sama_api
# du 2026-12-23, link_resolver.py). Réponse JSON {"u": "<url player>"}.
_EPS_DECL_RE = re.compile(r"(?:\b(?:var|let|const)\s+)?eps(\d+)\s*=\s*\[")
_EPS_JETON_RE = re.compile(
    r"(?:\b(?:var|let|const)\s+|,\s*)epsJeton\s*=\s*([\"'])(.*?)\1", re.DOTALL
)
_LIEN_API_PATH = "/api/lien.php"
_LIEN_RESOLVE_MAX = 200      # borne anti-emballement par page de saison
_LIEN_RETRIES = 3            # V2.23 : 3 tentatives HTTP RÉELLES par ref (plus de ×3 interne)
_LIEN_RESOLVE_SLEEP = 1.2    # pacing humain entre 2 appels API (s)
_LIEN_FAIL_FAST = 3          # V2.23 — N échecs consécutifs = endpoint bloqué, abandon de la page
# V2.24-F3 — après un fail-fast (« endpoint bloqué »), plus AUCUNE résolution
# pendant ce cooldown GLOBAL : enchaîner la page suivante ne fait que re-429
# instantanément (run 205 : 3 blocages consécutifs sur Rick et Morty en 2 min).
_LIEN_BLOCK_COOLDOWN = float(os.environ.get("SAMA_LIEN_COOLDOWN", "90"))
# Contrôle global des résolutions lien:<id> (partagé entre les langues d'une
# saison fetchées en parallèle via gather) : lock de sérialisation + blocage
# temporaire global. Lock créé dans run_scraper (boucle asyncio courante).
_lien_ctrl = {"blocked_until": 0.0, "lock": None, "pages_bloquees": 0}
_LIEN_XHR_HEADERS = {        # V2.23 — mimique XHR navigateur (le fork passe avec Referer seul ;
    "X-Requested-With": "XMLHttpRequest",   # on ajoute le socle jQuery/fetch au cas où le site
    "Accept": "application/json, text/javascript, */*; q=0.01",  # filtre les non-XHR)
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
}


def _is_scan_url(candidate: str) -> bool:
    """V2.21 — le candidat (URL ou nom de fonction) est-il un scan/webtoon ?"""
    low = (candidate or "").lower()
    # scans-1, scans1, /scans/, webtoon (tiret optionnel observé chez le site)
    return bool(re.search(r"scans?[-_]?\d|/scans?/|webtoon", low))


# ── V2.21 — auto-diagnostic : fiches sans saisons détectées ──
_DIAG_DUMP_MAX = int(os.environ.get("DIAG_MAX_DUMP", "25"))
_diag_dump_state = {"count": 0}


def _dump_fiche_sans_saison(page_html: str, url: str, detail: dict) -> None:
    """Dump le HTML d'une fiche où le parseur ne trouve AUCUNE saison.

    Objectif : voir EXACTEMENT ce que le serveur renvoie pour ces fiches
    (panneauAnime renommé ? contenu déplacé ? page dégradée ?) sans avoir à
    reproduire la requête à la main. Limité à DIAG_MAX_DUMP par run pour ne
    pas gonfler le repo ; les fichiers homonymes se remplacent (pas
    d'accumulation entre runs).
    """
    if _diag_dump_state["count"] >= _DIAG_DUMP_MAX:
        return
    _diag_dump_state["count"] += 1
    try:
        os.makedirs("diagnostics", exist_ok=True)
        slug = urlparse(url).path.rstrip("/").split("/")[-1] or "fiche"
        safe = re.sub(r"[^a-z0-9\-]", "_", slug.lower())[:60]
        with open(f"diagnostics/auto_{safe}.html", "w", encoding="utf-8") as f:
            f.write(page_html)
        entry = {
            "ts": int(time.time()),
            "url": url,
            "bytes": len(page_html),
            **detail,
        }
        with open("diagnostics/auto_0saison.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        log.warning("  📋 diag dump → diagnostics/auto_%s.html (0 saison)", safe)
    except Exception as e:  # jamais tuer un scrape pour un dump
        log.warning("  dump diag échoué: %s", e)


def _extract_fiche_synopsis(page_html: str) -> str:
    """V2.22 — synopsis d'une fiche, tous templates.

    Nouveau template oe- : le texte complet est dans <p id="synopsisText">
    ( replié côté client ), un bouton .oe-voir-plus "Voir plus" traîne à
    côté — il ne doit JAMAIS être capturé (bug fool-night : description
    "Voir plus" en base). Ancien template : regex Synopsis… conservée,
    avec rejet explicite de la valeur "Voir plus".
    """
    soup = BeautifulSoup(page_html, "lxml")
    p = soup.find(id="synopsisText")
    if p:
        t = unescape(p.get_text(" ", strip=True)).strip()
        if t and t.lower() != "voir plus":
            return t
    div = soup.find(class_=re.compile(r"oe-synopsis", re.IGNORECASE))
    if div:
        for b in div.find_all(["button", "script", "style"]):
            b.decompose()
        t = unescape(div.get_text(" ", strip=True)).strip()
        if t and t.lower() != "voir plus":
            return t
    # ancien template : premier nœud texte significatif APRÈS le mot
    # "Synopsis" (traversé via l'arbre BSoup — jamais de balises dans la
    # valeur, jamais le bouton « Voir plus »)
    marker = soup.find(string=re.compile(r"Synopsis"))
    if marker is not None:
        node = marker.find_parent().find_next(string=True) if marker.find_parent() else None
        while node:
            t = unescape(str(node)).strip()
            if len(t) >= 20 and t.lower() != "voir plus":
                return t
            node = node.find_next(string=True)
    return ""


def parse_seasons_from_page(html: str, base_url: str) -> list[dict]:
    """V2.21/22 — parse MULTI-COUCHES des saisons d'une fiche (anti front-end).

    Cause du bug « 0 saison » CONFIRMÉE par dumps HTML réels (2026-12-25) :
    le nouveau template oe- passe des URLs absolues à des CHEMINS RELATIFS
    résolus par OE_BASE = "/catalogue/<slug>/" (voir en-tête V2.22).
    add_season() reconstruit donc base_url + chemin, ce qui couvre les deux
    templates. Validé sur les dumps : rick-et-morty 12/12, fool-night 1/1.
    Ce parseur essaie successivement TROIS mécanismes : 

      S1. panneauAnime("Saison N", "chemin") / panneauFilm(...) dans les
          <script> inline — mécanisme historique du site (et celui des repos
          concurrents actifs : anime-sama_api du 2026-12-20, pypi animesama).
          Fix robustesse : script.get_text() au lieu de .string (None si le
          <script> a plusieurs enfants text/comment → fiches silencieusement
          ignorées).
      S2. Renommage du front : tout panneauXXX(...) ≠ panneauScan*/Webtoon*
          dont l'URL cible n'est pas un scan — le site peut renommer la
          fonction sans prévenir ; on accepte par la FORME de l'appel.
      S3. Fallback liens statiques : href="...saison-N...|/film|/oav" — si le
          nouveau design liste les saisons en HTML (boutons/liens) sans JS.

    Les scans/webtoons sont EXCLUS par défaut (l'app est un lecteur vidéo) :
    URLs contenant scans-N/webtoon ou fonctions panneauScan*/panneauWebtoon*.
    """
    html_clean = remove_some_js_comments(html)
    soup = BeautifulSoup(html_clean, "lxml")
    seasons: list[dict] = []
    seen_links: set[str] = set()

    def add_season(nom: str, lien: str) -> None:
        lien_raw = (lien or "").strip()
        # V2.24-F4 — langue du panneau capturée AVANT le strip (« saison1/
        # vostfr » → lang="vostfr") : première sonde garantie utile même si
        # la détection fiche entière passe à côté.
        m_lang = _SEASON_URL_HAS_LANG.search(lien_raw)
        lang = m_lang.group(1).lower() if m_lang else None
        lien_clean = _SEASON_URL_SUFFIX_RE.sub("", lien_raw)
        if not lien_clean:
            return
        # V2.21 : href absolu (même fiche, formes absolues du design) → pris
        # tel quel ; dédoublonnage sur l'URL FINALE (relatif/absolu identiques).
        # V2.22 : chemin RELATIF du nouveau template oe- (ex. "saison1/vostfr",
        # "oav/vostfr", "saison1hs/vostfr") → base_url + chemin. Sur une fiche
        # /catalogue/<slug>/, OE_BASE vaut exactement base_url côté site.
        if re.match(r"^https?://", lien_clean, re.IGNORECASE):
            season_url = lien_clean
        elif lien_clean.startswith("/"):
            season_url = (
                f"{urlparse(base_url).scheme}://{urlparse(base_url).netloc}"
                f"{lien_clean}"
            )
        else:
            season_url = base_url.rstrip("/") + "/" + lien_clean.lstrip("/")
        if not season_url.endswith("/"):
            season_url += "/"
        if season_url in seen_links:
            return
        seen_links.add(season_url)
        seasons.append({"name": nom.strip(), "url": season_url, "lang": lang})

    def each_panneau_call():
        for script in soup.find_all("script"):
            # V2.21 : get_text() (jamais .string — None si plusieurs enfants)
            text = script.get_text() or ""
            if not text:
                continue
            text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
            for fn, _q1, nom, _q2, lien in _PANNEAU_RE.findall(text):
                yield fn, nom, lien

    # ── S1 : mécanisme historique ──
    for fn, nom, lien in each_panneau_call():
        if fn.lower() not in ("panneauanime", "panneaufilm"):
            continue
        if nom.lower() == "nom" or lien.lower() == "url":
            continue
        add_season(nom, lien)
    if seasons:
        return seasons

    # ── S2 : fonction renommée par le front (ex. panneauSerie) ──
    renames = Counter()
    for fn, nom, lien in each_panneau_call():
        low_fn = fn.lower()
        if low_fn.startswith(("panneauscan", "panneauwebtoon")):
            continue
        if nom.lower() == "nom" or lien.lower() == "url":
            continue
        if _is_scan_url(lien) or _is_scan_url(fn):
            continue
        renames[fn] += 1
        add_season(nom, lien)
    if seasons:
        log.info("  [S2] saisons via panneau* renommé : %s",
                 dict(renames))
        return seasons

    # ── S3 : fallback liens statiques (boutons/carrousel en HTML) ──
    # On cherche des liens sous la FICHE (relatifs ou absolus même host dont
    # le chemin prolonge le chemin de la fiche) dont un segment est
    # saison-N / film / oav. Les liens vers d'autres fiches du catalogue
    # (/catalogue/<autre-slug>/) sont exclus.
    base_path = urlparse(base_url).path.rstrip("/")
    base_netloc = urlparse(base_url).netloc
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html_clean):
        href = m.group(1).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        if _is_scan_url(href):
            continue
        if href.startswith(("http://", "https://")):
            p = urlparse(href)
            if p.netloc and base_netloc and base_netloc not in p.netloc:
                continue
            path = p.path
        else:
            path = href
        low_path = path.lower()
        if low_path.startswith("/catalogue/"):
            # absolu : doit prolonger CETTE fiche
            if not low_path.startswith(base_path.lower() + "/"):
                continue
        segs = [s for s in path.split("/") if s]
        nom = None
        for seg in segs:
            low_seg = seg.lower()
            # V2.21 : tiret optionnel (saison-1 ET saison1, cf. docs Cleboost)
            # + suffixe lang collé au numéro (saison-1vostfr)
            if re.match(
                r"^saison[-_]?\d+(?:vostfr|vf\d*|va|vcn|vj|vkr|vqc|vo|var)?$",
                low_seg,
            ):
                num = re.search(r"\d+", low_seg)
                nom = f"Saison {num.group(0)}"
                break
            if low_seg == "film" or low_seg.startswith("film/"):
                nom = "Film"
                break
            if low_seg == "oav":
                nom = "OAV"
                break
        if not nom:
            continue
        add_season(nom, href)
    if seasons:
        log.info("  [S3] saisons via liens href statiques (fallback)")
    return seasons


# ── V2.22 — épisodes du nouveau template oe- (<script data-source="bdd">) ──

_season_diag_state = {"count": 0}


def _dump_season_page_sans_mecanisme(page_html: str, page_url: str) -> None:
    """V2.22 — page de saison servie mais NI episodes.js NI script bdd.

    Si le template oe- déplace les épisodes ailleurs, le prochain run CI
    fournira le HTML réel ici → plus besoin de redemander un dump à
    l'utilisateur. Borné par DIAG_MAX_DUMP (fichiers homonymes remplacés).
    """
    if _season_diag_state["count"] >= _DIAG_DUMP_MAX:
        return
    _season_diag_state["count"] += 1
    try:
        os.makedirs("diagnostics", exist_ok=True)
        path = urlparse(page_url).path
        slug = "-".join(p for p in path.split("/") if p) or "saison"
        safe = re.sub(r"[^a-z0-9\-]", "_", slug.lower())[:60]
        with open(f"diagnostics/auto_season_{safe}.html", "w", encoding="utf-8") as f:
            f.write(page_html)
        entry = {"ts": int(time.time()), "url": page_url, "bytes": len(page_html)}
        with open("diagnostics/auto_season_0ep.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        log.warning(
            "  📋 diag saison sans mécanisme connu → diagnostics/auto_season_%s.html",
            safe,
        )
    except Exception as e:  # jamais tuer un scrape pour un dump
        log.warning("  dump diag saison échoué: %s", e)


def _extract_bdd_script_text(html: str) -> str:
    """V2.22 — texte du <script data-source="bdd"> (template oe-).

    Repli défensif : si l'attribut a disparu, un script inline contenant
    epsJeton ET des tableaux epsN est pris comme marqueur équivalent.
    """
    soup = BeautifulSoup(html, "lxml")
    tag = soup.find("script", attrs={"data-source": "bdd"})
    if tag:
        return tag.get_text() or ""
    for s in soup.find_all("script"):
        if s.get("src"):
            continue
        t = s.get_text() or ""
        if "epsJeton" in t and re.search(r"eps\d+\s*=\s*\[", t):
            return t
    return ""


def _bdd_unquote(value: str) -> str:
    """V2.22 — décode une valeur JS/JSON string du script bdd (\\/, \\u…)."""
    if "\\" not in value:
        return value
    try:
        decoded = json.loads(f'"{value}"')
        return decoded if isinstance(decoded, str) else value
    except ValueError:
        return value


def _parse_bdd_players(
    bdd_text: str,
) -> tuple[dict[int, list[str]], set[str], bool]:
    """V2.22 — epsN du script bdd → (players, refs lien:<id>, ordre final).

    Format confirmé par le fork anime-sama_api (page_data.py, 2026-12-23) :
    chaque epsN = la liste d'épisodes d'UN player ; une valeur est soit une
    URL directe https://…, soit une référence "lien:<id>" à résoudre via
    /api/lien.php. epsOrdreFinal=true signale l'ordre définitif des players
    (sinon le site échange les 2 premiers de chaque ligne — cf. caller).
    Parsing borné (tableau ≤ 400 Ko, ref id numérique) : jamais de boucle
    infinie sur un JS malformé.
    """
    text = remove_some_js_comments(bdd_text)
    players: dict[int, list[str]] = {}
    lien_refs: set[str] = set()
    for m in _EPS_DECL_RE.finditer(text):
        try:
            player_num = int(m.group(1))
        except ValueError:
            continue
        start = text.index("[", m.end() - 1)
        depth = 0
        end = -1
        for i in range(start, min(len(text), start + 400_000)):
            c = text[i]
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end < 0:
            continue
        body = text[start + 1 : end]
        raw_values = [a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", body)]
        values = []
        for v in raw_values:
            v = _bdd_unquote(v).strip()
            if not v:
                continue
            if v.startswith("lien:"):
                ref_id = v[5:]
                if ref_id.isascii() and ref_id.isdecimal() and len(ref_id) <= 12:
                    lien_refs.add(ref_id)
                    values.append(v)
            elif v.startswith(("http://", "https://")):
                values.append(v)
        if values:
            players[player_num] = values
    final_order = bool(re.search(r"\bepsOrdreFinal\s*=\s*true\b", text))
    return players, lien_refs, final_order


async def _resolve_lien_refs(
    client: ScraperClient, page_url: str, refs: set[str], token: str,
    session=None,
) -> tuple[dict[str, str], bool]:
    """V2.24-F3 — wrapper : cooldown global + sérialisation inter-langues.

    Les langues d'une même saison sont fetchées en parallèle (gather) :
    sans lock, 2+ flux martèlent /api/lien.php simultanément → 429 en rafale
    (run 205 : paires 262146/262148 en échec alterné). Le lock sérialise ;
    après un fail-fast, TOUTE résolution est suspendue pendant
    _LIEN_BLOCK_COOLDOWN (les refs en attente sont abandonnées vite, pas
    martelées)."""
    if not refs or not token:
        return {}, False
    now = time.time()
    if now < _lien_ctrl["blocked_until"]:
        log.info("  lien.php : cooldown global (%d s restantes) — %d ref(s) "
                 "de cette page ignorée(s)",
                 int(_lien_ctrl["blocked_until"] - now), len(refs))
        return {}, False
    lock = _lien_ctrl.get("lock")
    if lock is None:
        # sécurité (tests / usage hors run_scraper) : lock à la volée
        _lien_ctrl["lock"] = lock = asyncio.Lock()
    async with lock:
        now = time.time()
        if now < _lien_ctrl["blocked_until"]:
            log.info("  lien.php : cooldown déclenché pendant l'attente du "
                     "lock — %d ref(s) ignorée(s)", len(refs))
            return {}, False
        return await _resolve_lien_refs_locked(
            client, page_url, refs, token, session)


async def _resolve_lien_refs_locked(
    client: ScraperClient, page_url: str, refs: set[str], token: str,
    session=None,
) -> tuple[dict[str, str], bool]:
    """V2.23 — résout les références lien:<id> via /api/lien.php (borné).

    GET /api/lien.php?j=<epsJeton>&l=<id>, Referer = page de saison (exigé),
    headers XHR, redirects NON suivis (fork link_resolver.py : une 3xx est
    une erreur, pas un suivi aveugle), session épinglée = celle qui a chargé
    la page (jeton présumé lié à la session PHP). Réponse JSON
    {"u": "<url player>"} ou {"erreur": ...}.
    V2.23 (1er run réel : tout lien.php échouait sans statut visible) :
      - get_raw() → statut HTTP réel + snippet du corps loggé 1× par page ;
      - 3 tentatives HTTP max par ref (429 → backoff 5·n s) ;
      - fail-fast : _LIEN_FAIL_FAST échecs consécutifs = endpoint bloqué →
        refs restantes abandonnées d'un bloc (page pourrie < 2 min) ;
      - erreur JSON type jeton expiré → flag de retour pour 1 refresh.
    Retourne (résolues {ref: url}, jeton_semble_expire).
    """
    if not refs or not token:
        return {}, False
    p = urlparse(page_url)
    api_url = f"{p.scheme}://{p.netloc}{_LIEN_API_PATH}"
    resolved: dict[str, str] = {}
    jeton_expire = False
    consecutifs = 0          # échecs consécutifs (succès → remise à 0)
    statut_signale = False   # snippet corps/log statut une seule fois par page
    budget = _LIEN_RESOLVE_MAX
    for ref in sorted(refs, key=lambda r: int(r)):
        if budget <= 0:
            log.warning(
                "  lien.php : budget %d refs dépassé (%d ref(s) non résolue(s))",
                _LIEN_RESOLVE_MAX, len(refs) - len(resolved),
            )
            break
        if consecutifs >= _LIEN_FAIL_FAST:
            log.warning(
                "  lien.php : %d échecs consécutifs — endpoint bloqué pour "
                "cette page, %d ref(s) restante(s) abandonnée(s)",
                consecutifs, len(refs) - len(resolved),
            )
            # V2.24-F3 — blocage GLOBAL : les pages suivantes attendent le
            # cooldown au lieu de re-429 instantanément
            _lien_ctrl["pages_bloquees"] += 1
            _lien_ctrl["blocked_until"] = time.time() + _LIEN_BLOCK_COOLDOWN
            break
        budget -= 1
        url = f"{api_url}?j={token}&l={ref}"
        for _attempt in range(_LIEN_RETRIES):
            await asyncio.sleep(_LIEN_RESOLVE_SLEEP)
            statut, raw = await client.get_raw(
                url, referer=page_url, extra_headers=_LIEN_XHR_HEADERS,
                session=session, allow_redirects=False,
            )
            if statut is None:
                continue                      # réseau : retry borné
            if statut == 429:
                log.warning("  lien.php %s : HTTP 429 — backoff %ds",
                            ref, 5 * (_attempt + 1))
                await asyncio.sleep(5 * (_attempt + 1))
                continue
            if statut in (301, 302, 303, 307, 308):
                if not statut_signale:
                    statut_signale = True
                    log.warning("  lien.php : HTTP %d (redirect non suivi) "
                                "— 1er ref en échec : %s", statut, ref)
                break                         # définitif pour ce ref
            if statut >= 400:
                if not statut_signale:
                    statut_signale = True
                    log.warning("  lien.php : HTTP %d — corps: %.160r",
                                statut, raw)
                break                         # définitif pour ce ref
            try:
                payload = json.loads(raw)
            except ValueError:
                if not statut_signale:
                    statut_signale = True
                    log.warning("  lien.php : HTTP %d, corps non JSON "
                                "(%d o): %.160r — challenge/bloc probable",
                                statut, len(raw), raw)
                break
            if not isinstance(payload, dict):
                break
            u = payload.get("u")
            if u and isinstance(u, str) and u.startswith(("http://", "https://")):
                resolved[ref] = u
                consecutifs = 0
                break
            erreur = str(payload.get("erreur") or "")
            if erreur and re.search(
                    r"expire|expir|invalid|invalide|jeton|token", erreur, re.I):
                jeton_expire = True
            break                             # JSON erreur : définitif pour ce ref
        if ref not in resolved:
            consecutifs += 1
    return resolved, jeton_expire


def _bdd_players_to_episodes(
    players_dict: dict[int, list[str]], final_order: bool
) -> list[list[str]]:
    """V2.22 — transposition epsN → épisodes (cf. fork _build_deferred_rows).

    épisode i = valeur i de CHAQUE epsN (players triés par numéro) ;
    sans epsOrdreFinal=true, le site ÉCHANGE les 2 premiers players de
    chaque ligne → on l'annule (swap 0↔1) pour retrouver l'ordre réel.
    Seules les valeurs http(s) sont conservées (refs lien: non résolues
    ou valeurs parasites ignorées).
    """
    arrays = [players_dict[n] for n in sorted(players_dict)]
    episodes: list[list[str]] = []
    for ep_idx in range(max(map(len, arrays), default=0)):
        refs = [a[ep_idx] if ep_idx < len(a) else "" for a in arrays]
        if not final_order and len(refs) > 1:
            refs[0], refs[1] = refs[1], refs[0]
        ep_urls = [r for r in refs if r.startswith("http")]
        if ep_urls:
            episodes.append(ep_urls)
    return episodes


async def fetch_season_lang_page(
    client: ScraperClient, season_url: str, lang_id: str
) -> tuple[str, str, list[list[str]]]:
    """V2.22 — page de saison + liste de players.

    Retourne (html, js_episodes, players_bdd) :
      - js_episodes : contenu episodes.js (mécanisme historique, template
        ancien) ou "" ;
      - players_bdd : joueurs extraits du <script data-source="bdd"> du
        nouveau template oe- (références lien:<id> résolues via
        /api/lien.php), [] si absent.
    Le consommateur essaie parse_players_from_js(js) PUIS players_bdd.
    """
    page_url = season_url + lang_id + "/"
    meta: dict = {}
    html = await client.get(page_url, meta=meta)
    page_session = meta.get("session")   # V2.23 — affinité page→API
    if not html:
        return "", "", []
    if "Page introuvable" in html or "Accès Introuvable" in html:
        return "", "", []
    soup = BeautifulSoup(html, "lxml")
    js_html = ""
    script_tag = soup.find("script", src=lambda s: s and "episodes.js" in s)
    if script_tag:
        js_url = page_url + script_tag["src"]
        js_html = await client.get(js_url, referer=page_url)
    else:
        match_url = re.search(r"episodes\.js\?filever=\d+", html)
        if match_url:
            js_url = page_url + match_url.group(0)
            js_html = await client.get(js_url, referer=page_url)

    # V2.22 — nouveau template oe- : <script data-source="bdd"> inline
    players_bdd: list[list[str]] = []
    bdd_text = _extract_bdd_script_text(html)
    if bdd_text:
        players_dict, lien_refs, final_order = _parse_bdd_players(bdd_text)
        if lien_refs:
            token_m = _EPS_JETON_RE.search(bdd_text)
            token = token_m.group(2) if token_m else ""
            resolved, jeton_expire = await _resolve_lien_refs(
                client, page_url, lien_refs, token, session=page_session)
            # V2.23 — jeton expiré signalé par l'API : 1 seul refresh (re-GET
            # de la page pour un epsJeton frais) puis 2e passe bornée.
            if jeton_expire and not resolved:
                html2 = await client.get(page_url, session=page_session)
                bdd2 = _extract_bdd_script_text(html2) if html2 else ""
                m2 = _EPS_JETON_RE.search(bdd2) if bdd2 else None
                if m2 and m2.group(2) and m2.group(2) != token:
                    log.info("  lien.php : jeton refresh après expiration (%s)",
                             page_url)
                    token = m2.group(2)
                    players_dict, lien_refs, final_order = _parse_bdd_players(bdd2)
                    resolved, _ = await _resolve_lien_refs(
                        client, page_url, lien_refs, token, session=page_session)
            if resolved:
                players_dict = {
                    num: [resolved.get(v[5:], "") if v.startswith("lien:") else v
                          for v in vals]
                    for num, vals in players_dict.items()
                }
        if players_dict:
            players_bdd = _bdd_players_to_episodes(players_dict, final_order)

    if not js_html and not players_bdd:
        _dump_season_page_sans_mecanisme(html, page_url)
    return html, js_html, players_bdd


def parse_players_from_js(episodes_js: str) -> list[list[str]]:
    js_clean = remove_some_js_comments(episodes_js)
    matches = re.findall(r"(?:var\s+)?(eps\d+)\s*=\s*\[(.*?)\];", js_clean, re.DOTALL)
    if not matches:
        return []
    players_dict = {}
    for name, content in matches:
        player_num = int(re.search(r"\d+", name).group())
        # V2.22 : double-quotes acceptées (script bdd du template oe-)
        urls = [a or b for a, b in re.findall(
            r"'(https?://[^']+)'|\"(https?://[^\"]+)\"", content
        )]
        urls = [u.replace("vidmoly.to", "vidmoly.net") for u in urls]
        players_dict[player_num] = urls
    if not players_dict:
        return []
    num_episodes = max(len(urls) for urls in players_dict.values())
    sorted_player_nums = sorted(players_dict.keys())
    episodes_out = []
    for ep_idx in range(num_episodes):
        episode_urls = []
        for player_num in sorted_player_nums:
            urls = players_dict[player_num]
            if ep_idx < len(urls) and urls[ep_idx]:
                episode_urls.append(urls[ep_idx])
        if episode_urls:
            episodes_out.append(episode_urls)
    return episodes_out


def parse_episode_names(html: str, num_episodes: int, num_max: int) -> list[str]:
    html_clean = remove_some_js_comments(html)
    functions = re.findall(r"resetListe\(\); *[\n\r]+\t*(.*?)}", html_clean, re.DOTALL)
    if not functions:
        return [f"Episode {n}" for n in range(1, num_episodes + 1)]
    functions_list = split_and_strip(functions[-1], (";", "\n"))[:-1]

    def padding(n: int) -> str:
        return " " * (len(str(num_max)) - len(str(n)))

    def episode_name_range(*args) -> list[str]:
        return [f"Episode {n}{padding(n)}" for n in range(*args)]

    episodes_name: list[str] = []
    last_num = 0
    for function in functions_list:
        if function.startswith("//"):
            continue
        call_start = function.find("(")
        if call_start == -1:
            continue
        fname = function[:call_start]
        args_str = function[call_start + 1 : -1]
        try:
            args = literal_eval(args_str + ",") if args_str else ()
        except Exception:
            continue
        if not isinstance(args, tuple):
            continue
        if fname == "creerListe":
            if len(args) < 2:
                continue
            episodes_name += episode_name_range(int(args[0]), int(args[1]) + 1)
            last_num = int(args[1])
        elif fname in ("finirListe", "finirListeOP"):
            if not args:
                break
            # V2.20 — finirListe(N) = « le dernier épisode numéroté est N » :
            # on comble depuis le DERNIER numéro généré (et non depuis
            # num_episodes - len() qui faux-boite quand un newSP (épisode
            # spécial) s'intercale : creerListe(1,4); newSP; creerListe(5,11);
            # finirListe(12) générait alors un décalage).
            n_end = int(args[0])
            if n_end > last_num:
                episodes_name += episode_name_range(last_num + 1, n_end + 1)
            break
        elif fname == "newSP":
            if not args:
                continue
            # V2.20 — deux conventions observées : newSP(5.5) (numéro) ou
            # newSP("Episode spécial 5.5") (titre complet) → ne pas doubler
            # le préfixe.
            arg = str(args[0]).strip()
            if arg.lower().startswith("episode"):
                episodes_name.append(arg)
            else:
                episodes_name.append(f"Episode {arg}")
        elif fname == "newSPF":
            if not args:
                continue
            episodes_name.append(str(args[0]))
    return episodes_name


class AnimePageRedirect(Exception):
    """V2.20 — la page reçue n'est PAS la fiche demandée (piège redirect-home,
    fiche renommée/supprimée). L'appelant NE DOIT PAS écraser les données du
    state avec le contenu reçu (vide)."""
    pass


async def scrape_anime(
    client: ScraperClient, catalogue: dict, anime_id: int
) -> dict:
    url = catalogue["url"]
    name = unescape(catalogue["name"])

    page_html, final_url = await fetch_anime_page(client, url)

    # V2.20 — anti-piège redirect-home : si la réponse finale n'a pas le
    # même chemin que la fiche demandée, OU si le slug est absent du HTML,
    # la page reçue est une autre page (home, erreur, redirect marketing).
    # On lève plutôt que de renvoyer une fiche vide qui écraserait le state.
    try:
        p_req = urlparse(url)
        p_fin = urlparse(final_url or url)
        same_path = p_fin.path.rstrip("/") == p_req.path.rstrip("/")
    except Exception:
        same_path = True
    slug = p_req.path.rstrip("/").split("/")[-1] if p_req.path else ""
    slug_in_page = bool(slug) and slug.lower() in (page_html or "").lower()
    if not page_html or not same_path or not slug_in_page:
        raise AnimePageRedirect(
            f"{url} → page non conforme "
            f"(final_url={final_url or '?'}, slug_present={slug_in_page}, "
            f"bytes={len(page_html or '')})")

    synopsis = catalogue.get("synopsis", "")
    if not synopsis:
        # V2.22 — tous templates, bouton "Voir plus" exclu (bug fool-night)
        synopsis = _extract_fiche_synopsis(page_html)

    image_url = catalogue.get("image_url", "")
    if image_url:
        image_url = fix_image_url(image_url)

    seasons_raw = parse_seasons_from_page(page_html, url)

    # V2.21 — auto-diag : fiche SANS saisons → dump HTML pour analyse
    # (voir _dump_fiche_sans_saison ; limité à DIAG_MAX_DUMP par run).
    if not seasons_raw:
        panneau_calls = dict(Counter(
            m for m in re.findall(r"(panneau\w*)\s*\(", page_html)))
        _dump_fiche_sans_saison(page_html, url, {
            "panneau_calls": panneau_calls,
            "href_saison": len(re.findall(
                r'href=["\'][^"\']*saison-\d', page_html, re.IGNORECASE)),
        })

    seasons_out = []
    # V2.24-F4 — langues détectées UNE fois par fiche : tout token langue
    # collé dans une URL de la fiche (« saison1/vostfr », « scan/vf »,
    # « film-vqc ») devient une sonde garantie pour toutes les saisons.
    langs_on_fiche = {m.group(1).lower()
                      for m in _LANG_TOKEN_RE.finditer(page_html or "")}
    for season_idx, season_info in enumerate(seasons_raw, start=1):
        season_name = season_info["name"]
        season_url = season_info["url"]
        sn_match = re.search(r"\d+", season_name)
        season_number = int(sn_match.group(0)) if sn_match else season_idx
        if season_name.lower() in ("film", "films"):
            season_number = 99

        lang_episodes: dict[str, list[list[str]]] = {}
        lang_names: dict[str, list[str]] = {}

        # V2.24-F4 — sondes réduites : les 4 langues observées en CI
        # (vostfr/vf/vqc/va — vf existe souvent sans être listée : 12 panneaux
        # vostfr chez rick-et-morty, vf trouvé par sonde) + toute langue
        # détectée sur la fiche + la langue du panneau lui-même. Les saisons
        # sans aucune info de langue gardent le comportement historique (11).
        panel_lang = season_info.get("lang")
        lang_ids_probe = [lid for lid in LANG_IDS_TO_FETCH
                          if lid in _CORE_PROBE_LANGS
                          or lid in langs_on_fiche
                          or lid == panel_lang]
        lang_results = await asyncio.gather(
            *(fetch_season_lang_page(client, season_url, lid)
              for lid in lang_ids_probe)
        )
        for lang_id, (html, js, players_bdd) in zip(lang_ids_probe, lang_results):
            if not html and not js and not players_bdd:
                continue
            players = parse_players_from_js(js) if js else []
            # V2.22 — nouveau template oe- : fallback script bdd inline
            if not players and players_bdd:
                players = players_bdd
                log.info("    [%s] %d ép. via script bdd (template oe-)",
                         lang_id, len(players))
            if not players:
                continue
            num_ep = len(players)
            names = parse_episode_names(html, num_ep, num_ep)
            while len(names) < num_ep:
                names.append(f"Episode {len(names) + 1}")
            lang_name = LANG_ID_TO_NAME.get(lang_id, lang_id.upper())
            if lang_name in lang_episodes:
                if len(players) > len(lang_episodes[lang_name]):
                    lang_episodes[lang_name] = players
                    lang_names[lang_name] = names
            else:
                lang_episodes[lang_name] = players
                lang_names[lang_name] = names

        if not lang_episodes:
            continue

        max_eps = max(len(eps) for eps in lang_episodes.values())
        episodes_out = []
        for ep_idx in range(max_eps):
            ep_num = ep_idx + 1
            ep_name = f"Episode {ep_num}"
            for lang in ["VOSTFR", "VF", "VJSTFR", "VASTFR", "VCN", "VKR", "VQC"]:
                if lang in lang_names and ep_idx < len(lang_names[lang]):
                    ep_name = lang_names[lang][ep_idx]
                    break
            ep_urls: dict[str, list[dict]] = {}
            ep_langs = []
            for lang, eps_list in lang_episodes.items():
                if ep_idx < len(eps_list) and eps_list[ep_idx]:
                    ep_urls[lang] = sorted(
                        ({"host": extract_host(u), "url": u} for u in eps_list[ep_idx]),
                        key=player_sort_key,
                    )
                    ep_langs.append(lang)
            if ep_urls:
                episodes_out.append({
                    "episode_number": ep_num,
                    "title": ep_name,
                    "languages": ep_langs,
                    "urls": ep_urls,
                })

        if episodes_out:
            seasons_out.append({
                "season_number": season_number,
                "name": season_name,
                "episodes": episodes_out,
            })

    real_languages = set()
    for season in seasons_out:
        for episode in season.get("episodes", []):
            real_languages.update(episode.get("languages", []))

    anime_out = {
        "anime_id": anime_id,
        "title": name,
        "original_title": catalogue["alternative_names"][0] if catalogue["alternative_names"] else None,
        "alternative_titles": [unescape(a) for a in catalogue["alternative_names"]],
        "description": synopsis,
        "image": image_url,
        "image_url": image_url,
        "year": catalogue.get("year"),
        "status": None,
        "rating": 0,
        "featured": 0,
        "has_episodes": 1 if seasons_out else 0,
        "seasons_fetched": 1,
        "genres": catalogue["genres"],
        "languages": sorted(list(real_languages)) if real_languages else sorted(list(catalogue["languages"])),
        "seasons": seasons_out,
    }
    return anime_out


# ==================================================================
# State — utilisé uniquement pour le cache (last_scraped), plus pour les IDs
# ==================================================================
# v2.7 — auto-réparation images : les vieux state.json pointent vers les
# thumbnails basse résolution (/contenu/thumb/<slug>.webp, ~15 Ko) que
# anime-sama sert maintenant sur ses cards. Réécrit vers les posters HD
# (/contenu/<slug>.jpg) au chargement — couverture validée à 100% sur le
# catalogue. Conséquence : même si HuggingFace contient un vieux state
# avec thumbs, TOUTE DB régénérée est HD, sans intervention manuelle.
THUMB_HD_RE = re.compile(r"/contenu/thumb/([^/]+)\.webp$")


def migrate_state_images(state: dict) -> int:
    """Réécrit les URLs d'images thumb → posters HD. Retourne le nb de fixes."""
    n = 0
    for v in state.get("animes_scraped", {}).values():
        d = v.get("data", {})
        for field in ("image", "image_url"):
            url = d.get(field, "")
            if url and "/contenu/thumb/" in url:
                d[field] = THUMB_HD_RE.sub(r"/contenu/\1.jpg", url)
                n += 1
    return n


def migrate_state_hosts(state: dict) -> int:
    """V2.20 — réécrit les URLs de fiches du state vers le host CANONIQUE.

    Contexte : le state contient 1871 fiches toutes en anime-sama.to alors
    que .to ne sert plus les fiches (redirect home) — le canonique réel est
    anime-sama.tv. Sans migration, chaque run scrapperait des URLs .to
    mortes et les nouvelles fiches arriveraient avec un anime_id différent
    (hash MD5 de l'URL) → doublons dans la DB.

    La migration :
      - réécrit les clés de animes_scraped et catalogue_seen_urls vers le
        host canonique (chemin inchangé),
      - RECALCULE anime_id (hash MD5 de la nouvelle URL) et conserve le
        mapping ancien→nouveau dans state["id_migration"] (observabilité ;
        côté app, le remap title_normalized du DBUpdater suit au swap),
      - est ONE-SHOT : flag state["canonical_host"] — elle ne rejoue pas si
        le host correspond déjà.

    Retourne le nombre d'URLs réécrites.
    """
    canonical = canonical_host()
    if state.get("canonical_host") == canonical:
        return 0

    old_animes = state.get("animes_scraped", {})
    new_animes: dict = {}
    id_migration: dict = {}
    rewritten = 0
    for url, entry in old_animes.items():
        try:
            p = urlparse(url)
            if not p.netloc or not p.path.startswith("/catalogue/"):
                new_animes[url] = entry
                continue
            new_url = f"{p.scheme}://{canonical}{p.path}"
            if p.query:
                new_url += f"?{p.query}"
            if new_url != url:
                rewritten += 1
            entry["anime_id"] = stable_anime_id(new_url)
            old_id = None
            # ancien anime_id stocké dans l'entrée (V2.15+) ou recalculé
            if isinstance(entry.get("anime_id"), int) and new_url != url:
                old_id = stable_anime_id(url)
            if old_id is not None and old_id != entry["anime_id"]:
                id_migration[str(old_id)] = str(entry["anime_id"])
            new_animes[new_url] = entry
        except Exception:
            new_animes[url] = entry

    state["animes_scraped"] = new_animes
    state["catalogue_seen_urls"] = [
        (urlparse(u).scheme + "://" + canonical + urlparse(u).path
         if urlparse(u).netloc and urlparse(u).path.startswith("/catalogue/")
         else u)
        for u in state.get("catalogue_seen_urls", [])
    ]
    state["canonical_host"] = canonical
    if id_migration:
        state["id_migration"] = id_migration
        log.warning("Migration host %s : %d fiches réécrites, %d anime_id "
                    "changés (mapping conservé — le remap title_normalized "
                    "côté app suivra au swap)", canonical,
                    rewritten, len(id_migration))
    else:
        log.info("Migration host %s : %d fiches réécrites", canonical, rewritten)
    return rewritten


def load_state(state_path: str) -> dict:
    state = {
        "last_full_scrape": 0,
        "last_incremental_scrape": 0,
        "animes_scraped": {},
        "catalogue_seen_urls": [],
        "run_history": [],
        "canonical_host": "",
    }
    if os.path.exists(state_path):
        try:
            with open(state_path, encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            pass
    state.setdefault("run_history", [])
    state.setdefault("canonical_host", "")
    migrated = migrate_state_images(state)
    if migrated:
        log.info("Auto-migration images : %d URLs thumb -> posters HD", migrated)
    migrated_hosts = migrate_state_hosts(state)
    if migrated or migrated_hosts:
        # persiste tout de suite (sans toucher last_incremental_scrape)
        try:
            _write_json_file(state_path, state)
        except OSError as e:
            log.warning("State migré non persisté à chaud (%s) — il sera sauvegardé "
                        "par les checkpoints du run", e)
    return state


def _write_json_file(path: str, state: dict):
    """Écriture ATOMIQUE : fichier temporaire + os.replace.
    Un rename(2) ne demande PAS la permission d'écriture sur le fichier
    cible, seulement sur le répertoire — contourne donc un state.json en
    lecture seule (Errno 13 constaté sur GitHub Actions : 97 min de scrape
    perdus). De plus, jamais de fichier à moitié écrit en cas de crash."""
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def save_state(state_path: str, state: dict):
    state["last_incremental_scrape"] = int(time.time())
    try:
        _write_json_file(state_path, state)
    except OSError as e:
        # cas extrême : répertoire lui-même non inscriptible → secours tempdir
        fallback = os.path.join(tempfile.gettempdir(),
                                os.path.basename(state_path) or "state.json")
        log.critical("Impossible d'écrire %s (%s) — state sauvegardé en secours : %s",
                     state_path, e, fallback)
        try:
            _write_json_file(fallback, state)
        except OSError as e2:
            log.critical("Secours également impossible (%s) — state uniquement en mémoire",
                         e2)


def write_db(db_path: str, animes: list[dict]):
    db_exists = os.path.exists(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")

    if not db_exists:
        log.info("Création d'une nouvelle DB %s ...", db_path)
        conn.executescript(SCHEMA)
    else:
        log.info("Mise à jour incrémentale de la DB %s ...", db_path)
        try:
            cols = [row[1] for row in conn.execute("PRAGMA table_info(anime)").fetchall()]
            if "alternative_titles" not in cols:
                conn.execute("ALTER TABLE anime ADD COLUMN alternative_titles TEXT")
                log.info("  → Colonne 'alternative_titles' ajoutée à la table anime")
        except Exception as e:
            log.warning("Migration alternative_titles: %s", e)
    c = conn.cursor()
    for table in ["episode_url", "episode", "season", "anime_genre", "anime", "genre", "discover"]:
        c.execute(f"DELETE FROM {table}")
    conn.commit()

    for anime in animes:
        _upsert_anime(c, anime)
    conn.commit()
    conn.close()


def _upsert_anime(c, anime: dict):
    anime_id = int(anime.get("anime_id") or anime.get("id", 0))
    if not anime_id:
        return
    if "image" in anime and anime["image"]:
        anime["image"] = fix_image_url(anime["image"])
    if "image_url" in anime and anime["image_url"]:
        anime["image_url"] = fix_image_url(anime["image_url"])

    c.execute("""
        INSERT OR REPLACE INTO anime
        (anime_id, title, title_normalized, original_title, alternative_titles,
         description, image, image_url, year, status, rating, featured,
         has_episodes, seasons_fetched, languages, raw_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        anime_id, anime.get("title", ""), normalize(anime.get("title", "")),
        anime.get("original_title"),
        json.dumps(anime.get("alternative_titles", []), ensure_ascii=False),
        anime.get("description"),
        anime.get("image"), anime.get("image_url"), anime.get("year"),
        anime.get("status"), float(anime.get("rating") or 0),
        1 if anime.get("featured") else 0,
        1 if anime.get("has_episodes") or (anime.get("seasons") and len(anime["seasons"]) > 0) else 0,
        1 if anime.get("seasons_fetched") else 0,
        json.dumps(anime.get("languages", []), ensure_ascii=False),
        json.dumps(anime, ensure_ascii=False),
    ))

    for genre_name in anime.get("genres", []) or []:
        if not genre_name:
            continue
        genre_norm = normalize(genre_name)
        c.execute("INSERT OR IGNORE INTO genre (name, name_normalized) VALUES (?, ?)",
                  (genre_name, genre_norm))
        genre_id = c.execute("SELECT id FROM genre WHERE name_normalized = ?", (genre_norm,)).fetchone()[0]
        c.execute("INSERT OR IGNORE INTO anime_genre (anime_id, genre_id) VALUES (?, ?)", (int(anime_id), genre_id))

    season_ids = [row[0] for row in c.execute("SELECT id FROM season WHERE anime_id = ?", (int(anime_id),))]
    if season_ids:
        placeholders = ",".join("?" * len(season_ids))
        episode_ids = [row[0] for row in c.execute(f"SELECT id FROM episode WHERE season_id IN ({placeholders})", season_ids)]
        if episode_ids:
            ep_placeholders = ",".join("?" * len(episode_ids))
            c.execute(f"DELETE FROM episode_url WHERE episode_id IN ({ep_placeholders})", episode_ids)
        c.execute(f"DELETE FROM episode WHERE season_id IN ({placeholders})", season_ids)
    c.execute("DELETE FROM season WHERE anime_id = ?", (int(anime_id),))

    for season in anime.get("seasons", []) or []:
        season_number = season.get("season_number", 0)
        season_name = season.get("name", "")
        c.execute("INSERT OR IGNORE INTO season (anime_id, season_number, name) VALUES (?, ?, ?)",
                  (int(anime_id), int(season_number), season_name))
        season_id = c.execute(
            "SELECT id FROM season WHERE anime_id = ? AND season_number = ? AND name = ?",
            (int(anime_id), int(season_number), season_name)
        ).fetchone()[0]

        for episode in season.get("episodes", []) or []:
            ep_num = episode.get("episode_number", 0)
            c.execute("""
                INSERT OR IGNORE INTO episode
                (season_id, episode_number, title, description, duration, languages)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                season_id, int(ep_num), episode.get("title", ""),
                episode.get("description", ""), episode.get("duration", ""),
                json.dumps(episode.get("languages", []), ensure_ascii=False),
            ))
            episode_id = c.execute(
                "SELECT id FROM episode WHERE season_id = ? AND episode_number = ?",
                (season_id, int(ep_num))
            ).fetchone()[0]

            for lang, urls in (episode.get("urls") or {}).items():
                for pos, item in enumerate(urls):
                    u = item["url"] if isinstance(item, dict) else item
                    h = item["host"] if isinstance(item, dict) else extract_host(u)
                    if not u:
                        continue
                    c.execute("""
                        INSERT INTO episode_url (episode_id, language, url, url_position, host)
                        VALUES (?, ?, ?, ?, ?)
                    """, (episode_id, lang, u, pos, h))


def select_incremental(
    all_catalogues: list[dict], state: dict, args
) -> list[dict]:
    """V2.20/22 — sélectionne le sous-ensemble de fiches à scraper ce run.

    --mode full         : tout le catalogue (comportement historique)
    --mode incremental  : TOUTES les nouvelles fiches du catalogue (absentes
                          du state) + une ROTATION de fiches connues les plus
                          anciennes en last_scraped, de sorte que tout le
                          catalogue est re-vérifié tous les --rotation-days.
                          V2.22 : les fiches connues à 0 SAISON passent en
                          tête de la rotation (bug M6 : elles doivent être
                          re-scrapées en priorité avec le parseur corrigé —
                          548 fiches au state du 2026-12-25). Budget inchangé.
                          V2.24 : les 0 saison récidivistes (≥ --zero strikes)
                          sont mis en QUARANTAINE en fin de rotation pendant
                          QUARANTINE_DAYS — sinon les films/manga sans saisons
                          accaparent 100 % du budget quotidien (run 205).
                          Budget total plafonné par --max-per-run.
    """
    if args.mode == "full":
        sel = all_catalogues[:args.max_animes] if args.max_animes else list(all_catalogues)
        return sel

    known = state["animes_scraped"]
    catalog_by_url = {c["url"]: c for c in all_catalogues}
    fresh = [c for c in all_catalogues if c["url"] not in known]

    rotation_target = max(1, len(all_catalogues) // max(1, args.rotation_days))
    budget = rotation_target + len(fresh)
    if args.max_per_run:
        budget = min(budget, args.max_per_run)
    rotation_n = max(0, budget - len(fresh))

    # les plus anciennes d'abord, uniquement celles encore présentes au
    # catalogue (les fiches hors catalogue sont gardées au state telles quelles)
    old_urls = sorted(
        known.keys(), key=lambda u: known[u].get("last_scraped", 0))
    in_catalog = [u for u in old_urls if u in catalog_by_url]
    # V2.22 — priorité 0 saison : entrées sans data.seasons (ou vides) d'abord
    zero_set = {
        u for u, e in known.items()
        if not ((e.get("data") or {}).get("seasons"))
    }
    # V2.24-F2 — QUARANTAINE : une fiche 0 saison qui échoue (encore) à
    # ZERO_STRIKES re-scrapes consécutifs sort de la priorité quotidienne
    # pendant QUARANTINE_DAYS (films/manga sans saisons légitimes : ils
    # échoueraient tous les jours pour rien — run 205 : 263 fiches 0 saison
    # accaparaient 100 % du budget, la rotation saine n'avait plus de
    # créneau). Elle redevient prioritaire dès la fin du délai ou à la
    # première guérison (zero_fail remis à 0).
    now_ts = int(time.time())
    quarantined: set[str] = set()
    for u in zero_set:
        e = known.get(u) or {}
        if (e.get("zero_fail", 0) >= ZERO_STRIKES
                and now_ts - e.get("last_scraped", 0)
                < QUARANTINE_DAYS * 86400):
            quarantined.add(u)
    zero_active = zero_set - quarantined
    ordered = ([u for u in in_catalog if u in zero_active]
               + [u for u in in_catalog if u not in zero_set]
               + [u for u in in_catalog if u in quarantined])
    rotation = [catalog_by_url[u] for u in ordered][:rotation_n]
    n_zero = sum(1 for u in ordered[:rotation_n] if u in zero_set)
    n_quar = sum(1 for u in ordered[:rotation_n] if u in quarantined)

    sel = fresh + rotation
    if args.max_animes:
        sel = sel[:args.max_animes]
    log.info("Mode incrémental : %d nouvelles fiches + %d en rotation "
             "dont %d à 0 saison (priorisées), %d en quarantaine "
             "(≥ %d échecs, re-test dans ≤ %d j) "
             "(budget %d, catalogue %d, re-scan complet tous les %d jours)",
             len(fresh), len(rotation), n_zero - n_quar, n_quar,
             ZERO_STRIKES, QUARANTINE_DAYS, budget, len(all_catalogues),
             args.rotation_days)
    return sel


def _state_totals(state: dict) -> tuple[int, int]:
    """(nb animes, nb épisodes) depuis les données du state."""
    animes = 0
    eps = 0
    for entry in state["animes_scraped"].values():
        data = entry.get("data")
        if not data:
            continue
        animes += 1
        eps += sum(len(s.get("episodes", [])) for s in data.get("seasons", []))
    return animes, eps


def check_health(state: dict, catalogue_total: int,
                 animes_total: int, episodes_total: int) -> list[str]:
    """V2.20 — compare les métriques du run au run précédent (run_history).

    Retourne la liste des alertes bloquantes (run en échec si non vide) —
    une DB dont les épisodes ont disparu en masse ne doit JAMAIS être
    poussée pour les users."""
    alerts: list[str] = []
    if not state.get("run_history"):
        return alerts
    last = state["run_history"][-1]
    prev_eps = last.get("episodes_total", 0)
    prev_animes = last.get("animes_total", 0)
    prev_cat = last.get("catalogue_total", 0)

    if prev_eps > 500 and episodes_total < 0.6 * prev_eps:
        alerts.append(
            f"épisodes: {episodes_total} < 60% du run précédent ({prev_eps}) — "
            "parse saisons/episodes probablement cassé")
    if prev_animes > 300 and animes_total < 0.7 * prev_animes:
        alerts.append(
            f"animes: {animes_total} < 70% du run précédent ({prev_animes}) — "
            "state corrompu ou migration ratée")
    if prev_cat > 300 and catalogue_total < 0.5 * prev_cat:
        log.warning("⚠ catalogue: %d < 50%% du run précédent (%d) — "
                    "pagination/redesign ? (alerte, run poursuivi)",
                    catalogue_total, prev_cat)
    if prev_eps > 500 and episodes_total > 2.5 * prev_eps:
        log.warning("⚠ épisodes x%.1f d'un coup (%d → %d) — vérifier le parseur",
                    episodes_total / max(1, prev_eps), prev_eps, episodes_total)
    return alerts


async def run_scraper(args):
    state_path = args.state
    db_path = args.db
    json_path = args.json
    max_animes = args.max_animes

    state = load_state(state_path)
    log.info("State chargé : %d animes déjà connus, dernier scrape il y a %d min",
             len(state["animes_scraped"]),
             (int(time.time()) - state["last_incremental_scrape"]) // 60)

    if args.no_scrap:
        log.info("Mode --no-scrap : conversion du state en DB uniquement")
        animes_out = [info["data"] for info in state["animes_scraped"].values() if "data" in info]
        write_db(db_path, animes_out)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"anime": animes_out}, f, ensure_ascii=False, indent=2)
        return True

    client = ScraperClient()
    # V2.24-F3 — lock lien.php créé dans la boucle asyncio du run (les Lock
    # asyncio se lient à leur boucle au 1er usage : ne pas réutiliser un lock
    # d'un run/test précédent)
    _lien_ctrl["lock"] = asyncio.Lock()

    try:
        site_url = await find_site_url(client)
        if not site_url:
            log.error("Abandon : domaine introuvable")
            return False

        all_catalogues = await fetch_all_catalogues(
            client, site_url, max_animes,
            include_webtoons=args.include_webtoons)
        if not all_catalogues:
            log.error("Catalogue vide — abandon")
            return False

        catalogues_to_scrape = select_incremental(all_catalogues, state, args)

        animes_out: list[dict] = []
        new_count = 0
        updated_count = 0
        unchanged_count = 0
        stale_count = 0
        start_time = int(time.time())

        # V2.24-F1 — DEADLINE PROPRE : le run 205 a été tué par le cap job
        # GH Actions (360 min) à 90 % → 1 632 ép. scrapés puis perdus, rien
        # pushé, deadlock le lendemain. On s'arrête AVANT la fin du budget
        # temps : la DB est écrite depuis le state complet et le push part.
        deadline_minutes = (args.deadline_minutes if args.deadline_minutes
                            is not None else DEADLINE_MINUTES)
        deadline_ts = (start_time + deadline_minutes * 60
                       if deadline_minutes and deadline_minutes > 0 else 0)
        deadline_hit = False

        pbar = tqdm(
            catalogues_to_scrape,
            desc="Scraping",
            unit="anime",
            dynamic_ncols=True,
            bar_format="{desc} {percentage:3.0f}% |{bar}| {n_fmt}/{total_fmt} [{rate_fmt}] ETA {remaining} | {postfix}",
        )
        for idx, cat in enumerate(pbar, start=1):
            # V2.24-F1 — ne pas démarrer une fiche qui ne rentrerait pas dans
            # le budget temps restant (marge = max(90 s, 1,3 × moyenne/fiche)
            # pour couvrir une fiche moyenne + l'écriture DB/push ensuite)
            if deadline_ts:
                restant = deadline_ts - time.time()
                avg = (time.time() - start_time) / max(1, idx - 1)
                if restant <= 0 or restant < max(90.0, avg * 1.3):
                    deadline_hit = True
                    log.warning(
                        "⏰ Deadline %d min atteinte (marge restante %.0f s) "
                        "après %d/%d fiches — arrêt PROPRE : DB/push sur le "
                        "partiel, le reste repart au prochain run",
                        deadline_minutes, restant, idx - 1,
                        len(catalogues_to_scrape))
                    break
            url = cat["url"]
            anime_id = stable_anime_id(url)

            short_name = cat["name"][:40] + ("..." if len(cat["name"]) > 40 else "")
            pbar.set_postfix_str(f"{short_name} [id={anime_id}]")

            # V2.16 — ancienne entrée lue AVANT tout : l'entrée state n'est
            # remplacée qu'après un scrape RÉUSSI. Avant, l'entrée était
            # écrasée (last_scraped, sans data) AVANT le scrape → un échec
            # aurait définitivement PERDU les données de l'anime du state.
            old_entry = state["animes_scraped"].get(url) or {}
            old_data = old_entry.get("data")

            try:
                anime_data = await scrape_anime(client, cat, anime_id)
            except AnimePageRedirect as e:
                # V2.20 — fiche morte / piège redirect-home : on ne touche
                # PAS au state (les données existantes sont préservées) et
                # on compte ; un ratio élevé = problème global → abort.
                stale_count += 1
                log.warning("  ⚠ Fiche non conforme (state inchangé) : %s", e)
                continue
            except Exception as e:
                log.error("  ✗ Erreur scrape %s : %s", url, e)
                continue

            # V2.16 — garde anti-corruption (redesign) : si le state a des
            # saisons et que le nouveau scrap n'en trouve AUCUNE (parseur
            # cassé par un changement CSS/JS, ex. panneauAnime renommé), on
            # conserve les saisons précédentes au lieu d'écraser avec du vide.
            if old_data and old_data.get("seasons") and not anime_data.get("seasons"):
                log.warning("  ⚠ 0 saison détectée (state en avait %d) — "
                            "saisons précédentes conservées (redesign du site ?)",
                            len(old_data["seasons"]))
                anime_data["seasons"] = old_data["seasons"]
                anime_data["has_episodes"] = 1
                langs_from_old = set()
                for s_old in old_data["seasons"]:
                    for ep_old in s_old.get("episodes", []):
                        langs_from_old.update(ep_old.get("languages", []))
                if langs_from_old:
                    anime_data["languages"] = sorted(langs_from_old)

            if old_data:
                changes = []
                if old_data.get("title") != anime_data.get("title"):
                    changes.append(f"titre changé")
                if old_data.get("description") != anime_data.get("description"):
                    changes.append("description changée")
                if old_data.get("image") != anime_data.get("image"):
                    changes.append("image changée")
                if set(old_data.get("genres", [])) != set(anime_data.get("genres", [])):
                    changes.append("genres changés")
                old_eps = sum(len(s.get("episodes", [])) for s in old_data.get("seasons", []))
                new_eps = sum(len(s.get("episodes", [])) for s in anime_data.get("seasons", []))
                if new_eps > old_eps:
                    changes.append(f"+{new_eps - old_eps} épisode(s)")
                old_seasons = len(old_data.get("seasons", []))
                new_seasons = len(anime_data.get("seasons", []))
                if new_seasons > old_seasons:
                    changes.append(f"+{new_seasons - old_seasons} saison(s)")
                if changes:
                    for change in changes:
                        log.info("  → %s", change)
                    updated_count += 1
                else:
                    unchanged_count += 1
            else:
                new_count += 1

            # V2.24-F2 — compteur de récidive « 0 saison » : guérison → 0 ;
            # encore un échec → +1 ; à ZERO_STRIKES → quarantaine (F2)
            new_zero_fail = (0 if anime_data.get("seasons")
                             else old_entry.get("zero_fail", 0) + 1)
            if new_zero_fail == ZERO_STRIKES:
                log.warning("  ☠ %s : %dᵉ échec consécutif sans saison → "
                            "quarantaine %d j (films/manga sans épisodes ?)",
                            cat["name"], new_zero_fail, QUARANTINE_DAYS)

            state["animes_scraped"][url] = {
                "anime_id": anime_id,
                "name": cat["name"],
                "last_scraped": int(time.time()),
                "zero_fail": new_zero_fail,
                "data": anime_data,
            }
            animes_out.append(anime_data)
            if idx % 10 == 0:
                save_state(state_path, state)
        pbar.close()

        # V2.20 — abort si trop de fiches non conformes (piège redirect-home
        # global, ex. domaine cassé) : ne pas écrire/pousser une DB fausse
        scraped_count = new_count + updated_count + unchanged_count
        if catalogues_to_scrape and stale_count / max(1, scraped_count + stale_count) > 0.30:
            log.critical(
                "⛔ %d fiches non conformes sur %d tentées (> 30%%) — le site "
                "redirige probablement tout vers une autre page. ABORT avant "
                "écriture DB (state préservé).", stale_count,
                scraped_count + stale_count)
            save_state(state_path, state)
            return False

        state["catalogue_seen_urls"] = [c["url"] for c in all_catalogues]
        if args.mode == "full":
            state["last_full_scrape"] = int(time.time())
        save_state(state_path, state)

        # V2.20 — la DB/JSON contiennent TOUJOURS tout le state (en mode
        # incrémental, seules quelques fiches ont été re-scrapées ce run :
        # écrire seulement le chunk produirait une DB tronquée)
        animes_full = [info["data"] for info in state["animes_scraped"].values()
                       if "data" in info]
        log.info("Écriture de la DB %s (%d animes, state complet) ...",
                 db_path, len(animes_full))
        write_db(db_path, animes_full)
        log.info("Écriture du JSON %s ...", json_path)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"anime": animes_full}, f, ensure_ascii=False, indent=2)

        # V2.20 — healthcheck quantitatif AVANT tout usage de la DB
        animes_total, episodes_total = _state_totals(state)
        alerts = check_health(state, len(all_catalogues), animes_total,
                              episodes_total)
        state["run_history"].append({
            "ts": int(time.time()),
            "mode": args.mode,
            "catalogue_total": len(all_catalogues),
            "animes_total": animes_total,
            "episodes_total": episodes_total,
            "new": new_count,
            "updated": updated_count,
            "unchanged": unchanged_count,
            "stale": stale_count,
            "deadline_hit": deadline_hit,   # V2.24-F1
            "req_count": client.req_count,
            "duration_s": int(time.time()) - start_time,
        })
        state["run_history"] = state["run_history"][-20:]
        save_state(state_path, state)

        if alerts:
            for a in alerts:
                log.critical("⛔ HEALTHCHECK : %s", a)
            log.critical("Run en échec (healthcheck) — DB NON poussée, "
                         "state préservé")
            return False

        log.info(
            "\n✅ Scrap terminé\n"
            "   Requêtes HTTP : %d\n"
            "   Mode : %s\n"
            "   Animes nouveaux : %d\n"
            "   Animes mis à jour : %d\n"
            "   Animes inchangés : %d\n"
            "   Fiches non conformes (state inchangé) : %d\n"
            "   Fiches re-scrapées SANS saison : %d / %d\n"
            "   Total DB : %d animes, %d épisodes\n"
            "   Durée : %d s",
            client.req_count, args.mode, new_count, updated_count,
            unchanged_count, stale_count,
            sum(1 for a in animes_out if not a.get("seasons")),
            len(animes_out),
            animes_total, episodes_total,
            int(time.time()) - start_time,
        )
        if _diag_dump_state["count"]:
            log.warning(
                "📋 %d fiche(s) sans saison dumpée(s) dans diagnostics/ — "
                "commit du dossier demandé (cf. workflow) pour analyse.",
                _diag_dump_state["count"])
        return True
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description="Scraper Anime-Sama → animezone.db + animezone.json")
    parser.add_argument("--db", default="animezone.db", help="Chemin DB SQLite de sortie")
    parser.add_argument("--json", default="animezone.json", help="Chemin JSON de sortie")
    parser.add_argument("--state", default="state.json", help="Chemin state.json persistant")
    parser.add_argument("--max-animes", type=int, default=None, help="Limite (pour test)")
    parser.add_argument("--no-scrap", action="store_true", help="Convertir state → DB sans scraper")
    parser.add_argument("--mode", choices=["incremental", "full"], default="incremental",
                        help="incremental : nouvelles fiches + rotation (V2.20, "
                             "défaut) ; full : re-scrape complet")
    parser.add_argument("--rotation-days", type=int, default=7,
                        help="Incremental : tout le catalogue est re-scrapé "
                             "tous les N jours (défaut 7)")
    parser.add_argument("--max-per-run", type=int, default=None,
                        help="Incremental : budget max de fiches par run")
    parser.add_argument("--deadline-minutes", type=int, default=None,
                        help="V2.24 : arrêt PROPRE avant ce budget temps (min) "
                             "pour garantir l'écriture DB + push. Défaut : env "
                             "SAMA_DEADLINE_MINUTES, sinon 280. 0 = illimité")
    parser.add_argument("--include-webtoons", action="store_true",
                        help="Garder les fiches Webtoon/Scans (filtrées par défaut)")

    parser.add_argument("--hf", help="Token HuggingFace pour sync cloud")
    parser.add_argument("--repo", default="animezone-catalog", help="Nom du repo HF")
    parser.add_argument("--push", action="store_true", help="Push DB + state sur HF a la fin")
    parser.add_argument("--pull", action="store_true", help="Pull state depuis HF au debut")

    args = parser.parse_args()

    hf_api = None
    hf_repo = ""
    if args.hf:
        hf_api = HfApi(token=args.hf)
        try:
            user_info = whoami(token=args.hf)
            username = user_info["name"]
            hf_repo = f"{username}/{args.repo}" if "/" not in args.repo else args.repo
            hf_api.create_repo(repo_id=hf_repo, repo_type="dataset", private=True, exist_ok=True)
            log.info("HF sync active sur %s", hf_repo)
        except Exception as e:
            log.error("Erreur init HF: %s", e)
            hf_api = None

    if args.pull and hf_api:
        try:
            log.info("Telechargement state.json depuis HF ...")
            path = hf_hub_download(repo_id=hf_repo, filename="state.json", repo_type="dataset", token=args.hf)
            import shutil
            shutil.copy(path, args.state)
            log.info("✓ state.json recupere")
        except Exception as e:
            # NE PAS avaler silencieusement : un PermissionError ici signifierait
            # que le state local est read-only et tout le run serait à risque
            log.warning("Pull HF impossible (%s: %s) — demarrage avec le state local",
                        type(e).__name__, e)

    ok = asyncio.run(run_scraper(args))

    # V2.16 — push guard : avant, un run en échec (domaine introuvable,
    # catalogue vide) poussait QUAND MÊME le state périmé + exit 0 →
    # run_scrape voyait « Fallback réussi » et la CI restait verte pendant
    # que rien ne scrait depuis des semaines. Maintenant :
    #   - échec + --push → push de state.json SEUL (progression partielle
    #     préservée — c'est un sur-ensemble du state tiré), JAMAIS de DB
    #     partielle ni de manifest trompeur, puis exit 1.
    #   - succès (ou --no-scrap) → push complet comme avant.
    failed = not ok and not args.no_scrap

    if args.push and hf_api:
        if failed:
            log.warning("Scrap en échec — push de state.json seul "
                        "(progression partielle), DB/manifest sautés")
            if os.path.exists(args.state):
                hf_api.upload_file(path_or_fileobj=args.state,
                                   path_in_repo="state.json",
                                   repo_id=hf_repo, repo_type="dataset")
                log.info("✓ state.json pousse")
        else:
            log.info("Push des resultats sur HF ...")
            if os.path.exists(args.db):
                hf_api.upload_file(path_or_fileobj=args.db, path_in_repo="animezone.db", repo_id=hf_repo, repo_type="dataset")
                log.info("✓ animezone.db pousse")
            if os.path.exists(args.state):
                hf_api.upload_file(path_or_fileobj=args.state, path_in_repo="state.json", repo_id=hf_repo, repo_type="dataset")
                log.info("✓ state.json pousse")
            import sqlite3, time
            if os.path.exists(args.db):
                conn = sqlite3.connect(args.db)
                c = conn.cursor()
                import hashlib as _hl
                sha256 = _hl.sha256()
                with open(args.db, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        sha256.update(chunk)
                manifest = {
                    "db_version": int(time.time()),
                    "last_update": int(time.time()),
                    "total_animes": c.execute("SELECT COUNT(*) FROM anime").fetchone()[0],
                    "total_episodes": c.execute("SELECT COUNT(*) FROM episode").fetchone()[0],
                    "total_urls": c.execute("SELECT COUNT(*) FROM episode_url").fetchone()[0],
                    "db_sha256": sha256.hexdigest(),
                }
                conn.close()
                with open("/tmp/manifest.json", "w") as f:
                    json.dump(manifest, f, indent=2)
                hf_api.upload_file(path_or_fileobj="/tmp/manifest.json", path_in_repo="manifest.json", repo_id=hf_repo, repo_type="dataset")
                log.info("✓ manifest.json pousse: %d animes, %d eps, sha256=%s...",
                         manifest["total_animes"], manifest["total_episodes"], manifest["db_sha256"][:16])

    if failed:
        log.critical("Run en échec — exit 1 (run_scrape / CI doit voir l'échec)")
        sys.exit(1)


if __name__ == "__main__":
    main()
