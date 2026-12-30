import json, os, sys, time, threading, urllib.request, concurrent.futures

REPO = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
OUT = r"D:\BookTTS\models\Qwen3-TTS-12Hz-0.6B-CustomVoice"
API = f"https://www.modelscope.cn/api/v1/models/{REPO}/repo/files?Revision=master&Recursive=true"
BASE = f"https://www.modelscope.cn/models/{REPO}/resolve/master/"
CHUNK = 16 * 1024 * 1024
WORKERS = 8
LOG = r"D:\BookTTS\dl_model.log"

lock = threading.Lock()
def log(msg):
    with lock:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")

def fetch(url, start=None, end=None, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    if start is not None:
        req.add_header("Range", f"bytes={start}-{end}")
    return urllib.request.urlopen(req, timeout=timeout)

def download_all():
    data = json.loads(urllib.request.urlopen(API, timeout=60).read().decode())
    files = [(x["Path"], x["Size"]) for x in data["Data"]["Files"]]
    os.makedirs(OUT, exist_ok=True)
    big = []
    for path, size in files:
        if size <= 0:
            continue
        dst = os.path.join(OUT, path.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst) and os.path.getsize(dst) == size:
            log(f"skip {path}")
            continue
        url = BASE + urllib.request.quote(path)
        if size <= 8 * 1024 * 1024:
            for attempt in range(5):
                try:
                    with fetch(url) as r, open(dst + ".part", "wb") as f:
                        while True:
                            b = r.read(1 << 20)
                            if not b:
                                break
                            f.write(b)
                    os.replace(dst + ".part", dst)
                    log(f"ok small {path} {size}")
                    break
                except Exception as e:
                    log(f"retry small {path}: {e}")
                    time.sleep(2)
        else:
            big.append((path, size, url, dst))
    for path, size, url, dst in big:
        t0 = time.time()
        full = os.path.exists(dst) and os.path.getsize(dst) == size
        if full:
            log(f"skip big {path}")
            continue
        log(f"start big {path} {size}")
        with open(dst, "wb") as f:
            f.truncate(size)
        ranges = [(s, min(s + CHUNK - 1, size - 1)) for s in range(0, size, CHUNK)]
        done = [0]
        def get_chunk(rng):
            s, e = rng
            for attempt in range(8):
                try:
                    with fetch(url, s, e, timeout=90) as r:
                        buf = r.read()
                    if len(buf) != e - s + 1:
                        raise IOError(f"short read {len(buf)} != {e-s+1}")
                    with open(dst, "r+b") as f:
                        f.seek(s)
                        f.write(buf)
                    done[0] += len(buf)
                    log(f"{path} {done[0]/1048576:.0f}/{size/1048576:.0f}MB {done[0]/1048576/max(time.time()-t0,0.1):.2f}MB/s")
                    return True
                except Exception as ex:
                    log(f"retry chunk {s}: {ex}")
                    time.sleep(2 + attempt * 2)
            return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
            res = list(ex.map(get_chunk, ranges))
        if all(res) and os.path.getsize(dst) == size:
            log(f"done big {path} in {time.time()-t0:.0f}s")
        else:
            log(f"FAILED {path}")
            return
    log("ALL DONE")

if __name__ == "__main__":
    download_all()
