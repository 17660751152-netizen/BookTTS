# -*- coding: utf-8 -*-
"""BookTTS 本地 HTTP 服务（FastAPI）。
启动：D:\BookTTS\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000
"""
import os, sys, json, time, socket, threading
from contextlib import asynccontextmanager

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine import Engine, DEFAULT_VOICE, DEFAULT_LANGUAGE  # noqa

from fastapi import FastAPI, Request, HTTPException, Header, Query
from fastapi.responses import Response, JSONResponse, FileResponse
from pydantic import BaseModel, Field

ROOT = r"D:\BookTTS"
TOKEN_FILE = os.path.join(ROOT, "token.txt")
CONFIG_FILE = os.path.join(ROOT, "config.json")
PORT = 8000

SPEC_VERSION = "0.1.0"
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

engine = Engine()


def _load_token() -> str:
    if os.path.exists(TOKEN_FILE):
        t = open(TOKEN_FILE, encoding="utf-8").read().strip()
        if t:
            return t
    import secrets
    t = secrets.token_hex(16)
    open(TOKEN_FILE, "w", encoding="utf-8").write(t)
    return t


TOKEN = _load_token()


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


# ---------------- Bonjour ----------------
_zeroconf = None


def start_bonjour():
    global _zeroconf
    import traceback
    for attempt in range(1, 6):
        try:
            from zeroconf import Zeroconf, ServiceInfo
            host = socket.gethostname()
            ip = lan_ip()
            if _zeroconf is None:
                _zeroconf = Zeroconf()
            info = ServiceInfo(
                "_booktts._tcp.local.",
                f"BookTTS on {host}._booktts._tcp.local.",
                addresses=[socket.inet_aton(ip)],
                port=PORT,
                properties={"version": SPEC_VERSION, "auth": "token", "path": "/", "ip": ip},
                server=f"{host}.local.",
            )
            _zeroconf.register_service(info, allow_name_change=True)
            print(f"[bonjour] registered '{info.name}' at {ip}:{PORT} (attempt {attempt})", flush=True)
            return
        except Exception as e:  # noqa
            print(f"[bonjour] attempt {attempt} failed: {e!r}", flush=True)
            traceback.print_exc()
            time.sleep(2)


def stop_bonjour():
    global _zeroconf
    try:
        if _zeroconf:
            _zeroconf.unregister_all_services()
            _zeroconf.close()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    threading.Thread(target=start_bonjour, daemon=True).start()
    threading.Thread(target=engine.load, daemon=True).start()
    print(f"[server] http://{lan_ip()}:{PORT}  token={TOKEN}", flush=True)
    yield
    stop_bonjour()


app = FastAPI(title="BookTTS", version=SPEC_VERSION, lifespan=lifespan)


@app.middleware("http")
async def _debug_upload(request: Request, call_next):
    if request.method == "POST" and request.url.path.endswith("/bookpack/build"):
        dbg = os.path.join(ROOT, "logs", "upload_debug.log")
        try:
            with open(dbg, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} START cl={request.headers.get('content-length')} te={request.headers.get('transfer-encoding')} expect={request.headers.get('expect')} ua={request.headers.get('user-agent','')[:60]}\n")
        except Exception:
            pass
        t0 = time.time()
        resp = await call_next(request)
        try:
            with open(dbg, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} END status={resp.status_code} elapsed={time.time()-t0:.1f}s\n")
        except Exception:
            pass
        return resp
    return await call_next(request)


# ---------------- 鉴权 ----------------
def check_token(authorization: str = None, x_token: str = None, token: str = None):
    got = None
    if authorization and authorization.lower().startswith("bearer "):
        got = authorization[7:].strip()
    elif x_token:
        got = x_token.strip()
    elif token:
        got = token.strip()
    if got != TOKEN:
        raise HTTPException(status_code=401, detail="invalid token")


# ---------------- 模型 ----------------
class SpeechReq(BaseModel):
    input: str = Field(..., description="待合成文本")
    voice: str = Field(DEFAULT_VOICE)
    language: str = Field(DEFAULT_LANGUAGE)
    instruct: str | None = None
    format: str = Field("wav")        # wav | m4a
    bitrate: str = Field("96k")
    response_format: str | None = None  # OpenAI 兼容字段


