# export_artwork.py — 规范导出与文件检查

把 matplotlib 科研图稿按评测契约导出为 TIFF/PDF/EPS，并对**实际落盘文件**逐项实测，
产出 `preflight.json` 与 `result.json`。评测器直接调用本脚本：

```bash
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

## 输入：要求.json（12 个契约字段）

| 字段 | 取值与含义 |
| --- | --- |
| `journal` | 期刊名称（备注） |
| `file_name` | 目标文件名（含扩展名） |
| `format` | `"TIFF"` / `"PDF"` / `"EPS"`（单页；矢量不得栅格化） |
| `width_mm` | 目标成图宽度 mm（实测误差 ±0.5 mm，内容不裁边） |
| `max_height_mm` | 高度上限 mm（尽量保持原图纵横比） |
| `dpi` | 300–1200；TIFF 真实渲染并写 dpi 标签；PDF/EPS 内嵌位图有效分辨率不低于此值 |
| `color_mode` | 仅 TIFF：`"RGB"` / `"CMYK"` / `"Grayscale"` |
| `compression` | 仅 TIFF：`"LZW"` 或 `null` |
| `transparency_allowed` | 布尔；false 时不得含半透明对象/软蒙版/Alpha 通道，半透明按 `c_out = αc + (1-α)·1` 白底拼合 |
| `fonts` | 仅 PDF/EPS：`"embed"`（嵌入非 Type 3、文字可提取）或 `"outline"`（全部转曲）；TIFF 为 `null` |
| `min_line_width_pt` | 仅 PDF/EPS：每条描边线宽不细于该值 pt；TIFF 为 `null` |
| `max_file_size_mb` | 文件大小上限 MB（1 MB = 1024×1024 字节） |

## 输出

1. **图文件**：名称 = `file_name`，落在 `<输出目录>/`。
2. **preflight.json**：

   ```json
   {
     "file": "Fig2.pdf",
     "checks": {
       "format":            {"required": "PDF",   "measured": "PDF",    "pass": true},
       "width_mm":          {"required": 89,      "measured": 89.0,     "pass": true},
       "height_mm":         {"required": "<= 240","measured": 71.2,     "pass": true},
       "file_size_mb":      {"required": "<= 5",  "measured": 0.018,    "pass": true},
       "fonts":             {"required": "embed", "measured": "TrueType","pass": true},
       "min_line_width_pt": {"required": ">= 0.5","measured": 0.5,      "pass": true},
       "transparency":      {"required": "none",  "measured": "none",   "pass": true}
     },
     "all_pass": true
   }
   ```

3. **result.json**：`{"schema_version": "playground-result/v1", "status", "all_pass",
   "file", "preflight_file", "summary", ...}`。

## 实测方法（全部来自真实文件）

- **TIFF**（Pillow）：像素尺寸 + dpi 标签 → 宽度/高度 mm；模式 → `RGB/CMYK/Grayscale`；
  压缩标签 → `LZW`/`none`；`RGBA/LA` 模式 → 透明度 present。
- **PDF**（pymupdf(fitz) 优先，pypdf/正则兜底）：MediaBox → mm；页数（须单页）；
  字体表（嵌入/非 Type 3/文字可提取）→ `TrueType`/`Type1`/`Type3`；内容流 `w` 操作符 →
  最小线宽；`/SMask` 或 `0<alpha<1` → 透明度；图像 XObject → 位图有效 dpi。
- **EPS**（PostScript 解析）：`%%BoundingBox` → mm；`/FontType 42` → TrueType 嵌入；
  `setlinewidth` → 最小线宽；`show`/`glyphshow` → 文字可提取。

## 导出策略

- 宽度精确 `width_mm`；高度按原图纵横比，超 `max_height_mm` 等比收缩。
- `transparency_allowed=false`：半透明艺术家白底拼合后置 alpha=1；TIFF 在 RGBA 渲染后
  白底合成再去 alpha 转目标模式（回读确认无 RGBA/LA）。
- `fonts=embed`：`pdf/ps.fonttype=42` 嵌入 TrueType 子集 + CJK 逐字形回退。
- 线宽：导出前抬升到 `min_line_width_pt`，报告值从文件描边实测。

## 明确限制（如实标注，不伪装）

1. **`fonts="outline"` 不支持**：matplotlib 的 PDF/EPS 后端无法把文字（尤其刻度标签）
   完整转曲为路径；脚本会按 embed 导出并如实报 `fonts.pass=false`。
2. **EPS 透明度**：PostScript 后端不支持半透明，`transparency_allowed=true` 时半透明按
   不透明渲染，报告如实回读。
3. **矢量 CMYK/灰度**：matplotlib 矢量后端出 RGB；TIFF 的 RGB→CMYK 是 Pillow 近似转换，
   报告如实标注。
4. 未在外部专业软件（Acrobat/Illustrator）中实际打开的兼容性，不作「已验证」声明。

## 依赖

环境预装：`numpy`、`matplotlib`、`Pillow`、`pymupdf`(`fitz`)、`pypdf`。脚本对 `fitz`/
`pypdf` 做了缺失兜底（正则解析），不联网安装任何包。
