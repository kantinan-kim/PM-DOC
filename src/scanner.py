"""Scan a month folder and match device folders to document sections."""
import io
import os
import re
from dataclasses import dataclass, field

from PIL import Image

IMG_EXT = (".png", ".jpg", ".jpeg", ".bmp")
SITES = ("HQ", "U1", "U2", "TTC")
SKIP_TOP = ("server cloud",)
INACTIVE_WORDS = ("ไม่ใช้งาน", "เข้าไม่ได้")
IP_RE = re.compile(r"(?<!\d)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?!\d)")
NOTE_RE = re.compile(r"\(([^)]*)\)")

# Section heading/name keywords -> folder name keyword (single-device folders)
CATEGORY_RULES = [
    (("firewall", "-fw"), "fortigate"),
    (("centralized log", "-faz"), "fortianalyzer"),
    (("aruba networking",), "wireless controller"),
    (("tp-link", "cpe220"), "tp-link"),
]


def norm(s):
    s = NOTE_RE.sub("", s)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def notes_of(path_parts):
    out = []
    for p in path_parts:
        out += [n.strip() for n in NOTE_RE.findall(p)]
    return out


@dataclass
class DeviceFolder:
    site: str
    path: str
    rel: str
    name: str
    notes: list
    ip: str
    images: list
    texts: list = field(default_factory=list)   # .txt dumps (CLI output)

    @property
    def inactive(self):
        return any(w in n for n in self.notes for w in INACTIVE_WORDS)


def _device(month_dir, root, files, site, first_note_part):
    imgs = sorted(f for f in files if f.lower().endswith(IMG_EXT))
    rel = os.path.relpath(root, month_dir)
    parts = rel.split(os.sep)
    ip = ""
    for f in files:
        m = IP_RE.search(f)
        if m:
            ip = m.group(1)
            break
    texts = [os.path.join(root, f) for f in files if f.lower().endswith(".txt")]
    return DeviceFolder(site, root, rel, NOTE_RE.sub("", parts[-1]).strip(),
                        notes_of(parts[first_note_part:]), ip,
                        [os.path.join(root, f) for f in imgs], texts)


def scan(month_dir, profile=None):
    if profile and profile.get("layout") == "heading2":
        return scan_flat(month_dir)
    devices = []
    for site in os.listdir(month_dir):
        sp = os.path.join(month_dir, site)
        if not os.path.isdir(sp) or site.lower() in SKIP_TOP:
            continue
        site_key = next((s for s in SITES if site.upper().startswith(s)), site)
        for root, dirs, files in os.walk(sp):
            if not any(f.lower().endswith(IMG_EXT) for f in files):
                continue
            devices.append(_device(month_dir, root, files, site_key, 1))
    return devices


def scan_flat(month_dir):
    """Customers without site folders: every folder holding pictures is one device folder."""
    devices = []
    for top in sorted(os.listdir(month_dir)):
        sp = os.path.join(month_dir, top)
        if not os.path.isdir(sp):
            continue
        for root, dirs, files in os.walk(sp):
            dirs.sort()
            if not any(f.lower().endswith(IMG_EXT) for f in files):
                continue
            devices.append(_device(month_dir, root, files, "", 0))
    return devices


def match(sections, devices):
    """Return {section.key: DeviceFolder}, plus list of unmatched devices."""
    result, used = {}, set()
    by_site = {}
    for d in devices:
        by_site.setdefault(d.site, []).append(d)
    for s in sections:
        cands = by_site.get(s.site, [])
        n = norm(s.name)
        best = None
        # 1) exact / prefixed device name
        for d in cands:
            dn = norm(d.name)
            if dn and (dn == n or norm(s.site) + dn == n or (len(dn) >= 6 and n.endswith(dn))):
                best = d
                break
        # 2) category folder (FortiGate, FortiAnalyzer, Wireless, TP-Link)
        if best is None:
            h = s.heading.lower()
            for keys, folder_kw in CATEGORY_RULES:
                if any(k in h for k in keys):
                    for d in cands:
                        if folder_kw in d.rel.lower() and id(d) not in used:
                            best = d
                            break
                    break
        # 3) folder name contained in device name, e.g. "PoE Switch" -> HQ-SW01-POE-Server
        if best is None:
            for d in cands:
                core = norm(re.sub(r"(?i)switch|controller", "", d.name))
                if len(core) >= 3 and core in n and id(d) not in used:
                    best = d
                    break
        if best is not None:
            result[s.key] = best
            used.add(id(best))
    unmatched = [d for d in devices if id(d) not in used]
    return result, unmatched


