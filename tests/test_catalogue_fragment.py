#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests de la route AJAX catalogue fragment.php (V2.25).

Valide :
  1. le chemin rapide JSON : pages fragment.php → fiches data-nom/data-url/
     data-img, fin de pagination par « total » (48 fiches/page),
  2. le CONTRAT DE FALLBACK : HTML au lieu de JSON, total invalide, page
     manquante en milieu de course → None → pagination HTML legacy,
  3. la délégation aux parseurs historiques quand la grille du fragment
     reprend le markup des pages (liens /catalogue/<slug>/).

Lancement : python3 -m unittest tests.test_catalogue_fragment -v
            (depuis la racine du repo Data_Update)
"""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scrap  # noqa: E402

SITE = "https://anime-sama.tv/"


class FakeClient:
    """Se brancher sur fetch_all_catalogues sans réseau (style test_parsers)."""

    def __init__(self, responses):
        self.responses = responses
        self.req_count = 0

    async def get(self, url, **kwargs):
        self.req_count += 1
        return self.responses.get(url, "")


def frag_url(page: int) -> str:
    return f"{SITE}catalogue/fragment.php?page={page}"


def frag_page(first: int, count: int, total: int) -> str:
    """Une page de réponses fragment.php : N cartes .as-carte en attributs."""
    cards = "".join(
        f'<a class="as-carte" data-nom="Anime {first + i}" '
        f'data-url="/catalogue/anime-{first + i}/" '
        f'data-img="/img/{first + i}.jpg"></a>'
        for i in range(count)
    )
    return json.dumps({"liste": f'<div class="grid">{cards}</div>',
                       "total": total, "pagination": "<input max='3'/>"})


class TestFragmentHappyPath(unittest.TestCase):
    def test_total_drives_pagination_and_entries(self):
        # total=100 → 3 pages (48+48+4), 100 fiches uniques, 3 requêtes.
        total = 100
        responses = {
            frag_url(1): frag_page(1, 48, total),
            frag_url(2): frag_page(49, 48, total),
            frag_url(3): frag_page(97, 4, total),
        }
        client = FakeClient(responses)
        entries = asyncio.run(scrap.fetch_all_catalogues(client, SITE))
        self.assertEqual(len(entries), 100)
        self.assertEqual(client.req_count, 3)
        first = entries[0]
        self.assertEqual(first["url"], f"{SITE}catalogue/anime-1/")
        self.assertEqual(first["name"], "Anime 1")
        self.assertEqual(first["image_url"], f"{SITE}img/1.jpg")
        urls = {e["url"] for e in entries}
        self.assertEqual(len(urls), 100)  # aucun doublon

    def test_max_animes_truncates(self):
        responses = {
            frag_url(1): frag_page(1, 48, 100),
            frag_url(2): frag_page(49, 48, 100),
            frag_url(3): frag_page(97, 4, 100),
        }
        client = FakeClient(responses)
        entries = asyncio.run(scrap.fetch_all_catalogues(client, SITE, max_animes=10))
        self.assertEqual(len(entries), 10)


class TestFragmentFallbackContract(unittest.TestCase):
    """Tout écart → None → fetch_all_catalogues bascule en HTML legacy."""

    def _legacy_html_home(self):
        return "<!DOCTYPE html><html><head><title>Catalogue | Anime-Sama</title></head></html>"

    def test_html_instead_of_json_returns_none(self):
        # La route n'existe plus : redirect home / challenge CF = HTML.
        self.assertIsNone(asyncio.run(scrap._fetch_catalogue_fragment(
            FakeClient({frag_url(1): self._legacy_html_home()}), SITE, None, False)))

    def test_empty_response_returns_none(self):
        self.assertIsNone(asyncio.run(scrap._fetch_catalogue_fragment(
            FakeClient({frag_url(1): ""}), SITE, None, False)))

    def test_missing_total_returns_none(self):
        self.assertIsNone(asyncio.run(scrap._fetch_catalogue_fragment(
            FakeClient({frag_url(1): json.dumps({"liste": "<div>x</div>"})}),
            SITE, None, False)))

    def test_zero_total_returns_none(self):
        self.assertIsNone(asyncio.run(scrap._fetch_catalogue_fragment(
            FakeClient({frag_url(1): json.dumps({"liste": "<div>x</div>", "total": 0})}),
            SITE, None, False)))

    def test_missing_midrun_page_returns_none(self):
        # Page 2 illisible → None (le catalogue ne doit jamais être tronqué).
        responses = {
            frag_url(1): frag_page(1, 48, 100),
            frag_url(2): "",  # panne réseau simulée
        }
        self.assertIsNone(asyncio.run(scrap._fetch_catalogue_fragment(
            FakeClient(responses), SITE, None, False)))

    def test_fetch_all_catalogues_falls_back_to_legacy(self):
        # fragment en HTML + legacy en HTML vide → fetch_all_catalogues
        # doit retourner [] SANS lever (bascule silencieuse).
        client = FakeClient({
            frag_url(1): self._legacy_html_home(),
            f"{SITE}catalogue/?page=1": self._legacy_html_home(),
        })
        entries = asyncio.run(scrap.fetch_all_catalogues(client, SITE))
        self.assertEqual(entries, [])


class TestFragmentDelegation(unittest.TestCase):
    def test_generic_markup_delegates_to_legacy_parsers(self):
        # Grille sans attributs data-* : délégation au parseur générique
        # (liens /catalogue/<slug>/ — structure d'URL stable du site).
        liste = ('<div><a href="/catalogue/foo-bar/"><h2>Foo Bar</h2></a>'
                 '<a href="/catalogue/baz/"><img alt="Baz" src="/i.jpg"/></a></div>')
        entries = scrap._parse_fragment_cards(liste, SITE)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["url"], f"{SITE}catalogue/foo-bar/")
        self.assertEqual(entries[1]["name"], "Baz")

    def test_relative_urls_are_joined(self):
        entries = scrap._parse_fragment_cards(
            '<a class="as-carte" data-nom="Rel" data-url="/catalogue/rel/" data-img="i.jpg"></a>',
            SITE)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["url"], f"{SITE}catalogue/rel/")
        self.assertEqual(entries[0]["image_url"], f"{SITE}i.jpg")


class TestFragmentScanFilterV26(unittest.TestCase):
    """V2.26 — les scans ne doivent JAMAIS entrer au catalogue via fragment.

    V2.25 posait categories=set() sur les cartes .as-carte → le filtre
    scans/webtoons (cats & {"Anime","Film"}) n'excluait rien : ~774 fiches
    scans seraient entrées au state puis en DB. Le thème porte le type dans
    des badges .as-badge (fork top_level.py : défaut « Anime » sans badge).
    """

    def test_badge_scans_exclut_et_badge_anime_garde(self):
        liste = (
            '<a class="as-carte" data-nom="A" data-url="/catalogue/a/" data-img="i.jpg">'
            '<span class="as-badge">Anime</span></a>'
            '<a class="as-carte" data-nom="S" data-url="/catalogue/s/" data-img="i.jpg">'
            '<span class="as-badge">Scans</span></a>'
            '<a class="as-carte" data-nom="F" data-url="/catalogue/f/" data-img="i.jpg">'
            '<span class="as-badge">Film</span></a>'
        )
        entries = scrap._parse_fragment_cards(liste, SITE)
        cats = {e["name"]: e["categories"] for e in entries}
        # V2.26 : types remplis → le filtre commun (cats & {"Anime","Film"})
        # exclura S ; A et F restent.
        self.assertEqual(cats["A"], {"Anime"})
        self.assertEqual(cats["S"], {"Scans"})
        self.assertEqual(cats["F"], {"Film"})

    def test_badge_langue_ignore_pas_crash_pas_type_faux(self):
        # badge non-type (langue du thème) : ignoré, pas de type inventé
        liste = (
            '<a class="as-carte" data-nom="A" data-url="/catalogue/a/" data-img="i.jpg">'
            '<span class="as-badge">Vostfr</span><span class="as-badge">Anime</span></a>'
        )
        entries = scrap._parse_fragment_cards(liste, SITE)
        self.assertEqual(entries[0]["categories"], {"Anime"})

    def test_sans_badge_slug_scan_marque_scans(self):
        # sans badge, le slug -scan marque la carte « Scans » → sera exclue
        # par le filtre commun (cf. test_fuite_scan_bloquee_bout_en_bout)
        liste = (
            '<a class="as-carte" data-nom="Scan" data-url="/catalogue/x-scan/" data-img="i.jpg"></a>'
            '<a class="as-carte" data-nom="Ok" data-url="/catalogue/ok/" data-img="i.jpg"></a>'
        )
        entries = scrap._parse_fragment_cards(liste, SITE)
        cats = {e["name"]: e["categories"] for e in entries}
        self.assertEqual(cats["Scan"], {"Scans"})
        self.assertEqual(cats["Ok"], {"Anime"})

    def test_sans_badge_defaut_anime_fork(self):
        # convention du fork : badge absent → type « Anime » (carte gardée)
        entries = scrap._parse_fragment_cards(
            '<a class="as-carte" data-nom="X" data-url="/catalogue/x/" data-img="i.jpg"></a>',
            SITE)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["categories"], {"Anime"})

    def test_include_webtoons_garde_les_scans(self):
        client = FakeClient({frag_url(1): json.dumps({
            "liste": '<a class="as-carte" data-nom="S" data-url="/catalogue/s-scan/" data-img="i.jpg"></a>',
            "total": 1})})
        entries = asyncio.run(scrap._fetch_catalogue_fragment(
            client, SITE, None, True))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["url"], f"{SITE}catalogue/s-scan/")

    def test_fuite_scan_bloquee_bout_en_bout(self):
        # bout-en-bout : 1 scan (slug) + 1 anime → seul l'anime sort du fetch
        client = FakeClient({frag_url(1): json.dumps({
            "liste": (
                '<a class="as-carte" data-nom="S" data-url="/catalogue/s-scan/" data-img="i.jpg"></a>'
                '<a class="as-carte" data-nom="A" data-url="/catalogue/a/" data-img="i.jpg"></a>'
            ),
            "total": 2})})
        entries = asyncio.run(scrap._fetch_catalogue_fragment(
            client, SITE, None, False))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "A")


if __name__ == "__main__":
    unittest.main()
