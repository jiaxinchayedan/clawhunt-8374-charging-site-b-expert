#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""橙砂能源园区充电设施服务商官网 · 自动判定脚本。

用法（脚本按自身位置定位文件，不依赖当前目录）：
  python 04-rubric/check.py              在 task/ 目录
  python task/04-rubric/check.py         在仓库根目录
  python 04-rubric/check.py --siblings <目录>   跨单比对时读各单 02-inputs 的实际文件

退出码：
  0  全部断言通过
  1  有断言不通过
  2  缺 Playwright、浏览器起不来或页面打不开（打印 SKIP，不算通过）

期望值都由本脚本从 02-inputs/cases.csv 与需求原文里的常量独立算出；页面状态读真实 DOM、
真实动画对象与截图像素，不读页面自己写的状态对象。
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True  # 被别的脚本导入时，不在仓库里留 __pycache__

HERE = Path(__file__).resolve().parent
TASK = HERE.parent
REPO = TASK.parent
REF = TASK / "03-reference"

VIEWPORTS = [(1440, 900), (1280, 800)]
PAGES = ["index.html", "cases.html", "case.html", "contact.html"]
BASES = ["file", "http"]

EXPECTED_FILES = sorted([
    ".gitattributes",
    "task/01-brief/需求原文.md",
    "task/02-inputs/cases.csv",
    "task/02-inputs/参考图-案例库.svg",
    "task/03-reference/README.md",
    "task/03-reference/assets/app.js",
    "task/03-reference/assets/cases.js",
    "task/03-reference/assets/theme.css",
    "task/03-reference/case.html",
    "task/03-reference/cases.html",
    "task/03-reference/contact.html",
    "task/03-reference/index.html",
    "task/04-rubric/check.py",
    "task/04-rubric/rubric.md",
    "task/05-licenses/来源与授权.md",
    "task/tools/gen_data.py",
])
IGNORE_DIRS = {".git", "__pycache__", ".idea", ".vscode"}
IGNORE_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}

COLUMNS = ["case_id", "industry", "power_kw", "pile_count", "parking_spaces", "daily_hours",
           "invest_cents", "monthly_saving_cents"]
TIERS = [("60", 30, 90), ("120", 90, 150), ("180", 150, 210), ("240", 210, 300)]
SORTS = ["payback-asc", "payback-desc", "perpile-asc", "perpile-desc"]
LIMITS = {"spaces_min": 1, "spaces_max": 500, "hours_min10": 5, "hours_max10": 240}
HINT_DEFAULT = "车位与日均时长留空表示不限；填入后，与案例相差超过 20% 的不计入。"
HINT_SPACES_MIN = "车位不能小于 1，已按 1 个车位计算。"
HINT_SPACES_MAX = "车位超过上限 500，已按 500 个车位计算。"
HINT_HOURS_MIN = "日均时长不能小于 0.5，已按 0.5 小时计算。"
HINT_HOURS_MAX = "日均时长超过上限 24，已按 24 小时计算。"
STORE_KEY = "chengsha.inquiry.v1"

# 需求原文「版式规范」里的取值
SPEC = {
    "title": (36.0, 45.0, 700),
    "section": (24.0, 32.4, 700),
    "body": (16.0, 25.6, 400),
    "note": (14.0, 21.0, 400),
    "display": (56.0, 61.6, 700),
    "readout": (40.0, 44.0, 700),
}
FS_SCALE = {14.0, 16.0, 24.0, 36.0, 40.0, 56.0}
SPACING_TOKENS = {4.0, 8.0, 12.0, 16.0, 24.0, 32.0, 48.0}
SPEC_ACCENT = (194, 65, 12)
SPEC_ACCENT_INK = (154, 52, 18)
SPEC_SURFACE = (252, 249, 244)
SPEC_GROUND = (237, 226, 207)
EDGE_MIN = 14.0
OVERLAP_MAX = 0.32
STD_MIN = 4.5
BLUE_PURPLE_MAX = 0.12
CONTRAST_BODY = 4.5
CONTRAST_LARGE = 3.0
NEUTRAL_SAT_MAX = 0.30
GLYPH_MIN_RATIO = 0.98
DUR_MIN, DUR_MAX = 120.0, 280.0

CRITERIA = {
    "V1": "首屏同屏与无横向滚动", "V2": "画面自检与启动方式", "V3": "版式规范落地", "V4": "色板纪律",
    "F1": "案例卡与行内计算器", "F2": "行业与功率档筛选", "F3": "车位与时长区间匹配", "F4": "排序",
    "F5": "读数联动", "F6": "空状态与钳制", "F7": "案例页与咨询单", "F8": "合作咨询页",
    "Q1": "回收期", "Q2": "单桩投资", "Q3": "计数", "Q4": "最短回收期", "Q5": "平均单桩投资",
}
SECTION_ORDER = {"A": 0, "V": 1, "F": 2, "Q": 3}

# 本批与同题型各单 02-inputs 的数据文件指纹（2026-12-28 只读采集）。
# live = 本单只读打开其 02-inputs 采集；recorded = 取自 8644 的 06-evidence/cross-check.md，本单未打开其 repo/。
# 同题另一单 p8373 的目录按要求未打开，不纳入比对。
SIBLINGS = [
    {"order": "p10751", "file": "quote_daily.csv", "rows": 1080, "source": "live",
     "columns": ["trade_date", "ticker", "sector", "prev_close", "close", "high", "low", "volume_lots", "turnover_cents"],
     "ranges": {"prev_close": [16.79, 250.62], "close": [16.79, 250.62], "high": [16.97, 250.96], "low": [16.63, 244.75],
                "volume_lots": [0.0, 52606.0], "turnover_cents": [0.0, 34583200000.0]},
     "sha256": "81d27b6ac5e90ccc75284852c99883cb538cb0c9fc2119427d944907aedb679e"},
    {"order": "p10755", "file": "sales_daily.csv", "rows": 810, "source": "live",
     "columns": ["sale_date", "city", "channel", "orders", "gross_cents", "discount_cents", "refund_cents"],
     "ranges": {"orders": [14.0, 260.0], "gross_cents": [152068.0, 7896723.0], "discount_cents": [14500.0, 367032.0],
                "refund_cents": [5825.0, 12500000.0]},
     "sha256": "ed1c504e9243cba60b11c85b3e3d4159ed6a2be44c7a889c26947e632cc03216"},
    {"order": "p10764", "file": "quote_daily.csv", "rows": 1080, "source": "live",
     "columns": ["trade_date", "ticker", "sector", "prev_close", "close", "high", "low", "volume_lots", "turnover_cents"],
     "ranges": {"prev_close": [14.13, 225.19], "close": [14.13, 225.19], "high": [14.45, 227.79], "low": [13.96, 224.01],
                "volume_lots": [0.0, 56300.0], "turnover_cents": [0.0, 22868046000.0]},
     "sha256": "bbdd5978e1946e6c491231f2c426e6d1a535334cfedcab99dd53591654d41fcf"},
    {"order": "p11634", "file": "load_trace.csv", "rows": 24, "source": "live",
     "columns": ["stage", "label", "attempt", "ms"], "ranges": {"attempt": [1.0, 4.0], "ms": [576.0, 2037.0]},
     "sha256": "d7b335ae51deedab1a5bc691fffe62117786f0260c7b9cd04226350e56f9499b"},
    {"order": "p11667", "file": "bike_monthly.csv", "rows": 96, "source": "live",
     "columns": ["month", "district", "rides"], "ranges": {"rides": [45721.0, 577520.0]},
     "sha256": "9b9a11ec69ea1fab3b42ba491e95f2709e4cbfffc09cc25f331f6dcb1098eedd"},
    {"order": "p11669", "file": "bike_monthly.csv", "rows": 96, "source": "live",
     "columns": ["month", "district", "rides"], "ranges": {"rides": [102000.0, 590700.0]},
     "sha256": "3bf6e5dafa922c7fbcb9eb2178c91c79173c09322d92ae7abb26b2fad75b65dd"},
    {"order": "p13690", "file": "cloth_cases.csv", "rows": 6, "source": "live",
     "columns": ["case_id", "nx", "ny", "rest_len", "stiffness", "ball_radius", "tear_strain"],
     "ranges": {"nx": [11.0, 19.0], "ny": [11.0, 19.0], "rest_len": [0.03, 0.05], "stiffness": [32000.0, 48000.0],
                "ball_radius": [0.0, 0.2], "tear_strain": [0.12, 0.32]},
     "values": {"case_id": ["C1", "C2", "C3", "C4", "C5", "C6"]},
     "sha256": "1bf01b89df0276d19a24cc8a0696102302ae9c3c50ca22109a6c3a088b16b7e7"},
    {"order": "p14357", "file": "令牌表.csv", "rows": 32, "source": "live",
     "columns": ["theme", "token", "hex"], "ranges": {},
     "sha256": "53397b065830ccb0f4d3d1896ee2234614164bff5bf41860a4cc311c0a804c3a"},
    {"order": "p14357", "file": "标注.json", "rows": 9, "source": "live",
     "columns": ["meta", "artboard", "blocks", "spec", "tokens", "pairs", "usage", "progress", "elements"], "ranges": {},
     "sha256": "f77c8c9b0eaee1821886199802b72b56ff546cf29a901d68668d4eee64c89228"},
    {"order": "p8281", "file": "catalog.csv", "rows": 48, "source": "recorded",
     "columns": ["product_id", "name", "category", "glaze", "price_cents"], "ranges": {"price_cents": [0.0, 39700.0]},
     "sha256": None},
    {"order": "p8287", "file": "catalog.csv", "rows": 48, "source": "recorded",
     "columns": ["product_id", "name", "category", "glaze", "price_cents"], "ranges": {"price_cents": [0.0, 38800.0]},
     "sha256": None},
    {"order": "p8463", "file": "schedule.csv", "rows": 36, "source": "recorded",
     "columns": ["course_id", "title", "track", "session", "start_date", "price_cents", "seats", "enrolled", "early_bird", "outline"],
     "ranges": {"price_cents": [58000.0, 258000.0], "seats": [8.0, 20.0], "enrolled": [4.0, 14.0], "early_bird": [0.0, 1.0]},
     "sha256": None},
    {"order": "p8644", "file": "listings.csv", "rows": 40, "source": "recorded",
     "columns": ["listing_id", "district", "layout", "area_sqm", "price_wan", "built_year", "tax_free", "status"],
     "ranges": {"area_sqm": [94.0, 220.0], "price_wan": [229.0, 900.0], "built_year": [1999.0, 2025.0]},
     "sha256": None},
]


# ---------------------------------------------------------------- 报告

class Report:
    def __init__(self, listed):
        self.items = []
        self.listed = listed  # 判据编号 → rubric.md 里列出的断言编号

    def add(self, aid, ok, text):
        self.items.append((aid, bool(ok), text))

    def recorded(self):
        return {aid for aid, _ok, _text in self.items}

    @contextmanager
    def block(self, *cids):
        """一段判据的检查。中途出意外（元素找不到、超时）时，这段里还没出结果的断言记成不通过，
        后面各段继续跑，不让脚本整体崩掉。"""
        try:
            yield
        except Exception as exc:
            if os.environ.get("B1_DEBUG"):
                raise
            done = self.recorded()
            msg = "判定过程异常：%s：%s" % (type(exc).__name__, str(exc).splitlines()[0][:120])
            for cid in cids:
                for aid in self.listed.get(cid, []):
                    if aid not in done:
                        self.add(aid, False, msg)

    def section(self, prefix):
        return [(a, ok, t) for a, ok, t in self.items if a[0] == prefix]

    def failed(self, prefix=None):
        return [i for i in self.items if not i[1] and (prefix is None or i[0][0] == prefix)]

    def flush(self):
        for prefix in ("A", "V", "F", "Q"):
            rows = sorted(self.section(prefix), key=lambda r: (int(r[0][1:].split(".")[0]), r[0].split(".")[1]))
            if not rows:
                continue
            print("== %s ==" % {"A": "验收", "V": "视觉", "F": "功能", "Q": "定量"}[prefix])
            for aid, ok, text in rows:
                print("[%s] %s %s" % ("PASS" if ok else "FAIL", aid, text))


class Skip(Exception):
    pass


class Fail(Exception):
    pass


def parse_listed(text):
    """从 rubric.md 读出每条判据列出的断言编号。"""
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^### ([VFQ]\d) ", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        m = re.match(r"^- 断言：(.+)。$", line)
        if m and cur:
            out[cur] = m.group(1).split("、")
    return out


# ---------------------------------------------------------------- 取整与期望值

def js_to_fixed(x: float, digits: int) -> str:
    """复刻页面 toFixed 的取整方向：按浮点数的精确值四舍五入。"""
    n = int((Decimal(x) * (Decimal(10) ** digits)).to_integral_value(rounding=ROUND_HALF_UP))
    s = str(n).rjust(digits + 1, "0")
    return s[:-digits] + "." + s[-digits:] if digits else s


