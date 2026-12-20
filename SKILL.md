---
name: artwork-standard-export
description: 按评测契约（journal/file_name/format/width_mm/max_height_mm/dpi/color_mode/compression/transparency_allowed/fonts/min_line_width_pt/max_file_size_mb 共 12 字段）把 matplotlib 科研图稿规范导出为 TIFF/PDF/EPS，并对实际落盘文件逐项实测，产出 preflight.json（file/checks/all_pass）与 result.json。
---

# 科研图稿规范导出与文件检查

本 Skill 完成「读技术要求 → 调作图脚本 → 导出目标格式 → 对真实文件逐项预检」的闭环。
核心由本包内的 `export_artwork.py` 实现，评测器会直接执行它：

```bash
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

## 输入：`<要求.json>` 的 12 个契约字段

| 字段 | 含义 |
| --- | --- |
| `journal` | 期刊名称（备注，透传到 result.json，不参与判定） |
| `file_name` | 目标文件名（含扩展名） |
| `format` | `"TIFF"` / `"PDF"` / `"EPS"` |
| `width_mm` | 目标成图宽度 mm，实测误差 ±0.5 mm 内 |
| `max_height_mm` | 高度上限 mm，尽量保持原图纵横比 |
| `dpi` | 分辨率 300–1200（TIFF 真实渲染并写 dpi 标签） |
| `color_mode` | 仅 TIFF：`"RGB"` / `"CMYK"` / `"Grayscale"` |
| `compression` | 仅 TIFF：`"LZW"` 或 `null` |
| `transparency_allowed` | 布尔；false 时无半透明对象/软蒙版/Alpha 通道，半透明按白底拼合 |
| `fonts` | 仅 PDF/EPS：`"embed"` 或 `"outline"` |
| `min_line_width_pt` | 仅 PDF/EPS：每条描边线宽不低于该值 pt |
| `max_file_size_mb` | 文件大小上限 MB（1 MB = 1024×1024 字节） |

## 输出（写进 `<输出目录>`）

1. 按 `file_name` 命名的图文件；
2. `preflight.json`：`{"file": ..., "checks": {<键名>: {required, measured, pass}}, "all_pass": bool}`；
3. `result.json`：平台统一约定的结果文件。

`checks` 键名严格按契约：所有格式含 `format`/`width_mm`/`height_mm`/`file_size_mb`；
TIFF 加 `dpi`/`color_mode`（`compression=="LZW"` 再加 `compression`）；PDF/EPS 加
`fonts`/`min_line_width_pt`（PDF 含内嵌位图再加 `dpi`）；`transparency_allowed==false`
再加 `transparency`。单位：宽高 mm、线宽 pt、大小 MB、色彩 `"RGB"/"CMYK"/"Grayscale"`。

## 关键实现要点

- **全部 `measured` 来自重新打开真实落盘文件的读取**（TIFF 用 Pillow、PDF 用
  pymupdf(fitz)/pypdf + 内容流解析、EPS 解析 PostScript），不照抄配置、不自测 Figure。
- **尺寸**：宽度精确到 `width_mm`；高度按原图纵横比，超过 `max_height_mm` 时等比收缩。
- **透明度**：`transparency_allowed=false` 时把半透明艺术家按 `c_out = αc + (1-α)·1`
  白底等效拼合；TIFF 在 RGBA 渲染后白底合成再去 alpha 转 RGB/CMYK/Grayscale。
- **字体**：`embed` 用 `pdf/ps.fonttype=42` 嵌入 TrueType 子集（非 Type 3、文字可提取），
  并用具体字体名列表做逐字形回退（含 CJK）；`outline`（文字转曲）matplotlib 原生后端
  不支持，脚本如实导出 embed 并在 `fonts` 项报 `pass=false`，不伪装支持。
- **线宽**：导出前把低于 `min_line_width_pt` 的描边抬升到下限；报告中的最小值从文件内
  描边操作符（PDF `w`、EPS `setlinewidth`）实测。

## 环境约束

无外网；仅使用预装库 `matplotlib`/`numpy`/`Pillow`/`pymupdf(fitz)`/`pypdf`，不依赖
Ghostscript/Inkscape 等外部程序；单案例限时 120 秒。脚本不联网安装任何依赖。
