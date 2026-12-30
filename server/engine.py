# -*- coding: utf-8 -*-
"""BookTTS 推理引擎：Qwen3-TTS 0.6B，批处理合成 + 磁盘缓存 + 长文本切句。

关键实测结论（RTX 3060 Laptop 6GB）：
- 单句调用有大量固定开销（RTF≈3）→ 必须批量：一次 generate 传多句，
  8 句一批时 RTF≈0.55。
"""
import os, re, time, json, threading, subprocess, shutil
from hashlib import sha1 as _sha1

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import numpy as np
import torch
import soundfile as sf

MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
CACHE_DIR = r"D:\BookTTS\cache\tts"
os.makedirs(CACHE_DIR, exist_ok=True)

DEFAULT_VOICE = "vivian"
DEFAULT_LANGUAGE = "Chinese"
BATCH_SIZE = int(os.environ.get("BOOKTTS_BATCH", "8"))
SEG_GAP = 0.12  # 句间停顿（秒）

_SENT_RE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;」”"’]*|[^。！？!?；;\n]+$')


def split_text(text: str, max_len: int = 60) -> list:
    """按句切分，过短的相邻句合并，单句过长时再按逗号切。"""
    text = (text or "").strip()
    if not text:
        return []
    sents = [s.strip() for s in _SENT_RE.findall(text) if s.strip()]
    out, buf = [], ""
    for s in sents:
        if len(s) > max_len * 1.5:
            parts = re.split(r'(?<=[，,、：:])', s)
            cur = ""
            for p in parts:
                if cur and len(cur) + len(p) > max_len:
                    out.append(cur.strip()); cur = p
                else:
                    cur += p
            if cur.strip():
                out.append(cur.strip())
            continue
        if buf and len(buf) + len(s) > max_len:
            out.append(buf); buf = s
        else:
            buf += s
    if buf:
        out.append(buf)
    return out


