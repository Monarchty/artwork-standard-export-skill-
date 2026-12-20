# SUBMISSION.md

## 好任务

本 Skill 面向“规范导出与文件检查”中的**「读技术要求 → 调已有作图脚本 → 导出目标格式 → 对真实落盘文件逐项预检」**任务。

- **适用对象与场景**：需要把 matplotlib 科研图稿交付为可投稿格式（TIFF/PDF/EPS）的科研人员
  或自动化作图流水线；技术要求在物理尺寸、分辨率、颜色模式、压缩、透明度、字体嵌入、线宽、
  文件大小上有明确约束的场景。
- **典型输入**：技术要求 JSON（12 个契约字段：`journal`/`file_name`/`format`/`width_mm`/
  `max_height_mm`/`dpi`/`color_mode`/`compression`/`transparency_allowed`/`fonts`/
  `min_line_width_pt`/`max_file_size_mb`），以及提供 `make_figure()`、返回 matplotlib
  `Figure` 的作图脚本。
- **期望产出**：符合要求的图文件（TIFF/PDF/EPS）、`preflight.json`（`file`/`checks` 对象/
  `all_pass`，每项含 `required`/`measured`/`pass`）、`result.json`。
- **明确不处理**：不新增科学数据分析、不重新设计科研内容；不从零生成作图脚本；不对矢量
  PDF/EPS 做 CMYK/灰度的伪转换；不支持 matplotlib 原生后端无法实现的文字转曲（见「好效果」）。
- **为什么值得做**：图稿“预览正常、导出后文字被裁/符号缺失/尺寸或颜色模式不达标”是投稿返工
  高发原因；把导出规范化和文件级实测固化为可执行脚本，能消除“照抄配置冒充实测”的虚假预检。

## 好作品

本 Skill 由 `SKILL.md`（入口说明）与 `export_artwork.py`（运行时脚本）组成：

- **归一化层** `normalize_requirements()`：以契约 12 字段为唯一准据，旧别名仅兜底；区分
  “宽度精确值”与“高度上限”两种语义；MB 按 1024×1024 换算；枚举归一到契约大小写。
- **导出层** `export_figure()`：宽度精确成图、高度按原图纵横比（超上限等比收缩）；TIFF 真实
  按 dpi 渲染并写 dpi 标签、LZW 压缩；`transparency_allowed=false` 时半透明按白底拼合后再
  去 alpha；`fonts=embed` 用 TrueType 子集嵌入 + CJK 逐字形回退；线宽抬升到下限。
- **实测层** `measure_tiff/measure_pdf/measure_eps`：全部重新打开落盘文件读取——TIFF 用
  Pillow，PDF 用 pymupdf(fitz)/pypdf + 内容流解析（fitz 缺失时正则兜底），EPS 解析
  PostScript。线宽从文件内描边操作符（`w`/`setlinewidth`）取最小值，不从 Figure 自测。
- **报告层** `build_preflight/build_result`：按 6.4 输出 `file`/`checks`（对象）/`all_pass`，
  键名与单位严格对齐契约；`all_pass` 与各项一致；失败路径也写合规骨架。

判断规则：单项 `pass` 全部为真则 `all_pass=true`；任一失败则如实为 `false` 并保留该项
`required`/`measured`。任何情况下不改写 `measured` 冒充通过。

## 好效果

在本地（Windows，Python 3.12，numpy/matplotlib/Pillow；fitz/pypdf 未安装，PDF 测量走正则
兜底路径）用自备样例按新契约实测，全部真实运行、真实文件回读：

1. TIFF / RGB / LZW / `transparency_allowed=false`：`all_pass=true`；半透明 `cos` 线白底拼合后
   实测像素 `(230,125,126)`，与公式 `0.6·#d62728 + 0.4·白` 理论值 `(230,125,126)` 完全一致；
   回读模式 RGB、无 alpha、dpi 标签 300、LZW。
2. PDF / `fonts=embed` / `min_line_width_pt=0.5` / `transparency_allowed=false`：`all_pass=true`；
   `width_mm` 实测 89.0（MediaBox）、`fonts` measured `TrueType`、`transparency` `none`、
   最小线宽 0.5（文件内 `w` 操作符实测）。
3. EPS / `fonts=embed` / `min_line_width_pt=0.5`：`all_pass=true`；`FontType 42`（TrueType）
   嵌入、`glyphshow` 文字可提取、最小 `setlinewidth` 0.5。
4. TIFF / Grayscale / 600 dpi：`all_pass=true`；模式 L、measured `Grayscale`、无 compression 键。
5. TIFF / RGB / `transparency_allowed=true`：`all_pass=true`；回读 RGBA，alpha 保留。
6. PDF / `fonts=outline`（反例）：`fonts.pass=false`（measured `TrueType` vs required `outline`），
   `all_pass=false`——如实标注 matplotlib 后端不支持文字转曲。
7. PDF / `max_file_size_mb=0.005`（反例）：`file_size_mb.pass=false`，`all_pass=false`。

已知限制（与 README 一致）：① `fonts="outline"`（文字转曲）matplotlib 原生后端不支持，脚本
如实报失败而非降级冒充；② EPS 后端不支持半透明；③ 矢量 CMYK/灰度不做伪转换；④ 评测环境用
fitz 主路径测量 PDF，本地用正则兜底路径验证，两条路径的输出结构一致、数值来自同一文件。
