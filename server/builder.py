# -*- coding: utf-8 -*-
"""BookTTS bookpack 构建器：EPUB → 章节 m4a(AAC 64k mono) + 时间轴 JSON + manifest → .bookpack(zip)。"""
import os, re, io, json, time, uuid, zipfile, posixpath, threading, subprocess, shutil, html as _html
from datetime import datetime

ROOT = r"D:\BookTTS"
PACK_DIR = os.path.join(ROOT, "bookpacks")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
WORK_DIR = os.path.join(ROOT, "work")
for d in (PACK_DIR, UPLOAD_DIR, WORK_DIR):
    os.makedirs(d, exist_ok=True)

AUDIO_BITRATE = "64k"     # AAC 单声道 64kbps ≈ 29MB/小时
PAUSE_BETWEEN_CHAPTERS = 0.0

_tag_re = re.compile(r'<[^>]+>')
_p_re = re.compile(r'<(p|div|blockquote|li)\b[^>]*>(.*?)</\1>', re.S | re.I)
_h_re = re.compile(r'<(h[1-4])\b[^>]*>(.*?)</\1>', re.S | re.I)

# ---------------- 繁体 → 简体（OpenCC，可选） ----------------
_cc = None
_cc_failed = False


def to_simplified(s: str) -> str:
    global _cc, _cc_failed
    if not s or _cc_failed:
        return s
    try:
        if _cc is None:
            from opencc import OpenCC
            _cc = OpenCC("t2s")
        return _cc.convert(s)
    except Exception:
        _cc_failed = True
        return s


# ---------------- MOBI / AZW3 / TXT → EPUB（Calibre ebook-convert） ----------------
_MODIFIABLE_EXTS = (".mobi", ".azw3", ".azw", ".prc", ".txt")


def _ebook_convert_bin():
    import shutil
    cands = [shutil.which("ebook-convert"),
             os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Calibre2", "ebook-convert.exe"),
             os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Calibre2", "ebook-convert.exe")]
    for p in cands:
        if p and os.path.exists(p):
            return p
    return None


def is_epub_file(path: str) -> bool:
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                return "META-INF/container.xml" in z.namelist()
    except Exception:
        pass
    return False


def _read_text_any(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "big5", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def _split_html_chapters(txt: str):
    """把单个 HTML 按 <h1>/<h2> 切成章节 [(title, html_body), ...]。"""
    m = re.search(r'<title[^>]*>(.*?)</title>', txt, re.S | re.I)
    title = _clean(m.group(1)) if m else ""
    mb = re.search(r'<body[^>]*>(.*)</body>', txt, re.S | re.I)
    body = mb.group(1) if mb else txt
    parts = re.split(r'(?=<h[12]\b)', body, flags=re.I)
    chapters = []
    for p in parts:
        hm = re.match(r'\s*<h[12]\b[^>]*>(.*?)</h[12]>', p, re.S | re.I)
        ct = _clean(hm.group(1)) if hm else ""
        if not _clean(p):
            continue
        if not chapters:
            chapters.append([ct or title or "正文", p])
        elif hm:
            chapters.append([ct, p])
        else:
            chapters[-1][1] += "\n" + p
    if not chapters:
        chapters = [[title or "正文", body]]
    if not title:
        title = chapters[0][0] or "book"
    return title, chapters


def _html_to_epub(html_path: str, out_epub: str) -> str:
    """把 kindleunpack 抽出的 HTML 包成最小可用 EPUB（单章/按 h1h2 分章）。"""
    txt = _read_text_any(html_path)
    title, chapters = _split_html_chapters(txt)
    tmp = out_epub + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        items, spine = [], []
        for i, (ct, body) in enumerate(chapters, 1):
            hid = "ch%04d.html" % i
            doc = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
                   '<head><meta charset="utf-8"/><title>%s</title></head><body>%s</body></html>'
                   % (_html.escape(ct or title), body))
            z.writestr("OEBPS/" + hid, doc)
            items.append('<item id="c%d" href="%s" media-type="application/xhtml+xml"/>' % (i, hid))
            spine.append('<itemref idref="c%d"/>' % i)
        opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" '
               'unique-identifier="id" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:title>%s</dc:title></metadata><manifest>%s</manifest><spine>%s</spine></package>'
               % (_html.escape(title), "".join(items), "".join(spine)))
        z.writestr("OEBPS/content.opf", opf)
    os.replace(tmp, out_epub)
    return out_epub


