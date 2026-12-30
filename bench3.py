# -*- coding: utf-8 -*-
"""测速3：拆分 talker 自回归生成 vs speech_tokenizer 声码器解码 各占多少时间。"""
import os, time
os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
import torch, numpy as np
from qwen_tts import Qwen3TTSModel

tts = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map="cuda:0", dtype=torch.bfloat16,
                                    attn_implementation="sdpa", local_files_only=True)
orig_gen = tts.model.generate
orig_dec = tts.model.speech_tokenizer.decode
box = {}

def timed_gen(*a, **k):
    t = time.time(); r = orig_gen(*a, **k); box['gen'] = time.time() - t; return r

def timed_dec(*a, **k):
    t = time.time(); r = orig_dec(*a, **k); box['dec'] = time.time() - t; return r

tts.model.generate = timed_gen
tts.model.speech_tokenizer.decode = timed_dec

SENTS = [
    "深夜的雨落在窗台上，滴答滴答，像是有人在轻轻数着时间。",
    "林晚合上手里的书，把台灯拧暗了一点，屋子里只剩下雨声和纸张翻动的声音。",
    "如果声音能像人一样温柔，夜里就不会那么漫长了。",
    "雨停的时候天刚亮，空气里有一种洗过的干净味道。",
    "院子里有两只麻雀在屋檐下跳来跳去。",
    "林晚推开窗，深吸了一口气，新的一天开始了。",
    "她走到桌边，把昨夜剩下的半杯茶端起来，茶已经凉透了。",
    "远处的巷子里传来卖早点的吆喝声，一声接着一声，渐渐近了。",
]

for label, texts in [("single", SENTS[:1]), ("batch4", SENTS[:4]), ("batch8", SENTS[:8])]:
    box.clear()
    t = time.time()
    wavs, sr = tts.generate_custom_voice(text=texts, speaker="vivian", language="Chinese")
    wall = time.time() - t
    dur = sum(len(np.asarray(w).reshape(-1)) / sr for w in wavs)
    print(f"{label}: audio={dur:.1f}s wall={wall:.1f}s gen={box.get('gen',0):.1f}s dec={box.get('dec',0):.1f}s RTF={wall/dur:.2f}", flush=True)
