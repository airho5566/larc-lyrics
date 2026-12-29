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
    Convert Japanese runs to Modified Hepburn Romaji using offline pykakasi,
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

    return normalize_romaji_line(finalize_latin_text("".join(parts)), "")


EN_PROTECTED_WORDS = {
    "a", "an", "and", "or", "but", "for", "in", "on", "at", "to", "of", "by", "as",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did", "can",
    "could", "would", "should", "will", "won", "shall", "may", "might", "must",
    "the", "he", "she", "it", "we", "they", "them", "you", "your", "my", "me", "us",
    "our", "his", "her", "here", "there", "this", "that", "these", "those", "with",
    "from", "into", "onto", "upon", "about", "after", "before", "over", "under",
    "what", "why", "who", "when", "where", "how", "which", "no", "not", "all", "one",
    "two", "three", "four", "more", "most", "some", "any", "only", "just", "still",
    "now", "then", "than", "so", "too", "very", "even", "ever", "never", "always",
    "happy", "heaven", "heart", "have", "has", "had", "hello", "human", "sin",
    "illusion", "time", "world", "word", "words", "work", "worth", "wound", "worry",
    "worried", "wonder", "woman", "wood", "would", "wow", "won't", "without", "within",
    "love", "live", "life", "light", "night", "dream", "dreams", "high", "ready",
    "steady", "go", "going", "gone", "get", "got", "give", "burn", "shout", "fight",
    "edge", "deep", "screen", "bird", "cage", "way", "out", "away", "control", "fear",
    "silence", "silent", "sign", "signs", "destined", "soul", "core", "welcome", "rain",
    "scar", "forever", "pain", "cry", "die", "dead", "death", "blue", "black", "white",
    "shine", "shining", "smile", "kiss", "kissing", "eye", "eyes", "sky", "sun", "moon",
    "star", "stars", "free", "feel", "feeling", "fine", "coming", "closer", "chase",
    "drink", "down", "wild", "flower", "wings", "flap", "afraid", "run", "running",
    "rock", "roll", "shell", "notion", "notions", "passion", "border", "history",
    "repeating", "panic", "confusion", "weeping", "disillusion", "piece", "pieces",
    "puzzle", "nowhere", "seeking", "redemption", "waiting", "divine", "intervention",
    "search", "tree", "overcomes", "taking", "fruit", "discover", "new", "breathe",
    "key", "dna", "fade", "faded", "fadeless", "desperate", "good", "morning", "mr",
    "labyrinth", "blurry", "let", "tell", "story", "ladies", "gentleman", "speed",
    "up", "close", "yeah", "oh", "ah", "woah", "ooh", "hey", "ey", "oui", "la", "vie",
    "alone", "en", "vida", "trick", "boy", "boys", "test", "sympathy", "step",
    "fascination", "trap", "infatuation", "calling", "fallen", "angel", "blooming",
    "waste", "land", "dazzling", "swear", "god", "everlasting", "ask", "saw", "dancing",
    "record", "machine", "seventeen", "beat", "beating", "strong", "playing", "favorite",
    "song", "think", "said", "says", "say", "left", "lost", "another", "season",
    "serious", "satisfied", "rid", "perceive", "through", "sleeping", "beauty", "forest",
    "nerve", "function", "order", "darkness", "cold", "tight", "skull", "changes",
    "ache", "clothe", "snow", "know", "flow", "glow", "grow", "slow", "show", "low",
    "row", "town", "brown", "crown", "drown", "power", "tower", "shower", "shadow",
    "window", "tomorrow", "follow", "sorrow", "arrow", "rainbow", "sword", "swallow",
    "hollow", "narrow", "borrow", "pillow", "yellow", "allow", "own", "down", "back",
    "hold", "hand", "hands", "take", "make", "wake", "break", "stop", "stay", "play",
    "head", "mind", "body", "ghost", "room", "shell", "end", "begin", "beginning",
    "open", "door", "wind", "fire", "water", "earth", "air", "inside", "outside",
    "spirit", "lead", "hear", "nothing", "something", "everything", "anything",
    "merodii", "kyandiikeen", "riariteii", "teritorii", "ashiddo", "paatii",
    "tii", "fii", "dii", "two", "word", "wondering", "working", "works", "worlds",
    "wounded", "wooden", "wolves", "wolf", "women", "woof", "wool", "wove", "woven",
    "wrong", "twice", "twin", "twinkle", "twist", "between", "answer", "toward",
    "towards", "forward", "backward", "awkward", "swordfish", "password", "keyword",
    "network", "artwork", "firework", "fireworks", "homework", "framework", "meadow",
    "widow", "blow", "blown", "throw", "thrown", "unknown", "known", "shown", "grown",
    "below", "above", "someone", "anyone", "everyone", "throw", "slowly", "glowing",
    "flowing", "growing", "knowing", "showing", "blowing", "powdery", "towel", "vowel",
    "bowl", "howl", "owl", "fowl", "cow", "vow", "bow", "raw", "law", "draw", "draws",
    "crawl", "dawn", "yawn", "lawn", "pawn", "fawn", "clown", "gown", "frown", "down",
    "drowning", "crowning", "crying", "dying", "lying", "trying", "flying", "baby",
    "lady", "dirty", "city", "party", "pretty", "empty", "guilty", "pity", "beauty",
    "sticky", "happy", "heavy", "tiny", "shiny", "many", "money", "honey", "sunny",
    "funny", "holy", "only", "early", "daily", "truly", "lately", "lovely", "lonely",
    "softly", "quietly", "slowly", "suddenly", "finally", "really", "actually", "probably",
    "certainly", "perfectly", "completely", "forever", "together", "weather", "feather",
    "leather", "rather", "mother", "father", "brother", "sister", "other", "another",
    "neither", "either", "whether", "gather", "hurry", "sorry", "carry", "marry",
    "starry", "berry", "merry", "cherry", "ferry", "worry", "glory", "story", "theory",
    "memory", "mystery", "history", "victory", "melody", "destiny", "harmony", "symphony",
    "eternity", "infinity", "gravity", "reality", "society", "identity", "security",
    "serenity", "humanity", "vanity", "sanity", "insanity", "clarity", "charity",
    "purity", "beauty", "duty", "guilty", "silly", "belly", "chilly", "jelly", "dolly",
    "folly", "jolly", "rally", "alley", "valley", "fully", "bully", "truly", "july",
    "style", "still", "until", "while", "smile", "mile", "file", "pile", "tile", "vile",
    "guile", "exile", "mobile", "fragile", "hostile", "futile", "gentle", "simple",
    "single", "jungle", "tangle", "angle", "temple", "sample", "purple", "people",
    "circle", "miracle", "article", "sparkle", "trouble", "double", "bubble", "subtle",
    "battle", "bottle", "little", "middle", "riddle", "cuddle", "puddle", "candle",
    "handle", "cradle", "needle", "idle", "title", "vital", "metal", "petal", "total",
    "fatal", "mortal", "portal", "crystal", "digital", "capital", "hospital", "festival",
    "survival", "arrival", "revival", "typical", "magical", "musical", "mystical",
    "optical", "radical", "cynical", "lyrical", "physical", "vertical", "chemical",
    "critical", "personal", "original", "eternal", "internal", "external", "infernal",
    "nocturnal", "spiral", "viral", "moral", "floral", "coral", "rural", "plural",
    "natural", "neutral", "central", "animal", "signal", "final", "canal", "banal",
    "normal", "formal", "dismal", "thermal", "special", "social", "crucial", "racial",
    "brutal", "mutual", "ritual", "actual", "virtual", "visual", "casual", "usual",
    "equal", "rival", "trial", "dial", "denial", "loyal", "royal", "angel", "cruel",
    "fuel", "duel", "jewel", "level", "devil", "rebel", "novel", "towel", "model",
    "label", "panel", "canal", "tunnel", "channel", "travel", "gravel", "marvel",
    "vessel", "diesel", "gospel", "cancel", "hotel", "motel", "pastel", "hostel",
    "silent", "violent", "patient", "ancient", "current", "moment", "comment",
    "element", "segment", "fragment", "pigment", "torment", "garment", "payment",
    "judgment", "movement", "pavement", "basement", "statement", "innocent", "present",
    "absent", "recent", "decent", "accent", "descent", "percent", "consent", "content",
    "intent", "event", "invent", "prevent", "lament", "ferment", "serpent", "student",
    "parent", "talent", "patent", "extent", "urgent", "potent", "plenty", "twenty",
    "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred",
    "thousand", "million", "billion", "second", "minute", "hour", "today", "tonight",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "spring", "summer", "autumn", "winter", "morning", "evening", "midnight", "future",
    "past", "present", "always", "sometimes", "often", "rarely", "seldom", "already",
    "almost", "enough", "around", "along", "among", "against", "across", "behind",
    "beyond", "beside", "besides", "during", "except", "inside", "outside", "since",
    "toward", "without", "within", "before", "after", "until", "unless", "though",
    "although", "because", "whether", "either", "neither", "both", "each", "every",
    "many", "much", "such", "same", "next", "last", "first", "best", "good", "better",
    "bad", "worse", "worst", "great", "small", "large", "long", "short", "tall", "wide",
    "deep", "soft", "hard", "fast", "slow", "warm", "cool", "cold", "hot", "dark",
    "bright", "sweet", "bitter", "sour", "salty", "sharp", "smooth", "rough", "heavy",
    "empty", "full", "true", "false", "real", "fake", "pure", "raw", "wild", "calm",
    "loud", "quiet", "sad", "glad", "mad", "sick", "well", "rich", "poor", "safe",
    "sure", "able", "easy", "late", "soon", "far", "near", "left", "right", "up",
    "down", "in", "out", "on", "off", "over", "under", "away", "back", "home",
    "still", "free", "alive", "alone", "apart", "awake", "asleep", "aware", "blind",
    "deaf", "dumb", "numb", "lost", "found", "born", "dead", "dying", "living", "loving",
    "hating", "hurting", "burning", "falling", "rising", "shining", "fading", "hiding",
    "finding", "losing", "winning", "fighting", "running", "walking", "talking", "singing",
    "crying", "laughing", "smiling", "kissing", "holding", "leaving", "staying", "coming",
    "going", "moving", "waiting", "hoping", "wishing", "praying", "dreaming", "thinking",
    "knowing", "feeling", "seeing", "hearing", "looking", "watching", "touching", "calling",
    "screaming", "breathing", "bleeding", "breaking", "shaking", "making", "taking",
    "giving", "getting", "turning", "chasing", "facing", "racing", "saving", "closing",
    "opening", "passing", "missing", "trusting", "trying", "starting", "ending",
    "continue", "forget", "remember", "believe", "forgive", "escape", "return", "remain",
    "become", "belong", "desire", "ignore", "refuse", "choose", "change", "create",
    "destroy", "protect", "survive", "arrive", "depart", "divide", "decide", "admit",
    "commit", "permit", "submit", "resist", "insist", "exist", "persist", "assist",
    "repeat", "defeat", "delete", "complete", "compete", "deplete", "excrete", "secrete",
    "concrete", "discrete", "elite", "invite", "ignite", "excite", "unite", "recite",
    "polite", "finite", "infinite", "despite", "rewrite", "bright", "fright", "flight",
    "plight", "slight", "height", "weight", "might", "sight", "tight", "might", "fight",
    "light", "night", "right", "white", "write", "quite", "bite", "kite", "site", "cite",
    "dirty", "empty", "plenty", "beauty", "pretty", "guilty", "safety", "surety", "purity",
    "utility", "ability", "quality", "reality", "variety", "anxiety", "gravity", "charity",
    "clarity", "density", "destiny", "dignity", "eternity", "gravity", "harmony", "history",
    "holiday", "honesty", "humanity", "identity", "infinity", "innocence", "insanity",
    "jealousy", "journey", "justice", "kindness", "liberty", "loyalty", "majesty",
    "melody", "memory", "mercy", "miracle", "mystery", "nature", "nothing", "nowhere",
    "opinion", "passion", "patience", "peace", "perfection", "pleasure", "poison",
    "promise", "purpose", "reason", "religion", "revenge", "rhythm", "romance", "sacred",
    "sacrifice", "sadness", "savage", "scandal", "season", "secret", "sensation", "sense",
    "shadow", "shame", "shelter", "sickness", "silence", "silver", "sinner", "sin",
    "sins", "sky", "sleep", "smoke", "snow", "society", "soldier", "someone", "something",
    "somewhere", "sorrow", "sound", "space", "spark", "speed", "spell", "spirit", "stain",
    "stage", "stand", "stare", "start", "state", "steel", "stone", "storm", "stranger",
    "street", "strength", "stress", "strike", "string", "strip", "stroke", "struggle",
    "stupid", "subject", "success", "sudden", "suffer", "sugar", "suicide", "summer",
    "sunday", "sunlight", "sunrise", "sunset", "surface", "surprise", "surrender",
    "suspect", "sustain", "sweat", "sweep", "sweet", "swell", "swim", "swing", "switch",
    "symbol", "sympathy", "system", "table", "taste", "tears", "teeth", "temple", "tender",
    "terror", "thank", "thanks", "theory", "thirst", "thorn", "thought", "threat",
    "thrill", "throat", "throne", "through", "thunder", "ticket", "tiger", "timber",
    "tissue", "title", "today", "tomorrow", "tongue", "tonight", "tooth", "topic",
    "torch", "total", "touch", "tough", "tower", "trace", "track", "trade", "tragic",
    "trail", "train", "trash", "travel", "treat", "trend", "trial", "tribe", "trick",
    "trigger", "trip", "triumph", "trouble", "truck", "trunk", "trust", "truth", "tunnel",
    "turn", "twist", "type", "ugly", "ultimate", "umbrella", "unable", "unfair", "union",
    "unique", "unit", "universe", "unless", "unlike", "unlock", "until", "untrue", "upper",
    "upset", "urban", "urge", "urgent", "usage", "useful", "useless", "usual", "utopia",
    "vacant", "vague", "valid", "valley", "value", "vanish", "vanity", "vapor", "variety",
    "vast", "vault", "vector", "vehicle", "vein", "velvet", "venom", "venture", "verdict",
    "verge", "verse", "version", "vessel", "vest", "veteran", "vibrant", "vicious",
    "victim", "victory", "video", "view", "vigor", "villa", "village", "villain", "violet",
    "violin", "virgin", "virtual", "virtue", "virus", "visa", "visible", "vision", "visit",
    "visual", "vital", "vivid", "vocal", "voice", "void", "volcano", "volume", "vote",
    "voyage", "vulgar", "wade", "wage", "wail", "waist", "wait", "wake", "walk", "wall",
    "wander", "want", "war", "ward", "warm", "warn", "wash", "waste", "watch", "water",
    "wave", "wax", "way", "weak", "wealth", "weapon", "wear", "weary", "weather", "weave",
    "web", "wedding", "weed", "week", "weep", "weigh", "weight", "weird", "welcome",
    "weld", "welfare", "well", "west", "wet", "whale", "what", "wheat", "wheel", "when",
    "where", "which", "while", "whip", "whirl", "whisper", "white", "who", "whole", "whom",
    "whose", "why", "wicked", "wide", "widow", "width", "wife", "wild", "will", "win",
    "wind", "window", "wine", "wing", "wings", "wink", "winter", "wipe", "wire", "wisdom",
    "wise", "wish", "wit", "witch", "with", "within", "without", "witness", "wolf",
    "woman", "wonder", "wood", "wool", "word", "work", "world", "worm", "worry", "worse",
    "worst", "worth", "wound", "wrap", "wrath", "wreck", "wrist", "write", "wrong", "yard",
    "yawn", "year", "yearn", "yell", "yellow", "yes", "yet", "yield", "yoke", "young",
    "youth", "zeal", "zebra", "zero", "zinc", "zone", "zoom", "time", "still", "just",
    "heart", "heaven", "happy", "hello", "have", "human", "sin", "illusion", "hey",
    "stop", "go", "oh", "ah", "woah", "yeah", "yea", "yo", "hey", "ok", "okay", "baby",
    "bye", "dear", "farewell", "finish", "finale", "glory", "grace", "kiss", "link",
    "route", "sell", "shade", "sleep", "slip", "snow", "drop", "stay", "sun", "super",
    "surf", "tierra", "dune", "true", "awake", "smile", "butterfly", "ray", "ark", "real",
    "hurt", "hurts", "hurting", "hug", "huge", "hum", "humor", "hundred", "hung", "hunger",
    "hungry", "hunt", "hunter", "hurdle", "hurl", "hurry", "hush", "hut", "hymn", "hype",
    "tiara", "ticket", "tide", "tidy", "tie", "tiger", "tight", "tile", "till", "tilt",
    "timber", "time", "timeless", "timer", "timid", "tin", "tinge", "tint", "tiny", "tip",
    "tire", "tired", "tissue", "title", "sit", "site", "six", "size", "sick", "side",
    "sigh", "sight", "sign", "signal", "silk", "silly", "silver", "similar", "simple",
    "since", "sing", "single", "sink", "sip", "sir", "sister", "tuition", "tulip",
    "tumble", "tumor", "tuna", "tune", "tunic", "tunnel", "turf", "turkey", "turmoil",
    "turn", "turtle", "tusk", "tutor", "tuxedo", "diet", "differ", "different", "difficult",
    "dig", "digest", "digit", "digital", "dignity", "dilemma", "dim", "dime", "dine",
    "dinner", "dip", "direct", "dirty", "disc", "disk", "dismal", "distant", "dive",
    "divide", "divine", "dizzy", "due", "duel", "duet", "duke", "dull", "duly", "dumb",
    "dummy", "dump", "dune", "dung", "dunk", "dupe", "during", "dusk", "dust", "dusty",
    "duty", "zip", "zig", "zigzag", "zilch", "zinc", "zing", "zipper", "zit", "zest",
    "ti", "di", "du", "tu", "si", "hu", "zi",  # avoid mangling stray 2-letter abbreviations
    "situation", "music", "passion", "emotion", "position", "decision", "direction",
    "reflection", "connection", "protection", "affection", "attention", "intention",
    "condition", "tradition", "ambition", "addition", "position", "creation", "nation",
    "station", "vacation", "location", "rotation", "relation", "duration", "mutation",
    "sensation", "temptation", "salvation", "vibration", "celebration", "imagination",
    "destination", "fascination", "infatuation", "revelation", "generation", "operation",
    "situation", "population", "revolution", "evolution", "solution", "pollution",
    "confusion", "conclusion", "delusion", "exclusion", "inclusion", "explosion",
    "collision", "precision", "division", "revision", "provision", "television",
    "expression", "impression", "depression", "obsession", "possession", "confession",
    "progression", "aggression", "permission", "submission", "admission", "mission",
    "session", "tension", "mansion", "pension", "dimension", "extension", "expansion",
    "version", "diversion", "conversion", "excursion", "inversion", "reversion",
    "distortion", "proportion", "abortion", "caution", "motion", "notion", "potion",
    "lotion", "devotion", "solution", "action", "fraction", "reaction", "attraction",
    "distraction", "satisfaction", "interaction", "fiction", "friction", "addiction",
    "prediction", "reflection", "selection", "collection", "election", "injection",
    "rejection", "direction", "infection", "perfection", "inspection", "correction",
    "destruction", "instruction", "construction", "production", "reduction", "seduction",
    "attraction", "beautiful", "dutiful", "pitiful", "plentiful", "merciful", "fanciful",
    "wonderful", "powerful", "colorful", "painful", "hopeful", "grateful", "hateful",
    "graceful", "peaceful", "faithful", "truthful", "youthful", "soulful", "playful",
    "fearful", "tearful", "cheerful", "careful", "useful", "mindful", "sinful", "joyful",
    "shameful", "blissful", "harmful", "restful", "wasteful", "tasteful", "watchful",
    "wishful", "dreadful", "awful", "lawful", "artful", "tactful", "bountiful", "multi",
    "continue", "continues", "continued", "continuing", "continuous", "attitude",
    "gratitude", "solitude", "multitude", "latitude", "longitude", "altitude", "magnitude",
    "aptitude", "fortune", "misfortune", "neptune", "costume", "perfume", "consume",
    "assume", "resume", "presume", "volume", "autumn", "column", "picture", "future",
    "nature", "culture", "capture", "rapture", "torture", "nurture", "feature", "creature",
    "mixture", "texture", "fixture", "gesture", "posture", "lecture", "venture", "adventure",
    "structure", "fracture", "sculpture", "departure", "furniture", "signature", "moisture",
    "pressure", "treasure", "measure", "pleasure", "leisure", "closure", "exposure",
    "enclosure", "composure", "seizure", "figure", "secure", "obscure", "mature", "endure",
    "ensure", "insure", "assure", "pure", "cure", "lure", "sure", "during", "curious",
    "furious", "serious", "glorious", "victorious", "mysterious", "delirious", "hilarious",
    "various", "obvious", "envious", "previous", "devious", "anxious", "conscious",
    "precious", "delicious", "malicious", "suspicious", "ambitious", "nutritious",
    "infectious", "cautious", "gracious", "spacious", "vicious", "luxurious", "spurious",
    "radio", "studio", "audio", "video", "patio", "ratio", "scenario", "shame",
    "shine", "should", "shoot", "short", "shot", "show", "shut", "shatter", "shelter",
    "shimmer", "shiver", "shock", "shoe", "shop", "shore", "shoulder", "shout", "show",
    "shower", "shred", "shriek", "shrine", "shrink", "shroud", "shrug", "shudder", "shuffle",
    "shun", "shut", "shutter", "shy", "caution", "electric", "fantastic", "romantic",
    "dramatic", "exotic", "chaotic", "erotic", "neurotic", "hypnotic", "magnetic",
    "kinetic", "pathetic", "poetic", "athletic", "magnetic", "synthetic", "aesthetic",
    "magic", "tragic", "logic", "toxic", "sonic", "tonic", "iconic", "ironic", "chronic",
    "cosmic", "atomic", "dynamic", "classic", "plastic", "elastic", "arctic", "mystic",
    "basic", "music", "panic", "manic", "cynic", "clinic", "picnic", "lyric", "epic",
    "static", "frantic", "gigantic", "atlantic", "pacific", "specific", "terrific",
    "horrific", "scientific", "positive", "negative", "sensitive", "creative", "relative",
    "active", "passive", "massive", "captive", "festive", "native", "motive", "fugitive",
    "intuitive", "primitive", "definitive", "addictive", "attractive", "protective",
    "destructive", "effective", "selective", "objective", "subjective", "perspective",
    "detective", "collective", "reflective", "respective", "executive", "expensive",
    "offensive", "defensive", "extensive", "intensive", "responsive", "impulsive",
    "compulsive", "repulsive", "explosive", "corrosive", "exclusive", "inclusive",
    "elusive", "abusive", "amusive", "intrusive", "adhesive", "cohesive", "decisive",
    "divisive", "persuasive", "pervasive", "evasive", "invasive", "abrasive", "submissive",
    "dismissive", "permissive", "aggressive", "progressive", "regressive", "repressive",
    "oppressive", "depressive", "expressive", "impressive", "obsessive", "possessive",
    "excessive", "successive", "recessive", "massive", "passive", "active",
    "still", "exist", "existed", "existing", "existence", "resist", "resisted",
    "insist", "assist", "persist", "consist", "sister", "mistake", "history", "mystery",
    "listen", "whisper", "silver", "river", "fever", "never", "ever", "over", "under",
    "after", "winter", "summer", "shiver", "shatter", "scatter", "matter", "better",
    "bitter", "letter", "glitter", "butter", "gutter", "mutter", "stutter", "flutter",
    "clutter", "shutter", "flower", "power", "tower", "shower", "labyrinth", "revelation",
    "ophelia", "nepenthes", "loreley", "cureless", "metropolis", "entichers", "peeping",
    "tom", "bravery", "spiral", "nexus", "bless", "shine", "wild", "route", "chase",
    "trust", "fate", "birth", "blame", "voice", "dune", "real", "kiss", "hurt",
    "divert", "universe", "neo", "all", "year", "falling", "silent", "vivid", "colors",
    "secret", "signs", "rain", "leaves", "scar", "well", "caress", "venus", "round",
    "wish", "dearest", "forbidden", "lover", "drive", "cradle", "dive", "larva", "perfect",
    "pieces", "end", "sell", "snow", "drop", "heure", "lose", "trick", "feeling", "fine",
    "closer", "exist", "twinkle", "seventh", "pretty", "girl", "draws", "alone", "vida",
    "daybreak", "bell", "black", "rose", "hurry", "xmas", "good", "luck", "drink", "season",
    "shade", "wing", "wings", "flap", "forever", "gotta", "brilliant", "years", "happy",
    "ghost", "room", "swell", "spirit", "dreams", "another", "rock", "roll",
    "desire", "burning", "you", "your", "are", "aren", "isn", "wasn", "weren", "don",
    "didn", "doesn", "can", "couldn", "wouldn", "shouldn", "mustn", "ain", "haven",
    "hasn", "hadn", "let", "s", "t", "m", "d", "ve", "re", "ll",
    "faded", "fadeless", "calling", "blooming", "scream", "shout", "screaming",
    "outta", "wanna", "gonna", "gotta", "kinda", "sorta", "lemme", "gimme",
    "yeah", "yea", "uh", "huh", "mmm", "hmm", "hey", "hi", "bye", "c'est", "qu'est",
    "n'ai", "ce", "que", "tu", "as", "pris", "au", "petit", "je", "rien", "ce", "matin",
    "babe", "baby", "darling", "honey", "angel", "devil", "heaven", "hell", "paradise",
    "eternal", "destiny", "mystery", "fantasy", "reality", "memory", "melody", "symphony",
    "harmony", "silence", "violence", "innocence", "distance", "instance", "existence",
    "presence", "essence", "absence", "sentence", "evidence", "audience", "conscience",
    "experience", "difference", "reference", "preference", "conference", "interference",
    "indifference", "coincidence", "convenience", "obedience", "patience", "sequence",
    "eloquence", "consequence", "frequency", "emergency", "tendency", "currency", "agency",
    "urgency", "fluency", "decency", "privacy", "legacy", "piracy", "literacy", "accuracy",
    "democracy", "fantasy", "ecstasy", "heresy", "jealousy", "courtesy", "autopsy",
    "galaxy", "melancholy", "tragedy", "comedy", "remedy", "parody", "custody", "subsidy",
    "body", "everybody", "somebody", "anybody", "nobody", "bloody", "moody", "woody",
    "cloudy", "shady", "lady", "ready", "steady", "already", "heady", "greedy", "needy",
    "seedy", "speedy", "weedy", "reedy", "tidy", "candy", "handy", "sandy", "dandy",
    "bandy", "windy", "study", "muddy", "ruddy", "buddy", "teddy", "daddy", "caddie",
    "buddy", "biddy", "giddy", "kiddie", "middle", "paddle", "saddle", "fiddle", "riddle",
    "huddle", "muddle", "puddle", "cuddle", "doodle", "noodle", "poodle", "needle", "beetle",
    "hurtle", "turtle", "myrtle", "battle", "cattle", "rattle", "tattle", "wattle", "kettle",
    "nettle", "settle", "little", "brittle", "bottle", "mottle", "throttle", "scuttle",
    "shuttle", "mantle", "gentle", "mental", "dental", "rental", "portal", "mortal",
    "brutal", "vital", "fatal", "metal", "petal", "total", "local", "vocal", "focal",
    "royal", "loyal", "trial", "dial", "rival", "vital", "equal", "moral", "coral",
    "rural", "floral", "spiral", "viral", "mural", "feral", "angel", "level", "devil",
    "rebel", "novel", "towel", "model", "label", "panel", "cancel", "hotel", "motel",
    "hostel", "pastel", "gospel", "diesel", "vessel", "travel", "gravel", "marvel",
    "tunnel", "channel", "funnel", "kennel", "fennel", "flannel", "barrel", "quarrel",
    "squirrel", "sorrel", "laurel", "morsel", "dorsal", "tinsel", "counsel", "chisel",
    "mussel", "tassel", "hassle", "castle", "wrestle", "nestle", "pestle", "trestle",
    "thistle", "whistle", "bristle", "gristle", "epistle", "apostle", "jostle", "bustle",
    "hustle", "rustle", "muscle", "puzzle", "muzzle", "guzzle", "nuzzle", "drizzle",
    "frizzle", "sizzle", "fizzle", "nozzle", "dazzle", "frazzle", "razzle", "emboss",
    "across", "gloss", "floss", "cross", "loss", "boss", "toss", "moss", "gross", "chaos",
    "ethos", "pathos", "mythos", "cosmos", "thermos", "albatross", "compass", "trespass",
    "bypass", "surpass", "amass", "harass", "embarrass", "carcass", "canvas", "atlas",
    "alias", "bias", "pious", "focus", "locus", "hocus", "pocus", "crocus", "lotus",
    "status", "apparatus", "stimulus", "calculus", "syllabus", "bus", "plus", "thus",
    "bonus", "tonus", "onus", "genus", "venus", "minus", "sinus", "virus", "walrus",
    "citrus", "chorus", "porous", "torus", "nexus", "plexus", "flex", "plex", "apex",
    "vortex", "cortex", "vertex", "index", "codex", "latex", "annex", "duplex", "complex",
    "convex", "reflex", "prefix", "suffix", "affix", "matrix", "helix", "calyx", "onyx",
    "lynx", "styx", "flux", "crux", "deux", "jeux", "aux", "des", "les", "mes", "tes",
    "ses", "nos", "vos", "une", "est", "sont", "mais", "pour", "dans", "sans", "sous",
    "vers", "chez", "avec", "tout", "tous", "rien", "bien", "très", "plus", "moins",
    "aussi", "comme", "quand", "donc", "puis", "alors", "après", "avant", "entre", "contre",
    "merci", "adieu", "amour", "coeur", "temps", "monde", "jour", "nuit", "ciel", "terre",
    "vent", "pluie", "fleur", "rêve", "yeux", "main", "voix", "peur", "mort", "dieu",
    "seul", "doux", "faux", "vrai", "beau", "noir", "blanc", "rouge", "bleu", "vert",
    "jaune", "gris", "rose", "d'or", "l'amour", "l'heure", "l'air", "l'eau", "l'âme",
    "par", "sur", "non", "oui", "moi", "toi", "lui", "elle", "nous", "vous", "eux",
    "elles", "son", "ton", "mon", "ses", "tes", "mes", "leur", "leurs", "notre", "votre",
    "cette", "ces", "cet", "qui", "quoi", "dont", "où", "si", "ni", "ou", "et", "car",
    "or", "ne", "pas", "point", "jamais", "toujours", "encore", "déjà", "souvent",
    "parfois", "ici", "là", "ailleurs", "partout", "nulle", "part", "beaucoup", "peu",
    "trop", "assez", "tellement", "vraiment", "surtout", "peut", "être", "faire", "dire",
    "aller", "voir", "savoir", "pouvoir", "falloir", "vouloir", "venir", "devoir",
    "prendre", "trouver", "donner", "parler", "aimer", "passer", "mettre", "demander",
    "tenir", "sembler", "laisser", "rester", "penser", "entendre", "regarder", "répondre",
    "rendre", "connaître", "paraître", "arriver", "sentir", "attendre", "vivre", "chercher",
    "sortir", "comprendre", "porter", "devenir", "entrer", "revenir", "écrire", "appeler",
    "tomber", "reprendre", "commencer", "suivre", "montrer", "partir", "mourir", "ouvrir",
    "lire", "arrêter", "servir", "perdre", "recevoir", "monter", "lever", "oser",
    "permettre", "paraître", "oublier", "manger", "mangé", "déjeuner", "matin",
    "suis", "es", "sommes", "êtes", "sont", "étais", "était", "étions", "étiez",
    "étaient", "serai", "seras", "sera", "serons", "serez", "seront", "serais",
    "serait", "serions", "seriez", "seraient", "sois", "soit", "soyons", "soyez",
    "soient", "ai", "as", "a", "avons", "avez", "ont", "avais", "avait", "avions",
    "aviez", "avaient", "aurai", "auras", "aura", "aurons", "aurez", "auront",
    "aurais", "aurait", "aurions", "auriez", "auraient", "aie", "ait", "ayons",
    "ayez", "aient", "pris", "eu", "été", "fait", "dit", "vu", "su", "pu", "lu",
    "mis", "cru", "bu", "sû", "vêtu", "vécu", "mouru", "couru", "tenu", "venu",
}

