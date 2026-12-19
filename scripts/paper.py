#!/usr/bin/env python3
"""Prepare, typeset, audit and publish a translated paper. No network calls."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

import pymupdf as fitz

from audit import digest, inspect_output, save_json
from layout import (PICTURES, compose, four, infer_layout, parse, picture_path,
                    validate_selection, within)


@contextmanager
def opened(path):
    with fitz.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or not len(doc):
            raise ValueError("Use an accessible, nonempty PDF.")
        for page in doc:
            if page.rotation:
                page.remove_rotation()
        yield doc


def init(source, job):
    if job.exists() and any(job.iterdir()):
        raise FileExistsError(f"Choose an empty job directory. Already populated: {job}")
    if not source.is_file():
        raise FileNotFoundError(source)
    with opened(source) as doc:
        sha = digest(source)
        job.mkdir(parents=True, exist_ok=True)
        for name in ("blocks", "thumb", "ref", "raw", "prompts", "fonts", "proof", "qa"):
            (job / name).mkdir()
        copy = job / "source.pdf"
        shutil.copyfile(source, copy)
        if sha != digest(copy):
            raise ValueError("Source changed while copying")
        groups = defaultdict(list)
        sparse = []
        for n, pg in enumerate(doc, 1):
            groups[tuple(round(t, 1) for t in (pg.rect.width, pg.rect.height))].append(n)
            lines = []
            for b in pg.get_text("blocks"):
                coords = ",".join(f"{r:.2f}" for r in b[:4])
                lines.append(f"{b[5]}\t{coords}\t{b[4].strip()}\n")
            if len(pg.get_text().strip()) < 50:
                sparse.append(n)
            (job / "blocks" / f"{n:04}.txt").write_text("\n".join(lines), encoding="utf-8")
            scale = min(1.6, 1050 / max(pg.rect))
            pg.get_pixmap(matrix=fitz.Matrix(scale, scale)).save(job / "thumb" / f"{n:04}.png")
        layouts = {g: infer_layout([doc[num - 1] for num in nums]) for g, nums in groups.items()}
        main = max(groups, key=lambda group: len(groups[group]))
        overrides = {str(num): layouts[g] for g in groups if g != main for num in groups[g]}
        data = {"title": source.stem, "pages": len(doc), "source_sha256": sha,
                "layout": layouts[main], "overrides": overrides, "fonts": {},
                "sparse_pages": sparse}
        save_json(job / "project.json", data)
        (job / "translation.zh").write_text(
            "\n".join(f"@{n}\n" for n in range(1, len(doc) + 1)), encoding="utf-8")
        print(f"{len(doc)} pages. Layout estimate: {data['layout']}")
        if sparse:
            print("Review low-text pages visually (OCR may be needed):", sparse)
        print(job.resolve())


def read_project(job):
    data = json.loads((job / "project.json").read_text("utf-8-sig"))
    if digest(job / "source.pdf") != data["source_sha256"]:
        raise ValueError("source.pdf no longer matches the imported original")
    return data


def input_hash(job, pages):
    paths = {job / name for name in ("source.pdf", "project.json", "translation.zh")}
    for info in pages.values():
        for _, style, value, _ in info["ops"]:
            if style.lstrip("~") in PICTURES:
                paths.add(picture_path(job, value.split(" ", 1)[0]))
    h = hashlib.sha256()
    for file in sorted(paths):
        h.update(file.relative_to(job).as_posix().encode("utf-8"))
        h.update(digest(file).encode("ascii"))
    return h.hexdigest()


def choose(expression, count):
    selected = set()
    for item in expression.split(","):
        match = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", item.strip())
        if not match:
            raise ValueError(f"Expected a page or inclusive range: {item}")
        a, b = int(match[1]), int(match[2] or match[1])
        if not 1 <= a <= b <= count:
            raise ValueError(f"Invalid page(s): {item} of {count}")
        selected.update(range(a, b + 1))
    return sorted(selected)


def crop(job, number, rect, name, width, draft):
    data = read_project(job)
    if not 1 <= number <= data["pages"] or not 64 <= width <= 10000:
        raise ValueError("Check page and requested width (64–10000 pixels)")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Choose a simple crop ID")
    target = job / ("proof" if draft else "ref") / (name + ".png")
    with opened(job / ("draft.pdf" if draft else "source.pdf")) as doc:
        page = doc[number - 1]
        area = page.rect if rect == "full" else within(four(rect), page.rect)
        factor = min(width / area.width, 10000 / area.height)
        pg = page.get_pixmap(matrix=fitz.Matrix(factor, factor), clip=area, alpha=False)
        pg.save(target)
        print(target.resolve(), pg.width, pg.height, "px")
        print("Page coordinates = (pixel + origin) / scale. Origin:", pg.x, pg.y, "scale:", factor)


def build(job, selection=None):
    project = read_project(job)
    pages = parse(job / "translation.zh", project["pages"])
    chosen = choose(selection, project["pages"]) if selection else list(range(1, project["pages"] + 1))
    validate_selection(pages, chosen)
    sha = None if selection else input_hash(job, pages)
    with opened(job / "source.pdf") as doc, opened(job / "source.pdf") as original:
        if len(doc) != project["pages"]:
            raise ValueError("project.json page count differs from original")
        expected, report = compose(job, doc, original, project, pages, chosen)
        if selection:
            for n in chosen:
                page = doc[n - 1]
                scale = min(2.4, 2000 / max(page.rect))
                page.get_pixmap(matrix=fitz.Matrix(scale, scale)).save(job / "proof" / f"{n:04}.png")
            save_json(job / "proof" / "report.json", report)
            print("Proof pages:", chosen, "in", (job / "proof").resolve())
            return
        with tempfile.TemporaryDirectory(dir=job) as scratch:
            temp = Path(scratch) / "draft.pdf"
            doc.save(temp, garbage=4, deflate=True)
            with fitz.open(temp) as output:
                report["pages"] = inspect_output(original, output, pages, job / "qa", expected)
                report["bookmarks"] = len(output.get_toc())
            if sha != input_hash(job, pages):
                raise ValueError("Input files changed during composition. Rebuild.")
            report.update({"input_sha256": sha, "pdf_sha256": digest(temp)})
            save_json(Path(scratch) / "report.json", report)
            os.replace(temp, job / "draft.pdf")
            os.replace(Path(scratch) / "report.json", job / "qa" / "report.json")
    summarize(report)
    print((job / "draft.pdf").resolve())


def summarize(report):
    print("Pages:", len(report["pages"]), "Chinese characters:", sum(p["han"] for p in report["pages"]))
    print("Review sizes/spacing:", len(report["typesetting"]), "figure proportions:", len(report["figures"]))
    for field in ("overlaps", "partial_cuts", "english_to_review"):
        print(field, {p["page"]: len(p[field]) for p in report["pages"] if p[field]})


def verify(job, original=None):
    project = read_project(job)
    if original is not None and digest(original) != project["source_sha256"]:
        raise ValueError("The external original is different or has changed")
    pages = parse(job / "translation.zh", project["pages"])
    report = json.loads((job / "qa" / "report.json").read_text("utf-8"))
    if report["input_sha256"] != input_hash(job, pages):
        raise ValueError("Translation, images or layout changed. Rebuild and inspect again.")
    pdf = job / "draft.pdf"
    if report["pdf_sha256"] != digest(pdf):
        raise ValueError("The draft changed after review. Rebuild.")
    with fitz.open(pdf) as result, fitz.open(job / "source.pdf") as source:
        if result.needs_pass or len(result) != len(source) or len(report["pages"]) != len(source):
            raise ValueError("Output not readable or page count mismatch")
        for a, b in zip(result, source):
            if any(abs(i - j) > .01 for i, j in zip(a.rect, b.rect)):
                raise ValueError(f"Page size mismatch on page {a.number + 1}")
    summarize(report)
    return report["pdf_sha256"]


def publish(job, original, out):
    expected = verify(job, original)
    dest = out or original.with_name(original.stem + "（中文版）.pdf")
    if dest.suffix.lower() != ".pdf" or dest.resolve() == original.resolve():
        raise ValueError("Use a distinct destination ending in .pdf")
    if dest.exists():
        if digest(dest) != expected:
            raise FileExistsError(f"Keep the existing file. Choose a new --out path: {dest}")
        print("Already identical:", dest.resolve())
        return
    with (job / "draft.pdf").open("rb") as src, dest.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    if digest(dest) != expected:
        raise OSError(f"Copy did not verify: {dest}")
    print("Verified:", dest.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("init", "crop", "proof", "build", "check", "publish"):
        p = sub.add_parser(cmd)
        if cmd == "init":
            p.add_argument("source", type=Path)
        p.add_argument("job", type=Path)
        if cmd == "crop":
            p.add_argument("page", type=int)
            p.add_argument("rect", help="x0,y0,x1,y1 or full")
            p.add_argument("name")
            p.add_argument("--width", type=int, default=1900)
            p.add_argument("--draft", action="store_true")
        if cmd == "proof":
            p.add_argument("pages", help="1,3-5")
        if cmd == "publish":
            p.add_argument("original", type=Path)
            p.add_argument("--out", type=Path)
        if cmd == "check":
            p.add_argument("--original", type=Path)
    args = vars(parser.parse_args())
    command = args.pop("command")
    if command == "proof":
        args["selection"] = args.pop("pages")
    handlers = {"init": init, "crop": crop, "proof": build, "build": build,
                "check": verify, "publish": publish}
    handlers[command](**args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        sys.exit(f"Error: {exc}")