def _hash_key(**kw) -> str:
    return _sha1(json.dumps(kw, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]


class Engine:
    def __init__(self):
        self.lock = threading.Lock()          # 推理互斥
        self.state_lock = threading.Lock()
        self.model = None
        self.sr = 24000
        self.ready = False
        self.loading = False
        self.error = None
        self.voices = []
        self.languages = []
        self.load_time = None
        self.pending = 0                      # 排队中的请求数
        self.busy_text = ""
        self.ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    # ---------- 模型加载 ----------
    def load(self):
        with self.state_lock:
            if self.ready or self.loading:
                return
            self.loading = True
            self.error = None
        t0 = time.time()
        try:
            from qwen_tts import Qwen3TTSModel
            m = Qwen3TTSModel.from_pretrained(
                MODEL_DIR,
                device_map="cuda:0",
                dtype=torch.bfloat16,
                attn_implementation=None,
                local_files_only=True,
            )
            with self.state_lock:
                self.model = m
                self.voices = m.get_supported_speakers() or [DEFAULT_VOICE]
                self.languages = m.get_supported_languages() or ["Chinese", "English"]
                self.ready = True
                self.load_time = time.time() - t0
            print(f"[engine] loaded in {self.load_time:.1f}s, voices={self.voices}", flush=True)
        except Exception as e:  # noqa
            import traceback; traceback.print_exc()
            with self.state_lock:
                self.error = f"{type(e).__name__}: {e}"
        finally:
            with self.state_lock:
                self.loading = False

    def info(self) -> dict:
        with self.state_lock:
            return {
                "ready": self.ready,
                "loading": self.loading,
                "error": self.error,
                "voices": self.voices,
                "languages": self.languages,
                "sample_rate": self.sr,
                "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
                "load_seconds": self.load_time,
                "pending": self.pending,
                "batch_size": BATCH_SIZE,
                "busy_text": self.busy_text,
            }

    # ---------- 句子级缓存读写 ----------
    def _cache_paths(self, text, voice, language, instruct):
        key = _hash_key(text=text, voice=voice, language=language, instruct=instruct, model="qwen3-tts-0.6b")
        return os.path.join(CACHE_DIR, key + ".wav"), os.path.join(CACHE_DIR, key + ".json")

    def _read_cache(self, text, voice, language, instruct):
        wp, _ = self._cache_paths(text, voice, language, instruct)
        if os.path.exists(wp):
            try:
                wav, sr = sf.read(wp, dtype="float32")
                return wav.reshape(-1), sr
            except Exception:
                return None
        return None

    def _write_cache(self, text, voice, language, instruct, wav, sr):
        wp, mp = self._cache_paths(text, voice, language, instruct)
        tmp = wp + ".part"
        sf.write(tmp, wav, sr, format="WAV", subtype="PCM_16")
        os.replace(tmp, wp)
        with open(mp, "w", encoding="utf-8") as f:
            json.dump({"text": text, "voice": voice, "language": language,
                       "instruct": instruct, "sr": sr, "duration": len(wav) / sr},
                      f, ensure_ascii=False)

    # ---------- 批量生成若干个句子 ----------
    def _synth_segments(self, texts, voice, language, instruct):
        """texts 为句子列表（每条≤~90字）。返回 [(wav, sr, cached)]，顺序与输入一致。"""
        results = [None] * len(texts)
        todo = []
        for i, t in enumerate(texts):
            hit = self._read_cache(t, voice, language, instruct)
            if hit is not None:
                results[i] = (hit[0], hit[1], True)
            else:
                todo.append((i, t))
        if todo:
            if instruct:
                for i, t in todo:
                    wavs, sr = self.model.generate_custom_voice(
                        text=t, speaker=voice, language=language or None,
                        instruct=instruct, non_streaming_mode=True)
                    w = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
                    self._write_cache(t, voice, language, instruct, w, sr)
                    results[i] = (w, sr, False)
            else:
                for s in range(0, len(todo), BATCH_SIZE):
                    chunk = todo[s:s + BATCH_SIZE]
                    with self.state_lock:
                        self.busy_text = chunk[0][1][:24]
                    wavs, sr = self.model.generate_custom_voice(
                        text=[t for _, t in chunk], speaker=voice,
                        language=language or None, non_streaming_mode=True)
                    self.sr = sr
                    for (i, t), w in zip(chunk, wavs):
                        w = np.asarray(w, dtype=np.float32).reshape(-1)
                        self._write_cache(t, voice, language, instruct, w, sr)
                        results[i] = (w, sr, False)
                with self.state_lock:
                    self.busy_text = ""
        return results

    def _assemble(self, seg_units, meta_list):
        """把一个文本的若干句（wav, sr, cached）拼成整段 wav + timeline。"""
        sr = None
        for w, s, _ in seg_units:
            if w is not None and len(w):
                sr = s
                break
        if sr is None:
            sr = self.sr
        parts, timeline = [], []
        cursor = 0.0
        gap = np.zeros(int(sr * SEG_GAP), dtype=np.float32)
        for k, ((w, s, cached), info) in enumerate(zip(seg_units, meta_list)):
            d = len(w) / sr
            if k:
                cursor += SEG_GAP
                parts.append(gap)
            timeline.append({"text": info["text"], "start": round(cursor, 3), "duration": round(d, 3)})
            cursor += d
            parts.append(w)
        wav = np.concatenate(parts).astype(np.float32) if parts else np.zeros(1, dtype=np.float32)
        return wav, sr, timeline

    # ---------- 对外：单段文本（自动切句 + 句内批处理） ----------
    def synthesize(self, text: str, voice: str = DEFAULT_VOICE, language: str = DEFAULT_LANGUAGE,
                   instruct: str = None):
        """返回 (wav float32, sr, meta)。串行排队。"""
        self._ensure_ready()
        with self.state_lock:
            self.pending += 1
        t0 = time.time()
        try:
            with self.lock:
                segs = [s.strip() for s in split_text(text) if s.strip()]
                if not segs:
                    raise ValueError("文本为空")
                units = self._synth_segments(segs, voice, language, instruct)
                wav, sr, timeline = self._assemble(units, [{"text": s} for s in segs])
                gen = time.time() - t0
                dur = len(wav) / sr
                return wav, sr, {
                    "duration": dur, "gen_seconds": gen,
                    "rtf": gen / max(dur, 1e-6),
                    "segments": len(segs), "cached": all(u[2] for u in units),
                    "sample_rate": sr, "voice": voice, "language": language,
                    "timeline": timeline,
                }
        finally:
            with self.state_lock:
                self.pending -= 1

    # ---------- 对外：多段文本一起批处理（实时朗读用：一次请求多段，摊平固定开销） ----------
    def synthesize_batch(self, texts, voice: str = DEFAULT_VOICE, language: str = DEFAULT_LANGUAGE,
                         instruct: str = None):
        """返回 [(wav, sr, meta)]，与 texts 一一对应。所有段落的句子合并成一个大池子按批生成。"""
        self._ensure_ready()
        with self.state_lock:
            self.pending += 1
        t0 = time.time()
        try:
            with self.lock:
                per_text_segs = []
                flat = []
                for t in texts:
                    segs = [s.strip() for s in split_text(t) if s.strip()]
                    per_text_segs.append(segs)
                    flat.extend(segs)
                if not flat:
                    raise ValueError("文本为空")
                units = self._synth_segments(flat, voice, language, instruct)
                out = []
                pos = 0
                for segs in per_text_segs:
                    if not segs:
                        out.append((np.zeros(1, dtype=np.float32), self.sr,
                                    {"duration": 0, "timeline": [], "segments": 0, "cached": True}))
                        continue
                    seg_units = units[pos:pos + len(segs)]
                    pos += len(segs)
                    wav, sr, timeline = self._assemble(seg_units, [{"text": s} for s in segs])
                    dur = len(wav) / sr
                    out.append((wav, sr, {"duration": dur, "timeline": timeline,
                                          "segments": len(segs),
                                          "cached": all(u[2] for u in seg_units)}))
                gen = time.time() - t0
                total = sum(x[2]["duration"] for x in out)
                for x in out:
                    x[2].update({"gen_seconds": gen, "rtf": gen / max(total, 1e-6),
                                 "sample_rate": sr, "voice": voice, "language": language})
                return out
        finally:
            with self.state_lock:
                self.pending -= 1

    def _ensure_ready(self):
        if not self.ready:
            if self.error:
                raise RuntimeError("模型未就绪: " + self.error)
            self.load()
            if not self.ready:
                raise RuntimeError("模型未就绪: " + (self.error or "loading"))

    # ---------- 格式转换 ----------
    def encode(self, wav: np.ndarray, sr: int, fmt: str = "wav", bitrate: str = "96k") -> tuple:
        """返回 (bytes, media_type, ext)"""
        import io
        fmt = (fmt or "wav").lower()
        if fmt in ("wav", "pcm"):
            buf = io.BytesIO()
            sf.write(buf, wav, sr, format="WAV", subtype="PCM_16")
            return buf.getvalue(), "audio/wav", "wav"
        if fmt in ("m4a", "aac", "mp4"):
            import tempfile
            tf = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            tf.close()
            try:
                sf.write(tf.name, wav, sr, format="WAV", subtype="PCM_16")
                out = tf.name + ".m4a"
                cmd = [self.ffmpeg, "-y", "-loglevel", "error", "-i", tf.name,
                       "-ac", "1", "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", out]
                subprocess.run(cmd, check=True,
                               creationflags=0x08000000 if os.name == "nt" else 0)
                data = open(out, "rb").read()
            finally:
                for p in (tf.name, tf.name + ".m4a"):
                    try: os.remove(p)
                    except OSError: pass
            return data, "audio/mp4", "m4a"
        raise ValueError("unsupported format: " + fmt)