# Real Japanese words ending in ha/sha/cha that must NOT be split as particle wa
JP_NO_HA_SPLIT = {
    "haha", "shihaisha", "boukansha", "ressha", "kansha", "nakucha", "cha", "sha",
    "yaha", "oha", "aha", "waha", "ha",
}

# Exact phrase-level glued replacements (applied safely before per-token Hepburn rules)
JP_PHRASE_FIXES = [
    # Specific disambiguated / compound glued tokens observed in L'Arc~en~Ciel lyrics
    (re.compile(r"\bbokurahakokohe\b"), "bokura wa koko e"),
    (re.compile(r"\bsoshiteanataha\b"), "soshite anata wa"),
    (re.compile(r"\bsounaanataha\b"), "sou na anata wa"),
    (re.compile(r"\bsouanataniha\b"), "sou anata ni wa"),
    (re.compile(r"\bdakehashinaidekureru\b"), "dake wa shinaide kureru"),
    (re.compile(r"\bunihaumakuikanaine\b"), "u ni wa umaku ikanai ne"),
    (re.compile(r"\bnomabatakiniha\b"), "no mabataki ni wa"),
    (re.compile(r"\bbamouatariha\b"), "ba mou atari wa"),
    (re.compile(r"\bgayoseteha\b"), "ga yosete wa"),
    (re.compile(r"\bsoredakeha\b"), "sore dake wa"),
    (re.compile(r"\banataniha\b"), "anata ni wa"),
    (re.compile(r"\bsaretanoha\b"), "sareta no wa"),
    (re.compile(r"\btetanoha\b"), "teta no wa"),
    (re.compile(r"\bhiitanoha\b"), "hiita no wa"),
    (re.compile(r"\bkurerunoha\b"), "kureru no wa"),
    (re.compile(r"\bdamonoha\b"), "da mono wa"),
    (re.compile(r"\bitanoha\b"), "ita no wa"),
    (re.compile(r"\btanoha\b"), "ta no wa"),
    (re.compile(r"\brunoha\b"), "ru no wa"),
    (re.compile(r"\bnanoha\b"), "na no wa"),
    (re.compile(r"\bkonnichiha\b"), "konnichiwa"),
    (re.compile(r"\bsayonaraha\b"), "sayonara wa"),
    (re.compile(r"\btokimekiha\b"), "tokimeki wa"),
    (re.compile(r"\byasura\s+giha\b"), "yasuragi wa"),
    (re.compile(r"\bsubeteha\b"), "subete wa"),
    (re.compile(r"\bkokoroha\b"), "kokoro wa"),
    (re.compile(r"\bkanojoha\b"), "kanojo wa"),
    (re.compile(r"\bdaremoha\b"), "daremo wa"),
    (re.compile(r"\bbokuraha\b"), "bokura wa"),
    (re.compile(r"\bwatashiha\b"), "watashi wa"),
    (re.compile(r"\banataha\b"), "anata wa"),
    (re.compile(r"\bbokuha\b"), "boku wa"),
    (re.compile(r"\bkimiha\b"), "kimi wa"),
    (re.compile(r"\bkoreha\b"), "kore wa"),
    (re.compile(r"\bsoreha\b"), "sore wa"),
    (re.compile(r"\bimaha\b"), "ima wa"),
    (re.compile(r"\boreha\b"), "ore wa"),
    (re.compile(r"\bkokoha\b"), "koko wa"),
    (re.compile(r"\bjitsuha\b"), "jitsu wa"),
    (re.compile(r"\bbanareha\b"), "banare wa"),
    (re.compile(r"\bedaha\b"), "eda wa"),
    (re.compile(r"\bmeteha\b"), "mete wa"),
    (re.compile(r"\bseteha\b"), "sete wa"),
    (re.compile(r"\bdakeha\b"), "dake wa"),
    (re.compile(r"\bkosoha\b"), "koso wa"),
    (re.compile(r"\bmadeha\b"), "made wa"),
    (re.compile(r"\bniha\b"), "ni wa"),
    (re.compile(r"\bnoha\b"), "no wa"),
    (re.compile(r"\bdeha\b"), "de wa"),
    (re.compile(r"\bteha\b"), "te wa"),
    (re.compile(r"\btoha\b"), "to wa"),
    (re.compile(r"\bkaha\b"), "ka wa"),
    (re.compile(r"\bgiha\b"), "gi wa"),
    # Attached leading ha particle
    (re.compile(r"\bhadokomademo\b"), "wa doko made mo"),
    (re.compile(r"\btarihashinai\b"), "tari wa shinai"),
    (re.compile(r"\bkini\s+hanarenai\b"), "ki ni wa narenai"),
    (re.compile(r"\bnihasetsunaku\b"), "ni wa setsunaku"),
    (re.compile(r"\bnihamou\b"), "ni wa mou"),
    (re.compile(r"\bhamou\b"), "wa mou"),
    (re.compile(r"\bhamata\b"), "wa mata"),
    (re.compile(r"\bhatada\b"), "wa tada"),
    (re.compile(r"\bhamarude\b"), "wa marude"),
    (re.compile(r"\bhasudeni\b"), "wa sudeni"),
    (re.compile(r"\bhaanata\b"), "wa anata"),
    (re.compile(r"\bhaafureru\b"), "wa afureru"),
    (re.compile(r"\bhayagate\b"), "wa yagate"),
    (re.compile(r"\bhadokoka\b"), "wa dokoka"),
    (re.compile(r"\bhatsukanai\b"), "wa tsukanai"),
    (re.compile(r"\bhanaine\b"), "wa nai ne"),
    (re.compile(r"\bhaitsuka\b"), "wa itsuka"),
    (re.compile(r"\bhaima\b"), "wa ima"),
    (re.compile(r"\bhakitto\b"), "wa kitto"),
    (re.compile(r"\bhazutto\b"), "wa zutto"),
    (re.compile(r"\bhakoko\b"), "wa koko"),
    (re.compile(r"\bhasoko\b"), "wa soko"),
    (re.compile(r"\bhanani\b"), "wa nani"),
    (re.compile(r"\bhadare\b"), "wa dare"),
    (re.compile(r"\bhamada\b"), "wa mada"),
    (re.compile(r"\bhanaze\b"), "wa naze"),
    (re.compile(r"\bhaai\b"), "wa ai"),
    (re.compile(r"\bhayume\b"), "wa yume"),
    (re.compile(r"\bhakaze\b"), "wa kaze"),
    (re.compile(r"\bhakimi\b"), "wa kimi"),
    (re.compile(r"\bhaboku\b"), "wa boku"),
    # Attached particle he / heto / heno
    (re.compile(r"\bhetotsuzuku\b"), "e to tsuzuku"),
    (re.compile(r"\bhetofurete\b"), "e to furete"),
    (re.compile(r"\bheto\b"), "e to"),
    (re.compile(r"\bheno\b"), "e no"),
    (re.compile(r"\bnomotohe\b"), "no moto e"),
    (re.compile(r"\bmokokohe\b"), "mo koko e"),
    (re.compile(r"\bkokorohe\b"), "kokoro e"),
    (re.compile(r"\banatahe\b"), "anata e"),
    (re.compile(r"\bkimihe\b"), "kimi e"),
    (re.compile(r"\bashitahe\b"), "ashita e"),
    (re.compile(r"\bsorahe\b"), "sora e"),
    (re.compile(r"\bdokokahe\b"), "dokoka e"),
    (re.compile(r"\bkokohe\b"), "koko e"),
    (re.compile(r"\bsokohe\b"), "soko e"),
    (re.compile(r"\bdokohe\b"), "doko e"),
    (re.compile(r"\bkahe\b"), "ka e"),
    # Common glued Japanese phrases
    (re.compile(r"\bkiminotameni\b"), "kimi no tame ni"),
    (re.compile(r"\bnotameni\b"), "no tame ni"),
    (re.compile(r"\bnoyouni\b"), "no you ni"),
    (re.compile(r"\bnoyouna\b"), "no you na"),
    (re.compile(r"\bnomamade\b"), "no mama de"),
    (re.compile(r"\bnomama\b"), "no mama"),
    (re.compile(r"\bnonaka\b"), "no naka"),
    (re.compile(r"\bnoshita\b"), "no shita"),
    (re.compile(r"\bnoue\b"), "no ue"),
    (re.compile(r"\bnomoto\b"), "no moto"),
    (re.compile(r"\bnouchini\b"), "no uchi ni"),
    (re.compile(r"\bnosobade\b"), "no soba de"),
    (re.compile(r"\bmenomae\b"), "me no mae"),
    (re.compile(r"\banatanotokorokara\b"), "anata no tokoro kara"),
    (re.compile(r"\bikuramogaitemitemo\b"), "ikura mogaite mitemo"),
    (re.compile(r"\bnagaraitsumademo\b"), "nagara itsumademo"),
    (re.compile(r"\bniyurariyurarete\b"), "ni yurari yurarete"),
    (re.compile(r"\bgakodamashiteiru\b"), "ga kodama shite iru"),
    (re.compile(r"\bteshimattaanatano\b"), "te shimatta anata no"),
    (re.compile(r"\bmohizamazukaseta\b"), "mo hizamazukaseta"),
    (re.compile(r"\bdorekuraiwakatterunokana\b"), "dore kurai wakatteru no kana"),
    (re.compile(r"\bbarabaranichirabaru\b"), "barabara ni chirabaru"),
    (re.compile(r"\bmoudounattatteii\b"), "mou dou nattatte ii"),
    (re.compile(r"\bnimodorenainowo\b"), "ni modorenai no wo"),
    (re.compile(r"\bmodorenainowo\b"), "modorenai no wo"),
    (re.compile(r"\bnaikotowo\b"), "nai koto wo"),
    (re.compile(r"\bnukotowo\b"), "nu koto wo"),
    (re.compile(r"\bnianatawokanjiteitanoni\b"), "ni anata wo kanjiteita noni"),
    (re.compile(r"\bsorewotada\b"), "sore wo tada"),
    (re.compile(r"\bwokuretaano\b"), "wo kureta ano"),
    (re.compile(r"\bwotadoreba\b"), "wo tadoreba"),
    (re.compile(r"\bnokarawo\b"), "no kara wo"),
    (re.compile(r"\bwooomo\b"), "wo omo"),
    (re.compile(r"\bwoomo\b"), "wo mo"),
    # Remaining attached *ha particles
    (re.compile(r"\bsokokaraha\b"), "soko kara wa"),
    (re.compile(r"\bdattakotoha\b"), "datta koto wa"),
    (re.compile(r"\bnokotoha\b"), "no koto wa"),
    (re.compile(r"\bretanoha\b"), "reta no wa"),
    (re.compile(r"\bdanoha\b"), "da no wa"),
    (re.compile(r"\bsokoha\b"), "soko wa"),
    (re.compile(r"\breruha\b"), "reru wa"),
    (re.compile(r"\bsaha\b"), "sa wa"),
    # Glued phrases (>=16 chars) including embedded ha/he particles
    (re.compile(r"\banoyasashisamoanotokimekimo\b"), "ano yasashisa mo ano tokimeki mo"),
    (re.compile(r"\bkugurebaitsuninaku\b"), "kugureba itsu ni naku"),
    (re.compile(r"\bmoiikamoshirenai\b"), "mo ii kamoshirenai"),
    (re.compile(r"\barekaraarifureta\b"), "are kara arifureta"),
    (re.compile(r"\bganagusametekureru\b"), "ga nagusamete kureru"),
    (re.compile(r"\bhirakarakoboreta\b"), "hira kara koboreta"),
    (re.compile(r"\btomadoibakaridakedo\b"), "tomadoi bakari dakedo"),
    (re.compile(r"\brukotonakuanataga\b"), "ru koto naku anata ga"),
    (re.compile(r"\bkonnanisobaniirunoni\b"), "konnani soba ni iru noni"),
    (re.compile(r"\bwaketekuretakara\b"), "wakete kureta kara"),
    (re.compile(r"\bshikadekinaimitaisa\b"), "shika dekinai mitai sa"),
    (re.compile(r"\byadorishiteitane\b"), "yadori shiteita ne"),
    (re.compile(r"\btsuredashiteitaiyo\b"), "tsuredashite itai yo"),
    (re.compile(r"\bdakiyoseteitaiyo\b"), "dakiyosete itai yo"),
    (re.compile(r"\bshigamitsuiteita\b"), "shigamitsuite ita"),
    (re.compile(r"\bdemoanatamodouse\b"), "demo anata mo douse"),
    (re.compile(r"\banatagasobaniiru\b"), "anata ga soba ni iru"),
    (re.compile(r"\bgakuzuretemoiisa\b"), "ga kuzurete mo ii sa"),
    (re.compile(r"\bkaratsunagaretenante\b"), "kara tsunagarete nante"),
    (re.compile(r"\bsamokoboreteyukune\b"), "sa mo koborete yuku ne"),
    (re.compile(r"\bshitekaramawarisuru\b"), "shite karamawari suru"),
    (re.compile(r"\bsonomamanoanatadeite\b"), "sono mama no anata de ite"),
    (re.compile(r"\bkumorasetegomenne\b"), "kumorasete gomen ne"),
    (re.compile(r"\banatanosugusobanimata\b"), "anata no sugu soba ni mata"),
    (re.compile(r"\bnimoarimasuyouni\b"), "ni mo arimasu you ni"),
    (re.compile(r"\banatagairukarakono\b"), "anata ga iru kara kono"),
    (re.compile(r"\btazuneteyukukara\b"), "tazunete yuku kara"),
    (re.compile(r"\batarihakasundekukedo\b"), "atari wa kasundeku kedo"),
    (re.compile(r"\bgasobaniitekuretara\b"), "ga soba ni ite kuretara"),
    (re.compile(r"\bfurihodokenakatta\b"), "furihodokenakatta"),
    (re.compile(r"\bsoregaanatatachino\b"), "sore ga anatatachi no"),
    (re.compile(r"\bsorehaanatatachino\b"), "sore wa anatatachi no"),
    (re.compile(r"\bijiwarunakotobakari\b"), "ijiwaru na koto bakari"),
    (re.compile(r"\bitsumademosobaniite\b"), "itsumademo soba ni ite"),
    (re.compile(r"\bnihaunzarinanosa\b"), "ni wa unzari na no sa"),
    (re.compile(r"\byorimobuttobashite\b"), "yori mo buttobashite"),
    (re.compile(r"\bkanaifurishiterukedo\b"), "kanai furi shiteru kedo"),
    (re.compile(r"\bitsumademoanataga\b"), "itsumademo anata ga"),
    (re.compile(r"\bdorekuraiwakatterunokana\b"), "dore kurai wakatteru no kana"),
    (re.compile(r"\btadoruyounihaumakuikanaine\b"), "tadoru you ni wa umaku ikanai ne"),
    (re.compile(r"\bnoyouninattanara\b"), "no you ni natta nara"),
    (re.compile(r"\bnomamadekamawanai\b"), "no mama de kamawanai"),
    (re.compile(r"\bhayawaragetekureruyo\b"), "wa yawaragete kureru yo"),
    (re.compile(r"\bkerarenakattakedo\b"), "kerarenakatta kedo"),
    (re.compile(r"\bnotsumorinanokai\b"), "no tsumori na no kai"),
    (re.compile(r"\bnaimononedarijakiriganai\b"), "naimononedari ja kiri ga nai"),
    (re.compile(r"\barumonobakarijatsumaranai\b"), "aru mono bakari ja tsumaranai"),
    (re.compile(r"\bsorashiteirudake\b"), "sorashite iru dake"),
    (re.compile(r"\bkowakattakaibutsutachimo\b"), "kowakatta kaibutsutachi mo"),
    (re.compile(r"\bhitomitokimekasenagara\b"), "hitomi tokimekasenagara"),
    (re.compile(r"\bsukoshisamishisou\b"), "sukoshi samishisou"),
    (re.compile(r"\bgakakarihitotsuni\b"), "ga kakari hitotsu ni"),
    (re.compile(r"\bmonotomoshinaide\b"), "mono tomo shinaide"),
    (re.compile(r"\bhadokoheyukunoka\b"), "wa doko e yuku no ka"),
    (re.compile(r"\bnisarawareteshimatta\b"), "ni sarawarete shimatta"),
    (re.compile(r"\banatanosobaniitai\b"), "anata no soba ni itai"),
    (re.compile(r"\banatanokotobakari\b"), "anata no koto bakari"),
    (re.compile(r"\bmujakinihashaideitakedo\b"), "mujaki ni hashaide ita kedo"),
    (re.compile(r"\bgakoboreteshimaisoudakara\b"), "ga koborete shimai sou dakara"),
    (re.compile(r"\bkamodoukashiteiruyo\b"), "kamo douka shite iru yo"),
    (re.compile(r"\bnatteshimaisounanoni\b"), "natte shimai sou nanoni"),
    (re.compile(r"\bshiteagerarenaindayo\b"), "shite agerarenai nda yo"),
    (re.compile(r"\breitoreinidakare\b"), "rei to rei ni dakare"),
    (re.compile(r"\byorimokirameiteita\b"), "yori mo kirameite ita"),
    (re.compile(r"\bbakabakashiikedo\b"), "bakabakashii kedo"),
    (re.compile(r"\bmadetsuitekurutsumori\b"), "made tsuite kuru tsumori"),
    (re.compile(r"\bteitanokamoshirenai\b"), "te ita no kamoshirenai"),
    (re.compile(r"\banatagamousugukono\b"), "anata ga mou sugu kono"),
    (re.compile(r"\bwotsunete\b"), "wo tsunete"),
]

