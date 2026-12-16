#!/usr/bin/env python3
"""Fetch and validate anime sentence candidates from Immersion Kit API v2."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import requests

API_BASE = "https://apiv2.immersionkit.com"
MEDIA_BASE = "https://immersionkit.s3.bhs.io.cloud.ovh.net/media/anime"

MOVIES = {
    "Castle in the sky",
    "From Up on Poppy Hill",
    "Grave of the Fireflies",
    "Howl's Moving Castle",
    "Kiki's Delivery Service",
    "My Neighbor Totoro",
    "Only Yesterday",
    "Princess Mononoke",
    "Spirited Away",
    "The Cat Returns",
    "The Garden of Words",
    "The Girl Who Leapt Through Time",
    "The Secret World of Arrietty",
    "The Tunnel to Summer, the Exit of Goodbyes",
    "The Wind Rises",
    "Weathering with You",
    "When Marnie Was There",
    "Whisper of the Heart",
    "Wolf Children",
    "Your Name",
}

KEYWORDS_BY_LEVEL = {
    "N5": [
        "一緒", "昨日", "天気", "部屋", "電話", "飲む", "聞く", "読む", "書く", "買う",
        "待つ", "帰る", "できる", "ほしい", "楽しい", "美味しい", "面白い", "忙しい", "家族", "先生",
    ],
    "N4": [
        "相談", "意味", "経験", "練習", "覚える", "決める", "調べる", "届く", "続く", "変わる",
        "残る", "戻る", "守る", "信じる", "選ぶ", "伝える", "比べる", "慣れる", "間に合う", "気がつく",
    ],
    "N3": [
        "偶然", "記憶", "現実", "理想", "条件", "結果", "状況", "関係", "影響", "存在",
        "感情", "努力", "奇跡", "希望", "不安", "誤解", "解決", "変化", "価値", "目的",
    ],
}

KANJI_RE = re.compile(r"[\u4e00-\u9fff]")
NON_JP_ARTIFACT_RE = re.compile(r"[\n\r]|^[「『（《【\[].*[」』）》】\]]$")


def parse_episode(display_title: str, image_filename: str) -> str | None:
    """Parse season/episode label or 'Фильм' from anime title and media filename."""
    if display_title in MOVIES:
        return "Фильм"

    stem = Path(image_filename).stem
    # Strip trailing timestamp(s) like _0.12.45.419 or _0.10.57.220-0.11.00.420
    prefix = re.sub(r"_\d+\.\d+\.\d+(?:\.\d+)?(?:-\d+\.\d+\.\d+(?:\.\d+)?)?$", "", stem)

    # Pattern 1: S2_09, S02E09, S1_E05
    m = re.search(r"[_\s-]S(\d{1,2})[_\s-]*E?(\d{1,3})(?:[_\s-]|$)", prefix, re.IGNORECASE)
    if m:
        season = int(m.group(1))
        ep = int(m.group(2))
        if 1 <= ep <= 500:
            return f"Сезон {season}, серия {ep}"

    # Pattern 2: _E11_1 or _E15
    m = re.search(r"[_\s-]E(\d{1,3})(?:[_\s-]|$)", prefix, re.IGNORECASE)
    if m:
        ep = int(m.group(1))
        if 1 <= ep <= 500:
            return f"Серия {ep}"

    # Pattern 3: _-_15 or _01 or _02
    m = re.search(r"(?:_-_|[_-])(\d{1,3})(?:_\d+)?$", prefix)
    if m:
        ep = int(m.group(1))
        # Avoid matching years like 2006 in Kanon__2006_
        if 1 <= ep <= 500 and not (1980 <= ep <= 2030):
            return f"Серия {ep}"

    # Pattern 4: attached digits like CardCaptorSakura36_67
    m = re.search(r"[A-Za-z](\d{1,3})(?:_\d+)?$", prefix)
    if m:
        ep = int(m.group(1))
        if 1 <= ep <= 500:
            return f"Серия {ep}"

    return None


def clean_sentence_len(sentence: str) -> int:
    s = re.sub(r"[\s\u3000「」『』（）《》【】…―〜・！？。、,.!?\"'“”]", "", sentence)
    return len(s)


def is_good_sentence(sentence: str) -> bool:
    if not sentence or "\n" in sentence or "\r" in sentence:
        return False
    if NON_JP_ARTIFACT_RE.search(sentence.strip()):
        # Allow quotes only if they aren't purely speaker tags
        if sentence.strip().startswith(("（", "(")) and sentence.strip().endswith(("）", ")")):
            return False
    length = clean_sentence_len(sentence)
    if length < 7 or length > 36:
        return False
    if not KANJI_RE.search(sentence):
        return False
    return True


def build_media_url(display_title: str, filename: str) -> str:
    return f"{MEDIA_BASE}/{quote(display_title)}/media/{quote(filename)}"


def head_media(session: requests.Session, url: str) -> tuple[bool, int]:
    for attempt in range(2):
        try:
            resp = session.head(url, timeout=10, allow_redirects=True)
            if resp.status_code == 200:
                size = int(resp.headers.get("Content-Length") or 0)
                return True, size
            return False, 0
        except requests.RequestException:
            if attempt == 0:
                time.sleep(0.3)
    return False, 0


def validate_candidate(session: requests.Session, item: dict) -> dict | None:
    img_url = build_media_url(item["anime_title"], item["image"])
    snd_url = build_media_url(item["anime_title"], item["sound"])
    ok_img, img_size = head_media(session, img_url)
    if not ok_img or img_size < 6000:
        return None
    ok_snd, snd_size = head_media(session, snd_url)
    if not ok_snd or snd_size < 4000:
        return None
    item["image_bytes"] = img_size
    item["sound_bytes"] = snd_size
    return item


def main() -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": "anime-japanese-anki-fetcher/1.0"})

    print("Fetching Immersion Kit index_meta...")
    meta_resp = session.get(f"{API_BASE}/index_meta", timeout=20)
    meta_resp.raise_for_status()
    meta_data = meta_resp.json().get("data", {})

    anime_map: dict[str, str] = {
        slug: info["title"]
        for slug, info in meta_data.items()
        if info.get("category") == "anime" and info.get("title")
    }
    print(f"Loaded {len(anime_map)} anime titles.")

    raw_by_level: dict[str, list[dict]] = {"N5": [], "N4": [], "N3": []}
    seen_ids: set[str] = set()
    seen_sentences: set[str] = set()

    existing_candidates: list[dict] = []
    cand_path = Path("data/candidates.json")
    if cand_path.exists():
        existing_candidates = json.loads(cand_path.read_text(encoding="utf-8"))
        for c in existing_candidates:
            seen_ids.add(c["ik_id"])
            seen_sentences.add(re.sub(r"\s+", "", c["sentence"]))
        print(f"Loaded {len(existing_candidates)} existing candidates.")

    cards_path = Path("data/cards.json")
    if cards_path.exists():
        for c in json.loads(cards_path.read_text(encoding="utf-8")):
            seen_ids.add(c["ik_id"])
            seen_sentences.add(re.sub(r"\s+", "", c["sentence"]))
        print(f"Pre-populated seen set from data/cards.json (total seen_ids={len(seen_ids)}).")

    for level, keywords in KEYWORDS_BY_LEVEL.items():
        print(f"Querying {level} ({len(keywords)} keywords)...")
        for kw in keywords:
            examples = []
            for attempt in range(4):
                try:
                    r = session.get(
                        f"{API_BASE}/search",
                        params={"q": kw, "category": "anime"},
                        timeout=20,
                    )
                    if r.status_code == 429:
                        wait_s = int(r.headers.get("Retry-After") or (6 * (attempt + 1)))
                        print(f"  [{level}] {kw}: HTTP 429, sleeping {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                    if r.status_code != 200:
                        print(f"  [{level}] {kw}: HTTP {r.status_code}")
                        break
                    examples = r.json().get("examples", [])
                    break
                except Exception as exc:
                    print(f"  [{level}] {kw}: error {exc}")
                    time.sleep(2)
            if not examples:
                time.sleep(1.5)
                continue

            # Shuffle/spread across anime by taking up to 2 per anime per keyword
            per_anime_kw: Counter[str] = Counter()
            for ex in examples:
                ik_id = ex.get("id", "")
                slug = ex.get("title", "")
                sentence = (ex.get("sentence") or "").strip()
                furi = (ex.get("sentence_with_furigana") or "").strip()
                image = ex.get("image") or ""
                sound = ex.get("sound") or ""
                trans = (ex.get("translation") or "").strip()

                if not (ik_id and slug in anime_map and sentence and furi and image and sound):
                    continue
                if ik_id in seen_ids:
                    continue
                norm_s = re.sub(r"\s+", "", sentence)
                if norm_s in seen_sentences:
                    continue
                if not is_good_sentence(sentence):
                    continue

                display_title = anime_map[slug]
                ep_label = parse_episode(display_title, image)
                if not ep_label:
                    continue
                if per_anime_kw[slug] >= 4:
                    continue

                per_anime_kw[slug] += 1
                seen_ids.add(ik_id)
                seen_sentences.add(norm_s)
                raw_by_level[level].append(
                    {
                        "level_hint": level,
                        "query_kw": kw,
                        "ik_id": ik_id,
                        "anime_slug": slug,
                        "anime_title": display_title,
                        "episode_label": ep_label,
                        "sentence": sentence,
                        "sentence_with_furigana": furi,
                        "translation_en": trans,
                        "image": image,
                        "sound": sound,
                    }
                )
            time.sleep(1.5)

    for lvl in ("N5", "N4", "N3"):
        print(f"Raw filtered {lvl}: {len(raw_by_level[lvl])}")

    # Select diverse pool of up to 360 NEW per level to validate media (target >= 260 new valid per level)
    to_validate: list[dict] = []
    global_anime_cap: Counter[str] = Counter()
    for lvl in ("N5", "N4", "N3"):
        # Round-robin by anime slug so all anime get represented evenly
        by_anime: dict[str, list[dict]] = {}
        for item in raw_by_level[lvl]:
            by_anime.setdefault(item["anime_slug"], []).append(item)

        picked_lvl: list[dict] = []
        idx = 0
        while len(picked_lvl) < 360:
            added_this_round = False
            for slug in sorted(by_anime.keys()):
                items = by_anime[slug]
                if idx < len(items) and global_anime_cap[slug] < 25:
                    picked_lvl.append(items[idx])
                    global_anime_cap[slug] += 1
                    added_this_round = True
                    if len(picked_lvl) >= 360:
                        break
            if not added_this_round:
                break
            idx += 1
        to_validate.extend(picked_lvl)

    print(f"Validating media for {len(to_validate)} new candidates...")
    verified_new_by_level: dict[str, list[dict]] = {"N5": [], "N4": [], "N3": []}
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(validate_candidate, session, item) for item in to_validate]
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                lvl = res["level_hint"]
                if len(verified_new_by_level[lvl]) < 260:
                    verified_new_by_level[lvl].append(res)

    final_candidates = (
        existing_candidates
        + verified_new_by_level["N5"]
        + verified_new_by_level["N4"]
        + verified_new_by_level["N3"]
    )
    unique_anime = len({c["anime_slug"] for c in final_candidates})
    print(
        f"New verified -> N5: {len(verified_new_by_level['N5'])}, "
        f"N4: {len(verified_new_by_level['N4'])}, N3: {len(verified_new_by_level['N3'])} | "
        f"Total candidates: {len(final_candidates)}, unique anime: {unique_anime}"
    )

    out_path = Path("data/candidates.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(final_candidates, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