def ensure_epub(src_path: str, work_dir: str) -> str:
    """把 MOBI/AZW3 转为 EPUB：纯 Python（mobi/kindleunpack）优先，失败再试 Calibre；已是 EPUB 原样返回。"""
    if is_epub_file(src_path):
        return src_path
    os.makedirs(work_dir, exist_ok=True)
    out = os.path.join(work_dir, "converted.epub")
    if os.path.exists(out):
        os.remove(out)
    err = None
    # 1) 纯 Python 路线：mobi.extract → 直接得到 epub（KF8/mobi8）或 html（mobi7）
    try:
        import mobi as _mobi_lib
        tempdir, fp = _mobi_lib.extract(src_path)
        try:
            if fp.lower().endswith(".epub") and os.path.exists(fp):
                shutil.copyfile(fp, out)
            elif os.path.exists(fp):
                _html_to_epub(fp, out)
        finally:
            shutil.rmtree(tempdir, ignore_errors=True)
        if os.path.exists(out) and os.path.getsize(out) > 100:
            return out
    except Exception as e:  # noqa
        err = e
    # 2) 备用：Calibre ebook-convert（若电脑装了 Calibre）
    exe = _ebook_convert_bin()
    if exe:
        if os.path.exists(out):
            os.remove(out)
        r = subprocess.run([exe, src_path, out],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           creationflags=0x08000000, timeout=900)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 100:
            return out
        tail = (r.stdout or b"").decode("utf-8", "ignore")[-300:]
        err = err or RuntimeError(tail)
    raise ValueError("MOBI/AZW3 转换失败：%s" % (err or "未知错误"))


def _clean(s: str) -> str:
    s = re.sub(r'<br\s*/?>', '\n', s, flags=re.I)
    s = _tag_re.sub('', s)
    s = _html.unescape(s)
    s = s.replace('\u00a0', ' ').replace('\u3000', ' ')
    s = re.sub(r'[ \t\r\f\v]+', ' ', s)
    s = re.sub(r'\n\s*\n+', '\n', s)
    return s.strip()


def _extract_html(raw: bytes):
    """返回 (title, [paragraph...])，正则实现，容忍不规范 XHTML。"""
    txt = None
    for enc in ("utf-8", "utf-8-sig", "gb18030", "big5", "latin-1"):
        try:
            txt = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if txt is None:
        txt = raw.decode("utf-8", "ignore")
    # 去 script/style
    body = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', txt, flags=re.S | re.I)
    title = ""
    m = _h_re.search(body)
    if m:
        title = _clean(m.group(2))[:80]
    paras = []
    for m in _p_re.finditer(body):
        t = _clean(m.group(2))
        if t and not re.fullmatch(r'[\s\-_*·.。…\d]+', t):
            paras.append(t)
    if not paras:
        # 退化：按行提取
        body_only = re.sub(r'<[^>]+>', '\n', body)
        for line in _html.unescape(body_only).splitlines():
            line = line.strip()
            if len(line) >= 2 and not re.fullmatch(r'[\s\-_*·.。…\d]+', line):
                paras.append(line)
    return title, paras


