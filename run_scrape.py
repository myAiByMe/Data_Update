#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_scrape.py — Lanceur avec fallback anti-Cloudflare automatique.

POURQUOI CE WRAPPER ?
  scrap.py N'EXIT JAMAIS en erreur sur un 403 : il retente, puis logue
  « Échec définitif après N retries » et continue (exit 0). Un fallback
  bash naïf « scrap.py || scrap_experimental.py » ne se déclencherait
  donc JAMAIS. Ce wrapper streame la sortie de scrap.py en direct et
  détecte les signaux d'un blocage Cloudflare pour basculer au bon moment.

FLUX :
  Étape 1 — scrap.py (cloudscraper classique) avec tous les arguments
            reçus, SAUF --push (jamais pousser sur HuggingFace une DB
            potentiellement tronquée par des 403).
  Étape 2 — Analyse en direct des logs :
              · exit code != 0 (crash), OU
              · « Échec définitif après » (pages perdues après retries),
              · « Abandon : domaine introuvable » / « Catalogue vide »,
              · « Attention required » / « Just a moment » (pages CF),
              · DB générée avec 0 anime (catalogue entier bloqué)
            → si tout est propre → étape 3, sinon → étape 5.
  Étape 3 — Téléchargement de la DB PUBLIÉE PRÉCÉDENTE + du manifest HF
            (base du patch incrémental V2.20).
  Étape 4 — generate_update.py : compare prev/new → patch incrémental
            (.sqlite.gz, quelques centaines de Ko) + manifest v2, puis
            push de animezone.db + state + manifest + updates/ sur HF.
            (zéro requête anime-sama pendant le push → zéro risque 403).
  Étape 5 — Fallback : scrap_experimental.py (cascade curl_cffi →
            FlareSolverr/Playwright → proxys publics → relais) avec les
            mêmes arguments, --push inclus si demandé. Le fallback publie
            la DB COMPLÈTE avec le manifest v1 (les patchs sont régénérés
            au prochain run réussi) ; le state.json local enrichi par
            scrap.py est PRÉSERVÉ (--pull retiré si le state vient d'être
            modifié).

Usage (mêmes arguments que scrap.py) :
  python run_scrape.py --push --pull --hf $HF_TOKEN
  python run_scrape.py --max-animes 3            # test rapide
"""
import argparse
import logging
import os
import sqlite3
import subprocess
import sys
import time

log = logging.getLogger("run_scrape")

# Signaux d'un blocage Cloudflare / pages définitivement perdues dans les
# logs de scrap.py. Un simple « Cloudflare block ... retry » isolé est
# ignoré (récupérable) ; seuls les échecs TERMINAUX déclenchent le fallback.
FAIL_PATTERNS = [
    "échec définitif après",          # page perdue après tous les retries
    "abandon : domaine introuvable",  # tous les domaines anime-sama bloqués
    "catalogue vide",                 # catalogue inaccessible
    "attention required",             # page challenge Cloudflare (titre)
    "just a moment",                  # challenge CF interstitiel (titre)
]


def run_step(cmd, scan_for=None):
    """Lance la commande, streame stdout+stderr en live (logs Actions),
    retourne (exit_code, lignes_suspectes)."""
    log.info("▶ Commande : %s", " ".join(cmd))
    t0 = time.time()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    hits = []
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        if scan_for:
            low = line.lower()
            for pat in scan_for:
                if pat in low:
                    hits.append(line.rstrip())
                    break
    code = proc.wait()
    log.info("■ Terminé en %d s — exit=%d, signaux CF=%d",
             int(time.time() - t0), code, len(hits))
    return code, hits


def build_args(args, unknown, push=False, pull=False, no_scrap=False):
    """Reconstruit la liste d'arguments pour les sous-scripts."""
    a = ["--db", args.db, "--json", args.json, "--state", args.state,
         "--repo", args.repo]
    if args.max_animes:
        a += ["--max-animes", str(args.max_animes)]
    if args.hf:
        a += ["--hf", args.hf]
    if getattr(args, "mode", None):
        a += ["--mode", args.mode]   # V2.23 — forward explicite (scrap.py l'accepte)
    if no_scrap:
        a.append("--no-scrap")
    if pull:
        a.append("--pull")
    if push:
        a.append("--push")
    return a + unknown


