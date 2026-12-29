#!/usr/bin/env python3
"""
Batch fetcher for L'Arc~en~Ciel lyrics, Romaji transliteration,
and Indonesian translations.

Uses Python 3 standard library only.
Preserves English words/phrases verbatim in both `romaji` and `id`.
Cleans all Kanji/Hiragana/Katakana characters from `romaji` and `id`.
"""

import argparse
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

try:
    import pykakasi
    _KKS = pykakasi.kakasi()
except ImportError:
    _KKS = None

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
DATA_DIR = os.path.join(ROOT_DIR, "data")

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

JP_CHAR_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]")
JP_TEXT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]")
JP_STRIP_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]+")
LRC_TIME_RE = re.compile(r"^\s*\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]\s*")
EN_PHRASE_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*(?:[ \t]+[A-Za-z0-9'’\-]+)*")

VERSION_SUFFIX_RE = re.compile(
    r"""(?ix)
    \s*(?:
        \(\s*(?:album\s+version|["'“”]?true["'“”]?\s+mix|ark\s+mix|ray\s+mix|butterfly\s+ver\.?|single\s+version)\s*\)
        |-\s*(?:kiss\s+mix|butterfly\s+ver\.?)\s*-
        |\s*-\s*(?:remastered\s+\d{4}|\d{4})
    )\s*$
    """
)

FULLWIDTH_PUNCT_MAP = str.maketrans({
    "\u3000": " ",
    "〜": "~",
    "～": "~",
    "「": '"',
    "」": '"',
    "『": '"',
    "』": '"',
    "（": "(",
    "）": ")",
    "！": "!",
    "？": "?",
    "，": ", ",
    "、": ", ",
    "。": ". ",
    "．": ".",
    "・": " ",
    "：": ": ",
    "；": "; ",
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
    "…": "...",
    "―": "-",
    "─": "-",
})


def http_get_json(url: str, timeout: int = 20, headers: Optional[Dict[str, str]] = None):
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def http_get_text(url: str, timeout: int = 20, headers: Optional[Dict[str, str]] = None) -> str:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def clean_query_title(title: str) -> str:
    t = title.strip()
    t = VERSION_SUFFIX_RE.sub("", t).strip()
    t = t.strip('"').strip("'").strip()
    # Normalize wave dash for search queries
    t = t.replace("〜", " ").replace("～", " ").replace("~", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalize_match_text(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", "", s)
    return s


def strip_lrc_timestamps(synced: str) -> str:
    lines = []
    for line in synced.splitlines():
        cleaned = LRC_TIME_RE.sub("", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def is_larc_artist(name: str) -> bool:
    n = normalize_match_text(name)
    return ("larc" in n and "ciel" in n) or n in ("larcenciel", "laruku")


def score_lrclib_candidate(item: dict, candidate_titles: List[str]) -> float:
    artist = item.get("artistName") or ""
    if not is_larc_artist(artist):
        return -1.0

    plain = (item.get("plainLyrics") or "").strip()
    synced = (item.get("syncedLyrics") or "").strip()
    if not plain and not synced:
        return -1.0

    track_name = item.get("trackName") or ""
    norm_track = normalize_match_text(clean_query_title(track_name))
    best_title_score = 0.0
    for ct in candidate_titles:
        nct = normalize_match_text(ct)
        if not nct:
            continue
        if norm_track == nct:
            best_title_score = max(best_title_score, 100.0)
        elif nct in norm_track or norm_track in nct:
            ratio = min(len(nct), len(norm_track)) / max(len(nct), len(norm_track))
            best_title_score = max(best_title_score, 60.0 * ratio + 20.0)

    if best_title_score == 0.0:
        return -1.0

    lyrics_text = plain if plain else strip_lrc_timestamps(synced)
    line_count = len([ln for ln in lyrics_text.splitlines() if ln.strip()])
    if line_count < 4:
        return -1.0

    score = best_title_score
    if plain:
        score += 10.0

    low_t = track_name.lower()
    joined_candidates = " ".join(c.lower() for c in candidate_titles)

    # Reward authentic candidates whose lyrics actually contain Latin title keywords
    # (prevents mislabeled LRCLIB uploads like Himawari no Yakusoku under Shinshoku)
    low_lyrics = lyrics_text.lower()
    title_kw_groups = []
    for ct in candidate_titles:
        # Extract meaningful ASCII words (>=3 chars, excluding generic tags)
        words = [
            w for w in re.findall(r"[a-z]{3,}", ct.lower())
            if w not in ("the", "and", "mix", "ver", "version", "album", "single", "asian", "true", "ark", "ray", "kiss", "butterfly", "remastered")
        ]
        if words:
            title_kw_groups.append(words)
    # Match against romaji-free English subtitle words / full Latin titles
    matched_kw = 0
    checked_kw = 0
    for words in title_kw_groups:
        for w in words:
            if w in ("shinshoku", "shinjitsu", "gensou", "hitomi", "juunin", "kaze", "natsu", "yuuutsu", "shizuka", "umi", "garasu", "dama", "nemuri", "yukue", "tsuioku", "joukei", "ushinawareta", "nagame", "niji", "anata", "kasou", "ibara", "namida", "kuchizuke", "eien", "jojoushi", "jiyuu", "shoutai", "hoshizora", "sunadokei", "umibe", "yuki", "ashiato", "mirai", "sekai", "soutennenshoku", "sayounara", "yasouka", "yokan", "nagerareta"):
                continue
            checked_kw += 1
            if w in low_lyrics:
                matched_kw += 1
    if checked_kw > 0 and matched_kw == checked_kw:
        score += 50.0
    elif checked_kw > 0 and matched_kw > 0:
        score += 25.0 * (matched_kw / checked_kw)

    # Prefer authentic Japanese-script lyrics over pre-romanized duplicates,
    # except for explicitly English variants like "-asian version-".
    if JP_TEXT_RE.search(lyrics_text) and "asian version" not in joined_candidates:
        score += 25.0
    # Prefer tracks with substantial Japanese/English lyrics
    score += min(line_count, 60) * 0.2
    # Slightly prefer non-karaoke / non-hydeless / non-live / matching variant versions
    for bad in ("hydeless", "karaoke", "instrumental", "live", "remix", "p'unk", "punk", "asian version"):
        if bad in low_t and bad.split()[0] not in joined_candidates:
            score -= 25.0
    if "another dream" in joined_candidates and "another dream" not in low_t:
        score -= 40.0
    if "asian version" in joined_candidates and "asian" not in low_t:
        score -= 40.0
    return score


def fetch_from_lrclib(title_orig: str, title_rom: str) -> Optional[str]:
    clean_orig = clean_query_title(title_orig)
    clean_rom = clean_query_title(title_rom) if title_rom else ""
    candidate_titles = [t for t in [clean_orig, clean_rom] if t]
    if "rock'n roll" in clean_orig.lower():
        for alt in ("I Love Rock 'N' Roll", "I Love Rock'n'Roll", "I Love Rock and Roll"):
            if alt not in candidate_titles:
                candidate_titles.append(alt)

    queries = []
    for ct in candidate_titles:
        for artist in ("L'Arc-en-Ciel", "L'Arc~en~Ciel"):
            queries.append(
                "https://lrclib.net/api/search?"
                + urllib.parse.urlencode({"artist_name": artist, "track_name": ct})
            )
        queries.append(
            "https://lrclib.net/api/search?"
            + urllib.parse.urlencode({"q": f"L'Arc-en-Ciel {ct}"})
        )

    best_score = -1.0
    best_lyrics = None
    seen_urls = set()

    for url in queries:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        try:
            results = http_get_json(url, timeout=18)
            if not isinstance(results, list):
                continue
            for item in results:
                s = score_lrclib_candidate(item, candidate_titles)
                if s > best_score:
                    plain = (item.get("plainLyrics") or "").strip()
                    synced = (item.get("syncedLyrics") or "").strip()
                    best_lyrics = plain if plain else strip_lrc_timestamps(synced)
                    best_score = s
            if best_score >= 185.0:
                break
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError):
            continue
        time.sleep(0.18)

    return best_lyrics


def fetch_from_lyrics_ovh(title_orig: str, title_rom: str) -> Optional[str]:
    candidates = []
    for t in (clean_query_title(title_orig), clean_query_title(title_rom) if title_rom else ""):
        if t and t not in candidates:
            candidates.append(t)

    for artist in ("L'Arc-en-Ciel", "L'Arc~en~Ciel"):
        for title in candidates:
            url = (
                "https://api.lyrics.ovh/v1/"
                + urllib.parse.quote(artist, safe="")
                + "/"
                + urllib.parse.quote(title, safe="")
            )
            try:
                data = http_get_json(url, timeout=12)
                lyrics = (data.get("lyrics") or "").strip()
                if len([ln for ln in lyrics.splitlines() if ln.strip()]) >= 4:
                    return lyrics
            except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError):
                continue
    return None


def slugify_lyrical_nonsense(title: str) -> str:
    s = clean_query_title(title).lower()
    s = s.replace("'", "").replace("’", "").replace("é", "e").replace("!", "").replace("?", "")
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def fetch_from_lyrical_nonsense(title_orig: str, title_rom: str) -> Optional[str]:
    base_title = title_rom if title_rom else title_orig
    slug = slugify_lyrical_nonsense(base_title)
    if not slug:
        return None
    url = f"https://www.lyrical-nonsense.com/global/lyrics/l-arc-en-ciel/{slug}/"
    try:
        page = http_get_text(url, timeout=12)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
        return None

    # Extract Romaji lyric container if present (never bypass anti-bot pages)
    m = re.search(r'<div[^>]*id="Romaji"[^>]*>(.*?)</div>\s*(?:<div|</section)', page, re.S | re.I)
    if not m:
        return None
    block = m.group(1)
    # Remove script/style/ad tags
    block = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", block, flags=re.S | re.I)
    block = re.sub(r"<br\s*/?>", "\n", block, flags=re.I)
    block = re.sub(r"</p>|</div>|</span>\s*<span[^>]*class=\"lyric-line", "\n", block, flags=re.I)
    text = re.sub(r"<[^>]+>", "", block)
    text = html.unescape(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 6:
        return "\n".join(lines)
    return None


def fetch_raw_lyrics(title_orig: str, title_rom: str) -> Tuple[Optional[str], str]:
    lyrics = fetch_from_lrclib(title_orig, title_rom)
    if lyrics:
        return lyrics, "lrclib"
    lyrics = fetch_from_lyrics_ovh(title_orig, title_rom)
    if lyrics:
        return lyrics, "lyrics.ovh"
    lyrics = fetch_from_lyrical_nonsense(title_orig, title_rom)
    if lyrics:
        return lyrics, "lyrical-nonsense"
    return None, "none"


def clean_lyric_lines(raw_lyrics: str) -> List[str]:
    lines = []
    for raw in raw_lyrics.splitlines():
        line = LRC_TIME_RE.sub("", raw)
        line = html.unescape(line).replace("\ufeff", "").replace("\u200b", "")
        line = line.translate(FULLWIDTH_PUNCT_MAP)
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            continue
        # Skip metadata tags like [Chorus], [Verse 1], etc.
        if re.match(r"^\[[^\]]{1,24}\]$", line) and "instrumental" not in line.lower():
            continue
        # Skip credit lines often attached to lyrics.ovh
        if re.match(r"^(Paroles de la chanson|Lyrics by|Music by|Composed by)\b", line, re.I):
            continue
        lines.append(line)
    return lines


def romanize_line(line: str) -> str:
    """
    Convert Japanese runs to Hepburn Romaji using offline pykakasi,
    keeping all English/ASCII words and punctuation verbatim.
    """
    if not JP_TEXT_RE.search(line):
        return finalize_latin_text(line)

    if _KKS is None:
        raise RuntimeError("pykakasi is not installed. Run: pip3 install --user pykakasi")

    # Normalize CJK iteration mark 々 before pykakasi conversion when possible
    # (pykakasi expands some compounds better when 々 stays attached, so expand leftovers after)
    normalized = unicodedata.normalize("NFKC", line.translate(FULLWIDTH_PUNCT_MAP))
    parts: List[str] = []
    pos = 0
    for match in JP_STRIP_RE.finditer(normalized):
        if match.start() > pos:
            parts.append(normalized[pos:match.start()])
        jp_seg = match.group(0)
        converted = _KKS.convert(jp_seg)
        hep_words = [item.get("hepburn", "") for item in converted if item.get("hepburn", "").strip()]
        hep_text = " ".join(hep_words).strip()
        # Add clean space boundaries when adjacent to ASCII letters/digits
        if parts and parts[-1] and re.search(r"[A-Za-z0-9]$", parts[-1]):
            parts.append(" ")
        parts.append(hep_text)
        if match.end() < len(normalized) and re.match(r"[A-Za-z0-9]", normalized[match.end():match.end() + 1]):
            parts.append(" ")
        pos = match.end()
    if pos < len(normalized):
        parts.append(normalized[pos:])

    return finalize_latin_text("".join(parts))


def clients5_translate(text: str, sl: str = "ja", tl: str = "id", attempt: int = 0) -> str:
    params = urllib.parse.urlencode({
        "client": "dict-chrome-ex",
        "sl": sl,
        "tl": tl,
        "q": text,
    })
    url = f"https://clients5.google.com/translate_a/t?{params}"
    try:
        data = http_get_json(url, timeout=20)
    except urllib.error.HTTPError as e:
        if e.code in (429, 503) and attempt < 3:
            time.sleep(1.5 * (attempt + 1))
            return clients5_translate(text, sl=sl, tl=tl, attempt=attempt + 1)
        raise

    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, str):
            return first
        if isinstance(first, list) and first and isinstance(first[0], str):
            return "".join(str(x) for x in first)
    raise ValueError(f"Unexpected clients5 response: {repr(data)[:160]}")


def mymemory_translate_line(text: str, sl: str = "ja", tl: str = "id") -> str:
    params = urllib.parse.urlencode({
        "q": text,
        "langpair": f"{sl}|{tl}",
    })
    url = f"https://api.mymemory.translated.net/get?{params}"
    data = http_get_json(url, timeout=15)
    tr = (data.get("responseData") or {}).get("translatedText") or ""
    if tr:
        return html.unescape(tr)
    raise ValueError("Empty MyMemory response")


def mask_english_phrases(line: str) -> Tuple[str, List[Tuple[str, str]]]:
    placeholders: List[Tuple[str, str]] = []

    def repl(match: re.Match) -> str:
        phrase = match.group(0)
        token = f"ZXQ{len(placeholders)}QX"
        placeholders.append((token, phrase))
        return token

    masked = EN_PHRASE_RE.sub(repl, line)
    return masked, placeholders


def unmask_english_phrases(text: str, placeholders: List[Tuple[str, str]]) -> str:
    result = text
    for token, phrase in placeholders:
        idx = token[3:-2]
        pat = re.compile(rf"\s*ZXQ\s*{re.escape(idx)}\s*QX\s*", re.I)
        result = pat.sub(f" {phrase} ", result)
    result = re.sub(r"\s+", " ", result).strip()
    result = re.sub(r"\s+([,.!?;:)\]])", r"\1", result)
    result = re.sub(r"([(\[])\s+", r"\1", result)
    return result


def finalize_latin_text(text: str) -> str:
    text = text.translate(FULLWIDTH_PUNCT_MAP)
    if JP_TEXT_RE.search(text):
        text = JP_STRIP_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.!?;:)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text


def translate_single_line_id(line: str) -> str:
    if not JP_TEXT_RE.search(line):
        return finalize_latin_text(line)

    masked, placeholders = mask_english_phrases(line)
    tr_raw = ""
    try:
        tr_raw = clients5_translate(masked, sl="ja", tl="id")
    except Exception:
        try:
            tr_raw = mymemory_translate_line(masked, sl="ja", tl="id")
        except Exception as exc:
            print(f"    [warn] translate fallback failed: {exc}", flush=True)
            return romanize_line(line)

    restored = unmask_english_phrases(tr_raw, placeholders)
    cleaned = finalize_latin_text(restored)
    return cleaned if cleaned else romanize_line(line)


def process_lines_batch(lines: List[str], batch_size: int = 20, max_chars: int = 1400) -> List[Dict[str, str]]:
    results: List[Optional[Dict[str, str]]] = [None] * len(lines)
    jp_indices: List[int] = []

    for i, line in enumerate(lines):
        if not JP_TEXT_RE.search(line):
            clean = finalize_latin_text(line)
            results[i] = {"romaji": clean, "id": clean}
        else:
            jp_indices.append(i)

    # Chunk Japanese lines by both count and total character length
    chunks: List[List[int]] = []
    cur_chunk: List[int] = []
    cur_len = 0
    for idx in jp_indices:
        ln_len = len(lines[idx]) + 1
        if cur_chunk and (len(cur_chunk) >= batch_size or cur_len + ln_len > max_chars):
            chunks.append(cur_chunk)
            cur_chunk = []
            cur_len = 0
        cur_chunk.append(idx)
        cur_len += ln_len
    if cur_chunk:
        chunks.append(cur_chunk)

    for chunk_idx in chunks:
        chunk_lines = [lines[i] for i in chunk_idx]
        masked_lines: List[str] = []
        chunk_placeholders: List[List[Tuple[str, str]]] = []

        for ln in chunk_lines:
            m_ln, ph = mask_english_phrases(ln)
            masked_lines.append(m_ln)
            chunk_placeholders.append(ph)

        joined_masked = "\n".join(masked_lines)
        translated_lines: Optional[List[str]] = None

        try:
            tr_block = clients5_translate(joined_masked, sl="ja", tl="id")
            split_lines = [t.strip() for t in tr_block.splitlines()]
            if len(split_lines) == len(chunk_idx):
                translated_lines = split_lines
        except Exception as exc:
            print(f"    [warn] batch clients5 failed ({exc}), trying per-line", flush=True)

        if translated_lines is not None:
            for j, idx in enumerate(chunk_idx):
                rom_j = romanize_line(lines[idx])
                id_j = finalize_latin_text(
                    unmask_english_phrases(translated_lines[j], chunk_placeholders[j])
                )
                if not id_j:
                    id_j = rom_j
                results[idx] = {"romaji": rom_j, "id": id_j}
            time.sleep(0.35)
        else:
            for idx in chunk_idx:
                rom_j = romanize_line(lines[idx])
                id_j = translate_single_line_id(lines[idx])
                results[idx] = {"romaji": rom_j, "id": id_j}
                time.sleep(0.2)

    return [r for r in results if r is not None]


def is_instrumental_track(track: dict) -> bool:
    lyrics = track.get("lyrics") or []
    if len(lyrics) == 1 and re.match(r"^\[instrumental\]$", (lyrics[0].get("romaji") or "").strip(), re.I):
        return True
    return track.get("title_original", "").strip().lower() == "larva"


def process_album(album_id: str, force: bool = False) -> Tuple[int, int, int, List[str]]:
    path = os.path.join(DATA_DIR, f"{album_id}.json")
    with open(path, "r", encoding="utf-8") as f:
        album = json.load(f)

    total = len(album["tracks"])
    fetched = 0
    skipped = 0
    missing: List[str] = []

    print(f"\n=== {album['title']} ({album['year']}) — {total} tracks ===", flush=True)
    for track in album["tracks"]:
        label = track["title_original"] + (f" ({track['title_romaji']})" if track.get("title_romaji") else "")
        if is_instrumental_track(track):
            track["lyrics"] = [{"romaji": "[Instrumental]", "id": "[Instrumental]"}]
            print(f"  [{track['track']:02d}] {label} -> instrumental (skipped)", flush=True)
            skipped += 1
            continue

        if not force and track.get("lyrics"):
            has_jp = any(
                JP_TEXT_RE.search(ln.get("romaji", "")) or JP_TEXT_RE.search(ln.get("id", ""))
                for ln in track["lyrics"]
            )
            if not has_jp:
                print(f"  [{track['track']:02d}] {label} -> already populated ({len(track['lyrics'])} lines)", flush=True)
                skipped += 1
                continue

        raw_lyrics, source = fetch_raw_lyrics(track["title_original"], track.get("title_romaji", ""))
        if not raw_lyrics:
            print(f"  [{track['track']:02d}] {label} -> NOT FOUND", flush=True)
            missing.append(f"{album_id}#{track['track']}: {label}")
            continue

        lines = clean_lyric_lines(raw_lyrics)
        if not lines:
            print(f"  [{track['track']:02d}] {label} -> EMPTY AFTER CLEAN ({source})", flush=True)
            missing.append(f"{album_id}#{track['track']}: {label}")
            continue

        # Check if lyrics look like pure English vs Japanese
        jp_lines = sum(1 for ln in lines if JP_TEXT_RE.search(ln))
        entries = process_lines_batch(lines, batch_size=12)
        track["lyrics"] = entries
        fetched += 1
        print(
            f"  [{track['track']:02d}] {label} -> OK [{source}] "
            f"({len(entries)} lines, {jp_lines} JP)",
            flush=True,
        )

        # Save incrementally after every track so progress is never lost
        with open(path, "w", encoding="utf-8") as f:
            json.dump(album, f, ensure_ascii=False, indent=2)

    # Final save for album
    with open(path, "w", encoding="utf-8") as f:
        json.dump(album, f, ensure_ascii=False, indent=2)

    return fetched, skipped, len(missing), missing


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch L'Arc~en~Ciel lyrics, romaji & Indonesian translations.")
    parser.add_argument("--album", help="Only process a single album id (e.g. dune, smile, singles)")
    parser.add_argument("--force", action="store_true", help="Re-fetch lyrics even if already populated")
    args = parser.parse_args()

    with open(os.path.join(DATA_DIR, "albums.json"), "r", encoding="utf-8") as f:
        albums_index = json.load(f)

    if args.album:
        target_ids = [a["id"] for a in albums_index if a["id"] == args.album]
        if not target_ids:
            print(f"Error: unknown album id '{args.album}'", file=sys.stderr)
            return 1
    else:
        target_ids = [a["id"] for a in albums_index]

    total_fetched = 0
    total_skipped = 0
    all_missing: List[str] = []

    for album_id in target_ids:
        f_cnt, s_cnt, _, missing = process_album(album_id, force=args.force)
        total_fetched += f_cnt
        total_skipped += s_cnt
        all_missing.extend(missing)

    print("\n================ SUMMARY ================", flush=True)
    print(f"Fetched : {total_fetched}", flush=True)
    print(f"Skipped : {total_skipped}", flush=True)
    print(f"Missing : {len(all_missing)}", flush=True)
    if all_missing:
        print("Missing tracks:", flush=True)
        for m in all_missing:
            print(f"  - {m}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