def parse_epub(path: str):
    """解析 EPUB，返回 (meta{title,author}, cover_bytes|None, chapters[{title, paragraphs}])"""
    z = zipfile.ZipFile(path)
    names = z.namelist()
    container = z.read('META-INF/container.xml').decode('utf-8', 'ignore')
    m = re.search(r'full-path="([^"]+)"', container)
    if not m:
        raise ValueError('EPUB 缺少 container.xml rootfile')
    opf_path = m.group(1)
    opf_dir = posixpath.dirname(opf_path)
    opf = z.read(opf_path).decode('utf-8', 'ignore')

    def find_text(tag):
        mm = re.search(rf'<(?:dc:)?{tag}[^>]*>(.*?)</(?:dc:)?{tag}>', opf, re.S | re.I)
        return _clean(mm.group(1)) if mm else ""

    meta = {"title": to_simplified(find_text("title")) or os.path.splitext(os.path.basename(path))[0],
            "author": to_simplified(find_text("creator"))}

    manifest = {}
    cover_href = None
    for mm in re.finditer(r'<item\b([^>]*?)/?>', opf, re.S | re.I):
        attrs = dict(re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', mm.group(1)))
        if 'id' in attrs and 'href' in attrs:
            manifest[attrs['id']] = attrs
            if 'cover-image' in (attrs.get('properties') or ''):
                cover_href = attrs['href']
    if not cover_href:
        mm = re.search(r'<meta[^>]*name="cover"[^>]*content="([^"]+)"', opf)
        if mm and mm.group(1) in manifest:
            cover_href = manifest[mm.group(1)]['href']

    cover_bytes = None
    if cover_href:
        try:
            cover_bytes = z.read(posixpath.normpath(posixpath.join(opf_dir, cover_href)))
        except KeyError:
            cover_bytes = None

    spine_ids = re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf)
    chapters = []
    for idref in spine_ids:
        it = manifest.get(idref)
        if not it:
            continue
        href = it.get('href', '').split('#')[0]
        if not href.lower().endswith(('.xhtml', '.html', '.htm')):
            continue
        p = posixpath.normpath(posixpath.join(opf_dir, href))
        try:
            raw = z.read(p)
        except KeyError:
            continue
        title, paras = _extract_html(raw)
        title = to_simplified(title)
        paras = [to_simplified(p) for p in paras]
        if not paras:
            continue
        if not title:
            title = paras[0][:30] if len(paras[0]) <= 40 else f"第{len(chapters)+1}节"
        chapters.append({"title": title, "paragraphs": paras})
    z.close()
    chapters = _normalize_chapters(chapters)
    return meta, cover_bytes, chapters


# 章节标题行正则：“第一章 xxx”“第三部 谁识庐山真面目”“序”“前言”“后记”等
_CH_HEAD_RE = re.compile(
    r'^(第\s*[0-9一二三四五六七八九十百千万零〇两]{1,8}\s*[部卷篇章回节集]'
    r'(?:[\s:：、.．\-—]+|$)|序[言幕]?$|自序$|前言$|后记$|后序$|尾声$|引言$|楔子$|附录[一二三四五六七八九十0-9]*$)')


def _split_by_headings(ch):
    """单章里如果含“第X章/第X部”等标题段，则拆成多章；拆不动返回 None。"""
    paras = ch["paragraphs"]
    marks = []
    for i, p in enumerate(paras):
        t = p.strip()
        if 0 < len(t) <= 40 and _CH_HEAD_RE.match(t):
            marks.append(i)
    if len(marks) < 2:
        return None
    out = []
    if marks[0] > 0:
        out.append({"title": ch["title"], "paragraphs": paras[:marks[0]]})
    for k, start in enumerate(marks):
        end = marks[k + 1] if k + 1 < len(marks) else len(paras)
        out.append({"title": paras[start].strip()[:30], "paragraphs": paras[start:end]})
    return out


def _chunk_by_size(ch, max_chars=4000):
    """没有标题可拆时，按段落边界把大章切成约 max_chars 字的“节”。"""
    parts = []
    buf, buf_len = [], 0
    for p in ch["paragraphs"]:
        if buf and buf_len + len(p) > max_chars:
            parts.append(buf)
            buf, buf_len = [], 0
        buf.append(p)
        buf_len += len(p)
    if buf:
        parts.append(buf)
    if len(parts) <= 1:
        return [ch]
    base = (ch.get("title") or "").strip()
    out = []
    for i, b in enumerate(parts):
        t = f"{base}（{i+1}/{len(parts)}）" if (base and len(base) <= 12) else f"第{i+1}节"
        out.append({"title": t, "paragraphs": b})
    return out


def _normalize_chapters(chapters, big_chars=3500, chunk_chars=1500):
    """把过大的章节拆小：优先按标题行拆，其次按字数切节。保证每章在合理时长内（可边生成边听）。"""
    out = []
    for ch in chapters:
        total = sum(len(p) for p in ch["paragraphs"])
        if total <= big_chars:
            out.append(ch)
            continue
        subs = _split_by_headings(ch)
        if subs and len(subs) > 1:
            sizes = sorted(sum(len(p) for p in s["paragraphs"]) for s in subs)
            med = sizes[len(sizes) // 2]
            if med >= 200:  # 过滤掉“目录页”那种每行只有标题的假分章
                for s in subs:
                    if sum(len(p) for p in s["paragraphs"]) > big_chars * 2:
                        out.extend(_chunk_by_size(s, chunk_chars))
                    else:
                        out.append(s)
                continue
        out.extend(_chunk_by_size(ch, chunk_chars))
    return out


# ---------------- 构建任务 ----------------
JOBS = {}
JOBS_LOCK = threading.Lock()
CANCELLED = set()


def cancel_job(job_id):
    with JOBS_LOCK:
        CANCELLED.add(job_id)
    _job_update(job_id, stage="cancelling", progress_text="正在取消…")


def _is_cancelled(job_id):
    with JOBS_LOCK:
        return job_id in CANCELLED


def _job_update(job_id, **kw):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kw)
            JOBS[job_id]["updated_at"] = time.time()


