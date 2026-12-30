# -*- coding: utf-8 -*-
"""测速4：profiler 找 talker.generate 里固定 20 多秒耗在哪。"""
import os, time, json
os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
import torch
from qwen_tts import Qwen3TTSModel

tts = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map="cuda:0", dtype=torch.bfloat16,
                                    attn_implementation="sdpa", local_files_only=True)

text = "深夜的雨落在窗台上，滴答滴答，像是有人在轻轻数着时间。"
# 预热一次（短文本）避免首次加载干扰
try:
    tts.generate_custom_voice(text="你好。", speaker="vivian", language="Chinese")
except Exception as e:
    print("warm err", e)

from torch.profiler import profile, ProfilerActivity
t0 = time.time()
with profile(activities=[ProfilerActivity.CPU, ProfilerActivity.CUDA], record_shapes=False) as prof:
    wavs, sr = tts.generate_custom_voice(text=text, speaker="vivian", language="Chinese")
print("wall:", round(time.time() - t0, 1), "s", flush=True)
print(prof.key_averages().table(sort_by="self_cuda_time_total", row_limit=12))
