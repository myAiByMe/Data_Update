#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test de bout en bout du système de patchs incrémentaux (V2.20).

Valide le CONTRAT data ↔ app :
  1. construit prev.db et new.db via write_db() de scrap.py (schéma réel)
  2. génère le patch (generate_update.build_patch)
  3. simule EXACTEMENT le merge SQL que DBUpdater.kt exécute sur la DB locale
     de l'app (ATTACH p + DELETE/INSERT en une transaction)
  4. vérifie que la DB locale après merge == new.db (par fiche, hash raw_json)

Lancement : python3 -m unittest tests.test_patch_e2e -v
"""
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import generate_update as GU  # noqa: E402
from scrap import stable_anime_id, write_db  # noqa: E402

WORK = tempfile.mkdtemp(prefix="az_patch_test_")

U_A = "https://anime-sama.tv/catalogue/anime-a/"
U_B = "https://anime-sama.tv/catalogue/anime-b/"
U_C = "https://anime-sama.tv/catalogue/anime-c/"
U_D = "https://anime-sama.tv/catalogue/anime-d/"
U_C_NEW = "https://anime-sama.tv/catalogue/anime-c-film/"


def ep(num, lang="VOSTFR"):
    return {
        "episode_number": num,
        "title": f"Episode {num}",
        "languages": [lang],
        "urls": {lang: [{"host": "sibnet", "url": f"https://video.sibnet.ru/x{num}"}]},
    }


def anime(url, title, seasons):
    return {
        "anime_id": stable_anime_id(url),
        "title": title,
        "original_title": None,
        "alternative_titles": [title + " alt"],
        "description": "desc " + title,
        "image": "https://cdn.jsdelivr.net/gh/Anime-Sama/IMG@img/contenu/x.jpg",
        "image_url": "https://cdn.jsdelivr.net/gh/Anime-Sama/IMG@img/contenu/x.jpg",
        "year": 2025,
        "status": None,
        "rating": 0,
        "featured": 0,
        "has_episodes": 1 if seasons else 0,
        "seasons_fetched": 1,
        "genres": ["Action"],
        "languages": ["VOSTFR"],
        "seasons": [{"season_number": n, "name": f"Saison {n}", "episodes": e}
                    for n, e in seasons.items()],
    }


def build_test_dbs():
    prev = [
        anime(U_A, "Anime A", {1: [ep(1), ep(2)]}),
        anime(U_B, "Anime B", {1: [ep(1)]}),
        anime(U_C, "Anime C", {1: [ep(1), ep(2), ep(3)]}),
    ]
    new = [
        anime(U_A, "Anime A", {1: [ep(1), ep(2), ep(3)]}),   # modifié (+1 ép)
        anime(U_B, "Anime B", {1: [ep(1)]}),                 # inchangé
        # Anime C retiré (renommé → U_C_NEW)
        anime(U_D, "Anime D", {1: [ep(1)], 2: [ep(1), ep(2)]}),  # nouveau
        anime(U_C_NEW, "Anime C", {99: [ep(1)]}),            # renommé
    ]
    prev_db = os.path.join(WORK, "prev.db")
    new_db = os.path.join(WORK, "new.db")
    write_db(prev_db, prev)
    write_db(new_db, new)
    return prev_db, new_db


class TestPatchE2E(unittest.TestCase):
    """Contrat patch : génération + merge app → DB locale == DB new."""

    @classmethod
    def setUpClass(cls):
        cls.prev_db, cls.new_db = build_test_dbs()
        cls.summary = GU.build_patch(
            cls.prev_db, cls.new_db,
            from_version=1735123456, to_version=1735200000, updates_dir=WORK)
        assert cls.summary is not None, "un patch devait être généré"
        # décompresse le patch (.gz → .sqlite)
        cls.patch_db = os.path.join(WORK, "update.patch.sqlite")
        with gzip.open(os.path.join(WORK, cls.summary["patch_file"]), "rb") as gz, \
                open(cls.patch_db, "wb") as out:
            shutil.copyfileobj(gz, out)
        # DB "locale" de l'app = copie de prev
        cls.locale = os.path.join(WORK, "locale.db")
        shutil.copy(cls.prev_db, cls.locale)

    def test_01_summary_counts(self):
        s = self.summary
        self.assertEqual(s["animes_added"], 2)      # Anime D + C renommée
        self.assertEqual(s["animes_modified"], 1)   # Anime A (+1 épisode)
        self.assertEqual(s["animes_removed"], 0)    # C → renommée, pas retirée
        self.assertEqual(s["animes_renamed"], 1)
        self.assertEqual(s["episodes_prev"], 6)
        self.assertEqual(s["episodes_new"], 8)
        self.assertGreater(s["patch_bytes"], 0)
        self.assertLess(s["patch_bytes"],
                        os.path.getsize(self.new_db))  # patch < DB complète

    def test_02_patch_integrity_and_meta(self):
        conn = sqlite3.connect(self.patch_db)
        ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
        self.assertEqual(ic, "ok")
        meta = dict(conn.execute(
            "SELECT key, value FROM patch_meta").fetchall())
        self.assertEqual(json.loads(meta["schema_version"]), 1)
        self.assertEqual(json.loads(meta["from_db_version"]), 1735123456)
        self.assertEqual(json.loads(meta["to_db_version"]), 1735200000)
        renames = conn.execute(
            "SELECT old_anime_id, new_anime_id FROM patch_renames").fetchall()
        self.assertEqual(len(renames), 1)
        self.assertEqual(renames[0][0], stable_anime_id(U_C))
        self.assertEqual(renames[0][1], stable_anime_id(U_C_NEW))
        conn.close()

    def test_03_merge_app_equivalent(self):
        """Le merge EXACT que DBUpdater.kt exécute (cf applyPatchToDb)."""
        conn = sqlite3.connect(self.locale)
        conn.execute("ATTACH DATABASE ? AS p", (self.patch_db,))
        cur = conn.cursor()
        ids_cond = ("(SELECT anime_id FROM p.patch_replace_ids "
                    "UNION SELECT anime_id FROM p.patch_removed_ids "
                    "UNION SELECT old_anime_id FROM p.patch_renames)")
        cur.execute("BEGIN")
        cur.execute(f"DELETE FROM episode_url WHERE episode_id IN "
                    f"(SELECT e.id FROM episode e JOIN season s ON e.season_id=s.id "
                    f"WHERE s.anime_id IN {ids_cond})")
        cur.execute(f"DELETE FROM episode WHERE season_id IN "
                    f"(SELECT id FROM season WHERE anime_id IN {ids_cond})")
        cur.execute(f"DELETE FROM season WHERE anime_id IN {ids_cond}")
        cur.execute(f"DELETE FROM anime_genre WHERE anime_id IN {ids_cond}")
        cur.execute(f"DELETE FROM anime WHERE anime_id IN {ids_cond}")
        cur.execute("INSERT OR REPLACE INTO anime "
                    "(anime_id, title, title_normalized, original_title, "
                    "alternative_titles, description, image, image_url, year, "
                    "status, rating, featured, has_episodes, seasons_fetched, "
                    "languages, raw_json) "
                    "SELECT anime_id, title, title_normalized, original_title, "
                    "alternative_titles, description, image, image_url, year, "
                    "status, rating, featured, has_episodes, seasons_fetched, "
                    "languages, raw_json FROM p.anime")
        cur.execute("INSERT OR IGNORE INTO genre (name, name_normalized) "
                    "SELECT name, name_normalized FROM p.genre")
        cur.execute("INSERT OR IGNORE INTO anime_genre (anime_id, genre_id) "
                    "SELECT ag.anime_id, g2.id FROM p.anime_genre ag "
                    "JOIN p.genre g ON g.id = ag.genre_id "
                    "JOIN main.genre g2 ON g2.name_normalized = g.name_normalized")
        cur.execute("INSERT INTO season (anime_id, season_number, name) "
                    "SELECT s.anime_id, s.season_number, s.name FROM p.season s "
                    "WHERE s.anime_id IN (SELECT anime_id FROM p.patch_replace_ids)")
        cur.execute("INSERT INTO episode (season_id, episode_number, title, "
                    "description, duration, languages) "
                    "SELECT s2.id, e.episode_number, e.title, e.description, "
                    "e.duration, e.languages FROM p.episode e "
                    "JOIN p.season s ON e.season_id = s.id "
                    "JOIN main.season s2 ON s2.anime_id = s.anime_id "
                    "AND s2.season_number = s.season_number "
                    "AND (s2.name IS s.name OR (s2.name IS NULL AND s.name IS NULL)) "
                    "WHERE s.anime_id IN (SELECT anime_id FROM p.patch_replace_ids)")
        cur.execute("INSERT INTO episode_url (episode_id, language, url, "
                    "url_position, host) "
                    "SELECT e2.id, u.language, u.url, u.url_position, u.host "
                    "FROM p.episode_url u "
                    "JOIN p.episode e ON u.episode_id = e.id "
                    "JOIN p.season s ON e.season_id = s.id "
                    "JOIN main.season s2 ON s2.anime_id = s.anime_id "
                    "AND s2.season_number = s.season_number "
                    "AND (s2.name IS s.name OR (s2.name IS NULL AND s.name IS NULL)) "
                    "JOIN main.episode e2 ON e2.season_id = s2.id "
                    "AND e2.episode_number = e.episode_number "
                    "WHERE s.anime_id IN (SELECT anime_id FROM p.patch_replace_ids)")
        # remap renames des données user (simulé : table favorite)
        cur.execute("CREATE TABLE IF NOT EXISTS favorite (anime_id INTEGER)")
        cur.execute("INSERT INTO favorite (anime_id) VALUES (?)",
                    (stable_anime_id(U_C),))
        for old_id, new_id in cur.execute(
                "SELECT old_anime_id, new_anime_id FROM p.patch_renames").fetchall():
            cur.execute("UPDATE favorite SET anime_id=? WHERE anime_id=?",
                        (new_id, old_id))
        ic = cur.execute("PRAGMA integrity_check").fetchone()[0]
        conn.commit()
        conn.execute("DETACH DATABASE p")
        conn.close()
        self.assertEqual(ic, "ok")

    def test_04_locale_equals_new(self):
        conn = sqlite3.connect(self.locale)
        local = dict(conn.execute("SELECT anime_id, raw_json FROM anime").fetchall())
        n_eps_local = conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
        n_ga_local = conn.execute("SELECT COUNT(*) FROM anime_genre").fetchone()[0]
        fav = conn.execute("SELECT anime_id FROM favorite").fetchone()[0]
        conn.close()
        conn2 = sqlite3.connect(self.new_db)
        ref = dict(conn2.execute("SELECT anime_id, raw_json FROM anime").fetchall())
        n_eps_ref = conn2.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
        n_ga_ref = conn2.execute("SELECT COUNT(*) FROM anime_genre").fetchone()[0]
        conn2.close()
        self.assertEqual(set(local), set(ref))
        for aid in ref:
            self.assertEqual(
                hashlib.md5(local[aid].encode()).hexdigest(),
                hashlib.md5(ref[aid].encode()).hexdigest(),
                f"raw_json diffère pour {aid}")
        self.assertEqual(n_eps_local, n_eps_ref)
        self.assertEqual(n_ga_local, n_ga_ref)
        # remap renames : le favori pointe vers le nouvel id
        self.assertEqual(fav, stable_anime_id(U_C_NEW))


if __name__ == "__main__":
    unittest.main(verbosity=2)
