# -*- coding: utf-8 -*-
"""电路 SVG 拉直：整幅倾角会被消掉，斜导线保持斜角。"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import straighten_svg as st  # noqa: E402


def _svg(body: str, viewbox: str = "0 0 360 260", width: str = "360", height: str = "260") -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{viewbox}" width="{width}" height="{height}">\n'
        f"{body}\n</svg>\n"
    )


def _rot(x: float, y: float, deg: float, cx: float, cy: float) -> tuple[float, float]:
    return st.rotate_deg(deg, cx, cy).apply(x, y)


def _line(x1, y1, x2, y2) -> str:
    return (
        f'<line x1="{x1:.6f}" y1="{y1:.6f}" x2="{x2:.6f}" y2="{y2:.6f}" '
        'stroke="black" fill="none"/>'
    )


def _angled(x, y, length, deg) -> str:
    r = math.radians(deg)
    return _line(x, y, x + length * math.cos(r), y + length * math.sin(r))


def _elems(svg: str, name: str) -> list[ET.Element]:
    root = ET.fromstring(svg)
    return [el for el in root.iter() if st.local(el.tag) == name]


def _line_angle(el: ET.Element) -> float:
    dx = float(el.get("x2")) - float(el.get("x1"))
    dy = float(el.get("y2")) - float(el.get("y1"))
    return math.degrees(math.atan2(dy, dx))


def _hv(el: ET.Element) -> float:
    return st.dist_to_hv(_line_angle(el))


class OrientationMathTest(unittest.TestCase):
    def test_deskew_aligns_two_axes(self) -> None:
        alpha, gamma = 6.0, 86.0
        matrix = st.deskew_matrix(alpha, gamma, 0.0, 0.0)
        hx, hy = matrix.apply(math.cos(math.radians(alpha)), math.sin(math.radians(alpha)))
        self.assertAlmostEqual(hy, 0.0, places=6)
        self.assertGreater(hx, 0.0)
        beta = alpha + gamma
        vx, vy = matrix.apply(math.cos(math.radians(beta)), math.sin(math.radians(beta)))
        self.assertAlmostEqual(vx, 0.0, places=6)
        self.assertGreater(vy, 0.0)

    def test_path_relative_and_smooth(self) -> None:
        cmds = st.parse_path("m 0 0 h 30 v 10")
        self.assertEqual(cmds, [("M", 0.0, 0.0), ("L", 30.0, 0.0), ("L", 30.0, 10.0)])
        smooth = st.parse_path("M 0 0 C 0 20 20 20 20 0 S 40 -20 40 0")
        # 反射控制点 = 2*(20,0) - (20,20) = (20,-20)
        self.assertEqual(smooth[-1][0], "C")
        self.assertAlmostEqual(smooth[-1][1], 20.0)
        self.assertAlmostEqual(smooth[-1][2], -20.0)
        self.assertAlmostEqual(smooth[-1][5], 40.0)
        self.assertAlmostEqual(smooth[-1][6], 0.0)

    def test_arc_reaches_endpoint_and_bulges(self) -> None:
        pts = st.arc_points(0, 0, 5, 5, 0, 0, 1, 10, 0, n=8)
        self.assertAlmostEqual(pts[-1][0], 10.0, places=6)
        self.assertAlmostEqual(pts[-1][1], 0.0, places=6)
        mid = pts[len(pts) // 2]
        self.assertGreater(abs(mid[1]), 3.0)
        self.assertGreater(mid[0], 1.0)
        self.assertLess(mid[0], 9.0)


class StraightenTest(unittest.TestCase):
    def test_levels_tilted_figure_and_keeps_diagonal(self) -> None:
        cx, cy = 180.0, 130.0
        tilt = 7.5
        lines = [
            (40, 60, 300, 60),
            (40, 60, 40, 210),
            (300, 60, 300, 210),
            (40, 210, 300, 210),
            (40, 140, 300, 140),
        ]
        diagonal = (70, 80, 190, 200)  # 45°
        parts = []
        for x1, y1, x2, y2 in lines:
            a, b = _rot(x1, y1, tilt, cx, cy), _rot(x2, y2, tilt, cx, cy)
            parts.append(_line(a[0], a[1], b[0], b[1]))
        a, b = _rot(*diagonal[:2], tilt, cx, cy), _rot(*diagonal[2:], tilt, cx, cy)
        parts.append(_line(a[0], a[1], b[0], b[1]))
        # 竖导线中间做一个半圆跨线，旋转后仍应接在同一条竖线上。
        hop = [(180, 60), (180, 100), (200, 100), (200, 120), (180, 120), (180, 210)]
        rh = [_rot(x, y, tilt, cx, cy) for x, y in hop]
        parts.append(
            '<path fill="none" stroke="black" d="M {0:.6f} {1:.6f} L {2:.6f} {3:.6f} '
            'C {4:.6f} {5:.6f} {6:.6f} {7:.6f} {8:.6f} {9:.6f} L {10:.6f} {11:.6f}"/>'.format(
                *[v for p in rh for v in p]
            )
        )
        tx, ty = _rot(88, 48, tilt, cx, cy)
        parts.append(f'<text x="{tx:.6f}" y="{ty:.6f}">R1</text>')
        cc = _rot(120, 140, tilt, cx, cy)
        parts.append(f'<circle cx="{cc[0]:.6f}" cy="{cc[1]:.6f}" r="5"/>')
        src = _svg("\n".join(parts))

        out, report = st.straighten_svg(src)
        self.assertTrue(report["changed"], report)
        self.assertEqual(report["reason"], "ok")
        self.assertLess(report["rotation_deg"], -6.0)
        self.assertGreater(report["rotation_deg"], -9.0)
        self.assertGreaterEqual(report["diagonals"], 1)
        self.assertNotIn("ns0:", out)
        self.assertIn("xmlns", out)

        els = _elems(out, "line")
        self.assertEqual(len(els), 6)
        for el in els[:5]:
            self.assertLess(_hv(el), 0.2, _line_angle(el))
        self.assertAlmostEqual(_hv(els[5]), 45.0, delta=0.4)
        # 端点回到旋转前的位置（绕同一个 viewBox 中心转回去）。
        got = (
            float(els[0].get("x1")), float(els[0].get("y1")),
            float(els[0].get("x2")), float(els[0].get("y2")),
        )
        for value, expect in zip(got, lines[0]):
            self.assertAlmostEqual(value, expect, delta=0.15)

        text = _elems(out, "text")[0]
        self.assertAlmostEqual(float(text.get("x")), 88.0, delta=0.2)
        self.assertAlmostEqual(float(text.get("y")), 48.0, delta=0.2)
        self.assertNotIn("transform", text.attrib)
        circle = _elems(out, "circle")[0]
        self.assertAlmostEqual(float(circle.get("cx")), 120.0, delta=0.2)
        self.assertAlmostEqual(float(circle.get("cy")), 140.0, delta=0.2)

        path = st.parse_path(_elems(out, "path")[0].get("d"))
        self.assertTrue(any(cmd[0] == "C" for cmd in path))
        xs = [cmd[1] for cmd in path if cmd[0] in ("M", "L")]
        xs += [cmd[5] for cmd in path if cmd[0] == "C"]
        self.assertTrue(xs)
        self.assertLess(max(xs) - min(xs), 0.3)
        ctrl_x = [cmd[1] for cmd in path if cmd[0] == "C"][0]
        self.assertGreater(ctrl_x, xs[0] + 10.0)

        again, report2 = st.straighten_svg(out)
        self.assertFalse(report2["changed"], report2)
        self.assertEqual(again, out)

    def test_axis_aligned_rect_stays_attached(self) -> None:
        # 导线带着拍摄倾角，电阻仍被模型写成轴对齐 rect，右端中点与导线相连。
        parts = [
            _angled(30, 40, 220, 8),
            _angled(30, 40, 130, 98),
            _angled(250, 70.9, 130, 98),
            _angled(30, 180, 220, 8),
            '<rect x="100" y="90" width="40" height="16" fill="none" stroke="black"/>',
        ]
        # 导线从矩形右边中点 (140, 98) 以 8° 画出。
        parts.append(_angled(140, 98, 90, 8))
        parts.append(_angled(70, 70, 80, 53))  # 约 45° 的斜线
        out, report = st.straighten_svg(_svg("\n".join(parts), "0 0 400 240", "400", "240"))
        self.assertTrue(report["changed"], report)
        rects = _elems(out, "rect")
        self.assertEqual(len(rects), 1, out)
        rect = rects[0]
        right = float(rect.get("x")) + float(rect.get("width"))
        top = float(rect.get("y"))
        bottom = top + float(rect.get("height"))
        # 最后一条斜线之前的那条是接在电阻上的导线：输出里线的顺序与输入一致。
        wires = _elems(out, "line")
        stub = wires[-2]
        x1, y1 = float(stub.get("x1")), float(stub.get("y1"))
        self.assertAlmostEqual(x1, right, delta=0.4)
        self.assertGreaterEqual(y1, top - 0.4)
        self.assertLessEqual(y1, bottom + 0.4)
        self.assertLess(_hv(stub), 0.3)
        self.assertGreater(_hv(wires[-1]), 30.0)

    def test_straight_file_is_not_rewritten(self) -> None:
        src = _svg(
            "\n".join([
                _line(10, 20, 300, 20),
                _line(10, 20, 10, 200),
                _line(40, 50, 160, 170),
                '<rect x="80" y="40" width="36" height="14" fill="none" stroke="black"/>',
            ]),
            "0 0 320 220",
            "320",
            "220",
        )
        out, report = st.straighten_svg(src)
        self.assertFalse(report["changed"], report)
        self.assertEqual(out, src)

    def test_group_transform_is_baked(self) -> None:
        src = _svg(
            '<g transform="rotate(8)" stroke="black" fill="none">'
            '<line x1="30" y1="40" x2="200" y2="40"/>'
            '<line x1="30" y1="40" x2="30" y2="170"/>'
            "</g>",
            "0 0 220 200",
            "220",
            "200",
        )
        out, report = st.straighten_svg(src)
        self.assertTrue(report["changed"], report)
        self.assertEqual(_elems(out, "g")[0].get("transform"), None)
        for el in _elems(out, "line"):
            self.assertLess(_hv(el), 0.25)

    def test_pure_diagonals_and_steep_wires_stay(self) -> None:
        diagonals = _svg(
            "\n".join([_angled(20, 40, 140, 45), _angled(40, 30, 120, 45)]),
            "0 0 220 180",
            "220",
            "180",
        )
        out, report = st.straighten_svg(diagonals)
        self.assertFalse(report["changed"], report)
        self.assertEqual(out, diagonals)
        self.assertEqual(report["reason"], "low-confidence")

        steep = _svg(
            "\n".join([_angled(20, 20, 100, 28), _angled(40, 30, 90, 28)]),
            "0 0 200 160",
            "200",
            "160",
        )
        out, report = st.straighten_svg(steep)
        self.assertFalse(report["changed"], report)
        self.assertEqual(report["reason"], "angle-out-of-range")
        forced, forced_report = st.straighten_svg(steep, max_rotate=35)
        self.assertTrue(forced_report["changed"], forced_report)
        for el in _elems(forced, "line"):
            self.assertLess(_hv(el), 0.3)

    def test_small_jitter_snaps_without_touching_diagonal(self) -> None:
        src = _svg("\n".join([
            _line(20, 40, 300, 40),
            _line(20, 180, 300, 180),
            _line(20, 40, 20, 180),
            _line(300, 40, 300, 180),
            _angled(40, 40, 120, 3),
            _angled(60, 70, 100, 42),
        ]))
        out, report = st.straighten_svg(src)
        self.assertTrue(report["changed"], report)
        lines = _elems(out, "line")
        jitter = lines[4]
        self.assertAlmostEqual(float(jitter.get("y1")), float(jitter.get("y2")), delta=0.05)
        self.assertGreater(_hv(lines[5]), 30.0)
        untouched, report2 = st.straighten_svg(src, allow_snap=False)
        self.assertFalse(report2["changed"], report2)
        self.assertEqual(untouched, src)

    def test_shear_makes_axes_orthogonal(self) -> None:
        # 横线 4°，竖线 92°，夹角 88°。斜线在 44°，校正后仍应明显离开坐标轴。
        src = _svg("\n".join([
            _angled(30, 50, 240, 4),
            _angled(30, 50, 140, 92),
            _angled(270, 66.8, 140, 92),
            _angled(30, 190, 240, 4),
            _angled(50, 80, 110, 44),
        ]), "0 0 420 260", "420", "260")
        out, report = st.straighten_svg(src)
        self.assertTrue(report["changed"], report)
        self.assertGreater(abs(report["shear_deg"]), 1.0)
        lines = _elems(out, "line")
        for el in lines[:4]:
            self.assertLess(_hv(el), 0.4, _line_angle(el))
        self.assertGreater(_hv(lines[4]), 25.0)

    def test_negative_tilt(self) -> None:
        src = _svg("\n".join([
            _angled(40, 80, 200, -6),
            _angled(40, 80, 100, 84),
            _angled(40, 200, 200, -6),
        ]), "0 0 320 240", "320", "240")
        out, report = st.straighten_svg(src)
        self.assertGreater(report["rotation_deg"], 4.0)
        for el in _elems(out, "line"):
            self.assertLess(_hv(el), 0.3)

    def test_opposite_direction_is_same_line(self) -> None:
        # 同一条近水平线，一个从左到右，一个从右到左（角差约 180°）。
        src = _svg("\n".join([
            _angled(30, 60, 180, -5),
            _angled(210, 76, 160, 175),
            _angled(30, 60, 90, 85),
        ]), "0 0 400 200", "400", "200")
        out, report = st.straighten_svg(src)
        self.assertTrue(report["changed"], report)
        self.assertGreater(report["rotation_deg"], 3.0)
        for el in _elems(out, "line"):
            self.assertLess(_hv(el), 0.4)

    def test_single_segment_is_not_enough(self) -> None:
        src = _svg(_angled(10, 10, 100, 9), "0 0 160 80", "160", "80")
        out, report = st.straighten_svg(src)
        self.assertEqual(report["reason"], "no-geometry")
        self.assertEqual(out, src)


if __name__ == "__main__":
    unittest.main()
