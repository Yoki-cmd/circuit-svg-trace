# -*- coding: utf-8 -*-
"""把 trace 出来的电路 SVG 放平：去掉整幅拍摄倾角，不改斜导线的走向。

拍摄时相机转过一个小角度，导线会带着同一个倾角进 SVG。本脚本只估计这个
全局倾角（多数长线段共同的方向），对整幅图做一次旋转；若水平轴和竖直轴
不再垂直，再补一次很小的剪切，把这两条轴拉回直角。

本来就斜的导线（开关刀片、三极管引线、箭头）只跟着这次整幅变换走，
不会被掰成水平或竖直。变换之后，离水平/竖直不超过 --snap-deg（默认 6°）
的线段会吸到正轴上，用来去掉描线抖动；超过该角度的线保持斜角。

用法:
    python straighten_svg.py in.svg out.svg
    python straighten_svg.py in.svg                 # 写出 in.straight.svg
    python straighten_svg.py in.svg --no-snap       # 只做整幅旋转/剪切
    python straighten_svg.py in.svg --max-rotate 25 # 允许更大的拍摄倾角
依赖: Python 标准库（不需要 opencv）
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET


SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"

# 可复用定义的局部坐标系，不能和外面的导线一起改，否则 <use> 会转两次。
_SKIP_SUBTREE = {
    "defs", "symbol", "marker", "pattern", "font", "font-face",
    "clipPath", "mask", "filter", "style", "script", "title", "desc",
    "metadata", "linearGradient", "radialGradient",
}
_GROUP = {"g", "a", "switch"}
_LEAVES = {
    "line", "polyline", "polygon", "rect", "path", "circle", "ellipse",
    "image", "text", "tspan", "use",
}

_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_TF = re.compile(
    r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)"
)
_LEN = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+))(px)?\s*$", re.I)

# 主导方向的软投票宽度（度）。越小越不容易被斜线拉偏。
_SIGMA = 4.0
_PATH_ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


class SvgStraightenError(ValueError):
    """SVG 结构或路径数据无法处理。"""


def fmt(n: float, nd: int = 4) -> str:
    if not math.isfinite(n):
        return "0"
    if abs(n) < 5 * 10 ** (-(nd + 1)):
        return "0"
    s = f"{n:.{nd}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("", "-0"):
        return "0"
    return s


def wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def axis_dist(a: float, b: float) -> float:
    """两条无方向直线的夹角，范围 0..90。"""
    d = abs(wrap180(a - b))
    if d > 90.0:
        d = 180.0 - d
    return d


def dist_to_hv(angle: float) -> float:
    """与最近的水平/竖直轴的夹角，范围 0..45。"""
    a = abs(wrap180(angle))
    if a > 90.0:
        a = 180.0 - a
    return min(a, 90.0 - a)


def deviation_from_horizontal(angle: float) -> float:
    """0 为水平，90 为竖直。"""
    a = abs(wrap180(angle))
    if a > 90.0:
        a = 180.0 - a
    return a


def local(tag: str) -> str:
    if tag[:1] == "{":
        return tag.split("}", 1)[1]
    return tag


def qname(sample_tag: str, name: str) -> str:
    if sample_tag[:1] == "{":
        return sample_tag.split("}", 1)[0] + "}" + name
    return name


def fattr(elem: ET.Element, name: str, default: float = 0.0) -> float:
    raw = elem.get(name)
    if raw is None or raw == "":
        return default
    if "%" in raw:
        raise SvgStraightenError(f"暂不支持百分比坐标: {name}={raw}")
    try:
        return float(raw)
    except ValueError as exc:
        raise SvgStraightenError(f"无法解析 {name}={raw}") from exc


def drop_transform(elem: ET.Element) -> None:
    if "transform" in elem.attrib:
        del elem.attrib["transform"]


def matrix_is_identity(m: Mat, tol: float = 1e-9) -> bool:
    return (
        abs(m.a - 1) <= tol and abs(m.b) <= tol and abs(m.c) <= tol
        and abs(m.d - 1) <= tol and abs(m.e) <= tol and abs(m.f) <= tol
    )


class Mat:
    """SVG 仿射矩阵。x' = a x + c y + e，y' = b x + d y + f。"""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a: float, b: float, c: float, d: float, e: float, f: float) -> None:
        self.a = float(a)
        self.b = float(b)
        self.c = float(c)
        self.d = float(d)
        self.e = float(e)
        self.f = float(f)

    @staticmethod
    def identity() -> "Mat":
        return Mat(1, 0, 0, 1, 0, 0)

    def __matmul__(self, other: "Mat") -> "Mat":
        # self @ other：先做 other，再做 self（与 SVG transform 列表从右往左一致）。
        o = other
        return Mat(
            self.a * o.a + self.c * o.b,
            self.b * o.a + self.d * o.b,
            self.a * o.c + self.c * o.d,
            self.b * o.c + self.d * o.d,
            self.a * o.e + self.c * o.f + self.e,
            self.b * o.e + self.d * o.f + self.f,
        )

    def apply(self, x: float, y: float) -> tuple[float, float]:
        return (
            self.a * x + self.c * y + self.e,
            self.b * x + self.d * y + self.f,
        )

    def scale(self) -> float:
        return math.hypot(self.a, self.b)

    def rotation_deg(self) -> float:
        return math.degrees(math.atan2(self.b, self.a))

    def det(self) -> float:
        return self.a * self.d - self.c * self.b

    def linear_is_similarity(self, tol: float = 1e-4) -> bool:
        col1 = math.hypot(self.a, self.b)
        col2 = math.hypot(self.c, self.d)
        if col1 < 1e-9 or col2 < 1e-9:
            return False
        dot = self.a * self.c + self.b * self.d
        det = self.det()
        return (
            abs(dot) <= tol * col1 * col2
            and abs(col1 - col2) <= tol * max(col1, col2)
            and det > 0
        )


def translate(tx: float, ty: float = 0.0) -> Mat:
    return Mat(1, 0, 0, 1, tx, ty)


def scale_mat(sx: float, sy: float | None = None) -> Mat:
    if sy is None:
        sy = sx
    return Mat(sx, 0, 0, sy, 0, 0)


def rotate_deg(deg: float, cx: float = 0.0, cy: float = 0.0) -> Mat:
    r = math.radians(deg)
    co, si = math.cos(r), math.sin(r)
    rot = Mat(co, si, -si, co, 0, 0)
    if cx or cy:
        return translate(cx, cy) @ rot @ translate(-cx, -cy)
    return rot


def parse_transform(text: str | None) -> Mat:
    if not text or not text.strip():
        return Mat.identity()
    m = Mat.identity()
    found = False
    for name, body in _TF.findall(text):
        found = True
        vals = [float(v) for v in _NUM.findall(body)]
        if name == "matrix":
            if len(vals) != 6:
                raise SvgStraightenError(f"matrix 需要 6 个数: {body}")
            part = Mat(*vals)
        elif name == "translate":
            if not vals or len(vals) > 2:
                raise SvgStraightenError(f"translate 参数无效: {body}")
            part = translate(vals[0], vals[1] if len(vals) == 2 else 0.0)
        elif name == "scale":
            if not vals or len(vals) > 2:
                raise SvgStraightenError(f"scale 参数无效: {body}")
            part = scale_mat(vals[0], vals[1] if len(vals) == 2 else None)
        elif name == "rotate":
            if len(vals) not in (1, 3):
                raise SvgStraightenError(f"rotate 参数无效: {body}")
            if len(vals) == 1:
                part = rotate_deg(vals[0])
            else:
                part = rotate_deg(vals[0], vals[1], vals[2])
        elif name == "skewX":
            if len(vals) != 1:
                raise SvgStraightenError(f"skewX 参数无效: {body}")
            part = Mat(1, 0, math.tan(math.radians(vals[0])), 1, 0, 0)
        else:
            if len(vals) != 1:
                raise SvgStraightenError(f"skewY 参数无效: {body}")
            part = Mat(1, math.tan(math.radians(vals[0])), 0, 1, 0, 0)
        m = m @ part
    if not found and text.strip():
        raise SvgStraightenError(f"无法解析 transform: {text}")
    return m


def matrix_attr(m: Mat) -> str:
    return "matrix({})".format(" ".join(fmt(v, 6) for v in (m.a, m.b, m.c, m.d, m.e, m.f)))


def snap_matrix_rotation(m: Mat, limit_deg: float) -> Mat:
    """把矩阵的 x 轴方向吸到最近的 90° 倍数。limit_deg < 0 表示不吸。"""
    if limit_deg < 0:
        return m
    sx = math.hypot(m.a, m.b)
    sy = math.hypot(m.c, m.d)
    if sx < 1e-9 or sy < 1e-9:
        return m
    rot = m.rotation_deg()
    nearest = round(rot / 90.0) * 90.0
    if abs(wrap180(rot - nearest)) > limit_deg:
        return m
    if m.det() < 0:
        sy = -sy
    r = math.radians(nearest)
    co, si = math.cos(r), math.sin(r)
    return Mat(co * sx, si * sx, -si * sy, co * sy, m.e, m.f)


def deskew_matrix(alpha_deg: float, gamma_deg: float, cx: float, cy: float) -> Mat:
    """先把主导轴 alpha 转到水平，再把与它成 gamma 角的轴转到竖直。

    gamma = 90 时就是绕 (cx, cy) 旋转 -alpha。gamma 偏离 90 时补一次剪切，
    让两条导线轴重新垂直；水平方向 (1, 0) 在剪切下保持不动。
    """
    rot = rotate_deg(-alpha_deg)
    if abs(gamma_deg - 90.0) < 1e-6:
        shear = Mat.identity()
    else:
        g = math.radians(gamma_deg)
        sn = math.sin(g)
        if abs(sn) < 1e-4:
            shear = Mat.identity()
        else:
            shear = Mat(1, 0, -math.cos(g) / sn, 1.0 / sn, 0, 0)
    return translate(cx, cy) @ shear @ rot @ translate(-cx, -cy)


def _nums(text: str) -> list[float]:
    return [float(m.group()) for m in _NUM.finditer(text)]


def tokenize_path(d: str) -> list[str | float]:
    out: list[str | float] = []
    i, n = 0, len(d)
    while i < n:
        c = d[i]
        if c.isalpha():
            out.append(c)
            i += 1
            continue
        if c in " \t\r\n,":
            i += 1
            continue
        m = _NUM.match(d, i)
        if not m:
            raise SvgStraightenError(f"路径数据无法解析: {d[i:i+16]!r}")
        out.append(float(m.group()))
        i = m.end()
    return out


def parse_path(d: str) -> list[tuple]:
    """解析为绝对坐标命令：M/L/C/Q/A/Z。平滑曲线会展开成 C/Q。"""
    if not d or not d.strip():
        return []
    tokens = tokenize_path(d)
    cmds: list[tuple] = []
    cx = cy = 0.0
    sx = sy = 0.0
    prev_cx = prev_cy = 0.0
    prev_op = ""
    i = 0
    op: str | None = None
    while i < len(tokens):
        tok = tokens[i]
        if isinstance(tok, str):
            op = tok
            i += 1
        elif op is None:
            raise SvgStraightenError("路径以数字开头")
        assert op is not None
        up = op.upper()
        rel = op.islower()
        if up not in _PATH_ARITY:
            raise SvgStraightenError(f"不支持的路径命令 {op}")
        if up == "Z":
            cmds.append(("Z",))
            cx, cy = sx, sy
            prev_op = "Z"
            op = None
            continue
        arity = _PATH_ARITY[up]
        if i + arity > len(tokens) or any(isinstance(tokens[i + k], str) for k in range(arity)):
            raise SvgStraightenError(f"路径命令 {op} 参数不足")
        nums = [float(v) for v in tokens[i:i + arity]]
        i += arity
        if up == "M":
            x, y = nums
            if rel:
                x += cx
                y += cy
            cmds.append(("M", x, y))
            cx, cy = sx, sy = x, y
            prev_op = "M"
            op = "l" if rel else "L"
        elif up == "L":
            x, y = nums
            if rel:
                x += cx
                y += cy
            cmds.append(("L", x, y))
            cx, cy = x, y
            prev_op = "L"
            op = "l" if rel else "L"
        elif up == "H":
            x = nums[0] + (cx if rel else 0.0)
            cmds.append(("L", x, cy))
            cx = x
            prev_op = "L"
            op = "h" if rel else "H"
        elif up == "V":
            y = nums[0] + (cy if rel else 0.0)
            cmds.append(("L", cx, y))
            cy = y
            prev_op = "L"
            op = "v" if rel else "V"
        elif up == "C":
            x1, y1, x2, y2, x, y = nums
            if rel:
                x1 += cx
                y1 += cy
                x2 += cx
                y2 += cy
                x += cx
                y += cy
            cmds.append(("C", x1, y1, x2, y2, x, y))
            prev_cx, prev_cy = x2, y2
            cx, cy = x, y
            prev_op = "C"
            op = "c" if rel else "C"
        elif up == "S":
            x2, y2, x, y = nums
            if rel:
                x2 += cx
                y2 += cy
                x += cx
                y += cy
            if prev_op in ("C", "S"):
                rx, ry = 2 * cx - prev_cx, 2 * cy - prev_cy
            else:
                rx, ry = cx, cy
            cmds.append(("C", rx, ry, x2, y2, x, y))
            prev_cx, prev_cy = x2, y2
            cx, cy = x, y
            prev_op = "S"
            op = "s" if rel else "S"
        elif up == "Q":
            x1, y1, x, y = nums
            if rel:
                x1 += cx
                y1 += cy
                x += cx
                y += cy
            cmds.append(("Q", x1, y1, x, y))
            prev_cx, prev_cy = x1, y1
            cx, cy = x, y
            prev_op = "Q"
            op = "q" if rel else "Q"
        elif up == "T":
            x, y = nums
            if rel:
                x += cx
                y += cy
            if prev_op in ("Q", "T"):
                qx, qy = 2 * cx - prev_cx, 2 * cy - prev_cy
            else:
                qx, qy = cx, cy
            cmds.append(("Q", qx, qy, x, y))
            prev_cx, prev_cy = qx, qy
            cx, cy = x, y
            prev_op = "T"
            op = "t" if rel else "T"
        else:
            rx, ry, rot, large, sweep, x, y = nums
            if rel:
                x += cx
                y += cy
            cmds.append((
                "A", abs(rx), abs(ry), rot,
                1 if abs(large) > 0.5 else 0,
                1 if abs(sweep) > 0.5 else 0,
                x, y,
            ))
            cx, cy = x, y
            prev_op = "A"
            op = "a" if rel else "A"
    return cmds


def arc_points(
    x1: float, y1: float, rx: float, ry: float, phi_deg: float,
    large: int, sweep: int, x2: float, y2: float, n: int = 12,
) -> list[tuple[float, float]]:
    """按 SVG 端点参数把椭圆弧采样成折线（含终点，不含起点）。"""
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9 or math.hypot(x2 - x1, y2 - y1) < 1e-9:
        return [(x2, y2)]
    phi = math.radians(phi_deg)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx = (x1 - x2) / 2.0
    dy = (y1 - y2) / 2.0
    x1p = cos_p * dx + sin_p * dy
    y1p = -sin_p * dx + cos_p * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        scale = math.sqrt(lam)
        rx *= scale
        ry *= scale
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = math.sqrt(max(0.0, num / den)) if den > 0 else 0.0
    if bool(large) == bool(sweep):
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    def ang(ux: float, uy: float, vx: float, vy: float) -> float:
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)

    theta1 = ang(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    delta = ang(
        (x1p - cxp) / rx, (y1p - cyp) / ry,
        (-x1p - cxp) / rx, (-y1p - cyp) / ry,
    )
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    pts = []
    steps = max(2, n)
    for i in range(1, steps + 1):
        t = theta1 + delta * (i / steps)
        cos_t, sin_t = math.cos(t), math.sin(t)
        x = cx + rx * cos_t * cos_p - ry * sin_t * sin_p
        y = cy + rx * cos_t * sin_p + ry * sin_t * cos_p
        pts.append((x, y))
    pts[-1] = (x2, y2)
    return pts


def transform_path_cmds(cmds: list[tuple], matrix: Mat) -> list[tuple]:
    """把绝对路径变到另一个坐标系。相似变换保留 A，其余弧采样成 L。"""
    out: list[tuple] = []
    cx = cy = 0.0
    sx = sy = 0.0
    sim = matrix.linear_is_similarity()
    det = matrix.det()
    for cmd in cmds:
        op = cmd[0]
        if op == "M":
            x, y = matrix.apply(cmd[1], cmd[2])
            out.append(("M", x, y))
            cx, cy = cmd[1], cmd[2]
            sx, sy = cx, cy
        elif op == "L":
            x, y = matrix.apply(cmd[1], cmd[2])
            out.append(("L", x, y, False))
            cx, cy = cmd[1], cmd[2]
        elif op == "C":
            x1, y1 = matrix.apply(cmd[1], cmd[2])
            x2, y2 = matrix.apply(cmd[3], cmd[4])
            x, y = matrix.apply(cmd[5], cmd[6])
            out.append(("C", x1, y1, x2, y2, x, y))
            cx, cy = cmd[5], cmd[6]
        elif op == "Q":
            x1, y1 = matrix.apply(cmd[1], cmd[2])
            x, y = matrix.apply(cmd[3], cmd[4])
            out.append(("Q", x1, y1, x, y))
            cx, cy = cmd[3], cmd[4]
        elif op == "A":
            rx, ry, rot, large, sweep, x, y = cmd[1:]
            if sim:
                end = matrix.apply(x, y)
                sweep2 = sweep if det > 0 else 1 - sweep
                out.append((
                    "A", rx * matrix.scale(), ry * matrix.scale(),
                    rot + matrix.rotation_deg(), large, sweep2, end[0], end[1],
                ))
            else:
                for px, py in arc_points(cx, cy, rx, ry, rot, large, sweep, x, y):
                    X, Y = matrix.apply(px, py)
                    out.append(("L", X, Y, True))
            cx, cy = x, y
        elif op == "Z":
            out.append(("Z",))
            cx, cy = sx, sy
        else:
            raise SvgStraightenError(f"内部路径命令未处理: {op}")
    return out


@dataclass
class Pt:
    x: float
    y: float
    wx: float = 0.0
    wy: float = 0.0
    ox: float = 0.0
    oy: float = 0.0
    sx: float = 0.0
    sy: float = 0.0


@dataclass
class Ctrl:
    x: float
    y: float
    follow: int
    sx: float = 0.0
    sy: float = 0.0


@dataclass
class Seg:
    a: int
    b: int
    rect: bool = False
    decorative: bool = False


@dataclass
class Orient:
    alpha: float
    gamma: float
    confidence: float
    reason: str
    voted: int
    raw_alpha: float
    raw_gamma: float
    theta: float


def _line_mean(samples: list[tuple[float, float]], target: float) -> float:
    s = c = 0.0
    for ang, w in samples:
        d = axis_dist(ang, target)
        kw = math.exp(-(d * d) / (2 * _SIGMA * _SIGMA))
        rad = math.radians(ang * 2.0)
        s += w * kw * math.sin(rad)
        c += w * kw * math.cos(rad)
    if abs(s) < 1e-12 and abs(c) < 1e-12:
        return target
    mean = math.degrees(math.atan2(s, c)) / 2.0
    best, best_d = mean, abs(wrap180(mean - target))
    for alt in (mean - 180.0, mean + 180.0):
        dist = abs(wrap180(alt - target))
        if dist < best_d:
            best, best_d = alt, dist
    return best


def _near(angle: float, target: float) -> float:
    best, best_d = angle, abs(wrap180(angle - target))
    for alt in (angle - 180.0, angle + 180.0):
        dist = abs(wrap180(alt - target))
        if dist < best_d:
            best, best_d = alt, dist
    return best


def estimate_orientation(
    votes: list[tuple[float, float]],
    *,
    max_rotate: float,
    max_shear: float,
    min_confidence: float,
    allow_shear: bool,
) -> Orient:
    """votes: (线段角_度, 长度)。返回要消掉的水平轴角 alpha，以及两轴夹角 gamma。"""
    empty = Orient(0.0, 90.0, 0.0, "no-geometry", len(votes), 0.0, 90.0, 0.0)
    if len(votes) < 2:
        return empty
    total = sum(w for _, w in votes)
    if total <= 0:
        return empty

    step = 0.1
    window = max_rotate + 8.0
    nstep = int(round(window / step))
    best_th, best_s = 0.0, -1.0
    for i in range(-nstep, nstep + 1):
        th = i * step
        score = 0.0
        for ang, w in votes:
            d = dist_to_hv(ang - th)
            score += w * math.exp(-(d * d) / (2 * _SIGMA * _SIGMA))
        if score > best_s + 1e-6 or (
            abs(score - best_s) <= 1e-6 and abs(th) < abs(best_th) - 1e-9
        ):
            best_s = score
            best_th = th

    inl = sum(w for ang, w in votes if dist_to_hv(ang - best_th) <= 12.0)
    conf = inl / total

    horiz: list[tuple[float, float]] = []
    vert: list[tuple[float, float]] = []
    for ang, w in votes:
        dh = axis_dist(ang, best_th)
        dv = axis_dist(ang, best_th + 90.0)
        if dh <= dv and dh <= 15.0:
            horiz.append((ang, w))
        elif dv < dh and dv <= 15.0:
            vert.append((ang, w))
    hw = sum(w for _, w in horiz)
    vw = sum(w for _, w in vert)

    if horiz:
        alpha_h = _line_mean(horiz, best_th)
    else:
        alpha_h = best_th
    if vert:
        beta = _line_mean(vert, best_th + 90.0)
    else:
        beta = best_th + 90.0

    # 水平簇够长时，旋转角以它为准；只有竖线时才用竖线反推。
    # 剪切角必须相对同一个 alpha，否则竖线会被转到错误的方向。
    if horiz and (not vert or hw >= 0.12 * (hw + vw)):
        raw_alpha = alpha_h
    elif vert:
        raw_alpha = beta - 90.0
    else:
        raw_alpha = best_th
    raw_alpha = _near(raw_alpha, best_th)
    raw_gamma = 90.0
    if (
        allow_shear and horiz and vert
        and hw >= 0.12 * (hw + vw) and vw >= 0.12 * (hw + vw)
    ):
        gamma = wrap180(beta - raw_alpha)
        if gamma <= 0.0:
            gamma += 180.0
        if abs(gamma - 90.0) <= max_shear:
            raw_gamma = gamma

    reason = "ok"
    alpha, gamma = raw_alpha, raw_gamma
    # 置信度优先：斜线堆在搜索窗口边缘时，不能提示用户去加大旋转上限。
    if conf < min_confidence or (not horiz and not vert):
        reason = "low-confidence"
        alpha, gamma = 0.0, 90.0
    elif abs(best_th) > max_rotate + 1e-6 or abs(raw_alpha) > max_rotate + 1.0:
        reason = "angle-out-of-range"
        alpha, gamma = 0.0, 90.0
    return Orient(alpha, gamma, conf, reason, len(votes), raw_alpha, raw_gamma, best_th)


class UnionFind:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))
        self.r = [0] * n

    def find(self, x: int) -> int:
        p = self.p
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.r[ra] < self.r[rb]:
            ra, rb = rb, ra
        self.p[rb] = ra
        if self.r[ra] == self.r[rb]:
            self.r[ra] += 1


def _measure(points: list[Pt], a: int, b: int) -> tuple[float, float]:
    dx = points[b].x - points[a].x
    dy = points[b].y - points[a].y
    return math.hypot(dx, dy), math.degrees(math.atan2(dy, dx))


def snap_points(
    points: list[Pt],
    segs: list[Seg],
    *,
    snap_deg: float,
    rect_limit: float,
    join_tol: float,
    attach_tol: float,
) -> int:
    """把靠近坐标轴的线段吸到水平或竖直。斜线不加约束。"""
    n = len(points)
    if n == 0 or snap_deg < 0:
        return 0
    ux, uy = UnionFind(n), UnionFind(n)
    if join_tol > 0:
        cell = join_tol
        buckets: dict[tuple[int, int], list[int]] = {}
        for i, p in enumerate(points):
            buckets.setdefault((math.floor(p.x / cell), math.floor(p.y / cell)), []).append(i)
        for i, p in enumerate(points):
            ix, iy = math.floor(p.x / cell), math.floor(p.y / cell)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in buckets.get((ix + dx, iy + dy), ()):
                        if j <= i:
                            continue
                        if math.hypot(points[j].x - p.x, points[j].y - p.y) <= join_tol:
                            ux.union(i, j)
                            uy.union(i, j)

    prepared: list[tuple[int, int, float, bool]] = []
    attachable: set[int] = set()
    for seg in segs:
        if seg.decorative:
            continue
        length, ang = _measure(points, seg.a, seg.b)
        if length < 1e-6:
            continue
        limit = rect_limit if seg.rect else snap_deg
        if dist_to_hv(ang) > limit:
            continue
        horizontal = deviation_from_horizontal(ang) <= 45.0
        prepared.append((seg.a, seg.b, length, horizontal))
        attachable.add(seg.a)
        attachable.add(seg.b)

    for a, b, length, horizontal in prepared:
        if horizontal:
            uy.union(a, b)
            points[a].wy += length
            points[b].wy += length
        else:
            ux.union(a, b)
            points[a].wx += length
            points[b].wx += length

    if attach_tol > 0 and attachable:
        for a, b, length, horizontal in prepared:
            pa, pb = points[a], points[b]
            dx, dy = pb.x - pa.x, pb.y - pa.y
            ell = dx * dx + dy * dy
            if ell < 1e-12:
                continue
            for i in attachable:
                if i == a or i == b:
                    continue
                p = points[i]
                t = ((p.x - pa.x) * dx + (p.y - pa.y) * dy) / ell
                if t < 0.0 or t > 1.0:
                    continue
                qx = pa.x + t * dx
                qy = pa.y + t * dy
                if math.hypot(p.x - qx, p.y - qy) > attach_tol:
                    continue
                # 贴在已吸正的边上的端点跟着走，但不把这条边拉偏。
                if horizontal:
                    uy.union(i, a)
                    points[i].wy += length * 0.25
                else:
                    ux.union(i, a)
                    points[i].wx += length * 0.25

    def solve(uf: UnionFind, weight: str, coord: str) -> None:
        groups: dict[int, list[int]] = {}
        for i in range(n):
            groups.setdefault(uf.find(i), []).append(i)
        for members in groups.values():
            wsum = sum(getattr(points[i], weight) for i in members)
            if wsum <= 0:
                if len(members) == 1:
                    continue
                val = sum(getattr(points[i], coord) for i in members) / len(members)
            else:
                val = sum(
                    getattr(points[i], coord) * getattr(points[i], weight) for i in members
                ) / wsum
            for i in members:
                setattr(points[i], coord, val)

    solve(ux, "wx", "x")
    solve(uy, "wy", "y")
    return len(prepared)


@dataclass
class LineShape:
    elem: ET.Element
    a: int
    b: int


@dataclass
class PolyShape:
    elem: ET.Element
    idxs: list[int]


@dataclass
class RectShape:
    elem: ET.Element
    idxs: list[int]
    rx: float | None
    ry: float | None


@dataclass
class PathShape:
    elem: ET.Element
    ops: list[tuple]
    arcs: list[dict] = field(default_factory=list)


@dataclass
class CircleShape:
    elem: ET.Element
    kind: str
    cx: float
    cy: float
    rx: float
    ry: float


@dataclass
class TextShape:
    elem: ET.Element
    parent_m: Mat


@dataclass
class UseShape:
    elem: ET.Element
    parent_m: Mat
    x: float
    y: float


@dataclass
class ImageShape:
    elem: ET.Element
    parent_m: Mat
    x: float
    y: float
    w: float
    h: float


def _add_point(points: list[Pt], x: float, y: float) -> int:
    points.append(Pt(x, y))
    return len(points) - 1


def _parse_points_attr(text: str | None) -> list[tuple[float, float]]:
    if not text:
        return []
    nums = _nums(text)
    if len(nums) % 2:
        nums = nums[:-1]
    return list(zip(nums[0::2], nums[1::2]))


def _coord_list(elem: ET.Element, name: str) -> list[float]:
    raw = elem.get(name)
    if raw is None or raw == "":
        return []
    if "%" in raw:
        raise SvgStraightenError(f"暂不支持百分比坐标: {name}={raw}")
    return _nums(raw)


def _append_seg(segs: list[Seg], a: int, b: int, points: list[Pt], *, rect: bool = False, decorative: bool = False) -> None:
    if a == b:
        return
    if math.hypot(points[b].x - points[a].x, points[b].y - points[a].y) < 1e-9:
        return
    segs.append(Seg(a, b, rect=rect, decorative=decorative))


def _load_path_ops(
    cmds: list[tuple], points: list[Pt], segs: list[Seg], ctrls: list[Ctrl],
) -> tuple[list[tuple], list[dict]]:
    ops: list[tuple] = []
    arcs: list[dict] = []
    cx_i: int | None = None
    start_i: int | None = None
    for cmd in cmds:
        op = cmd[0]
        if op == "M":
            idx = _add_point(points, cmd[1], cmd[2])
            ops.append(("M", idx))
            cx_i = start_i = idx
        elif op == "L":
            idx = _add_point(points, cmd[1], cmd[2])
            decorative = bool(cmd[3]) if len(cmd) > 3 else False
            if cx_i is not None:
                _append_seg(segs, cx_i, idx, points, decorative=decorative)
            ops.append(("L", idx))
            cx_i = idx
        elif op == "C":
            if cx_i is None:
                continue
            end = _add_point(points, cmd[5], cmd[6])
            c1 = Ctrl(cmd[1], cmd[2], cx_i)
            c2 = Ctrl(cmd[3], cmd[4], end)
            ctrls.append(c1)
            ctrls.append(c2)
            ops.append(("C", c1, c2, end))
            cx_i = end
        elif op == "Q":
            if cx_i is None:
                continue
            end = _add_point(points, cmd[3], cmd[4])
            c1 = Ctrl(cmd[1], cmd[2], cx_i)
            ctrls.append(c1)
            ops.append(("Q", c1, end))
            cx_i = end
        elif op == "A":
            if cx_i is None:
                continue
            end = _add_point(points, cmd[6], cmd[7])
            rec = {
                "start": cx_i,
                "end": end,
                "rx": cmd[1],
                "ry": cmd[2],
                "rot": cmd[3],
                "large": cmd[4],
                "sweep": cmd[5],
            }
            arcs.append(rec)
            ops.append(("A", rec))
            cx_i = end
        elif op == "Z":
            if cx_i is not None and start_i is not None and cx_i != start_i:
                _append_seg(segs, cx_i, start_i, points)
            ops.append(("Z",))
            cx_i = start_i
    return ops, arcs


def _text_bake_limit(alpha: float, gamma: float) -> float:
    return max(6.0, abs(alpha) + abs(gamma - 90.0) + 2.5)


def _rect_axis_limit(alpha: float, gamma: float, snap_deg: float, allow_snap: bool) -> float:
    if not allow_snap:
        return -1.0
    return max(snap_deg, abs(alpha) + abs(gamma - 90.0) + 2.5)


@dataclass
class Model:
    points: list[Pt]
    ctrls: list[Ctrl]
    segs: list[Seg]
    lines: list[LineShape]
    polys: list[PolyShape]
    rects: list[RectShape]
    paths: list[PathShape]
    circles: list[CircleShape]
    texts: list[TextShape]
    uses: list[UseShape]
    images: list[ImageShape]
    groups: list[ET.Element]


def _walk(elem: ET.Element, parent_m: Mat, model: Model) -> None:
    tag = local(elem.tag)
    if tag in _SKIP_SUBTREE or tag.startswith("fe"):
        return
    own = parse_transform(elem.get("transform"))
    acc = parent_m @ own
    if tag == "svg":
        # 嵌套 svg 自带视口，整块跟着外层变换走，不再拆里面的坐标。
        model.uses.append(UseShape(elem, parent_m, 0.0, 0.0))
        return
    if tag in _GROUP or (tag not in _LEAVES and len(list(elem)) > 0 and tag != "text"):
        for child in list(elem):
            _walk(child, acc, model)
        model.groups.append(elem)
        return
    if tag == "line":
        a = _add_point(model.points, *acc.apply(fattr(elem, "x1"), fattr(elem, "y1")))
        b = _add_point(model.points, *acc.apply(fattr(elem, "x2"), fattr(elem, "y2")))
        _append_seg(model.segs, a, b, model.points)
        model.lines.append(LineShape(elem, a, b))
        return
    if tag in ("polyline", "polygon"):
        pts = _parse_points_attr(elem.get("points"))
        idxs = [_add_point(model.points, *acc.apply(x, y)) for x, y in pts]
        for i in range(len(idxs) - 1):
            _append_seg(model.segs, idxs[i], idxs[i + 1], model.points)
        if tag == "polygon" and len(idxs) >= 2:
            _append_seg(model.segs, idxs[-1], idxs[0], model.points)
        model.polys.append(PolyShape(elem, idxs))
        return
    if tag == "rect":
        x, y = fattr(elem, "x"), fattr(elem, "y")
        w, h = fattr(elem, "width"), fattr(elem, "height")
        if w < 0:
            x, w = x + w, -w
        if h < 0:
            y, h = y + h, -h
        if w < 1e-6 or h < 1e-6:
            return
        corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        idxs = [_add_point(model.points, *acc.apply(px, py)) for px, py in corners]
        # 用户坐标系里已经贴轴的 rect 是模型用矩形原语画的，不参与估角
        # （它的边被原语锁在图像坐标轴上，不能代表拍摄倾角）。
        force = True
        edge_at: list[int] = []
        for i in range(4):
            a, b = idxs[i], idxs[(i + 1) % 4]
            length, ang = _measure(model.points, a, b)
            if length < 1e-6 or dist_to_hv(ang) > 3.0:
                force = False
            before = len(model.segs)
            _append_seg(model.segs, a, b, model.points, rect=False)
            if len(model.segs) > before:
                edge_at.append(len(model.segs) - 1)
        for eid in edge_at:
            model.segs[eid].rect = force
        rx = elem.get("rx")
        ry = elem.get("ry")
        model.rects.append(RectShape(
            elem, idxs,
            float(rx) if rx not in (None, "") else None,
            float(ry) if ry not in (None, "") else None,
        ))
        return
    if tag == "path":
        user_cmds = transform_path_cmds(parse_path(elem.get("d") or ""), acc)
        ops, arcs = _load_path_ops(user_cmds, model.points, model.segs, model.ctrls)
        model.paths.append(PathShape(elem, ops, arcs))
        return
    if tag in ("circle", "ellipse"):
        if tag == "circle":
            r = fattr(elem, "r")
            rx = ry = r
        else:
            rx, ry = fattr(elem, "rx"), fattr(elem, "ry")
        cx, cy = acc.apply(fattr(elem, "cx"), fattr(elem, "cy"))
        if acc.linear_is_similarity():
            s = acc.scale()
            rx, ry = rx * s, ry * s
        model.circles.append(CircleShape(elem, tag, cx, cy, rx, ry))
        return
    if tag in ("text", "tspan"):
        model.texts.append(TextShape(elem, parent_m))
        # tspan 的坐标由文本处理函数顺着父矩阵走，这里不再单独递归。
        return
    if tag == "use":
        model.uses.append(UseShape(elem, parent_m, fattr(elem, "x"), fattr(elem, "y")))
        return
    if tag == "image":
        model.images.append(ImageShape(
            elem, parent_m, fattr(elem, "x"), fattr(elem, "y"),
            fattr(elem, "width"), fattr(elem, "height"),
        ))
        return
    # 不认识的叶子：父级 transform 清掉之后，把已有变换留在自己身上。
    # 纯旋转的行列式也是 1，不能靠 det 判断父级有没有变换。
    if elem.get("transform") or not matrix_is_identity(parent_m):
        model.uses.append(UseShape(elem, parent_m, 0.0, 0.0))


def _parse_viewbox(root: ET.Element) -> tuple[float, float, float, float] | None:
    raw = root.get("viewBox")
    if not raw:
        return None
    nums = _nums(raw)
    if len(nums) != 4 or nums[2] == 0 or nums[3] == 0:
        return None
    return nums[0], nums[1], nums[2], nums[3]


def _parse_px(raw: str | None) -> float | None:
    if raw is None:
        return None
    m = _LEN.match(raw)
    if not m:
        return None
    return float(m.group(1))


def _diag(vb: tuple[float, float, float, float] | None, points: list[Pt]) -> float:
    if vb is not None:
        return math.hypot(vb[2], vb[3])
    if not points:
        return 1000.0
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    return max(math.hypot(max(xs) - min(xs), max(ys) - min(ys)), 1.0)


def _placement_changed(old: Mat, new: Mat) -> bool:
    if abs(wrap180(old.rotation_deg() - new.rotation_deg())) > 0.2:
        return True
    if math.hypot(old.e - new.e, new.f - old.f) > 0.05:
        return True
    if abs(math.hypot(old.c, old.d) - math.hypot(new.c, new.d)) > 0.02:
        return True
    return False


def _write_points_attr(idxs: list[int], points: list[Pt]) -> str:
    return " ".join(f"{fmt(points[i].x)},{fmt(points[i].y)}" for i in idxs)


def _axis_aligned_box(idxs: list[int], points: list[Pt], tol: float = 0.05) -> tuple[float, float, float, float] | None:
    if len(idxs) < 4:
        return None
    xs = [points[i].x for i in idxs]
    ys = [points[i].y for i in idxs]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    if maxx - minx < tol or maxy - miny < tol:
        return None
    for i in idxs:
        px, py = points[i].x, points[i].y
        near_x = abs(px - minx) <= tol or abs(px - maxx) <= tol
        near_y = abs(py - miny) <= tol or abs(py - maxy) <= tol
        if not (near_x and near_y):
            return None
    return minx, miny, maxx - minx, maxy - miny


def _replace(parent: dict[ET.Element, ET.Element], old: ET.Element, new: ET.Element) -> None:
    owner = parent[old]
    idx = list(owner).index(old)
    new.tail = old.tail
    owner.insert(idx, new)
    owner.remove(old)


def _copy_presentational(src: ET.Element, dst: ET.Element, skip: set[str]) -> None:
    for key, val in src.attrib.items():
        if key in skip or local(key) in skip:
            continue
        dst.set(key, val)


def _serialize_path(ops: list[tuple], points: list[Pt]) -> str:
    chunks: list[str] = []
    for op in ops:
        kind = op[0]
        if kind == "M":
            p = points[op[1]]
            chunks.append(f"M {fmt(p.x)} {fmt(p.y)}")
        elif kind == "L":
            p = points[op[1]]
            chunks.append(f"L {fmt(p.x)} {fmt(p.y)}")
        elif kind == "C":
            c1, c2, idx = op[1], op[2], op[3]
            p = points[idx]
            chunks.append(
                f"C {fmt(c1.x)} {fmt(c1.y)} {fmt(c2.x)} {fmt(c2.y)} {fmt(p.x)} {fmt(p.y)}"
            )
        elif kind == "Q":
            c1, idx = op[1], op[2]
            p = points[idx]
            chunks.append(f"Q {fmt(c1.x)} {fmt(c1.y)} {fmt(p.x)} {fmt(p.y)}")
        elif kind == "A":
            rec = op[1]
            p = points[rec["end"]]
            chunks.append(
                "A {rx} {ry} {rot} {large} {sweep} {x} {y}".format(
                    rx=fmt(rec["rx"]), ry=fmt(rec["ry"]), rot=fmt(rec["rot"], 4),
                    large=int(rec["large"]), sweep=int(rec["sweep"]),
                    x=fmt(p.x), y=fmt(p.y),
                )
            )
        elif kind == "Z":
            chunks.append("Z")
    return " ".join(chunks)


def _bake_text_positions(elem: ET.Element, matrix: Mat) -> None:
    xs = _coord_list(elem, "x")
    ys = _coord_list(elem, "y")
    if xs or ys:
        if not xs:
            xs = [0.0]
        if not ys:
            ys = [0.0]
        n = max(len(xs), len(ys))
        while len(xs) < n:
            xs.append(xs[-1])
        while len(ys) < n:
            ys.append(ys[-1])
        nx, ny = [], []
        for x, y in zip(xs, ys):
            X, Y = matrix.apply(x, y)
            nx.append(fmt(X))
            ny.append(fmt(Y))
        elem.set("x", " ".join(nx))
        elem.set("y", " ".join(ny))
    drop_transform(elem)
    for child in list(elem):
        if local(child.tag) != "tspan":
            continue
        own = parse_transform(child.get("transform"))
        _bake_text_positions(child, matrix @ own)


def _expand_arcs_if_needed(model: Model, matrix: Mat) -> None:
    if matrix.linear_is_similarity():
        det = matrix.det()
        rot = matrix.rotation_deg()
        scale = matrix.scale()
        for path in model.paths:
            for rec in path.arcs:
                rec["rx"] *= scale
                rec["ry"] *= scale
                rec["rot"] += rot
                if det < 0:
                    rec["sweep"] = 1 - int(rec["sweep"])
        return
    # 剪切不是相似变换，椭圆弧采样成折线后再和其它点一起变换。
    for path in model.paths:
        new_ops: list[tuple] = []
        for op in path.ops:
            if op[0] != "A":
                new_ops.append(op)
                continue
            rec = op[1]
            start = model.points[rec["start"]]
            samples = arc_points(
                start.x, start.y, rec["rx"], rec["ry"], rec["rot"],
                int(rec["large"]), int(rec["sweep"]),
                model.points[rec["end"]].x, model.points[rec["end"]].y,
            )
            prev = rec["start"]
            for i, (x, y) in enumerate(samples):
                if i == len(samples) - 1:
                    idx = rec["end"]
                    model.points[idx].x, model.points[idx].y = x, y
                else:
                    idx = _add_point(model.points, x, y)
                    model.points[idx].ox, model.points[idx].oy = x, y
                _append_seg(model.segs, prev, idx, model.points, decorative=True)
                new_ops.append(("L", idx))
                prev = idx
        path.ops = new_ops
        path.arcs = []


def _apply_matrix_to_geometry(model: Model, matrix: Mat) -> None:
    for p in model.points:
        p.x, p.y = matrix.apply(p.x, p.y)
    for c in model.ctrls:
        c.x, c.y = matrix.apply(c.x, c.y)
    for circle in model.circles:
        circle.cx, circle.cy = matrix.apply(circle.cx, circle.cy)


def _count_diagonals(model: Model, snap_deg: float, min_len: float) -> int:
    n = 0
    for seg in model.segs:
        if seg.rect or seg.decorative:
            continue
        length, ang = _measure(model.points, seg.a, seg.b)
        if length < min_len:
            continue
        if dist_to_hv(ang) > snap_deg:
            n += 1
    return n


def _parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    out: dict[ET.Element, ET.Element] = {}
    for parent in root.iter():
        for child in list(parent):
            out[child] = parent
    return out


def _serialize(root: ET.Element) -> str:
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    ET.register_namespace("xml", XML_NS)
    if root.tag[:1] != "{" and "xmlns" not in root.attrib:
        root.set("xmlns", SVG_NS)
    body = ET.tostring(root, encoding="unicode")
    if not body.endswith("\n"):
        body += "\n"
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body


def straighten_svg(
    svg: str,
    *,
    snap_deg: float = 6.0,
    max_rotate: float = 15.0,
    max_shear: float = 6.0,
    min_confidence: float = 0.4,
    join_tol: float | None = None,
    attach_tol: float | None = None,
    min_length: float | None = None,
    allow_shear: bool = True,
    allow_snap: bool = True,
) -> tuple[str, dict]:
    """返回 (svg 文本, 报告)。几何没有实质变化时返回原文本。"""
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        raise SvgStraightenError(str(exc)) from exc
    if local(root.tag) != "svg":
        raise SvgStraightenError("根节点不是 svg")

    model = Model([], [], [], [], [], [], [], [], [], [], [], [])
    root_m = parse_transform(root.get("transform"))
    for child in list(root):
        _walk(child, root_m, model)
    if root.get("transform"):
        model.groups.append(root)

    vb = _parse_viewbox(root)
    diag = _diag(vb, model.points)
    min_len = min_length if min_length is not None else max(4.0, 0.005 * diag)
    join = join_tol if join_tol is not None else min(1.0, max(0.15, 0.0004 * diag))
    attach = attach_tol if attach_tol is not None else min(2.0, max(0.3, 0.0012 * diag))

    votes: list[tuple[float, float]] = []
    for seg in model.segs:
        if seg.rect or seg.decorative:
            continue
        length, ang = _measure(model.points, seg.a, seg.b)
        if length >= min_len:
            votes.append((ang, length))
    orient = estimate_orientation(
        votes,
        max_rotate=max_rotate,
        max_shear=max_shear,
        min_confidence=min_confidence,
        allow_shear=allow_shear,
    )
    # 不到半度的估计多半是某根导线的描线抖动，转整幅图不值得，交给后面的吸附。
    alpha = 0.0 if abs(orient.alpha) < 0.5 else orient.alpha
    gamma = 90.0 if abs(orient.gamma - 90.0) < 0.5 else orient.gamma

    if vb is not None:
        cx = vb[0] + vb[2] / 2.0
        cy = vb[1] + vb[3] / 2.0
    elif model.points:
        cx = sum(p.x for p in model.points) / len(model.points)
        cy = sum(p.y for p in model.points) / len(model.points)
    else:
        cx = cy = 0.0
    deskew = deskew_matrix(alpha, gamma, cx, cy)

    for p in model.points:
        p.ox, p.oy = p.x, p.y
    _expand_arcs_if_needed(model, deskew)
    _apply_matrix_to_geometry(model, deskew)
    for p in model.points:
        p.sx, p.sy = p.x, p.y
    for c in model.ctrls:
        c.sx, c.sy = c.x, c.y

    rect_limit = _rect_axis_limit(alpha, gamma, snap_deg, allow_snap)
    wire_limit = snap_deg if allow_snap else -1.0
    snapped = 0
    if allow_snap:
        snapped = snap_points(
            model.points, model.segs,
            snap_deg=wire_limit, rect_limit=rect_limit,
            join_tol=join, attach_tol=attach,
        )
        for c in model.ctrls:
            anchor = model.points[c.follow]
            c.x = c.sx + (anchor.x - anchor.sx)
            c.y = c.sy + (anchor.y - anchor.sy)

    text_limit = _text_bake_limit(alpha, gamma)
    use_limit = rect_limit

    def text_matrix(shape: TextShape) -> tuple[Mat, Mat, bool]:
        own = parse_transform(shape.elem.get("transform"))
        old = shape.parent_m @ own
        new = deskew @ old
        upright = deviation_from_horizontal(old.rotation_deg()) <= text_limit
        return old, new, upright

    def use_matrix(shape: UseShape) -> tuple[Mat, Mat]:
        own = parse_transform(shape.elem.get("transform"))
        old = shape.parent_m @ own @ translate(shape.x, shape.y)
        new = deskew @ old
        if allow_snap:
            new = snap_matrix_rotation(new, use_limit)
        return old, new

    moved = 0.0
    for p in model.points:
        moved = max(moved, math.hypot(p.x - p.ox, p.y - p.oy))
    changed = moved >= 0.05
    if not changed:
        for shape in model.texts:
            old, new, upright = text_matrix(shape)
            if upright:
                # 位置被烘进 x/y，字形保持水平。只在锚点真的移动时才改写。
                xs, ys = _coord_list(shape.elem, "x"), _coord_list(shape.elem, "y")
                if xs or ys:
                    x = xs[0] if xs else 0.0
                    y = ys[0] if ys else 0.0
                    ax, ay = old.apply(x, y)
                    bx, by = new.apply(x, y)
                    if math.hypot(ax - bx, ay - by) >= 0.05:
                        changed = True
                        break
                    if abs(wrap180(old.rotation_deg())) > 0.2 and abs(wrap180(new.rotation_deg())) < 1.0:
                        changed = True
                        break
            elif _placement_changed(old, new):
                changed = True
                break
    if not changed:
        for shape in model.uses:
            old, new = use_matrix(shape)
            if _placement_changed(old, new):
                changed = True
                break

    diagonals = _count_diagonals(model, snap_deg, min_len)
    if changed and orient.reason == "ok" and abs(alpha) < 0.05 and abs(gamma - 90.0) < 0.05:
        reason = "snap-only"
    elif not changed and orient.reason == "ok":
        reason = "already-level"
    else:
        reason = orient.reason

    report = {
        "changed": changed,
        "reason": reason,
        "rotation_deg": -alpha if changed else 0.0,
        "shear_deg": (gamma - 90.0) if changed else 0.0,
        "confidence": orient.confidence,
        "raw_alpha": orient.raw_alpha,
        "raw_gamma": orient.raw_gamma,
        "estimated_theta": orient.theta,
        "voted": orient.voted,
        "snapped": snapped if changed else 0,
        "diagonals": diagonals,
        "min_confidence": min_confidence,
        "max_rotate": max_rotate,
        "snap_deg": snap_deg,
    }
    if not changed:
        return svg, report

    parents = _parent_map(root)
    for shape in model.lines:
        shape.elem.set("x1", fmt(model.points[shape.a].x))
        shape.elem.set("y1", fmt(model.points[shape.a].y))
        shape.elem.set("x2", fmt(model.points[shape.b].x))
        shape.elem.set("y2", fmt(model.points[shape.b].y))
        drop_transform(shape.elem)
    for shape in model.polys:
        shape.elem.set("points", _write_points_attr(shape.idxs, model.points))
        drop_transform(shape.elem)
    for shape in model.rects:
        box = _axis_aligned_box(shape.idxs, model.points)
        if box is not None:
            x, y, w, h = box
            shape.elem.set("x", fmt(x))
            shape.elem.set("y", fmt(y))
            shape.elem.set("width", fmt(w))
            shape.elem.set("height", fmt(h))
            drop_transform(shape.elem)
        else:
            poly = ET.Element(qname(shape.elem.tag, "polygon"))
            _copy_presentational(shape.elem, poly, {"x", "y", "width", "height", "rx", "ry", "transform"})
            poly.set("points", _write_points_attr(shape.idxs, model.points))
            _replace(parents, shape.elem, poly)
    for shape in model.paths:
        shape.elem.set("d", _serialize_path(shape.ops, model.points))
        drop_transform(shape.elem)
    for shape in model.circles:
        if shape.kind == "circle" or abs(shape.rx - shape.ry) < 1e-3:
            r = (shape.rx + shape.ry) / 2.0 if shape.kind != "circle" else shape.rx
            if local(shape.elem.tag) != "circle":
                # 圆化的椭圆保持原标签会丢旋转，改成 circle 更诚实；这里仍写回 ellipse 的外接情况。
                shape.elem.set("cx", fmt(shape.cx))
                shape.elem.set("cy", fmt(shape.cy))
                shape.elem.set("rx", fmt(shape.rx))
                shape.elem.set("ry", fmt(shape.ry))
            else:
                shape.elem.set("cx", fmt(shape.cx))
                shape.elem.set("cy", fmt(shape.cy))
                shape.elem.set("r", fmt(r))
        else:
            shape.elem.set("cx", fmt(shape.cx))
            shape.elem.set("cy", fmt(shape.cy))
            shape.elem.set("rx", fmt(shape.rx))
            shape.elem.set("ry", fmt(shape.ry))
        drop_transform(shape.elem)
    for shape in model.texts:
        _old, new, upright = text_matrix(shape)
        if upright:
            own = parse_transform(shape.elem.get("transform"))
            _bake_text_positions(shape.elem, deskew @ shape.parent_m @ own)
        else:
            snapped_m = snap_matrix_rotation(new, use_limit) if allow_snap else new
            shape.elem.set("transform", matrix_attr(snapped_m))
    for shape in model.uses:
        _old, new = use_matrix(shape)
        if abs(new.a - 1) < 1e-4 and abs(new.b) < 1e-4 and abs(new.c) < 1e-4 and abs(new.d - 1) < 1e-4:
            shape.elem.set("x", fmt(new.e))
            shape.elem.set("y", fmt(new.f))
            drop_transform(shape.elem)
        else:
            if "x" in shape.elem.attrib or local(shape.elem.tag) == "use":
                shape.elem.set("x", "0")
                shape.elem.set("y", "0")
            shape.elem.set("transform", matrix_attr(new))
    for shape in model.images:
        own = parse_transform(shape.elem.get("transform"))
        acc = shape.parent_m @ own
        corners = [
            acc.apply(shape.x, shape.y),
            acc.apply(shape.x + shape.w, shape.y),
            acc.apply(shape.x + shape.w, shape.y + shape.h),
            acc.apply(shape.x, shape.y + shape.h),
        ]
        mapped = [deskew.apply(x, y) for x, y in corners]
        xs = [p[0] for p in mapped]
        ys = [p[1] for p in mapped]
        axis = all(
            (abs(px - min(xs)) < 0.05 or abs(px - max(xs)) < 0.05)
            and (abs(py - min(ys)) < 0.05 or abs(py - max(ys)) < 0.05)
            for px, py in mapped
        )
        if axis and max(xs) - min(xs) > 0.05 and max(ys) - min(ys) > 0.05:
            shape.elem.set("x", fmt(min(xs)))
            shape.elem.set("y", fmt(min(ys)))
            shape.elem.set("width", fmt(max(xs) - min(xs)))
            shape.elem.set("height", fmt(max(ys) - min(ys)))
            drop_transform(shape.elem)
        else:
            origin = deskew @ acc @ translate(shape.x, shape.y)
            shape.elem.set("x", "0")
            shape.elem.set("y", "0")
            shape.elem.set("transform", matrix_attr(origin))

    for group in model.groups:
        drop_transform(group)

    xs: list[float] = []
    ys: list[float] = []
    for p in model.points:
        xs.append(p.x)
        ys.append(p.y)
    for c in model.ctrls:
        xs.append(c.x)
        ys.append(c.y)
    for circle in model.circles:
        xs.extend((circle.cx - circle.rx, circle.cx + circle.rx))
        ys.extend((circle.cy - circle.ry, circle.cy + circle.ry))
    if vb is not None:
        x0, y0, vw, vh = vb
        for px, py in ((x0, y0), (x0 + vw, y0), (x0 + vw, y0 + vh), (x0, y0 + vh)):
            X, Y = deskew.apply(px, py)
            xs.append(X)
            ys.append(Y)
    if xs and ys:
        pad = 2.0
        minx, maxx = min(xs) - pad, max(xs) + pad
        miny, maxy = min(ys) - pad, max(ys) + pad
        new_w, new_h = maxx - minx, maxy - miny
        root.set("viewBox", f"{fmt(minx)} {fmt(miny)} {fmt(new_w)} {fmt(new_h)}")
        old_w = _parse_px(root.get("width"))
        old_h = _parse_px(root.get("height"))
        if vb is not None and old_w is not None and vb[2]:
            root.set("width", fmt(old_w * (new_w / vb[2]), 2))
        if vb is not None and old_h is not None and vb[3]:
            root.set("height", fmt(old_h * (new_h / vb[3]), 2))

    bits = [f"旋转 {fmt(-alpha, 2)}°"]
    if abs(gamma - 90.0) >= 0.35:
        bits.append(f"轴夹角校正 {fmt(abs(gamma - 90.0), 2)}°")
    bits.append(f"置信度 {fmt(orient.confidence, 2)}")
    if allow_snap:
        bits.append(f"离轴≤{fmt(snap_deg, 2)}°的线段已吸到水平/竖直，更斜的导线未改走向")
    else:
        bits.append("只做了整幅变换，没有逐段吸附")
    root.insert(0, ET.Comment(" circuit-svg-trace straighten: " + "，".join(bits) + " "))
    root.set("data-straighten-rotation", fmt(-alpha, 4))
    root.set("data-straighten-shear", fmt(gamma - 90.0, 4))
    root.set("data-straighten-confidence", fmt(orient.confidence, 4))
    return _serialize(root), report


def format_report(report: dict, dest: Path | str) -> str:
    dest = str(dest)
    if report["reason"] == "no-geometry":
        return f"没有足够的直线段可估计倾角，未改 -> {dest}"
    if report["reason"] == "low-confidence":
        return (
            f"未旋转：主导方向置信度 {report['confidence']:.2f}"
            f"（低于 {report['min_confidence']:.2f}），避免把斜导线当成整幅倾角 -> {dest}"
        )
    if report["reason"] == "angle-out-of-range":
        extra = ""
        if report["changed"]:
            extra = f"近轴的 {report['snapped']} 段已吸附。"
        else:
            extra = "已保持原样。"
        return (
            f"未做整幅旋转：估计主导倾角 {report['raw_alpha']:.2f}°，超出 --max-rotate "
            f"{report['max_rotate']:.0f}°。{extra}"
            f"若确认是整幅拍摄转了这么多，再加大 --max-rotate；"
            f"这些线本来就是斜的就不必改 -> {dest}"
        )
    if report["reason"] == "snap-only":
        return (
            f"未发现整幅倾角，已把 {report['snapped']} 段离轴≤{report['snap_deg']:.0f}°"
            f"的线段吸到水平/竖直，保留斜线 {report['diagonals']} 段 -> {dest}"
        )
    if not report["changed"]:
        return f"已接近水平/竖直（置信度 {report['confidence']:.2f}），未改坐标 -> {dest}"
    shear = ""
    if abs(report["shear_deg"]) >= 0.35:
        shear = f"，轴夹角校正 {abs(report['shear_deg']):.2f}°"
    return (
        f"拉直：整体旋转 {report['rotation_deg']:.2f}°{shear}，"
        f"置信度 {report['confidence']:.2f}，"
        f"吸附 {report['snapped']} 段到水平/竖直，"
        f"保留斜线 {report['diagonals']} 段 -> {dest}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把倾斜拍摄 trace 出的电路 SVG 放平，斜导线保持斜角")
    ap.add_argument("input", help="trace 得到的 SVG")
    ap.add_argument("output", nargs="?", help="默认写到 <原名>.straight.svg")
    ap.add_argument("--in-place", action="store_true", help="覆盖输入文件")
    ap.add_argument("--snap-deg", type=float, default=6.0, help="离轴不超过该角度才吸到水平/竖直，默认 6")
    ap.add_argument("--no-snap", action="store_true", help="只做整幅旋转和剪切，不逐段吸附")
    ap.add_argument("--max-rotate", type=float, default=15.0, help="允许校正的最大拍摄倾角（度），默认 15")
    ap.add_argument("--max-shear", type=float, default=6.0, help="允许把两轴拉回直角的最大偏差（度），默认 6")
    ap.add_argument("--no-shear", action="store_true", help="只旋转，不校正轴夹角")
    ap.add_argument("--min-confidence", type=float, default=0.4, help="至少这么多长度落在主导轴附近才旋转，默认 0.4")
    ap.add_argument("--join", type=float, default=None, help="端点重合容差，默认按图幅自适应")
    ap.add_argument("--attach", type=float, default=None, help="端点贴到线段上的容差，默认按图幅自适应")
    ap.add_argument("--min-length", type=float, default=None, help="短于该长度的线段不参与估角，默认按图幅自适应")
    args = ap.parse_args(argv)

    src = Path(args.input)
    if args.in_place and args.output:
        print("不能同时指定输出路径和 --in-place", file=sys.stderr)
        return 2
    if args.in_place:
        dest = src
    elif args.output:
        dest = Path(args.output)
    else:
        dest = src.with_name(src.stem + ".straight.svg")
    try:
        text = src.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        out, report = straighten_svg(
            text,
            snap_deg=args.snap_deg,
            max_rotate=args.max_rotate,
            max_shear=args.max_shear,
            min_confidence=args.min_confidence,
            join_tol=args.join,
            attach_tol=args.attach,
            min_length=args.min_length,
            allow_shear=not args.no_shear,
            allow_snap=not args.no_snap,
        )
    except SvgStraightenError as exc:
        print(f"无法拉直 SVG: {exc}", file=sys.stderr)
        return 2
    dest.parent.mkdir(parents=True, exist_ok=True)
    if out != text or not dest.exists() or dest.resolve() != src.resolve():
        dest.write_text(out, encoding="utf-8")
    print(format_report(report, dest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
