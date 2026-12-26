#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests unitaires des parseurs du scraper AnimeZone (V2.23).

Objectif : RÉSILIENCE AU REDESIGN — si anime-sama change son front-end,
ces tests valident :
  1. les parseurs en cascade (2024 → 2025 → générique) continuent d'extraire
     les fiches sur des fixtures HTML authentiques,
  2. le fallback générique sauve le catalogue (fiches minimales) même quand
     TOUTES les classes ont disparu,
  3. le canary _looks_like_anime_page rejette la home (piège redirect),
  4. les parseurs saisons/episodes.js/episode_names ne régressent pas.

Lancement : python3 -m unittest tests.test_parsers -v
            (depuis la racine du repo Data_Update)
"""
import asyncio
import json
import os
import sys
import unittest
from contextlib import contextmanager
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scrap  # noqa: E402

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name: str) -> str:
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


SITE = "https://anime-sama.tv/"


class TestCatalogue2024(unittest.TestCase):
    """Design 2024 : cards 'shrink-0 catalog-card card-base'."""

    def test_fiches_extraites(self):
        cats = scrap.parse_catalogue_page(fixture("catalogue_2024.html"), SITE)
        self.assertEqual(len(cats), 3)
        urls = {c["url"] for c in cats}
        self.assertIn(SITE + "catalogue/naruto-shippuden/", urls)
        self.assertIn(SITE + "catalogue/one-piece-film-red/", urls)

    def test_metadata_complete(self):
        cats = {c["url"]: c for c in scrap.parse_catalogue_page(
            fixture("catalogue_2024.html"), SITE)}
        naruto = cats[SITE + "catalogue/naruto-shippuden/"]
        self.assertEqual(naruto["name"], "Naruto Shippuden")
        self.assertIn("Naruto: Shippuuden", naruto["alternative_names"])
        self.assertIn("Action", naruto["genres"])
        self.assertEqual(naruto["categories"], {"Anime"})
        self.assertIn("VOSTFR", naruto["languages"])
        self.assertIn("VF", naruto["languages"])
        # V2.20 — unescape du synopsis (entités HTML brutes)
        self.assertIn('un nouveau pouvoir', naruto["synopsis"])
        self.assertNotIn("&quot;", naruto["synopsis"])

    def test_film_garde_scan_filtre(self):
        """Le filtre fetch_all_catalogues garde Anime/Film, jette Scans."""
        cats = {c["url"]: c for c in scrap.parse_catalogue_page(
            fixture("catalogue_2024.html"), SITE)}
        film = cats[SITE + "catalogue/one-piece-film-red/"]
        self.assertEqual(film["categories"], {"Film"})
        scan = cats[SITE + "catalogue/absolute-regression/"]
        self.assertEqual(scan["categories"], {"Scans"})


class TestCatalogue2025(unittest.TestCase):
    """Design 2025 : classes as-carte-*."""

    def test_fiches_extraites(self):
        cats = scrap.parse_catalogue_page(fixture("catalogue_2025.html"), SITE)
        self.assertEqual(len(cats), 3)
        urls = {c["url"] for c in cats}
        self.assertIn(SITE + "catalogue/naruto-shippuden/", urls)

    def test_badge_webtoon_detecte(self):
        cats = {c["url"]: c for c in scrap.parse_catalogue_page(
            fixture("catalogue_2025.html"), SITE)}
        solo = cats[SITE + "catalogue/solo-leveling/"]
        self.assertEqual(solo["categories"], {"Webtoon"})

    def test_url_absolue_et_query_nettoyee(self):
        cats = {c["url"]: c for c in scrap.parse_catalogue_page(
            fixture("catalogue_2025.html"), SITE)}
        op = SITE + "catalogue/one-piece-film-red/"
        self.assertIn(op, cats)
        self.assertNotIn("?", op)


class TestCatalogueRedesign(unittest.TestCase):
    """Le vrai filet : TOUTES les classes ont disparu (redesign)."""

    def test_fallback_generic_sauve_les_fiches(self):
        cats = scrap.parse_catalogue_page(fixture("catalogue_redesign.html"), SITE)
        self.assertEqual(len(cats), 2)
        urls = {c["url"] for c in cats}
        self.assertIn(SITE + "catalogue/naruto-shippuden/", urls)
        self.assertIn(SITE + "catalogue/vinland-saga/", urls)
        # fiches minimales : cats vides → le filtre les GARDE
        for c in cats:
            self.assertEqual(c["categories"], set())

    def test_page_vide(self):
        self.assertEqual(scrap.parse_catalogue_page("<html><body></body></html>", SITE), [])


class TestCanary(unittest.TestCase):
    """V2.20 — le piège redirect-home : la home ne doit PAS passer pour une fiche."""

    def test_home_rejetee(self):
        self.assertFalse(scrap._looks_like_anime_page(
            fixture("home_page.html"), "naruto-shippuden"))

    def test_fiche_acceptee(self):
        self.assertTrue(scrap._looks_like_anime_page(
            fixture("anime_page.html"), "anime-a"))

    def test_challenge_rejete(self):
        cf = '<html><title>Attention Required! | Cloudflare</title></html>'
        self.assertFalse(scrap._looks_like_anime_page(cf, "naruto-shippuden"))

    def test_page_alive_mais_sans_fiche(self):
        """Une page 'vivante' sans marqueur fiche (ex. page marketing) : rejetée."""
        html = '<html><title>Anime-Sama</title><body><a href="/catalogue/x/">ok</a></body></html>'
        self.assertFalse(scrap._looks_like_anime_page(html, "x"))

    def test_domain_list_tv_canonique(self):
        """V2.20 — .tv en premier (canonique réel), .to/.eu/.fr retirés."""
        self.assertTrue(scrap.DOMAIN_LIST[0].startswith("https://anime-sama.tv"))
        hosts = "".join(scrap.DOMAIN_LIST)
        self.assertNotIn("anime-sama.to", hosts)
        self.assertNotIn("anime-sama.eu", hosts)
        self.assertNotIn("anime-sama.fr", hosts)

    def test_canonical_host(self):
        self.assertEqual(scrap.canonical_host(), "anime-sama.tv")


class TestSaisonsEtEpisodes(unittest.TestCase):
    def test_parse_seasons(self):
        seasons = scrap.parse_seasons_from_page(fixture("anime_page.html"),
                                                SITE + "catalogue/anime-a/")
        self.assertEqual(len(seasons), 3)
        self.assertEqual(seasons[0]["name"], "Saison 1")
        self.assertEqual(seasons[0]["url"], SITE + "catalogue/anime-a/anime-a/saison-1/")
        self.assertEqual(seasons[2]["name"], "Film")

    def test_parse_players(self):
        eps = scrap.parse_players_from_js(fixture("episodes.js"))
        self.assertEqual(len(eps), 3)          # 3 épisodes
        self.assertEqual(len(eps[0]), 3)       # 3 players pour l'épisode 1
        # épisode 3 : eps2 (ansembed) n'a que 2 urls → pas de player ansembed
        self.assertEqual(len(eps[2]), 2)
        # ordre PLAYER_PRIORITY : appliqué dans scrape_anime via player_sort_key
        items = [{"host": h, "url": ""} for h in
                 ("sibnet", "ansembed", "sendvid")]
        ordered = sorted(items, key=scrap.player_sort_key)
        self.assertEqual([i["host"] for i in ordered],
                         ["ansembed", "sibnet", "sendvid"])

    def test_parse_episode_names(self):
        # creerListe(1,4) + newSP + creerListe(5,11) + finirListe(12)
        # → Ep1..4, SP, Ep5..11, Ep12 (usage réel du JS anime-sama)
        names = scrap.parse_episode_names(fixture("episode_names.html"),
                                          num_episodes=13, num_max=12)
        self.assertEqual(len(names), 13)
        # padding historique : les numéros sont alignés sur num_max (12)
        self.assertEqual(names[0], "Episode 1 ")
        self.assertEqual(names[4], "Episode spécial 5.5")
        self.assertEqual(names[5], "Episode 5 ")
        self.assertEqual(names[12], "Episode 12")

    def test_parse_episode_names_fallback(self):
        names = scrap.parse_episode_names("<html>rien</html>", 5, 5)
        self.assertEqual(names, [f"Episode {n}" for n in range(1, 6)])


class TestStableId(unittest.TestCase):
    def test_stabilite(self):
        a = scrap.stable_anime_id("https://anime-sama.tv/catalogue/naruto-shippuden/")
        b = scrap.stable_anime_id("https://anime-sama.tv/catalogue/naruto-shippuden/")
        self.assertEqual(a, b)
        self.assertEqual(a, a % (1 << 31))  # masque 31 bits
        self.assertNotEqual(a, 0)

    def test_ordinal_independant_du_slash_final(self):
        a = scrap.stable_anime_id("https://anime-sama.tv/catalogue/x/")
        b = scrap.stable_anime_id("https://anime-sama.tv/catalogue/x")
        self.assertEqual(a, b)


class TestMigrationState(unittest.TestCase):
    def test_migration_hosts(self):
        state = {
            "canonical_host": "",
            "animes_scraped": {
                "https://anime-sama.to/catalogue/naruto-shippuden/": {
                    "anime_id": scrap.stable_anime_id(
                        "https://anime-sama.to/catalogue/naruto-shippuden/"),
                    "name": "Naruto Shippuden",
                    "last_scraped": 1,
                    "data": {"title": "Naruto Shippuden", "seasons": []},
                },
            },
            "catalogue_seen_urls": [
                "https://anime-sama.to/catalogue/naruto-shippuden/"],
        }
        n = scrap.migrate_state_hosts(state)
        self.assertEqual(n, 1)
        self.assertEqual(state["canonical_host"], "anime-sama.tv")
        new_url = "https://anime-sama.tv/catalogue/naruto-shippuden/"
        self.assertIn(new_url, state["animes_scraped"])
        entry = state["animes_scraped"][new_url]
        self.assertEqual(entry["anime_id"], scrap.stable_anime_id(new_url))
        # mapping old→new conservé
        old_id = scrap.stable_anime_id(
            "https://anime-sama.to/catalogue/naruto-shippuden/")
        self.assertEqual(state["id_migration"][str(old_id)],
                         str(entry["anime_id"]))

    def test_migration_one_shot(self):
        state = {"canonical_host": "anime-sama.tv", "animes_scraped": {},
                 "catalogue_seen_urls": []}
        self.assertEqual(scrap.migrate_state_hosts(state), 0)


class TestIncremental(unittest.TestCase):
    def _args(self, mode="incremental", rotation_days=7, max_per_run=None,
              max_animes=None):
        class A:
            pass
        a = A()
        a.mode = mode
        a.rotation_days = rotation_days
        a.max_per_run = max_per_run
        a.max_animes = max_animes
        return a

    def test_full_selectionne_tout(self):
        cats = [{"url": f"https://anime-sama.tv/catalogue/a{i}/", "name": str(i)}
                for i in range(100)]
        state = {"animes_scraped": {}}
        sel = scrap.select_incremental(cats, state, self._args(mode="full"))
        self.assertEqual(len(sel), 100)

    def test_incremental_nouvelles_plus_rotation(self):
        cats = [{"url": f"https://anime-sama.tv/catalogue/a{i}/", "name": str(i)}
                for i in range(100)]
        known = {c["url"]: {"last_scraped": i} for i, c in enumerate(cats[:90])}
        state = {"animes_scraped": known}
        sel = scrap.select_incremental(cats, state, self._args())
        # 10 nouvelles + 100/7 ≈ 14 en rotation
        self.assertEqual(len(sel), 10 + 14)
        urls = {c["url"] for c in sel}
        for c in cats[90:]:
            self.assertIn(c["url"], urls)   # toutes les nouvelles
        # les plus anciennes d'abord : a0..a3 (last_scraped=0..3)
        self.assertIn("https://anime-sama.tv/catalogue/a0/", urls)

    def test_budget_max_per_run(self):
        cats = [{"url": f"https://anime-sama.tv/catalogue/a{i}/", "name": str(i)}
                for i in range(100)]
        known = {c["url"]: {"last_scraped": i} for i, c in enumerate(cats)}
        state = {"animes_scraped": known}
        sel = scrap.select_incremental(cats, state, self._args(max_per_run=5))
        self.assertEqual(len(sel), 5)

    def test_priorite_fiches_zero_saison(self):
        """V2.22 — les fiches à 0 saison passent en tête de rotation (M6)."""
        cats = [{"url": f"https://anime-sama.tv/catalogue/a{i}/", "name": str(i)}
                for i in range(100)]
        known = {c["url"]: {"last_scraped": i, "data": {"seasons": []}}
                 for i, c in enumerate(cats[:20])}
        # a0..a9 KO (0 saison, récentes), a10..a19 OK (saisons, récentes),
        # a20..a89 OK (saisons, anciennes), a90..a99 nouvelles
        for i in range(10, 90):
            known[cats[i]["url"]] = {
                "last_scraped": i,
                "data": {"seasons": [{"name": "Saison 1", "episodes": []}]},
            }
        state = {"animes_scraped": known}
        sel = scrap.select_incremental(cats, state, self._args())
        urls = [c["url"] for c in sel]
        rotation = urls[10:]  # après les 10 nouvelles
        # les 14 en rotation sont TOUTES des fiches KO (a0..a9 + a10..a13 KO)
        self.assertEqual(rotation, [
            f"https://anime-sama.tv/catalogue/a{i}/" for i in range(14)
        ])


class TestHealthcheck(unittest.TestCase):
    def test_chute_episodes_alerte(self):
        state = {"run_history": [{"ts": 1, "catalogue_total": 1900,
                                  "animes_total": 1800, "episodes_total": 40000}]}
        alerts = scrap.check_health(state, 1900, 1800, 10000)
        self.assertTrue(alerts)

    def test_run_normal_pas_dalerte(self):
        state = {"run_history": [{"ts": 1, "catalogue_total": 1900,
                                  "animes_total": 1800, "episodes_total": 40000}]}
        alerts = scrap.check_health(state, 1910, 1805, 40100)
        self.assertEqual(alerts, [])

    def test_premier_run_pas_dalerte(self):
        alerts = scrap.check_health({"run_history": []}, 10, 10, 10)
        self.assertEqual(alerts, [])


class TestUnescape(unittest.TestCase):
    def test_titres_unescaped(self):
        html = fixture("catalogue_2024.html")
        cats = scrap.parse_catalogue_page(html, SITE)
        naruto = [c for c in cats if "naruto" in c["url"]][0]
        self.assertNotIn("&quot;", naruto["name"])
        self.assertNotIn("&agrave;", naruto["synopsis"])


# ═══════════════════════════════════════════════════════════════════════
# V2.22 — Nouveau template « oe- » (dumps HTML réels fournis par
# l'utilisateur le 2026-12-25 : view-source des fiches rick-et-morty et
# fool-night). Cause du bug « 0 saison » : chemins RELATIFS dans
# panneauAnime() résolus par OE_BASE, synopsis avalé par le bouton
# « Voir plus », et à venir : pages saison avec <script data-source="bdd">.
# ═══════════════════════════════════════════════════════════════════════

class TestTemplateOeSaisons(unittest.TestCase):
    """Saisons sur les dumps réels du nouveau template oe-."""

    def test_rick_et_morty_12_saisons(self):
        html = fixture("fiche_rick-et-morty_oe.html")
        saisons = scrap.parse_seasons_from_page(
            html, "https://anime-sama.tv/catalogue/rick-et-morty/"
        )
        urls = [s["url"] for s in saisons]
        self.assertEqual(len(saisons), 12, f"12 attendus, got {urls}")
        for n in range(1, 10):
            self.assertIn(
                f"https://anime-sama.tv/catalogue/rick-et-morty/saison{n}/", urls
            )
        self.assertIn("https://anime-sama.tv/catalogue/rick-et-morty/oav/", urls)
        self.assertIn("https://anime-sama.tv/catalogue/rick-et-morty/oav2/", urls)
        self.assertIn("https://anime-sama.tv/catalogue/rick-et-morty/saison1hs/", urls)
        # noms conservés (pas de "nom"/"url" de leurre)
        noms = {s["name"] for s in saisons}
        self.assertIn("Bushworld Adventures", noms)
        self.assertIn("President Curtis", noms)
        self.assertNotIn("nom", noms)

    def test_fool_night_1_saison_scans_exclus(self):
        html = fixture("fiche_fool-night_oe.html")
        saisons = scrap.parse_seasons_from_page(
            html, "https://anime-sama.tv/catalogue/fool-night/"
        )
        self.assertEqual(len(saisons), 1)
        self.assertEqual(saisons[0]["url"],
                         "https://anime-sama.tv/catalogue/fool-night/saison1/")
        self.assertEqual(saisons[0]["name"], "Saison 1")

    def test_chemin_absolu_slash_prefix(self):
        # variante défensive : panneauAnime("Saison 1", "/catalogue/x/saison1/vostfr")
        html = '<script>panneauAnime("Saison 1", "/catalogue/x-y/saison1/vostfr");</script>'
        saisons = scrap.parse_seasons_from_page(
            html, "https://anime-sama.tv/catalogue/x-y/"
        )
        self.assertEqual(saisons[0]["url"],
                         "https://anime-sama.tv/catalogue/x-y/saison1/")

    def test_ancien_template_urls_absolues_toujours_ok(self):
        # régression : l'ancien format (arcane) doit continuer de passer
        html = ('<script>panneauAnime("Saison 1", '
                '"https://anime-sama.tv/catalogue/arcane-saison-1/vostfr/");</script>')
        saisons = scrap.parse_seasons_from_page(
            html, "https://anime-sama.tv/catalogue/arcane/"
        )
        self.assertEqual(saisons[0]["url"],
                         "https://anime-sama.tv/catalogue/arcane-saison-1/")


class TestTemplateOeSynopsis(unittest.TestCase):
    """Synopsis sur les dumps réels : jamais le bouton « Voir plus »."""

    def test_fool_night_synopsis_complet(self):
        html = fixture("fiche_fool-night_oe.html")
        syn = scrap._extract_fiche_synopsis(html)
        self.assertTrue(syn.startswith("Dans un lointain futur"),
                        f"got: {syn[:80]!r}")
        self.assertNotIn("Voir plus", syn)

    def test_leurres_jamais_captures(self):
        html = ('<h2>Synopsis</h2><div class="oe-synopsis">'
                '<button class="oe-voir-plus">Voir plus</button></div>')
        self.assertEqual(scrap._extract_fiche_synopsis(html), "")

    def test_ancien_template_regex_fallback(self):
        html = '<div><h2>Synopsis</h2><p class="x">Un vrai texte ancien template.</p></div>'
        self.assertEqual(scrap._extract_fiche_synopsis(html),
                         "Un vrai texte ancien template.")


class TestBddScript(unittest.TestCase):
    """Mécanisme épisodes du template oe- (<script data-source="bdd">)."""

    BDD = (
        '<script data-source="bdd">'
        'var epsJeton="tok123";'
        'var eps1=["https://p1/e1.html","https://p1/e2.html"];'
        'var eps2=["https://p2/e1.html","https://p2/e2.html"];'
        "</script>"
    )

    def test_extract_bdd_script(self):
        self.assertIn("epsJeton", scrap._extract_bdd_script_text(self.BDD))
        self.assertEqual(scrap._extract_bdd_script_text("<p>rien</p>"), "")

    def test_parse_direct_urls(self):
        players, refs, final_order = scrap._parse_bdd_players(self.BDD)
        self.assertEqual(players, {1: ["https://p1/e1.html", "https://p1/e2.html"],
                                   2: ["https://p2/e1.html", "https://p2/e2.html"]})
        self.assertEqual(refs, set())
        self.assertFalse(final_order)

    def test_transposition_sans_ordre_final_swap(self):
        # quirk du site : sans epsOrdreFinal, players 1/2 échangés par ligne
        eps = scrap._bdd_players_to_episodes(
            {1: ["https://p1/e1.html", "https://p1/e2.html"],
             2: ["https://p2/e1.html", "https://p2/e2.html"]}, False)
        self.assertEqual(eps[0], ["https://p2/e1.html", "https://p1/e1.html"])
        self.assertEqual(eps[1], ["https://p2/e2.html", "https://p1/e2.html"])

    def test_transposition_avec_ordre_final(self):
        eps = scrap._bdd_players_to_episodes(
            {1: ["https://p1/e1.html"], 2: ["https://p2/e1.html"]}, True)
        self.assertEqual(eps[0], ["https://p1/e1.html", "https://p2/e1.html"])

    def test_refs_lien_collectees(self):
        players, refs, _ = scrap._parse_bdd_players(
            'var epsJeton="t"; var eps1=["lien:42","https://d/e1.html"];'
        )
        self.assertEqual(refs, {"42"})
        self.assertEqual(players[1], ["lien:42", "https://d/e1.html"])

    def test_parse_players_from_js_double_quotes(self):
        js = 'var eps1=["https://a/1.html","https://a/2.html"];'
        eps = scrap.parse_players_from_js(js)
        self.assertEqual(eps, [["https://a/1.html"], ["https://a/2.html"]])


# ── V2.23 — résolution lien:<id> (get_raw, fail-fast, 429, jeton expiré) ──

class _FakeLienClient:
    """get_raw() programmable : réponses (statut, corps) dans l'ordre."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def get_raw(self, url, *, referer=None, extra_headers=None,
                      session=None, allow_redirects=False):
        self.calls.append({
            "url": url, "referer": referer,
            "headers": dict(extra_headers or {}),
            "session": session, "allow_redirects": allow_redirects,
        })
        if not self.responses:
            return 200, ""
        return self.responses.pop(0)


