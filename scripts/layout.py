"""Translate layout directives to PDF overlays, preserving untouched page content."""

import io
import math
import re
from statistics import median

import pymupdf as fitz
from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

from typeset import Typesetter


PICTURES = {"pic", "picfit", "piccrop"}


def infer_layout(pages):
    """Conservative column bounds from long text lines grouped by page size."""
    width = pages[0].rect.width
    left, right, across, sizes = [], [], [], []
    for page in pages:
        for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
            for line in block["lines"]:
                x, _, end, _ = line["bbox"]
                if tuple(line["dir"]) != (1, 0) or end - x < .25 * width:
                    continue
                if end < width * .514 and x < .24 * width:
                    left.append((x, end))
                elif x > width * .486 and end > .76 * width:
                    right.append((x, end))
                elif end - x > width * .58:
                    across.append((x, end))
                else:
                    continue
                sizes.extend(s["size"] for s in line["spans"] if len(s["text"]) > 15)

    def bounds(rows):
        starts, ends = zip(*rows)
        return [round(max(0, sorted(starts)[int(len(rows) * .1)]), 2),
                round(min(width, sorted(ends)[int(len(rows) * .9)]), 2)]

    if min(len(left), len(right)) >= 3 and min(len(left), len(right)) * 2 > len(across):
        cols = [bounds(left), bounds(right)]
        if cols[0][1] >= cols[1][0]:
            cols = [[cols[0][0], round(width * .485, 2)], [round(width * .515, 2), cols[1][1]]]
    elif across:
        cols = [bounds(across)]
    else:
        cols = [[round(width * .10, 2), round(width * .90, 2)]]
    # Calibrate only when both margins, both inner edges, and paper dimensions match.
    # Otherwise preserve the measured template, including for nonstandard page sizes.
    samples = [
        (612, 792, [[53.7, 296], [317.7, 559.9]], 9.55, 0, True),
        (595.3, 841.9, [[70.7, 290], [306.4, 525.4]], 10.8, .55, False),
    ]
    for w, h, bounds_ref, body, extra, white in samples:
        if (len(cols) == 2 and abs(width - w) < 2 and abs(pages[0].rect.height - h) < 2
                and all(abs(a - b) < 1.6 for pair, ref in zip(cols, bounds_ref)
                        for a, b in zip(pair, ref))):
            return {"columns": bounds_ref, "body_size": body, "heading_extra": extra,
                    "white_body": white, "padding": [7, 3.5, 8, 4]}
    body = round(max(8.5, min(12, median(sizes))), 2) if sizes else 10
    return {"columns": cols, "body_size": body, "heading_extra": 0, "white_body": False,
            "padding": [0, 0, 0, 0]}


