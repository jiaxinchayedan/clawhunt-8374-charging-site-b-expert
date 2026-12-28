# -*- coding: utf-8 -*-
"""橙砂能源 · 案例数据生成脚本。

写死 40 个园区充电案例（合成数据，不是真实客户数据），写出三份文件：
  02-inputs/cases.csv            案例台账（8 列，40 行）
  03-reference/assets/cases.js   页面读取的数据，由本脚本从 cases.csv 读回后写出
  02-inputs/参考图-案例库.svg    案例库版式参考图（自绘，数字取自同一份 cases.csv）

用法（任选其一，脚本按自身位置定位目录，不依赖当前目录）：
  python tools/gen_data.py
  python task/tools/gen_data.py
  python tools/gen_data.py --root <别的目录>   # 写到别处，用于核对可复现性

不联网、不读外部文件，重复运行逐字节一致。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path

COLUMNS = [
    "case_id",
    "industry",
    "power_kw",
    "pile_count",
    "parking_spaces",
    "daily_hours",
    "invest_cents",
    "monthly_saving_cents",
]

# (case_id, industry, power_kw, pile_count, parking_spaces, daily_hours, invest_cents, monthly_saving_cents)
# 金额以分为单位；invest_cents = pile_count × 单桩投资，monthly_saving_cents = pile_count × 每桩月节省。
CASES = [
    ("CS-001", "商贸园", 170, 18, 95, 3.5, 212400000, 9360000),
    ("CS-002", "商贸园", 230, 48, 405, 5.0, 847200000, 33120000),
    ("CS-003", "制造园", 180, 15, 90, 7.5, 171750000, 8100000),
    ("CS-004", "科创园", 210, 24, 185, 6.5, 427200000, 11520000),
    ("CS-005", "冷链园", 40, 20, 155, 6.5, 96000000, 2400000),
    ("CS-006", "科创园", 180, 37, 155, 3.5, 451400000, 10730000),
    ("CS-007", "冷链园", 50, 13, 105, 5.0, 74100000, 1690000),
    ("CS-008", "科创园", 150, 34, 140, 4.0, 358700000, 8840000),
    ("CS-009", "商贸园", 100, 17, 60, 8.0, 135150000, 5610000),
    ("CS-010", "制造园", 50, 12, 65, 8.0, 56400000, 2040000),
    ("CS-011", "制造园", 80, 9, 50, 5.0, 47250000, 1350000),
    ("CS-012", "制造园", 160, 21, 110, 5.5, 231000000, 8820000),
    ("CS-013", "物流园", 180, 17, 85, 5.5, 214200000, 8160000),
    ("CS-014", "物流园", 250, 18, 85, 8.0, 304200000, 13320000),
    ("CS-015", "商贸园", 50, 27, 150, 6.0, 152550000, 4320000),
    ("CS-016", "物流园", 250, 39, 180, 13.0, 688350000, 33930000),
    ("CS-017", "商贸园", 140, 23, 120, 7.5, 161000000, 5060000),
    ("CS-018", "科创园", 60, 47, 220, 5.0, 258500000, 5170000),
    ("CS-019", "冷链园", 140, 16, 95, 6.0, 124800000, 3520000),
    ("CS-020", "科创园", 40, 17, 75, 4.5, 96050000, 2720000),
    ("CS-021", "物流园", 110, 18, 90, 6.5, 142200000, 6120000),
    ("CS-022", "物流园", 80, 39, 230, 7.5, 224250000, 7410000),
    ("CS-023", "商贸园", 60, 15, 60, 4.0, 72750000, 1800000),
    ("CS-024", "科创园", 100, 23, 120, 6.5, 210450000, 5750000),
    ("CS-025", "制造园", 110, 16, 100, 4.0, 108800000, 5280000),
    ("CS-026", "冷链园", 110, 21, 120, 5.5, 172200000, 3780000),
    ("CS-027", "冷链园", 190, 9, 65, 3.5, 99900000, 3240000),
    ("CS-028", "商贸园", 250, 31, 235, 7.0, 477400000, 20770000),
    ("CS-029", "物流园", 120, 16, 80, 6.0, 136000000, 5280000),
    ("CS-030", "物流园", 130, 30, 170, 9.5, 264000000, 13800000),
    ("CS-031", "冷链园", 40, 24, 145, 6.5, 129600000, 3600000),
    ("CS-032", "商贸园", 180, 34, 190, 3.5, 396100000, 9180000),
    ("CS-033", "制造园", 120, 29, 175, 8.0, 205900000, 6090000),
    ("CS-034", "冷链园", 210, 22, 120, 5.0, 366300000, 8800000),
    ("CS-035", "物流园", 180, 21, 105, 6.0, 282450000, 10080000),
    ("CS-036", "科创园", 280, 14, 75, 4.5, 251300000, 6440000),
    ("CS-037", "制造园", 220, 30, 170, 5.5, 541500000, 15600000),
    ("CS-038", "科创园", 110, 40, 220, 4.0, 322000000, 6800000),
    ("CS-039", "制造园", 130, 18, 125, 8.0, 148500000, 4680000),
    ("CS-040", "冷链园", 150, 13, 90, 5.5, 145600000, 2470000),
]

# 功率档：按桩的额定功率分四档，档位区间左闭右开
TIERS = [("60", 30, 90), ("120", 90, 150), ("180", 150, 210), ("240", 210, 300)]


def tier_name(power_kw: int) -> str:
    for tid, lo, hi in TIERS:
        if lo <= power_kw < hi:
            return tid
    raise ValueError(power_kw)


def payback(c: dict) -> Fraction:
    return Fraction(c["invest_cents"], c["monthly_saving_cents"])


def in_band(c: dict, spaces: int, hours10: int) -> bool:
    """车位或时长与案例相差超过 20% 的不计入；恰好 20% 计入。"""
    if abs(spaces - c["parking_spaces"]) * 5 > c["parking_spaces"]:
        return False
    if abs(hours10 - round(c["daily_hours"] * 10)) * 5 > round(c["daily_hours"] * 10):
        return False
    return True


def read_cases(csv_path: Path) -> list[dict]:
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        out.append(
            {
                "case_id": r["case_id"],
                "industry": r["industry"],
                "power_kw": int(r["power_kw"]),
                "pile_count": int(r["pile_count"]),
                "parking_spaces": int(r["parking_spaces"]),
                "daily_hours": float(r["daily_hours"]),
                "invest_cents": int(r["invest_cents"]),
                "monthly_saving_cents": int(r["monthly_saving_cents"]),
            }
        )
    return out


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for row in CASES:
        case_id, industry, power, piles, spaces, hours, invest, saving = row
        w.writerow([case_id, industry, power, piles, spaces, "%.1f" % hours, invest, saving])
    return buf.getvalue()


def build_js(cases: list[dict]) -> str:
    lines = [
        "/* 由 tools/gen_data.py 从 02-inputs/cases.csv 写出，请勿手改。 */",
        "window.CASES = [",
    ]
    for i, c in enumerate(cases):
        obj = {k: c[k] for k in COLUMNS}
        lines.append("  " + json.dumps(obj, ensure_ascii=False) + ("," if i < len(cases) - 1 else ""))
    lines.append("];")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 参考图
INK = "#1E1A16"
INK2 = "#5C5348"
BG = "#F5EDE0"
GROUND = "#EDE2CF"
SURFACE = "#FCF9F4"
LINE = "#D9CDB9"
ACCENT = "#C2410C"
ACCENT_INK = "#9A3412"
FONT = "Microsoft YaHei, PingFang SC, Hiragino Sans GB, Noto Sans CJK SC, sans-serif"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _text(x, y, s, size=16, fill=INK, weight=400, anchor="start") -> str:
    return (
        '<text x="%s" y="%s" font-size="%s" fill="%s" font-weight="%s" text-anchor="%s">%s</text>'
        % (x, y, size, fill, weight, anchor, _esc(s))
    )


def _yuan(cents: int) -> str:
    return "¥" + format(cents // 100, ",")


def _yuan_div(numerator: int, denominator: int) -> str:
    """分子（分）÷ 分母 后取整到元，四舍五入。"""
    return "¥" + format(int(Fraction(numerator, denominator * 100) + Fraction(1, 2)), ",")


def _fixed1(x: float) -> str:
    """一位小数，四舍五入（与页面 toFixed(1) 的取整方向一致）。"""
    return str(Decimal(x).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def build_svg(cases: list[dict]) -> str:
    """按「全部行业、全部功率档、车位 80、日均 6 小时」画案例库参考图。"""
    spaces, hours10 = 80, 60
    sel = [c for c in cases if in_band(c, spaces, hours10)]
    sel.sort(key=lambda c: (payback(c), c["case_id"]))
    count = len(sel)
    min_pb = min(payback(c) for c in sel)
    avg_pp = Fraction(sum(c["invest_cents"] for c in sel), 100 * sum(c["pile_count"] for c in sel))
    avg_pp_text = format(int(avg_pp + Fraction(1, 2)), ",")
    o = []
    o.append('<?xml version="1.0" encoding="UTF-8"?>')
    o.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="900" viewBox="0 0 1440 900" '
        'font-family="%s">' % FONT
    )
    o.append("<title>案例库版式参考图（自绘，数字取自 cases.csv）</title>")
    o.append('<rect width="1440" height="900" fill="%s"/>' % BG)
    # 页眉
    o.append('<line x1="0" y1="64" x2="1440" y2="64" stroke="%s" stroke-width="1"/>' % LINE)
    o.append('<rect x="100" y="18" width="28" height="28" rx="6" fill="%s"/>' % INK)
    o.append('<path d="M116 23 L109 33 H114 L111 41 L119 30 H114 Z" fill="%s"/>' % BG)
    o.append(_text(140, 39, "橙砂能源", 18, INK, 700))
    o.append(_text(222, 39, "园区充电设施", 14, INK2))
    o.append(_text(1090, 39, "首页", 16, INK2))
    o.append(_text(1160, 39, "案例库", 16, ACCENT_INK, 700))
    o.append('<line x1="1158" y1="50" x2="1210" y2="50" stroke="%s" stroke-width="2"/>' % ACCENT)
    o.append(_text(1250, 39, "合作咨询", 16, INK2))
    # 标题区
    o.append(_text(100, 118, "按场地条件筛案例", 36, INK, 700))
    o.append(_text(100, 152, "填入车位数与日均充电时长，案例按 ±20% 区间匹配；回收期与单桩投资由案例数据推导。", 16, INK2))
    # 筛选带
    o.append('<rect x="0" y="176" width="1440" height="112" fill="%s"/>' % GROUND)
    o.append('<line x1="0" y1="176" x2="1440" y2="176" stroke="%s" stroke-width="1"/>' % LINE)
    o.append('<line x1="0" y1="288" x2="1440" y2="288" stroke="%s" stroke-width="1"/>' % LINE)
    fields = [
        ("行业", "全部行业", 150),
        ("功率档", "全部功率档", 310),
        ("排序", "回收期最短优先", 470),
        ("车位（个）", str(spaces), 660),
        ("日均时长（小时）", "6.0", 800),
    ]
    for label, value, x in fields:
        o.append(_text(x, 206, label, 14, INK2))
        o.append('<rect x="%s" y="216" width="%s" height="40" rx="10" fill="%s" stroke="%s" stroke-width="1"/>' % (x, 150 if x < 650 else 130, SURFACE, LINE))
        o.append(_text(x + 12, 242, value, 16, INK))
    o.append('<rect x="950" y="216" width="112" height="40" rx="6" fill="none" stroke="%s" stroke-width="1"/>' % INK2)
    o.append(_text(1006, 242, "清空筛选", 16, INK, 400, "middle"))
    o.append(_text(100, 274, "车位与日均时长留空表示不限；填入后，与案例相差超过 20% 的不计入。", 14, INK2))
    # 读数条
    readouts = [
        ("匹配案例数", str(count), "个", 100),
        ("最短回收期", _fixed1(float(min_pb)), "个月", 500),
        ("平均单桩投资", avg_pp_text, "元/桩", 900),
    ]
    for label, value, unit, x in readouts:
        o.append(_text(x, 330, label, 14, INK2))
        o.append(_text(x, 376, value, 40, INK, 700))
        w = len(value) * 23 + 10
        o.append(_text(x + w, 376, unit, 16, INK2))
    # 表格
    cols = [
        ("编号", 100, 130),
        ("行业", 230, 90),
        ("功率", 320, 100),
        ("桩数", 420, 70),
        ("车位", 490, 80),
        ("日均时长", 570, 110),
        ("投资", 680, 140),
        ("月节省", 820, 130),
        ("回收期", 950, 120),
        ("单桩投资", 1070, 130),
        ("案例页", 1200, 90),
    ]
    o.append('<line x1="100" y1="414" x2="1340" y2="414" stroke="%s" stroke-width="2"/>' % INK)
    for name, x, _w in cols:
        o.append(_text(x + 10, 440, name, 14, INK2))
    o.append('<line x1="100" y1="452" x2="1340" y2="452" stroke="%s" stroke-width="1"/>' % LINE)
    y = 452
    open_index = 2
    for i, c in enumerate(sel):
        cells = [
            c["case_id"],
            c["industry"],
            "%d kW" % c["power_kw"],
            str(c["pile_count"]),
            str(c["parking_spaces"]),
            "%.1f 小时" % c["daily_hours"],
            _yuan(c["invest_cents"]),
            _yuan(c["monthly_saving_cents"]),
            _fixed1(float(payback(c))) + " 个月",
            _yuan_div(c["invest_cents"], c["pile_count"]),
            "案例页",
        ]
        for (name, x, _w), val in zip(cols, cells):
            o.append(_text(x + 10, y + 29, val, 16, INK, 700 if name in ("编号", "回收期") else 400))
        y += 46
        o.append('<line x1="100" y1="%s" x2="1340" y2="%s" stroke="%s" stroke-width="1"/>' % (y, y, LINE))
        if i == open_index:
            # 展开区画在案例行下方，与实现一致：左边三项指标与案例页链接，右边行内计算器
            top = y + 8
            est = float(payback(c)) * (c["parking_spaces"] / spaces) * (c["daily_hours"] / (hours10 / 10))
            o.append('<rect x="100" y="%s" width="1240" height="160" rx="10" fill="%s" stroke="%s" stroke-width="1"/>' % (top, SURFACE, LINE))
            o.append('<rect x="100" y="%s" width="2" height="160" fill="%s"/>' % (top, ACCENT))
            for label, value, x in (
                ("每车位投资", _yuan_div(c["invest_cents"], c["parking_spaces"]), 130),
                ("月节省每桩", _yuan_div(c["monthly_saving_cents"], c["pile_count"]), 290),
                ("每桩车位", _fixed1(c["parking_spaces"] / c["pile_count"]) + " 个", 450),
            ):
                o.append(_text(x, top + 34, label, 14, INK2))
                o.append(_text(x, top + 66, value, 24, INK, 700))
            o.append('<text x="130" y="%s" font-size="16" fill="%s" text-decoration="underline">案例页列出全部派生指标</text>' % (top + 108, INK))
            o.append(_text(700, top + 34, "按我的场地估算", 16, INK, 700))
            o.append(_text(700, top + 60, "车位（个）", 14, INK2))
            o.append('<rect x="700" y="%s" width="96" height="36" rx="10" fill="%s" stroke="%s" stroke-width="1"/>' % (top + 68, SURFACE, LINE))
            o.append(_text(712, top + 92, str(spaces), 16, INK))
            o.append(_text(812, top + 60, "日均时长（小时）", 14, INK2))
            o.append('<rect x="812" y="%s" width="96" height="36" rx="10" fill="%s" stroke="%s" stroke-width="1"/>' % (top + 68, SURFACE, LINE))
            o.append(_text(824, top + 92, "6.0", 16, INK))
            o.append(_text(700, top + 132, "估算回收期 %s 个月 · 车位 ±0.0%%，时长 ±0.0%%，在 ±20%% 区间内" % _fixed1(est), 16, INK))
            o.append(_text(700, top + 152, "按车位与时长等比折算，未计规模效应。", 14, INK2))
            y += 168
            o.append('<line x1="100" y1="%s" x2="1340" y2="%s" stroke="%s" stroke-width="1"/>' % (y, y, LINE))
    o.append("</svg>")
    return "\n".join(o) + "\n"


def main() -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="写出 cases.csv、assets/cases.js 与参考图-案例库.svg")
    ap.add_argument("--root", default=str(here.parent), help="task 目录（默认是脚本上一级）")
    args = ap.parse_args()
    root = Path(args.root).resolve()

    csv_path = root / "02-inputs" / "cases.csv"
    js_path = root / "03-reference" / "assets" / "cases.js"
    svg_path = root / "02-inputs" / "参考图-案例库.svg"

    write_text(csv_path, build_csv())
    cases = read_cases(csv_path)  # 从刚写出的 CSV 读回，再写 JS 与参考图
    write_text(js_path, build_js(cases))
    write_text(svg_path, build_svg(cases))

    ids = [c["case_id"] for c in cases]
    assert len(cases) == 40 and len(set(ids)) == 40, "必须是 40 个不重复的案例"
    print("写出 %d 个案例：%s、%s、%s" % (len(cases), csv_path.name, js_path.name, svg_path.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
