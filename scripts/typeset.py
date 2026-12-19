"""Fit bilingual text in PDF-point rectangles; keep the result searchable."""

import io
import re
from functools import lru_cache
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


FONTS = {
    "serif": ("NotoSerifSC-VF.ttf", "NotoSerifSC-Regular.ttf", "simsun.ttc",
              "wqy-zenhei.ttc", "msyh.ttc", "NotoSansSC-Regular.ttf"),
    "bold": ("NotoSansSC-VF.ttf", "NotoSansSC-Bold.ttf", "msyhbd.ttc",
             "simhei.ttf", "wqy-zenhei.ttc", "NotoSansSC-Regular.ttf"),
    "sans": ("msyh.ttc", "NotoSansSC-Regular.ttf", "NotoSansSC-VF.ttf", "wqy-zenhei.ttc"),
    "mono": ("consola.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf"),
    "latin": ("times.ttf", "LiberationSerif-Regular.ttf", "DejaVuSerif.ttf"),
    "symbols": ("seguisym.ttf", "DejaVuSans.ttf"),
}
KEY = {"serif": "r", "bold": "b", "sans": "s", "mono": "m", "latin": "t", "symbols": "sym"}
WEIGHTS = {"serif": 455, "bold": 650}
CLOSING = '，。？；：！）”’》】、』」〉…％℃～,.:;?)]%'
OPENING = '“‘（【《『「〈[('
SIZES = {"p": 9.55, "P": 9.55, "H": 16, "h": 11, "b": 10, "a": 7.55,
         "c": 8.55, "d": 8.55, "t": 7.55, "s": 7.7, "f": 7.45, "m": 7.5,
         "e": 8.1, "v": 6.2, "n": 9.5, "D": 9, "eleft": 9}
STYLE = re.compile(r"([a-zA-Z]+)([0-9]+(?:\.[0-9]+)?)?(?:#([a-fA-F0-9]{6}))?")


def static_face(path, weight):
    """Return a static TrueType face. Never download or redistribute fonts."""
    from fontTools.ttLib import TTFont as Font
    from fontTools.varLib.instancer import instantiateVariableFont
    with Font(str(path), fontNumber=0, lazy=True) as font:
        if "glyf" not in font:
            raise ValueError(f"{path.name} uses CFF outlines. Select a TrueType .ttf instead.")
        if "fvar" not in font:
            return str(path)
        axes = {a.axisTag: a.defaultValue for a in font["fvar"].axes}
        if "wght" in axes:
            axis = next(a for a in font["fvar"].axes if a.axisTag == "wght")
            axes["wght"] = min(max(weight, axis.minValue), axis.maxValue)
        for table in ("GSUB", "GPOS", "GDEF", "vhea", "vmtx", "VORG", "BASE"):
            if table in font:
                del font[table]
        instantiateVariableFont(font, axes, inplace=True, optimize=False)
        out = io.BytesIO()
        font.save(out)
        out.seek(0)
        return out


