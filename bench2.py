# -*- coding: utf-8 -*-
"""测速2：单句 vs 批处理（一次生成多句）以及 non_streaming_mode 的影响。"""
import os, sys, time
os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"

import torch, numpy as np
from qwen_tts import Qwen3TTSModel

tts = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map="cuda:0", dtype=torch.bfloat16,
                                    attn_implementation="sdpa", local_files_only=True)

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

def run(label, texts, **kw):
    t = time.time()
    wavs, sr = tts.generate_custom_voice(text=texts, speaker="vivian", language="Chinese", **kw)
    wall = time.time() - t
    durs = [len(np.asarray(w).reshape(-1)) / sr for w in wavs]
    print(f"{label}: n={len(texts)} audio_total={sum(durs):.1f}s wall={wall:.1f}s RTF={wall/sum(durs):.2f}", flush=True)

run("single nsm=True ", [SENTS[0]], non_streaming_mode=True)
run("single nsm=False", [SENTS[0]], non_streaming_mode=False)
run("batch4 nsm=True ", SENTS[:4], non_streaming_mode=True)
run("batch4 nsm=False", SENTS[:4], non_streaming_mode=False)
run("batch8 nsm=True ", SENTS[:8], non_streaming_mode=True)
