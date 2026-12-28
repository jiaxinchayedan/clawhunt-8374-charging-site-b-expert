# 橙砂能源 · 园区充电设施服务商官网（参考成品）

零构建、零外链的四页站点：首页、案例库、案例页、合作咨询。页面上的数字都从 `assets/cases.js` 算出，这份文件由 `tools/gen_data.py` 从 `02-inputs/cases.csv` 写出。

## 文件

| 文件 | 作用 |
|---|---|
| `index.html` | 首页：首屏整幅数据条（最短回收期、平均单桩投资、覆盖车位）与案例列表入口 |
| `cases.html` | 案例库：五个控件筛选、三处读数、表格行与行内计算器 |
| `case.html` | 案例页：按 `?id=` 列出基础数据与派生指标，可加入咨询单 |
| `contact.html` | 合作咨询：分步表单，本地查对后给出成功态 |
| `assets/theme.css` | 主题样式（色板、字号、间距、缓动都走 CSS 变量） |
| `assets/cases.js` | 页面读取的 40 个案例 |
| `assets/app.js` | 交互脚本 |

## 启动

任选一种，都不需要联网或安装依赖：

1. 双击 `index.html`。
2. 本地服务：在 `task/` 目录执行 `python -m http.server 4173 --directory 03-reference`；在仓库根目录执行 `python -m http.server 4173 --directory task/03-reference`。然后在浏览器打开终端里打印的地址。

## 判定

需要 Python 3 与 Playwright（`pip install playwright`，再 `playwright install chromium`）。

- 在 `task/` 目录：`python 04-rubric/check.py`
- 在仓库根目录：`python task/04-rubric/check.py`

脚本按自身位置定位文件，不依赖当前目录。全部通过时退出码 0；有判据不通过时退出码 1；缺 Playwright 或页面打不开时打印 SKIP 并以退出码 2 结束。

## 重新生成数据

- 在 `task/` 目录：`python tools/gen_data.py`
- 在仓库根目录：`python task/tools/gen_data.py`

脚本会重写 `02-inputs/cases.csv`、`03-reference/assets/cases.js` 和 `02-inputs/参考图-案例库.svg`。参数固定，重复运行逐字节一致。

## 页面行为

- 案例库默认列出全部 40 个案例；行业、功率档、排序、车位、日均时长任一变化，案例行与「匹配案例数」「最短回收期」「平均单桩投资」同时重算。
- 车位或日均时长与案例相差超过 20% 的案例不计入，恰好 20% 计入；留空表示不限。
- 车位填 0 或负数立即钳制为 1 并提示；超过 500 的按 500 计算，失焦或回车时输入框改写为 500 并提示；日均时长同理，范围 0.5–24 小时。
- 筛不出案例时出空状态，点「清空筛选」恢复全部。
- 点案例行展开：列出每车位投资、月节省每桩、每桩车位，并给出「按我的场地估算」计算器。
- 案例页的「加入咨询单」把案例编号存进本机（localStorage）；合作咨询页据此列出咨询单，为空时发送按钮禁用。
- 本机存储不可用时，咨询单在同一标签页内仍能带到合作咨询页。

## 已知限制

- 不含后台与邮件发送：合作咨询页只做本地查对，通过后给出成功态。
- 不含移动端适配：按 1440×900 与 1280×800 两种桌面视口设计与判定。
