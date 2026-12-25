#!/usr/bin/env python3
"""Diagnostic ciblé des fiches anime-sama — POURQUOI 0 SAISON ?

Fetch N fiches représentatives (cibles user + fiches KO + fiches OK) avec le
même client que le run réel (cloudscraper), dump le HTML BRUT, et analyse la
page avec TOUS les mécanismes de listing connus :

  1. parse_seasons_from_page (scrap.py V2.20, pattern panneauAnime/panneauFilm)
  2. regex Sky-NiniKo (repo anime-sama_api, commité 2026-12-20)
  3. INVENTAIRE COMPLET des appels panneau*() dans les <script> inline
  4. liens <a href> contenant /saison-N | /film/ | /scans-N
  5. boutons (onclick) + div class*=saison
  6. détection de la page (titre, taille, scripts, marqueurs fiche)

Sortie :
  diagnostics/<slug>.html   — HTML brut de chaque fiche (pour analyse offline)
  diagnostics/rapport.json  — résumé machine-lisible
  log console               — verdict par fiche

Usage local :   python diag_fiches.py
Usage Actions : .github/workflows/diag.yml (commit le dossier diagnostics/)
"""
import asyncio
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scrap import (  # noqa: E402
    ScraperClient,
    parse_seasons_from_page,
    remove_some_js_comments,
)

OUT_DIR = os.environ.get("DIAG_OUT", "diagnostics")

# Fiches à inspecter : (slug, "pourquoi")
TARGETS = [
    # Les 3 fiches de test demandées par l'utilisateur
    ("arcane", "cible-user (state: 2 saisons conservées)"),
    ("rick-et-morty", "cible-user (state: 0 saison)"),
    ("fool-night", "cible-user (state: 0 saison)"),
    # Fiches KO variées (0 saison au state, re-scrapées récemment)
    ("ben-10", "KO-varié (série US)"),
    ("batman", "KO-varié"),
    ("junji-ito-collection", "KO-varié (scan ?)"),
    ("foot-2-rue", "KO-varié (série FR)"),
    ("kaiba", "KO-varié (anime JP classique)"),
    # Fiches OK (contrôles positifs — le parse marche pour elles)
    ("naruto-shippuden", "OK-canal (2+ saisons)"),
    ("5-cm-per-second", "OK-film (panneauFilm)"),
    ("american-dad", "OK-série US (même famille que rick-et-morty)"),
    ("galaxy-express-999", "OK-multi (117 eps)"),
]


