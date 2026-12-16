#!/usr/bin/env python3
"""Download media assets and build dist/Anime_Japanese_N5_N4_N3_RU.apkg."""

from __future__ import annotations

import html
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import genanki
import requests

MEDIA_BASE = "https://immersionkit.s3.bhs.io.cloud.ovh.net/media/anime"
MODEL_ID = 1894326105
DECK_IDS = {
    "N5": 1894326201,
    "N4": 1894326202,
    "N3": 1894326203,
}
DECK_NAMES = {
    "N5": "Anime Japanese::01 — JLPT N5",
    "N4": "Anime Japanese::02 — JLPT N4",
    "N3": "Anime Japanese::03 — JLPT N3",
}
OUTPUT_APKG = Path("dist/Anime_Japanese_N5_N4_N3_RU.apkg")
MEDIA_CACHE_DIR = Path("media_cache")


def is_valid_jpeg(data: bytes) -> bool:
    return len(data) >= 5000 and data[:2] == b"\xff\xd8"


def is_valid_mp3(data: bytes) -> bool:
    if len(data) < 3000:
        return False
    if data[:3] == b"ID3":
        return True
    # MPEG audio frame sync (11 set bits: 0xFF followed by >= 0xE0)
    return data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


def download_file(
    session: requests.Session, url: str, dest: Path, kind: str
) -> Path:
    if dest.exists():
        data = dest.read_bytes()
        if (kind == "jpg" and is_valid_jpeg(data)) or (kind == "mp3" and is_valid_mp3(data)):
            return dest

    last_err: Exception | None = None
    for attempt in range(4):
        try:
            resp = session.get(url, timeout=25)
            resp.raise_for_status()
            data = resp.content
            valid = is_valid_jpeg(data) if kind == "jpg" else is_valid_mp3(data)
            if not valid:
                raise ValueError(f"Invalid {kind} payload ({len(data)} bytes) from {url}")
            dest.write_bytes(data)
            return dest
        except Exception as exc:
            last_err = exc
            time.sleep(0.5 * (attempt + 1))

    raise RuntimeError(f"Failed to download {url}: {last_err}")


def format_grammar_html(notes: list[dict]) -> str:
    parts = []
    for item in notes:
        pat = html.escape(item["pattern"])
        exp = html.escape(item["explanation"])
        parts.append(
            f'<div class="note-item"><span class="note-key">{pat}</span> — {exp}</div>'
        )
    return "\n".join(parts)


def format_vocab_html(notes: list[dict]) -> str:
    parts = []
    for item in notes:
        word = html.escape(item["word"])
        reading = html.escape(item["reading"])
        meaning = html.escape(item["meaning"])
        parts.append(
            f'<div class="note-item"><span class="note-key">{word}</span> '
            f'<span class="note-reading">[{reading}]</span> — {meaning}</div>'
        )
    return "\n".join(parts)


def main() -> None:
    cards_path = Path("data/cards.json")
    cards = json.loads(cards_path.read_text(encoding="utf-8"))
    MEDIA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_APKG.parent.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    session.headers.update({"User-Agent": "anime-japanese-anki-builder/1.0"})

    print(f"Downloading media for {len(cards)} cards ({len(cards) * 2} files)...")
    media_tasks = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        for card in cards:
            cid = card["id"]
            title_q = quote(card["anime_title"])
            img_url = f"{MEDIA_BASE}/{title_q}/media/{quote(card['image'])}"
            snd_url = f"{MEDIA_BASE}/{title_q}/media/{quote(card['sound'])}"
            img_dest = MEDIA_CACHE_DIR / f"{cid}.jpg"
            snd_dest = MEDIA_CACHE_DIR / f"{cid}.mp3"
            media_tasks.append(pool.submit(download_file, session, img_url, img_dest, "jpg"))
            media_tasks.append(pool.submit(download_file, session, snd_url, snd_dest, "mp3"))

        done = 0
        for fut in as_completed(media_tasks):
            fut.result()
            done += 1
            if done % 200 == 0 or done == len(media_tasks):
                print(f"  Media ready: {done}/{len(media_tasks)}")

    front_html = Path("templates/front.html").read_text(encoding="utf-8")
    back_html = Path("templates/back.html").read_text(encoding="utf-8")
    style_css = Path("templates/style.css").read_text(encoding="utf-8")

    model = genanki.Model(
        MODEL_ID,
        "Anime Japanese Sentence (RU)",
        fields=[
            {"name": "CardId"},
            {"name": "Level"},
            {"name": "AnimeTitle"},
            {"name": "Episode"},
            {"name": "Sentence"},
            {"name": "SentenceFurigana"},
            {"name": "TranslationRU"},
            {"name": "GrammarHTML"},
            {"name": "VocabHTML"},
            {"name": "ImageFile"},
            {"name": "Audio"},
        ],
        templates=[
            {
                "name": "Anime Quote Card",
                "qfmt": front_html,
                "afmt": back_html,
            }
        ],
        css=style_css,
    )

    decks = {
        lvl: genanki.Deck(DECK_IDS[lvl], DECK_NAMES[lvl])
        for lvl in ("N5", "N4", "N3")
    }

    media_files: list[str] = []
    for card in cards:
        cid = card["id"]
        lvl = card["level"]
        img_name = f"{cid}.jpg"
        snd_name = f"{cid}.mp3"
        media_files.append(str(MEDIA_CACHE_DIR / img_name))
        media_files.append(str(MEDIA_CACHE_DIR / snd_name))

        note = genanki.Note(
            model=model,
            guid=genanki.guid_for("anime-japanese-anki-v1", cid),
            tags=[f"JLPT::{lvl}", f"anime::{card['anime_slug']}"],
            fields=[
                cid,
                lvl,
                card["anime_title"],
                card["episode_label"],
                card["sentence"],
                card["sentence_furigana_html"],
                card["translation_ru"],
                format_grammar_html(card["grammar_notes"]),
                format_vocab_html(card["vocab_notes"]),
                f'<img src="{img_name}">',
                f"[sound:{snd_name}]",
            ],
        )
        decks[lvl].add_note(note)

    package = genanki.Package(list(decks.values()))
    package.media_files = media_files
    package.write_to_file(str(OUTPUT_APKG))

    size_mb = OUTPUT_APKG.stat().st_size / (1024 * 1024)
    print(f"Built {OUTPUT_APKG} ({size_mb:.2f} MB) with {len(media_files)} media files.")


if __name__ == "__main__":
    main()