_HEPBURN_SUBS = [
    (re.compile(r"jya", re.I), "ja"),
    (re.compile(r"jyu", re.I), "ju"),
    (re.compile(r"jyo", re.I), "jo"),
    (re.compile(r"shya", re.I), "sha"),
    (re.compile(r"shyu", re.I), "shu"),
    (re.compile(r"shyo", re.I), "sho"),
    (re.compile(r"sya", re.I), "sha"),
    (re.compile(r"syu", re.I), "shu"),
    (re.compile(r"syo", re.I), "sho"),
    (re.compile(r"tya", re.I), "cha"),
    (re.compile(r"tyu", re.I), "chu"),
    (re.compile(r"tyo", re.I), "cho"),
    (re.compile(r"cya", re.I), "cha"),
    (re.compile(r"cyu", re.I), "chu"),
    (re.compile(r"cyo", re.I), "cho"),
    (re.compile(r"zya", re.I), "ja"),
    (re.compile(r"zyu", re.I), "ju"),
    (re.compile(r"zyo", re.I), "jo"),
    (re.compile(r"dzu", re.I), "zu"),
    (re.compile(r"(?<!c)ti", re.I), "chi"),
    (re.compile(r"(?<!s)tu", re.I), "tsu"),
    (re.compile(r"(?<!s)si", re.I), "shi"),
    (re.compile(r"(?<![cs])hu", re.I), "fu"),
    (re.compile(r"zi", re.I), "ji"),
    (re.compile(r"di", re.I), "ji"),
    (re.compile(r"du", re.I), "zu"),
]


