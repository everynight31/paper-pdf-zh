"""Self-contained regression tests with synthetic text, a chart, and code."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import paper
from audit import digest
from layout import parse
from typeset import wrap


def synthetic(path):
    with fitz.open() as d:
        page = d.new_page(width=612, height=792)
        page.insert_text((185, 55), "When fewer examples help", fontsize=16)
        page.insert_text((54, 103), "1 Results", fontsize=12)
        page.insert_text((54, 136), "Accuracy increased from 87.5% to 89.0%.", fontsize=10)
        page.insert_text((84, 212), "A = 0.89", fontsize=12)
        page.insert_text((320, 136), "The identifier usr_id was unchanged.", fontsize=10)
        page.draw_rect((135, 262, 478, 426), color=(0, .3, .5))
        page.draw_rect((196, 315, 256, 426), color=None, fill=(.2, .5, .8))
        page.draw_rect((337, 302, 397, 426), color=None, fill=(.3, .6, .3))
        page.insert_text((156, 290), "SELECT l.id FROM logs l WHERE l.id = 101", fontname="cour", fontsize=9)
        page.insert_text((123, 411), "Accuracy (%)", fontsize=10, rotate=90)
        page.insert_text((196, 442), "Baseline", fontsize=9)
        page.insert_text((337, 442), "Ours", fontsize=9)
        page.insert_text((149, 480), "Figure 1. Accuracy by method.", fontsize=10)
        page.insert_text((96, 530), "Method")
        page.insert_text((321, 530), "Value")
        page.insert_text((321, 565), "89.0%")
        page = d.new_page(width=595, height=842)
        page.insert_text((70, 98), "References")
        page.insert_text((70, 130), "[1] Example. A sample citation. 2025.")
        page = d.new_page(width=400, height=260)
        page.insert_text((70, 65), "[2] Example. Appendix. 2026.")
        page.set_rotation(90)
        d.save(path)


TRANSLATION = """@1
W0 H16 更少的样本何时更有效
L1 h11 1 结果
54,119,292,160 p 准确率从 87.5% 提高到 89.0%。|我们没有声称这一提升具有统计显著性。
320,119,558,160 P 标识符 usr_id 保持不变。
135,262,478,426 picfit chart
150,278,409,296 restore 150,278,409,296
110,327,130,416 +v9 准确率（%）
186,429,268,450 +t9 基线方法
327,429,409,450 +t9 本文方法
54,463,558,486 c9 图 1　各方法的准确率
70,514,485,534 grid a9 256 方法|指标
@2
0 h11 参考文献
@3 keep 参考文献续页
"""


class TestPaper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root / "测试论文.pdf"
        self.job = root / "job"
        self.zh = self.job / "translation.zh"
        synthetic(self.source)
        self.before = digest(self.source)
        cap = redirect_stdout(io.StringIO())
        cap.__enter__()
        self.addCleanup(cap.__exit__, None, None, None)
        paper.init(self.source, self.job)

    def test_workflow(self):
        project = paper.read_project(self.job)
        project["layout"]["columns"] = [[54, 292], [320, 558]]
        project["overrides"]["1"] = {"columns": [[54, 292], [320, 558]]}
        paper.save_json(self.job / "project.json", project)
        paper.crop(self.job, 1, "135,262,478,426", "example", 1372, False)
        # Reuse a language-neutral chart as the local fixture. No image service is used.
        chart = self.job / "raw" / "chart.png"
        shutil.copyfile(self.job / "ref" / "example.png", chart)
        self.zh.write_text(TRANSLATION, encoding="utf-8")
        paper.build(self.job, "1,3")
        self.assertTrue((self.job / "proof" / "0001.png").is_file())
        self.assertFalse((self.job / "draft.pdf").exists())
        paper.build(self.job)
        paper.crop(self.job, 1, "full", "final", 950, True)
        paper.verify(self.job, self.source)
        report = json.loads((self.job / "qa" / "report.json").read_text("utf-8"))
        self.assertEqual(len(report["pages"]), 3)
        self.assertGreater(report["pages"][0]["han"], 40)
        self.assertFalse(report["pages"][0]["overlaps"])
        with fitz.open(self.job / "draft.pdf") as out, fitz.open(self.source) as original:
            self.assertEqual([p.rect for p in out], [p.rect for p in original])
            self.assertGreaterEqual(len(out.get_toc()), 3)
            self.assertEqual(out[2].get_text(), original[2].get_text())
            self.assertEqual(out[2].get_pixmap().digest, original[2].get_pixmap().digest)
            self.assertIn("[1] Example", out[1].get_text())
            text = out[0].get_text()
            for word in ("准确率", "标识符", "usr_id", "89.0%", "A = 0.89", "基线方法", "指标"):
                self.assertIn(word, text)
            for word in ("When fewer", "increased from", "Baseline", "Accuracy"):
                self.assertNotIn(word, text)
            self.assertTrue(any(line["dir"][1] < -.99 and "准确率" in span["text"]
                                for b in out[0].get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]
                                for line in b["lines"] for span in line["spans"]))
            for x, y in ((220, 330), (365, 369)):
                colors = zip(out[0].get_pixmap().pixel(x, y), original[0].get_pixmap().pixel(x, y))
                self.assertLessEqual(max(abs(a - b) for a, b in colors), 1)
            area = fitz.Rect(150, 278, 409, 296)
            code = out[0].get_pixmap(matrix=fitz.Matrix(4, 4), clip=area, colorspace=fitz.csGRAY)
            self.assertGreater(sum(c < 100 for c in code.samples), 50)
        out_path = self.source.with_name("测试论文（中文版）.pdf")
        paper.publish(self.job, self.source, None)
        paper.publish(self.job, self.source, None)
        self.assertEqual(digest(out_path), digest(self.job / "draft.pdf"))
        out_path.write_bytes(b"local revision")
        with self.assertRaises(FileExistsError):
            paper.publish(self.job, self.source, None)
        self.assertEqual(out_path.read_bytes(), b"local revision")
        with self.assertRaises(ValueError):
            paper.publish(self.job, self.source, self.source)
        with self.assertRaises(ValueError):
            paper.verify(self.job, out_path)
        self.assertEqual(digest(self.source), self.before)
        self.zh.write_text(TRANSLATION.replace("基线方法", "基准方法"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Rebuild"):
            paper.verify(self.job)
        self.zh.write_text(TRANSLATION, encoding="utf-8")
        chart.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Rebuild"):
            paper.verify(self.job)

    def test_guardrails(self):
        with self.assertRaises(FileExistsError):
            paper.init(self.source, self.job)
        with self.assertRaisesRegex(ValueError, "Untranslated"):
            paper.build(self.job)
        for content in ("@1\n@1\n", "@4\n", "@1 keep references\nL0 h 摘要"):
            self.zh.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                parse(self.zh, 3)
        with self.assertRaises(ValueError):
            paper.crop(self.job, 1, "0,0,10,10", "../outside", 500, False)
        with self.assertRaises(ValueError):
            paper.crop(self.job, 1, "0,0,700,100", "outside", 500, False)
        (self.job / "source.pdf").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            paper.read_project(self.job)
        self.assertEqual(digest(self.source), self.before)

    def test_spaces_and_paragraphs(self):
        self.zh.write_text("@1\n10 m8 　缩进  test\n", encoding="utf-8")
        self.assertEqual(parse(self.zh, 3)[1]["ops"][0][2], "　缩进  test")
        token = ([("字", "r", 1)], 1)
        lines = wrap([token, token, token, ([], 0), token], 3, 1)
        self.assertEqual([row[2] for row in lines], [1, 0, 1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
