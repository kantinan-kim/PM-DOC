"""Write the updated report as a new .docx (the source is never changed)."""
import io
import os
import re
import zipfile
from xml.sax.saxutils import escape

from lxml import etree
from PIL import Image

from docmodel import W, set_used_value

MAX_W = 1920
CROP_LIMIT = 0.15   # crop up to 15% to keep the slot's shape, otherwise pad with white
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def fit_image(path, cx, cy, target_name, crop=None, shape=None):
    """Return image bytes shaped to the slot's aspect ratio (cx:cy), in the slot's file format.
    crop: (x0, y0, x1, y1) area to cut out first, for slots that show part of a screenshot."""
    im = Image.open(path)
    im.load()
    if crop:
        im = im.crop(tuple(int(v) for v in crop))
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "transparency" in im.info else "RGB")
    w, h = im.size
    if shape:                 # keep the old picture's own shape (Word may crop it again with srcRect)
        cx, cy = shape
    if cx and cy:
        aspect = cx / cy
        if w / h > aspect:                       # too wide
            new_w = round(h * aspect)
            if (w - new_w) / w <= CROP_LIMIT:
                im = im.crop((0, 0, new_w, h))
            else:
                new_h = round(w / aspect)
                im = _pad(im, w, new_h)
        elif w / h < aspect:                     # too tall
            new_h = round(w / aspect)
            if (h - new_h) / h <= CROP_LIMIT:
                im = im.crop((0, 0, w, new_h))
            else:
                new_w = round(h * aspect)
                im = _pad(im, new_w, h)
    if im.width > MAX_W:
        im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    ext = os.path.splitext(target_name)[1].lower()
    if ext in (".jpg", ".jpeg"):
        im.convert("RGB").save(buf, "JPEG", quality=90)
    else:
        im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _pad(im, w, h):
    bg = Image.new(im.mode, (w, h), (255, 255, 255, 255) if im.mode == "RGBA" else (255, 255, 255))
    bg.paste(im, (0, 0))
    return bg


def set_cover(doc_root, files, new_subject):
    """Update the cover subtitle content control and docProps/core.xml."""
    for sdt in doc_root.iter(f"{{{W}}}sdt"):
        db = sdt.find(f"{{{W}}}sdtPr/{{{W}}}dataBinding")
        if db is not None and "subject" in (db.get(f"{{{W}}}xpath") or ""):
            ts = list(sdt.find(f"{{{W}}}sdtContent").iter(f"{{{W}}}t"))
            if ts:
                ts[0].text = new_subject
                for t in ts[1:]:
                    t.text = ""
    core = files.get("docProps/core.xml")
    if core:
        s = core.decode("utf-8")
        s = re.sub(r"<dc:subject>[^<]*</dc:subject>", f"<dc:subject>{escape(new_subject)}</dc:subject>", s)
        files["docProps/core.xml"] = s.encode("utf-8")


def set_publish_date(doc_root, files, date):
    """Cover date control bound to CoverPageProperties/PublishDate, e.g. "November 30, 2026"."""
    mo, dd, yr = date
    iso = f"{yr:04d}-{mo:02d}-{dd:02d}"
    shown = f"{MONTHS[mo - 1]} {dd}, {yr}"
    n = 0
    for sdt in doc_root.iter(f"{{{W}}}sdt"):
        db = sdt.find(f"{{{W}}}sdtPr/{{{W}}}dataBinding")
        if db is None or "PublishDate" not in (db.get(f"{{{W}}}xpath") or ""):
            continue
        dt = sdt.find(f"{{{W}}}sdtPr/{{{W}}}date")
        if dt is not None:
            dt.set(f"{{{W}}}fullDate", iso + "T00:00:00Z")
            fmt = dt.find(f"{{{W}}}dateFormat")
            f = fmt.get(f"{{{W}}}val") if fmt is not None else "MMMM d, yyyy"
            shown = (f.replace("MMMM", "\0").replace("yyyy", str(yr)).replace("dd", f"{dd:02d}")
                     .replace("d", str(dd)).replace("\0", MONTHS[mo - 1]))
        content = sdt.find(f"{{{W}}}sdtContent")
        ts = list(content.iter(f"{{{W}}}t")) if content is not None else []
        if ts:
            ts[0].text = shown
            for t in ts[1:]:
                t.text = ""
            n += 1
    for name, data in list(files.items()):
        if name.startswith("customXml/item") and name.endswith(".xml") and b"CoverPageProperties" in data:
            s = data.decode("utf-8")
            s = re.sub(r"<PublishDate>[^<]*</PublishDate>", f"<PublishDate>{iso}T00:00:00</PublishDate>", s)
            files[name] = s.encode("utf-8")
    return shown if n else None


def write_report(model, out_path, changes, new_subject, publish_date=None, old_shape=False):
    """changes: list of dicts {section, images: {slot_index: path}, crops: {slot_index: box}, metrics: {kind: value}}"""
    if os.path.abspath(out_path) == os.path.abspath(model.path):
        raise ValueError("ห้ามบันทึกทับไฟล์ต้นฉบับ")
    files = dict(model.files)
    log = []
    for ch in changes:
        s = ch["section"]
        crops = ch.get("crops") or {}
        for idx, path in ch.get("images", {}).items():
            if not path:
                continue
            slot = s.images[idx]
            shape = None
            if old_shape:
                try:
                    shape = Image.open(io.BytesIO(model.files[slot.target])).size
                except Exception:
                    shape = None
            files[slot.target] = fit_image(path, slot.cx, slot.cy, slot.target, crops.get(idx), shape)
            log.append(f"{s.site} {s.name}: รูปที่ {idx + 1} <- {os.path.basename(path)}"
                       + (" (ตัดเฉพาะส่วน)" if crops.get(idx) else ""))
        for m in s.metrics:
            v = ch.get("metrics", {}).get(m.kind)
            if v is None or str(v).strip() == "":
                continue
            v = str(v).strip().rstrip("%").strip()
            if v != m.value:
                set_used_value(m.para, v)
                log.append(f"{s.site} {s.name}: {m.kind} {m.value}% -> {v}%")
    if new_subject:
        set_cover(model.doc, files, new_subject)
        log.append(f"หน้าปก: {new_subject}")
    if publish_date:
        shown = set_publish_date(model.doc, files, publish_date)
        if shown:
            log.append(f"วันที่หน้าปก: {shown}")
    files["word/document.xml"] = etree.tostring(model.doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    tmp = out_path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name in model.order:
            z.writestr(name, files[name])
    os.replace(tmp, out_path)
    return log