@contextmanager
def _no_sleep():
    """Neutralise les attentes (pacing + backoff 429) pour des tests rapides."""
    with mock.patch.object(scrap, "_LIEN_RESOLVE_SLEEP", 0), \
         mock.patch.object(scrap.asyncio, "sleep",
                           new=mock.AsyncMock(return_value=None)):
        yield


class TestLienResolveV223(unittest.TestCase):
    PAGE = "https://anime-sama.tv/catalogue/x/saison1/vostfr/"

    def setUp(self):
        # V2.24-F3 — isolation du cooldown GLOBAL lien.php : le fail-fast d'un
        # test (blocked_until + lock lié à sa boucle) ne doit pas
        # court-circuiter les tests suivants ni casser leur boucle asyncio.
        scrap._lien_ctrl.update(
            {"blocked_until": 0.0, "lock": None, "pages_bloquees": 0})

    def _run(self, client, refs, token="tok", session=None):
        with _no_sleep():
            return asyncio.run(scrap._resolve_lien_refs(
                client, self.PAGE, refs, token, session=session))

    def test_succes_headers_session_et_no_redirect(self):
        client = _FakeLienClient(
            [(200, '{"u":"https://video.example/embed/1"}')])
        resolved, expire = self._run(client, {"345919"}, session="SESSION_PAGE")
        self.assertEqual(resolved, {"345919": "https://video.example/embed/1"})
        self.assertFalse(expire)
        call = client.calls[0]
        self.assertEqual(call["referer"], self.PAGE)
        self.assertEqual(call["session"], "SESSION_PAGE")
        self.assertFalse(call["allow_redirects"])     # fork : 3xx = erreur
        self.assertEqual(call["headers"].get("X-Requested-With"),
                         "XMLHttpRequest")

    def test_403_fail_fast_apres_3_echecs_consecutifs(self):
        client = _FakeLienClient([(403, "Forbidden")] * 10)
        resolved, expire = self._run(client, {str(i) for i in range(10)})
        self.assertEqual(resolved, {})
        self.assertFalse(expire)
        # CI V2.22 : 10 refs × 9 requêtes = 90 appels ; V2.23 : 3 puis stop
        self.assertEqual(len(client.calls), scrap._LIEN_FAIL_FAST)

    def test_429_backoff_puis_succes(self):
        client = _FakeLienClient([(429, ""), (200, '{"u":"https://v.example/1"}')])
        resolved, expire = self._run(client, {"7"})
        self.assertEqual(resolved, {"7": "https://v.example/1"})
        self.assertFalse(expire)
        self.assertEqual(len(client.calls), 2)

    def test_erreur_jeton_expire_flag_pour_refresh(self):
        client = _FakeLienClient([(200, '{"erreur":"jeton expire"}')])
        resolved, expire = self._run(client, {"1"})
        self.assertEqual(resolved, {})
        self.assertTrue(expire)

    def test_redirect_302_non_suivi(self):
        client = _FakeLienClient([(302, "")])
        resolved, expire = self._run(client, {"1"})
        self.assertEqual(resolved, {})
        self.assertFalse(expire)

    def test_succes_remet_le_compteur_d_echecs(self):
        responses = [(403, "x"), (403, "x"),
                     (200, '{"u":"https://v.example/3"}'),
                     (403, "x"), (403, "x")]
        client = _FakeLienClient(responses)
        resolved, _ = self._run(client, {"1", "2", "3", "4", "5"})
        self.assertEqual(resolved, {"3": "https://v.example/3"})
        self.assertEqual(len(client.calls), 5)        # pas de fail-fast prématuré

    def test_erreur_reseau_retry_borne(self):
        client = _FakeLienClient([(None, "")] * 6)
        resolved, _ = self._run(client, {"1"})
        self.assertEqual(resolved, {})
        self.assertEqual(len(client.calls), scrap._LIEN_RETRIES)

    def test_corps_200_non_json_compte_comme_echec(self):
        client = _FakeLienClient([(200, "<html>Just a moment...</html>")] * 4)
        resolved, expire = self._run(client, {"1", "2", "3"})
        self.assertEqual(resolved, {})
        self.assertFalse(expire)
        self.assertEqual(len(client.calls), scrap._LIEN_FAIL_FAST)


if __name__ == "__main__":
    unittest.main(verbosity=2)
