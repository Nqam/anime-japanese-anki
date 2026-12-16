#!/usr/bin/env python3
"""Verify integrity of dist/Anime_Japanese_N5_N4_N3_RU.apkg."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

APKG_PATH = Path("dist/Anime_Japanese_N5_N4_N3_RU.apkg")


def main() -> int:
    if not APKG_PATH.exists():
        print(f"ERROR: {APKG_PATH} does not exist")
        return 1

    with zipfile.ZipFile(APKG_PATH, "r") as zf:
        names = set(zf.namelist())
        if "media" not in names:
            print("ERROR: missing 'media' entry in apkg")
            return 1

        db_name = "collection.anki21" if "collection.anki21" in names else "collection.anki2"
        if db_name not in names:
            print("ERROR: missing collection database in apkg")
            return 1

        media_map = json.loads(zf.read("media").decode("utf-8"))
        if len(media_map) != 1800:
            print(f"ERROR: expected 1800 media entries, found {len(media_map)}")
            return 1

        for idx_key, fname in media_map.items():
            if idx_key not in names:
                print(f"ERROR: missing media blob '{idx_key}' for '{fname}'")
                return 1
            info = zf.getinfo(idx_key)
            if info.file_size < 3000:
                print(f"ERROR: media '{fname}' ({idx_key}) too small: {info.file_size} B")
                return 1

        packaged_filenames = set(media_map.values())

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / db_name
            db_path.write_bytes(zf.read(db_name))
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()

            notes = cur.execute("SELECT id, flds FROM notes").fetchall()
            cards = cur.execute("SELECT id, nid, did FROM cards").fetchall()
            decks_raw, models_raw = cur.execute("SELECT decks, models FROM col").fetchone()
            decks = json.loads(decks_raw)
            models = json.loads(models_raw)
            conn.close()

    if len(notes) != 900:
        print(f"ERROR: expected 900 notes, found {len(notes)}")
        return 1
    if len(cards) != 900:
        print(f"ERROR: expected 900 cards, found {len(cards)}")
        return 1

    deck_counts = Counter(decks[str(did)]["name"] for _, _, did in cards)
    print("Subdecks:", dict(deck_counts))
    if len(deck_counts) != 3 or any(v != 300 for v in deck_counts.values()):
        print("ERROR: expected 3 subdecks with 300 cards each")
        return 1

    anime_titles: set[str] = set()
    for nid, flds_str in notes:
        fields = flds_str.split("\x1f")
        if len(fields) != 11:
            print(f"ERROR: note {nid} has {len(fields)} fields, expected 11")
            return 1
        cid, lvl, anime_title, ep, sent, furi, trans, gram, vocab, img_file, audio = fields
        anime_titles.add(anime_title)
        expected_img = f'<img src="{cid}.jpg">'
        if img_file != expected_img or f"{cid}.jpg" not in packaged_filenames:
            print(f"ERROR: {cid} image mismatch: {img_file}")
            return 1
        expected_audio = f"[sound:{cid}.mp3]"
        if audio != expected_audio or f"{cid}.mp3" not in packaged_filenames:
            print(f"ERROR: {cid} audio mismatch: {audio}")
            return 1
        if not all([cid, lvl, anime_title, ep, sent, furi, trans, gram, vocab]):
            print(f"ERROR: {cid} has empty field")
            return 1

    anime_models = [m for m in models.values() if "Anime" in m.get("name", "")]
    if not anime_models:
        print("ERROR: Anime model not found in col.models")
        return 1
    for m in anime_models:
        for tmpl in m.get("tmpls", []):
            for fmt_name in ("qfmt", "afmt"):
                fmt = tmpl.get(fmt_name, "")
                if 'src="{{ImageFile}}"' in fmt:
                    print(f"ERROR: template {fmt_name} still contains src=\"{{{{ImageFile}}}}\"")
                    return 1
                if "{{ImageFile}}" not in fmt:
                    print(f"ERROR: template {fmt_name} missing {{{{ImageFile}}}}")
                    return 1

    size_mb = APKG_PATH.stat().st_size / (1024 * 1024)
    print(
        f"VERIFIED {APKG_PATH} ({size_mb:.2f} MB) | {len(notes)} notes | "
        f"{len(media_map)} media files | {len(anime_titles)} unique anime."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
