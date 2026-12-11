"""文本排版：等宽对齐、截断、图片渲染（有 Pillow 才用）。"""
from __future__ import annotations

import math
import os
import re
import tempfile
import time
import unicodedata


def w(text: str) -> int:
    """中文按 2 格算的显示宽度。"""
    total = 0
    for ch in str(text):
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


def pad(text: str, width: int, align: str = "left") -> str:
    text = str(text)
    space = max(0, width - w(text))
    if align == "right":
        return " " * space + text
    if align == "center":
        left = space // 2
        return " " * left + text + " " * (space - left)
    return text + " " * space


def table(headers: list[str], rows: list[list[str]], aligns: list[str] | None = None, sep: str = "  ") -> list[str]:
    if not rows:
        return []
    cols = len(headers)
    aligns = aligns or ["left"] * cols
    widths = [w(h) for h in headers]
    norm_rows = [[("" if c is None else str(c)) for c in (r + [""] * (cols - len(r)))[:cols]] for r in rows]
    for r in norm_rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], w(c))
    out = [sep.join(pad(h, widths[i], aligns[i]) for i, h in enumerate(headers)).rstrip()]
    out.append(sep.join("-" * widths[i] for i in range(cols)))
    for r in norm_rows:
        out.append(sep.join(pad(c, widths[i], aligns[i]) for i, c in enumerate(r)).rstrip())
    return out


def clip(text: str, max_lines: int, tail: str = "") -> str:
    lines = text.rstrip().splitlines()
    if len(lines) <= max_lines:
        return "\n".join(lines)
    kept = lines[: max_lines - 1]
    rest = len(lines) - len(kept)
    kept.append(tail or f"……还有 {rest} 行，加「全部」查看或缩小范围")
    return "\n".join(kept)


# ---------------- 图片 ----------------
_CELL = re.compile(r"\s{2,}")


def _cells(line: str) -> list[str]:
    return [c for c in _CELL.split(line.strip()) if c != ""]


def render_png(title: str, body_lines: list[str], out_dir: str | None = None) -> str | None:
    """把多行文本按列对齐画成 PNG，返回路径；没装 Pillow 返回 None。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None

    font_size = 26
    line_h = 42
    pad_x, pad_y = 40, 32
    gap = 26
    font = None
    for candidate in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.exists(candidate):
            try:
                font = ImageFont.truetype(candidate, font_size)
                break
            except Exception:
                continue
    if font is None:
        try:
            font = ImageFont.load_default()
        except Exception:
            return None

    rows = [_cells(l) for l in body_lines if str(l).strip()]
    ncols = max([1] + [len(r) for r in rows])
    col_w = [0.0] * ncols
    for r in rows:
        for i, c in enumerate(r):
            col_w[i] = max(col_w[i], font.getlength(c))
    title_w = font.getlength(title)
    content_w = sum(col_w) + gap * (ncols - 1)
    img_w = int(max(600, title_w, content_w) + pad_x * 2)
    img_h = int(pad_y * 2 + line_h * (len(rows) + 2) + 10)

    img = Image.new("RGB", (img_w, img_h), (250, 250, 248))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, img_w, 8], fill=(60, 130, 200))
    y = pad_y
    draw.text((pad_x, y), title, font=font, fill=(30, 40, 60))
    y += line_h
    draw.line([(pad_x, y - 10), (img_w - pad_x, y - 10)], fill=(212, 212, 206), width=2)
    for r in rows:
        x = pad_x
        for i, cell in enumerate(r):
            draw.text((x, y), cell, font=font, fill=(45, 45, 45))
            x += col_w[i] + gap
        y += line_h
    draw.text((pad_x, img_h - pad_y + 2), "ARK · RCON", font=font, fill=(155, 155, 150))

    out_dir = out_dir or tempfile.gettempdir()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"ark_{int(time.time() * 1000)}.png")
    img.save(path, "PNG")
    return path


def human_count(n: int) -> str:
    return f"{n}" if n < 1000 else f"{n / 1000:.1f}k"