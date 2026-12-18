"""Read the PM report .docx and list its device sections."""
import re
import zipfile
from dataclasses import dataclass, field

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"w": W, "a": A, "r": R, "wp": WP}

USED_RE = re.compile(r"Used\s*(\d+(?:\.\d+)?)\s*%")
USED2_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*Used", re.I)     # "829.75 GB (63% Used)"


def _text(el):
    return "".join(t.text or "" for t in el.iter(f"{{{W}}}t"))


def _style(p):
    st = p.find(f"{{{W}}}pPr/{{{W}}}pStyle")
    return st.get(f"{{{W}}}val") if st is not None else ""


@dataclass
class Metric:
    kind: str          # CPU / Memory / Disk
    value: str         # current text value, e.g. "22"
    para: object       # lxml <w:p> holding "Used X%"


@dataclass
class ImageSlot:
    index: int         # 0-based slot within the section
    rid: str
    target: str        # e.g. word/media/image12.png
    cx: int
    cy: int
    caption: str       # text in the same paragraph, or the sub-title above it


@dataclass
class Section:
    site: str
    heading: str       # full heading text
    name: str          # device name (after " : ")
    metrics: list = field(default_factory=list)
    images: list = field(default_factory=list)

    @property
    def key(self):
        return f"{self.site}/{self.name}"


class DocModel:
    def __init__(self, path, profile=None):
        self.path = path
        self.layout = (profile or {}).get("layout", "site_heading3")
        with zipfile.ZipFile(path) as z:
            self.files = {n: z.read(n) for n in z.namelist()}
            self.order = z.namelist()
        self.doc = etree.fromstring(self.files["word/document.xml"])
        rels = etree.fromstring(self.files["word/_rels/document.xml.rels"])
        self.rels = {r.get("Id"): r.get("Target") for r in rels.iter(f"{{{PR}}}Relationship")}
        self.sections = self._parse_h2() if self.layout == "heading2" else self._parse()

    def media_path(self, rid):
        t = self.rels[rid]
        return t.lstrip("/") if t.startswith("/") else "word/" + t

    def _slot(self, cur, blip, caption):
        rid = blip.get(f"{{{R}}}embed")
        drawing = blip
        while drawing is not None and etree.QName(drawing).localname not in ("inline", "anchor"):
            drawing = drawing.getparent()
        ext = drawing.find(f"{{{WP}}}extent") if drawing is not None else None
        cx = int(ext.get("cx")) if ext is not None else 0
        cy = int(ext.get("cy")) if ext is not None else 0
        cur.images.append(ImageSlot(len(cur.images), rid, self.media_path(rid), cx, cy, caption))

    def _parse(self):
        body = self.doc.find(f"{{{W}}}body")
        sections, site, cur = [], "", None
        for el in body.iterchildren():
            tag = etree.QName(el).localname
            if tag == "p":
                st = _style(el).lower()
                txt = _text(el).strip()
                if st == "heading1":
                    m = re.match(r"Hardware\s*:\s*(\S+)", txt)
                    site = m.group(1) if m else ""
                    cur = None
                    continue
                if st.startswith("heading") and st != "heading3":
                    cur = None
                    continue
                if st == "heading3" and site:
                    name = txt.split(":", 1)[1].strip() if ":" in txt else txt
                    cur = Section(site, txt, name)
                    sections.append(cur)
                    continue
                if cur is not None:
                    for blip in el.iter(f"{{{A}}}blip"):
                        self._slot(cur, blip, txt)
            elif tag == "tbl" and cur is not None:
                for tr in el.iter(f"{{{W}}}tr"):
                    cells = list(tr.iter(f"{{{W}}}tc"))
                    if not cells:
                        continue
                    label = _text(cells[0]).lower()
                    kind = "CPU" if "cpu" in label else "Memory" if "mem" in label else "Disk" if "disk" in label else None
                    if not kind:
                        continue
                    for p in tr.iter(f"{{{W}}}p"):
                        m = USED_RE.search(_text(p))
                        if m:
                            cur.metrics.append(Metric(kind, m.group(1), p))
                            break
        return sections

    def _parse_h2(self):
        """Heading1 "Hardware" / "Software" -> Heading2 "TYPE : DEVICE" -> Heading3 sub-titles inside."""
        body = self.doc.find(f"{{{W}}}body")
        sections, group, cur, sub = [], "", None, ""
        for el in body.iterchildren():
            tag = etree.QName(el).localname
            if tag == "p":
                st = _style(el).lower()
                txt = _text(el).strip()
                if st == "heading1":
                    group, cur = txt, None
                    continue
                if st == "heading2" and group:
                    name = txt.split(":", 1)[1].strip() if ":" in txt else txt
                    cur, sub = Section(group, txt, name), ""
                    sections.append(cur)
                    continue
                if st.startswith("heading"):
                    sub = txt
                    continue
                if cur is not None:
                    for blip in el.iter(f"{{{A}}}blip"):
                        self._slot(cur, blip, txt or sub)
            elif tag == "tbl" and cur is not None:
                for tr in el.iter(f"{{{W}}}tr"):
                    cells = list(tr.iter(f"{{{W}}}tc"))
                    if not cells:
                        continue
                    label = _text(cells[0]).lower()
                    kind = "CPU" if "cpu" in label else "Memory" if "mem" in label else "Disk" if "disk" in label else None
                    if not kind:
                        continue
                    for p in tr.iter(f"{{{W}}}p"):
                        t = _text(p)
                        m = USED_RE.search(t) or USED2_RE.search(t)
                        if m:
                            cur.metrics.append(Metric(kind, m.group(1), p))
                            break
        return sections

    # ---------- cover ----------
    def cover_subject(self):
        core = self.files.get("docProps/core.xml", b"").decode("utf-8")
        m = re.search(r"<dc:subject>([^<]*)</dc:subject>", core)
        return m.group(1) if m else ""


def set_used_value(p, new_value):
    """Replace the number in 'Used X%' (or 'X% Used') inside paragraph p, keeping run formatting."""
    runs = [t for t in p.iter(f"{{{W}}}t")]
    full = "".join(t.text or "" for t in runs)
    m = USED_RE.search(full) or USED2_RE.search(full)
    if not m:
        return False
    start, end = m.span(1)
    pos, written = 0, False
    for t in runs:
        s = t.text or ""
        a, b = pos, pos + len(s)
        pos = b
        lo, hi = max(a, start), min(b, end)
        if lo >= hi:
            continue
        before, after = s[: lo - a], s[hi - a:]
        if not written:
            t.text = before + str(new_value) + after
            written = True
        else:
            t.text = before + after
        if t.text != t.text.strip():
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return written
