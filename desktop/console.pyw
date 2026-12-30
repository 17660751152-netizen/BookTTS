# -*- coding: utf-8 -*-
"""BookTTS 电脑端控制台（Windows 桌面客户端，tkinter + 托盘图标）。

启动：D:\BookTTS\.venv\Scripts\pythonw.exe D:\BookTTS\desktop\console.pyw
      pythonw.exe console.pyw --minimized   # 启动后直接缩到托盘
"""
import os
import sys
import json
import time
import queue
import ctypes
import threading
import subprocess
import uuid
import urllib.request
import urllib.error
import webbrowser

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

ROOT = r"D:\BookTTS"
BASE = "http://127.0.0.1:8000"
TOKEN_FILE = os.path.join(ROOT, "token.txt")
PACK_DIR = os.path.join(ROOT, "bookpacks")
OUT_DIR = os.path.join(ROOT, "out")
ICON_PATH = os.path.join(ROOT, "desktop", "booktts.ico")
START_VBS = os.path.join(ROOT, "start_server_hidden.vbs")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

VOICE_LABELS = [
    ("vivian", "薇薇安 Vivian · 女声（默认）"),
    ("serena", "塞雷娜 Serena · 女声，温柔知性"),
    ("uncle_fu", "老傅 Uncle_Fu · 男声，醇厚低沉"),
    ("aiden", "艾登 Aiden · 男声，阳光"),
    ("ryan", "瑞安 Ryan · 男声，有活力"),
    ("dylan", "迪伦 Dylan · 男声，京腔"),
    ("eric", "埃里克 Eric · 男声，沙哑沉稳"),
    ("sohee", "秀熙 Sohee · 女声，情感丰富（韩）"),
    ("ono_anna", "小野安娜 Ono_Anna · 女声（日）"),
]
LANG_LABELS = [
    ("chinese", "中文"),
    ("auto", "自动检测"),
    ("english", "English"),
    ("japanese", "日本語"),
    ("korean", "한국어"),
]
STAGE_TEXT = {
    "queued": "排队中",
    "parsing": "解析 EPUB",
    "synth": "合成中",
    "packing": "打包中",
    "done": "已完成",
    "error": "失败",
}


# ---------------------------------------------------------------- 工具函数
def get_token():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def api(method, path, data=None, headers=None, timeout=15, raw=False):
    h = {"Authorization": "Bearer " + get_token()}
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        if raw:
            return r.status, dict(r.headers), body
        return json.loads(body.decode("utf-8"))


def health(timeout=2.5):
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def pair_info(timeout=3):
    try:
        with urllib.request.urlopen(BASE + "/pair.json", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def multipart(fields, files):
    boundary = "----BookTTS" + uuid.uuid4().hex
    buf = []
    for k, v in fields.items():
        buf.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
             % (boundary, k, v)).encode("utf-8"))
    for k, (fn, data, ct) in files.items():
        buf.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
             "Content-Type: %s\r\n\r\n" % (boundary, k, fn, ct)).encode("utf-8"))
        buf.append(data)
        buf.append(b"\r\n")
    buf.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(buf), "multipart/form-data; boundary=" + boundary


def fmt_dur(sec):
    try:
        sec = float(sec or 0)
    except Exception:
        sec = 0
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = int(sec % 60)
    if h:
        return "%d小时%02d分" % (h, m)
    if m:
        return "%d分%02d秒" % (m, s)
    return "%d秒" % s