def match_map(sections, devices, folder_map):
    """Customers with a fixed list: device name in the report -> folder path inside the round folder."""
    result, used = {}, set()
    want = {norm(k): norm(v) for k, v in (folder_map or {}).items()}
    for s in sections:
        path = want.get(norm(s.name))
        d = None
        if path:
            d = next((d for d in devices if norm(d.rel) == path and id(d) not in used), None)
            if d is None:      # folder renamed a little, e.g. "Fortigate 60F": same start
                d = next((d for d in devices if norm(d.rel).startswith(path) and id(d) not in used), None)
        if d is not None:
            result[s.key] = d
            used.add(id(d))
    if len(result) < len(sections):   # anything not in the list: try the usual name rules
        rest_s = [s for s in sections if s.key not in result]
        rest_d = [d for d in devices if id(d) not in used]
        extra, _ = match(rest_s, rest_d)
        for k, d in extra.items():
            result[k] = d
            used.add(id(d))
    unmatched = [d for d in devices if id(d) not in used]
    return result, unmatched


# ---------------- image slot choice ----------------

def _layout_sig(img):
    g = img.convert("L").resize((32, 32))
    return list(g.getdata()) if not hasattr(g, "get_flattened_data") else list(g.get_flattened_data())


def _sig_dist(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def slot_keywords(section, slot_index):
    """File-name keywords usually used for a slot, by device type."""
    h = section.heading.lower()
    if "firewall" in h or section.name.lower().endswith("-fw"):
        return [["dashboard", "status"], ["interface"]][min(slot_index, 1)]
    if "centralized log" in h or "-faz" in h:
        return ["dashboard"]
    if "aruba networking" in h:
        return [["overview"], ["access point"]][min(slot_index, 1)]
    if "tp-link" in h or "cpe220" in h:
        return ["status"]
    return ["dashboard", "overview"]


def find_crop(old_img, path):
    """If the old slot picture is a cut-out of a bigger screenshot, find the same area in `path`.
    Returns (box, score) or (None, 0)."""
    try:
        import cv2
        import numpy as np
        big = Image.open(path).convert("L")
        small = old_img.convert("L")
        if small.width > big.width * 0.7 or small.height > big.height * 0.7:
            return None, 0
        a_small, a_big = small.width / small.height, big.width / big.height
        if abs(a_small - a_big) / a_big < 0.05:      # same shape: a smaller copy of the whole screen, not a cut-out
            return None, 0
        r = cv2.matchTemplate(np.array(big), np.array(small), cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        x, y = loc
        return (x, y, x + small.width, y + small.height), float(mx)
    except Exception:
        return None, 0


CROP_SURE = 0.9


def choose_images(section, old_bytes, folder, previous=None, crop_match=False):
    """For each image slot pick the best folder image: same file name as last month
    first, then the usual file name for this device type, then the most similar layout.
    Returns (paths per slot or None, ranked candidates per slot, crops {slot: (path, box)})."""
    slots = section.images
    previous = previous or []
    if not slots:
        return [], [], {}
    sigs = {}
    for p in folder.images:
        try:
            sigs[p] = _layout_sig(Image.open(p))
        except Exception:
            pass
    chosen, ranked_all, taken, crops = [], [], set(), {}
    for slot, data in zip(slots, old_bytes):
        try:
            old_img = Image.open(io.BytesIO(data))
            old = _layout_sig(old_img)
        except Exception:
            old_img, old = None, None
        cut = {}
        if crop_match and old_img is not None:
            for p in sigs:
                box, score = find_crop(old_img, p)
                if box and score >= CROP_SURE:
                    cut[p] = (box, score)
        scored = []
        for p, sg in sigs.items():
            d = _sig_dist(old, sg) if old else 50.0
            base = os.path.basename(p).lower()
            fn = os.path.splitext(base)[0]
            if slot.index < len(previous) and previous[slot.index] and previous[slot.index].lower() == base:
                d -= 40
            if any(k == fn or fn.startswith(k) for k in slot_keywords(section, slot.index)):
                d -= 15
            if slot.caption and slot.caption.strip().lower() in fn:
                d -= 8
            if p in cut:
                d -= 60 * cut[p][1]
            scored.append((d, p))
        scored.sort()
        ranked = [p for _, p in scored]
        pick = next((p for p in ranked if p not in taken), None)
        if pick:
            taken.add(pick)
            if pick in cut:
                crops[slot.index] = (pick, cut[pick][0])
        chosen.append(pick)
        ranked_all.append(ranked)
    return chosen, ranked_all, crops
