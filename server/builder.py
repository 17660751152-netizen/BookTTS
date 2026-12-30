# -*- coding: utf-8 -*-
"""BookTTS bookpack 构建器：EPUB → 章节 m4a(AAC 64k mono) + 时间轴 JSON + manifest → .bookpack(zip)。"""
import os, re, io, json, time, uuid, zipfile, posixpath, threading, subprocess, html as _html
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

    meta = {"title": find_text("title") or os.path.splitext(os.path.basename(path))[0],
            "author": find_text("creator")}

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
        if not paras:
            continue
        if not title:
            title = paras[0][:30] if len(paras[0]) <= 40 else f"第{len(chapters)+1}节"
        chapters.append({"title": title, "paragraphs": paras})
    return meta, cover_bytes, chapters


# ---------------- 构建任务 ----------------
JOBS = {}
JOBS_LOCK = threading.Lock()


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
        _job_update(job_id, stage="parsing", progress_text="解析 EPUB")
        meta, cover_bytes, chapters = parse_epub(epub_path)
        if not chapters:
            raise ValueError("EPUB 中未解析到正文段落")
        pack_id = job_id
        work = os.path.join(WORK_DIR, pack_id)
        audio_dir = os.path.join(work, "audio")
        tl_dir = os.path.join(work, "timeline")
        os.makedirs(audio_dir, exist_ok=True)
        os.makedirs(tl_dir, exist_ok=True)

        total_chars = sum(len(p) for c in chapters for p in c["paragraphs"])
        # 先估算：约 4.2 字/秒
        est_audio = total_chars / 4.2
        _job_update(job_id, stage="synth", total_chapters=len(chapters), done_chapters=0,
                    progress_text=f"准备合成 {len(chapters)} 章 / {total_chars} 字（预计音频 {est_audio/60:.0f} 分钟）",
                    total_chars=total_chars)

        manifest_chapters = []
        cum_audio = 0.0
        cum_gen = 0.0
        for i, ch in enumerate(chapters):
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
