# -*- coding: utf-8 -*-
"""测速：对比 bf16 / fp16 与 sdpa 注意力，定位 0.6B 在 3060 上的真实 RTF。"""
import os, sys, time
os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
TEXT = "窗外下着小雨，屋子里很安静，只有翻书的声音。"

import torch, numpy as np
from qwen_tts import Qwen3TTSModel

variant = sys.argv[1] if len(sys.argv) > 1 else "fp16"
dtype = {"fp16": torch.float16, "bf16": torch.bfloat16}[variant]
attn = sys.argv[2] if len(sys.argv) > 2 else "sdpa"

t0 = time.time()
tts = Qwen3TTSModel.from_pretrained(
    MODEL_DIR, device_map="cuda:0", dtype=dtype,
    attn_implementation=(None if attn == "none" else attn), local_files_only=True,
)
print(f"variant={variant} attn={attn} load={time.time()-t0:.1f}s", flush=True)
try:
    p = next(tts.model.parameters())
    print("param device:", p.device, "dtype:", p.dtype, flush=True)
except Exception as e:
    print("param inspect fail:", e, flush=True)

for i in range(2):
    t1 = time.time()
    wavs, sr = tts.generate_custom_voice(text=TEXT, speaker="vivian", language="Chinese")
    w = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
    dur = len(w) / sr
    wall = time.time() - t1
    print(f"call{i}: audio={dur:.2f}s wall={wall:.2f}s RTF={wall/dur:.2f} maxMem={torch.cuda.max_memory_allocated()/2**30:.2f}GB", flush=True)
