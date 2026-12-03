# -*- coding: utf-8 -*-
r"""国内网络下载 Unlimited-SVG GGUF(hf-mirror 强制 TLS1.2 + 12 线程分块 + sha256 校验)。

为什么需要它:limn 自带下载器在部分国内网络下 TLS 被重置;本脚本走 hf-mirror.com,
逐块 Range 下载、断点续传、拼合后校验 sha256(与 limn catalog 钉死的值一致)。

用法:
    python download_model_cn.py q8_0  --out %LOCALAPPDATA%\limn-models-staging
    python download_model_cn.py q4_k_m --out %LOCALAPPDATA%\limn-models-staging
    python download_model_cn.py all   --out %LOCALAPPDATA%\limn-models-staging
下完后:
    limn models import <out目录>
"""
from __future__ import annotations

import argparse, hashlib, os, ssl, sys, threading, time, urllib.request

BASE = "https://hf-mirror.com/Nairod785/Unlimited-SVG-GGUF/resolve/main/"
CHUNK = 8 << 20          # 8 MB
THREADS = 12

FILES = {
    "q8_0": [
        ("Unlimited-SVG-Q8_0.gguf", 3125988288,
         "40cfb593f24120df607fb2344fae1d12c22209d9aa706ad4db56c9ddd2c3c99d"),
        ("mmproj-Unlimited-SVG-BF16.gguf", 867581952,
         "a75fccc2c7f877e69dd0f7a6d1f00f12ad93a703aa5302f2db569b2891ac3dea"),
    ],
    "q4_k_m": [
        ("Unlimited-SVG-Q4_K_M.gguf", 1950175168,
         "fa2dd9aec897b611ec4cfc68e2d23c52fddeeb236b90bf1e497b1bc419bffad5"),
        ("mmproj-Unlimited-SVG-BF16.gguf", 867581952,
         "a75fccc2c7f877e69dd0f7a6d1f00f12ad93a703aa5302f2db569b2891ac3dea"),
    ],
}

done_bytes = [0]
lock = threading.Lock()


def tls12() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def fetch_chunk(url: str, cpath: str, start: int, end: int) -> None:
    want = end - start + 1
    while True:
        have = os.path.getsize(cpath) if os.path.exists(cpath) else 0
        if have >= want:
            return
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Range": f"bytes={start + have}-{end}"})
        try:
            with urllib.request.urlopen(req, timeout=90, context=tls12()) as r, open(cpath, "ab") as f:
                while True:
                    data = r.read(1 << 19)
                    if not data:
                        break
                    f.write(data)
        except Exception:
            time.sleep(2)


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 22), b""):
            h.update(blk)
    return h.hexdigest()


def worker(url, cdir, idx_queue):
    while True:
        with lock:
            if not idx_queue:
                return
            i = idx_queue.pop(0)
        cpath = os.path.join(cdir, f"{i:05d}.part")
        fetch_chunk(url, cpath, i * CHUNK, min((i + 1) * CHUNK, worker.size) - 1)
        with lock:
            done_bytes[0] += os.path.getsize(cpath)
            os.replace(cpath, cpath[:-5] + ".done")


def download(out_dir: str, name: str, size: int, sha: str) -> None:
    final = os.path.join(out_dir, name)
    if os.path.exists(final) and os.path.getsize(final) == size and sha256_of(final) == sha:
        print(f"[skip] {name}", flush=True)
        return
    url = BASE + name
    nchunks = (size + CHUNK - 1) // CHUNK
    cdir = os.path.join(out_dir, name + ".chunks")
    os.makedirs(cdir, exist_ok=True)
    todo = [i for i in range(nchunks)
            if not os.path.exists(os.path.join(cdir, f"{i:05d}.done"))]
    with lock:
        done_bytes[0] = (nchunks - len(todo)) * CHUNK
    print(f"[start] {name}: {nchunks} chunks, {len(todo)} to go", flush=True)
    worker.size = size
    threads = [threading.Thread(target=worker, args=(url, cdir, todo), daemon=True)
               for _ in range(THREADS)]
    t0 = time.time()
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        time.sleep(30)
        mb = done_bytes[0] / 1e6
        rate = mb / max(time.time() - t0, 1)
        print(f"[progress] {name} {mb:.0f}/{size/1e6:.0f} MB  {rate:.1f} MB/s", flush=True)
    with open(final, "wb") as out:
        for i in range(nchunks):
            with open(os.path.join(cdir, f"{i:05d}.done"), "rb") as f:
                while True:
                    b = f.read(1 << 22)
                    if not b:
                        break
                    out.write(b)
    got = sha256_of(final)
    if got != sha:
        print(f"[sha256 MISMATCH] {name}: {got}", flush=True)
        sys.exit(1)
    for i in range(nchunks):
        os.remove(os.path.join(cdir, f"{i:05d}.done"))
    os.rmdir(cdir)
    print(f"[ok] {name} sha256 verified", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Unlimited-SVG GGUF 国内镜像下载器")
    ap.add_argument("quant", choices=["q8_0", "q4_k_m", "all"])
    ap.add_argument("--out", required=True, help="下载输出目录(limn models import 指向它)")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    quants = ["q8_0", "q4_k_m"] if args.quant == "all" else [args.quant]
    for q in quants:
        for name, size, sha in FILES[q]:
            download(args.out, name, size, sha)
    print("[done] all files -> 运行: limn models import", args.out, flush=True)


if __name__ == "__main__":
    main()
