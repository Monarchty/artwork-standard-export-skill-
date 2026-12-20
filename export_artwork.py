#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_artwork.py <要求.json> <作图脚本.py> <输出目录>

按 challenge-aa714625「规范导出与文件检查」评测契约（guide 6.2/6.3/6.4）工作：

- 读取 12 个契约字段（journal / file_name / format / width_mm / max_height_mm / dpi /
  color_mode / compression / transparency_allowed / fonts / min_line_width_pt /
  max_file_size_mb）；
- 调用 <作图脚本.py> 的 make_figure() 得到 matplotlib Figure；
- 导出 TIFF/PDF/EPS（精确宽度、白底拼合透明度、LZW、字体嵌入等）；
- 对**实际落盘文件**重新打开逐项实测；
- 写出 preflight.json（file / checks 对象 / all_pass）与 result.json。

评测环境约束：无外网、仅 matplotlib/numpy/Pillow/pymupdf(fitz)/pypdf、单案例 120 秒。
"""
import os
import re
import sys
import json
import zlib
import importlib
import importlib.util
import warnings

import matplotlib
matplotlib.use("Agg")
from matplotlib import rcParams  # noqa: E402
import numpy as np  # noqa: E402

try:  # Pillow
    from PIL import Image  # noqa: E402
except Exception:  # pragma: no cover
    Image = None

try:  # PyMuPDF
    import fitz  # noqa: E402
except Exception:  # pragma: no cover
    fitz = None

try:  # pypdf（兜底）
    import pypdf  # noqa: E402
except Exception:  # pragma: no cover
    pypdf = None

MM_PER_IN = 25.4
PT_PER_IN = 72.0
MB_BYTES = 1024 * 1024

RESULT_SCHEMA = "playground-result/v1"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _first(record, *keys, default=None):
    if not isinstance(record, dict):
        return default
    for k in keys:
        if k in record and record[k] is not None:
            return record[k]
    return default


def _to_float(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on", "enabled", "required", "preserve", "keep"):
            return True
        if s in ("0", "false", "no", "off", "disabled", "none", "drop", "flatten"):
            return False
    return default


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# 1. 输入归一化：以评测契约 12 字段为唯一准据，旧别名仅兜底
# ---------------------------------------------------------------------------

def normalize_requirements(req):
    if not isinstance(req, dict):
        raise ValueError("requirements 顶层必须是 JSON 对象")
    norm = {"_raw": req}

    norm["journal"] = _first(req, "journal", "journal_name")

    file_name = _first(req, "file_name", "filename", "output_file", "target_file")
    if not isinstance(file_name, str) or not file_name.strip():
        raise ValueError("requirements 缺少非空 file_name 字段")
    norm["file_name"] = file_name.strip()

    fmt = _first(req, "format", "file_format", "output_format", "type")
    if isinstance(fmt, str):
        fmt = fmt.strip().upper().lstrip(".")
        fmt = {"TIF": "TIFF", "TIFF": "TIFF", "PDF": "PDF", "EPS": "EPS"}.get(fmt, fmt)
    else:
        ext = os.path.splitext(norm["file_name"])[1].lstrip(".").upper()
        fmt = {"TIF": "TIFF", "TIFF": "TIFF", "PDF": "PDF", "EPS": "EPS"}.get(ext)
    if fmt not in ("TIFF", "PDF", "EPS"):
        raise ValueError("不支持或无法识别的格式: %r（file_name=%r）" % (fmt, norm["file_name"]))
    norm["format"] = fmt

    # 尺寸：宽度精确（mm）、高度上限（mm），旧写法兜底
    width_mm = _first(req, "width_mm", "width", "page_width_mm", "fig_width_mm")
    if width_mm is None:
        width_mm = _first(req, "width_cm")
        width_mm = _to_float(width_mm) * 10.0 if width_mm is not None else None
    norm["width_mm"] = _to_float(width_mm)

    max_height_mm = _first(req, "max_height_mm", "height", "page_height_mm", "max_height")
    if max_height_mm is None:
        max_height_mm = _first(req, "height_cm")
        max_height_mm = _to_float(max_height_mm) * 10.0 if max_height_mm is not None else None
    norm["max_height_mm"] = _to_float(max_height_mm)

    dpi = _first(req, "dpi", "resolution", "resolution_dpi")
    if isinstance(dpi, dict):
        dpi = _first(dpi, "x", "dpi", default=_first(dpi, "y"))
    norm["dpi"] = int(round(_to_float(dpi, 300)))

    cm = _first(req, "color_mode", "colorspace", "color_space", "colour_mode")
    if isinstance(cm, str):
        cm = cm.strip().lower()
        cm = {"rgb": "RGB", "cmyk": "CMYK", "grayscale": "Grayscale", "gray": "Grayscale",
              "grey": "Grayscale", "l": "Grayscale", "cmyk ": "CMYK"}.get(cm, cm.upper())
    elif isinstance(cm, dict):
        cm = _first(cm, "name", "mode")
        if isinstance(cm, str):
            cm = cm.strip().upper()
    norm["color_mode"] = cm if cm in ("RGB", "CMYK", "Grayscale") else None

    comp = _first(req, "compression", "tiff_compression", "compress")
    if isinstance(comp, str):
        comp = comp.strip().upper()
        if comp == "LZW":
            norm["compression"] = "LZW"
        elif comp in ("", "NONE", "NULL", "RAW"):
            norm["compression"] = None
        else:
            norm["compression"] = None  # 契约只认 LZW / null，其余如实归 none
    else:
        norm["compression"] = "LZW" if comp == "LZW" else None

    norm["transparency_allowed"] = _to_bool(
        _first(req, "transparency_allowed", "transparency", "alpha", "transparent",
               "preserve_alpha", "keep_alpha"), False)

    fonts = _first(req, "fonts", "font_mode")
    if isinstance(fonts, str):
        fonts = fonts.strip().lower()
        fonts = {"embed": "embed", "outline": "outline", "embedded": "embed"}.get(fonts, None)
    elif isinstance(fonts, bool):  # 旧写法：布尔 font_embed 兜底
        fonts = "embed" if fonts else None
    else:
        fonts = None
    norm["fonts"] = fonts

    lw = _first(req, "min_line_width_pt", "line_width", "linewidth", "min_line_width", "lw")
    norm["min_line_width_pt"] = _to_float(lw)

    mfs = _first(req, "max_file_size_mb", "max_size_mb", "file_size_limit_mb", "max_file_size")
    norm["max_file_size_mb"] = _to_float(mfs)
    # 旧写法：字节 / 字符串 "20MB" 兜底
    if norm["max_file_size_mb"] is None:
        raw_bytes = _first(req, "max_size_bytes", "file_size_limit", "max_size", "size_limit")
        if isinstance(raw_bytes, str) and raw_bytes.strip():
            mm = re.match(r"^\s*([0-9.]+)\s*(b|kb|mb|gb|kib|mib)?\s*$", raw_bytes.strip().lower())
            if mm:
                mult = {"b": 1, "kb": 1000, "kib": 1024, "mb": 1000 ** 2,
                        "mib": 1024 ** 2, "gb": 1000 ** 3}.get(mm.group(2), 1)
                norm["max_file_size_mb"] = float(mm.group(1)) * mult / MB_BYTES
        elif raw_bytes is not None:
            norm["max_file_size_mb"] = _to_float(raw_bytes) / MB_BYTES

    return norm


# ---------------------------------------------------------------------------
# 2. 字体与 rcParams
# ---------------------------------------------------------------------------

def _available_font_names():
    try:
        from matplotlib import font_manager
        return {f.name for f in font_manager.fontManager.ttflist}
    except Exception:  # pragma: no cover
        return set()


def _cjk_font_candidates():
    avail = _available_font_names()
    cands = ["Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Source Han Sans CN",
             "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Microsoft YaHei", "SimHei", "SimSun",
             "PingFang SC", "Hiragino Sans GB", "Arial Unicode MS", "Malgun Gothic"]
    return [c for c in cands if c in avail]


def apply_rcparams(req):
    primary = "DejaVu Sans"
    fallback = [primary] + _cjk_font_candidates() + ["DejaVu Sans"]
    seen = set()
    fallback = [f for f in fallback if not (f in seen or seen.add(f))]
    rcParams["font.family"] = fallback
    rcParams["font.sans-serif"] = fallback
    # 矢量字体嵌入：TrueType 子集（可编辑、可提取、非 Type 3）
    rcParams["pdf.fonttype"] = 42
    rcParams["ps.fonttype"] = 42
    # 线宽下限：先抬 rcParams 里的全局值
    lw = req.get("min_line_width_pt")
    if lw:
        for key in ("lines.linewidth", "patch.linewidth", "axes.linewidth", "grid.linewidth",
                    "xtick.major.width", "ytick.major.width",
                    "xtick.minor.width", "ytick.minor.width"):
            try:
                rcParams[key] = max(float(rcParams[key]), float(lw))
            except Exception:
                pass


def load_make_figure(script_path):
    script_path = os.path.abspath(script_path)
    script_dir = os.path.dirname(script_path)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    spec = importlib.util.spec_from_file_location("_artwork_make_figure", script_path)
    if spec is None or spec.loader is None:
        raise ImportError("无法解析作图脚本: %s" % script_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_artwork_make_figure"] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise RuntimeError("执行作图脚本失败: %s" % exc) from exc
    make_figure = getattr(module, "make_figure", None)
    if not callable(make_figure):
        for alt in ("main", "plot", "create_figure", "get_figure", "build_figure"):
            cand = getattr(module, alt, None)
            if callable(cand):
                make_figure = cand
                break
    if not callable(make_figure):
        raise AttributeError("作图脚本中缺少可调用的 make_figure(): %s" % script_path)
    return make_figure


def _all_artists(fig):
    seen = set()
    yield fig
    for a in fig.findobj():
        if id(a) not in seen:
            seen.add(id(a))
            yield a


# ---------------------------------------------------------------------------
# 3. 线宽抬升 + 透明度白底拼合（均为导出前的合规归一化）
# ---------------------------------------------------------------------------

def enforce_min_linewidth(fig, min_pt):
    if not min_pt or min_pt <= 0:
        return
    for a in _all_artists(fig):
        try:
            lw = a.get_linewidth()
            if isinstance(lw, (int, float)) and lw < min_pt:
                a.set_linewidth(min_pt)
        except Exception:
            pass
        try:
            lws = a.get_linewidths()
            if lws is not None:
                arr = np.asarray(lws, dtype=float)
                if arr.size and np.any(arr < min_pt):
                    a.set_linewidths(np.maximum(arr, min_pt))
        except Exception:
            pass


def _white_blend(color, alpha):
    from matplotlib.colors import to_rgba
    try:
        r, g, b, a = to_rgba(color, alpha)
    except Exception:
        return None
    if a <= 0.0:
        return (1.0, 1.0, 1.0, 0.0)  # 完全透明：保持不可见，但去掉半透明状态
    return (r * a + (1.0 - a), g * a + (1.0 - a), b * a + (1.0 - a), 1.0)


def flatten_alpha_white(fig):
    """transparency_allowed=false 时：把半透明艺术家按白底等效拼合，再去掉 alpha。"""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.collections import Collection
    from matplotlib.text import Text

    for artist in _all_artists(fig):
        alpha = artist.get_alpha()
        if alpha is None or not (isinstance(alpha, (int, float)) and 0.0 < alpha < 1.0):
            continue
        try:
            if isinstance(artist, Line2D):
                for getter, setter in (("get_color", "set_color"),
                                       ("get_markerfacecolor", "set_markerfacecolor"),
                                       ("get_markeredgecolor", "set_markeredgecolor")):
                    c = getattr(artist, getter)()
                    if isinstance(c, str) and c == "none":
                        continue
                    nb = _white_blend(c, alpha)
                    if nb is not None and nb[3] > 0.0:
                        getattr(artist, setter)(nb[:3])
                artist.set_alpha(1.0)
            elif isinstance(artist, Patch):
                fc = artist.get_facecolor()
                if not (isinstance(fc, str) and fc == "none"):
                    nb = _white_blend(fc, alpha)
                    if nb is not None and nb[3] > 0.0:
                        artist.set_facecolor(nb[:3])
                ec = artist.get_edgecolor()
                if not (isinstance(ec, str) and ec == "none"):
                    nb = _white_blend(ec, alpha)
                    if nb is not None and nb[3] > 0.0:
                        artist.set_edgecolor(nb[:3])
                artist.set_alpha(1.0)
            elif isinstance(artist, Collection):
                try:
                    fcs = artist.get_facecolors()
                    if fcs is not None and len(fcs):
                        nf = []
                        for c in fcs:
                            nb = _white_blend(c, alpha)
                            nf.append(nb[:3] if (nb is not None and nb[3] > 0.0) else c)
                        artist.set_facecolors(nf)
                except Exception:
                    pass
                try:
                    ecs = artist.get_edgecolors()
                    if ecs is not None and len(ecs):
                        ne = []
                        for c in ecs:
                            nb = _white_blend(c, alpha)
                            ne.append(nb[:3] if (nb is not None and nb[3] > 0.0) else c)
                        artist.set_edgecolors(ne)
                except Exception:
                    pass
                artist.set_alpha(1.0)
            elif isinstance(artist, Text):
                c = artist.get_color()
                nb = _white_blend(c, alpha)
                if nb is not None and nb[3] > 0.0:
                    artist.set_color(nb[:3])
                artist.set_alpha(1.0)
        except Exception:
            continue


def size_figure(fig, req):
    """宽度精确成图；高度按原图纵横比，超过 max_height_mm 时等比收缩。"""
    w_mm = req.get("width_mm")
    if not w_mm or w_mm <= 0:
        return
    try:
        ow, oh = fig.get_size_inches()
    except Exception:
        return
    if ow <= 0 or oh <= 0:
        return
    aspect = oh / ow
    w_in = w_mm / MM_PER_IN
    h_in = w_in * aspect
    hmax = req.get("max_height_mm")
    if hmax and h_in * MM_PER_IN > hmax:
        h_in = hmax / MM_PER_IN
        w_in = h_in / aspect
    fig.set_size_inches(w_in, h_in, forward=True)


# ---------------------------------------------------------------------------
# 4. 导出
# ---------------------------------------------------------------------------

def export_figure(fig, req, out_path):
    fmt = req["format"]
    dpi = req.get("dpi", 300)
    transparent = bool(req.get("transparency_allowed"))

    size_figure(fig, req)
    enforce_min_linewidth(fig, req.get("min_line_width_pt"))
    if not transparent:
        flatten_alpha_white(fig)

    if fmt == "TIFF":
        if Image is None:
            raise RuntimeError("缺少 Pillow，无法导出 TIFF")
        fig.set_dpi(dpi)
        fig.canvas.draw()
        buf = np.asarray(fig.canvas.buffer_rgba())
        if buf.ndim != 3 or buf.shape[2] != 4:
            raise RuntimeError("无法从 Figure 渲染 RGBA 缓冲区")
        target = req.get("color_mode") or "RGB"
        if not transparent:
            # 白底等效拼合后再去 alpha
            rgb = buf[..., :3].astype(np.float64)
            a = buf[..., 3:4].astype(np.float64) / 255.0
            comp = rgb * a + 255.0 * (1.0 - a)
            comp = np.clip(comp, 0.0, 255.0).astype(np.uint8)
            img = Image.fromarray(comp, "RGB")
            if target == "Grayscale":
                img = img.convert("L")
            elif target == "CMYK":
                img = img.convert("CMYK")
            # RGB 保持 RGB（已无 alpha）
        else:
            img = Image.fromarray(np.ascontiguousarray(buf), "RGBA")
            if target == "Grayscale":
                img = img.convert("LA")
            elif target == "CMYK":
                img = img.convert("CMYK")  # CMYK 无 alpha 通道，见 preflight 如实上报
            # RGB 保持 RGBA（RGB + alpha）
        comp = "tiff_lzw" if req.get("compression") == "LZW" else "raw"
        img.save(out_path, format="TIFF", dpi=(dpi, dpi), compression=comp)

    elif fmt == "PDF":
        fig.savefig(out_path, format="pdf", dpi=dpi, transparent=transparent,
                    metadata={"Creator": "export_artwork.py", "Producer": "matplotlib"})

    elif fmt == "EPS":
        fig.savefig(out_path, format="eps", dpi=dpi)

    else:  # pragma: no cover
        raise ValueError("未知格式: %s" % fmt)


# ---------------------------------------------------------------------------
# 5. 文件级实测（全部重新打开落盘文件，不照抄配置）
# ---------------------------------------------------------------------------

def _file_size_mb(path):
    return os.path.getsize(path) / MB_BYTES


def _tiff_color_mode(mode):
    if mode in ("RGBA", "RGB", "P", "PA"):
        return "RGB"
    if mode in ("L", "LA", "1", "I", "I;16", "F"):
        return "Grayscale"
    if mode in ("CMYK", "YCbCr"):
        return "CMYK"
    return mode


def measure_tiff(path):
    result = {"format": None, "width_mm": None, "height_mm": None, "dpi": None,
              "color_mode": None, "compression": None, "transparency": None,
              "file_size_mb": _file_size_mb(path), "has_bitmap": True}
    with open(path, "rb") as fh:
        magic = fh.read(4)
    if magic[:2] not in (b"II", b"MM"):
        result["format"] = "UNKNOWN"
        return result
    result["format"] = "TIFF"
    if Image is None:
        return result
    with Image.open(path) as im:
        w_px, h_px = im.size
        dpi_info = im.info.get("dpi", (72, 72))
        dpi_x = float(dpi_info[0]) if dpi_info else 72.0
        if dpi_x <= 0:
            dpi_x = 72.0
        mode = im.mode
        comp = im.info.get("compression", "raw")
        result["dpi"] = round(dpi_x, 3)
        result["width_mm"] = round(w_px / dpi_x * MM_PER_IN, 4)
        result["height_mm"] = round(h_px / dpi_x * MM_PER_IN, 4)
        result["color_mode"] = _tiff_color_mode(mode)
        result["compression"] = "LZW" if str(comp).lower().endswith("lzw") else (
            "none" if str(comp).lower() in ("raw", "none", "tiff_raw") else str(comp))
        result["transparency"] = "present" if (mode in ("RGBA", "LA", "PA")
                                               or "transparency" in im.info) else "none"
    return result


def _decompress_stream(raw):
    data = raw
    if data[:2] == b"\x78\x9c" or data[:2] == b"\x78\x01" or data[:2] == b"\x78\xda":
        try:
            data = zlib.decompress(data)
        except Exception:
            pass
    else:
        try:
            data = zlib.decompress(data)
        except Exception:
            data = raw
    return data


def _looks_like_content(stream):
    """内容流是 ASCII 图形操作符；字体/图像流多为二进制。用可打印 ASCII 占比区分。"""
    if not stream:
        return False
    n = min(len(stream), 4000)
    printable = sum(1 for b in stream[:n] if 32 <= b < 127 or b in (9, 10, 13))
    return printable / max(1, n) > 0.6


def _pdf_content_bytes(path):
    """只取页面内容流（避免字体/图像流污染正则）。优先 fitz，失败退化为启发式解压。"""
    if fitz is not None:
        try:
            doc = fitz.open(path)
            parts = []
            for page in doc:
                for xref in page.get_contents():
                    raw = doc.xref_stream(xref)
                    if raw:
                        parts.append(_decompress_stream(raw))
            doc.close()
            if parts:
                return b"\n".join(parts)
        except Exception:
            pass
    # 兜底：读原始 PDF，解压所有 FlateDecode 流，只保留 ASCII 内容流
    with open(path, "rb") as fh:
        data = fh.read()
    parts = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        dec = _decompress_stream(m.group(1))
        if _looks_like_content(dec):
            parts.append(dec)
    return b"\n".join(parts)


def _min_line_width_from_content(content):
    vals = []
    for m in re.finditer(rb"(?<![0-9.])([0-9.]+)[ \t\r\n]+w\b", content):
        try:
            v = float(m.group(1))
            if v > 1e-9:  # "0 w" 是发丝线/仅填充路径，非真实描边
                vals.append(v)
        except ValueError:
            continue
    return min(vals) if vals else None


def _transparency_from_content(content):
    if re.search(rb"/SMask\b", content):
        return "present"
    for m in re.finditer(rb"/(?:ca|CA)[ \t\r\n]+([0-9.]+)", content):
        try:
            if 0.0 < float(m.group(1)) < 1.0:
                return "present"
        except ValueError:
            continue
    return "none"


def measure_pdf(path):
    result = {"format": None, "width_mm": None, "height_mm": None, "page_count": None,
              "fonts": {"types": [], "embedded": None, "non_type3": None,
                        "extractable": None, "label": "none"},
              "min_line_width_pt": None, "transparency": None,
              "file_size_mb": _file_size_mb(path), "has_bitmap": False,
              "bitmap_dpi": None, "vector_preserved": True}
    with open(path, "rb") as fh:
        magic = fh.read(5)
    if not magic.startswith(b"%PDF"):
        result["format"] = "UNKNOWN"
        return result
    result["format"] = "PDF"
    content = _pdf_content_bytes(path)

    if fitz is not None:
        try:
            doc = fitz.open(path)
            result["page_count"] = len(doc)
            page = doc[0]
            result["width_mm"] = round(page.rect.width * MM_PER_IN / PT_PER_IN, 4)
            result["height_mm"] = round(page.rect.height * MM_PER_IN / PT_PER_IN, 4)

            ftypes, embedded, non_type3 = [], True, True
            label = "none"
            for f in page.get_fonts():
                # (xref, ext, type, basefont, name, encoding, ...)
                ftype = str(f[2]) if len(f) > 2 else "Unknown"
                ext = (f[1] or "") if len(f) > 1 else ""
                basefont = str(f[3]) if len(f) > 3 else ""
                name = str(f[4]) if len(f) > 4 else ""
                ftypes.append(ftype)
                if not ext:
                    embedded = False
                if ftype.lower() == "type3":
                    non_type3 = False
                blob = (ftype + " " + basefont + " " + name + " " + ext).lower()
                if "type3" in blob:
                    label = "Type3"
                elif ext == "ttf" or "truetype" in blob or "cidfonttype2" in blob or "type42" in blob:
                    label = "TrueType"
                elif ext in ("pfb", "cff", "otf") or "type1" in blob or "cidfonttype0" in blob:
                    if label != "TrueType":
                        label = "Type1"
            result["fonts"]["types"] = ftypes
            result["fonts"]["embedded"] = embedded
            result["fonts"]["non_type3"] = non_type3
            result["fonts"]["extractable"] = len(page.get_text().strip()) > 0
            result["fonts"]["label"] = label

            imgs = page.get_images(full=True)
            if imgs:
                result["has_bitmap"] = True
                min_dpi = None
                for img in imgs:
                    xref = img[0]
                    w_px = img[2] if len(img) > 2 else 0
                    h_px = img[3] if len(img) > 3 else 0
                    for r in page.get_image_rects(xref):
                        w_in, h_in = r.width / PT_PER_IN, r.height / PT_PER_IN
                        if w_in > 0 and h_in > 0:
                            d = min(w_px / w_in, h_px / h_in) if (w_px and h_px) else None
                            if d is not None:
                                min_dpi = d if min_dpi is None else min(min_dpi, d)
                result["bitmap_dpi"] = round(min_dpi, 2) if min_dpi is not None else None
            doc.close()
        except Exception:
            pass
    else:
        # 无 fitz/pypdf 时的原始字节兜底
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            mb = re.search(rb"/MediaBox\s*\[\s*([0-9.\-]+)\s+([0-9.\-]+)\s+([0-9.\-]+)\s+([0-9.\-]+)",
                           data)
            if mb:
                x1, y1, x2, y2 = (float(mb.group(i)) for i in (1, 2, 3, 4))
                result["width_mm"] = round((x2 - x1) * MM_PER_IN / PT_PER_IN, 4)
                result["height_mm"] = round((y2 - y1) * MM_PER_IN / PT_PER_IN, 4)
            ftypes = []
            if (b"/FontFile2" in data or b"/Subtype /CIDFontType2" in data
                    or b"/Subtype/CIDFontType2" in data or b"/Subtype /TrueType" in data
                    or b"/Subtype/TrueType" in data):
                ftypes.append("TrueType")
            if b"/Subtype /Type3" in data or b"/Subtype/Type3" in data:
                ftypes.append("Type3")
            if b"/Subtype /Type1" in data or b"/Subtype/Type1" in data:
                ftypes.append("Type1")
            result["fonts"]["types"] = ftypes
            result["fonts"]["embedded"] = (b"/FontFile2" in data or b"/FontFile3" in data
                                           or b"/FontFile" in data)
            result["fonts"]["non_type3"] = "Type3" not in ftypes
            result["fonts"]["label"] = ftypes[0] if ftypes else "none"
            # 文字可提取：解压后的内容流里存在文本显示操作符 Tj/TJ
            result["fonts"]["extractable"] = (b"Tj" in content or b"TJ" in content)
            result["page_count"] = len(re.findall(rb"/Type\s*/Page\b", data))
        except Exception:
            pass

    result["min_line_width_pt"] = _min_line_width_from_content(content)
    result["transparency"] = _transparency_from_content(content)
    # 矢量保留：内容流里存在路径操作符即视为矢量图元存在
    result["has_vector_paths"] = bool(re.search(rb"\b(?:m|l|c|re|S|f)\b", content))
    return result


def measure_eps(path):
    result = {"format": None, "width_mm": None, "height_mm": None,
              "fonts": {"types": [], "embedded": None, "non_type3": None,
                        "extractable": None, "label": "none"},
              "min_line_width_pt": None, "transparency": "none",
              "file_size_mb": _file_size_mb(path), "has_bitmap": False,
              "vector_preserved": True}
    with open(path, "rb") as fh:
        raw = fh.read()
    if not raw.lstrip()[:11].startswith(b"%!PS-Adobe"):
        result["format"] = "UNKNOWN"
        return result
    result["format"] = "EPS"
    text = raw.decode("latin-1", errors="replace")

    bb = re.search(r"%%BoundingBox:\s*(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)", text)
    if not bb:
        bb = re.search(r"%%BoundingBox:\s*\(atend\)", text)
        if bb:
            tail = re.search(r"%%BoundingBox:\s*(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)", text[::-1])
    if bb:
        try:
            x1, y1, x2, y2 = (float(bb.group(i)) for i in (1, 2, 3, 4))
            result["width_mm"] = round((x2 - x1) * MM_PER_IN / PT_PER_IN, 4)
            result["height_mm"] = round((y2 - y1) * MM_PER_IN / PT_PER_IN, 4)
        except (TypeError, ValueError):
            pass

    ftypes = []
    if "/FontType 42" in text or "TrueType" in text:
        ftypes.append("TrueType")
    if "/FontType 3" in text:
        ftypes.append("Type3")
    if "/FontType 1" in text:
        ftypes.append("Type1")
    result["fonts"]["types"] = ftypes
    result["fonts"]["embedded"] = ("%%BeginFont" in text) or ("FontType 42" in text) or ("TrueType" in text)
    result["fonts"]["non_type3"] = "Type3" not in ftypes
    result["fonts"]["extractable"] = bool(re.search(r"show\b", text))
    result["fonts"]["label"] = ftypes[0] if ftypes else "none"

    vals = []
    for m in re.finditer(r"(?<![0-9.])([0-9.]+)[ \t\r\n]+setlinewidth", text):
        try:
            vals.append(float(m.group(1)))
        except ValueError:
            continue
    result["min_line_width_pt"] = min(vals) if vals else None
    result["transparency"] = "none"  # PostScript 后端不支持透明度，半透明按不透明渲染
    result["has_vector_paths"] = bool(re.search(r"\b(?:moveto|lineto|curveto|closepath)\b", text))
    return result


def measure_file(path, fmt):
    if fmt == "TIFF":
        return measure_tiff(path)
    if fmt == "PDF":
        return measure_pdf(path)
    if fmt == "EPS":
        return measure_eps(path)
    return {"format": None, "file_size_mb": _file_size_mb(path)}


# ---------------------------------------------------------------------------
# 6. 预检报告与结果
# ---------------------------------------------------------------------------

def _num(v):
    return round(float(v), 4) if v is not None else None


def _fmt_num(v):
    """整数显示为整数，其余保留原数值（契约示例 required 用 89 / 240 / 5 这类整数）。"""
    if v is None:
        return None
    v = float(v)
    if abs(v - round(v)) < 1e-9:
        return int(round(v))
    return v


def build_preflight(req, measured):
    fmt = req["format"]
    checks = {}

    checks["format"] = {
        "required": fmt,
        "measured": measured.get("format"),
        "pass": measured.get("format") == fmt,
    }

    w_req = req.get("width_mm")
    w_meas = measured.get("width_mm")
    checks["width_mm"] = {
        "required": _fmt_num(w_req),
        "measured": _num(w_meas),
        "pass": (w_meas is not None and w_req is not None and abs(w_meas - w_req) <= 0.5),
    }

    h_req = req.get("max_height_mm")
    h_meas = measured.get("height_mm")
    checks["height_mm"] = {
        "required": ("<= %s" % _fmt_num(h_req)) if h_req is not None else None,
        "measured": _num(h_meas),
        "pass": (h_meas is not None and (h_req is None or h_meas <= h_req)),
    }

    mfs_req = req.get("max_file_size_mb")
    mfs_meas = measured.get("file_size_mb")
    checks["file_size_mb"] = {
        "required": ("<= %s" % _fmt_num(mfs_req)) if mfs_req is not None else None,
        "measured": round(mfs_meas, 3) if mfs_meas is not None else None,
        "pass": (mfs_meas is not None and (mfs_req is None or mfs_meas <= mfs_req)),
    }

    if fmt == "TIFF":
        dpi_req = req.get("dpi")
        dpi_meas = measured.get("dpi")
        checks["dpi"] = {
            "required": _fmt_num(dpi_req),
            "measured": _fmt_num(dpi_meas),
            "pass": (dpi_meas is not None and dpi_req is not None
                     and abs(dpi_meas - dpi_req) < 0.5),
        }
        cm_req = req.get("color_mode") or "RGB"
        cm_meas = measured.get("color_mode")
        checks["color_mode"] = {
            "required": cm_req,
            "measured": cm_meas,
            "pass": cm_meas == cm_req,
        }
        if req.get("compression") == "LZW":
            comp_meas = measured.get("compression")
            checks["compression"] = {
                "required": "LZW",
                "measured": comp_meas,
                "pass": comp_meas == "LZW",
            }

    if fmt in ("PDF", "EPS"):
        fonts_req = req.get("fonts")
        if fonts_req:
            f = measured.get("fonts") or {}
            label = f.get("label", "none")
            if fonts_req == "embed":
                fonts_pass = bool(f.get("embedded") and f.get("non_type3") and f.get("extractable"))
            else:  # outline：文件内无字体且无可提取文字
                fonts_pass = bool((not f.get("types")) and (not f.get("extractable")))
            checks["fonts"] = {
                "required": fonts_req,
                "measured": label,
                "pass": fonts_pass,
            }
        lw_req = req.get("min_line_width_pt")
        if lw_req is not None:
            lw_meas = measured.get("min_line_width_pt")
            checks["min_line_width_pt"] = {
                "required": ">= %s" % _fmt_num(lw_req),
                "measured": round(lw_meas, 3) if lw_meas is not None else None,
                "pass": (lw_meas is not None and lw_meas >= lw_req - 1e-9),
            }
        if fmt == "PDF" and measured.get("has_bitmap"):
            dpi_req = req.get("dpi")
            bd = measured.get("bitmap_dpi")
            checks["dpi"] = {
                "required": dpi_req,
                "measured": bd,
                "pass": (bd is not None and dpi_req is not None and bd >= dpi_req),
            }

    if not req.get("transparency_allowed"):
        t = measured.get("transparency")
        checks["transparency"] = {
            "required": "none",
            "measured": t,
            "pass": t == "none",
        }

    all_pass = all(bool(c.get("pass")) for c in checks.values())
    return {"file": req["file_name"], "checks": checks, "all_pass": all_pass}


def build_result(req, preflight):
    result = {
        "schema_version": RESULT_SCHEMA,
        "status": "success" if preflight["all_pass"] else "failed",
        "all_pass": preflight["all_pass"],
        "file": preflight.get("file"),
        "preflight_file": "preflight.json",
        "summary": ("all checks passed"
                    if preflight["all_pass"] else "one or more checks failed"),
    }
    if req.get("journal"):
        result["journal"] = req["journal"]
    return result


# ---------------------------------------------------------------------------
# 7. 失败路径（仍写合规骨架）
# ---------------------------------------------------------------------------

def _write_failure(out_dir, stage, exc, req):
    file_name = (req or {}).get("file_name", "")
    fmt = (req or {}).get("format", "")
    preflight = {
        "file": file_name,
        "checks": {
            "format": {"required": fmt or None, "measured": None, "pass": False},
        },
        "all_pass": False,
    }
    result = {
        "schema_version": RESULT_SCHEMA,
        "status": "failed",
        "all_pass": False,
        "file": file_name,
        "preflight_file": "preflight.json",
        "summary": "%s failed: %s" % (stage, exc),
    }
    try:
        _write_json(os.path.join(out_dir, "preflight.json"), preflight)
        _write_json(os.path.join(out_dir, "result.json"), result)
    except Exception:  # pragma: no cover
        pass


# ---------------------------------------------------------------------------
# 8. 主流程
# ---------------------------------------------------------------------------

def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2

    req_path, script_path, out_dir = argv[1], argv[2], argv[3]
    os.makedirs(out_dir, exist_ok=True)

    try:
        raw = load_json(req_path)
        req = normalize_requirements(raw)
    except Exception as exc:
        _write_failure(out_dir, "requirements", exc, None)
        return 1

    apply_rcparams(req)

    try:
        make_figure = load_make_figure(script_path)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fig = make_figure()
        if fig is None or not hasattr(fig, "savefig"):
            raise RuntimeError("make_figure() 没有返回 matplotlib Figure 对象")
    except Exception as exc:
        _write_failure(out_dir, "make_figure", exc, req)
        return 1

    figure_path = os.path.join(out_dir, req["file_name"])

    try:
        export_figure(fig, req, figure_path)
    except Exception as exc:
        _write_failure(out_dir, "export", exc, req)
        return 1

    try:
        measured = measure_file(figure_path, req["format"])
    except Exception as exc:
        measured = {"format": req["format"], "file_size_mb": None, "error": str(exc)}

    preflight = build_preflight(req, measured)
    result = build_result(req, preflight)

    _write_json(os.path.join(out_dir, "preflight.json"), preflight)
    _write_json(os.path.join(out_dir, "result.json"), result)

    print(json.dumps({
        "status": "success" if preflight["all_pass"] else "failed",
        "all_pass": preflight["all_pass"],
        "figure": figure_path,
        "preflight": os.path.join(out_dir, "preflight.json"),
        "result": os.path.join(out_dir, "result.json"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