def _apply_case(src: str, dst: str) -> str:
    if src and src[0].isupper() and src[1:].islower() and dst:
        return dst[0].upper() + dst[1:]
    if len(src) > 1 and src.isupper():
        return dst.upper()
    return dst


def _is_protected_en_token(word: str, id_words: set) -> bool:
    wl = word.lower()
    if wl in id_words:
        return True
    if wl in EN_PROTECTED_WORDS:
        return True
    if "'" in word:
        return True
    if len(word) >= 2 and word.isupper():
        return True
    return False


def _split_attached_wo(word: str) -> str:
    wl = word.lower()
    if wl == "wo" or "wo" not in wl or len(wl) < 3:
        return word
    # Split leading/trailing/medial Japanese particle を (wo)
    parts = re.split(r"(wo)", wl)
    clean_parts = [p for p in parts if p]
    if len(clean_parts) <= 1:
        return word
    joined = " ".join(clean_parts)
    if word[0].isupper() and word[1:].islower():
        joined = joined[0].upper() + joined[1:]
    return joined


def normalize_romaji_line(romaji: str, id_text: str = "") -> str:
    """
    Standardize Japanese Romaji to Modified Hepburn with clean particles (wa, e, wo)
    and word spacing, while strictly preserving English words and phrases.
    """
    if not romaji:
        return romaji

    # Protect pure English / French / [Instrumental] lines untouched
    if id_text and romaji.strip() == id_text.strip():
        return romaji

    text = romaji.translate(FULLWIDTH_PUNCT_MAP)
    if JP_TEXT_RE.search(text):
        text = JP_STRIP_RE.sub("", text)

    # Fix spacing around parentheses/quotes touching letters
    text = re.sub(r"([A-Za-z])(\()", r"\1 \2", text)
    text = re.sub(r"(\))([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])(\"[^\"]+\")", r"\1 \2", text)
    text = re.sub(r"\s+", " ", text).strip()

    # Build per-line protected English word set from `id_text`
    id_words = set(re.findall(r"[A-Za-z']+", (id_text or "").lower()))

    # Disambiguate `kareha` using Indonesian translation ("daun" = 枯葉, else 彼は)
    if re.search(r"\bkareha\b", text, re.I):
        if id_text and "daun" in id_text.lower():
            pass  # keep `kareha` (dead/fallen leaves)
        else:
            text = re.sub(r"\bkareha\b", lambda m: _apply_case(m.group(0), "kare wa"), text, flags=re.I)

    # Apply exact Japanese phrase/particle fixes (only safe JP-specific glued forms)
    for rx, repl in JP_PHRASE_FIXES:
        text = rx.sub(lambda m, r=repl: _apply_case(m.group(0), r), text)

    # Token-by-token Modified Hepburn + attached `wo` splitting + standalone `ha`/`he`
    tokens = re.split(r"(\s+)", text)
    word_positions = [i for i, tok in enumerate(tokens) if not tok.isspace() and tok]

    def nearby_alpha(pos_idx: int, delta: int) -> str:
        t_pos = pos_idx + delta
        if 0 <= t_pos < len(word_positions):
            return re.sub(r"^[^A-Za-z']+|[^A-Za-z']+$", "", tokens[word_positions[t_pos]]).lower()
        return ""

    en_before_he = {"why", "if", "when", "that", "and", "but", "said", "says", "as", "because", "though", "until", "while", "where"}
    en_after_he = {"is", "was", "will", "won't", "can", "could", "would", "should", "has", "had", "does", "did", "said", "says", "knows", "wants", "feels", "loves", "sees", "never", "always", "just", "still"}

    for pos_idx, ti in enumerate(word_positions):
        raw_tok = tokens[ti]
        m = re.match(r"^([^A-Za-z']*)([A-Za-z']+)([^A-Za-z']*)$", raw_tok)
        if not m:
            continue
        lead, word, trail = m.groups()
        wl = word.lower()

        # Standalone particle `ha` -> `wa` (skip laughter "ha ha", sighs "ha...", or preserved EN)
        if wl == "ha":
            prev_w = nearby_alpha(pos_idx, -1)
            next_w = nearby_alpha(pos_idx, 1)
            if prev_w == "ha" or next_w == "ha" or trail.startswith(("!", "...")):
                continue
            if wl not in id_words:
                tokens[ti] = lead + _apply_case(word, "wa") + trail
            continue

        # Standalone particle `he` -> `e` (guard against English pronoun "he")
        if wl == "he":
            prev_w = nearby_alpha(pos_idx, -1)
            next_w = nearby_alpha(pos_idx, 1)
            if prev_w in en_before_he or next_w in en_after_he:
                continue
            if wl not in id_words:
                tokens[ti] = lead + _apply_case(word, "e") + trail
            continue

        if _is_protected_en_token(word, id_words) or wl in JP_NO_HA_SPLIT:
            continue

        new_word = word
        # Split attached Japanese particle `wo`
        if "wo" in wl and wl != "wo":
            new_word = _split_attached_wo(new_word)

        # Apply Modified Hepburn substitutions to each resulting sub-word
        sub_words = new_word.split(" ")
        fixed_subs = []
        for sw in sub_words:
            swl = sw.lower()
            if _is_protected_en_token(sw, id_words):
                fixed_subs.append(sw)
                continue
            cur = sw
            for rx, repl in _HEPBURN_SUBS:
                cur = rx.sub(lambda mm, r=repl: _apply_case(mm.group(0), r), cur)
            fixed_subs.append(cur)

        tokens[ti] = lead + " ".join(fixed_subs) + trail

    result = "".join(tokens)
    result = re.sub(r"\s+", " ", result).strip()
    result = re.sub(r"\s+([,.!?;:)\]])", r"\1", result)
    result = re.sub(r"([(\[])\s+", r"\1", result)
    return result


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
                else:
                    rom_j = normalize_romaji_line(rom_j, id_j)
                results[idx] = {"romaji": rom_j, "id": id_j}
            time.sleep(0.35)
        else:
            for idx in chunk_idx:
                rom_j = romanize_line(lines[idx])
                id_j = translate_single_line_id(lines[idx])
                rom_j = normalize_romaji_line(rom_j, id_j)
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