def db_anime_count(db_path):
    """Nombre d'animes dans la DB (0 si vide, -1 si absente/illisible)."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        n = conn.execute("SELECT COUNT(*) FROM anime").fetchone()[0]
        conn.close()
        return n
    except Exception:
        return -1


def download_prev_from_hf(hf_token: str, repo: str, dest_db: str) -> int:
    """V2.20 — télécharge animezone.db + manifest.json publiés précédemment.

    Retourne la db_version précédente (0 si première publication — pas de
    patch possible ce run, l'app fera un download complet).
    """
    import shutil as _sh
    import json as _json
    from huggingface_hub import HfApi, hf_hub_download
    from huggingface_hub.utils import (EntryNotFoundError,
                                       RepositoryNotFoundError)
    if "/" not in repo:
        user = HfApi(token=hf_token).whoami()["name"]
        repo = f"{user}/{repo}"
    from_version = 0
    try:
        mf_local = hf_hub_download(repo_id=repo, filename="manifest.json",
                                   repo_type="dataset", token=hf_token)
        manifest_prev = _json.load(open(mf_local, encoding="utf-8"))
        from_version = int(manifest_prev.get("db_version", 0))
        log.info("Manifest HF précédent : db_version=%d (%d animes)",
                 from_version, manifest_prev.get("total_animes", 0))
    except (EntryNotFoundError, FileNotFoundError):
        log.info("Pas de manifest.json sur HF — première publication de patch")
    except Exception as e:
        log.warning("Lecture manifest HF impossible (%s: %s) — pas de patch ce run",
                    type(e).__name__, e)
        return 0

    if from_version <= 0:
        return 0

    try:
        db_local = hf_hub_download(repo_id=repo, filename="animezone.db",
                                   repo_type="dataset", token=hf_token)
        _sh.copy(db_local, dest_db)
        n = db_anime_count(dest_db)
        log.info("DB précédente téléchargée (%d animes) → %s", n, dest_db)
        if n <= 0:
            return 0
    except (EntryNotFoundError, FileNotFoundError):
        log.info("Pas d'animezone.db sur HF — pas de patch ce run")
        return 0
    except Exception as e:
        log.warning("Téléchargement DB précédente impossible (%s: %s) — pas de patch",
                    type(e).__name__, e)
        return 0
    return from_version


def push_with_patches(args, to_version: int) -> bool:
    """V2.20 — patch incrémental + push (DB complète + patchs + manifest v2).

    Retourne True si le push a réussi."""
    py = sys.executable or "python3"
    prev_db = "animezone_prev.db"

    from_version = download_prev_from_hf(args.hf, args.repo, prev_db)
    cmd = [py, "generate_update.py", "--new", args.db, "--manifest", "manifest.json",
           "--updates-dir", "updates/", "--to-version", str(to_version),
           "--hf", args.hf, "--repo", args.repo, "--state", args.state, "--push"]
    if from_version > 0 and os.path.exists(prev_db) and db_anime_count(prev_db) > 0:
        cmd += ["--prev", prev_db, "--from-version", str(from_version)]
    else:
        # pas de base de comparaison : manifest sans patch (download complet
        # côté app) — le prochain run réussi régénérera les patchs
        cmd += ["--prev", prev_db if os.path.exists(prev_db) else args.db,
                "--from-version", str(from_version or to_version)]
    code, _ = run_step(cmd)
    return code == 0


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] run_scrape: %(message)s",
        datefmt="%H:%M:%S",
    )

    parser = argparse.ArgumentParser(
        description="Lanceur scrap.py → fallback scrap_experimental.py")
    # mêmes options que scrap.py (transparence totale)
    parser.add_argument("--db", default="animezone.db")
    parser.add_argument("--json", default="animezone.json")
    parser.add_argument("--state", default="state.json")
    parser.add_argument("--max-animes", type=int, default=None)
    parser.add_argument("--no-scrap", action="store_true")
    parser.add_argument("--hf", default=None)
    parser.add_argument("--repo", default="animezone-catalog")
    parser.add_argument("--mode", choices=["incremental", "full"],
                        default="incremental",
                        help="Forwardé à scrap.py (incremental|full) — V2.23 : "
                             "déclaré pour supprimer le warning CI")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--pull", action="store_true")
    args, unknown = parser.parse_known_args()
    if unknown:
        log.warning("Arguments non reconnus (forwardés tels quels) : %s", unknown)

    py = sys.executable or "python3"

    # ── Mode --no-scrap : aucune requête anime-sama → pas de fallback utile
    if args.no_scrap:
        code, _ = run_step([py, "scrap.py"] + build_args(
            args, unknown, push=args.push, pull=args.pull, no_scrap=True))
        sys.exit(code)

    state_mtime = os.path.getmtime(args.state) if os.path.exists(args.state) else 0

    # ── Étape 1 : scrap.py classique (sans --push)
    log.info("═══ Étape 1/2 : scrap.py (cloudscraper classique) ═══")
    code1, hits = run_step(
        [py, "scrap.py"] + build_args(args, unknown, pull=args.pull),
        scan_for=FAIL_PATTERNS,
    )
    state_frais = (os.path.exists(args.state)
                   and os.path.getmtime(args.state) > state_mtime)

    # ── Verdict
    animes = db_anime_count(args.db)
    problemes = []
    if code1 != 0:
        problemes.append(f"exit={code1}")
    if hits:
        problemes.append(f"{len(hits)} signal(aux) Cloudflare")
    if animes <= 0:
        problemes.append(f"DB {animes} anime(s) (catalogue bloqué ?)")
    for h in hits:
        log.warning("Signal CF : %s", h)

    if not problemes:
        # ── Étape 2-4 : patch incrémental + push propre (zéro 403 possible)
        if args.push:
            log.info("═══ Étape 3-4/5 : patch incrémental + push ═══")
            ok = push_with_patches(args, int(time.time()))
            if ok:
                log.info("✅ Push terminé (DB complète + patchs + manifest v2)")
                sys.exit(0)
            log.error("❌ Push/patch en échec (exit=1) — voir logs")
            sys.exit(1)
        log.info("✅ Scrap propre, rien à faire de plus")
        sys.exit(0)

    # ── Fallback
    log.warning("⚠️ Problèmes détectés : %s → FALLBACK scrap_experimental.py",
                ", ".join(problemes))
    fb_args = build_args(args, unknown, push=args.push,
                         pull=args.pull and not state_frais)
    if not state_frais and args.pull:
        log.info("--pull conservé (state local intact)")
    elif state_frais:
        log.info("--pull retiré pour le fallback : le state.json local vient "
                 "d'être enrichi par scrap.py, un pull HF l'écraserait")

    log.info("═══ Fallback : scrap_experimental.py (cascade anti-Cloudflare) ═══")
    code_fb, _ = run_step([py, "scrap_experimental.py"] + fb_args)
    if code_fb == 0:
        log.info("✅ Fallback réussi — scrap anti-Cloudflare complet")
    else:
        log.error("❌ Fallback en échec aussi (exit=%d) — voir artifacts", code_fb)
    sys.exit(code_fb)


if __name__ == "__main__":
    main()
