"""Read CPU / Memory / Disk % from a device screenshot with local OCR (RapidOCR, offline)."""
import os
import re

_engine = None

PCT_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*%")
LABELS = {
    "CPU": ["cpu utilization", "average cpu", "cpu usage", "cpu util", "cpu"],
    "Memory": ["memory usage", "memoryusage", "memory utilization", "memory", "mem"],
    "Disk": ["disk usage", "disk utilization", "of storage", "storage", "disk"],
}
SURE = 0.5   # below this confidence the value is shown in yellow for checking


def engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


class Box:
    def __init__(self, quad, text, conf):
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        self.x0, self.x1, self.y0, self.y1 = min(xs), max(xs), min(ys), max(ys)
        self.cx, self.cy = (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2
        self.h = max(1.0, self.y1 - self.y0)
        self.text = text
        self.low = text.lower()
        self.conf = conf
        self.pcts = PCT_RE.findall(text)
        self.kinds = [k for k, pats in LABELS.items() if any(p in self.low for p in pats)]
        stripped = PCT_RE.sub("", text).strip(" :|")
        self.pure = len(self.pcts) == 1 and stripped == ""


def _clean(v):
    try:
        f = float(v)
    except ValueError:
        return None
    if not 0 <= f <= 100:
        return None
    return str(int(round(f))) if f >= 1 or f == 0 else ("%g" % f)


def _axis_boxes(boxes):
    """Pure % boxes that line up vertically with other pure % boxes are chart axis ticks."""
    pure = [b for b in boxes if b.pure]
    axis = set()
    for b in pure:
        col = [o for o in pure if abs(o.x1 - b.x1) < 25 and o is not b and abs(o.cy - b.cy) < 200]
        if len(col) >= 2:
            axis.add(id(b))
    return axis


def extract(boxes, kinds):
    """Return ({kind: value}, {kind: confidence 0..1}) from OCR boxes."""
    vals, sure = {}, {}
    axis = _axis_boxes(boxes)
    used = set()

    # 1) a box that holds both the label and one %: "Mgmt Module 1/1: 8% Utilization", "19% Memory Usage"
    for b in boxes:
        if len(b.pcts) == 1 and id(b) not in axis:
            ks = [k for k in b.kinds if k in kinds]
            if "utilization" in b.low and not ks and "CPU" in kinds:
                ks = ["CPU"]
            if len(ks) == 1 and ks[0] not in vals:
                v = _clean(b.pcts[0])
                if v is not None:
                    vals[ks[0]], sure[ks[0]] = v, b.conf
                    used.add(id(b))

    # 1b) FortiGate widgets: "Current usage 22%" under a "CPU" / "Memory" title -> nearest title above
    for b in boxes:
        if "usage" in b.low and len(b.pcts) == 1 and not b.kinds and id(b) not in used:
            titles = [(abs(t.cx - b.cx), t) for t in boxes
                      if len(t.kinds) == 1 and t.kinds[0] in kinds and not t.pcts and 0 < b.cy - t.cy < 600]
            if titles:
                _, t = min(titles, key=lambda x: x[0])
                k = t.kinds[0]
                v = _clean(b.pcts[0])
                if k not in vals and v is not None:
                    vals[k], sure[k] = v, b.conf
                    used.add(id(b))

    # 2) label box + nearest % box (same row to the right, or just above / below)
    pct_boxes = [b for b in boxes if b.pcts and id(b) not in axis and id(b) not in used]
    for k in kinds:
        if k in vals:
            continue
        best = None
        for rank, pat in enumerate(LABELS[k]):
            for lb in boxes:
                if pat not in lb.low or lb.pcts or (k == "CPU" and "spu" in lb.low):
                    continue
                for pb in pct_boxes:
                    if id(pb) in used:
                        continue
                    dx, dy = pb.cx - lb.cx, pb.cy - lb.cy
                    h = max(lb.h, pb.h)
                    if abs(dy) < h * 0.8 and pb.x0 > lb.x0:                                  # same row, right
                        score = abs(dx) * 0.6 + abs(dy)
                    elif abs(dx) < max((lb.x1 - lb.x0) * 2.5, 250) and abs(dy) < h * 9:     # above / below
                        score = abs(dy) * 1.2 + abs(dx) + 20
                    else:
                        continue
                    score += rank * 30
                    if best is None or score < best[0]:
                        best = (score, pb, lb)
        if best:
            score, pb, lb = best
            v = _clean(pb.pcts[0])
            if v is not None:
                vals[k] = v
                sure[k] = pb.conf if (len(pb.pcts) == 1 and score < 900) else min(pb.conf, 0.4)
                used.add(id(pb))
    return vals, sure


def label_rows(boxes, kinds):
    """Label boxes for kinds that were not found, to re-read their row more closely."""
    out = {}
    for k in kinds:
        for pat in LABELS[k]:
            lb = next((b for b in boxes if pat in b.low and not b.pcts), None)
            if lb:
                out[k] = lb
                break
    return out


def read_cli_dump(folder, kinds):
    """Aruba CX text dumps: 'CPU Util (%) : 7' and 'memory usage ... is 20%' (latest)."""
    vals = {}
    for p in getattr(folder, "texts", []) or []:
        try:
            with open(p, encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            continue
        if "CPU" in kinds and "CPU" not in vals:
            m = re.search(r"CPU Util \(%\)\s*:\s*(\d+)", txt)
            if m:
                vals["CPU"] = m.group(1)
        if "Memory" in kinds and "Memory" not in vals:
            ms = re.findall(r"^(\S+).*memory usage for module \S+ is (\d+)%", txt, re.M)
            if ms:
                vals["Memory"] = sorted(ms)[-1][1]
    return vals


def _run(im, offset=(0, 0), scale=1.0):
    import numpy as np
    res, _ = engine()(np.array(im))
    ox, oy = offset
    return [Box([(x / scale + ox, y / scale + oy) for x, y in quad], text, float(conf))
            for quad, text, conf in (res or [])]


def ocr_boxes(path):
    from PIL import Image
    full = Image.open(path).convert("RGB")
    im, scale = full, 1.0
    if max(full.size) > 2000:
        scale = 2000 / max(full.size)
        im = full.resize((int(full.width * scale), int(full.height * scale)))
    return _run(im, scale=scale), full


def reread_row(img, lb):
    """Crop the label's row (to the right of the label), enlarge it and OCR again."""
    pad = lb.h * 0.35
    box = (int(lb.x1), max(0, int(lb.y0 - pad)), img.width, min(img.height, int(lb.y1 + pad)))
    crop = img.crop(box)
    crop = crop.resize((crop.width * 2, crop.height * 2))
    return _run(crop, offset=(box[0], box[1]), scale=2.0)


# ---------------- device-specific readers (only for customers that list them) ----------------

def _bar_fill(img, cy, x0, x1):
    """Percent filled of a horizontal progress bar on the row around cy, between x0 and x1."""
    x0, x1 = max(0, int(x0)), min(img.width, int(x1))
    if x1 - x0 < 20:
        return None
    best = None
    for y in range(max(0, int(cy) - 6), min(img.height, int(cy) + 7)):
        px = [img.getpixel((x, y)) for x in range(x0, x1)]
        nw = [i for i, p in enumerate(px) if sum(p[:3]) < 3 * 250]
        if not nw:
            continue
        a, b = nw[0], nw[-1] + 1
        fill = sum(1 for i in range(a, b) if max(px[i][:3]) - min(px[i][:3]) > 60)
        k = (fill > 0, b - a, fill)
        if best is None or k > best:
            best = k
    if not best or best[1] < 50:
        return None
    return best[2] / best[1] * 100


def read_instant_on(boxes, img, kinds):
    """Aruba Instant On 1930: 'CPU Utilization (60 Second Average)' / 'Memory Usage' with a bar
    and a very small 'N%' at its end. OCR often reads '%' as '96', so the bar length decides."""
    vals, conf = {}, {}
    labels = {"CPU": "cpu utilization", "Memory": "memory usage"}
    for k, pat in labels.items():
        if k not in kinds:
            continue
        lb = next((b for b in boxes if pat in b.low), None)
        if lb is None:
            continue
        right = [b for b in boxes if abs(b.cy - lb.cy) < lb.h and b.x0 > lb.x1 + 60]
        vb = min(right, key=lambda b: b.x0) if right else None
        bar = _bar_fill(img, lb.cy, lb.x1 + 10, (vb.x0 - 5) if vb else img.width * 0.6)
        cands = []
        if vb:
            digits = re.sub(r"\D", "", vb.text)
            for n in range(1, min(3, len(digits)) + 1):
                v = int(digits[:n])
                if v <= 100:
                    cands.append(v)
        if bar is not None and cands:
            v = min(cands, key=lambda c: abs(c - bar))
            if abs(v - bar) <= 3:
                vals[k], conf[k] = str(v), max(0.6, min(vb.conf, 0.9))
                continue
        if bar is not None:
            vals[k], conf[k] = str(max(1, round(bar))) if bar > 0 else "0", 0.45
        elif cands:
            vals[k], conf[k] = str(cands[0]), 0.3
    return vals, conf


_NUM = r"(\d[\d,]*(?:\.\d+)?)"


def _num(s):
    return float(s.replace(",", ""))


def read_esxi(boxes, kinds, folder=None):
    """VMware ESXi host client Summary: 'CPU usage: 380 MHz' + 'Capacity 4 x 3.6 GHz',
    'Memory usage: 23223.00 MB' + '32597.32 MB'. Disk from the Datastores screen (Capacity / Free)."""
    vals, conf = {}, {}

    def below(label_box, unit_re):
        cap = [b for b in boxes if "capacity" in b.low and abs(b.cy - label_box.cy) < label_box.h * 1.5
               and b.x0 > label_box.x0]
        if not cap:
            return None
        c = min(cap, key=lambda b: b.x0)
        under = [b for b in boxes if re.search(unit_re, b.low) and 0 < b.cy - c.cy < c.h * 3
                 and abs(b.x0 - c.x0) < 80]
        return min(under, key=lambda b: b.cy) if under else None

    if "CPU" in kinds:
        lb = next((b for b in boxes if re.search(r"cpu usage:?\s*" + _NUM + r"\s*mhz", b.low)), None)
        if lb:
            used = _num(re.search(r"cpu usage:?\s*" + _NUM, lb.low).group(1))
            cb = below(lb, r"ghz")
            m = re.search(r"(\d+)\s*x\s*" + _NUM + r"\s*ghz", cb.low) if cb else None
            if m:
                total = int(m.group(1)) * _num(m.group(2)) * 1000
                if total > 0:
                    vals["CPU"], conf["CPU"] = _clean(str(used / total * 100)) or "0", 0.6
    if "Memory" in kinds:
        lb = next((b for b in boxes if re.search(r"memory usage:?\s*" + _NUM + r"\s*mb", b.low)), None)
        if lb:
            used = _num(re.search(r"memory usage:?\s*" + _NUM, lb.low).group(1))
            cb = below(lb, r"mb")
            m = re.search(_NUM + r"\s*mb", cb.low) if cb else None
            if m and _num(m.group(1)) > 0:
                vals["Memory"], conf["Memory"] = _clean(str(used / _num(m.group(1)) * 100)), 0.6
    if "Disk" in kinds and folder is not None:
        for p in folder.images:
            if "storage" not in os.path.basename(p).lower():
                continue
            sb, _ = ocr_boxes(p)
            cap = next((b for b in sb if b.low.strip() == "capacity"), None)
            free = next((b for b in sb if b.low.strip() == "free"), None)
            if not cap or not free:
                continue

            def first_under(h):
                c = [b for b in sb if re.search(_NUM + r"\s*[gt]b", b.low) and 0 < b.cy - h.cy < h.h * 4
                     and b.x0 < h.x1 + 40 and b.x1 > h.x0 - 60]
                if not c:
                    return None
                top = min(b.cy for b in c)
                row = [b for b in c if b.cy - top < h.h]
                return min(row, key=lambda b: abs(b.cx - h.cx))

            cb, fb = first_under(cap), first_under(free)
            if cb and fb:
                def gb(b):
                    m = re.search(_NUM + r"\s*([gt])b", b.low)
                    return _num(m.group(1)) * (1024 if m.group(2) == "t" else 1)
                total, fr = gb(cb), gb(fb)
                if total > 0 and 0 <= fr <= total:
                    vals["Disk"], conf["Disk"] = _clean(str((total - fr) / total * 100)), 0.6
                    break
    return vals, conf


def read_metrics(image_path, kinds, section=None, folder=None, readers=()):
    vals, sure = {}, {}
    if image_path and os.path.exists(image_path):
        boxes, img = ocr_boxes(image_path)
        if "instant_on" in readers and any("cpu utilization (60" in b.low or "system resource usage" in b.low
                                           for b in boxes):
            vals, sure = read_instant_on(boxes, img, kinds)
        if "esxi" in readers and any(re.search(r"cpu usage:?\s*\d[\d,.]*\s*mhz", b.low) for b in boxes):
            vals, sure = read_esxi(boxes, kinds, folder)
        if not vals:
            vals, sure = extract(boxes, kinds)
        missing = [k for k in kinds if k not in vals]
        for k, lb in label_rows(boxes, missing).items():
            row = [b for b in reread_row(img, lb) if b.pcts]
            if row:
                v = _clean(row[0].pcts[0])
                if v is not None:
                    vals[k], sure[k] = v, min(row[0].conf, 0.45)   # found only on a second, closer look
    missing = [k for k in kinds if k not in vals]
    if missing and folder is not None:
        for k, v in read_cli_dump(folder, missing).items():
            vals[k], sure[k] = v, 0.45   # from the CLI text file, not the picture
    return vals, sure