def fix_romaji_in_albums(target_ids: List[str]) -> Tuple[int, int, List[Tuple[str, str, str]]]:
    files_changed = 0
    lines_changed = 0
    samples: List[Tuple[str, str, str]] = []

    for album_id in target_ids:
        path = os.path.join(DATA_DIR, f"{album_id}.json")
        with open(path, "r", encoding="utf-8") as f:
            album = json.load(f)

        album_dirty = False
        for track in album["tracks"]:
            for ln in track.get("lyrics", []):
                old_rom = ln.get("romaji", "")
                id_txt = ln.get("id", "")
                new_rom = normalize_romaji_line(old_rom, id_txt)
                if new_rom != old_rom:
                    ln["romaji"] = new_rom
                    album_dirty = True
                    lines_changed += 1
                    if len(samples) < 40:
                        samples.append((f"{album_id}#{track['track']}", old_rom, new_rom))

        if album_dirty:
            files_changed += 1
            with open(path, "w", encoding="utf-8") as f:
                json.dump(album, f, ensure_ascii=False, indent=2)

    return files_changed, lines_changed, samples


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch L'Arc~en~Ciel lyrics, romaji & Indonesian translations.")
    parser.add_argument("--album", help="Only process a single album id (e.g. dune, smile, singles)")
    parser.add_argument("--force", action="store_true", help="Re-fetch lyrics even if already populated")
    parser.add_argument("--fix-romaji", action="store_true", help="Standardize existing Romaji lyrics offline without fetching")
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

    if args.fix_romaji:
        files_changed, lines_changed, samples = fix_romaji_in_albums(target_ids)
        print(f"Files modified : {files_changed}/{len(target_ids)}")
        print(f"Lines modified : {lines_changed}")
        for tag, old, new in samples[:20]:
            print(f"  [{tag}] {old!r}  ->  {new!r}")
        return 0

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
