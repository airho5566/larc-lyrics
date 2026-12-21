#!/usr/bin/env python3
"""
Download official album covers for L'Arc~en~Ciel discography,
convert/resize to 500x500 WebP in assets/covers/, and link them in data/albums.json.

Sources:
1. iTunes Search API (JP then US storefront)
2. MusicBrainz API + Cover Art Archive (fallback)

Uses Python 3 stdlib + cwebp (fallback: sips).
Does NOT modify any lyrics JSON files.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
DATA_DIR = os.path.join(ROOT_DIR, "data")
COVERS_DIR = os.path.join(ROOT_DIR, "assets", "covers")
ALBUMS_JSON = os.path.join(DATA_DIR, "albums.json")

USER_AGENT = "LArcLyricsPWA/2.0 (https://github.com/larc-lyrics)"
CWEBP_BIN = shutil.which("cwebp") or "/opt/homebrew/bin/cwebp"
SIPS_BIN = shutil.which("sips") or "/usr/bin/sips"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", "", (s or "").lower())


def is_larc_artist(name: str) -> bool:
    n = norm(name)
    return "larc" in n and "ciel" in n


def http_get_json(url: str, timeout: int = 18):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_download(url: str, dest_path: str, timeout: int = 25) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    with open(dest_path, "wb") as f:
        f.write(data)


def upgrade_itunes_artwork(url: str) -> str:
    # Upgrade thumbnail (e.g. 100x100bb.jpg) to 1000x1000bb.jpg (fallback handled if 404)
    return re.sub(r"/\d+x\d+bb\.(jpg|png)$", "/600x600bb.jpg", url)


def search_itunes_cover(album_id: str, title: str, year: str) -> Optional[str]:
    if album_id == "singles":
        queries = [
            ("総天然色", "song"),
            ("総天然色", "album"),
            ("YOU GOTTA RUN", "album"),
            ("YOU GOTTA RUN", "song"),
            ("FOREVER", "album"),
            ("ミライ", "album"),
        ]
    elif album_id == "cw":
        queries = [
            ("The Best of L'Arc-en-Ciel c/w", "album"),
            ("Best of L'Arc-en-Ciel c/w", "album"),
        ]
    elif album_id == "rarities":
        queries = [
            ("Floods of tears", "album"),
            ("Floods of tears", "song"),
            ("Spirit dreams inside", "album"),
            ("DUNE 10th Anniversary", "album"),
            ("I Love Rock'n Roll", "song"),
        ]
    else:
        queries = [(title, "album")]

    best_score = -1.0
    best_url = None

    for q_title, entity in queries:
        for country in ("jp", "us"):
            params = urllib.parse.urlencode({
                "term": f"L'Arc-en-Ciel {q_title}",
                "entity": entity,
                "country": country,
                "limit": 20,
            })
            url = f"https://itunes.apple.com/search?{params}"
            try:
                data = http_get_json(url)
            except Exception:
                continue

            results = data.get("results") or []
            target_n = norm(q_title)
            for item in results:
                artist = item.get("artistName") or ""
                if not is_larc_artist(artist):
                    continue
                art = item.get("artworkUrl100") or item.get("artworkUrl60")
                if not art:
                    continue

                cname = item.get("collectionName") or item.get("trackName") or ""
                cn = norm(cname)
                tname = item.get("trackName") or ""
                tn = norm(tname)

                score = 0.0
                if cn == target_n or tn == target_n:
                    score += 100.0
                elif target_n in cn or target_n in tn:
                    score += 72.0
                else:
                    continue

                # Prefer original album era & avoid live/tribute/best/remix
                low = cname.lower()
                bad_terms = ["live", "tribute", "karaoke", "hydeless", "p'unk", "punk", "twenity", "quadrinity", "world tour"]
                if album_id != "cw":
                    bad_terms.append("best")
                for bad in bad_terms:
                    if bad in low:
                        score -= 40.0
                if album_id != "rarities" and ("remaster" in low or "anniversary" in low or "edition" in low):
                    score -= 6.0

                rel_date = item.get("releaseDate") or ""
                if year and year.isdigit() and rel_date.startswith(year):
                    score += 18.0
                if country == "jp":
                    score += 5.0

                if score > best_score:
                    best_score = score
                    best_url = upgrade_itunes_artwork(art)

            if best_score >= 100.0:
                return best_url
            time.sleep(0.15)

    return best_url


def search_musicbrainz_cover(album_id: str, title: str, year: str) -> Optional[str]:
    if album_id == "singles":
        candidates = ["総天然色", "YOU GOTTA RUN", "FOREVER", "ミライ"]
    elif album_id == "cw":
        candidates = ["The Best of L'Arc-en-Ciel c/w"]
    elif album_id == "rarities":
        candidates = ["Floods of tears", "Spirit dreams inside", "DUNE 10th Anniversary Edition"]
    else:
        candidates = [title]

    for q_title in candidates:
        query = f'artist:"L\'Arc-en-Ciel" AND releasegroup:"{q_title}"'
        url = "https://musicbrainz.org/ws/2/release-group/?" + urllib.parse.urlencode({
            "query": query,
            "fmt": "json",
            "limit": 10,
        })
        try:
            data = http_get_json(url)
        except Exception:
            time.sleep(1.0)
            continue

        rgs = data.get("release-groups") or []
        target_n = norm(q_title)
        scored: List[Tuple[float, str]] = []
        for rg in rgs:
            mbid = rg.get("id")
            if not mbid:
                continue
            rg_title = rg.get("title") or ""
            rn = norm(rg_title)
            score = float(rg.get("score") or 0)
            if rn == target_n:
                score += 50.0
            elif target_n in rn:
                score += 20.0
            else:
                continue
            if year and year.isdigit() and (rg.get("first-release-date") or "").startswith(year):
                score += 20.0
            scored.append((score, mbid))

        scored.sort(reverse=True)
        for _, mbid in scored[:3]:
            caa_url = f"https://coverartarchive.org/release-group/{mbid}/front-500"
            try:
                req = urllib.request.Request(caa_url, method="HEAD", headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=12) as resp:
                    if resp.status == 200:
                        return caa_url
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 307):
                    loc = e.headers.get("Location")
                    if loc:
                        return loc
            except Exception:
                pass
        time.sleep(1.0)

    return None


def convert_to_webp(src_path: str, dest_path: str) -> None:
    if os.path.exists(CWEBP_BIN):
        proc = subprocess.run(
            [CWEBP_BIN, "-quiet", "-q", "82", "-resize", "500", "500", src_path, "-o", dest_path],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and is_valid_webp(dest_path):
            return

    # Fallback: normalize to PNG with sips, then convert with cwebp
    tmp_png = src_path + ".norm.png"
    try:
        subprocess.run(
            [SIPS_BIN, "-s", "format", "png", "-z", "500", "500", src_path, "--out", tmp_png],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [CWEBP_BIN, "-quiet", "-q", "82", tmp_png, "-o", dest_path],
            check=True,
            capture_output=True,
        )
    finally:
        if os.path.exists(tmp_png):
            os.remove(tmp_png)


def is_valid_webp(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) < 1024:
        return False
    with open(path, "rb") as f:
        header = f.read(12)
    return len(header) == 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"


def main() -> int:
    os.makedirs(COVERS_DIR, exist_ok=True)
    with open(ALBUMS_JSON, "r", encoding="utf-8") as f:
        albums = json.load(f)

    ok_count = 0
    missing: List[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        for meta in albums:
            aid = meta["id"]
            title = meta["title"]
            year = str(meta.get("year") or "")
            out_webp = os.path.join(COVERS_DIR, f"{aid}.webp")
            rel_cover = f"./assets/covers/{aid}.webp"

            # Reuse already-valid downloaded cover
            if is_valid_webp(out_webp):
                meta["cover"] = rel_cover
                print(f"  [skip] {aid} ({title}) -> already exists ({os.path.getsize(out_webp)} bytes)", flush=True)
                ok_count += 1
                continue

            img_url = search_itunes_cover(aid, title, year)
            source = "iTunes"
            if not img_url:
                img_url = search_musicbrainz_cover(aid, title, year)
                source = "CoverArtArchive"

            if not img_url:
                print(f"  [miss] {aid} ({title}) -> NOT FOUND", flush=True)
                missing.append(aid)
                continue

            tmp_img = os.path.join(tmpdir, f"{aid}.src")
            try:
                http_download(img_url, tmp_img)
                convert_to_webp(tmp_img, out_webp)
                if not is_valid_webp(out_webp):
                    raise ValueError("Invalid WebP output")
                meta["cover"] = rel_cover
                size_kb = os.path.getsize(out_webp) / 1024
                print(f"  [OK]   {aid:10s} ({title}) <- {source} ({size_kb:.1f} KB)", flush=True)
                ok_count += 1
            except Exception as exc:
                print(f"  [fail] {aid} ({title}) <- {source}: {exc}", flush=True)
                if os.path.exists(out_webp):
                    os.remove(out_webp)
                missing.append(aid)

            time.sleep(0.25)

    with open(ALBUMS_JSON, "w", encoding="utf-8") as f:
        json.dump(albums, f, ensure_ascii=False, indent=2)

    print(f"\nCovers ready: {ok_count}/{len(albums)}")
    if missing:
        print("Missing covers:", ", ".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
