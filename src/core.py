"""Glue: build the review list for a month folder and save the result."""
import json
import os
import re
import sys
from dataclasses import dataclass, field

import profiles
from docmodel import DocModel
from scanner import scan, match, match_map, choose_images
from writer import write_report

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
FOLDER_RE = re.compile(r"^(\d{1,2})-(\d{4})$")
DATE_RE = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-(\d{4})$")      # "Q2-11-30-2026" -> MM-DD-YYYY


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


HISTORY = os.path.join(app_dir(), "history.json")


def load_history():
    try:
        with open(HISTORY, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_history(h):
    try:
        with open(HISTORY, "w", encoding="utf-8") as f:
            json.dump(h, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def folder_date(folder):
    """(month, day, year) from a folder name ending in MM-DD-YYYY, else None."""
    m = DATE_RE.search(os.path.basename(os.path.normpath(folder)))
    if not m:
        return None
    mo, dd, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return (mo, dd, yr) if 1 <= mo <= 12 and 1 <= dd <= 31 else None


def month_of_folder(folder):
    m = FOLDER_RE.match(os.path.basename(os.path.normpath(folder)))
    if not m:
        fd = folder_date(folder)
        return (fd[0], fd[2]) if fd else None
    mo, yr = int(m.group(1)), int(m.group(2))
    return (mo, yr) if 1 <= mo <= 12 else None


def _docs_in(d):
    if not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in os.listdir(d)
            if f.lower().endswith(".docx") and not f.startswith("~$") and "pm" in f.lower()]


def _best(cands):
    if not cands:
        return None
    return sorted(cands, key=lambda p: ("updated" in p.lower(), os.path.getmtime(p)))[-1]


def find_source_doc(month_folder):
    """Suggest last month's finished report (or a report in this folder, or the latest earlier round)."""
    mm = month_of_folder(month_folder)
    parent = os.path.dirname(os.path.normpath(month_folder))
    if mm:
        mo, yr = mm
        pmo, pyr = (12, yr - 1) if mo == 1 else (mo - 1, yr)
        for name in (f"{pmo:02d}-{pyr}", f"{pmo}-{pyr}"):
            b = _best(_docs_in(os.path.join(parent, name)))
            if b:
                return b
    b = _best(_docs_in(month_folder))
    if b:
        return b
    # rounds named by date (Q2-11-30-2026): newest earlier round that has a report
    me = folder_date(month_folder)
    if me and os.path.isdir(parent):
        rounds = []
        for d in os.listdir(parent):
            fd = folder_date(d)
            full = os.path.join(parent, d)
            if fd and os.path.isdir(full) and (fd[2], fd[0], fd[1]) < (me[2], me[0], me[1]):
                rounds.append(((fd[2], fd[0], fd[1]), full))
        for _, full in sorted(rounds, reverse=True):
            b = _best(_docs_in(full))
            if b:
                return b
    return None


def next_subject(old_subject, month_folder):
    mm = month_of_folder(month_folder)
    old = old_subject or ""
    m = re.search(r"\[(\d+)\s*/\s*(\d+)\]", old)
    short = re.match(r"\s*([A-Za-z]{3})\s+\d{4}", old) is not None and \
        re.match(r"\s*[A-Za-z]{4,}\s+\d{4}", old) is None         # "Nov 2026" style
    if mm:
        mname = MONTHS[mm[0] - 1][:3] if short else MONTHS[mm[0] - 1]
        month_txt = f"{mname} {mm[1]}"
    else:
        month_txt = re.sub(r"\s*\[.*", "", old)
    if m:
        n, total = int(m.group(1)), int(m.group(2))
        n = n + 1 if n < total else 1          # a new contract starts again at 1
        return f"{month_txt} [{n}/{total}]"
    return month_txt


def output_path(source, month_folder):
    mm = month_of_folder(month_folder)
    base = os.path.basename(source)
    if mm:
        label = f"{MONTHS[mm[0] - 1]} {mm[1]}"
        m = re.match(r"(.*?\()[A-Za-z]+ \d{4}(\)).*\.docx$", base, re.I)
        if m:
            base = f"{m.group(1)}{label}{m.group(2)}.docx"
        else:
            stem = os.path.splitext(base)[0]
            mw = re.search(r"\b(" + "|".join(MONTHS) + r")\b", stem, re.I)
            if mw:                                   # "PM SE SURVEY November" -> "PM SE SURVEY February"
                stem = stem[:mw.start()] + MONTHS[mm[0] - 1] + stem[mw.end():]
                stem = re.sub(r"\s*\(\d+\)$", "", stem)
                base = stem + ".docx"
            else:
                base = f"{stem} ({label}).docx"
    else:
        base = os.path.splitext(base)[0] + " - Updated.docx"
    out = os.path.join(month_folder, base)
    n = 2
    while os.path.exists(out) or os.path.abspath(out) == os.path.abspath(source):
        out = os.path.join(month_folder, os.path.splitext(base)[0] + f" ({n}).docx")
        n += 1
    return out


@dataclass
class Item:
    section: object
    folder: object = None
    update: bool = False
    status: str = ""
    images: list = field(default_factory=list)     # chosen path per slot
    ranked: list = field(default_factory=list)     # candidates per slot
    new: dict = field(default_factory=dict)         # kind -> value text
    sure: dict = field(default_factory=dict)        # kind -> bool (OCR confident)
    conf: dict = field(default_factory=dict)        # kind -> OCR confidence 0..1 (None = typed by hand)
    crops: dict = field(default_factory=dict)       # slot -> (path, box): cut this area from the picture


def build(month_folder, source, profile=None):
    profile = profile or profiles.DEFAULT
    model = DocModel(source, profile)
    devices = scan(month_folder, profile)
    if profile.get("folder_map"):
        matched, unmatched = match_map(model.sections, devices, profile["folder_map"])
    else:
        matched, unmatched = match(model.sections, devices)
    hist = load_history()
    items = []
    for s in model.sections:
        if not s.images and not s.metrics:
            continue
        it = Item(s, matched.get(s.key))
        if it.folder is None:
            it.status = "ไม่มีข้อมูลใหม่"
        elif it.folder.inactive:
            it.status = "ไม่ใช้งาน / เข้าไม่ได้ (" + ", ".join(it.folder.notes) + ")"
        else:
            it.update = True
            it.status = "พบข้อมูลใหม่"
        if it.folder is not None and s.images:
            it.images, it.ranked, it.crops = choose_images(
                s, [model.files[i.target] for i in s.images], it.folder, hist.get(s.key),
                crop_match=profile.get("crop_match", False))
        elif it.folder is not None:
            it.ranked = []
        items.append(it)
    return model, items, unmatched


def crop_for(item, slot):
    """The area to cut from the chosen picture of this slot, if it is a cut-out."""
    c = item.crops.get(slot)
    if c and slot < len(item.images) and item.images[slot] == c[0]:
        return c[1]
    return None


METRIC_WORDS = ("dashboard", "overview", "status", "summary")


def metric_image(item, profile=None):
    """The screenshot that shows CPU/Memory (first slot, or a dashboard-like file)."""
    if profile and profile.get("metric_caption") and item.images:
        for k in METRIC_WORDS:
            for slot, p in zip(item.section.images, item.images):
                if p and k in (slot.caption or "").lower():
                    return p
    if item.images and item.images[0]:
        return item.images[0]
    if item.folder:
        for p in item.folder.images:
            n = os.path.basename(p).lower()
            if any(k in n for k in ("dashboard", "overview", "status")):
                return p
        return item.folder.images[0] if item.folder.images else None
    return None


def save(source, out_path, items, subject, profile=None, month_folder=None):
    profile = profile or profiles.DEFAULT
    model = DocModel(source, profile)          # fresh copy so a second save starts clean
    by_key = {s.key: s for s in model.sections}
    changes, hist = [], load_history()
    for it in items:
        if not it.update:
            continue
        s = by_key[it.section.key]
        changes.append({"section": s,
                        "images": {i: p for i, p in enumerate(it.images) if p},
                        "crops": {i: crop_for(it, i) for i in range(len(it.images)) if crop_for(it, i)},
                        "metrics": dict(it.new)})
        if it.images:
            hist[s.key] = [os.path.basename(p) if p else None for p in it.images]
    pub = folder_date(month_folder) if (month_folder and profile.get("publish_date")) else None
    log = write_report(model, out_path, changes, subject, publish_date=pub, old_shape=profile.get("old_shape", False))
    save_history(hist)
    logdir = os.path.join(app_dir(), "logs")
    os.makedirs(logdir, exist_ok=True)
    logfile = os.path.join(logdir, os.path.splitext(os.path.basename(out_path))[0] + " - สรุปการแก้ไข.txt")
    with open(logfile, "w", encoding="utf-8") as f:
        f.write(f"ต้นฉบับ: {source}\nไฟล์ใหม่: {out_path}\n\n")
        f.write("\n".join(log))
        skipped = [it for it in items if not it.update]
        if skipped:
            f.write("\n\nอุปกรณ์ที่ไม่ได้อัปเดต:\n")
            f.write("\n".join(f"- {it.section.site} {it.section.name}: {it.status}" for it in skipped))
    return log
