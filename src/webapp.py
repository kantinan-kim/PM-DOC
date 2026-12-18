"""PM Report Updater - modern UI (pywebview + HTML), Python backend."""
import base64
import io
import os
import subprocess
import sys
import threading
import traceback

import webview
from PIL import Image

import core
import profiles

SURE = 0.5


def _res(*p):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *p)


def _data_url(src, maxw=None, quality=85):
    im = src if isinstance(src, Image.Image) else Image.open(src)
    im = im.convert("RGB")
    if maxw and im.width > maxw:
        im = im.resize((maxw, round(im.height * maxw / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class Api:
    def __init__(self):
        self._win = None
        self._items, self._model, self._unmatched = [], None, []
        self._ocr = None
        self._profile = profiles.DEFAULT
        self._lock = threading.Lock()
        self._state = {"busy": False, "status": "", "done": 0, "total": 0, "error": "", "version": 0}

    # ---------- customer ----------
    def customers(self):
        return [{"id": p["id"], "name": p["name"], "short": p["short"], "root": p["root"],
                 "hint": p["month_hint"]} for p in profiles.PROFILES]

    def set_customer(self, pid):
        if self._state["busy"]:
            return False
        self._profile = profiles.get(pid)
        self._items, self._model, self._unmatched = [], None, []
        self._set(status="", done=0, total=0, error="")
        return True

    def logo(self):
        """logo.png / logo.jpg next to the program replaces the placeholder logo."""
        for n in ("logo.png", "logo.jpg", "logo.jpeg"):
            p = os.path.join(core.app_dir(), n)
            if os.path.isfile(p):
                try:
                    im = Image.open(p).convert("RGBA")
                    im.thumbnail((300, 300))
                    buf = io.BytesIO()
                    im.save(buf, "PNG")
                    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
                except Exception:
                    return None
        return None

    # ---------- setup ----------
    def pick_month(self):
        root = self._profile["root"]
        r = self._win.create_file_dialog(webview.FOLDER_DIALOG, directory=root if os.path.isdir(root) else "")
        if not r:
            return None
        d = os.path.normpath(r[0])
        src = core.find_source_doc(d) or ""
        return {"month": d, "src": src, "subject": self._subject(src, d) if src else "",
                "warn": "" if core.month_of_folder(d) else self._profile["folder_warn"]}

    def pick_src(self, month):
        r = self._win.create_file_dialog(webview.OPEN_DIALOG, directory=os.path.dirname(month or self._profile["root"]),
                                         file_types=("Word (*.docx)",))
        if not r:
            return None
        p = os.path.normpath(r[0] if isinstance(r, (list, tuple)) else r)
        return {"src": p, "subject": self._subject(p, month)}

    def _subject(self, src, month):
        try:
            from docmodel import DocModel
            return core.next_subject(DocModel(src, self._profile).cover_subject(), month)
        except Exception:
            return ""

    # ---------- scan ----------
    def scan(self, month, src):
        if not os.path.isdir(month or ""):
            return "กรุณาเลือกโฟลเดอร์ข้อมูลเดือนใหม่"
        if not os.path.isfile(src or ""):
            return "กรุณาเลือกไฟล์รายงานเดือนก่อน (.docx)"
        if self._state["busy"]:
            return "กำลังสแกนอยู่"
        self._set(busy=True, error="", done=0, total=0, status="กำลังอ่านเอกสารและจับคู่อุปกรณ์...")
        self._items = []
        threading.Thread(target=self._scan_worker, args=(month, src, self._profile), daemon=True).start()
        return ""

    def _set(self, **kw):
        with self._lock:
            self._state.update(kw)
            self._state["version"] += 1

    def _scan_worker(self, month, src, profile):
        try:
            model, items, unmatched = core.build(month, src, profile)
            self._model, self._items, self._unmatched = model, items, unmatched
            self._set(status="กำลังเตรียมตัวอ่านตัวเลข...")
            if self._ocr is None:
                import ocr
                self._ocr = ocr
            todo = [it for it in items if it.update and it.section.metrics]
            self._set(total=len(todo))
            for n, it in enumerate(todo, 1):
                self._set(status=f"กำลังอ่านค่าจากรูป  {it.section.name}", done=n - 1)
                kinds = [m.kind for m in it.section.metrics]
                try:
                    vals, conf = self._ocr.read_metrics(core.metric_image(it, profile), kinds, it.section,
                                                        it.folder, profile.get("readers", ()))
                except Exception:
                    vals, conf = {}, {}
                it.new = {k: vals.get(k, "") for k in kinds}
                it.conf = {k: float(conf.get(k, 0) or 0) if vals.get(k, "") != "" else 0.0 for k in kinds}
                it.sure = {k: it.conf[k] >= SURE for k in kinds}
                self._set()
            self._set(busy=False, done=len(todo), status="อ่านค่าเสร็จแล้ว")
        except Exception as e:
            self._set(busy=False, error=f"{e}\n\n{traceback.format_exc()}", status="เกิดข้อผิดพลาด")

    # ---------- state for UI ----------
    @staticmethod
    def _stt(it):
        if not it.update:
            return "skip"
        if it.section.metrics and it.new and not all(it.sure.get(m.kind) for m in it.section.metrics):
            return "check"
        if it.section.metrics and not it.new:
            return "pending"
        return "ok"

    def _row(self, i, it):
        s = it.section
        mets = []
        for m in s.metrics:
            c = it.conf.get(m.kind)
            mets.append({"kind": m.kind, "old": m.value, "new": it.new.get(m.kind),
                         "sure": bool(it.sure.get(m.kind)), "conf": None if c is None else round(c * 100)})
        return {"i": i, "site": s.site, "name": s.name, "heading": s.heading, "state": self._stt(it),
                "update": it.update, "status": it.status, "metrics": mets,
                "nimg": len(s.images), "nnew": sum(1 for p in it.images if p) if it.update else 0,
                "folder": it.folder.rel if it.folder else "", "notes": it.folder.notes if it.folder else []}

    def poll(self, version=-1):
        with self._lock:
            st = dict(self._state)
        if version == st["version"]:
            return {"same": True}
        st["rows"] = [self._row(i, it) for i, it in enumerate(self._items)]
        st["unmatched"] = [{"site": d.site, "name": d.name, "rel": d.rel} for d in self._unmatched]
        return st

    # ---------- detail ----------
    def _new_img(self, it, slot):
        p = it.images[slot] if slot < len(it.images) else None
        if not p:
            return None
        im = Image.open(p)
        box = core.crop_for(it, slot)
        return im.crop(box) if box else im

    def detail(self, i):
        it = self._items[i]
        s = it.section
        out = self._row(i, it)
        imgs = []
        for idx, slot in enumerate(s.images):
            old = Image.open(io.BytesIO(self._model.files[slot.target]))
            cur = it.images[idx] if idx < len(it.images) else None
            imgs.append({"slot": idx, "caption": slot.caption, "old": _data_url(old, 640),
                         "new": _data_url(self._new_img(it, idx), 640) if cur else None,
                         "file": os.path.basename(cur) if cur else "",
                         "cut": bool(core.crop_for(it, idx)),
                         "choices": [os.path.basename(p) for p in it.folder.images] if it.folder else []})
        out["images"] = imgs
        mi = core.metric_image(it, self._profile) if it.folder and not s.images else None
        out["metric_image"] = _data_url(mi, 640) if mi else None
        return out

    def full_image(self, i, slot, which):
        it = self._items[i]
        if which == "old":
            src = Image.open(io.BytesIO(self._model.files[it.section.images[slot].target]))
        elif which == "metric":
            src = core.metric_image(it, self._profile)
        else:
            src = self._new_img(it, slot)
        return _data_url(src, 2400, 90)

    def set_value(self, i, kind, val):
        it = self._items[i]
        val = str(val).strip().rstrip("%").strip()
        it.new[kind] = val
        it.sure[kind] = val != ""
        it.conf[kind] = None
        self._set()
        return self._row(i, it)

    def set_update(self, i, on):
        it = self._items[i]
        it.update = bool(on) and it.folder is not None
        self._set()
        return self._row(i, it)

    def set_image(self, i, slot, name):
        it = self._items[i]
        p = next((p for p in it.folder.images if os.path.basename(p) == name), None)
        while len(it.images) <= slot:
            it.images.append(None)
        it.images[slot] = p
        if p and self._profile.get("crop_match") and core.crop_for(it, slot) is None:
            # a cut-out slot: find the same area in the newly chosen picture
            from scanner import find_crop, CROP_SURE
            old = Image.open(io.BytesIO(self._model.files[it.section.images[slot].target]))
            box, score = find_crop(old, p)
            if box and score >= CROP_SURE:
                it.crops[slot] = (p, box)
        self._set()
        return None

    # ---------- save ----------
    def check_before_save(self):
        missing = [f"{it.section.site} {it.section.name} ({m.kind})" for it in self._items if it.update
                   for m in it.section.metrics if str(it.new.get(m.kind, "")).strip() == ""]
        bad = [f"{it.section.name} {k} = {v}" for it in self._items if it.update for k, v in it.new.items()
               if str(v).strip() and not _is_pct(v)]
        unsure = sum(1 for it in self._items if self._stt(it) == "check")
        return {"missing": missing, "bad": bad, "unsure": unsure}

    def save(self, month, src, subject):
        try:
            out = core.output_path(src, month)
            r = self._win.create_file_dialog(webview.SAVE_DIALOG, directory=os.path.dirname(out),
                                             save_filename=os.path.basename(out), file_types=("Word (*.docx)",))
            if not r:
                return {"cancel": True}
            out = os.path.normpath(r if isinstance(r, str) else r[0])
            if not out.lower().endswith(".docx"):
                out += ".docx"
            if os.path.abspath(out) == os.path.abspath(src):
                return {"error": "ห้ามบันทึกทับไฟล์ต้นฉบับ กรุณาตั้งชื่อใหม่"}
            log = core.save(src, out, self._items, (subject or "").strip(), self._profile, month)
            return {"path": out, "images": sum(1 for l in log if "รูปที่" in l),
                    "values": sum(1 for l in log if "% ->" in l)}
        except PermissionError:
            return {"error": "ไฟล์นี้เปิดอยู่ใน Word หรือไม่มีสิทธิ์เขียน กรุณาปิดไฟล์แล้วลองใหม่"}
        except Exception as e:
            return {"error": f"{e}"}

    def set_titlebar(self, dark):
        """Make the Windows title bar follow the light / dark theme."""
        try:
            import ctypes
            hwnd = ctypes.windll.user32.FindWindowW(None, "PM Report Updater")
            v = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
        except Exception:
            pass

    def open_folder(self, path):
        subprocess.Popen(["explorer", "/select,", path])


def _is_pct(v):
    try:
        return 0 <= float(str(v).strip().rstrip("%")) <= 100
    except ValueError:
        return False


def main():
    api = Api()
    win = webview.create_window("PM Report Updater", url=_res("ui", "index.html"), js_api=api,
                                width=1440, height=900, min_size=(1100, 680), maximized=True, background_color="#0e1015")
    api._win = win
    # keep the chosen theme and site between runs (stored next to the program)
    store = os.path.join(core.app_dir(), "webdata")
    try:
        webview.start(gui="edgechromium", debug="--debug" in sys.argv, private_mode=False, storage_path=store)
    except TypeError:
        webview.start(gui="edgechromium", debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