@app.get("/health")
def health():
    info = engine.info()
    return {"ok": True, "service": "booktts", "version": SPEC_VERSION,
            "model_ready": info["ready"], "model_loading": info["loading"],
            "error": info["error"], "pending": info["pending"]}


@app.get("/v1/info")
def info(authorization: str = Header(None), x_token: str = Header(None), token: str = None):
    check_token(authorization, x_token, token)
    d = engine.info()
    d.update({"service": "booktts", "version": SPEC_VERSION, "lan_ip": lan_ip(), "port": PORT})
    return d


@app.get("/v1/voices")
def voices(authorization: str = Header(None), x_token: str = Header(None), token: str = None):
    check_token(authorization, x_token, token)
    return {"voices": engine.voices, "languages": engine.languages, "default": DEFAULT_VOICE}


def _do_speech(text, voice, language, instruct, fmt, bitrate):
    if not text or not text.strip():
        raise HTTPException(400, "input is empty")
    if len(text) > 5000:
        raise HTTPException(413, "text too long (>5000 chars)")
    voice = voice or DEFAULT_VOICE
    language = language or DEFAULT_LANGUAGE
    try:
        wav, sr, meta = engine.synthesize(text, voice, language, instruct)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        import traceback; traceback.print_exc()
        raise HTTPException(500, f"synth failed: {type(e).__name__}: {e}")
    data, media, ext = engine.encode(wav, sr, fmt, bitrate)
    headers = {
        "X-Audio-Duration": f"{meta['duration']:.3f}",
        "X-Audio-SampleRate": str(sr),
        "X-Gen-Seconds": f"{meta['gen_seconds']:.2f}",
        "X-RTF": f"{meta['rtf']:.2f}",
        "X-Cached": "1" if meta["cached"] else "0",
        "X-Segments": str(meta["segments"]),
        "X-Voice": voice,
        "Cache-Control": "no-store",
    }
    return Response(content=data, media_type=media, headers=headers)


@app.post("/v1/audio/speech")
async def speech_post(req: SpeechReq, authorization: str = Header(None), x_token: str = Header(None), token: str = None):
    check_token(authorization, x_token, token)
    fmt = req.format or req.response_format or "wav"
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_do_speech, req.input, req.voice, req.language, req.instruct, fmt, req.bitrate)


@app.get("/v1/audio/speech")
async def speech_get(text: str, voice: str = DEFAULT_VOICE, language: str = DEFAULT_LANGUAGE,
                     instruct: str = None, format: str = "wav", bitrate: str = "96k",
                     authorization: str = Header(None), x_token: str = Header(None), token: str = None):
    check_token(authorization, x_token, token)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_do_speech, text, voice, language, instruct, format, bitrate)


class BatchSpeechReq(BaseModel):
    inputs: list[str] = Field(..., description="多段文本，一次批处理生成")
    voice: str = Field(DEFAULT_VOICE)
    language: str = Field(DEFAULT_LANGUAGE)
    instruct: str | None = None
    format: str = Field("m4a")        # wav | m4a
    bitrate: str = Field("64k")


def _do_speech_batch(inputs, voice, language, instruct, fmt, bitrate):
    import base64
    if not inputs or all(not (t or "").strip() for t in inputs):
        raise HTTPException(400, "inputs is empty")
    if len(inputs) > 60:
        raise HTTPException(413, "too many inputs (>60)")
    if sum(len(t or "") for t in inputs) > 20000:
        raise HTTPException(413, "text too long (>20000 chars)")
    voice = voice or DEFAULT_VOICE
    language = language or DEFAULT_LANGUAGE
    try:
        res = engine.synthesize_batch(inputs, voice, language, instruct)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        import traceback; traceback.print_exc()
        raise HTTPException(500, f"synth failed: {type(e).__name__}: {e}")
    items = []
    for text, (wav, sr, meta) in zip(inputs, res):
        data, media, ext = engine.encode(wav, sr, fmt, bitrate)
        items.append({
            "text": text, "format": ext, "media_type": media,
            "audio": base64.b64encode(data).decode("ascii"),
            "duration": round(meta["duration"], 3),
            "cached": meta.get("cached", False),
            "segments": meta.get("segments", 0),
        })
    total = sum(x["duration"] for x in items)
    gen = res[0][2]["gen_seconds"] if res else 0
    return JSONResponse({
        "items": items, "total_duration": round(total, 3),
        "gen_seconds": round(gen, 2),
        "rtf": round(gen / max(total, 1e-6), 3),
        "sample_rate": res[0][1] if res else engine.sr,
        "voice": voice,
    })


