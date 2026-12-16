#!/usr/bin/env python3
"""Validate curated anime Anki cards in data/cards.json against data/candidates.json."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

KANJI_RE = re.compile(r"[\u4e00-\u9fff々]")
CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")
RUBY_BLOCK_RE = re.compile(r"<ruby>(.*?)</ruby>", re.DOTALL)
RT_RE = re.compile(r"<rt>(.*?)</rt>", re.DOTALL)


def strip_whitespace(text: str) -> str:
    return re.sub(r"[\s\u3000]+", "", text)


def validate_furigana_html(sentence: str, furi_html: str) -> list[str]:
    errors: list[str] = []
    if not furi_html:
        return ["empty sentence_furigana_html"]

    # Check balanced tags
    if furi_html.count("<ruby>") != furi_html.count("</ruby>"):
        errors.append("unbalanced <ruby> tags")
    if furi_html.count("<rt>") != furi_html.count("</rt>"):
        errors.append("unbalanced <rt> tags")

    # Check each <ruby> block has <rt> and contains kanji in base text
    for m in RUBY_BLOCK_RE.finditer(furi_html):
        inner = m.group(1)
        if "<ruby>" in inner:
            errors.append("nested <ruby> tag")
        rt_matches = RT_RE.findall(inner)
        if not rt_matches:
            errors.append(f"<ruby> block missing <rt>: {m.group(0)}")
        elif any(not rt.strip() for rt in rt_matches):
            errors.append(f"empty <rt> in {m.group(0)}")
        base = RT_RE.sub("", inner)
        if not KANJI_RE.search(base):
            errors.append(f"<ruby> wraps non-kanji base '{base}' in {m.group(0)}")

    # Strip <rt>...</rt> and <ruby></ruby> and compare with sentence
    stripped = RT_RE.sub("", furi_html)
    stripped = stripped.replace("<ruby>", "").replace("</ruby>", "")
    if strip_whitespace(stripped) != strip_whitespace(sentence):
        errors.append(
            f"furigana base mismatch: '{strip_whitespace(stripped)}' != '{strip_whitespace(sentence)}'"
        )
    return errors


def main() -> int:
    cards_path = Path("data/cards.json")
    candidates_path = Path("data/candidates.json")

    if not cards_path.exists():
        print("ERROR: data/cards.json not found")
        return 1
    if not candidates_path.exists():
        print("ERROR: data/candidates.json not found")
        return 1

    cards = json.loads(cards_path.read_text(encoding="utf-8"))
    candidates = json.loads(candidates_path.read_text(encoding="utf-8"))
    cand_by_id = {c["ik_id"]: c for c in candidates}

    errors: list[str] = []
    if len(cards) != 900:
        errors.append(f"Expected 900 cards, found {len(cards)}")

    level_counts = Counter(c.get("level") for c in cards)
    for lvl in ("N5", "N4", "N3"):
        if level_counts[lvl] != 300:
            errors.append(f"Expected 300 {lvl} cards, found {level_counts[lvl]}")

    seen_ids: set[str] = set()
    seen_ik_ids: set[str] = set()
    seen_sentences: set[str] = set()

    required_fields = [
        "id",
        "level",
        "ik_id",
        "anime_slug",
        "anime_title",
        "episode_label",
        "sentence",
        "sentence_furigana_html",
        "translation_ru",
        "grammar_notes",
        "vocab_notes",
        "image",
        "sound",
    ]

    for idx, card in enumerate(cards):
        cid = card.get("id", f"idx-{idx}")
        for field in required_fields:
            if not card.get(field):
                errors.append(f"{cid}: missing/empty field '{field}'")

        if cid in seen_ids:
            errors.append(f"{cid}: duplicate card id")
        seen_ids.add(cid)

        ik_id = card.get("ik_id", "")
        if ik_id in seen_ik_ids:
            errors.append(f"{cid}: duplicate ik_id {ik_id}")
        seen_ik_ids.add(ik_id)

        norm_s = strip_whitespace(card.get("sentence", ""))
        if norm_s in seen_sentences:
            errors.append(f"{cid}: duplicate sentence '{card.get('sentence')}'")
        seen_sentences.add(norm_s)

        cand = cand_by_id.get(ik_id)
        if not cand:
            errors.append(f"{cid}: ik_id '{ik_id}' not found in data/candidates.json")
        else:
            for k in ("image", "sound", "anime_title", "anime_slug"):
                if card.get(k) != cand.get(k):
                    errors.append(
                        f"{cid}: field '{k}' ('{card.get(k)}') != candidate ('{cand.get(k)}')"
                    )

        for ferr in validate_furigana_html(
            card.get("sentence", ""), card.get("sentence_furigana_html", "")
        ):
            errors.append(f"{cid}: {ferr}")

        trans = card.get("translation_ru", "")
        if not CYRILLIC_RE.search(trans):
            errors.append(f"{cid}: translation_ru has no Cyrillic: '{trans}'")

        gnotes = card.get("grammar_notes", [])
        if not isinstance(gnotes, list) or len(gnotes) < 1:
            errors.append(f"{cid}: grammar_notes must have >= 1 item")
        else:
            for g in gnotes:
                if not g.get("pattern") or not g.get("explanation"):
                    errors.append(f"{cid}: invalid grammar_notes item {g}")
                elif not CYRILLIC_RE.search(g["explanation"]):
                    errors.append(f"{cid}: grammar explanation missing Cyrillic: {g}")

        vnotes = card.get("vocab_notes", [])
        if not isinstance(vnotes, list) or len(vnotes) < 1:
            errors.append(f"{cid}: vocab_notes must have >= 1 item")
        else:
            for v in vnotes:
                if not v.get("word") or not v.get("reading") or not v.get("meaning"):
                    errors.append(f"{cid}: invalid vocab_notes item {v}")
                elif not CYRILLIC_RE.search(v["meaning"]):
                    errors.append(f"{cid}: vocab meaning missing Cyrillic: {v}")

    unique_anime = len({c.get("anime_title") for c in cards})
    print(
        f"Checked {len(cards)} cards | N5={level_counts['N5']} N4={level_counts['N4']} "
        f"N3={level_counts['N3']} | Unique anime: {unique_anime}"
    )

    if errors:
        print(f"VALIDATION FAILED ({len(errors)} errors):")
        for err in errors[:40]:
            print("  -", err)
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        return 1

    print("VALIDATION PASSED: 0 errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
