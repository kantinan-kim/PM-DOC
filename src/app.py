"""โปรแกรมอัปเดตรายงาน PM (Thai GUI, minimal design)."""
import io
import os
import queue
import subprocess
import sys
import threading
import traceback
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk

import core

FAMILY = "Leelawadee UI"
DEFAULT_ROOT = r"D:\Claude\UMI"
SURE = 0.5          # OCR confidence below this -> yellow, check by hand

# palette
BG = "#fafafa"
MUTED = "#6b7280"
OK = "#16a34a"
WARN = "#d97706"
WARN_BG = "#fff7db"
SKIP = "#9ca3af"
ACCENT = "#2563eb"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("อัปเดตรายงาน PM")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1440, sw - 40), min(880, sh - 80)
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+10")
        self.minsize(min(1000, w), min(620, h))
        if sw < 1500:
            self.state("zoomed")
        self._theme()

        self.items, self.model, self.unmatched = [], None, []
        self.ocr = None
        self.q = queue.Queue()
        self.thumbs = []
        self.cur = None
        self.filter = tk.StringVar(value="all")
        self._build()
        self.after(100, self._poll)

    # ---------------- theme ----------------
    def _theme(self):
        try:
            import sv_ttk
            sv_ttk.set_theme("light")
        except Exception:
            pass
        for name in tkfont.names(self):
            f = tkfont.nametofont(name, root=self)
            f.configure(family=FAMILY)
        tkfont.nametofont("TkDefaultFont", root=self).configure(size=10)
        self.f_body = (FAMILY, 10)
        self.f_small = (FAMILY, 9)
        self.f_strong = (FAMILY, 10, "bold")
        self.f_title = (FAMILY, 18, "bold")
        self.f_sub = (FAMILY, 13, "bold")
        self.f_big = (FAMILY, 16, "bold")
        st = ttk.Style(self)
        st.configure("Treeview", rowheight=32, font=self.f_body)
        st.configure("Treeview.Heading", font=self.f_small, foreground=MUTED)
        st.configure("Muted.TLabel", foreground=MUTED, font=self.f_small)
        st.configure("Title.TLabel", font=self.f_title)
        st.configure("Sub.TLabel", font=self.f_sub)
        st.configure("Big.TLabel", font=self.f_big)
        st.configure("Card.TFrame", relief="flat")
        self.configure(bg=BG)

    # ---------------- layout ----------------
    def _build(self):
        root = ttk.Frame(self, padding=(24, 18, 24, 14))
        root.pack(fill="both", expand=True)

        # header
        head = ttk.Frame(root)
        head.pack(fill="x")
        ttk.Label(head, text="อัปเดตรายงาน PM", style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="  เปลี่ยนรูปและค่า CPU / Memory / Disk ให้อัตโนมัติ", style="Muted.TLabel").pack(side="left", pady=(8, 0))

        # setup card
        card = ttk.LabelFrame(root, text=" ตั้งค่า ", padding=(14, 8, 14, 12))
        card.pack(fill="x", pady=(14, 10))
        self.v_month, self.v_src, self.v_subject = tk.StringVar(), tk.StringVar(), tk.StringVar()
        rows = [("โฟลเดอร์เดือนใหม่", self.v_month, self.pick_month),
                ("รายงานเดือนก่อน", self.v_src, self.pick_src),
                ("ข้อความหน้าปก", self.v_subject, None)]
        for r, (lbl, var, cmd) in enumerate(rows):
            ttk.Label(card, text=lbl, style="Muted.TLabel").grid(row=r, column=0, sticky="w", padx=(0, 12), pady=4)
            e = ttk.Entry(card, textvariable=var)
            e.grid(row=r, column=1, sticky="we" if cmd else "w", pady=4)
            if not cmd:
                e.configure(width=28)
            if cmd:
                ttk.Button(card, text="เลือก", command=cmd, width=7).grid(row=r, column=2, padx=(8, 0))
        self.btn_scan = ttk.Button(card, text="เริ่มสแกน", style="Accent.TButton", command=self.start_scan, width=14)
        self.btn_scan.grid(row=0, column=3, rowspan=3, padx=(20, 0), ipady=8)
        card.columnconfigure(1, weight=1)

        # status line
        stat = ttk.Frame(root)
        stat.pack(fill="x")
        self.v_status = tk.StringVar(value="เลือกโฟลเดอร์ของเดือนใหม่ แล้วกด \"เริ่มสแกน\"")
        ttk.Label(stat, textvariable=self.v_status, style="Muted.TLabel").pack(side="left")
        self.pb = ttk.Progressbar(stat, mode="determinate", length=260)
        self.pb.pack(side="right")

        # summary + filters
        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(12, 6))
        self.lbl_sum = ttk.Frame(bar)
        self.lbl_sum.pack(side="left")
        seg = ttk.Frame(bar)
        seg.pack(side="right")
        for val, txt in (("all", "ทั้งหมด"), ("check", "ต้องตรวจ"), ("skip", "ไม่อัปเดต")):
            ttk.Radiobutton(seg, text=txt, value=val, variable=self.filter, command=self.fill_tree,
                            style="Toggle.TButton").pack(side="left", padx=2)

        # main split
        pw = ttk.PanedWindow(root, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        cols = ("dot", "name", "cpu", "mem", "disk")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for c, t, w, anchor, stretch in [("dot", "", 34, "center", False), ("name", "อุปกรณ์", 230, "w", True),
                                         ("cpu", "CPU", 110, "center", False), ("mem", "MEMORY", 110, "center", False),
                                         ("disk", "DISK", 100, "center", False)]:
            self.tree.heading(c, text=t, anchor=anchor)
            self.tree.column(c, width=w, minwidth=30, anchor=anchor, stretch=stretch)
        self.tree.tag_configure("check", background=WARN_BG)
        self.tree.tag_configure("skip", foreground=SKIP)
        self.tree.tag_configure("site", font=self.f_strong, foreground=MUTED)
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        pw.add(left, weight=3)

        # detail (scrollable)
        right = ttk.Frame(pw, padding=(18, 0, 0, 0))
        pw.add(right, weight=2)
        self.dcanvas = tk.Canvas(right, highlightthickness=0, bd=0)
        dsb = ttk.Scrollbar(right, orient="vertical", command=self.dcanvas.yview)
        self.detail = ttk.Frame(self.dcanvas)
        self.detail.bind("<Configure>", lambda e: self.dcanvas.configure(scrollregion=self.dcanvas.bbox("all")))
        self._dwin = self.dcanvas.create_window((0, 0), window=self.detail, anchor="nw")
        self.dcanvas.bind("<Configure>", lambda e: self.dcanvas.itemconfigure(self._dwin, width=e.width))
        self.dcanvas.configure(yscrollcommand=dsb.set)
        self.dcanvas.pack(side="left", fill="both", expand=True)
        dsb.pack(side="right", fill="y")
        self.dcanvas.bind_all("<MouseWheel>", self._wheel)
        self._empty_detail()
        self.after(300, lambda: pw.sashpos(0, int(pw.winfo_width() * 0.58)) if pw.winfo_width() > 100 else None)

        # footer
        foot = ttk.Frame(root)
        foot.pack(fill="x", pady=(12, 0))
        ttk.Label(foot, text="แถวสีเหลือง ⚠ = โปรแกรมมั่นใจค่าต่ำกว่า 50% กรุณาตรวจ", style="Muted.TLabel").pack(side="left")
        self.btn_save = ttk.Button(foot, text="บันทึกเป็นไฟล์ใหม่", style="Accent.TButton", command=self.save, state="disabled", width=20)
        self.btn_save.pack(side="right")

    def _wheel(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        while w is not None:
            if w is self.dcanvas:
                self.dcanvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
                return
            w = w.master

    # ---------------- pickers ----------------
    def pick_month(self):
        d = filedialog.askdirectory(title="เลือกโฟลเดอร์ข้อมูลเดือนใหม่", initialdir=DEFAULT_ROOT if os.path.isdir(DEFAULT_ROOT) else None)
        if not d:
            return
        d = os.path.normpath(d)
        self.v_month.set(d)
        src = core.find_source_doc(d)
        if src:
            self.v_src.set(src)
            self._suggest_subject()
        if not core.month_of_folder(d):
            messagebox.showwarning("ชื่อโฟลเดอร์", "ชื่อโฟลเดอร์ควรเป็นแบบ MM-YYYY เช่น 01-2027\nเพื่อให้โปรแกรมตั้งชื่อเดือนบนหน้าปกได้ถูกต้อง")

    def pick_src(self):
        p = filedialog.askopenfilename(title="เลือกรายงานเดือนก่อน", filetypes=[("Word", "*.docx")],
                                       initialdir=os.path.dirname(self.v_month.get() or DEFAULT_ROOT))
        if p:
            self.v_src.set(os.path.normpath(p))
            self._suggest_subject()

    def _suggest_subject(self):
        try:
            from docmodel import DocModel
            subj = DocModel(self.v_src.get()).cover_subject()
            self.v_subject.set(core.next_subject(subj, self.v_month.get()))
        except Exception:
            pass

    # ---------------- scan (background) ----------------
    def start_scan(self):
        month, src = self.v_month.get().strip(), self.v_src.get().strip()
        if not os.path.isdir(month):
            return messagebox.showerror("ไม่พบโฟลเดอร์", "กรุณาเลือกโฟลเดอร์ข้อมูลเดือนใหม่")
        if not os.path.isfile(src):
            return messagebox.showerror("ไม่พบไฟล์", "กรุณาเลือกไฟล์รายงานเดือนก่อน (.docx)")
        if not self.v_subject.get().strip():
            self._suggest_subject()
        self.btn_scan.config(state="disabled")
        self.btn_save.config(state="disabled")
        self.items = []
        self.tree.delete(*self.tree.get_children())
        self._empty_detail()
        threading.Thread(target=self._scan_worker, args=(month, src), daemon=True).start()

    def _scan_worker(self, month, src):
        try:
            self.q.put(("status", "กำลังอ่านเอกสารและจับคู่อุปกรณ์..."))
            model, items, unmatched = core.build(month, src)
            self.q.put(("built", (model, items, unmatched)))
            if self.ocr is None:
                self.q.put(("status", "กำลังเตรียมตัวอ่านตัวเลข (ครั้งแรกอาจใช้เวลาสักครู่)..."))
                import ocr
                self.ocr = ocr
            todo = [it for it in items if it.update and it.section.metrics]
            for n, it in enumerate(todo, 1):
                self.q.put(("status", f"กำลังอ่านค่าจากรูป {n}/{len(todo)}  ·  {it.section.name}"))
                self.q.put(("progress", (n - 1, len(todo))))
                kinds = [m.kind for m in it.section.metrics]
                try:
                    vals, conf = self.ocr.read_metrics(core.metric_image(it), kinds, it.section, it.folder)
                except Exception:
                    vals, conf = {}, {}
                it.new = {k: vals.get(k, "") for k in kinds}
                it.conf = {k: float(conf.get(k, 0) or 0) if vals.get(k, "") != "" else 0.0 for k in kinds}
                it.sure = {k: it.conf[k] >= SURE for k in kinds}
                self.q.put(("row", it))
            self.q.put(("progress", (1, 1)))
            self.q.put(("done", None))
        except Exception as e:
            self.q.put(("error", f"{e}\n\n{traceback.format_exc()}"))

    def _poll(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "status":
                    self.v_status.set(data)
                elif kind == "progress":
                    a, b = data
                    self.pb.config(maximum=max(b, 1), value=a)
                elif kind == "built":
                    self.model, self.items, self.unmatched = data
                    self.fill_tree()
                elif kind == "row":
                    self.refresh_row(data)
                elif kind == "done":
                    self.btn_scan.config(state="normal")
                    self.btn_save.config(state="normal")
                    self.v_status.set("อ่านค่าเสร็จแล้ว  ·  ตรวจรายการสีเหลือง แล้วกด \"บันทึกเป็นไฟล์ใหม่\"")
                    self.update_summary()
                elif kind == "error":
                    self.btn_scan.config(state="normal")
                    self.v_status.set("เกิดข้อผิดพลาด")
                    messagebox.showerror("เกิดข้อผิดพลาด", data)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    # ---------------- state helpers ----------------
    @staticmethod
    def _state(it):
        if not it.update:
            return "skip"
        if it.section.metrics and it.new and not all(it.sure.get(m.kind) for m in it.section.metrics):
            return "check"
        return "ok"

    def update_summary(self):
        for w in self.lbl_sum.winfo_children():
            w.destroy()
        n = {"ok": 0, "check": 0, "skip": 0}
        for it in self.items:
            n[self._state(it)] += 1
        parts = [(OK, f"{n['ok']} พร้อม"), (WARN, f"{n['check']} ต้องตรวจ"), (SKIP, f"{n['skip']} ไม่อัปเดต")]
        if self.unmatched:
            parts.append((SKIP, f"{len(self.unmatched)} โฟลเดอร์ไม่ตรงเอกสาร"))
        for color, txt in parts:
            tk.Label(self.lbl_sum, text="●", fg=color, font=self.f_body).pack(side="left")
            ttk.Label(self.lbl_sum, text=txt + "     ", font=self.f_strong).pack(side="left")

    # ---------------- tree ----------------
    def _row_values(self, it):
        old = {m.kind: m.value for m in it.section.metrics}

        def cell(k):
            if k not in old:
                return ""
            if not it.update:
                return f"{old[k]}%"
            nv = it.new.get(k)
            if nv is None:
                return f"{old[k]} → …"
            mark = "" if it.sure.get(k) else "  ⚠"
            return f"{old[k]} → {nv if nv != '' else '?'}%{mark}"
        dot = {"ok": "●", "check": "●", "skip": "○"}[self._state(it)]
        return (dot, f"{it.section.site}  ·  {it.section.name}", cell("CPU"), cell("Memory"), cell("Disk"))

    def fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        f = self.filter.get()
        for i, it in enumerate(self.items):
            stt = self._state(it)
            if f != "all" and stt != f:
                continue
            self.tree.insert("", "end", iid=str(i), values=self._row_values(it), tags=(stt,))
        if f in ("all", "skip"):
            for j, d in enumerate(self.unmatched):
                self.tree.insert("", "end", iid=f"u{j}", values=("○", f"{d.site}  ·  {d.name}  (โฟลเดอร์ไม่ตรงเอกสาร)", "", "", ""), tags=("skip",))
        self._color_dots()

    def _color_dots(self):
        pass  # Treeview cannot color a single cell; the row background marks rows to check

    def refresh_row(self, it):
        i = str(self.items.index(it))
        if self.tree.exists(i):
            self.tree.item(i, values=self._row_values(it), tags=(self._state(it),))
        if self.cur is it:
            self.show_detail(it)
        if self.btn_save["state"] == "normal":
            self.update_summary()

    def on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        if sel[0].startswith("u"):
            d = self.unmatched[int(sel[0][1:])]
            self.cur = None
            self._clear_detail()
            ttk.Label(self.detail, text=d.name, style="Big.TLabel").pack(anchor="w")
            ttk.Label(self.detail, text=d.rel, style="Muted.TLabel", wraplength=480).pack(anchor="w")
            ttk.Label(self.detail, text="โฟลเดอร์นี้ไม่ตรงกับอุปกรณ์ใดในเอกสาร จึงไม่ได้ใช้\nถ้าเป็นอุปกรณ์ใหม่ ต้องเพิ่มหัวข้อในเอกสารเอง",
                      wraplength=480).pack(anchor="w", pady=12)
            return
        self.cur = self.items[int(sel[0])]
        self.show_detail(self.cur)

    # ---------------- detail panel ----------------
    def _clear_detail(self):
        for w in self.detail.winfo_children():
            w.destroy()
        self.thumbs = []
        self.dcanvas.yview_moveto(0)

    def _empty_detail(self):
        self._clear_detail()
        ttk.Label(self.detail, text="เลือกอุปกรณ์ทางซ้าย", style="Sub.TLabel", foreground=MUTED).pack(anchor="w", pady=(40, 4))
        ttk.Label(self.detail, text="เพื่อดูรูป ตรวจค่า และแก้ไข", style="Muted.TLabel").pack(anchor="w")

    def _thumb(self, src, maxw=250, maxh=160):
        try:
            im = src if isinstance(src, Image.Image) else Image.open(src)
            im = im.copy()
            im.thumbnail((maxw, maxh))
            ph = ImageTk.PhotoImage(im)
            self.thumbs.append(ph)
            return ph
        except Exception:
            return None

    def show_detail(self, it):
        self._clear_detail()
        s = it.section
        d = self.detail
        ttk.Label(d, text=s.name, style="Big.TLabel").pack(anchor="w")
        ttk.Label(d, text=f"{s.site}  ·  {it.folder.rel if it.folder else 'ไม่มีโฟลเดอร์ข้อมูลใหม่'}",
                  style="Muted.TLabel", wraplength=520).pack(anchor="w", pady=(0, 10))

        v_upd = tk.BooleanVar(value=it.update)

        def toggle():
            it.update = v_upd.get() and it.folder is not None
            v_upd.set(it.update)
            self.refresh_row(it)
        sw = ttk.Checkbutton(d, text="อัปเดตอุปกรณ์นี้", variable=v_upd, command=toggle, style="Switch.TCheckbutton")
        sw.pack(anchor="w")
        if it.folder is None:
            sw.state(["disabled"])
        elif it.folder.notes:
            ttk.Label(d, text="หมายเหตุโฟลเดอร์: " + ", ".join(it.folder.notes), foreground=WARN, font=self.f_small).pack(anchor="w", pady=(4, 0))

        if s.metrics:
            ttk.Label(d, text="ค่าในตาราง", style="Sub.TLabel").pack(anchor="w", pady=(18, 6))
            g = ttk.Frame(d)
            g.pack(fill="x")
            for r, m in enumerate(s.metrics):
                ttk.Label(g, text=m.kind, width=8).grid(row=r, column=0, sticky="w", pady=3)
                ttk.Label(g, text=f"เดิม {m.value}%", style="Muted.TLabel", width=9).grid(row=r, column=1, sticky="w")
                var = tk.StringVar(value=it.new.get(m.kind, ""))
                ttk.Entry(g, textvariable=var, width=6, justify="center").grid(row=r, column=2, padx=(4, 2))
                ttk.Label(g, text="%").grid(row=r, column=3, sticky="w")
                info = tk.StringVar()
                lbl = ttk.Label(g, textvariable=info, font=self.f_small)
                lbl.grid(row=r, column=4, sticky="w", padx=(12, 0))

                def show_info(k=m.kind, iv=info, lb=lbl):
                    if not it.update or k not in it.new:
                        iv.set("")
                        return
                    c = getattr(it, "conf", {}).get(k)
                    if it.sure.get(k):
                        iv.set(f"✓ มั่นใจ {round(c * 100)}%" if c is not None else "✓ แก้เองแล้ว")
                        lb.configure(foreground=OK)
                    else:
                        iv.set(f"⚠ ตรวจค่านี้ (มั่นใจ {round((c or 0) * 100)}%)" if it.new.get(k) else "⚠ อ่านไม่ได้ กรุณาใส่ค่า")
                        lb.configure(foreground=WARN)
                show_info()

                def on_change(*_a, k=m.kind, v=var, f=show_info):
                    val = v.get().strip().rstrip("%").strip()
                    it.new[k] = val
                    it.sure[k] = val != ""
                    if hasattr(it, "conf"):
                        it.conf[k] = None
                    i = str(self.items.index(it))
                    if self.tree.exists(i):
                        self.tree.item(i, values=self._row_values(it), tags=(self._state(it),))
                    f()
                    self.update_summary()
                var.trace_add("write", on_change)

        mi = core.metric_image(it) if it.folder else None
        if s.images:
            ttk.Label(d, text="รูปภาพ", style="Sub.TLabel").pack(anchor="w", pady=(18, 2))
            ttk.Label(d, text="คลิกที่รูปเพื่อขยาย", style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        for idx, slot in enumerate(s.images):
            box = ttk.Frame(d)
            box.pack(fill="x", pady=(0, 12))
            cap = f"รูปที่ {idx + 1}" + (f"  ·  {slot.caption}" if slot.caption else "")
            ttk.Label(box, text=cap, font=self.f_strong).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
            old = Image.open(io.BytesIO(self.model.files[slot.target]))
            lo = ttk.Label(box, image=self._thumb(old), cursor="hand2")
            lo.grid(row=1, column=0, padx=(0, 10), sticky="n")
            lo.bind("<Button-1>", lambda _e, im=old: self.zoom(im, "รูปเดิม"))
            ttk.Label(box, text="เดิม", style="Muted.TLabel").grid(row=2, column=0)
            cur = it.images[idx] if idx < len(it.images) else None
            if cur and it.update:
                ln = ttk.Label(box, image=self._thumb(cur), cursor="hand2")
                ln.bind("<Button-1>", lambda _e, p=cur: self.zoom(p, os.path.basename(p)))
            else:
                ln = ttk.Label(box, text="ใช้รูปเดิม", style="Muted.TLabel", width=20, anchor="center")
            ln.grid(row=1, column=1, sticky="n")
            if it.folder and it.update:
                names = [os.path.basename(p) for p in it.folder.images]
                var = tk.StringVar(value=os.path.basename(cur) if cur else "")
                combo = ttk.Combobox(box, values=names, textvariable=var, state="readonly", width=24)
                combo.grid(row=2, column=1, pady=(4, 0))

                def on_pick(_e, i=idx, v=var):
                    p = next(p for p in it.folder.images if os.path.basename(p) == v.get())
                    while len(it.images) <= i:
                        it.images.append(None)
                    it.images[i] = p
                    self.refresh_row(it)
                combo.bind("<<ComboboxSelected>>", on_pick)
            else:
                ttk.Label(box, text="ใหม่", style="Muted.TLabel").grid(row=2, column=1)

        if mi and not s.images and it.update:
            ttk.Label(d, text="รูปที่ใช้อ่านค่า", style="Sub.TLabel").pack(anchor="w", pady=(18, 6))
            l = ttk.Label(d, image=self._thumb(mi), cursor="hand2")
            l.pack(anchor="w")
            l.bind("<Button-1>", lambda _e, p=mi: self.zoom(p, os.path.basename(p)))

    def zoom(self, src, title):
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry("1300x820")
        im = src if isinstance(src, Image.Image) else Image.open(src)
        im = im.copy()
        state = {"scale": min(1.0, 1280 / im.width)}
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")
        cv = tk.Canvas(win, bg="#e5e7eb", highlightthickness=0)
        hs = ttk.Scrollbar(win, orient="horizontal", command=cv.xview)
        vs = ttk.Scrollbar(win, orient="vertical", command=cv.yview)
        cv.configure(xscrollcommand=hs.set, yscrollcommand=vs.set)
        hs.pack(side="bottom", fill="x")
        vs.pack(side="right", fill="y")
        cv.pack(fill="both", expand=True)

        def draw():
            sc = state["scale"]
            r = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))))
            win._ph = ImageTk.PhotoImage(r)
            cv.delete("all")
            cv.create_image(0, 0, image=win._ph, anchor="nw")
            cv.configure(scrollregion=(0, 0, r.width, r.height))

        def setsc(f):
            state["scale"] = max(0.2, min(3.0, state["scale"] * f))
            draw()
        ttk.Button(bar, text="＋  ขยาย", command=lambda: setsc(1.25)).pack(side="left", padx=(0, 4))
        ttk.Button(bar, text="－  ย่อ", command=lambda: setsc(0.8)).pack(side="left")
        ttk.Label(bar, text="   ล้อเมาส์ = เลื่อนขึ้นลง   ·   Shift + ล้อเมาส์ = เลื่อนซ้ายขวา", style="Muted.TLabel").pack(side="left")
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        cv.bind("<Shift-MouseWheel>", lambda e: cv.xview_scroll(-1 if e.delta > 0 else 1, "units"))
        draw()

    # ---------------- save ----------------
    def save(self):
        if not self.items:
            return
        missing = [f"{it.section.site} {it.section.name} ({m.kind})" for it in self.items if it.update
                   for m in it.section.metrics if str(it.new.get(m.kind, "")).strip() == ""]
        if missing:
            if not messagebox.askyesno("ยังมีค่าว่าง", "ค่าต่อไปนี้ยังว่างอยู่ จะคงค่าเดิมไว้:\n\n" +
                                       "\n".join(missing[:15]) + ("\n..." if len(missing) > 15 else "") +
                                       "\n\nบันทึกต่อเลยไหม?"):
                return
        unsure = [it for it in self.items if self._state(it) == "check"]
        if unsure and not missing:
            if not messagebox.askyesno("ยังมีรายการต้องตรวจ", f"ยังมี {len(unsure)} อุปกรณ์ที่โปรแกรมไม่มั่นใจค่า (สีเหลือง)\n\nบันทึกต่อเลยไหม?"):
                return
        bad = [f"{it.section.name} {k}={v}" for it in self.items if it.update for k, v in it.new.items()
               if str(v).strip() and not _is_pct(v)]
        if bad:
            return messagebox.showerror("ค่าไม่ถูกต้อง", "ค่าต้องเป็นตัวเลข 0-100:\n" + "\n".join(bad))
        src, month = self.v_src.get(), self.v_month.get()
        out = core.output_path(src, month)
        out = filedialog.asksaveasfilename(title="บันทึกเป็นไฟล์ใหม่", initialdir=os.path.dirname(out),
                                           initialfile=os.path.basename(out), defaultextension=".docx",
                                           filetypes=[("Word", "*.docx")])
        if not out:
            return
        out = os.path.normpath(out)
        if os.path.abspath(out) == os.path.abspath(src):
            return messagebox.showerror("ไม่อนุญาต", "ห้ามบันทึกทับไฟล์ต้นฉบับ กรุณาตั้งชื่อใหม่")
        try:
            self.v_status.set("กำลังบันทึก...")
            self.update_idletasks()
            log = core.save(src, out, self.items, self.v_subject.get().strip())
        except PermissionError:
            return messagebox.showerror("บันทึกไม่ได้", "ไฟล์นี้เปิดอยู่ใน Word หรือไม่มีสิทธิ์เขียน กรุณาปิดไฟล์แล้วลองใหม่")
        except Exception as e:
            return messagebox.showerror("บันทึกไม่ได้", f"{e}\n\n{traceback.format_exc()}")
        n_img = sum(1 for l in log if "รูปที่" in l)
        n_val = sum(1 for l in log if "% ->" in l)
        self.v_status.set(f"บันทึกแล้ว  ·  {out}")
        if messagebox.askyesno("บันทึกเรียบร้อย", f"บันทึกไฟล์ใหม่แล้ว\n{out}\n\nเปลี่ยนรูป {n_img} รูป  ·  แก้ค่า {n_val} ค่า\n\nเปิดโฟลเดอร์ไหม?"):
            subprocess.Popen(["explorer", "/select,", out])


def _is_pct(v):
    try:
        return 0 <= float(str(v).strip().rstrip("%")) <= 100
    except ValueError:
        return False


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()


if __name__ == "__main__":
    main()
