#!/usr/bin/env python3
"""generate_update.py — patchs incrémentaux pour AnimeZone (V2.20).

PROBLÈME : l'app télécharge TOUTE la DB (≈ 36 Mo) à chaque mise à jour
quotidienne alors que le contenu change de ~0,1 %/jour.

SOLUTION : après chaque run, on compare la DB nouvellement générée avec la
DB PUBLIÉE PRÉCÉDENTE (téléchargée de HuggingFace avant le push) et on
produit :
  updates/update_<from>_<to>.sqlite.gz   — le patch (même schéma que la DB,
      contenant SEULEMENT les fiches ajoutées/modifiées + tables meta)
  updates/update_<from>_<to>.json        — résumé lisible (debug/log)
  manifest.json                          — v2 : + schema_version + patches[]

CONTRAT DU PATCH (schema_version 1) :
  Le fichier .sqlite (avant gzip) a le même schéma que animezone.db plus :
    patch_meta(key TEXT PRIMARY KEY, value TEXT)
        from_db_version / to_db_version / schema_version / counts…
    patch_replace_ids(anime_id INTEGER PRIMARY KEY)   — fiches ajoutées ou
        modifiées : la fiche locale DOIT être supprimée (toutes ses lignes
        filles : episode_url, episode, season, anime_genre) puis réinsérée
        depuis les tables du patch.
    patch_removed_ids(anime_id INTEGER PRIMARY KEY)   — fiches retirées du
        catalogue : supprimées localement.
    patch_renames(old_anime_id INTEGER, new_anime_id INTEGER) — paires
        ancien→nouvel id pour une même fiche (migration de domaine) : côté
        app, les données user (favoris, téléchargements, progression) qui
        référencent old_anime_id sont réassignées à new_anime_id.
  Les ids de genre du patch peuvent différer de la DB locale → l'app
  résout par genre.name_normalized (le patch embarque les lignes genre
  utilisées).

MERGE (côté app, en UNE transaction, avec backup .bak avant) :
  ATTACH patch.db AS p;
  -- suppression filles des fiches remplacées/retirées
  DELETE FROM episode_url WHERE episode_id IN (
      SELECT e.id FROM episode e JOIN season s ON e.season_id = s.id
      WHERE s.anime_id IN (SELECT anime_id FROM p.patch_replace_ids
                           UNION SELECT anime_id FROM p.patch_removed_ids));
  DELETE FROM episode WHERE season_id IN (
      SELECT id FROM season WHERE anime_id IN (SELECT anime_id FROM p.patch_replace_ids
                                               UNION SELECT anime_id FROM p.patch_removed_ids));
  DELETE FROM season WHERE anime_id IN (...idem...);
  DELETE FROM anime_genre WHERE anime_id IN (...idem...);
  DELETE FROM anime WHERE anime_id IN (...idem...);
  INSERT OR REPLACE INTO anime SELECT * FROM p.anime;
  INSERT OR IGNORE INTO genre (name, name_normalized) SELECT name, name_normalized FROM p.genre;
  INSERT INTO anime_genre SELECT ag.anime_id, g2.id FROM p.anime_genre ag
      JOIN p.genre g ON g.id = ag.genre_id
      JOIN genre g2 ON g2.name_normalized = g.name_normalized;
  -- réassignation user_data : UPDATE ... SET anime_id = new WHERE anime_id = old
  DETACH p;  -- puis integrity_check, sinon restauration du .bak

Usage :
  python generate_update.py --prev animezone_prev.db --new animezone.db \
      --from-version 1735123456 --to-version 1735210000 \
      --updates-dir updates/ --manifest manifest.json [--push --hf TOKEN --repo ...]
"""
import argparse
import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import time

# SCHEMA = le schéma complet de animezone.db (même structure que la DB main)
# obligatoire : le patch est ATTACHé par l'app et ses tables anime/genre/
# season/episode/episode_url sont lues directement par le merge SQL.
from scrap import SCHEMA

log = logging.getLogger("generate_update")