@app.post("/v1/audio/speech/batch")
async def speech_batch(req: BatchSpeechReq, authorization: str = Header(None),
                       x_token: str = Header(None), token: str = None):
    check_token(authorization, x_token, token)
    fmt = req.format or "m4a"
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_do_speech_batch, req.inputs, req.voice, req.language,
                                   req.instruct, fmt, req.bitrate)


# ---------------- 静态 / 配对页 ----------------
@app.get("/pair")
def pair_page():
    """用手机浏览器打开这个页面可以看到连接信息（IP/端口/token 可复制）。"""
    ip = lan_ip()
    html = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>BookTTS 配对</title><style>body{{font-family:-apple-system,sans-serif;padding:24px;line-height:1.7}}
code{{background:#f2f2f2;padding:4px 8px;border-radius:6px;font-size:18px;word-break:break-all}}</style>
<h3>BookTTS 电脑端</h3><p>在 iPhone App 的「添加电脑」里填写：</p>
<p>地址：<code>{ip}</code></p><p>端口：<code>{PORT}</code></p><p>令牌：<code>{TOKEN}</code></p>
<p>或直接扫描 App 里的二维码（把下面内容生成二维码）：</p>
<p><code>booktts://{ip}:{PORT}?token={TOKEN}</code></p>"""
    return Response(content=html, media_type="text/html; charset=utf-8")


@app.get("/pair.json")
def pair_json():
    return {"ip": lan_ip(), "port": PORT, "token": TOKEN,
            "uri": f"booktts://{lan_ip()}:{PORT}?token={TOKEN}"}


# ---------------- bookpack 批量生成 ----------------
import builder  # noqa
import uuid
from fastapi import UploadFile, File, Form


def _auth(authorization, x_token, token):
    check_token(authorization, x_token, token)


@app.post("/v1/bookpack/build")
async def bookpack_build(file: UploadFile = File(...), voice: str = Form(DEFAULT_VOICE),
                         language: str = Form(DEFAULT_LANGUAGE),
                         authorization: str = Header(None), x_token: str = Header(None),
                         token: str = Query(None)):
    _auth(authorization, x_token, token)
    data = await file.read()
    if len(data) < 100:
        raise HTTPException(400, "file empty")
    if len(data) > 300 * 1024 * 1024:
        raise HTTPException(413, "file too large (>300MB)")
    job_id = uuid.uuid4().hex[:12]
    raw_name = file.filename or "book.epub"
    ext = os.path.splitext(raw_name)[1].lower()
    if ext not in (".epub", ".mobi", ".azw3", ".azw", ".prc", ".txt"):
        ext = ".epub"
    up = os.path.join(builder.UPLOAD_DIR, job_id + ext)
    with open(up, "wb") as f:
        f.write(data)
    with builder.JOBS_LOCK:
        builder.JOBS[job_id] = {
            "job_id": job_id, "stage": "queued", "percent": 0.0, "progress_text": "排队中",
            "filename": file.filename, "voice": voice, "language": language,
            "created_at": time.time(), "updated_at": time.time(),
            "total_chapters": 0, "done_chapters": 0, "eta_seconds": None,
        }
    threading.Thread(target=builder.build_bookpack, args=(job_id, up, voice, language, engine), daemon=True).start()
    return {"job_id": job_id}


@app.get("/v1/bookpack/jobs")
def bookpack_jobs(authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    with builder.JOBS_LOCK:
        jobs = sorted(builder.JOBS.values(), key=lambda j: j.get("created_at", 0), reverse=True)
        return {"jobs": json.loads(json.dumps(jobs[:50]))}


@app.get("/v1/bookpack/jobs/{job_id}")
def bookpack_job(job_id: str, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    j = builder.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    return j


@app.post("/v1/bookpack/jobs/{job_id}/cancel")
def bookpack_job_cancel(job_id: str, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    if "/" in job_id or ".." in job_id:
        raise HTTPException(400, "bad id")
    j = builder.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    if j.get("stage") in ("done", "error", "cancelled"):
        return {"ok": True, "stage": j.get("stage")}
    builder.cancel_job(job_id)
    return {"ok": True, "stage": "cancelling"}


@app.get("/v1/bookpack/jobs/{job_id}/chapters")
def bookpack_job_chapters(job_id: str, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    """已生成完毕的章节列表（用于“边生成边听”：生成完一章立即可取）。"""
    _auth(authorization, x_token, token)
    if "/" in job_id or ".." in job_id:
        raise HTTPException(400, "bad id")
    j = builder.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    work = os.path.join(builder.WORK_DIR, job_id)
    titles = j.get("chapter_titles") or []
    done = int(j.get("done_chapters") or 0)
    total = int(j.get("total_chapters") or len(titles) or done)
    chapters = []
    generated_count = 0
    for i in range(max(total, done)):
        idx = i + 1
        title = titles[i] if i < len(titles) and titles[i] else f"第{idx}节"
        dur = None
        generated = False
        if i < done:
            m4a = os.path.join(work, "audio", f"{idx:04d}.m4a")
            if os.path.exists(m4a):
                generated = True
                generated_count += 1
                try:
                    tl = json.load(open(os.path.join(work, "timeline", f"{idx:04d}.json"), encoding="utf-8"))
                    title = tl.get("title") or title
                    dur = tl.get("duration")
                except Exception:
                    pass
        chapters.append({"index": i, "title": title, "duration": dur, "generated": generated})
    return {"job_id": job_id, "stage": j.get("stage"), "filename": j.get("filename"),
            "title": j.get("title") or "",
            "total_chapters": total,
            "done_chapters": generated_count, "chapters": chapters}


@app.get("/v1/bookpack/jobs/{job_id}/chapters/{idx}/audio")
def bookpack_job_chapter_audio(job_id: str, idx: int, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    """取某一章的 m4a（仅已生成的章节可用）。"""
    _auth(authorization, x_token, token)
    if "/" in job_id or ".." in job_id:
        raise HTTPException(400, "bad id")
    j = builder.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    if idx < 0 or idx >= int(j.get("done_chapters") or 0):
        raise HTTPException(404, "chapter not ready")
    path = os.path.join(builder.WORK_DIR, job_id, "audio", f"{idx + 1:04d}.m4a")
    if not os.path.exists(path):
        raise HTTPException(404, "audio not found")
    return FileResponse(path, media_type="audio/mp4")


@app.get("/v1/bookpack/list")
def bookpack_list(authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    return {"packs": builder.list_packs()}


@app.get("/v1/bookpack/download/{pack_id}")
def bookpack_download(pack_id: str, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    if "/" in pack_id or ".." in pack_id:
        raise HTTPException(400, "bad id")
    path = os.path.join(builder.PACK_DIR, pack_id + ".bookpack")
    if not os.path.exists(path):
        raise HTTPException(404, "pack not found")
    return FileResponse(path, media_type="application/octet-stream", filename=pack_id + ".bookpack")


@app.delete("/v1/bookpack/{pack_id}")
def bookpack_delete(pack_id: str, authorization: str = Header(None), x_token: str = Header(None), token: str = Query(None)):
    _auth(authorization, x_token, token)
    if "/" in pack_id or ".." in pack_id:
        raise HTTPException(400, "bad id")
    for suffix in (".bookpack", ".meta.json"):
        p = os.path.join(builder.PACK_DIR, pack_id + suffix)
        if os.path.exists(p):
            os.remove(p)
    return {"ok": True}
