"""Mechanical checks and review aids. They do not certify translation accuracy."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import pymupdf as fitz


HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def digest(path):
    with Path(path).open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def text_lines(page):
    for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
        for line in block["lines"]:
            yield line


def source_chars(line):
    return [(s["font"], c["c"], *(round(v, 1) for v in c["origin"]))
            for s in line["spans"] for c in s["chars"] if c["c"].strip()]


def lost_parts(original, output_lines):
    """Report partial cuts in protected expressions; ignore wholly replaced lines."""
    remaining = {item for line in output_lines for item in source_chars(line)}
    for line in text_lines(original):
        row = source_chars(line)
        mask = [item in remaining for item in row]
        if not any(mask) or all(mask):
            continue
        lost = "".join(item[1] for item in row if item not in remaining)
        saved = "".join(item[1] for item in row if item in remaining)
        if len(lost) > 1 and re.fullmatch("[a-zA-Z .-]+", lost):
            continue
        yield {"at": row[0][2:], "removed": lost[:65], "kept": saved[:65]}


def collisions(lines):
    """Compare ink approximations, not font bounding boxes with CJK line padding."""
    runs = []
    for line in lines:
        if tuple(line["dir"]) != (1, 0):
            continue
        pts = []
        for span in line["spans"]:
            size = span["size"]
            for char in span["chars"]:
                if char["c"].isspace():
                    continue
                x, y = char["origin"]
                width = char["bbox"][2] - char["bbox"][0]
                if width > 1.1:
                    pts.append((x + .085 * width, y - .772 * size, x + .915 * width,
                                y + .081 * size, char["c"], size, y))
        if pts:
            text = "".join(q[4] for q in pts)
            runs.append((min(q[1] for q in pts), max(q[3] for q in pts),
                         min(q[0] for q in pts), max(q[2] for q in pts), text, pts))
    runs.sort(key=lambda item: item[0])
    for i, (_, y1, x0, x1, txt, pts) in enumerate(runs):
        for j in range(i + 1, len(runs)):
            by0, _, bx0, bx1, other, points = runs[j]
            if by0 > y1:
                break
            if bx0 >= x1 or x0 >= bx1 or not (HAN.search(txt) or HAN.search(other)):
                continue
            found = False
            for ax, ay, az, aw, a, size, base in pts:
                if ax > bx1 or az < bx0:
                    continue
                for bx, by, bz, bw, b, size2, base2 in points:
                    if ax >= bz or bx >= az:
                        continue
                    dx = min(az, bz) - max(ax, bx)
                    dy = min(aw, bw) - max(ay, by)
                    ratio = dy / min(aw - ay, bw - by)
                    if ratio < .114 or dx < .19 * min(az - ax, bz - bx):
                        continue
                    if a in ",.。，：；、" and ratio < .45:
                        continue
                    if abs(base - base2) < .05 and min(size, size2) < .8 * max(size, size2):
                        continue
                    yield {"at": [round(ax), round(ay)], "chars": [a, b],
                           "lines": [txt[:35], other[:35]]}
                    found = True
                    break
                if found:
                    break


def inspect_output(source, output, pages, review, expected, render=True):
    if len(source) != len(output) or len(output) != len(pages):
        raise ValueError("Page count changed")
    records = []
    for index, (old, new) in enumerate(zip(source, output), 1):
        if any(abs(a - b) > .01 for a, b in zip(old.rect, new.rect)):
            raise ValueError(f"p.{index}: visible dimensions changed")
        text = new.get_text()
        needed = Counter(HAN.findall(expected[index]))
        actual = Counter(HAN.findall(text))
        missing = needed - actual
        if missing:
            raise ValueError(f"p.{index}: Chinese characters not recoverable: {missing.most_common(8)}")
        if text.count("\ufffd") > old.get_text().count("\ufffd"):
            raise ValueError(f"p.{index}: new replacement glyphs")
        if not pages[index]["keep"] and not actual:
            if not any(op[1].lstrip("~").startswith("pic") for op in pages[index]["ops"]):
                raise ValueError(f"p.{index}: no Chinese translation. Mark intentionally unchanged pages 'keep'.")
        lines = list(text_lines(new))
        pix = new.get_pixmap(matrix=fitz.Matrix(.35, .35), colorspace=fitz.csGRAY)
        if min(pix.samples) >= 239:
            before = old.get_pixmap(matrix=fitz.Matrix(.35, .35), colorspace=fitz.csGRAY)
            if min(before.samples) < 239:
                raise ValueError(f"p.{index}: rendered blank")
        if render:
            scale = min(2.1, 1800 / max(new.rect))
            new.get_pixmap(matrix=fitz.Matrix(scale, scale)).save(review / f"{index:04}.png")
        english = []
        if not pages[index]["keep"]:
            for block in new.get_text("blocks"):
                prose = " ".join(block[4].split())
                if len(re.findall("[A-Za-z]{3,}", prose)) >= 9 and not HAN.search(prose):
                    english.append({"at": [round(v) for v in block[:4]], "start": prose[:135]})
        records.append({
            "page": index, "keep": pages[index]["keep"], "han": sum(actual.values()),
            "overlaps": list(collisions(lines)), "partial_cuts": list(lost_parts(old, lines)),
            "english_to_review": english,
        })
    return records