PATCH_SCHEMA_VERSION = 1
PATCH_TABLES = SCHEMA + """
CREATE TABLE IF NOT EXISTS patch_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS patch_replace_ids (anime_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS patch_removed_ids (anime_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS patch_renames (
    old_anime_id INTEGER PRIMARY KEY,
    new_anime_id INTEGER NOT NULL
);
"""


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def open_ro(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def copy_anime_into_patch(cur_new, cur_patch, anime_id: int):
    """Copie une fiche complète (anime + genres + saisons + épisodes + URLs)
    depuis new.db vers le patch."""
    anime = cur_new.execute(
        "SELECT * FROM anime WHERE anime_id = ?", (anime_id,)).fetchone()
    if anime is None:
        return
    cols = [d[0] for d in cur_new.execute("SELECT * FROM anime LIMIT 1").description]
    cur_patch.execute(
        f"INSERT OR REPLACE INTO anime ({', '.join(cols)}) "
        f"VALUES ({', '.join('?' * len(cols))})",
        tuple(anime[c] for c in cols))

    for g in cur_new.execute(
            "SELECT g.id, g.name, g.name_normalized FROM anime_genre ag "
            "JOIN genre g ON g.id = ag.genre_id WHERE ag.anime_id = ?",
            (anime_id,)).fetchall():
        cur_patch.execute(
            "INSERT OR IGNORE INTO genre (id, name, name_normalized) "
            "VALUES (?, ?, ?)", (g["id"], g["name"], g["name_normalized"]))
        cur_patch.execute(
            "INSERT OR REPLACE INTO anime_genre (anime_id, genre_id) "
            "VALUES (?, ?)", (anime_id, g["id"]))

    for season in cur_new.execute(
            "SELECT * FROM season WHERE anime_id = ?", (anime_id,)).fetchall():
        cur_patch.execute(
            "INSERT INTO season (id, anime_id, season_number, name) "
            "VALUES (?, ?, ?, ?)",
            (season["id"], season["anime_id"], season["season_number"],
             season["name"]))
        for ep in cur_new.execute(
                "SELECT * FROM episode WHERE season_id = ?",
                (season["id"],)).fetchall():
            cur_patch.execute(
                "INSERT INTO episode (id, season_id, episode_number, title, "
                "description, duration, languages) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ep["id"], ep["season_id"], ep["episode_number"], ep["title"],
                 ep["description"], ep["duration"], ep["languages"]))
            for u in cur_new.execute(
                    "SELECT * FROM episode_url WHERE episode_id = ?",
                    (ep["id"],)).fetchall():
                cur_patch.execute(
                    "INSERT INTO episode_url (id, episode_id, language, url, "
                    "url_position, host) VALUES (?, ?, ?, ?, ?, ?)",
                    (u["id"], u["episode_id"], u["language"], u["url"],
                     u["url_position"], u["host"]))