def parse(path, count):
    pages = {}
    current = None
    for n, raw in enumerate(path.read_text("utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        first = re.fullmatch(r"@([0-9]+)(?:\s+keep\s+(.+))?", line)
        if first:
            current = int(first[1])
            if current in pages or not 1 <= current <= count:
                raise ValueError(f"translation.zh:{n}: duplicate or invalid page {current}")
            pages[current] = {"keep": first[2], "ops": []}
            continue
        if current is None or line.startswith("@") or pages[current]["keep"]:
            raise ValueError(f"translation.zh:{n}: expected @page or @page keep reason")
        # Preserve ideographic spaces and leading whitespace in translated code.
        fields = line.split(" ", 2)
        if len(fields) < 2:
            raise ValueError(f"translation.zh:{n}: expected box style [content]")
        key, style = fields[:2]
        value = fields[2] if len(fields) == 3 else ""
        pages[current]["ops"].append((key, style, value, n))
    return pages


def validate_selection(pages, selected):
    unfinished = []
    for number in selected:
        rec = pages.get(number)
        if not rec or not (rec["keep"] or any(s.lstrip("+~") not in ("-", "restore")
                                              for _, s, _, _ in rec["ops"])):
            unfinished.append(number)
    if unfinished:
        raise ValueError(f"Untranslated pages: {unfinished}. Use '@N keep reason' only when intentional.")


def four(text):
    numbers = list(map(float, text.split(",")))
    if len(numbers) != 4 or not all(math.isfinite(v) for v in numbers):
        raise ValueError(f"Expected four finite coordinates: {text}")
    rect = fitz.Rect(numbers)
    if rect.is_empty or rect.is_infinite:
        raise ValueError(f"Invalid rectangle: {text}")
    return rect


def within(rect, page_rect):
    if (rect.is_empty or rect.is_infinite or not all(math.isfinite(v) for v in rect)
            or not (page_rect + (-.1, -.1, .1, .1)).contains(rect)):
        raise ValueError(f"Rectangle {tuple(rect)} outside {tuple(page_rect)}")
    # Intersection converts all edges to single precision in MuPDF. Keep the
    # original coordinates when no clipping is needed, including decimal gutters.
    return rect if page_rect.contains(rect) else rect & page_rect


def box(key, blocks, layout):
    if "," in key:
        return four(key)
    mode = key[0] if key[0].isalpha() else "E"
    if mode not in ("E", "L", "R", "W"):
        raise ValueError(f"Unknown box {key}")
    arg = key[1:] if key[0].isalpha() else key
    if ":" in arg:
        if mode == "E":
            raise ValueError(f"Vertical span requires L, R or W: {key}")
        y0, y1 = map(float, arg.split(":"))
    else:
        ids = list(map(int, arg.split("-")))
        if not 1 <= len(ids) <= 2 or ids[0] > ids[-1] or ids[-1] - ids[0] > 50000:
            raise ValueError(f"Invalid block range {key}")
        bb = fitz.Rect()
        for k in range(ids[0], ids[-1] + 1):
            if k in blocks:
                bb |= blocks[k]
        if bb.is_empty:
            raise ValueError(f"Missing block {key}")
        if mode == "E":
            return bb
        y0, y1 = bb.y0, bb.y1
    cols = layout["columns"]
    if mode == "R" and len(cols) != 2:
        raise ValueError("R requires a two-column layout")
    return fitz.Rect(cols[-1 if mode == "R" else 0][0], y0,
                     cols[0 if mode == "L" else -1][1], y1)


def picture_path(job, name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError(f"Use a simple picture ID (letters, digits, - or _): {name}")
    return job / "raw" / f"{name}.png"


def graphic(job, page, original, rect, style, value, warnings):
    if style == "restore":
        clip = within(four(value) if value else rect, original.rect)
        zoom = min(9, 5400 / max(clip.width, clip.height))
        snap = original.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        page.insert_image(rect, pixmap=snap, keep_proportion=False)
        return
    parts = value.split()
    if len(parts) != (2 if style == "piccrop" else 1):
        raise ValueError(f"Invalid picture directive: {style} {value}")
    name = parts[0]
    path = picture_path(job, name)
    unit = fitz.Rect(0, 0, 1, 1)
    clip = four(parts[1]) if style == "piccrop" else unit
    if not unit.contains(clip):
        raise ValueError("piccrop uses fractions between 0 and 1")
    page.draw_rect(rect, fill=(1, 1, 1), color=None)
    with fitz.open(path) as png:
        bb = png[0].rect
        ratio = (bb.width * clip.width / (bb.height * clip.height)) / (rect.width / rect.height)
        if abs(ratio - 1) > .04 and style != "picfit":
            warnings.append({"page": page.number + 1, "figure": name,
                             "ratio_change": round(ratio, 3), "review": "Check aspect ratio and margins."})
        if style == "piccrop":
            with fitz.open("pdf", png.convert_to_pdf()) as holder:
                bb = holder[0].rect
                cut = fitz.Rect(clip.x0 * bb.width, clip.y0 * bb.height,
                                clip.x1 * bb.width, clip.y1 * bb.height)
                page.show_pdf_page(rect, holder, 0, clip=cut, keep_proportion=False)
        else:
            page.insert_image(rect, filename=str(path), keep_proportion=style == "picfit")


def draw_text(c, engine, a, sty, value, num, key, layout):
    if sty == "grid":
        size, edge, labels = value.split(" ", 2)
        xs = [a.x0] + list(map(float, edge.split(","))) + [a.x1]
        cells = labels.split("|")
        if (len(xs) != len(cells) + 1 or not all(math.isfinite(x) for x in xs)
                or any(r - l <= .8 for l, r in zip(xs, xs[1:]))):
            raise ValueError("grid: check increasing x coordinates and cell count")
        for l, r, cell in zip(xs, xs[1:], cells):
            if cell:
                engine.put(c, fitz.Rect(l + .4, a.y0, r - .4, a.y1), size, cell, num, key, layout)
        return labels
    engine.put(c, a, sty, value, num, key, layout)
    return value


def compose(job, doc, original, project, pages, selected):
    engine = Typesetter(job, project.get("fonts", {}))
    stream = io.BytesIO()
    c = Canvas(stream, pagesize=(doc[0].rect.width, doc[0].rect.height))
    overlays, expected, bookmarks, figures = {}, {}, [], []
    for number in selected:
        page = doc[number - 1]
        if next(page.annots(types=[fitz.PDF_ANNOT_REDACT]), None) is not None:
            raise ValueError(f"p.{number}: unresolved source redactions. Work from a clean copy.")
        layout = {**project["layout"], **project.get("overrides", {}).get(str(number), {})}
        c.setPageSize((page.rect.width, page.rect.height))
        blocks = {b[5]: fitz.Rect(b[:4]) for b in page.get_text("blocks")}
        expected[number] = ""
        overlays[number] = []
        changed = False
        for key, style, value, line in pages[number]["ops"]:
            try:
                flags = re.fullmatch(r"(\+(?:#[A-Fa-f0-9]{6})?)?(~)?(.+)", style)
                fill, skip, sty = flags.groups()
                bg = fill[1:] if fill and len(fill) > 1 else "#ffffff"
                a = within(box(key, blocks, layout), page.rect)
                if not skip:
                    region = fitz.Rect(a)
                    if key[0] in "LRW" and sty[0] in "pPHhcbndfD":
                        outside_l, inside_l, outside_r, inside_r = layout["padding"]
                        region.x0 -= inside_l if key[0] == "R" else outside_l
                        region.x1 += inside_r if key[0] == "L" else outside_r
                    dy = min(.95, region.height * .14)
                    region.y0 += dy
                    region.y1 -= dy
                    page.add_redact_annot(region & page.rect, fill=False, cross_out=False)
                    changed = True
                if fill or (layout["white_body"] and key[0] in "LRW" and sty[0] in "pP"):
                    c.setFillColor(HexColor(bg))
                    c.rect(a.x0, page.rect.height - a.y1, a.width, a.height, stroke=0, fill=1)
                if sty in PICTURES or sty == "restore":
                    if fill:
                        raise ValueError("Pictures already cover the destination. Use no + prefix.")
                    overlays[number].append((a, sty, value, line))
                elif sty != "-":
                    if sty.startswith(("H", "h")):
                        bookmarks.append([1, value.replace("|", " ").replace("**", ""), number])
                    expected[number] += draw_text(c, engine, a, sty, value, number, key, layout)
                elif value:
                    raise ValueError("A removal box takes no text")
            except Exception as exc:
                raise ValueError(f"p.{number} translation.zh:{line} {key} {style}: {exc}") from exc
        if changed:
            page.apply_redactions(images=0, graphics=0, text=0)
        c.showPage()
    if engine.missing:
        raise ValueError(f"Missing glyphs: {sorted(engine.missing)}. Select additional fonts.")
    c.save()
    with fitz.open("pdf", stream.getvalue()) as layers:
        for index, number in enumerate(selected):
            page = doc[number - 1]
            for rect, sty, value, line in overlays[number]:
                try:
                    graphic(job, page, original[number - 1], rect, sty, value, figures)
                except Exception as exc:
                    raise ValueError(f"p.{number} translation.zh:{line}: {exc}") from exc
            if layers[index].get_contents():
                page.show_pdf_page(page.rect, layers, index)
    if bookmarks:
        doc.set_toc(bookmarks)
    doc.set_metadata({**doc.metadata, "title": project["title"] + " ｜ 简体中文译本",
                      "subject": "学术论文中文翻译，页码与原版对应"})
    return expected, {"fonts": engine.sources, "typesetting": engine.warnings, "figures": figures}
