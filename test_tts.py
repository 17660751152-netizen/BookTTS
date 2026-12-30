# -*- coding: utf-8 -*-
"""BookTTS 首次冒烟测试：加载 Qwen3-TTS-0.6B-CustomVoice，合成一句中文并测 RTF。"""
import sys, time, os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_DIR = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
OUT_DIR = r"D:\BookTTS\out"
os.makedirs(OUT_DIR, exist_ok=True)

t0 = time.time()
import torch
import numpy as np
import soundfile as sf
from qwen_tts import Qwen3TTSModel

print(f"[{time.time()-t0:5.1f}s] importing done, torch={torch.__version__} cuda={torch.cuda.is_available()}", flush=True)

tts = Qwen3TTSModel.from_pretrained(
    MODEL_DIR,
    device_map="cuda:0",
    dtype=torch.bfloat16,
    attn_implementation=None,
    local_files_only=True,
)
print(f"[{time.time()-t0:5.1f}s] model loaded", flush=True)
print("speakers:", tts.get_supported_speakers(), flush=True)
print("languages:", tts.get_supported_languages(), flush=True)

speakers = tts.get_supported_speakers() or ["Vivian"]
spk = speakers[0]

text = "你好，这是一段完全离线的中文听书测试。声音听起来自然吗？"
wavs, sr = tts.generate_custom_voice(text=text, speaker=spk, language="Chinese")
wav = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
dur = len(wav) / sr
elapsed = time.time() - t0
out = os.path.join(OUT_DIR, "smoke.wav")
sf.write(out, wav, sr)
print(f"[{time.time()-t0:5.1f}s] synth done: sr={sr}, audio={dur:.2f}s, wall={elapsed:.2f}s, RTF={elapsed/max(dur,1e-6):.2f}, saved={out}", flush=True)

# 第二句测热身后的真实 RTF
t1 = time.time()
wavs2, sr2 = tts.generate_custom_voice(text="窗外下着小雨，屋子里很安静，只有翻书的声音。", speaker=spk, language="Chinese")
w2 = np.asarray(wavs2[0], dtype=np.float32).reshape(-1)
d2 = len(w2) / sr2
e2 = time.time() - t1
sf.write(os.path.join(OUT_DIR, "smoke2.wav"), w2, sr2)
print(f"[warm] audio={d2:.2f}s wall={e2:.2f}s RTF={e2/max(d2,1e-6):.2f}", flush=True)
print("OK")