def analyse_page(html: str, base_url: str) -> dict:
    """Analyse exhaustive du HTML d'une fiche."""
    r: dict = {}
    html_clean = remove_some_js_comments(html)

    # 1) notre parseur V2.20
    try:
        seasons_ours = parse_seasons_from_page(html, base_url)
        r["parse_v220"] = [s["name"] + " -> " + s["url"] for s in seasons_ours]
    except Exception as e:
        r["parse_v220"] = f"ERREUR: {e}"

    # 2) regex Sky-NiniKo
    try:
        seasons_sn = re.findall(
            r'panneauAnime\("(.+?)", *"(.+?)(?:vostfr|vf)"\);?', html_clean
        )
        r["parse_skyniniko"] = [
            f"{n} -> {l}" for n, l in seasons_sn[:10]
        ]
    except Exception as e:
        r["parse_skyniniko"] = f"ERREUR: {e}"

    # 3) inventaire COMPLET des appels panneau*()
    calls = Counter()
    samples: dict[str, list[str]] = {}
    for fn, args in re.findall(r"(panneau\w*)\s*\(([^)]{0,300})\)", html_clean):
        calls[fn] += 1
        samples.setdefault(fn, [])
        if len(samples[fn]) < 5:
            samples[fn].append(args[:160])
    r["panneau_calls"] = dict(calls)
    r["panneau_samples"] = samples

    # 3bis) autres fonctions JS "connues" qui pourraient remplacer panneau*
    for fn in ("seasonPanel", "addSeason", "listSeasons", "setSeasons",
               "panel", "Panel", "season_list", "loadSeasons"):
        n = len(re.findall(rf"\b{fn}\s*\(", html_clean))
        if n:
            r.setdefault("autres_fonctions", {})[fn] = n

    # 4) liens <a href> avec saison/film/scans
    hrefs = Counter()
    href_samples: dict[str, list[str]] = {}
    for href in re.findall(r'href=["\']([^"\']+)["\']', html):
        low = href.lower()
        for tag in ("/saison-", "/film/", "/scans-", "/scan-", "/oav",
                    "/webtoon-", "vostfr", "/vf"):
            if tag in low:
                hrefs[tag] += 1
                href_samples.setdefault(tag, [])
                if len(href_samples[tag]) < 4:
                    href_samples[tag].append(href[:120])
                break
    r["href_par_type"] = dict(hrefs)
    r["href_samples"] = href_samples

    # 5) structure DOM
    r["nb_button_onclick"] = len(re.findall(r"<button[^>]*onclick", html))
    r["nb_div_class_saison"] = len(re.findall(r'class="[^"]*saison', html))
    r["nb_scripts_inline"] = len(re.findall(r"<script(?![^>]*src=)[^>]*>", html))
    sizes = re.findall(r"<script(?![^>]*src=)[^>]*>(.{0,})", html, re.DOTALL)
    r["scripts_inline_tailles"] = [len(s) for s in sizes][:12]
    # ce que contiennent les plus gros scripts inline (noms de fonctions appelées)
    big = sorted(sizes, key=len, reverse=True)[:4]
    r["gros_scripts_fonctions"] = sorted(set(re.findall(
        r"\b([A-Za-z_][A-Za-z0-9_]{3,25})\s*\(", " ".join(big))))[:20]

    # 6) identité de la page
    m = re.search(r"<title>([^<]+)</title>", html[:6000], re.IGNORECASE)
    r["title"] = m.group(1).strip() if m else "?"
    r["bytes"] = len(html)
    r["marqueurs_fiche"] = {
        "synopsisText": "synopsisText" in html,
        "panneau_present": bool(calls),
        "episodes_js": "episodes.js" in html,
        "player_container": bool(re.search(r"playerContainer|az-player|videoPlayer", html)),
    }
    return r


async def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    client = ScraperClient()
    # le diag ne doit jamais durer trop : délai standard du client OK
    host = None
    rapport: dict = {}

    # domaine actif : le même que le run (canary via find_site_url est coûteux)
    # → on utilise le host du state si dispo, sinon anime-sama.tv
    host = "https://anime-sama.tv/"
    try:
        state = json.load(open("state.json"))
        urls = list(state.get("animes_scraped", {}).keys())
        if urls:
            host = "/".join(urls[0].split("/")[:3]) + "/"
    except Exception:
        pass
    print(f"host utilisé: {host}")

    for slug, why in TARGETS:
        url = f"{host}catalogue/{slug}/"
        print(f"\n=== {slug} ({why}) ===")
        meta = {}
        html = await client.get(url, meta=meta)
        final = meta.get("final_url", "?")
        if not html or len(html) < 8000:
            print(f"  !! page absente/CF ({len(html or '')} octets, final={final})")
            rapport[slug] = {"erreur": "page_vide_ou_cf", "bytes": len(html or ""),
                             "final_url": final}
            continue
        open(os.path.join(OUT_DIR, f"{slug}.html"), "w", encoding="utf-8") \
            .write(html)
        r = analyse_page(html, url)
        r["final_url"] = final
        rapport[slug] = r
        print(f"  title={r['title']!r} bytes={r['bytes']}")
        print(f"  panneau_calls={r['panneau_calls']}")
        if r.get("parse_v220") and isinstance(r["parse_v220"], list):
            print(f"  parse V2.20 : {len(r['parse_v220'])} saison(s)")
            for s in r["parse_v220"][:6]:
                print(f"     {s}")
        else:
            print(f"  parse V2.20 : {r['parse_v220']}")
        if r.get("parse_skyniniko") and isinstance(r["parse_skyniniko"], list):
            print(f"  regex Sky-NiniKo : {len(r['parse_skyniniko'])} saison(s)")
        print(f"  href={r['href_par_type']}")
        print(f"  marqueurs={r['marqueurs_fiche']}")

    with open(os.path.join(OUT_DIR, "rapport.json"), "w", encoding="utf-8") as f:
        json.dump({"host": host, "fiches": rapport}, f, ensure_ascii=False,
                  indent=1)
    print(f"\n=== rapport écrit : {OUT_DIR}/rapport.json ===")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