def build_patch(prev_db: str, new_db: str, from_version: int, to_version: int,
                updates_dir: str) -> dict | None:
    """Compare les deux DB et écrit le patch. Retourne le résumé, ou None
    s'il n'y a RIEN à mettre à jour."""
    conn_prev = open_ro(prev_db)
    conn_new = open_ro(new_db)
    cp, cn = conn_prev.cursor(), conn_new.cursor()

    prev_raw = dict(cp.execute(
        "SELECT anime_id, raw_json FROM anime").fetchall())
    new_raw = dict(cn.execute(
        "SELECT anime_id, raw_json FROM anime").fetchall())
    prev_titles = dict(cp.execute(
        "SELECT anime_id, title_normalized FROM anime").fetchall())
    new_titles = dict(cn.execute(
        "SELECT anime_id, title_normalized FROM anime").fetchall())

    prev_ids = set(prev_raw)
    new_ids = set(new_raw)
    added = sorted(new_ids - prev_ids)
    removed = sorted(prev_ids - new_ids)
    modified = sorted(
        i for i in (prev_ids & new_ids)
        if hashlib.md5(prev_raw[i].encode("utf-8")).hexdigest()
        != hashlib.md5(new_raw[i].encode("utf-8")).hexdigest())

    if not added and not modified and not removed:
        conn_prev.close()
        conn_new.close()
        log.info("Aucun changement entre %s et %s — pas de patch", prev_db, new_db)
        return None

    # renames : une fiche retirée ET une fiche ajoutée ont le même
    # title_normalized → c'est la même œuvre avec une nouvelle URL
    new_by_title = {new_titles[i]: i for i in added if i in new_titles}
    renames = {}
    removed_only = []
    for old_id in removed:
        t = prev_titles.get(old_id)
        new_id = new_by_title.get(t) if t else None
        if new_id is not None:
            renames[old_id] = new_id
        else:
            removed_only.append(old_id)

    os.makedirs(updates_dir, exist_ok=True)
    patch_path = os.path.join(updates_dir, f"update_{from_version}_{to_version}.sqlite")
    gz_path = patch_path + ".gz"
    json_path = os.path.join(updates_dir, f"update_{from_version}_{to_version}.json")
    if os.path.exists(patch_path):
        os.remove(patch_path)

    conn_patch = sqlite3.connect(patch_path)
    cur = conn_patch.cursor()
    cur.executescript(PATCH_TABLES)

    for anime_id in added + modified:
        copy_anime_into_patch(cn, cur, anime_id)
        cur.execute("INSERT OR REPLACE INTO patch_replace_ids (anime_id) VALUES (?)",
                    (anime_id,))
    for anime_id in removed_only:
        cur.execute("INSERT OR REPLACE INTO patch_removed_ids (anime_id) VALUES (?)",
                    (anime_id,))
    for old_id, new_id in renames.items():
        cur.execute("INSERT OR REPLACE INTO patch_renames (old_anime_id, new_anime_id) "
                    "VALUES (?, ?)", (old_id, new_id))

    eps_prev = cp.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    eps_new = cn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    urls_new = cn.execute("SELECT COUNT(*) FROM episode_url").fetchone()[0]
    meta = {
        "schema_version": PATCH_SCHEMA_VERSION,
        "from_db_version": from_version,
        "to_db_version": to_version,
        "animes_added": len(added),
        "animes_modified": len(modified),
        "animes_removed": len(removed_only),
        "animes_renamed": len(renames),
        "episodes_prev": eps_prev,
        "episodes_new": eps_new,
        "generated_at": int(time.time()),
    }
    for k, v in meta.items():
        cur.execute("INSERT OR REPLACE INTO patch_meta (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)))
    cur.execute("CREATE INDEX IF NOT EXISTS idx_patch_season_anime ON season(anime_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_patch_episode_season ON episode(season_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_patch_eu_ep ON episode_url(episode_id)")
    conn_patch.commit()

    # intégrité du patch avant publication
    ok = cur.execute("PRAGMA integrity_check").fetchone()[0]
    conn_patch.close()
    if ok != "ok":
        os.remove(patch_path)
        raise RuntimeError(f"Patch corrompu (integrity_check: {ok})")

    with gzip.open(gz_path, "wb", compresslevel=9) as gz, \
            open(patch_path, "rb") as f:
        shutil.copyfileobj(f, gz)
    os.remove(patch_path)

    # résumé lisible
    def _title(ids, raws):
        out = {}
        for i in ids[:200]:
            try:
                out[str(i)] = json.loads(raws[i]).get("title", "")
            except Exception:
                out[str(i)] = "?"
        return out

    summary = {
        **meta,
        "patch_file": os.path.basename(gz_path),
        "patch_sha256": sha256_of(gz_path),
        "patch_bytes": os.path.getsize(gz_path),
        "added_titles": _title(added, new_raw),
        "removed_ids": removed_only,
        "renames": {str(k): v for k, v in renames.items()},
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    conn_prev.close()
    conn_new.close()
    log.info(
        "Patch écrit : %s (%d o compressé) — +%d animes, ~%d modifiés, "
        "-%d retirés, %d renommés, épisodes %d → %d",
        os.path.basename(gz_path), summary["patch_bytes"], len(added),
        len(modified), len(removed_only), len(renames), eps_prev, eps_new)
    return summary


def build_manifest(new_db: str, patches: list[dict]) -> dict:
    """manifest.json v2 : toutes les infos de la DB complète + la liste des
    patchs disponibles (l'app applique le premier patch dont from == sa
    version locale, sinon télécharge la DB complète)."""
    sha = sha256_of(new_db)
    conn = open_ro(new_db)
    c = conn.cursor()
    manifest = {
        "schema_version": 2,
        "db_version": int(time.time()),
        "last_update": int(time.time()),
        "total_animes": c.execute("SELECT COUNT(*) FROM anime").fetchone()[0],
        "total_episodes": c.execute("SELECT COUNT(*) FROM episode").fetchone()[0],
        "total_urls": c.execute("SELECT COUNT(*) FROM episode_url").fetchone()[0],
        "db_sha256": sha,
        "db_size_bytes": os.path.getsize(new_db),
        "patches": patches,
    }
    conn.close()
    return manifest


def push_hf(hf_token: str, repo: str, db_path: str, state_path: str,
            manifest: dict, updates_dir: str):
    from huggingface_hub import HfApi
    api = HfApi(token=hf_token)
    if "/" not in repo:
        user = api.whoami()["name"]
        repo = f"{user}/{repo}"
    api.create_repo(repo_id=repo, repo_type="dataset", private=True, exist_ok=True)

    api.upload_file(path_or_fileobj=db_path, path_in_repo="animezone.db",
                    repo_id=repo, repo_type="dataset")
    log.info("✓ animezone.db poussée")
    if os.path.exists(state_path):
        api.upload_file(path_or_fileobj=state_path, path_in_repo="state.json",
                        repo_id=repo, repo_type="dataset")
        log.info("✓ state.json poussé")

    manifest_path = os.path.join(updates_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    api.upload_file(path_or_fileobj=manifest_path, path_in_repo="manifest.json",
                    repo_id=repo, repo_type="dataset")
    log.info("✓ manifest.json v2 poussé (%d patchs)", len(manifest.get("patches", [])))

    for fn in sorted(os.listdir(updates_dir)):
        if fn.startswith("update_") and (fn.endswith(".gz") or fn.endswith(".json")):
            api.upload_file(path_or_fileobj=os.path.join(updates_dir, fn),
                            path_in_repo=f"updates/{fn}", repo_id=repo,
                            repo_type="dataset")
    log.info("✓ patchs poussés dans updates/")


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(
        description="Génère les patchs incrémentaux + manifest v2")
    parser.add_argument("--prev", required=True, help="DB publiée précédente")
    parser.add_argument("--new", required=True, help="DB nouvellement générée")
    parser.add_argument("--from-version", type=int, required=True,
                        help="db_version de la DB prev (manifest HF)")
    parser.add_argument("--to-version", type=int, required=True,
                        help="db_version de la nouvelle DB")
    parser.add_argument("--updates-dir", default="updates/")
    parser.add_argument("--manifest", default="manifest.json",
                        help="Sortie manifest.json v2")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--hf", help="Token HuggingFace")
    parser.add_argument("--repo", default="animezone-catalog")
    parser.add_argument("--state", default="state.json")
    parser.add_argument("--keep-patches", type=int, default=8,
                        help="Nombre de patchs conservés dans le manifest")
    args = parser.parse_args()

    summary = build_patch(args.prev, args.new, args.from_version,
                          args.to_version, args.updates_dir)

    # manifest v2 : patchs précédents (fichiers encore présents) + le nouveau
    existing_patches = []
    if os.path.exists(args.manifest):
        try:
            old = json.load(open(args.manifest, encoding="utf-8"))
            existing_patches = old.get("patches", [])
        except Exception:
            existing_patches = []
    if summary:
        new_patch = {
            "from_db_version": args.from_version,
            "to_db_version": args.to_version,
            "file": f"updates/{summary['patch_file']}",
            "sha256": summary["patch_sha256"],
            "bytes": summary["patch_bytes"],
            "animes_added": summary["animes_added"],
            "animes_modified": summary["animes_modified"],
            "animes_removed": summary["animes_removed"],
        }
        existing_patches = [p for p in existing_patches
                            if p.get("to_db_version") != args.to_version]
        existing_patches.append(new_patch)
    existing_patches = sorted(existing_patches,
                              key=lambda p: p.get("from_db_version", 0))[-args.keep_patches:]

    manifest = build_manifest(args.new, existing_patches)
    with open(args.manifest, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    log.info("Manifest v2 écrit : %d animes, %d épisodes, %d patchs disponibles",
             manifest["total_animes"], manifest["total_episodes"],
             len(existing_patches))

    if args.push:
        if not args.hf:
            log.error("--push sans --hf : push annulé")
            sys.exit(1)
        push_hf(args.hf, args.repo, args.new, args.state, manifest,
                args.updates_dir)


if __name__ == "__main__":
    main()