def expect_fixed1(numerator, denominator) -> str:
    """一位小数的期望值。精确有理数四舍五入与浮点取整须一致，否则说明落在取整边界上。"""
    exact = (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    flt = js_to_fixed(numerator / denominator, 1)
    if str(exact) != flt:
        raise AssertionError("取整边界：%s/%s" % (numerator, denominator))
    return flt


def expect_yuan(numerator, denominator) -> int:
    """分子（分）÷ 分母后取整到元。精确有理数与浮点取整须一致。"""
    exact = int(Fraction(numerator, denominator * 100) + Fraction(1, 2))
    flt = math.floor(numerator / denominator / 100 + 0.5)
    if exact != flt:
        raise AssertionError("取整边界：%s/%s" % (numerator, denominator))
    return exact


def fmt_int(n: int) -> str:
    return format(int(n), ",")


# ---------------------------------------------------------------- 数据模型（从 CSV 独立重算）

def load_cases():
    path = TASK / "02-inputs" / "cases.csv"
    with path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    cases = []
    for r in rows:
        cases.append({
            "case_id": r["case_id"],
            "industry": r["industry"],
            "power_kw": int(r["power_kw"]),
            "pile_count": int(r["pile_count"]),
            "parking_spaces": int(r["parking_spaces"]),
            "daily_hours": Fraction(r["daily_hours"]),
            "invest_cents": int(r["invest_cents"]),
            "monthly_saving_cents": int(r["monthly_saving_cents"]),
        })
    return cases


def payback(c):
    return Fraction(c["invest_cents"], c["monthly_saving_cents"])


def per_pile(c):
    return Fraction(c["invest_cents"], c["pile_count"])


def hours10(c):
    return int(c["daily_hours"] * 10)


def tier_id(power_kw):
    for tid, lo, hi in TIERS:
        if lo <= power_kw < hi:
            return tid
    raise ValueError(power_kw)


def in_band(c, spaces, h10):
    if spaces is not None and abs(spaces - c["parking_spaces"]) * 5 > c["parking_spaces"]:
        return False
    if h10 is not None and abs(h10 - hours10(c)) * 5 > hours10(c):
        return False
    return True


def matched(cases, industry="", tier="", spaces=None, h10=None):
    out = []
    for c in cases:
        if industry and c["industry"] != industry:
            continue
        if tier and tier_id(c["power_kw"]) != tier:
            continue
        if not in_band(c, spaces, h10):
            continue
        out.append(c)
    return out


def sort_cases(rows, sort_id):
    if sort_id == "payback-asc":
        return sorted(rows, key=lambda c: (payback(c), c["case_id"]))
    if sort_id == "payback-desc":
        return sorted(rows, key=lambda c: (-payback(c), c["case_id"]))
    if sort_id == "perpile-asc":
        return sorted(rows, key=lambda c: (per_pile(c), c["case_id"]))
    if sort_id == "perpile-desc":
        return sorted(rows, key=lambda c: (-per_pile(c), c["case_id"]))
    raise ValueError(sort_id)


def hours_text(h10):
    return "%d.%d" % (h10 // 10, h10 % 10)


def disp_payback(c):
    return expect_fixed1(c["invest_cents"], c["monthly_saving_cents"]) + " 个月"


def disp_money(numerator, denominator):
    return "¥" + fmt_int(expect_yuan(numerator, denominator))


def disp_perpile(c):
    return disp_money(c["invest_cents"], c["pile_count"])


def disp_per_space(c):
    return disp_money(c["invest_cents"], c["parking_spaces"])


def disp_saving_per_pile(c):
    return disp_money(c["monthly_saving_cents"], c["pile_count"])


def disp_spaces_per_pile(c):
    return expect_fixed1(c["parking_spaces"], c["pile_count"]) + " 个"


def disp_hours(c):
    return js_to_fixed(float(c["daily_hours"]), 1) + " 小时"


def expected_cells(c):
    return [
        c["case_id"], c["industry"], "%d kW" % c["power_kw"], str(c["pile_count"]), str(c["parking_spaces"]),
        disp_hours(c), "¥" + fmt_int(c["invest_cents"] // 100), "¥" + fmt_int(c["monthly_saving_cents"] // 100),
        disp_payback(c), disp_perpile(c), "案例页",
    ]


def expected_readout(rows):
    if not rows:
        return {"count": "0", "payback": "暂无", "perpile": "暂无", "units_hidden": True, "table_hidden": True, "empty_hidden": False}
    best = min(rows, key=payback)
    return {
        "count": str(len(rows)),
        "payback": expect_fixed1(best["invest_cents"], best["monthly_saving_cents"]),
        "perpile": fmt_int(expect_yuan(sum(c["invest_cents"] for c in rows), sum(c["pile_count"] for c in rows))),
        "units_hidden": False, "table_hidden": False, "empty_hidden": True,
    }


# ---------------------------------------------------------------- 页面里的脚本

JS_COLLECT = r"""
(arg) => {
  const skip = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION', 'TITLE', 'HEAD', 'META', 'LINK']);
  const range = document.createRange();
  const parse = s => { const m = String(s).match(/rgba?\(([^)]+)\)/); if (!m) return [0, 0, 0, 0]; const p = m[1].split(',').map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (fg, bg) => { const a = fg[3]; return [fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a), 1]; };
  const effBg = el => { const stack = []; for (let n = el; n && n.nodeType === 1; n = n.parentElement) { const c = parse(getComputedStyle(n).backgroundColor); if (c[3] > 0) stack.push(c); } let bg = [255, 255, 255, 1]; for (let i = stack.length - 1; i >= 0; i--) bg = over(stack[i], bg); return bg; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const la = lum(a), lb = lum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
  const pathOf = el => { const p = []; let n = el; while (n && n !== document.body) { p.unshift(Array.prototype.indexOf.call(n.parentNode.children, n)); n = n.parentElement; } return p.join('/'); };
  const excluded = el => { for (let n = el; n && n.nodeType === 1; n = n.parentElement) { if (n.getAttribute('aria-hidden') === 'true' || n.hasAttribute('data-bleed') || n.hasAttribute('hidden')) return true; } return false; };
  const effOpacity = el => { let o = 1; for (let n = el; n && n.nodeType === 1; n = n.parentElement) { const cs = getComputedStyle(n); if (cs.display === 'none' || cs.visibility !== 'visible') return 0; o *= parseFloat(cs.opacity); } return o; };
  const visible = el => { const cs = getComputedStyle(el); const r = el.getBoundingClientRect(); return !(cs.display === 'none' || cs.visibility !== 'visible' || r.width < 1 || r.height < 1); };

  const boxes = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const raw = node.nodeValue;
    if (!raw || !raw.trim()) continue;
    const el = node.parentElement;
    if (!el || skip.has(el.tagName) || excluded(el)) continue;
    if (effOpacity(el) < 0.55) continue;
    range.selectNodeContents(node);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0.5 && r.height > 0.5);
    if (!rects.length) continue;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const r of rects) { x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom); }
    const cs = getComputedStyle(el);
    const bg = effBg(el);
    const fs = parseFloat(cs.fontSize), fw = parseInt(cs.fontWeight, 10) || 400;
    boxes.push({ text: raw.trim().slice(0, 16), x0: x0 + scrollX, y0: y0 + scrollY, x1: x1 + scrollX, y1: y1 + scrollY,
      path: pathOf(el), fs, fw, contrast: ratio(over(parse(cs.color), bg), bg),
      need: (fs >= 24 || (fs >= 18.66 && fw >= 700)) ? 3 : 4.5 });
  }
  for (const el of document.querySelectorAll('input, select, textarea')) {
    if (!visible(el)) continue;
    const cs = getComputedStyle(el);
    const bg = effBg(el);
    const fs = parseFloat(cs.fontSize), fw = parseInt(cs.fontWeight, 10) || 400;
    const r = el.getBoundingClientRect();
    boxes.push({ text: '<' + el.tagName.toLowerCase() + '>', x0: r.left, y0: r.top, x1: r.right, y1: r.bottom, path: pathOf(el), fs, fw,
      contrast: ratio(over(parse(cs.color), bg), bg), need: (fs >= 24 || (fs >= 18.66 && fw >= 700)) ? 3 : 4.5, control: true });
  }

  const elements = [];
  const spacing = new Set();
  // 用 auto 居中的元素（.wrap）左右外边距是浏览器算出来的，不算进间距取值。
  // file:// 下读不到样式表规则（Chromium 拒绝跨源读取），这种打开方式只查上下外边距、内边距与 gap。
  const cssom = location.protocol !== 'file:';
  const autoMargin = new Set();
  if (cssom) {
    for (const sheet of Array.from(document.styleSheets)) {
      let rules;
      try { rules = Array.from(sheet.cssRules); } catch (e) { continue; }
      for (const rule of rules) {
        if (!rule.selectorText || !rule.style) continue;
        if (/margin[^;]*\bauto\b/.test(rule.style.cssText)) {
          for (const el of document.querySelectorAll(rule.selectorText)) autoMargin.add(el);
        }
      }
    }
  }
  let linear = 0;
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if (String(cs.transitionTimingFunction).includes('linear')) linear++;
    if (String(cs.animationTimingFunction).includes('linear')) linear++;
    if (!visible(el)) continue;
    const auto = !cssom || autoMargin.has(el);
    for (const v of [cs.marginTop, auto ? '0px' : cs.marginLeft, cs.marginBottom, auto ? '0px' : cs.marginRight,
      cs.paddingTop, cs.paddingRight, cs.paddingBottom, cs.paddingLeft, cs.rowGap, cs.columnGap]) {
      if (v === 'normal') continue;
      const n = Math.round(Math.abs(parseFloat(v)) * 100) / 100;
      if (n !== 0 && !isNaN(n)) spacing.add(n);
    }
    if (cssom && autoMargin.has(el)) {
      // 用 auto 居中的版心：左右外边距应当相等；不相等说明有一侧被别处改成了固定值，按较小的一侧（那一侧的声明值）计入
      const ml = parseFloat(cs.marginLeft), mr = parseFloat(cs.marginRight);
      if (Math.abs(ml - mr) > 1) spacing.add(Math.round(Math.min(Math.abs(ml), Math.abs(mr)) * 100) / 100);
    }
    const props = { color: cs.color, background: cs.backgroundColor };
    let borderSides = 0;
    for (const side of ['Top', 'Right', 'Bottom', 'Left']) {
      const w = parseFloat(cs['border' + side + 'Width']), st = cs['border' + side + 'Style'];
      if (w > 0 && st !== 'none' && st !== 'hidden') { props['border' + side] = cs['border' + side + 'Color']; if (w >= 1) borderSides++; }
    }
    const acc = el.closest('[data-accent]');
    let onGround = false;
    for (let n = el.parentElement; n && n.nodeType === 1; n = n.parentElement) { if (getComputedStyle(n).backgroundColor === arg.ground) { onGround = true; break; } }
    elements.push({ tag: el.tagName, cls: String(el.className && el.className.baseVal === undefined ? el.className : ''),
      props, accent: acc ? acc.getAttribute('data-accent') : null, borderSides, onGround });
  }

  const pick = sel => { const el = document.querySelector(sel); if (!el || !visible(el)) return null; const cs = getComputedStyle(el);
    return { fs: parseFloat(cs.fontSize), lh: parseFloat(cs.lineHeight), fw: parseInt(cs.fontWeight, 10) || 400,
      bt: parseFloat(cs.borderTopWidth), bb: parseFloat(cs.borderBottomWidth), bl: parseFloat(cs.borderLeftWidth),
      pt: parseFloat(cs.paddingTop), gap: cs.columnGap === 'normal' ? null : parseFloat(cs.columnGap),
      radius: parseFloat(cs.borderTopLeftRadius), bg: cs.backgroundColor }; };
  const styles = { title: pick('h1.page-title'), section: pick('h2.section-title'), body: pick('p.page-lead'),
    note: pick('.field-label'), display: pick('.strip-value'), readout: pick('#readout dd'),
    strip: pick('.strip'), row: pick('tr.case-row td'), panel: pick('.panel'), control: pick('.control'),
    btn: pick('.btn'), filters: pick('#filters'), readoutBox: pick('#readout'), primary: pick('.btn-primary') };

  const sample = sel => { const el = document.querySelector(sel); if (!el || !visible(el)) return null; const cs = getComputedStyle(el);
    return { text: el.textContent.trim(), fs: parseFloat(cs.fontSize), lh: parseFloat(cs.lineHeight), fw: parseInt(cs.fontWeight, 10) || 400,
      ff: cs.fontFamily, fvn: cs.fontVariantNumeric, color: parse(cs.color), bg: effBg(el) }; };
  const samples = { title: sample('h1.page-title'), section: sample('h2.section-title'), body: sample('p.page-lead'),
    note: sample('.field-label'), display: sample('#h-payback'), readout: sample('#r-count') };

  const box = sel => { const el = document.querySelector(sel); if (!el) return null; const r = el.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const first = { filters: box('#filters'), readout: box('#readout'),
    controls: ['#f-industry', '#f-tier', '#f-sort', '#f-spaces', '#f-hours', '#f-reset'].map(box),
    rows: Array.from(document.querySelectorAll('tr.case-row')).slice(0, 3).map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }),
    strip: box('.strip'), stripGrid: box('#strip-grid'), featured: box('#featured') };

  return { geo: { sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
    sh: document.documentElement.scrollHeight, vw: innerWidth, vh: innerHeight, title: document.title },
    bodyBg: getComputedStyle(document.body).backgroundColor, boxes, elements, styles, samples, linear, first,
    spacing: Array.from(spacing).sort((a, b) => a - b) };
}
"""

JS_STATE = r"""
() => {
  const t = id => document.getElementById(id);
  const rows = Array.from(document.querySelectorAll('#cases-body tr.case-row'));
  return {
    ids: rows.map(r => r.getAttribute('data-id')),
    cells: rows.map(r => Array.from(r.children).map(c => c.textContent.trim())),
    count: t('r-count').textContent, payback: t('r-payback').textContent, perpile: t('r-perpile').textContent,
    uPaybackHidden: t('u-payback').hidden, uPerPileHidden: t('u-perpile').hidden,
    tableHidden: t('cases-table').hidden, emptyHidden: t('empty-state').hidden, emptyDesc: t('empty-desc').textContent,
    emptyBox: (() => { const r = t('empty-state').getBoundingClientRect(); return [r.width, r.height]; })(),
    controls: { industry: t('f-industry').value, tier: t('f-tier').value, sort: t('f-sort').value, spaces: t('f-spaces').value, hours: t('f-hours').value },
    hint: t('f-hint').textContent, hintState: t('f-hint').getAttribute('data-state'),
    hintBox: (() => { const r = t('f-hint').getBoundingClientRect(); return [r.width, r.height]; })(),
    detailCount: document.querySelectorAll('#cases-body tr.detail-row').length
  };
}
"""

JS_DETAIL = r"""
() => {
  const d = document.querySelector('#cases-body tr.detail-row');
  if (!d) return null;
  const id = d.id.slice(2);
  const metrics = {};
  const dts = d.querySelectorAll('.metrics dt'), dds = d.querySelectorAll('.metrics dd');
  for (let i = 0; i < dts.length; i++) metrics[dts[i].textContent.trim()] = dds[i].textContent.trim();
  return { id, metrics, spaces: document.getElementById('calc-spaces-' + id).value, hours: document.getElementById('calc-hours-' + id).value,
    months: document.getElementById('calc-months-' + id).textContent, verdict: document.getElementById('calc-verdict-' + id).textContent,
    hint: document.getElementById('calc-hint-' + id).textContent, hintState: document.getElementById('calc-hint-' + id).getAttribute('data-state') };
}
"""

JS_DETAIL_GEO = r"""
() => {
  const d = document.querySelector('#cases-body tr.detail-row .detail');
  if (!d) return null;
  const r = e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  return {
    metrics: Array.from(d.querySelectorAll('.metric')).map(m => ({ label: r(m.querySelector('dt')), value: r(m.querySelector('dd')) })),
    metricsBox: r(d.querySelector('.metrics')), calcBox: r(d.querySelector('.calc')), detailBox: r(d), vh: innerHeight
  };
}
"""

JS_CASE = r"""
() => {
  const pairs = sel => { const root = document.querySelector(sel); if (!root) return null; const dts = root.querySelectorAll('dt'), dds = root.querySelectorAll('dd');
    const out = []; for (let i = 0; i < dts.length; i++) out.push([dts[i].textContent.trim(), dds[i].textContent.trim()]); return out; };
  const t = id => document.getElementById(id);
  return { title: t('case-title').textContent, sub: t('case-sub').textContent, facts: pairs('#case-facts'), derived: pairs('#case-derived'),
    contentHidden: t('case-content').hidden, missingHidden: t('case-missing').hidden,
    add: t('case-add').textContent, pressed: t('case-add').getAttribute('aria-pressed'), hint: t('case-hint').textContent,
    badge: t('nav-badge').textContent, badgeHidden: t('nav-badge').hidden, store: window.localStorage.getItem('chengsha.inquiry.v1'),
    back: t('case-back').getAttribute('href') };
}
"""

JS_ANIMS = r"""
(sel) => {
  const root = sel ? document.querySelector(sel) : document;
  const list = root && root.getAnimations ? root.getAnimations() : [];
  return list.map(a => {
    const t = a.effect ? a.effect.getComputedTiming() : null;
    const frames = a.effect && a.effect.getKeyframes ? a.effect.getKeyframes() : [];
    return { state: a.playState, name: a.animationName || a.transitionProperty || '', easing: t ? t.easing : '',
      frameEasing: frames.length ? frames[0].easing : '', duration: t ? t.duration : 0 };
  });
}
"""

JS_CONTACT = r"""
() => {
  const t = id => document.getElementById(id);
  const steps = Array.from(document.querySelectorAll('.step')).map(s => ({ n: Number(s.getAttribute('data-step')), hidden: s.hidden }));
  const tabs = Array.from(document.querySelectorAll('.step-tab')).map(s => ({ n: Number(s.getAttribute('data-step')), current: s.getAttribute('aria-current') === 'step', accent: s.getAttribute('data-accent') }));
  const errs = {}; for (const k of ['name', 'phone', 'email', 'note']) errs[k] = { text: t('e-' + k).textContent, invalid: t('c-' + k).getAttribute('aria-invalid') === 'true' };
  return { steps, tabs, errs, items: Array.from(document.querySelectorAll('.inq-item')).map(li => li.textContent.replace(/\s+/g, ' ').trim()),
    emptyHidden: t('inq-empty').hidden, listHidden: t('inq-list').hidden, sendDisabled: t('c-send').disabled, sendHint: t('send-hint').textContent,
    review: t('review').textContent, formHidden: t('contact-form').hidden, stepsHidden: t('steps').hidden, successHidden: t('c-success').hidden,
    summary: t('c-summary').textContent, values: { name: t('c-name').value, phone: t('c-phone').value, email: t('c-email').value, note: t('c-note').value } };
}
"""

JS_STATS = r"""
async (b64) => {
  const img = new Image();
  img.src = 'data:image/png;base64,' + b64;
  await img.decode();
  const w = img.naturalWidth, h = img.naturalHeight;
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  cx.drawImage(img, 0, 0);
  const d = cx.getImageData(0, 0, w, h).data;
  let sum = 0, sum2 = 0;
  const n = w * h;
  for (let i = 0; i < d.length; i += 4) { const y = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; sum += y; sum2 += y * y; }
  const mean = sum / n;
  const std = Math.sqrt(Math.max(0, sum2 / n - mean * mean));
  const tw = 320, th = Math.max(1, Math.round(h * tw / w));
  const c2 = document.createElement('canvas'); c2.width = tw; c2.height = th;
  const x2 = c2.getContext('2d', { willReadFrequently: true });
  x2.imageSmoothingEnabled = true; x2.imageSmoothingQuality = 'high';
  x2.drawImage(img, 0, 0, tw, th);
  const e = x2.getImageData(0, 0, tw, th).data;
  let bp = 0;
  for (let i = 0; i < e.length; i += 4) {
    const r = e[i] / 255, g = e[i + 1] / 255, b = e[i + 2] / 255;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
    if (mx < 0.06 || mx > 0.90) continue;
    const dl = mx - mn;
    if (dl <= 0 || dl / mx < 0.30) continue;
    let hue;
    if (mx === r) hue = 60 * (((g - b) / dl) % 6);
    else if (mx === g) hue = 60 * ((b - r) / dl + 2);
    else hue = 60 * ((r - g) / dl + 4);
    if (hue < 0) hue += 360;
    if (hue >= 225 && hue <= 300) bp++;
  }
  return { w, h, std, bp: bp / (tw * th) };
}
"""

JS_DIFF = r"""
async (pair) => {
  const load = async b64 => { const img = new Image(); img.src = 'data:image/png;base64,' + b64; await img.decode();
    const cv = document.createElement('canvas'); cv.width = img.naturalWidth; cv.height = img.naturalHeight;
    const cx = cv.getContext('2d', { willReadFrequently: true }); cx.drawImage(img, 0, 0); return cx.getImageData(0, 0, cv.width, cv.height); };
  const a = await load(pair[0]), b = await load(pair[1]);
  if (a.width !== b.width || a.height !== b.height) return { changed: 1 };
  let changed = 0;
  const n = a.width * a.height;
  for (let i = 0; i < a.data.length; i += 4) {
    if (Math.abs(a.data[i] - b.data[i]) + Math.abs(a.data[i + 1] - b.data[i + 1]) + Math.abs(a.data[i + 2] - b.data[i + 2]) > 24) changed++;
  }
  return { changed: changed / n };
}
"""

JS_INK = r"""
async (arg) => {
  const img = new Image(); img.src = 'data:image/png;base64,' + arg.b64; await img.decode();
  const w = img.naturalWidth, h = img.naturalHeight;
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
  const cx = cv.getContext('2d', { willReadFrequently: true }); cx.drawImage(img, 0, 0);
  const d = cx.getImageData(0, 0, w, h).data;
  const counts = new Map(); let best = 0, bestKey = 0;
  for (let i = 0; i < d.length; i += 4) { const k = (d[i] << 16) | (d[i + 1] << 8) | d[i + 2]; const c = (counts.get(k) || 0) + 1; counts.set(k, c); if (c > best) { best = c; bestKey = k; } }
  const bg = [bestKey >> 16, (bestKey >> 8) & 255, bestKey & 255];
  const ink = arg.ink;
  const span = Math.abs(ink[0] - bg[0]) + Math.abs(ink[1] - bg[1]) + Math.abs(ink[2] - bg[2]);
  let total = 0;
  for (let y = 0; y < h; y++) {
    let rowMax = 0;
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const diff = Math.abs(d[i] - bg[0]) + Math.abs(d[i + 1] - bg[1]) + Math.abs(d[i + 2] - bg[2]);
      const cov = Math.min(1, diff / span);
      if (cov > rowMax) rowMax = cov;
    }
    if (rowMax > 0.02) total += rowMax;
  }
  return { ink_h: total };
}
"""

JS_MAKE_REF = r"""
(arg) => {
  const bg = 'rgb(' + arg.bg.join(',') + ')';
  document.documentElement.style.cssText = 'margin:0;padding:0;background:' + bg;
  document.body.style.cssText = 'margin:0;padding:0;background:' + bg;
  let el = document.getElementById('ref');
  if (!el) { el = document.createElement('div'); el.id = 'ref'; document.body.appendChild(el); }
  el.textContent = arg.text;
  el.style.cssText = 'display:inline-block;margin:0;padding:24px;white-space:nowrap;font-family:' + arg.ff + ';font-size:' + arg.fs +
    'px;font-weight:' + arg.fw + ';line-height:' + arg.lh + 'px;color:rgb(' + arg.ink.join(',') + ');background:' + bg +
    ';font-variant-numeric:' + arg.fvn + ';';
  return true;
}
"""


# ---------------------------------------------------------------- 浏览器会话

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class Session:
    def __init__(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise Skip("未安装 Playwright（pip install playwright && playwright install chromium）") from exc
        self._pw = sync_playwright().start()
        try:
            self.browser = self._pw.chromium.launch()
        except Exception as exc:
            self._pw.stop()
            raise Skip("浏览器起不来（playwright install chromium）") from exc
        try:
            handler = partial(QuietHandler, directory=str(REF))
            self.httpd = ThreadingHTTPServer(("localhost", 0), handler)
        except Exception as exc:
            self.browser.close()
            self._pw.stop()
            raise Skip("本地服务起不来") from exc
        self.http_base = "http://localhost:%d/" % self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        self.analyzer = self.browser.new_page()
        self.analyzer.goto("about:blank")

    def close(self):
        try:
            self.httpd.shutdown()
            self.browser.close()
        finally:
            self._pw.stop()

    def url(self, base, name, query=""):
        if base == "file":
            return (REF / name).as_uri() + (("?" + query) if query else "")
        return self.http_base + name + (("?" + query) if query else "")

    def new_page(self, viewport=(1440, 900), init=None):
        w, h = viewport
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        if init:
            ctx.add_init_script(init)
        page = ctx.new_page()
        page.errors = []
        page.requests = []
        page.on("console", lambda m: page.errors.append("console: " + m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page.errors.append("pageerror: " + str(e)))
        page.on("request", lambda r: page.requests.append(r.url))
        page.set_default_timeout(4000)
        return page

    def open(self, page, base, name, query=""):
        try:
            page.goto(self.url(base, name, query), wait_until="load", timeout=30000)
        except Exception as exc:
            raise Skip("页面打不开：%s（%s）" % (name, type(exc).__name__))
        settle(page)
        return page

    def external(self, page, base):
        allow = ("data:",)
        if base == "file":
            allow = allow + (REF.as_uri(),)
        else:
            allow = allow + (self.http_base,)
        return [u for u in page.requests if not u.startswith(allow)]

    def stats(self, png):
        return self.analyzer.evaluate(JS_STATS, base64.b64encode(png).decode("ascii"))

    def diff(self, png_a, png_b):
        pair = [base64.b64encode(png_a).decode("ascii"), base64.b64encode(png_b).decode("ascii")]
        return self.analyzer.evaluate(JS_DIFF, pair)["changed"]

    def ink(self, png, ink):
        return self.analyzer.evaluate(JS_INK, {"b64": base64.b64encode(png).decode("ascii"), "ink": ink})["ink_h"]


def settle(page):
    page.wait_for_function(
        "() => document.getAnimations().filter(a => a.playState === 'running').length === 0", timeout=8000)
    page.wait_for_timeout(40)


# ---------------------------------------------------------------- 静态检查

def walk_files():
    out = []
    for path in REPO.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO)
        if any(part in IGNORE_DIRS for part in rel.parts):
            continue
        if rel.name in IGNORE_FILES or rel.suffix == ".pyc":
            continue
        out.append(rel.as_posix())
    return sorted(out)


def parse_color(text):
    text = text.strip()
    if text.startswith("#"):
        h = text[1:]
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.match(r"rgba?\(([^)]+)\)", text)
    if not m:
        return None
    parts = [float(x) for x in m.group(1).split(",")]
    return (parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else 1.0)


def norm_color(c):
    return (int(round(c[0])), int(round(c[1])), int(round(c[2])), round(float(c[3]), 4))


def hsv(c):
    r, g, b = c[0] / 255.0, c[1] / 255.0, c[2] / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    dl = mx - mn
    if dl == 0:
        hue = 0.0
    elif mx == r:
        hue = 60 * (((g - b) / dl) % 6)
    elif mx == g:
        hue = 60 * ((b - r) / dl + 2)
    else:
        hue = 60 * ((r - g) / dl + 4)
    return hue, (dl / mx if mx else 0.0), mx


def is_blue_purple(c):
    hue, sat, val = hsv(c)
    return 225 <= hue <= 300 and sat >= 0.30 and 0.06 <= val <= 0.90


def luminance(c):
    def f(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def has_local_path(text):
    """查绝对路径与本机地址。模式拼出来再查，免得这一行自己被当成命中。"""
    if re.search(r"[A-Za-z]:\\", text):
        return True
    for needle in ("/" + "Users/", "/" + "home/", "file:" + "///", "127." + "0.0.1"):
        if needle in text:
            return True
    return False


def declared_colors(css_text):
    out = {}
    for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", css_text):
        c = parse_color(m.group(2))
        if c:
            out[m.group(1)] = norm_color(c)
    return out


def fingerprint_csv(path):
    raw = path.read_bytes()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    head, body = rows[0], rows[1:]
    ranges, values = {}, {}
    for i, name in enumerate(head):
        nums, vals = [], []
        for r in body:
            if i >= len(r):
                continue
            vals.append(r[i])
            try:
                nums.append(float(r[i]))
            except ValueError:
                pass
        if nums:
            ranges[name] = [min(nums), max(nums)]
        if name == "case_id":
            values[name] = vals
    rec = {"order": path.name, "file": path.name, "rows": len(body), "columns": head, "ranges": ranges,
           "sha256": hashlib.sha256(raw).hexdigest(), "source": "live"}
    if values:
        rec["values"] = values
    return rec, body


def scan_siblings(root):
    """在给定目录里找各单的 02-inputs（不含本单与同题另一单 p8373），读实际文件。"""
    cands = set()
    for pattern in ("*/repo/task/02-inputs", "*/task/02-inputs", "*/02-inputs", "02-inputs"):
        cands.update(root.glob(pattern))
    recs = []
    for d in sorted(cands):
        if not d.is_dir():
            continue
        order = d.name
        n = d
        while n.parent != n and n.name in ("02-inputs", "task", "repo"):
            n = n.parent
        order = n.name
        if re.search(r"837[34]", order):
            continue
        try:
            if d.resolve() == (TASK / "02-inputs").resolve():
                continue
        except OSError:
            pass
        for f in sorted(d.iterdir()):
            if f.suffix.lower() == ".csv":
                rec, body = fingerprint_csv(f)
                rec["order"] = order
                rec["rows_norm"] = {"|".join(r) for r in body}
                recs.append(rec)
            elif f.suffix.lower() == ".json":
                raw = f.read_bytes()
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    continue
                recs.append({"order": order, "file": f.name, "rows": len(data) if isinstance(data, (list, dict)) else 0,
                             "columns": list(data.keys()) if isinstance(data, dict) else [], "ranges": {},
                             "sha256": hashlib.sha256(raw).hexdigest(), "source": "live"})
    return recs


def cross_check(cases, siblings_dir):
    csv_path = TASK / "02-inputs" / "cases.csv"
    my_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    my_ids = {c["case_id"] for c in cases}
    my_ranges = {}
    for col in COLUMNS[2:]:
        vals = [float(c[col]) for c in cases]
        my_ranges[col] = [min(vals), max(vals)]
    my_rows = set()
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for r in csv.reader(fh):
            my_rows.add("|".join(r))
    if siblings_dir:
        recs = scan_siblings(Path(siblings_dir))
        mode = "实际文件"
    else:
        recs = SIBLINGS
        mode = "记录"
    name_hits, key_hits, range_hits, sha_hits, row_hits, problems = 0, 0, 0, 0, 0, []
    for rec in recs:
        shared = sorted(set(COLUMNS) & set(rec["columns"]))
        extra = [s for s in shared if s != "case_id"]
        if extra:
            name_hits += len(extra)
            problems.append("%s 列名重合 %s" % (rec["order"], "、".join(extra)))
        if "case_id" in shared:
            their = set(rec.get("values", {}).get("case_id", []))
            if their & my_ids:
                key_hits += 1
                problems.append("%s 的 case_id 取值与本单重合" % rec["order"])
        for col, (lo, hi) in my_ranges.items():
            for col2, rng in rec["ranges"].items():
                if abs(lo - rng[0]) < 1e-9 and abs(hi - rng[1]) < 1e-9:
                    range_hits += 1
                    problems.append("%s 的 %s 与本单 %s 区间相同" % (rec["order"], col2, col))
        if rec.get("sha256") and rec["sha256"] == my_sha:
            sha_hits += 1
            problems.append("%s 的数据文件与本单内容相同" % rec["order"])
        rows_norm = rec.get("rows_norm")
        if rows_norm is not None and (rows_norm & my_rows):
            row_hits += 1
            problems.append("%s 的数据文件里有与本单相同的行" % rec["order"])
    tail = ("逐行比对：记录里只有摘要，未做" if mode == "记录" else "相同行 %d" % row_hits)
    text = ("跨单比对（%s，%d 个数据文件）：列名重合 %d；主键名 case_id 取值重合 %d；同区间数值列 %d；相同内容摘要 %d；%s"
            % (mode, len(recs), name_hits, key_hits, range_hits, sha_hits, tail))
    return (not problems), text, problems


def static_checks(rep, cases, siblings_dir):
    """验收 1、2、4、5 的静态部分。A1 不通过时返回 False，调用方中止。"""
    files = walk_files()
    parts = [TASK / p for p in ("01-brief", "02-inputs", "03-reference", "04-rubric", "05-licenses", "tools")]
    missing_parts = [p.name for p in parts if not p.is_dir()]
    rep.add("A1.a", not missing_parts, "四部分与授权、工具目录齐全；实测 缺 %d 个" % len(missing_parts))

    brief = (TASK / "01-brief" / "需求原文.md").read_text(encoding="utf-8")
    rubric = (TASK / "04-rubric" / "rubric.md").read_text(encoding="utf-8")
    r_missing = [n for n in range(1, 11) if not re.search(r"^### R%d " % n, brief, re.M)]
    rep.add("A1.b", not r_missing, "需求原文列 R1–R10；实测 缺 %d 条" % len(r_missing))
    r_uncovered = [n for n in range(1, 11) if not re.search(r"(?<![A-Za-z0-9])R%d(?![0-9])" % n, rubric)]
    rep.add("A1.c", not r_uncovered, "R1–R10 每条都被 rubric.md 引用；实测 未被引用 %d 条" % len(r_uncovered))
    counts = {k: len(re.findall(r"^### %s\d " % k, rubric, re.M)) for k in "VFQ"}
    rep.add("A1.d", counts == {"V": 4, "F": 8, "Q": 5},
            "rubric.md 分组条数；实测 视觉 %d、功能 %d、定量 %d" % (counts["V"], counts["F"], counts["Q"]))
    if missing_parts or r_missing or r_uncovered or counts != {"V": 4, "F": 8, "Q": 5}:
        return False

    rep.add("A2.a", files == EXPECTED_FILES,
            "文件清单逐字一致；实测 %d 个文件，清单外 %d 个、缺失 %d 个"
            % (len(files), len([f for f in files if f not in EXPECTED_FILES]), len([f for f in EXPECTED_FILES if f not in files])))
    if files != EXPECTED_FILES:
        return False
    bad_text, bom, crlf, abs_paths, secrets = [], 0, 0, 0, 0
    for rel in files:
        raw = (REPO / rel).read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            bom += 1
        if b"\r\n" in raw:
            crlf += 1
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            bad_text.append(rel)
            continue
        if not text.endswith("\n"):
            bad_text.append(rel)
        if has_local_path(text):
            abs_paths += 1
        if re.search(r"ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY", text):
            secrets += 1
    rep.add("A2.b", not bad_text and bom == 0 and crlf == 0,
            "文本文件 UTF-8 无 BOM、LF、末尾换行；实测 BOM %d、CRLF %d、其它 %d" % (bom, crlf, len(bad_text)))
    rep.add("A2.c", abs_paths == 0 and secrets == 0,
            "没有绝对路径、本机地址与密钥；实测 路径 %d、密钥 %d" % (abs_paths, secrets))
    attr = (REPO / ".gitattributes").read_text(encoding="utf-8")
    rep.add("A2.d", attr == "* text=auto eol=lf\n", "仓库根目录 .gitattributes 为 * text=auto eol=lf；实测 %s" % attr.strip())

    html_bad, ext_bad = [], 0
    for name in PAGES:
        text = (REF / name).read_text(encoding="utf-8")
        if 'href="assets/theme.css"' not in text or 'src="assets/cases.js"' not in text or 'src="assets/app.js"' not in text:
            html_bad.append(name)
        if re.search(r'(?:src|href)="https?://', text):
            ext_bad += 1
    for rel in ("assets/theme.css", "assets/app.js", "assets/cases.js"):
        text = (REF / rel).read_text(encoding="utf-8")
        if re.search(r"https?://|@import", text):
            ext_bad += 1
    rep.add("A2.e", not html_bad and ext_bad == 0,
            "四页都引 theme.css、cases.js、app.js，且零外链；实测 引错 %d 页、外链 %d 处" % (len(html_bad), ext_bad))

    js = (REF / "assets" / "cases.js").read_text(encoding="utf-8")
    body = js[js.index("window.CASES = ") + len("window.CASES = "):].rstrip().rstrip(";")
    data = json.loads(body)
    same = len(data) == len(cases) and all(
        d["case_id"] == c["case_id"] and d["industry"] == c["industry"] and d["power_kw"] == c["power_kw"]
        and d["pile_count"] == c["pile_count"] and d["parking_spaces"] == c["parking_spaces"]
        and abs(d["daily_hours"] - float(c["daily_hours"])) < 1e-9 and d["invest_cents"] == c["invest_cents"]
        and d["monthly_saving_cents"] == c["monthly_saving_cents"]
        for d, c in zip(data, cases))
    rep.add("A2.f", same, "assets/cases.js 与 cases.csv 的 40 行逐行一致；实测 %s" % ("一致" if same else "不一致"))

    with tempfile.TemporaryDirectory() as tmp:
        # 子进程按 UTF-8 写输出，免得中文 Windows 上按 GBK 写、父进程按 UTF-8 解时往 stderr 抛 UnicodeDecodeError
        child_env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, str(TASK / "tools" / "gen_data.py"), "--root", tmp],
                              cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace", env=child_env)
        same_bytes = proc.returncode == 0
        if same_bytes:
            for rel in ("02-inputs/cases.csv", "03-reference/assets/cases.js", "02-inputs/参考图-案例库.svg"):
                if (Path(tmp) / rel).read_bytes() != (TASK / rel).read_bytes():
                    same_bytes = False
    rep.add("A2.g", same_bytes, "重跑 tools/gen_data.py 写出的三份文件与仓库逐字节一致；实测 %s" % ("一致" if same_bytes else "不一致"))

    readme = (REF / "README.md").read_text(encoding="utf-8")
    need = ["python -m http.server 4173 --directory 03-reference", "python -m http.server 4173 --directory task/03-reference",
            "python 04-rubric/check.py", "python task/04-rubric/check.py", "python tools/gen_data.py", "python task/tools/gen_data.py"]
    miss = [n for n in need if n not in readme]
    rep.add("A2.h", not miss, "README 写明启动、判定与数据再生成的两种写法；实测 缺 %d 条命令" % len(miss))

    svg = (TASK / "02-inputs" / "参考图-案例库.svg").read_text(encoding="utf-8")
    svg_rows = sort_cases(matched(cases, spaces=80, h10=60), "payback-asc")
    svg_best = min(svg_rows, key=payback)
    svg_pos = [svg.find(c["case_id"]) for c in svg_rows]
    svg_ok = (all(p >= 0 for p in svg_pos) and svg_pos == sorted(svg_pos) and len(set(svg_pos)) == len(svg_pos)
              and (">%d</text>" % len(svg_rows)) in svg
              and (">%s</text>" % expect_fixed1(svg_best["invest_cents"], svg_best["monthly_saving_cents"])) in svg
              and (">%s</text>" % fmt_int(expect_yuan(sum(c["invest_cents"] for c in svg_rows), sum(c["pile_count"] for c in svg_rows)))) in svg)
    rep.add("A2.i", svg_ok, "参考图按车位 80、日均 6 小时的复算结果画读数与案例行；实测 %s" % ("一致" if svg_ok else "不一致"))

    stray = []
    for path in REPO.rglob("*"):
        if path.is_dir() and path.name in ("__pycache__", ".idea", ".vscode"):
            stray.append(path.relative_to(REPO).as_posix())
        elif path.is_file() and (path.name in IGNORE_FILES or path.suffix == ".pyc"):
            stray.append(path.relative_to(REPO).as_posix())
    rep.add("A2.j", not stray, "仓库里没有 __pycache__、编辑器目录与系统垃圾文件；实测 %d 个" % len(stray))

    lic = (TASK / "05-licenses" / "来源与授权.md").read_text(encoding="utf-8")
    reg = [p for p in ("02-inputs", "03-reference") for p in sorted((TASK / p).rglob("*")) if p.is_file()]
    unreg = [p.relative_to(TASK).as_posix() for p in reg if p.relative_to(TASK).as_posix() not in lic]
    rep.add("A4.a", not unreg, "02-inputs 与 03-reference 的每个文件都登记在来源与授权里；实测 未登记 %d 个" % len(unreg))
    rep.add("A4.b", "模型训练" in lic and "改写" in lic and "不转售" in lic,
            "授权写明覆盖模型训练与评测、允许改写加工、不转售；实测 %s" % ("已写明" if "模型训练" in lic and "改写" in lic else "缺"))

    rep.add("A5.a", "【本单场景】企业官网；难度：专家。" in brief,
            "需求原文含「【本单场景】企业官网；难度：专家。」；实测 %s" % ("含" if "【本单场景】企业官网；难度：专家。" in brief else "缺"))

    ok, text, problems = cross_check(cases, siblings_dir)
    rep.add("A5.c", ok, text + ("；问题：" + "；".join(problems) if problems else ""))
    return True


# ---------------------------------------------------------------- 画面快照与视觉断言

def overlaps(a, b):
    ix = max(0.0, min(a["x1"], b["x1"]) - max(a["x0"], b["x0"]))
    iy = max(0.0, min(a["y1"], b["y1"]) - max(a["y0"], b["y0"]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    area_a = max(1.0, (a["x1"] - a["x0"]) * (a["y1"] - a["y0"]))
    area_b = max(1.0, (b["x1"] - b["x0"]) * (b["y1"] - b["y0"]))
    return inter / min(area_a, area_b)


def boxes_intersect(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5


def box_contains(a, b):
    return a[0] <= b[0] + 0.5 and a[1] <= b[1] + 0.5 and a[2] >= b[2] - 0.5 and a[3] >= b[3] - 0.5


def collect(sess, cases, anchor_id):
    snaps = {}
    ground_css = "rgb(%d, %d, %d)" % SPEC_GROUND
    for base in BASES:
        for vp in VIEWPORTS:
            page = sess.new_page(vp)
            for name in PAGES:
                query = ("id=" + anchor_id) if name == "case.html" else ""
                sess.open(page, base, name, query)
                snap = page.evaluate(JS_COLLECT, {"ground": ground_css})
                png = page.screenshot(full_page=True)
                snap["stats"] = sess.stats(png)
                snap["errors"] = list(page.errors)
                snap["external"] = sess.external(page, base)
                snaps[(base, vp, name)] = snap
            page.context.close()
    return snaps


def visual_checks(rep, sess, snaps, declared):
    declared_set = set(declared.values())

    with rep.block("A5"):
        # ---- A5.b 各页标题
        titles = [snaps[("http", VIEWPORTS[0], n)]["geo"]["title"] for n in PAGES]
        bad_titles = [t for t in titles if not ("企业官网" in t and "Visual Coding 网站开发" in t and "专家" in t)]
        rep.add("A5.b", not bad_titles, "四页标题都含场景、题型、难度；实测 不符 %d 页" % len(bad_titles))

    with rep.block("V1"):
        # ---- V1
        hscroll = [k for k, s in snaps.items() if s["geo"]["sw"] > s["geo"]["cw"]]
        rep.add("V1.a", not hscroll, "四页在两个视口下都没有横向滚动条；实测 文档宽 ≤ 视口宽 %d/%d" % (len(snaps) - len(hscroll), len(snaps)))

        def first_screen(snap, keys):
            vh = snap["geo"]["vh"]
            boxes = [snap["first"][k] for k in keys if snap["first"].get(k)]
            boxes += snap["first"].get("rows", [])
            boxes += [b for b in snap["first"].get("controls", []) if b]
            inside = all(b[1] >= 0 and b[3] <= vh for b in boxes)
            clash = False
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    a, c = boxes[i], boxes[j]
                    if box_contains(a, c) or box_contains(c, a):
                        continue  # 控件在筛选容器里面，是包含关系，不是重叠
                    if boxes_intersect(a, c):
                        clash = True
            return inside and not clash and len(boxes) >= 2

        v1b = [first_screen(snaps[(b, vp, "cases.html")], ["filters", "readout"]) for b in BASES for vp in VIEWPORTS]
        rep.add("V1.b", all(v1b), "cases.html 的筛选控件（含五个控件与清空按钮自身）、读数条与前 3 行案例卡同屏且包围盒互不相交；实测 达标 %d/%d" % (sum(v1b), len(v1b)))
        v1c = []
        for b in BASES:
            for vp in VIEWPORTS:
                s = snaps[(b, vp, "index.html")]
                vh = s["geo"]["vh"]
                full = s["first"]["strip"] and abs(s["first"]["strip"][0]) < 1 and abs(s["first"]["strip"][2] - s["geo"]["vw"]) < 1
                inside = s["first"]["featured"] and s["first"]["featured"][3] <= vh and s["first"]["stripGrid"][3] <= vh
                v1c.append(bool(full and inside))
        rep.add("V1.c", all(v1c), "index.html 的数据条横向占满视口，数据条与精选案例表同屏；实测 达标 %d/%d" % (sum(v1c), len(v1c)))

    with rep.block("V2"):
        # ---- V2
        errs = sum(len(s["errors"]) for s in snaps.values())
        ext = sum(len(s["external"]) for s in snaps.values())
        rep.add("V2.a", errs == 0 and ext == 0,
                "四页 × 两种启动方式 × 两个视口：无控制台 error、无页面异常、无对外请求；实测 error %d、对外请求 %d" % (errs, ext))

        min_edge, worst_edge = 1e9, ""
        max_overlap, worst_overlap = 0.0, ""
        for key, s in snaps.items():
            w, h = s["geo"]["sw"], s["geo"]["sh"]
            for b in s["boxes"]:
                if b.get("control"):
                    continue
                edge = min(b["x0"], b["y0"], w - b["x1"], h - b["y1"])
                if edge < min_edge:
                    min_edge, worst_edge = edge, b["text"]
            all_boxes = s["boxes"]  # 文字节点与输入框、下拉、文本域一起查
            for i in range(len(all_boxes)):
                for j in range(i + 1, len(all_boxes)):
                    a, c = all_boxes[i], all_boxes[j]
                    if a["path"].startswith(c["path"] + "/") or c["path"].startswith(a["path"] + "/"):
                        continue
                    r = overlaps(a, c)
                    if r > max_overlap:
                        max_overlap, worst_overlap = r, a["text"] + " × " + c["text"]
        rep.add("V2.b", min_edge >= EDGE_MIN, "文字框离画面四边 ≥ 14px；实测 最小 %.1fpx（%s）" % (min_edge, worst_edge))
        rep.add("V2.c", max_overlap <= OVERLAP_MAX, "文字与文字、文字与控件、控件与控件的重叠 ≤ 较小框面积的 32%%；实测 最大 %.1f%%（%s）" % (max_overlap * 100, worst_overlap or "无重叠"))
        min_std = min(s["stats"]["std"] for s in snaps.values())
        rep.add("V2.d", min_std >= STD_MIN, "整页截图亮度标准差 ≥ 4.5；实测 最小 %.2f" % min_std)

    with rep.block("V3"):
        # ---- V3（计算样式）
        def style_ok(sample, key):
            got = sample
            want = SPEC[key]
            return got and abs(got["fs"] - want[0]) < 0.01 and abs(got["lh"] - want[1]) < 0.01 and got["fw"] == want[2]

        found, okc = {}, {}
        for s in snaps.values():
            for key in SPEC:
                if s["styles"].get(key):
                    found[key] = found.get(key, 0) + 1
                    okc[key] = okc.get(key, 0) + (1 if style_ok(s["styles"][key], key) else 0)
        all_levels = all(found.get(k, 0) > 0 and okc[k] == found[k] for k in SPEC)
        off_scale = set()
        for s in snaps.values():
            for b in s["boxes"]:
                if b["fs"] not in FS_SCALE:
                    off_scale.add(b["fs"])
        rep.add("V3.a", all_levels and not off_scale,
                "六档字号与行高等于规范，页面可见文字字号只落在这六档；实测 达标层级 %d/6、档外字号 %d 种"
                % (sum(1 for k in SPEC if found.get(k, 0) > 0 and okc[k] == found[k]), len(off_scale)))

        line_bad, line_n = 0, 0
        for key, s in snaps.items():
            st = s["styles"]
            if st.get("strip"):
                line_n += 1
                if not (abs(st["strip"]["bt"] - 2) < 0.01 and abs(st["strip"]["bb"] - 2) < 0.01):
                    line_bad += 1
            if st.get("readoutBox"):
                line_n += 1
                if abs(st["readoutBox"]["bt"] - 2) >= 0.01:
                    line_bad += 1
            if st.get("row"):
                line_n += 1
                if abs(st["row"]["bb"] - 1) >= 0.01:
                    line_bad += 1
            if st.get("panel"):
                line_n += 1
                if abs(st["panel"]["bt"] - 1) >= 0.01:
                    line_bad += 1
        rep.add("V3.b", line_n > 0 and line_bad == 0, "关键线条 2px、分隔线 1px；实测 不符 %d/%d 处" % (line_bad, line_n))

        sp_bad, sp_n = 0, 0
        for s in snaps.values():
            st = s["styles"]
            if st.get("filters"):
                sp_n += 1
                if abs(st["filters"]["gap"] - 12) >= 0.01:
                    sp_bad += 1
            if st.get("panel"):
                sp_n += 1
                if abs(st["panel"]["pt"] - 24) >= 0.01 or abs(st["panel"]["radius"] - 10) >= 0.01:
                    sp_bad += 1
            if st.get("control"):
                sp_n += 1
                if abs(st["control"]["radius"] - 10) >= 0.01:
                    sp_bad += 1
            if st.get("btn"):
                sp_n += 1
                if abs(st["btn"]["radius"] - 6) >= 0.01:
                    sp_bad += 1
        spacing = set()
        for s in snaps.values():
            spacing.update(s["spacing"])
        off_token = sorted(v for v in spacing if v not in SPACING_TOKENS)
        rep.add("V3.c", sp_n > 0 and sp_bad == 0 and not off_token,
                "间距与圆角等于规范（控件间距 12、面板内边距 24、圆角 10/6），margin、padding、gap 的非零值都在 4/8/12/16/24/32/48 里；实测 不符 %d/%d 处、档外间距 %d 种（%s）"
                % (sp_bad, sp_n, len(off_token), "、".join(str(v) for v in off_token) if off_token else "无"))

        prim = [s["styles"]["primary"] for s in snaps.values() if s["styles"].get("primary")]
        prim_ok = bool(prim) and all(norm_color(parse_color(p["bg"]))[:3] == SPEC_ACCENT for p in prim)
        rep.add("V3.d", prim_ok, "主操作按钮背景色等于强调色 #C2410C；实测 %s" % ("一致" if prim_ok else "不一致"))

    with rep.block("V4"):
        # ---- V4
        bp_max = max(s["stats"]["bp"] for s in snaps.values())
        bp_decl = [k for k, c in declared.items() if is_blue_purple(c)]
        rep.add("V4.a", bp_max < BLUE_PURPLE_MAX and not bp_decl,
                "蓝紫像素占比 < 12%% 且样式声明的色值不在蓝紫区；实测 最大占比 %.2f%%、声明色值命中 %d 个" % (bp_max * 100, len(bp_decl)))

        violations, n_colors = [], 0
        for key, s in snaps.items():
            for el in s["elements"]:
                for prop, val in el["props"].items():
                    c = parse_color(val)
                    if c is None or c[3] == 0:
                        continue
                    n_colors += 1
                    nc = norm_color(c)
                    if nc in declared_set:
                        continue
                    if hsv(nc)[1] <= NEUTRAL_SAT_MAX:
                        continue
                    violations.append("%s.%s %s=%s" % (el["tag"], el["cls"], prop, val))
        rep.add("V4.b", not violations, "可见元素的颜色都来自声明的 CSS 变量或属于低饱和中性色；实测 越界 %d/%d（%s）"
                % (len(violations), n_colors, violations[0] if violations else "无"))

        min_ratio, worst_text, low = 1e9, "", 0
        for s in snaps.values():
            for b in s["boxes"]:
                if b["contrast"] + 1e-9 < b["need"]:
                    low += 1
                if b["contrast"] < min_ratio:
                    min_ratio, worst_text = b["contrast"], b["text"]
        rep.add("V4.c", low == 0, "文字对比度达标（正文 ≥ 4.5:1，大字 ≥ 3:1）；实测 最低 %.2f:1（%s），不达标 %d 处" % (min_ratio, worst_text, low))

        accent_set = {SPEC_ACCENT, SPEC_ACCENT_INK}
        acc_bad, used_current, used_action = [], 0, 0
        for key, s in snaps.items():
            for el in s["elements"]:
                has = False
                for prop, val in el["props"].items():
                    c = parse_color(val)
                    if c and c[3] > 0 and norm_color(c)[:3] in accent_set:
                        has = True
                if has and el["accent"] not in ("current", "action"):
                    acc_bad.append("%s.%s" % (el["tag"], el["cls"]))
                if has and el["accent"] == "current":
                    used_current += 1
                if has and el["accent"] == "action":
                    used_action += 1
        rep.add("V4.d", not acc_bad and used_current > 0 and used_action > 0,
                "强调色只出现在当前项与主操作上，且两者都用了强调色；实测 越界 %d 处、当前项 %d 处、主操作 %d 处"
                % (len(acc_bad), used_current, used_action))

        body_lums = [luminance(norm_color(parse_color(s["bodyBg"]))[:3]) for s in snaps.values()]
        sat_hues = [hsv(c)[0] for c in declared.values() if hsv(c)[1] > NEUTRAL_SAT_MAX]
        hue_span = (max(sat_hues) - min(sat_hues)) if sat_hues else 0.0
        surf_bad, surf_n = 0, 0
        for s in snaps.values():
            for el in s["elements"]:
                c = parse_color(el["props"]["background"])
                if c and c[3] > 0 and norm_color(c)[:3] == SPEC_SURFACE:
                    surf_n += 1
                    if not (el["onGround"] or el["borderSides"] == 4):
                        surf_bad += 1
        rep.add("V4.e", min(body_lums) >= 0.8 and len(sat_hues) > 0 and hue_span <= 24 and surf_bad == 0,
                "底色是浅色、饱和色只有一个色相、近白面板有地面或四边描边；实测 底色亮度最小 %.2f、色相跨度 %.0f°、无托底面板 %d/%d"
                % (min(body_lums), hue_span, surf_bad, surf_n))


def detail_layout_check(rep, sess, anchor_id):
    """V1.d：展开一行后的版式——三项指标各自成组，计算器在指标右侧，展开区在首屏内。"""
    results = []
    for vp in VIEWPORTS:
        page = sess.new_page(vp)
        sess.open(page, "http", "cases.html")
        page.select_option("#f-industry", "物流园")
        page.select_option("#f-tier", "120")
        page.fill("#f-spaces", "80")
        page.fill("#f-hours", "6")
        settle(page)
        page.click("tr.case-row[data-id='%s'] .row-toggle" % anchor_id)
        settle(page)
        g = page.evaluate(JS_DETAIL_GEO)
        page.context.close()
        if not g or len(g["metrics"]) != 3:
            results.append(False)
            continue
        grouped = all(abs(m["label"][0] - m["value"][0]) < 1 and m["label"][3] <= m["value"][1] + 0.5 for m in g["metrics"])
        side = g["calcBox"][0] >= g["metricsBox"][2]
        inside = g["detailBox"][3] <= g["vh"]
        results.append(grouped and side and inside)
    rep.add("V1.d", all(results),
            "展开一行后，三项派生指标各自成组（标签在数值正上方），计算器在指标右侧，展开区在首屏内；实测 两个视口 %d/2 符合"
            % sum(1 for r in results if r))


def glyph_and_motion_checks(rep, sess):
    """V3.e 渲染帧字高、V3.f 动画。"""
    page = sess.new_page(VIEWPORTS[0])
    samples = {}
    for name, keys in (("cases.html", ("title", "body", "note", "readout")), ("index.html", ("section", "display"))):
        sess.open(page, "http", name)
        got = page.evaluate(JS_COLLECT, {"ground": "rgb(%d, %d, %d)" % SPEC_GROUND})["samples"]
        for key in keys:
            if got.get(key):
                samples[key] = (name, got[key])
    selectors = {"title": "h1.page-title", "section": "h2.section-title", "body": "p.page-lead",
                 "note": ".field-label", "display": "#h-payback", "readout": "#r-count"}
    ratios, missing = [], []
    for key in SPEC:
        if key not in samples:
            missing.append(key)
            continue
        name, s = samples[key]
        if name != page.url.rsplit("/", 1)[-1]:
            sess.open(page, "http", name)
        actual_png = page.locator(selectors[key]).first.screenshot()
        ink = [int(round(x)) for x in s["color"][:3]]
        bg = [int(round(x)) for x in s["bg"][:3]]
        actual = sess.ink(actual_png, ink)
        # 参照按规范里的字号、行高、字重渲染同一段文字；实测字高要跟规范比，不跟页面自己比
        spec_fs, spec_lh, spec_fw = SPEC[key]
        sess.analyzer.evaluate(JS_MAKE_REF, {"text": s["text"], "ff": s["ff"], "fs": spec_fs, "fw": spec_fw, "lh": spec_lh,
                                             "fvn": s["fvn"], "ink": ink, "bg": bg})
        ref_png = sess.analyzer.locator("#ref").screenshot()
        ref = sess.ink(ref_png, ink)
        ratios.append((actual / ref if ref else 0.0, key, actual, ref, spec_fs))
    page.context.close()
    min_ratio = min(r[0] for r in ratios) if ratios else 0.0
    worst = min(ratios) if ratios else (0.0, "", 0, 0, 0)
    rep.add("V3.e", not missing and len(ratios) == len(SPEC) and min_ratio >= GLYPH_MIN_RATIO,
            "渲染帧上量到的字高 ≥ 规范的 0.98 倍；实测 最小比值 %.3f（%s 档规范 %.1fpx，实测 %.1fpx / 按规范渲染 %.1fpx）"
            % (min_ratio, worst[1], worst[4], worst[2], worst[3]))

    page = sess.new_page(VIEWPORTS[0])
    sess.open(page, "http", "cases.html")
    static_linear = page.evaluate(JS_COLLECT, {"ground": "rgb(%d, %d, %d)" % SPEC_GROUND})["linear"]
    css_text = (REF / "assets" / "theme.css").read_text(encoding="utf-8")
    # 只看 transition / animation 声明里的 linear 关键字；linear-gradient 之类不算
    css_linear = any(re.search(r"(?<![\w-])linear(?![\w-])", v)
                     for v in re.findall(r"(?:transition|animation)[a-z-]*\s*:\s*([^;]+);", css_text))
    page.locator("tr.case-row .row-toggle").first.click()
    anims = page.evaluate(JS_ANIMS, ".detail")
    has_rise = any(a["name"] == "rise" for a in anims)

    def eff(a):
        # 浏览器把 CSS 动画的 animation-timing-function 记在关键帧上，效果层 easing 恒为 linear；过渡的缓动在效果层
        return a["easing"] if a["easing"] != "linear" else a["frameEasing"]

    easing_ok = all("linear" not in eff(a) and eff(a) not in ("", "ease") for a in anims)
    dur_ok = all(DUR_MIN - 0.5 <= a["duration"] <= DUR_MAX + 0.5 for a in anims)
    settle(page)
    page.emulate_media(reduced_motion="reduce")
    page.locator("tr.case-row").nth(1).locator(".row-toggle").click()
    reduced = page.evaluate(JS_ANIMS, ".detail")
    page.emulate_media(reduced_motion="no-preference")
    page.context.close()
    rep.add("V3.f", static_linear == 0 and not css_linear and bool(anims) and has_rise and easing_ok and dur_ok and len(reduced) == 0,
            "没有 linear 的过渡或动画；展开案例行时展开区确有动画（非线性、120–280ms）；减少动态效果时没有动画；实测 linear %d、样式含 linear %s、展开区动画 %d 个、时长与缓动%s、减少动态后 %d 个"
            % (static_linear, "是" if css_linear else "否", len(anims), "合格" if easing_ok and dur_ok else "不合格", len(reduced)))


# ---------------------------------------------------------------- 功能与定量断言

def probe(page, cases, industry="", tier="", sort="payback-asc", spaces=None, h10=None):
    m = page.evaluate(JS_STATE)
    exp = sort_cases(matched(cases, industry, tier, spaces, h10), sort)
    exp_ids = [c["case_id"] for c in exp]
    cells_bad, first_bad = 0, ""
    for row, c in zip(m["cells"], exp):
        want = expected_cells(c)
        if row != want:
            cells_bad += 1
            if not first_bad:
                first_bad = "%s：%s ≠ %s" % (c["case_id"], " | ".join(row), " | ".join(want))
    er = expected_readout(exp)
    ids_ok = m["ids"] == exp_ids
    readout_ok = (m["count"] == er["count"] and m["payback"] == er["payback"] and m["perpile"] == er["perpile"]
                  and m["uPaybackHidden"] == er["units_hidden"] and m["uPerPileHidden"] == er["units_hidden"]
                  and m["tableHidden"] == er["table_hidden"] and m["emptyHidden"] == er["empty_hidden"])
    return {"m": m, "exp": exp, "er": er, "ids_ok": ids_ok, "cells_bad": cells_bad, "first_bad": first_bad,
            "readout_ok": readout_ok, "n": len(exp), "ok": ids_ok and cells_bad == 0 and readout_ok}


def set_filters(page, industry="", tier="", sort="payback-asc", spaces=None, h10=None):
    page.click("#f-reset")
    if industry:
        page.select_option("#f-industry", industry)
    if tier:
        page.select_option("#f-tier", tier)
    if sort != "payback-asc":
        page.select_option("#f-sort", sort)
    if spaces is not None:
        page.fill("#f-spaces", str(spaces))
    if h10 is not None:
        page.fill("#f-hours", hours_text(h10))
    settle(page)


def est_months(c, spaces, h10):
    x = c["invest_cents"] / c["monthly_saving_cents"] * (c["parking_spaces"] / spaces) * (float(c["daily_hours"]) / (h10 / 10))
    return js_to_fixed(x, 1)


def pct(x):
    v = x * 100
    if abs(v) < 0.05:
        return "±0.0%"
    return ("+" if v > 0 else "-") + js_to_fixed(abs(v), 1) + "%"


def verdict_text(c, spaces, h10):
    ok_s = abs(spaces - c["parking_spaces"]) * 5 <= c["parking_spaces"]
    ok_h = abs(h10 - hours10(c)) * 5 <= hours10(c)
    return ("车位 " + pct((spaces - c["parking_spaces"]) / c["parking_spaces"])
            + "，时长 " + pct((h10 / 10 - float(c["daily_hours"])) / float(c["daily_hours"]))
            + "，" + ("在 ±20% 区间内" if ok_s and ok_h else "超出 ±20% 区间"))


def functional_checks(rep, sess, cases, anchor_id):
    anchor = next(c for c in cases if c["case_id"] == anchor_id)
    by_id = {c["case_id"]: c for c in cases}

    with rep.block("F1"):
        # ---- F1
        page = sess.new_page(VIEWPORTS[0])
        sess.open(page, "http", "cases.html")
        base = probe(page, cases)
        rep.add("F1.a", base["ids_ok"] and base["cells_bad"] == 0 and base["n"] == 40,
                "默认状态列出 40 行，8 个字段与 cases.csv 逐行一致；实测 %d 行、字段不符 %d 行（%s）"
                % (len(base["m"]["ids"]), base["cells_bad"], base["first_bad"] or "无"))

        detail_bad, detail_n = 0, 0
        for cid in base["m"]["ids"]:
            c = by_id[cid]
            page.click("tr.case-row[data-id='%s'] .row-toggle" % cid)
            d = page.evaluate(JS_DETAIL)
            detail_n += 1
            want = {"每车位投资": disp_per_space(c), "月节省每桩": disp_saving_per_pile(c), "每桩车位": disp_spaces_per_pile(c)}
            if not d or d["id"] != cid or d["metrics"] != want:
                detail_bad += 1
        rep.add("F1.b", detail_bad == 0 and detail_n == 40,
                "逐行展开后的每车位投资、月节省每桩、每桩车位与独立重算一致；实测 不符 %d/%d 行" % (detail_bad, detail_n))

        steps = []
        # 筛选条件已填车位与时长时，计算器带入筛选值
        mate = next(c["case_id"] for c in cases if c["case_id"] != anchor_id and c["industry"] == anchor["industry"]
                    and tier_id(c["power_kw"]) == tier_id(anchor["power_kw"]) and in_band(c, anchor["parking_spaces"], hours10(anchor)))
        set_filters(page, industry=anchor["industry"], tier=tier_id(anchor["power_kw"]), spaces=anchor["parking_spaces"], h10=hours10(anchor))
        page.click("tr.case-row[data-id='%s'] .row-toggle" % mate)
        dm = page.evaluate(JS_DETAIL)
        steps.append(dm["id"] == mate and dm["spaces"] == str(anchor["parking_spaces"]) and dm["hours"] == hours_text(hours10(anchor))
                     and dm["months"] == est_months(by_id[mate], anchor["parking_spaces"], hours10(anchor)))
        set_filters(page)
        page.click("tr.case-row[data-id='%s'] .row-toggle" % anchor_id)
        d0 = page.evaluate(JS_DETAIL)
        steps.append(d0["months"] == disp_payback(anchor).split(" ")[0] and d0["verdict"] == verdict_text(anchor, 80, 60))
        page.fill("#calc-spaces-" + anchor_id, "160")
        d1 = page.evaluate(JS_DETAIL)
        steps.append(d1["months"] == est_months(anchor, 160, 60) and d1["verdict"] == verdict_text(anchor, 160, 60))
        page.fill("#calc-hours-" + anchor_id, "12")
        d2 = page.evaluate(JS_DETAIL)
        steps.append(d2["months"] == est_months(anchor, 160, 120) and d2["verdict"] == verdict_text(anchor, 160, 120))
        page.fill("#calc-spaces-" + anchor_id, "88")
        page.fill("#calc-hours-" + anchor_id, "6.6")
        d3 = page.evaluate(JS_DETAIL)
        steps.append(d3["months"] == est_months(anchor, 88, 66) and d3["verdict"] == verdict_text(anchor, 88, 66))
        page.fill("#calc-spaces-" + anchor_id, "")
        d4 = page.evaluate(JS_DETAIL)
        steps.append(d4["months"] == "—" and d4["verdict"] == "请先填全车位与日均时长")
        page.fill("#calc-spaces-" + anchor_id, "0")
        d5 = page.evaluate(JS_DETAIL)
        steps.append(d5["spaces"] == "1" and d5["hint"] == HINT_SPACES_MIN and d5["months"] == est_months(anchor, 1, 66))
        rep.add("F1.c", all(steps),
                "行内计算器带入筛选值或案例自身值，按线性公式重算估算回收期，区间判定随之变化，清空与越界有提示；实测 7 个状态 %d/7 符合" % sum(1 for s in steps if s))

        d_anchor = page.evaluate(JS_DETAIL)
        a_open = d_anchor is not None and d_anchor["id"] == anchor_id
        other = next(i for i in base["m"]["ids"] if i != anchor_id)
        page.click("tr.case-row[data-id='%s'] .row-toggle" % other)
        d_other = page.evaluate(JS_DETAIL)
        only_other = d_other is not None and d_other["id"] == other and page.evaluate(JS_STATE)["detailCount"] == 1
        page.click("tr.case-row[data-id='%s'] .row-toggle" % other)
        closed = page.evaluate(JS_DETAIL) is None and page.evaluate(JS_STATE)["detailCount"] == 0
        rep.add("F1.d", a_open and only_other and closed, "展开另一行时前一行收起，再点同一行收起；实测 %s" % ("符合" if a_open and only_other and closed else "不符"))

    with rep.block("F2"):
        # ---- F2
        industries = []
        for c in cases:
            if c["industry"] not in industries:
                industries.append(c["industry"])
        bad, total = 0, 0
        for ind in industries:
            set_filters(page, industry=ind)
            p = probe(page, cases, industry=ind)
            total += 1
            if not (p["ok"] and p["n"] > 0 and all(by_id[i]["industry"] == ind for i in p["m"]["ids"])):
                bad += 1
        rep.add("F2.a", bad == 0, "选行业后只剩该行业的行；实测 %d 个行业，不符 %d 个" % (total, bad))
        bad, total = 0, 0
        for tid, lo, hi in TIERS:
            set_filters(page, tier=tid)
            p = probe(page, cases, tier=tid)
            total += 1
            if not (p["ok"] and p["n"] > 0 and all(lo <= by_id[i]["power_kw"] < hi for i in p["m"]["ids"])):
                bad += 1
        rep.add("F2.b", bad == 0, "选功率档后只剩落在该档区间的行；实测 %d 个档位，不符 %d 个" % (total, bad))
        combos = [("物流园", "120"), ("制造园", "60"), ("冷链园", "240")]
        bad = 0
        for ind, tid in combos:
            set_filters(page, industry=ind, tier=tid)
            if not probe(page, cases, industry=ind, tier=tid)["ok"]:
                bad += 1
        rep.add("F2.c", bad == 0, "行业与功率档同时选时取交集；实测 %d 组，不符 %d 组" % (len(combos), bad))

    with rep.block("F3"):
        # ---- F3
        def has_anchor(spaces, h10):
            p = probe(page, cases, spaces=spaces, h10=h10)
            return p["ok"], (anchor_id in p["m"]["ids"])

        f3a, f3b = [], []
        for spaces, want in ((96, True), (97, False), (64, True), (63, False)):
            set_filters(page, spaces=spaces)
            ok, inside = has_anchor(spaces, None)
            f3a.append(ok and inside == want)
        for h10, want in ((72, True), (73, False), (48, True), (47, False)):
            set_filters(page, h10=h10)
            ok, inside = has_anchor(None, h10)
            f3b.append(ok and inside == want)
        rep.add("F3.a", all(f3a), "车位相差恰好 20%% 计入、超过 20%% 不计入；实测 边界两侧 4 个状态 %d/4 符合" % sum(1 for s in f3a if s))
        rep.add("F3.b", all(f3b), "日均时长相差恰好 20%% 计入、超过 20%% 不计入；实测 边界两侧 4 个状态 %d/4 符合" % sum(1 for s in f3b if s))
        set_filters(page)
        p = probe(page, cases)
        # 手动删空两个输入框走的是另一条代码路径（不是「清空筛选」按钮），也要验
        set_filters(page, spaces=80, h10=60)
        filled = probe(page, cases, spaces=80, h10=60)
        page.fill("#f-spaces", "")
        settle(page)
        cleared_spaces = probe(page, cases, h10=60)
        page.fill("#f-hours", "")
        settle(page)
        cleared_both = probe(page, cases)
        manual_ok = (cleared_spaces["ok"] and cleared_both["ok"] and cleared_both["n"] == 40
                     and cleared_both["m"]["controls"]["spaces"] == "" and cleared_both["m"]["controls"]["hours"] == ""
                     and cleared_both["m"]["hint"] == HINT_DEFAULT)
        rep.add("F3.c", p["ok"] and p["n"] == 40 and manual_ok,
                "两个输入框留空表示不限：点「清空筛选」与手动删空两条路径都恢复全部；实测 按钮清空后 %d 行；填 80 / 6 时 %d 行，手动删空车位后 %d 行，再手动删空时长后 %d 行"
                % (p["n"], filled["n"], cleared_spaces["n"], cleared_both["n"]))

    with rep.block("F4"):
        # ---- F4
        bad, total = 0, 0
        for spaces, h10 in ((None, None), (80, 60)):
            for sid in SORTS:
                set_filters(page, sort=sid, spaces=spaces, h10=h10)
                p = probe(page, cases, sort=sid, spaces=spaces, h10=h10)
                total += 1
                if not (p["ids_ok"] and p["n"] > 1):
                    bad += 1
        rep.add("F4.a", bad == 0, "四种排序的顺序与独立计算一致（并列按编号）；实测 %d 组状态，不符 %d 组" % (total, bad))

    with rep.block("F5"):
        # ---- F5
        set_filters(page)
        before = page.screenshot()
        seq = [dict(industry="物流园"), dict(industry="物流园", tier="120"), dict(industry="物流园", tier="120", sort="perpile-desc"),
               dict(industry="物流园", tier="120", sort="perpile-desc", spaces=80), dict(industry="物流园", tier="120", sort="perpile-desc", spaces=80, h10=95)]
        f5_bad, diffs = 0, []
        for st in seq:
            set_filters(page, **st)
            p = probe(page, cases, **st)
            if not p["ok"]:
                f5_bad += 1
            after = page.screenshot()
            diffs.append(sess.diff(before, after))
            before = after
        rep.add("F5.a", f5_bad == 0, "五个控件逐个变化后，案例行与三处读数同时重算并与独立重算一致；实测 5 次变化，不符 %d 次" % f5_bad)
        rep.add("F5.b", min(diffs) > 0.002, "五次变化前后首屏截图都有像素差；实测 重绘像素占比 最小 %.2f%%、最大 %.2f%%" % (min(diffs) * 100, max(diffs) * 100))

    with rep.block("F6"):
        # ---- F6
        set_filters(page, industry="冷链园", tier="240", spaces=500)
        p = probe(page, cases, industry="冷链园", tier="240", spaces=500)
        m = p["m"]
        desc_ok = all(x in m["emptyDesc"] for x in ("行业 冷链园", "功率档 240 kW 档", "车位 500 个"))
        rep.add("F6.a", p["ok"] and p["n"] == 0 and m["tableHidden"] and not m["emptyHidden"] and m["emptyBox"][1] > 40 and desc_ok,
                "筛不出案例时表格隐藏、空状态可见并写明当前条件；实测 行数 %d、空状态高 %.0fpx、条件写明 %s" % (p["n"], m["emptyBox"][1], "是" if desc_ok else "否"))
        if page.evaluate(JS_STATE)["emptyHidden"]:
            rep.add("F6.b", False, "点「清空筛选」恢复全部；实测 空状态没有出现，点不到「清空筛选」")
        else:
            page.click("#empty-reset")
            settle(page)
            p = probe(page, cases)
            rep.add("F6.b", p["ok"] and p["n"] == 40, "点「清空筛选」恢复全部；实测 %d 行" % p["n"])
        page.fill("#f-spaces", "0")
        settle(page)
        p = probe(page, cases, spaces=1)
        m = p["m"]
        typed = m["controls"]["spaces"] == "1" and m["hint"] == HINT_SPACES_MIN and m["hintState"] == "warn" and m["hintBox"][1] > 10
        page.press("#f-spaces", "Tab")
        settle(page)
        m2 = page.evaluate(JS_STATE)
        kept = m2["controls"]["spaces"] == "1" and m2["hint"] == HINT_SPACES_MIN
        page.fill("#f-spaces", "-3")
        settle(page)
        m3 = page.evaluate(JS_STATE)
        neg = m3["controls"]["spaces"] == "1" and m3["hint"] == HINT_SPACES_MIN
        rep.add("F6.c", p["ok"] and typed and kept and neg,
                "车位填 0 或负数后输入框显示 1 并出提示，失焦后提示仍在；实测 输入框「%s」、提示「%s」、失焦后提示%s、填负数后输入框「%s」、行数 %d"
                % (m["controls"]["spaces"], m["hint"], "仍在" if kept else "消失", m3["controls"]["spaces"], p["n"]))

        page.fill("#f-spaces", "600")
        settle(page)
        p = probe(page, cases, spaces=500)
        hint_ok = p["m"]["hint"] == HINT_SPACES_MAX and p["m"]["hintState"] == "warn"
        page.press("#f-spaces", "Tab")
        settle(page)
        max_text = page.evaluate(JS_STATE)["controls"]["spaces"]
        page.fill("#f-spaces", "80.4")
        settle(page)
        p2 = probe(page, cases, spaces=80)
        frac_ok = p2["ok"] and p2["m"]["hint"] == "车位需为整数，已按 80 个车位计算。"
        page.press("#f-spaces", "Tab")
        settle(page)
        frac_text = page.evaluate(JS_STATE)["controls"]["spaces"]
        rep.add("F6.d", p["ok"] and hint_ok and max_text == "500" and frac_ok and frac_text == "80",
                "车位填 600 时按 500 计算并提示，失焦后输入框显示 500；车位填 80.4 时按 80 计算并提示，失焦后输入框显示 80；实测 上限提示%s、输入框「%s」；小数提示%s、输入框「%s」"
                % ("已出" if hint_ok else "未出", max_text, "已出" if frac_ok else "未出", frac_text))

        page.fill("#f-hours", "0")
        settle(page)
        p = probe(page, cases, h10=5)
        lo_ok = p["ok"] and p["m"]["hint"] == HINT_HOURS_MIN
        page.press("#f-hours", "Tab")
        settle(page)
        lo_text = page.evaluate(JS_STATE)["controls"]["hours"]
        page.fill("#f-hours", "30")
        settle(page)
        p = probe(page, cases, h10=240)
        hi_ok = p["ok"] and p["m"]["hint"] == HINT_HOURS_MAX
        page.press("#f-hours", "Tab")
        settle(page)
        hi_text = page.evaluate(JS_STATE)["controls"]["hours"]
        rep.add("F6.e", lo_ok and hi_ok and lo_text == "0.5" and hi_text == "24.0",
                "日均时长越界钳制到 0.5 或 24 并提示；实测 下界提示%s、输入框「%s」；上界提示%s、输入框「%s」"
                % ("已出" if lo_ok else "未出", lo_text, "已出" if hi_ok else "未出", hi_text))
        page.context.close()

    with rep.block("F7", "Q1", "Q2"):
        # ---- F7 / Q1.b / Q2.b：40 个案例页
        page = sess.new_page(VIEWPORTS[0])
        facts_bad, derived_bad, pb_bad, pp_bad = 0, 0, 0, 0
        for c in cases:
            sess.open(page, "http", "case.html", "id=" + c["case_id"])
            d = page.evaluate(JS_CASE)
            facts = dict(d["facts"])
            want_facts = {"案例编号": c["case_id"], "行业": c["industry"], "功率": "%d kW" % c["power_kw"], "桩数": str(c["pile_count"]),
                          "车位": str(c["parking_spaces"]), "日均时长": disp_hours(c), "投资": "¥" + fmt_int(c["invest_cents"] // 100),
                          "月节省": "¥" + fmt_int(c["monthly_saving_cents"] // 100)}
            derived = dict(d["derived"])
            want_derived = {"回收期": disp_payback(c), "单桩投资": disp_perpile(c), "每车位投资": disp_per_space(c),
                            "月节省每桩": disp_saving_per_pile(c), "每桩车位": disp_spaces_per_pile(c)}
            if facts != want_facts:
                facts_bad += 1
            if derived != want_derived:
                derived_bad += 1
            if derived.get("回收期") != want_derived["回收期"]:
                pb_bad += 1
            if derived.get("单桩投资") != want_derived["单桩投资"]:
                pp_bad += 1
        rep.add("F7.a", facts_bad == 0 and derived_bad == 0,
                "40 个案例页的 8 项基础数据与 5 项派生指标与独立重算一致；实测 基础数据不符 %d 页、派生指标不符 %d 页" % (facts_bad, derived_bad))
        rep.add("Q1.b", pb_bad == 0, "40 个案例页的回收期等于 invest_cents ÷ monthly_saving_cents（一位小数）；实测 不符 %d 页" % pb_bad)
        rep.add("Q2.b", pp_bad == 0, "40 个案例页的单桩投资等于 invest_cents ÷ pile_count（整数元）；实测 不符 %d 页" % pp_bad)

        sess.open(page, "http", "case.html", "id=" + anchor_id)
        page.click("#case-add")
        d = page.evaluate(JS_CASE)
        added = d["store"] == json.dumps([anchor_id]) and d["badge"] == "1" and not d["badgeHidden"] and d["add"] == "已在咨询单，点此移除" and d["pressed"] == "true" and d["hint"] == "已加入咨询单，共 1 个案例。"
        page.click("#case-add")
        d = page.evaluate(JS_CASE)
        removed = d["store"] == "[]" and d["badgeHidden"] and d["add"] == "加入咨询单" and d["hint"] == ""
        page.click("#case-add")
        rep.add("F7.b", added and removed, "加入与移除咨询单都写进 localStorage，页眉徽标计数随之变化；实测 加入%s、移除%s" % ("符合" if added else "不符", "符合" if removed else "不符"))

        sess.open(page, "http", "case.html", "id=CS-999")
        d = page.evaluate(JS_CASE)
        rep.add("F7.c", d["missingHidden"] is False and d["contentHidden"] is True, "编号不存在时出「没有找到这个案例」；实测 %s" % ("符合" if not d["missingHidden"] and d["contentHidden"] else "不符"))

        sess.open(page, "http", "cases.html")
        st = dict(industry="物流园", tier="120", spaces=80, h10=60)
        set_filters(page, **st)
        before_state = page.evaluate(JS_STATE)
        page.click("tr.case-row[data-id='%s'] td:last-child a" % before_state["ids"][0])
        page.wait_for_load_state("load")
        settle(page)
        d = page.evaluate(JS_CASE)
        page.click("#case-back")
        page.wait_for_load_state("load")
        settle(page)
        after = page.evaluate(JS_STATE)
        kept = (after["ids"] == before_state["ids"] and after["controls"] == before_state["controls"] and after["count"] == before_state["count"])
        rep.add("F7.d", kept and d["back"].startswith("cases.html?"), "从案例库进案例页再返回，筛选条件与结果保留；实测 %s" % ("保留" if kept else "未保留"))
        page.context.close()

        page = sess.new_page(VIEWPORTS[0], init="Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('denied', 'SecurityError'); } });")
        sess.open(page, "http", "case.html", "id=" + anchor_id)
        page.click("#case-add")
        sess.open(page, "http", "contact.html")
        d = page.evaluate(JS_CONTACT)
        rep.add("F7.e", len(d["items"]) == 1 and anchor_id in d["items"][0] and not d["sendDisabled"],
                "本机存储不可用时，同一标签页内咨询单仍能带到合作咨询页；实测 咨询单 %d 项" % len(d["items"]))
        page.context.close()

    with rep.block("F8"):
        # ---- F8
        page = sess.new_page(VIEWPORTS[0])
        sess.open(page, "http", "contact.html")
        d = page.evaluate(JS_CONTACT)
        empty_state = d["sendDisabled"] and d["emptyHidden"] is False and d["listHidden"] is True
        page.click(".step-tab[data-step='3']")
        d3 = page.evaluate(JS_CONTACT)
        page.click(".step[data-step='3'] [data-go='2']")
        d2 = page.evaluate(JS_CONTACT)
        page.click(".step[data-step='2'] [data-go='3']")
        d3b = page.evaluate(JS_CONTACT)
        page.click(".step-tab[data-step='1']")
        d1 = page.evaluate(JS_CONTACT)

        def visible_steps(dd):
            return [s["n"] for s in dd["steps"] if not s["hidden"]]

        tabs_ok = (visible_steps(d3) == [3] and visible_steps(d2) == [2] and visible_steps(d3b) == [3] and visible_steps(d1) == [1]
                   and [t["n"] for t in d3["tabs"] if t["current"]] == [3] and [t["n"] for t in d3["tabs"] if t["accent"]] == [3])
        rep.add("F8.a", tabs_ok, "三个步骤可以点标签跳段，也可以上一步、下一步；实测 %s" % ("符合" if tabs_ok else "不符"))

        page.click(".step-tab[data-step='3']")
        page.evaluate("() => document.getElementById('contact-form').requestSubmit(document.getElementById('c-send'))")
        after_click = page.evaluate(JS_CONTACT)
        rep.add("F8.c", empty_state and after_click["successHidden"] and after_click["sendDisabled"],
                "咨询单为空时发送按钮禁用且点击无效；实测 禁用 %s、点击后仍无成功态 %s" % (d["sendDisabled"], after_click["successHidden"]))

        sess.open(page, "http", "case.html", "id=" + anchor_id)
        page.click("#case-add")
        sess.open(page, "http", "contact.html")
        page.click(".step-tab[data-step='3']")
        page.click("#c-send")
        e1 = page.evaluate(JS_CONTACT)
        want_err = {"name": "请填写姓名（2–20 个字）。", "phone": "请填写 11 位手机号或区号-座机号。", "email": "请填写有效的邮箱地址。", "note": "请填写留言（10–500 个字）。"}
        step_of = {"name": 2, "phone": 2, "email": 2, "note": 3}
        good = {"name": "张三", "phone": "13800138000", "email": "zhang@example.com",
                "note": "我们园区有八十个车位，想了解 120 kW 档的方案与报价，麻烦安排勘测。"}
        bad = {"name": ["张", "张" * 21], "phone": ["12345", "1380013800"], "email": ["zhang@example", "zhang"],
               "note": ["太短", "长" * 501]}
        err_ok = all(e1["errs"][k]["text"] == want_err[k] and e1["errs"][k]["invalid"] for k in want_err) and visible_steps(e1) == [2] and e1["successHidden"]
        for key in ("name", "phone", "email", "note"):
            page.click(".step-tab[data-step='%d']" % step_of[key])
            page.fill("#c-" + key, good[key])
        rounds = []
        for key in ("name", "phone", "email", "note"):
            for value in bad[key]:
                page.click(".step-tab[data-step='%d']" % step_of[key])
                page.fill("#c-" + key, value)
                page.click(".step-tab[data-step='3']")
                page.click("#c-send")
                dd = page.evaluate(JS_CONTACT)
                rounds.append(dd["errs"][key]["text"] == want_err[key] and dd["errs"][key]["invalid"]
                              and not any(dd["errs"][k]["invalid"] for k in want_err if k != key)
                              and visible_steps(dd) == [step_of[key]] and dd["successHidden"])
            page.click(".step-tab[data-step='%d']" % step_of[key])
            page.fill("#c-" + key, good[key])
        page.click(".step-tab[data-step='2']")
        page.fill("#c-phone", "010-88886666")
        page.click(".step-tab[data-step='3']")
        page.fill("#c-note", "太短")
        page.click("#c-send")
        dl = page.evaluate(JS_CONTACT)
        landline_ok = not dl["errs"]["phone"]["invalid"] and dl["errs"]["note"]["invalid"] and dl["successHidden"]
        page.click(".step-tab[data-step='2']")
        page.fill("#c-phone", good["phone"])
        page.click(".step-tab[data-step='3']")
        page.fill("#c-note", good["note"])
        rev = page.evaluate(JS_CONTACT)["review"]
        page.click("#c-send")
        ok_state = page.evaluate(JS_CONTACT)
        summary_ok = all(x in ok_state["summary"] for x in (anchor_id, "张三", "13800138000", "zhang@example.com", "麻烦安排勘测"))
        success = (not ok_state["successHidden"] and ok_state["formHidden"] and ok_state["stepsHidden"] and summary_ok
                   and all(not ok_state["errs"][k]["invalid"] for k in want_err))
        page.click("#c-again")
        again = page.evaluate(JS_CONTACT)
        again_ok = again["successHidden"] and not again["formHidden"] and visible_steps(again) == [1] and again["values"]["name"] == "" and again["values"]["note"] == ""
        rep.add("F8.b", err_ok and all(rounds) and landline_ok,
                "四项查对逐项报错（含上下界），并跳到出错字段所在的步骤；实测 空表报错%s、8 个不通过值 %d/8 符合、座机号通过%s"
                % ("符合" if err_ok else "不符", sum(1 for r in rounds if r), "符合" if landline_ok else "不符"))
        rep.add("F8.d", success and again_ok, "查对通过后出成功态并列出咨询单与填写内容，「再填一份」回到第一步；实测 成功态%s、再填一份%s"
                % ("符合" if success else "不符", "符合" if again_ok else "不符"))
        rev_ok = ("姓名：张三" in rev and "咨询单：1 个案例（%s）" % anchor_id in rev and "联系电话：13800138000" in rev)
        page.click(".step-tab[data-step='3']")
        empty_rev = page.evaluate(JS_CONTACT)["review"]
        page.click(".step-tab[data-step='1']")
        page.click(".inq-item .btn")
        after_remove = page.evaluate(JS_CONTACT)
        page.click(".step-tab[data-step='3']")
        removed_rev = page.evaluate(JS_CONTACT)["review"]
        rep.add("F8.e", rev_ok and "姓名：未填" in empty_rev and after_remove["sendDisabled"] and "咨询单：空" in removed_rev,
                "查对预览随输入与咨询单变化；实测 填写后%s、清空后回到未填%s、移除后咨询单为空%s"
                % ("符合" if rev_ok else "不符", "符合" if "姓名：未填" in empty_rev else "不符", "符合" if "咨询单：空" in removed_rev else "不符"))
        page.context.close()

    with rep.block("Q1", "Q2"):
        # ---- Q1.a / Q2.a：40 行
        page = sess.new_page(VIEWPORTS[0])
        sess.open(page, "http", "cases.html")
        base = probe(page, cases)
        pb_bad = sum(1 for row, c in zip(base["m"]["cells"], base["exp"]) if row[8] != disp_payback(c))
        pp_bad = sum(1 for row, c in zip(base["m"]["cells"], base["exp"]) if row[9] != disp_perpile(c))
        rep.add("Q1.a", pb_bad == 0 and base["n"] == 40, "40 行的回收期等于 invest_cents ÷ monthly_saving_cents（一位小数）；实测 不符 %d 行" % pb_bad)
        rep.add("Q2.a", pp_bad == 0 and base["n"] == 40, "40 行的单桩投资等于 invest_cents ÷ pile_count（整数元）；实测 不符 %d 行" % pp_bad)

    with rep.block("Q3", "Q4", "Q5"):
        # ---- Q3 / Q4 / Q5：七组控件组合 + 首页数据条
        combos = [("", "", None, None), ("物流园", "", None, None), ("", "120", None, None), ("", "", 80, 60),
                  ("物流园", "120", 80, 60), ("制造园", "180", 100, 55), ("冷链园", "60", 150, 65)]
        c_bad = p_bad = a_bad = 0
        for ind, tid, spaces, h10 in combos:
            set_filters(page, industry=ind, tier=tid, spaces=spaces, h10=h10)
            p = probe(page, cases, industry=ind, tier=tid, spaces=spaces, h10=h10)
            if not (p["m"]["count"] == p["er"]["count"] and len(p["m"]["ids"]) == int(p["er"]["count"])):
                c_bad += 1
            if p["m"]["payback"] != p["er"]["payback"]:
                p_bad += 1
            if p["m"]["perpile"] != p["er"]["perpile"]:
                a_bad += 1
        rep.add("Q3.a", c_bad == 0, "七组控件组合下，读数条的匹配案例数 = 行数 = 独立重算的匹配数；实测 不符 %d/%d 组" % (c_bad, len(combos)))
        rep.add("Q4.a", p_bad == 0, "七组控件组合下，读数条的最短回收期等于匹配案例回收期的最小值；实测 不符 %d/%d 组" % (p_bad, len(combos)))
        rep.add("Q5.a", a_bad == 0, "七组控件组合下，读数条的平均单桩投资等于匹配案例 invest_cents 之和 ÷ pile_count 之和；实测 不符 %d/%d 组" % (a_bad, len(combos)))

        sess.open(page, "http", "index.html")
        home = page.evaluate("() => ({ payback: document.getElementById('h-payback').textContent, perpile: document.getElementById('h-perpile').textContent, spaces: document.getElementById('h-spaces').textContent, total: document.getElementById('h-total').textContent, rows: Array.from(document.querySelectorAll('#featured-body tr')).map(r => r.children[0].textContent.trim()) })")
        all_rows = sort_cases(cases, "payback-asc")
        best = min(cases, key=payback)
        want_home = {"payback": expect_fixed1(best["invest_cents"], best["monthly_saving_cents"]),
                     "perpile": fmt_int(expect_yuan(sum(c["invest_cents"] for c in cases), sum(c["pile_count"] for c in cases))),
                     "spaces": fmt_int(sum(c["parking_spaces"] for c in cases)), "total": str(len(cases))}
        rep.add("Q3.b", home["spaces"] == want_home["spaces"] and home["total"] == want_home["total"] and home["rows"] == [c["case_id"] for c in all_rows[:5]],
                "首页覆盖车位等于全量 parking_spaces 之和，案例总数与精选 5 行与独立重算一致；实测 %s / %s / %d 行" % (home["spaces"], home["total"], len(home["rows"])))
        rep.add("Q4.b", home["payback"] == want_home["payback"], "首页最短回收期等于全量最小值；实测 %s" % home["payback"])
        rep.add("Q5.b", home["perpile"] == want_home["perpile"], "首页平均单桩投资等于全量 invest_cents 之和 ÷ pile_count 之和；实测 %s" % home["perpile"])
    page.context.close()


def registry_checks(rep, rubric_text):
    """验收 3：rubric.md 与脚本实际执行的断言一一对应。"""
    ids = re.findall(r"^### ([VFQ]\d) ", rubric_text, re.M)
    rep.add("A3.a", sorted(ids) == sorted(CRITERIA), "rubric.md 的 17 条判据编号与脚本的判据表一致；实测 %d 条" % len(ids))
    listed = set()
    for m in re.finditer(r"断言：([A-Z]\d\.[a-z](?:、[A-Z]\d\.[a-z])*)。", rubric_text):
        listed.update(m.group(1).split("、"))
    ran = {aid for aid, _ok, _t in rep.items if aid[0] in "VFQ"}
    rep.add("A3.b", listed == ran, "rubric.md 列出的断言编号与脚本实际执行的断言编号一一对应；实测 列 %d 条、执行 %d 条、差 %d 条"
            % (len(listed), len(ran), len(listed ^ ran)))
    covered = {aid.split(".")[0] for aid in ran}
    rep.add("A3.c", all(k in covered for k in CRITERIA), "每条判据至少有一条断言被执行；实测 覆盖 %d/%d 条" % (len([k for k in CRITERIA if k in covered]), len(CRITERIA)))


# ---------------------------------------------------------------- 主流程

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")  # 重定向到文件时也写 LF，不随平台变
    ap = argparse.ArgumentParser(description="橙砂能源官网自动判定")
    ap.add_argument("--siblings", default=None, help="各单交付目录的根路径；给了就与实际 02-inputs 文件比对，不给按脚本里的记录比对")
    args = ap.parse_args()

    rubric_text = (TASK / "04-rubric" / "rubric.md").read_text(encoding="utf-8")
    rep = Report(parse_listed(rubric_text))
    try:
        cases = load_cases()
        if len(cases) != 40 or len({c["case_id"] for c in cases}) != 40:
            raise Fail("cases.csv 不是 40 个不重复的案例")
        anchor = next((c for c in cases if c["parking_spaces"] == 80 and c["daily_hours"] == 6), None)
        if anchor is None:
            raise Fail("cases.csv 里没有 80 车位、6.0 小时的锚点案例")
        anchor_id = anchor["case_id"]

        if not static_checks(rep, cases, args.siblings):
            rep.flush()
            print("中止：验收 1 或文件清单不通过。")
            return 1

        sess = Session()
        try:
            css_text = (REF / "assets" / "theme.css").read_text(encoding="utf-8")
            declared = declared_colors(css_text)
            snaps = collect(sess, cases, anchor_id)
            visual_checks(rep, sess, snaps, declared)
            with rep.block("V1"):
                detail_layout_check(rep, sess, anchor_id)
            with rep.block("V3"):
                glyph_and_motion_checks(rep, sess)
            functional_checks(rep, sess, cases, anchor_id)
        finally:
            sess.close()
        registry_checks(rep, rubric_text)
    except Skip as exc:
        rep.flush()
        print("SKIP %s" % exc)
        return 2
    except AssertionError as exc:
        rep.flush()
        print("[FAIL] 期望值计算：%s" % exc)
        return 1
    except Fail as exc:
        rep.flush()
        print("[FAIL] 数据文件：%s" % exc)
        return 1
    except Exception as exc:  # 判定过程中出了脚本没料到的问题：算不通过，不算通过
        if os.environ.get("B1_DEBUG"):
            raise
        rep.flush()
        print("[FAIL] 判定过程异常：%s：%s" % (type(exc).__name__, str(exc).splitlines()[0][:160]))
        return 1

    rep.flush()
    done = rep.recorded()
    for cid, ids in rep.listed.items():
        for aid in ids:
            if aid not in done:
                rep.add(aid, False, "没有执行到这一条断言")
    crit = {k: all(ok for aid, ok, _t in rep.items if aid.split(".")[0] == k) for k in CRITERIA}
    acc = all(ok for aid, ok, _t in rep.items if aid[0] == "A")
    n_assert = len(rep.items)
    n_fail = len(rep.failed())
    print("合计：判据 %d/%d PASS（视觉 %d/4、功能 %d/8、定量 %d/5）；验收 A1–A5 %s；断言 %d 条，失败 %d 条"
          % (sum(1 for v in crit.values() if v), len(CRITERIA),
             sum(1 for k in crit if k[0] == "V" and crit[k]), sum(1 for k in crit if k[0] == "F" and crit[k]),
             sum(1 for k in crit if k[0] == "Q" and crit[k]), "PASS" if acc else "FAIL", n_assert, n_fail))
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
