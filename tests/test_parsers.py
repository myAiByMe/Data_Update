#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests unitaires des parseurs du scraper AnimeZone (V2.20).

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
import json
import os
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