def fmt_eta(sec):
    if sec is None:
        return "--"
    sec = max(0, int(sec))
    if sec >= 3600:
        return "约 %d 小时 %d 分" % (sec // 3600, sec % 3600 // 60)
    if sec >= 60:
        return "约 %d 分 %d 秒" % (sec // 60, sec % 60)
    return "约 %d 秒" % sec


def fmt_size(n):
    try:
        n = float(n or 0)
    except Exception:
        n = 0
    if n >= 1048576:
        return "%.1f MB" % (n / 1048576)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%.0f B" % n


def make_icon():
    """用 Pillow 画一个图标（无则生成）。返回 PIL.Image。"""
    from PIL import Image, ImageDraw
    if os.path.exists(ICON_PATH):
        try:
            return Image.open(ICON_PATH).convert("RGBA")
        except Exception:
            pass
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, size - 8, size - 8], radius=56, fill=(232, 97, 60, 255))
    # 白色声波 + 书本
    d.rounded_rectangle([52, 78, 132, 178], radius=10, fill=(255, 255, 255, 255))
    d.rectangle([62, 92, 122, 100], fill=(232, 97, 60, 255))
    for i, (x, hh) in enumerate([(158, 36), (182, 68), (206, 92)]):
        d.rounded_rectangle([x, 128 - hh, x + 14, 128 + hh], radius=7, fill=(255, 255, 255, 255))
    try:
        os.makedirs(os.path.dirname(ICON_PATH), exist_ok=True)
        img.save(ICON_PATH, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    except Exception:
        pass
    return img


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self, root, start_minimized=False):
        self.root = root
        self.q = queue.Queue()
        self.stop_evt = threading.Event()
        self.snap = None
        self.voices_loaded = False
        self.last_jobs_sig = None
        self.last_packs_sig = None
        self.active_job = None
        self.pair = None
        self.tray = None
        self.busy_server = False

        root.title("BookTTS 电脑端")
        root.geometry("1040x760")
        root.minsize(900, 620)
        try:
            if os.path.exists(ICON_PATH):
                root.iconbitmap(ICON_PATH)
        except Exception:
            pass

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass
        base_font = ("Microsoft YaHei UI", 10)
        root.option_add("*Font", base_font)
        style.configure("Treeview", rowheight=26)
        style.configure("Head.TLabel", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Big.TButton", padding=(10, 6))
        style.configure("Status.TLabel", font=("Microsoft YaHei UI", 10))

        self._build_header()
        self._build_tabs()
        self._build_log()

        root.protocol("WM_DELETE_WINDOW", self.on_close)

        threading.Thread(target=self._poll_loop, daemon=True).start()
        self.root.after(200, self._drain)

        if start_minimized:
            self._start_tray()
            root.withdraw()
            self.log("控制台已启动并最小化到托盘。")

    # ---------------- 顶部状态栏
    def _build_header(self):
        frm = ttk.Frame(self.root, padding=(14, 10, 14, 4))
        frm.pack(fill="x")
        ttk.Label(frm, text="BookTTS 电脑端", style="Head.TLabel").pack(side="left")

        self.lbl_svc = ttk.Label(frm, text="● 服务：检测中…", foreground="#888")
        self.lbl_svc.pack(side="left", padx=(18, 0))
        self.lbl_model = ttk.Label(frm, text="● 模型：—", foreground="#888")
        self.lbl_model.pack(side="left", padx=(12, 0))
        self.lbl_addr = ttk.Label(frm, text="地址：—")
        self.lbl_addr.pack(side="left", padx=(12, 0))

        bar = ttk.Frame(self.root, padding=(14, 4, 14, 6))
        bar.pack(fill="x")

        ttk.Button(bar, text="复制配对链接", command=self.copy_pair_uri).pack(side="left")
        ttk.Button(bar, text="复制配对信息", command=self.copy_pair_text).pack(side="left", padx=6)
        ttk.Button(bar, text="打开配对页", command=lambda: webbrowser.open(BASE + "/pair")).pack(side="left")

        ttk.Button(bar, text="停止服务", command=self.stop_server).pack(side="right")
        ttk.Button(bar, text="重启服务", command=self.restart_server).pack(side="right", padx=6)
        ttk.Button(bar, text="启动服务", command=self.start_server).pack(side="right")

        # 地址+令牌详情
        info = ttk.Frame(self.root, padding=(14, 0, 14, 6))
        info.pack(fill="x")
        self.lbl_token = ttk.Label(info, text="令牌：—", foreground="#444")
        self.lbl_token.pack(side="left")
        self.lbl_pair = ttk.Label(info, text="", foreground="#888")
        self.lbl_pair.pack(side="left", padx=(18, 0))

    # ---------------- 三个标签页
    def _build_tabs(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.nb = nb

        # ===== 生成有声书 =====
        tab1 = ttk.Frame(nb, padding=12)
        nb.add(tab1, text=" 生成有声书 ")

        row = ttk.Frame(tab1)
        row.pack(fill="x")
        ttk.Label(row, text="电子书文件：").pack(side="left")
        self.var_file = tk.StringVar()
        self.ent_file = ttk.Entry(row, textvariable=self.var_file, width=62)
        self.ent_file.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(row, text="选择电子书…", command=self.pick_epub).pack(side="left")

        row2 = ttk.Frame(tab1)
        row2.pack(fill="x", pady=(10, 0))
        ttk.Label(row2, text="音色：").pack(side="left")
        self.var_voice = tk.StringVar()
        self.cmb_voice = ttk.Combobox(row2, textvariable=self.var_voice, state="readonly", width=34,
                                      values=[x[1] for x in VOICE_LABELS])
        self.cmb_voice.current(0)
        self.cmb_voice.pack(side="left")
        ttk.Label(row2, text="  语言：").pack(side="left")
        self.var_lang = tk.StringVar()
        self.cmb_lang = ttk.Combobox(row2, textvariable=self.var_lang, state="readonly", width=12,
                                     values=[x[1] for x in LANG_LABELS])
        self.cmb_lang.current(0)
        self.cmb_lang.pack(side="left")
        self.btn_build = ttk.Button(row2, text="开始生成", style="Big.TButton", command=self.start_build)
        self.btn_build.pack(side="right")

        prog = ttk.Frame(tab1)
        prog.pack(fill="x", pady=(14, 2))
        self.pb = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.pb.pack(side="left", fill="x", expand=True)
        self.lbl_pct = ttk.Label(prog, text="0%", width=7, anchor="e")
        self.lbl_pct.pack(side="left", padx=(8, 0))
        self.lbl_progress = ttk.Label(tab1, text="空闲：选一本 EPUB / MOBI / AZW3 点「开始生成」即可（MOBI 会自动转 EPUB 并把繁体转简体）。", foreground="#444")
        self.lbl_progress.pack(fill="x", pady=(2, 8))

        cols = ("time", "file", "stage", "pct", "eta")
        heads = (("time", "时间", 130), ("file", "文件", 230), ("stage", "状态", 260),
                 ("pct", "进度", 70), ("eta", "剩余", 110))
        self.job_tree, job_frm = self._make_tree(tab1, cols, heads)
        job_frm.pack(fill="both", expand=True)

        # ===== 书架 =====
        tab2 = ttk.Frame(nb, padding=12)
        nb.add(tab2, text=" 书架 bookpacks ")

        bar2 = ttk.Frame(tab2)
        bar2.pack(fill="x", pady=(0, 8))
        ttk.Label(bar2, text="电脑上已生成的有声书（App 端「电脑端的书」里也能直接拉取）：", foreground="#444").pack(side="left")
        ttk.Button(bar2, text="刷新", command=lambda: self._poke_poll()).pack(side="right")
        ttk.Button(bar2, text="删除所选", command=self.delete_pack).pack(side="right", padx=6)
        ttk.Button(bar2, text="打开文件夹", command=lambda: self.open_pack_dir(path_only=True)).pack(side="right")
        ttk.Button(bar2, text="另存为…", command=self.save_pack_as).pack(side="right", padx=6)

        cols2 = ("title", "author", "dur", "size", "voice", "created", "id")
        heads2 = (("title", "书名", 200), ("author", "作者", 110), ("dur", "时长", 90),
                  ("size", "大小", 80), ("voice", "音色", 80), ("created", "生成时间", 140), ("id", "ID", 80))
        self.pack_tree, pack_frm = self._make_tree(tab2, cols2, heads2)
        pack_frm.pack(fill="both", expand=True)
        self.pack_tree.bind("<Double-1>", lambda e: self.save_pack_as())

        # ===== 试听 =====
        tab3 = ttk.Frame(nb, padding=12)
        nb.add(tab3, text=" 试听朗读 ")
        ttk.Label(tab3, text="输入一段文字，用电脑上选好的音色合成试听（生成后会调用系统播放器打开）：").pack(anchor="w")
        self.txt_preview = tk.Text(tab3, height=8, wrap="word")
        self.txt_preview.pack(fill="x", pady=8)
        self.txt_preview.insert("1.0", "雨声淅淅沥沥地敲在窗玻璃上，像一封没写完的信。")
        bar3 = ttk.Frame(tab3)
        bar3.pack(fill="x")
        self.btn_preview = ttk.Button(bar3, text="朗读试听", style="Big.TButton", command=self.do_preview)
        self.btn_preview.pack(side="left")
        ttk.Label(bar3, text="  （使用「生成有声书」页里当前选中的音色，格式 m4a 96kbps）", foreground="#888").pack(side="left")

    def _make_tree(self, parent, cols, heads):
        frm = ttk.Frame(parent)
        tree = ttk.Treeview(frm, columns=cols, show="headings", selectmode="browse")
        for c, t, w in heads:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return tree, frm

    # ---------------- 底部日志
    def _build_log(self):
        lf = ttk.LabelFrame(self.root, text=" 日志 ", padding=(8, 4))
        lf.pack(fill="x", padx=14, pady=(0, 10))
        self.txt_log = tk.Text(lf, height=5, state="disabled", wrap="word", bg="#fafafa")
        self.txt_log.pack(fill="x")

    def log(self, msg):
        line = time.strftime("%H:%M:%S  ") + str(msg) + "\n"
        def _do():
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", line)
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    # ---------------- 状态轮询（后台线程）
    def _poke_poll(self):
        threading.Thread(target=self._poll_once, daemon=True).start()

    def _poll_once(self):
        snap = {"ts": time.time(), "health": health(), "jobs": [], "packs": [], "voices": None, "pair": None}
        if snap["health"]:
            try:
                snap["pair"] = pair_info()
                if not self.voices_loaded:
                    v = api("GET", "/v1/voices", timeout=5)
                    snap["voices"] = v.get("voices")
                snap["jobs"] = api("GET", "/v1/bookpack/jobs", timeout=5).get("jobs", [])
                snap["packs"] = api("GET", "/v1/bookpack/list", timeout=5).get("packs", [])
            except Exception as e:
                snap["err"] = str(e)
        self.q.put(snap)

    def _poll_loop(self):
        while not self.stop_evt.is_set():
            try:
                self._poll_once()
            except Exception:
                pass
            self.stop_evt.wait(2.0)

    def _drain(self):
        snap = None
        try:
            while True:
                snap = self.q.get_nowait()
        except queue.Empty:
            pass
        if snap is not None:
            self._apply_snap(snap)
        try:
            self.root.after(200, self._drain)
        except Exception:
            pass

    def _apply_snap(self, snap):
        self.snap = snap
        h = snap.get("health")
        # 服务状态
        if h:
            self.lbl_svc.configure(text="● 服务：运行中", foreground="#1a9a4b")
            if h.get("model_ready"):
                self.lbl_model.configure(text="● 模型：就绪", foreground="#1a9a4b")
            elif h.get("model_loading"):
                self.lbl_model.configure(text="● 模型：加载中…", foreground="#d98b00")
            else:
                self.lbl_model.configure(text="● 模型：未就绪" + ("（%s）" % h.get("error") if h.get("error") else ""),
                                         foreground="#c0392b")
        else:
            self.lbl_svc.configure(text="● 服务：未运行", foreground="#c0392b")
            self.lbl_model.configure(text="● 模型：—", foreground="#888")

        # 配对信息
        p = snap.get("pair")
        if p:
            self.pair = p
            addr = "%s:%s" % (p.get("ip"), p.get("port"))
            self.lbl_addr.configure(text="局域网地址：" + addr)
            self.lbl_token.configure(text="令牌：" + p.get("token", ""))
            self.lbl_pair.configure(text="App 配对链接：" + p.get("uri", ""))

        # 音色表（以服务端为准，同时套用中文标签）
        if snap.get("voices"):
            self.voices_loaded = True
            got = snap["voices"]
            labels = [lbl for vid, lbl in VOICE_LABELS if vid in got]
            extra = [v for v in got if v not in [x[0] for x in VOICE_LABELS]]
            labels += extra
            if labels:
                cur = self.var_voice.get()
                self.cmb_voice.configure(values=labels)
                if not cur or cur not in labels:
                    self.cmb_voice.current(0)

        # 任务列表
        jobs = snap.get("jobs") or []
        sig = json.dumps([(j.get("job_id"), j.get("stage"), j.get("percent"), j.get("progress_text"),
                           j.get("done_chapters")) for j in jobs], ensure_ascii=False)
        if sig != self.last_jobs_sig:
            self.last_jobs_sig = sig
            tree = self.job_tree
            sel = tree.selection()
            tree.delete(*tree.get_children())
            for j in jobs:
                ts = time.strftime("%m-%d %H:%M", time.localtime(j.get("created_at", 0)))
                stage = STAGE_TEXT.get(j.get("stage"), j.get("stage") or "")
                text = j.get("progress_text") or ""
                if j.get("stage") in ("synth", "parsing", "packing") and text and text not in stage:
                    stage_show = "%s · %s" % (stage, text)
                elif j.get("stage") == "done":
                    stage_show = "已完成 · %s" % text
                elif j.get("stage") == "error":
                    stage_show = "失败 · %s" % (j.get("error") or text)
                elif j.get("stage") == "queued":
                    stage_show = "排队中"
                else:
                    stage_show = stage
                pct = j.get("percent")
                pct_s = "%.0f%%" % (pct or 0)
                eta = fmt_eta(j.get("eta_seconds")) if j.get("stage") not in ("done", "error") else "--"
                tree.insert("", "end", iid=j.get("job_id"), values=(ts, j.get("filename", ""), stage_show, pct_s, eta))
            for iid in sel:
                if tree.exists(iid):
                    tree.selection_set(iid)

        # 进度条（取最新任务）
        if jobs:
            j = jobs[0]
            self.pb["value"] = float(j.get("percent") or 0)
            self.lbl_pct.configure(text="%.0f%%" % (j.get("percent") or 0))
            st = j.get("stage")
            if st == "done":
                self.lbl_progress.configure(
                    text=j.get("progress_text") or "完成", foreground="#1a9a4b")
            elif st == "error":
                self.lbl_progress.configure(text="失败：" + (j.get("error") or ""), foreground="#c0392b")
            elif st:
                eta = fmt_eta(j.get("eta_seconds")) if j.get("eta_seconds") else "--"
                self.lbl_progress.configure(
                    text="%s ｜ 剩余 %s ｜ %s" % (j.get("filename", ""), eta, j.get("progress_text") or ""),
                    foreground="#333")
        else:
            self.pb["value"] = 0
            self.lbl_pct.configure(text="0%")

        # 书架
        packs = snap.get("packs") or []
        sig2 = json.dumps([(p.get("id"), p.get("size")) for p in packs])
        if sig2 != self.last_packs_sig:
            self.last_packs_sig = sig2
            tree = self.pack_tree
            sel = tree.selection()
            tree.delete(*tree.get_children())
            for p in packs:
                tree.insert("", "end", iid=p.get("id"), values=(
                    p.get("title", ""), p.get("author", ""), fmt_dur(p.get("duration", 0)),
                    fmt_size(p.get("size", 0)), p.get("voice", ""),
                    str(p.get("created_at", "")).replace("T", " "), p.get("id", "")))
            for iid in sel:
                if tree.exists(iid):
                    tree.selection_set(iid)

    # ---------------- 配对信息复制
    def copy_pair_uri(self):
        if not self.pair:
            self._poke_poll(); messagebox.showinfo("BookTTS", "暂时拿不到服务地址，稍后再试。"); return
        self.root.clipboard_clear(); self.root.clipboard_append(self.pair.get("uri", ""))
        self.log("已复制配对链接：" + self.pair.get("uri", ""))

    def copy_pair_text(self):
        if not self.pair:
            self._poke_poll(); messagebox.showinfo("BookTTS", "暂时拿不到服务地址，稍后再试。"); return
        p = self.pair
        txt = "地址：%s\n端口：%s\n令牌：%s\n配对链接：%s" % (p.get("ip"), p.get("port"), p.get("token"), p.get("uri"))
        self.root.clipboard_clear(); self.root.clipboard_append(txt)
        self.log("已复制配对信息（地址/端口/令牌/链接）")

    # ---------------- 服务控制
    def _stop_server_sync(self):
        cmd = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
               "Where-Object { $_.CommandLine -like '*uvicorn*' } | "
               "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       creationflags=CREATE_NO_WINDOW, timeout=30)

    def _start_server_sync(self):
        if os.path.exists(START_VBS):
            subprocess.Popen(["wscript.exe", START_VBS], creationflags=CREATE_NO_WINDOW,
                             cwd=ROOT, close_fds=True)
        else:
            subprocess.Popen([os.path.join(ROOT, ".venv", "Scripts", "python.exe"), "-m", "uvicorn",
                              "main:app", "--host", "0.0.0.0", "--port", "8000"],
                             cwd=os.path.join(ROOT, "server"), creationflags=CREATE_NO_WINDOW,
                             close_fds=True)

    def _server_op(self, fn, what):
        if self.busy_server:
            return
        self.busy_server = True
        def run():
            try:
                self.log("正在%s…" % what)
                fn()
                self.log("%s指令已发出。" % what)
            except Exception as e:
                self.log("%s失败：%s" % (what, e))
            finally:
                self.busy_server = False
                time.sleep(1.0)
                self._poke_poll()
        threading.Thread(target=run, daemon=True).start()

    def start_server(self):
        self._server_op(self._start_server_sync, "启动服务")

    def stop_server(self):
        self._server_op(self._stop_server_sync, "停止服务")

    def restart_server(self):
        def fn():
            self._stop_server_sync()
            time.sleep(1.5)
            self._start_server_sync()
        self._server_op(fn, "重启服务")

    # ---------------- 生成有声书
    def pick_epub(self):
        p = filedialog.askopenfilename(
            title="选择电子书（EPUB / MOBI / AZW3 / TXT，MOBI 会自动转 EPUB 并繁转简）",
            filetypes=[("电子书", "*.epub *.mobi *.azw3 *.azw *.prc *.txt"), ("EPUB", "*.epub"),
                       ("MOBI / AZW3", "*.mobi *.azw3 *.azw *.prc"), ("所有文件", "*.*")])
        if p:
            self.var_file.set(p)
            self.log("已选择：" + p)

    def _voice_id(self):
        lbl = self.var_voice.get()
        for vid, l in VOICE_LABELS:
            if l == lbl:
                return vid
        return lbl or "vivian"

    def _lang_id(self):
        lbl = self.var_lang.get()
        for lid, l in LANG_LABELS:
            if l == lbl:
                return lid
        return lbl or "chinese"

    def start_build(self):
        path = self.var_file.get().strip()
        if not path or not os.path.exists(path):
            messagebox.showwarning("BookTTS", "请先选择一本电子书（EPUB / MOBI / AZW3）。"); return
        h = self.snap.get("health") if self.snap else None
        if not (h and h.get("model_ready")):
            messagebox.showwarning("BookTTS", "服务还没准备好（模型加载中或服务未启动），请稍等几秒再试。"); return
        voice = self._voice_id()
        lang = self._lang_id()
        self.btn_build.configure(state="disabled", text="生成中…")

        def run():
            try:
                self.log("上传并开始生成：%s（音色 %s，语言 %s）" % (os.path.basename(path), voice, lang))
                with open(path, "rb") as f:
                    data = f.read()
                mime = "application/epub+zip" if path.lower().endswith(".epub") else "application/octet-stream"
                body, ctype = multipart(
                    {"voice": voice, "language": lang},
                    {"file": (os.path.basename(path), data, mime)})
                res = api("POST", "/v1/bookpack/build", data=body,
                          headers={"Content-Type": ctype}, timeout=600)
                jid = res.get("job_id")
                self.log("任务已创建：%s（生成在电脑后台进行，可关窗口最小化到托盘）" % jid)
                self._poke_poll()
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "ignore")[:200]
                except Exception:
                    pass
                self.log("生成失败 HTTP %s %s" % (e.code, detail))
                messagebox.showerror("BookTTS", "生成失败：HTTP %s %s" % (e.code, detail))
            except Exception as e:
                self.log("生成失败：%s" % e)
                messagebox.showerror("BookTTS", "生成失败：%s" % e)
            finally:
                self.root.after(0, lambda: self.btn_build.configure(state="normal", text="开始生成"))
        threading.Thread(target=run, daemon=True).start()

    # ---------------- 书架操作
    def _sel_pack(self):
        sel = self.pack_tree.selection()
        if not sel:
            return None
        return sel[0]

    def open_pack_dir(self, path_only=False):
        os.makedirs(PACK_DIR, exist_ok=True)
        try:
            pid = self._sel_pack()
            p = os.path.join(PACK_DIR, pid + ".bookpack") if pid else PACK_DIR
            if pid and os.path.exists(p):
                subprocess.Popen("explorer /select,\"%s\"" % p)
            else:
                os.startfile(PACK_DIR)
        except Exception as e:
            self.log("打开文件夹失败：%s" % e)

    def save_pack_as(self):
        pid = self._sel_pack()
        if not pid:
            messagebox.showinfo("BookTTS", "先在列表里选中一本有声书。"); return
        src = os.path.join(PACK_DIR, pid + ".bookpack")
        if not os.path.exists(src):
            messagebox.showwarning("BookTTS", "文件不存在：%s" % src); return
        vals = self.pack_tree.item(pid, "values")
        title = (vals[0] if vals else pid).replace("/", "_").replace("\\", "_")
        dst = filedialog.asksaveasfilename(title="另存为", initialfile=title + ".bookpack",
                                           defaultextension=".bookpack",
                                           filetypes=[("Bookpack 有声书", "*.bookpack")])
        if not dst:
            return
        try:
            import shutil
            shutil.copy2(src, dst)
            self.log("已另存为：" + dst)
        except Exception as e:
            self.log("另存失败：%s" % e)

    def delete_pack(self):
        pid = self._sel_pack()
        if not pid:
            messagebox.showinfo("BookTTS", "先在列表里选中一本有声书。"); return
        vals = self.pack_tree.item(pid, "values")
        title = vals[0] if vals else pid
        if not messagebox.askyesno("BookTTS", "确定删除《%s》吗？\n（只删电脑上的 bookpack，不影响手机 App 已下载的副本）" % title):
            return
        def run():
            try:
                api("DELETE", "/v1/bookpack/" + pid, timeout=10)
                self.log("已删除：" + title)
                self._poke_poll()
            except Exception as e:
                self.log("删除失败：%s" % e)
        threading.Thread(target=run, daemon=True).start()

    # ---------------- 试听
    def do_preview(self):
        text = self.txt_preview.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("BookTTS", "先输入一段文字。"); return
        h = self.snap.get("health") if self.snap else None
        if not (h and h.get("model_ready")):
            messagebox.showwarning("BookTTS", "服务还没准备好，请稍等。"); return
        voice = self._voice_id()
        self.btn_preview.configure(state="disabled", text="合成中…")

        def run():
            try:
                os.makedirs(OUT_DIR, exist_ok=True)
                body = json.dumps({"input": text, "voice": voice, "language": "chinese",
                                   "format": "m4a", "bitrate": "96k"}).encode("utf-8")
                _, hdrs, data = api("POST", "/v1/audio/speech", data=body,
                                    headers={"Content-Type": "application/json"}, timeout=300, raw=True)
                outp = os.path.join(OUT_DIR, "preview_%s.m4a" % time.strftime("%H%M%S"))
                with open(outp, "wb") as f:
                    f.write(data)
                dur = hdrs.get("X-Audio-Duration") or hdrs.get("x-audio-duration") or "?"
                self.log("试听已生成：%s（约 %s 秒，音色 %s）" % (outp, dur, voice))
                os.startfile(outp)
            except Exception as e:
                self.log("试听失败：%s" % e)
                messagebox.showerror("BookTTS", "试听失败：%s" % e)
            finally:
                self.root.after(0, lambda: self.btn_preview.configure(state="normal", text="朗读试听"))
        threading.Thread(target=run, daemon=True).start()

    # ---------------- 托盘
    def _start_tray(self):
        try:
            import pystray
            from PIL import Image
            img = make_icon()
            def on_open(icon, item):
                self._show_from_tray()
            def on_quit(icon, item):
                self.stop_evt.set()
                try:
                    icon.stop()
                except Exception:
                    pass
                self.root.after(0, self.root.destroy)
            menu = pystray.Menu(
                pystray.MenuItem("打开控制台", on_open, default=True),
                pystray.MenuItem("复制配对链接", lambda i, it: self.root.after(0, self.copy_pair_uri)),
                pystray.MenuItem("退出控制台", on_quit),
            )
            self.tray = pystray.Icon("BookTTS", img, "BookTTS 电脑端", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception as e:
            self.tray = None
            self.log("托盘图标不可用（关闭窗口将直接退出）：%s" % e)

    def _show_from_tray(self):
        try:
            self.root.after(0, lambda: (self.root.deiconify(), self.root.lift(),
                                        self.root.focus_force()))
        except Exception:
            pass

    def on_close(self):
        if self.tray:
            self.root.withdraw()
            self.log("已最小化到托盘，服务继续在后台运行。")
        else:
            self.stop_evt.set()
            self.root.destroy()


def main():
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    minimized = "--minimized" in sys.argv
    root = tk.Tk()
    app = App(root, start_minimized=minimized)
    # 首次生成图标后更新窗口图标
    try:
        make_icon()
        if os.path.exists(ICON_PATH):
            root.iconbitmap(ICON_PATH)
    except Exception:
        pass
    root.mainloop()


if __name__ == "__main__":
    main()
