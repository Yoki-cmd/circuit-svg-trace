# -*- coding: utf-8 -*-
"""去除白底线稿/文档截图上的浅灰印章水印（保留灰阶，不破坏线条与符号）。

原理：水印是黑色半透明叠加（白底 255 -> ~214）。按"到最近墨迹的距离"区分：
  - 距墨迹 <= margin 的中灰像素 = 线条/文字的抗锯齿，原样保留
  - 距墨迹 >  margin 的中灰像素 = 白底上的水印，羽化拉白
这样符号笔画、下标、箭头都不被切硬，线条一根不断。

为什么不能改用二值化：硬阈值会把文字/下标/箭头的抗锯齿一起切掉，
符号会变细、发毛、笔画断裂；而水印和抗锯齿的灰度区间高度重叠，
单靠灰度阈值无法分离，必须靠"到墨迹的距离"这个几何判据。

用法:
    python clean_watermark.py in.png out.png
    python clean_watermark.py in.png out.png --crop-top 330 --trim-border
    python clean_watermark.py in.png out.png --margin 0.5      # 去得更狠
依赖: opencv-python, numpy（不需要 pillow；中文路径靠 imdecode 绕开）
"""
from __future__ import annotations

import argparse
import numpy as np
import cv2


def imread_gray(path: str) -> np.ndarray:
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(path)
    return img


def imwrite_gray(path: str, arr: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", arr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(path)


def remove_gray_watermark(gray: np.ndarray, margin: float = 1.0,
                          ink_threshold: int = 110,
                          gray_lo: int = 140, gray_hi: int = 250) -> np.ndarray:
    g = gray.astype(np.float32)

    # 1) 墨迹主干：绝对深色，永不改动
    core = g < ink_threshold

    # 2) 每个像素到最近墨迹的距离
    dist = cv2.distanceTransform((~core).astype(np.uint8), cv2.DIST_L2, 5)

    # 3) 软权重：离墨迹越远、灰度越浅，越是水印
    w_dist = np.clip((dist - margin) / 1.5, 0, 1)
    w_gray = np.clip((gray_hi - g) / 20.0, 0, 1)
    w = np.where(g > gray_lo, w_dist * w_gray, 0.0).astype(np.float32)

    out = g * (1.0 - w) + 255.0 * w
    out[core] = g[core]          # 墨迹主干逐像素还原，绝不被羽化
    return np.clip(out, 0, 255).astype(np.uint8)


def trim_border(bin_or_gray: np.ndarray) -> np.ndarray:
    """裁掉贯穿全高的页面边框竖线（转 SVG 时会变成无意义路径）。"""
    ink = bin_or_gray < 128
    h, w = ink.shape
    ratio = ink.sum(axis=0) / h
    cols = np.where(ratio > 0.85)[0]
    if not len(cols):
        return bin_or_gray
    left = cols[cols < w // 2]
    right = cols[cols >= w // 2]
    x0 = int(left.max()) + 6 if len(left) else 0
    x1 = int(right.min()) - 6 if len(right) else w
    return bin_or_gray[:, x0:x1]


def main() -> int:
    ap = argparse.ArgumentParser(description="去浅灰印章水印（白底线稿专用）")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--crop-top", type=int, default=0, help="裁掉顶部题干的行数")
    ap.add_argument("--trim-border", action="store_true", help="裁掉贯穿全高的页面边框")
    ap.add_argument("--margin", type=float, default=1.0, help="保护圈半径(px)，越小去得越狠")
    ap.add_argument("--ink-threshold", type=int, default=110)
    ap.add_argument("--gray-lo", type=int, default=140)
    ap.add_argument("--gray-hi", type=int, default=250)
    args = ap.parse_args()

    arr = imread_gray(args.input)
    if args.crop_top:
        arr = arr[args.crop_top:, :]

    out = remove_gray_watermark(arr, args.margin, args.ink_threshold,
                                args.gray_lo, args.gray_hi)
    if args.trim_border:
        out = trim_border(out)

    imwrite_gray(args.output, out)
    print(f"{args.input} -> {args.output}  {out.shape[1]}x{out.shape[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