@lru_cache(maxsize=1)
def system_fonts():
    roots = [Path("C:/Windows/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts",
             Path("/System/Library/Fonts/Supplemental"), Path("/usr/share/fonts"),
             Path("/usr/local/share/fonts"), Path.home() / ".fonts",
             Path.home() / ".local/share/fonts", Path.home() / "AppData/Local/Microsoft/Windows/Fonts"]
    names = {n.lower() for options in FONTS.values() for n in options}
    paths = {}
    for root in roots:
        if root.is_dir():
            for path in root.rglob("*"):
                if path.name.lower() in names and path.is_file():
                    paths.setdefault(path.name.lower(), path)
    return paths


@lru_cache(maxsize=8)
def instance_bytes(path, weight, signature):
    # signature invalidates the in-process cache when file content or FontTools changes.
    data = static_face(path, weight)
    return data.getvalue()


def job_font(path, weight, job):
    """Cache private variable-font instances by source content and weight."""
    from hashlib import sha256
    import tempfile
    import fontTools
    from fontTools.ttLib import TTFont as Font
    with Font(str(path), fontNumber=0, lazy=True) as probe:
        if "glyf" not in probe:
            raise ValueError(f"{path.name} uses CFF outlines. Select a TrueType .ttf instead.")
        if "fvar" not in probe:
            return path
    key = sha256(f"v1:{fontTools.__version__}:{weight}:".encode())
    key.update(path.read_bytes())
    cache = job / "fonts" / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (key.hexdigest() + ".ttf")
    if not target.is_file():
        contents = instance_bytes(path, weight, key.hexdigest())
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            file = Path(folder) / "face.tmp"
            file.write_bytes(contents)
            file.replace(target)
    return target


@lru_cache(maxsize=24)
def register(path, weight):
    from hashlib import sha256
    tag = "z" + sha256(f"{path}|{weight}".encode()).hexdigest()[:12]
    font = TTFont(tag, str(path), subfontIndex=0)
    pdfmetrics.registerFont(font)
    return tag, font.face.charWidths


class Typesetter:
    def __init__(self, job, fonts):
        unknown = set(fonts) - FONTS.keys()
        if unknown:
            raise ValueError(f"Unknown font keys: {sorted(unknown)}")
        self.faces = {}
        self.widths = {}
        self.sources = {}
        self.warnings = []
        self.missing = set()
        local = job / "fonts"
        installed = system_fonts()
        choices = {}
        for role, options in FONTS.items():
            if fonts.get(role):
                path = (job / fonts[role]).resolve()
                if not path.is_file():
                    raise FileNotFoundError(path)
            else:
                path = next((local / n for n in options if (local / n).is_file()), None)
                if not path:
                    path = next((installed[n.lower()] for n in options if n.lower() in installed), None)
            if path:
                choices[role] = path
        default = next((choices[role] for role in ("serif", "sans", "bold") if role in choices), None)
        if default is None:
            raise ValueError("No Chinese TrueType font. Set fonts.serif in project.json or supply "
                             "fonts/NotoSerifSC-VF.ttf and fonts/NotoSansSC-VF.ttf in the job.")
        for role, tag in KEY.items():
            path = choices.get(role, default)
            self.sources[role] = path.name
            weight = WEIGHTS.get(role, 400)
            self.faces[tag], self.widths[tag] = register(job_font(path, weight, job), weight)
        if not any(ord("中") in widths for widths in self.widths.values()):
            raise ValueError("The selected fonts contain no Chinese glyphs. Check project.json.")
        self.glyph = lru_cache(maxsize=16384)(self._glyph)

    def _glyph(self, ch, weight):
        code = ord(ch)
        face = "t" if code < 128 and weight == "r" else weight
        if code >= 128 and face == "m":
            face = "s"
        if code not in self.widths[face]:
            for other in ("r", "s", "sym", "b", "t", "m"):
                if code in self.widths[other]:
                    face = other
                    break
            else:
                self.missing.add(ch)
        return face, self.widths[face].get(code, 1000) / 1000

    def tokens(self, string, face):
        # Keep punctuation with its neighbour and English words together.
        parts, buf = [], []
        pattern = r"([_^])\{([a-zA-Z0-9θ*+.,=-]{1,9})\}"
        for index, segment in enumerate(string.split("**")):
            offsets = {}
            plain = []
            pos = 0
            for sub in re.finditer(pattern, segment):
                plain.extend(segment[pos:sub.start()])
                for char in sub[2]:
                    offsets[len(plain)] = "sub" if sub[1] == "_" else "sup"
                    plain.append(char)
                pos = sub.end()
            plain.extend(segment[pos:])
            for i, char in enumerate(plain):
                if char == "|":
                    if buf:
                        parts.append(buf)
                        buf = []
                    parts.append([])
                    continue
                if char == "￨":
                    char = "|"
                if i in offsets:
                    ff, w = self.glyph(char, "t")
                    ff, w = (offsets[i], ff), w * .72
                else:
                    ff, w = self.glyph(char, "b" if index % 2 else face)
                if buf:
                    last = buf[-1][0]
                    together = (last in OPENING or char in CLOSING or
                                (char.isascii() and not char.isspace() and last.isascii()
                                 and last not in " /-" and len(buf) < 29))
                    if not together:
                        parts.append(buf)
                        buf = []
                buf.append((char, ff, w))
        if buf:
            parts.append(buf)
        return [(piece, sum(c[2] for c in piece)) for piece in parts]

    def put(self, canvas, rect, style, value, page, key, layout):
        style_match = STYLE.fullmatch(style)
        if not style_match or style_match[1] not in SIZES:
            raise ValueError(f"p.{page} {key}: invalid style {style}")
        mode, size, color = style_match.groups()
        x, y, w, h = rect.x0, rect.y0, rect.width, rect.height
        height = canvas._pagesize[1]
        face = ("b" if mode in {"b", "H", "h", "c", "d", "a", "D"} else
                "s" if mode in {"s", "t", "v"} else "m" if mode == "m" else "r")
        center = mode in {"c", "H", "t", "a", "e", "v"}
        body = mode in {"p", "P", "n", "f", "m"}
        if body and h > 18:
            y += .95
            h -= 1.9
        wanted = float(size) if size else SIZES[mode]
        if not size:
            if mode in {"p", "P", "n"}:
                wanted += layout["body_size"] - 9.55
            elif mode in {"c", "d", "h"}:
                wanted += layout.get("heading_extra", 0)
        if not 0 < wanted < 500:
            raise ValueError(f"p.{page} {key}: invalid font size")
        tokens = self.tokens(value, face)
        if mode == "v":
            canvas.saveState()
            canvas.translate(x + w, height - y - h)
            canvas.rotate(90)
            x, y, w, h = 0, height - w, h, w
        leading = 1.25 if body else 1.17

        def trial(sz):
            lines = wrap(tokens, w / sz, int(mode == "P"))
            if not lines:
                return False
            return (sz * (1 + (len(lines) - 1) * leading) <= h + .22 and
                    max((lw + indent) * sz for _, lw, indent, _ in lines) <= w + .18)

        sz = wanted
        if not trial(wanted):
            lo, hi = min(1.0, wanted), wanted
            if not trial(lo):
                raise ValueError(f"p.{page} {key}: empty text or no room in box")
            for _ in range(12):
                mid = (lo + hi) / 2
                if trial(mid):
                    lo = mid
                else:
                    hi = mid
            sz = lo
        lines = wrap(tokens, w / sz, int(mode == "P"))
        n = len(lines)
        step = min((h - sz) / (n - 1), sz * (1.61 if body else 1.4)) if n > 1 else 0
        total = sz + (n - 1) * step
        if (sz < wanted * .79 or (body and total < h * .73 and h > 30)
                or sz < 5.2 or (mode in {"p", "P", "n"} and sz < 7.5)):
            self.warnings.append(dict(page=page, box=key, style=style, size=round(sz, 2),
                                      lines=n, spare=round(h - total, 1), text=value[:40]))
        canvas.setFillColor(HexColor("#" + (color or "101010")))
        gap = (h - total) * (.5 if center or mode in {"b", "h", "a", "s", "t", "e"} or n == 1 else .14)
        base = height - y - gap - sz * .865
        for row, (seq, lw, indent, stop) in enumerate(lines):
            x0 = x + (w - lw * sz) / 2 if center else x + indent * sz
            expand = w - (lw + indent) * sz
            justify = mode in {"p", "P", "n", "f", "D"} and not stop and expand < .23 * w
            splits = [i for i in range(len(seq) - 1) if not
                      (seq[i][0].isascii() and seq[i + 1][0].isascii()
                       and seq[i][0] != " " and seq[i + 1][0] != " ")] if justify else []
            delta = min(expand / len(splits), .48 * sz) if splits else 0
            self.write_line(canvas, x0, base - row * step, sz, seq, set(splits), delta)
        if mode == "v":
            canvas.restoreState()

    def write_line(self, canvas, x, y, size, seq, splits, delta):
        line = canvas.beginText(x, y)
        last, space, chunk = None, 0, ""
        for i, (ch, face, _) in enumerate(seq):
            spacing = delta if i in splits else 0
            if face != last or space != spacing:
                if chunk:
                    line.textOut(chunk)
                    chunk = ""
                if face != last:
                    if isinstance(face, tuple):
                        line.setFont(self.faces[face[1]], size * .72)
                        line.setRise(size * (-.21 if face[0] == "sub" else .39))
                    else:
                        if isinstance(last, tuple):
                            line.setRise(0)
                        line.setFont(self.faces[face], size)
                    last = face
                if space != spacing:
                    line.setCharSpace(spacing)
                    space = spacing
            chunk += ch
        if chunk:
            line.textOut(chunk)
        line.setRise(0)
        line.setCharSpace(0)
        canvas.drawText(line)


def wrap(tokens, limit, indent):
    first_indent = indent
    lines, line, width = [], [], 0
    for token, tw in tokens:
        if not token or (line and width + tw + indent > limit + .001):
            while line and line[-1][0] == " ":
                width -= line.pop()[2]
            if line:
                lines.append((line, width, indent, not token))
            line, width = [], 0
            indent = 0 if token else first_indent
        if not token or (not line and token[0][0] == " "):
            continue
        width += tw
        line += token
    if line:
        lines.append((line, width, indent, True))
    return lines