def get_job(job_id):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        return json.loads(json.dumps(j)) if j else None


def _ffmpeg_bin():
    import shutil
    return shutil.which("ffmpeg") or "ffmpeg"


def wav_to_m4a(wav_path, m4a_path, bitrate=AUDIO_BITRATE):
    cmd = [_ffmpeg_bin(), "-y", "-loglevel", "error", "-i", wav_path,
           "-ac", "1", "-ar", "24000", "-c:a", "aac", "-b:a", bitrate,
           "-movflags", "+faststart", m4a_path]
    subprocess.run(cmd, check=True, creationflags=0x08000000)  # CREATE_NO_WINDOW


def build_bookpack(job_id, epub_path, voice, language, engine):
    t0 = time.time()
    job = get_job(job_id)
    try:
        pack_id = job_id
        work = os.path.join(WORK_DIR, pack_id)
        os.makedirs(work, exist_ok=True)
        src_epub = epub_path
        if not is_epub_file(src_epub):
            _job_update(job_id, stage="parsing", progress_text="正在转换成 EPUB（MOBI/AZW3→EPUB）…")
            src_epub = ensure_epub(src_epub, work)
        _job_update(job_id, stage="parsing", progress_text="解析 EPUB")
        meta, cover_bytes, chapters = parse_epub(src_epub)
        if (meta.get("title") or "").strip() in ("", "正文", "无题", "Untitled"):
            fn = os.path.splitext(job.get("filename") or "")[0]
            if fn:
                meta["title"] = fn
        if not chapters:
            raise ValueError("EPUB 中未解析到正文段落")
        audio_dir = os.path.join(work, "audio")
        tl_dir = os.path.join(work, "timeline")
        os.makedirs(audio_dir, exist_ok=True)
        os.makedirs(tl_dir, exist_ok=True)

        total_chars = sum(len(p) for c in chapters for p in c["paragraphs"])
        # 先估算：约 4.2 字/秒
        est_audio = total_chars / 4.2
        _job_update(job_id, stage="synth", total_chapters=len(chapters), done_chapters=0,
                    progress_text=f"准备合成 {len(chapters)} 章 / {total_chars} 字（预计音频 {est_audio/60:.0f} 分钟）",
                    total_chars=total_chars,
                    chapter_titles=[c["title"] for c in chapters])

        manifest_chapters = []
        cum_audio = 0.0
        cum_gen = 0.0
        for i, ch in enumerate(chapters):
            if _is_cancelled(job_id):
                _job_update(job_id, stage="cancelled", progress_text="已取消")
                return
            idx = i + 1
            m4a = os.path.join(audio_dir, f"{idx:04d}.m4a")
            tl_path = os.path.join(tl_dir, f"{idx:04d}.json")
            text = "\n".join(ch["paragraphs"])
            ch_dur = None
            if os.path.exists(m4a) and os.path.exists(tl_path):
                try:
                    tl = json.load(open(tl_path, encoding="utf-8"))
                    if tl.get("source_chars") == len(text):
                        ch_dur = tl.get("duration")
                except Exception:
                    ch_dur = None
            if ch_dur is None:
                _job_update(job_id, progress_text=f"合成第 {idx}/{len(chapters)} 章：{ch['title'][:16]}")
                wav, sr, m = engine.synthesize(text, voice, language, None)
                if _is_cancelled(job_id):
                    _job_update(job_id, stage="cancelled", progress_text="已取消")
                    return
                ch_dur = m["duration"]
                cum_gen += m["gen_seconds"]
                # 写 wav → 转 m4a → 删 wav
                import soundfile as sf
                wav_path = os.path.join(work, f"_{idx:04d}.wav")
                sf.write(wav_path, wav, sr, subtype="PCM_16")
                wav_to_m4a(wav_path, m4a)
                os.remove(wav_path)
                json.dump({"chapter": idx, "title": ch["title"], "source_chars": len(text),
                           "duration": round(ch_dur, 3), "voice": voice, "language": language,
                           "segments": m["timeline"], "paragraphs": ch["paragraphs"]},
                          open(tl_path, "w", encoding="utf-8"), ensure_ascii=False)
            else:
                tl = json.load(open(tl_path, encoding="utf-8"))
            cum_audio += ch_dur
            elapsed = time.time() - t0
            speed = cum_audio / elapsed if elapsed > 0 else 0
            eta = max(0.0, (est_audio - cum_audio) / speed) if speed > 0 else None
            _job_update(job_id, done_chapters=idx, done_audio_seconds=round(cum_audio, 1),
                        eta_seconds=round(eta, 0) if eta else None,
                        percent=round(100 * cum_audio / max(est_audio, cum_audio), 1) if est_audio else 0,
                        progress_text=f"已完成第 {idx}/{len(chapters)} 章")
            manifest_chapters.append({
                "index": i,
                "title": ch["title"],
                "audio": f"audio/{idx:04d}.m4a",
                "timeline": f"timeline/{idx:04d}.json",
                "duration": round(ch_dur, 3),
                "paragraphs": ch["paragraphs"],
            })

        # 封面
        cover_name = None
        if cover_bytes:
            ext = ".jpg"
            cover_name = "cover.jpg"
            try:
                if cover_bytes[:3] == b'\xff\xd8\xff':
                    open(os.path.join(work, cover_name), "wb").write(cover_bytes)
                else:
                    # 用 ffmpeg 转 jpg
                    tmp_in = os.path.join(work, "cover_raw")
                    open(tmp_in, "wb").write(cover_bytes)
                    subprocess.run([_ffmpeg_bin(), "-y", "-loglevel", "error", "-i", tmp_in,
                                    "-vf", "scale=600:-2", os.path.join(work, cover_name)],
                                   check=True, creationflags=0x08000000)
                    os.remove(tmp_in)
            except Exception:
                cover_name = None

        manifest = {
            "format": "bookpack", "version": 1, "id": pack_id,
            "title": meta["title"], "author": meta.get("author", ""),
            "voice": voice, "language": language,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "cover": cover_name, "total_duration": round(cum_audio, 2),
            "chapters": manifest_chapters,
            "bitrate": AUDIO_BITRATE, "sample_rate": 24000,
        }
        manifest_path = os.path.join(work, "manifest.json")
        json.dump(manifest, open(manifest_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

        _job_update(job_id, stage="packing", progress_text="打包 .bookpack")
        out_zip = os.path.join(PACK_DIR, pack_id + ".bookpack")
        tmp_zip = out_zip + ".part"
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(manifest_path, "manifest.json")
            if cover_name:
                z.write(os.path.join(work, cover_name), cover_name, compress_type=zipfile.ZIP_STORED)
            for c in manifest_chapters:
                z.write(os.path.join(work, c["audio"]), c["audio"], compress_type=zipfile.ZIP_STORED)
                z.write(os.path.join(work, c["timeline"]), c["timeline"])
        os.replace(tmp_zip, out_zip)
        size = os.path.getsize(out_zip)
        json.dump({"id": pack_id, "title": meta["title"], "author": meta.get("author", ""),
                   "size": size, "duration": round(cum_audio, 1), "created_at": manifest["created_at"],
                   "voice": voice, "file": out_zip},
                  open(os.path.join(PACK_DIR, pack_id + ".meta.json"), "w", encoding="utf-8"),
                  ensure_ascii=False)
        _job_update(job_id, stage="done", percent=100.0, eta_seconds=0,
                    pack_id=pack_id, title=meta["title"], author=meta.get("author", ""),
                    size=size, duration=round(cum_audio, 1),
                    elapsed_seconds=round(time.time() - t0, 1),
                    progress_text=f"完成：{len(chapters)} 章，音频 {cum_audio/60:.1f} 分钟，{size/1048576:.1f} MB")
    except Exception as e:  # noqa
        import traceback; traceback.print_exc()
        _job_update(job_id, stage="error", error=f"{type(e).__name__}: {e}", progress_text="失败")


def list_packs():
    out = []
    for f in os.listdir(PACK_DIR):
        if f.endswith(".meta.json"):
            try:
                m = json.load(open(os.path.join(PACK_DIR, f), encoding="utf-8"))
                zp = os.path.join(PACK_DIR, m["id"] + ".bookpack")
                if os.path.exists(zp):
                    m["size"] = os.path.getsize(zp)
                    out.append(m)
            except Exception:
                pass
    out.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return out
