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


_BUNDLED_FONT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "font_cjk.otf"
)

_CJK_FONTS = (
    _BUNDLED_FONT,
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
)


def _cjk_font(size: int):
    """只挑带中文的字体：挑不到就返回 None，让调用方退回文字，免得画出一堆方块。"""
    try:
        from PIL import ImageFont
    except Exception:
        return None
    for candidate in _CJK_FONTS:
        if os.path.exists(candidate):
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                continue
    return None


def image_backend() -> str:
    """图文卡片能不能画：返回 ok 或缺什么，启动时打日志用。"""
    try:
        import PIL  # noqa: F401
    except Exception:
        return "不可用（缺 Pillow）"
    if _cjk_font(24) is None:
        return "不可用（缺中文字体）"
    return "ok"


def render_png(title: str, body_lines: list[str], out_dir: str | None = None) -> str | None:
    """把多行文本画成一张卡片图，返回路径；没装 Pillow 或没有中文字体返回 None。"""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None

    title_font = _cjk_font(34)
    font = _cjk_font(24)
    small = _cjk_font(18)
    if font is None or title_font is None:
        return None

    line_h = 38
    pad_x, pad_y = 46, 40
    gap = 24

    # 表格里的 "-----" 分隔行画在图里很难看，直接丢掉
    body = [l for l in body_lines if str(l).strip() and not re.fullmatch(r"[-\s]+", str(l).strip())]
    rows = [_cells(l) for l in body]
    ncols = max([1] + [len(r) for r in rows])
    # 只有整行都是同一列数的才算表格行；单列的行按整行文字画，别把列宽撑坏
    full_rows = [r for r in rows if len(r) == ncols] if ncols > 1 else []
    col_w = [0.0] * ncols
    for r in full_rows:
        for i, c in enumerate(r):
            col_w[i] = max(col_w[i], font.getlength(c))
    title_w = title_font.getlength(title)
    content_w = (sum(col_w) + gap * (ncols - 1)) if full_rows else max(
        [font.getlength("".join(r)) for r in rows] + [0]
    )
    img_w = int(max(560, title_w, content_w) + pad_x * 2)
    img_h = int(pad_y * 2 + 56 + line_h * len(rows) + 32)

    card = Image.new("RGB", (img_w, img_h), (238, 241, 245))
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle([14, 14, img_w - 14, img_h - 14], radius=18, fill=(255, 255, 255))
    draw.rounded_rectangle([pad_x - 16, pad_y + 6, pad_x - 10, pad_y + 36], radius=3, fill=(72, 132, 196))

    y = pad_y
    draw.text((pad_x, y), title, font=title_font, fill=(28, 38, 52))
    y += 56
    draw.line([(pad_x, y - 14), (img_w - pad_x, y - 14)], fill=(234, 237, 241), width=2)

    for r in rows:
        if len(r) == 1 or ncols == 1:
            draw.text((pad_x, y), "  ".join(r), font=font, fill=(52, 58, 68))
        else:
            x = pad_x
            for i, cell in enumerate(r):
                draw.text((x, y), cell, font=font, fill=(52, 58, 68))
                x += col_w[i] + gap
        y += line_h
    if small is not None:
        draw.text((pad_x, img_h - pad_y - 22), "ARK · 6515", font=small, fill=(160, 168, 178))

    out_dir = out_dir or tempfile.gettempdir()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"ark_{int(time.time() * 1000)}.png")
    card.save(path, "PNG")

    # 只留最近 60 张，免得临时目录里堆一堆
    try:
        olds = sorted(
            (os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.startswith("ark_") and f.endswith(".png")),
            key=os.path.getmtime,
        )
        for f in olds[:-60]:
            os.remove(f)
    except Exception:
        pass
    return path


def _wrap_font(text: str, font, max_w: float) -> list[str]:
    """按字符宽度硬换行，够用就行（没有中文断词问题）。"""
    text = str(text)
    if not text:
        return [""]
    out, cur = [], ""
    for ch in text:
        if cur and font.getlength(cur + ch) > max_w:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    out.append(cur)
    return out


_SECTION_COLORS = (
    (72, 132, 196),   # 蓝
    (226, 146, 64),   # 橙
    (140, 110, 196),  # 紫
    (200, 88, 88),    # 红
    (86, 166, 146),   # 青
)

# 深色更亮一点，浅色压深一点
_PALETTE = {
    "dark": {
        "bg": (12, 16, 22),
        "card": (24, 30, 40),
        "border": (46, 57, 74),
        "title": (236, 242, 250),
        "sub": (124, 137, 156),
        "divider": (40, 49, 64),
        "cmd": (226, 234, 246),
        "desc": (132, 145, 164),
        "line": (54, 66, 84),
        "footer": (86, 98, 116),
        "zebra": (30, 38, 50),
        "accent": (78, 163, 216),
        "sections": ((94, 166, 232), (240, 168, 92), (168, 138, 232), (232, 118, 118), (96, 190, 168)),
    },
    "light": {
        "bg": (236, 240, 246),
        "card": (255, 255, 255),
        "border": (228, 234, 242),
        "title": (24, 34, 48),
        "sub": (140, 150, 164),
        "divider": (236, 240, 246),
        "cmd": (30, 40, 54),
        "desc": (126, 138, 154),
        "line": (240, 243, 248),
        "footer": (170, 178, 190),
        "zebra": (246, 249, 253),
        "accent": (72, 132, 196),
        "sections": _SECTION_COLORS,
    },
}


def _spaced(draw, xy, text, font, fill, spacing=4):
    """逐字拉开间距地画（科技风小标签用）。"""
    x, y = xy
    for ch in str(text):
        draw.text((x, y), ch, font=font, fill=fill)
        x += font.getlength(ch) + spacing
    return x


def _hexagon(cx, cy, r):
    """正六边形顶点（尖头朝上）。"""
    return [
        (cx, cy - r),
        (cx + r * 0.866, cy - r / 2),
        (cx + r * 0.866, cy + r / 2),
        (cx, cy + r),
        (cx - r * 0.866, cy + r / 2),
        (cx - r * 0.866, cy - r / 2),
    ]


def _menu_label(cmd) -> str:
    """菜单行首标签：普通命令加 /；以 ^ 开头的是功能说明，原样显示。"""
    s = str(cmd)
    return s[1:] if s.startswith("^") else "/" + s


def render_menu_ark(
    title: str,
    sections: list,
    subtitle: str = "",
    footer: str = "ARK · 6515",
    out_dir: str | None = None,
    columns: int = 0,
) -> str | None:
    """方舟科技风菜单：深底 + 六边形网格 + 光晕 + 编号分区。"""
    try:
        from PIL import Image, ImageDraw, ImageFilter
    except Exception:
        return None

    title_font = _cjk_font(42)
    label_font = _cjk_font(15)
    sub_font = _cjk_font(18)
    head_font = _cjk_font(26)
    num_font = _cjk_font(19)
    cmd_font = _cjk_font(21)
    desc_font = _cjk_font(17)
    small = _cjk_font(14)
    if None in (title_font, head_font, cmd_font, desc_font):
        return None

    CYAN = (86, 220, 236)
    CYAN_DIM = (32, 96, 110)
    WHITE = (228, 240, 248)
    GREY = (126, 148, 164)
    GREY_LT = (168, 190, 204)

    pad_x, pad_y = 52, 44
    gap = 30
    desc_w = 330
    indent = 44
    head_h, row_gap, line_h = 48, 8, 26
    cmd_w = 230.0
    for _name, rows in sections:
        for cmd, _desc in rows:
            cmd_w = max(cmd_w, cmd_font.getlength(_menu_label(cmd)) + 16)
    cmd_w = min(cmd_w, 390.0)

    blocks = []
    for idx, (name, rows) in enumerate(sections):
        items = []
        for cmd, desc in rows:
            items.append((
                _wrap_font(_menu_label(cmd), cmd_font, cmd_w),
                _wrap_font(desc, desc_font, desc_w),
            ))
        blocks.append((idx, str(name), items))

    columns = int(columns or (2 if len(blocks) >= 3 else 1))
    columns = max(1, min(columns, max(1, len(blocks))))

    col_w = indent + cmd_w + gap + desc_w
    col_gap = 46
    content_w = columns * col_w + (columns - 1) * col_gap
    img_w = int(max(content_w, title_font.getlength(title) + 160) + pad_x * 2)

    sub_h = 26 if subtitle else 0
    body_top = int(pad_y + 30 + 58 + (sub_h + 8 if subtitle else 0) + 8 + 20)

    col_blocks = [[] for _ in range(columns)]
    col_h = [0] * columns
    for blk in blocks:
        need = head_h + 30
        for wcmd, wdesc in blk[2]:
            need += max(len(wcmd), len(wdesc)) * line_h + row_gap
        ci = col_h.index(min(col_h))
        col_blocks[ci].append(blk)
        col_h[ci] += need

    img_w, img_h = int(img_w), int(body_top + max(col_h) + 26 + pad_y)
    base = Image.new("RGB", (img_w, img_h), (8, 12, 18))
    gd = ImageDraw.Draw(base)
    for yy in range(img_h):  # 纵向渐变底
        t = yy / max(1, img_h - 1)
        gd.line(
            [(0, yy), (img_w, yy)],
            fill=(int(10 + 6 * t), int(18 + 10 * t), int(26 + 12 * t)),
        )

    # 科技层（六边形网格 / 斜线 / 角标 / 三角水印），模糊一份当光晕
    layer = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    r = 46
    for row in range(-1, img_h // int(r * 1.5) + 2):
        for col in range(-1, img_w // int(r * 1.73) + 2):
            cx = col * r * 1.732 + (r * 0.866 if row % 2 else 0)
            cy = row * r * 1.5
            ld.polygon(_hexagon(cx, cy, r), outline=(60, 200, 220, 16))
    for k in range(-img_h, img_w, 90):  # 斜向扫描线
        ld.line([(k, img_h), (k + img_h, 0)], fill=(70, 210, 230, 10), width=2)
    # 右下角大三角水印
    tx, ty, tr = img_w - 150, img_h - 130, 120
    ld.line([(tx, ty - tr), (tx + tr * 0.9, ty + tr * 0.6)], fill=(80, 220, 240, 26), width=3)
    ld.line([(tx + tr * 0.9, ty + tr * 0.6), (tx - tr * 0.9, ty + tr * 0.6)], fill=(80, 220, 240, 26), width=3)
    ld.line([(tx - tr * 0.9, ty + tr * 0.6), (tx, ty - tr)], fill=(80, 220, 240, 26), width=3)
    # 四角 HUD 角标
    for cx, cy, sx, sy in (
        (16, 16, 1, 1),
        (img_w - 16, 16, -1, 1),
        (16, img_h - 16, 1, -1),
        (img_w - 16, img_h - 16, -1, -1),
    ):
        ld.line([(cx, cy), (cx + sx * 34, cy)], fill=(86, 220, 236, 150), width=2)
        ld.line([(cx, cy), (cx, cy + sy * 34)], fill=(86, 220, 236, 150), width=2)

    glow = layer.filter(ImageFilter.GaussianBlur(5))
    base = Image.alpha_composite(base.convert("RGBA"), glow)
    base = Image.alpha_composite(base, layer)
    draw = ImageDraw.Draw(base)

    # 标题区
    y = pad_y
    _spaced(draw, (pad_x, y), "ARK SURVIVAL · 6515", label_font, CYAN, 4)
    tag = "MENU // 6515"
    draw.text((img_w - pad_x - small.getlength(tag) * 1.3, y - 2), tag, font=small, fill=(60, 112, 126))
    y += 18 + 12
    draw.text((pad_x, y), title, font=title_font, fill=WHITE)
    tw = title_font.getlength(title)
    for i, a in enumerate((34, 64, 110)):  # 标题下的青色光带
        draw.line([(pad_x, y + 52 + i), (pad_x + tw, y + 52 + i)], fill=(86, 220, 236, a), width=3)
    y += 58
    if subtitle:
        draw.text((pad_x, y + 8), subtitle, font=sub_font, fill=GREY)
        y += sub_h + 8
    y += 8
    for x in range(pad_x, img_w - pad_x, 14):  # 虚线分隔
        draw.line([(x, y), (x + 7, y)], fill=(40, 96, 112), width=2)
    y += 20

    for ci, blks in enumerate(col_blocks):
        left = pad_x + ci * (col_w + col_gap)
        y = body_top
        for idx, name, items in blks:
            # 编号六边形
            cx, cy = left + 16, y + 22
            draw.polygon(_hexagon(cx, cy, 18), outline=CYAN)
            draw.text((cx - num_font.getlength(f"{idx + 1:02d}") / 2, cy - 13), f"{idx + 1:02d}",
                      font=num_font, fill=CYAN)
            draw.text((left + indent, y + 6), name, font=head_font, fill=WHITE)
            nx = left + indent + head_font.getlength(name) + 18
            draw.line([(nx, y + 24), (left + col_w, y + 24)], fill=(40, 92, 108), width=2)
            y += head_h
            for k, (wcmd, wdesc) in enumerate(items):
                rows_h = max(len(wcmd), len(wdesc)) * line_h
                if k % 2 == 0:
                    draw.rectangle(
                        [left + indent - 8, y - 3, left + col_w, y + rows_h + 3], fill=(15, 24, 32)
                    )
                draw.rectangle([left + indent - 10, y + 7, left + indent - 6, y + 18], fill=(38, 104, 120))
                for i, line in enumerate(wcmd):
                    draw.text((left + indent + 14, y + i * line_h), line, font=cmd_font, fill=WHITE)
                x = left + indent + 14 + cmd_w + 6
                for i, line in enumerate(wdesc):
                    draw.text((x, y + i * line_h + 2), line, font=desc_font, fill=GREY_LT)
                y += rows_h + row_gap
            y += 30

    if small is not None:
        _spaced(draw, (pad_x, img_h - pad_y - 6), footer.upper(), small, (72, 110, 126), 3)
        tag = "ASTRBOT PLUGIN"
        draw.text((img_w - pad_x - small.getlength(tag) * 1.35, img_h - pad_y - 6), tag, font=small,
                  fill=(72, 110, 126))

    out_dir = out_dir or tempfile.gettempdir()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"ark_menu_{int(time.time() * 1000)}.png")
    base.convert("RGB").save(path, "PNG")
    return path


def render_menu(
    title: str,
    sections: list,
    subtitle: str = "",
    footer: str = "ARK · 6515",
    out_dir: str | None = None,
    style: str = "dark",
    columns: int = 0,
) -> str | None:
    """画分组菜单：sections = [(分区名, [(命令, 说明), ...]), ...]。画不了返回 None。"""
    if style == "ark":
        return render_menu_ark(title, sections, subtitle, footer, out_dir, columns)
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None

    pal = _PALETTE.get(style, _PALETTE["dark"])
    colors = pal["sections"]

    title_font = _cjk_font(38)
    sub_font = _cjk_font(19)
    head_font = _cjk_font(26)
    cmd_font = _cjk_font(22)
    desc_font = _cjk_font(18)
    small = _cjk_font(16)
    if None in (title_font, head_font, cmd_font, desc_font):
        return None

    pad_x, pad_y = 44, 40
    gap = 28
    desc_w = 340
    indent = 22
    cmd_w = 240.0
    for _name, rows in sections:
        for cmd, _desc in rows:
            cmd_w = max(cmd_w, cmd_font.getlength(_menu_label(cmd)) + 14)
    cmd_w = min(cmd_w, 400.0)

    blocks = []
    for idx, (name, rows) in enumerate(sections):
        items = []
        for cmd, desc in rows:
            items.append((
                _wrap_font(_menu_label(cmd), cmd_font, cmd_w),
                _wrap_font(desc, desc_font, desc_w),
            ))
        blocks.append((idx, str(name), items))

    content_w = indent + cmd_w + gap + desc_w
    img_w = int(max(content_w, title_font.getlength(title)) + pad_x * 2)
    if subtitle:
        img_w = int(max(img_w, sub_font.getlength(subtitle) + pad_x * 2))

    head_h, row_gap, line_h = 44, 10, 27
    sub_h = 30 if subtitle else 0
    h = pad_y + 58 + sub_h + 16
    for _, _, items in blocks:
        h += head_h
        for wcmd, wdesc in items:
            h += max(len(wcmd), len(wdesc)) * line_h + row_gap
        h += 26
    h += 26 + pad_y

    img_h = int(h)
    card = Image.new("RGB", (img_w, img_h), pal["bg"])
    draw = ImageDraw.Draw(card)
    box = [16, 16, img_w - 16, img_h - 16]
    draw.rounded_rectangle(box, radius=22, fill=pal["card"], outline=pal["border"], width=2)

    y = pad_y
    draw.rounded_rectangle([pad_x - 18, y + 6, pad_x - 11, y + 40], radius=4, fill=pal["accent"])
    draw.text((pad_x, y), title, font=title_font, fill=pal["title"])
    y += 58
    if subtitle:
        draw.text((pad_x, y), subtitle, font=sub_font, fill=pal["sub"])
        y += 30
    y += 8
    draw.line([(pad_x, y), (img_w - pad_x, y)], fill=pal["divider"], width=2)
    y += 16

    for idx, name, items in blocks:
        color = colors[idx % len(colors)]
        # 分区头：小色块 + 彩色标题
        draw.rounded_rectangle([pad_x, y + 10, pad_x + 10, y + 34], radius=3, fill=color)
        draw.text((pad_x + 20, y + 4), name, font=head_font, fill=color)
        y += head_h
        for k, (wcmd, wdesc) in enumerate(items):
            rows_h = max(len(wcmd), len(wdesc)) * line_h
            if k % 2 == 0:
                draw.rounded_rectangle(
                    [pad_x - 4, y - 4, img_w - pad_x + 4, y + rows_h + 4], radius=8, fill=pal["zebra"]
                )
            for i, line in enumerate(wcmd):
                draw.text((pad_x + indent, y + i * line_h), line, font=cmd_font, fill=pal["cmd"])
            x = pad_x + indent + cmd_w + 8
            for i, line in enumerate(wdesc):
                draw.text((x, y + i * line_h + 2), line, font=desc_font, fill=pal["desc"])
            y += rows_h + row_gap
        y += 26

    if footer and small is not None:
        draw.text((pad_x, img_h - pad_y - 16), footer, font=small, fill=pal["footer"])

    out_dir = out_dir or tempfile.gettempdir()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"ark_menu_{int(time.time() * 1000)}.png")
    card.save(path, "PNG")
    return path


def human_count(n: int) -> str:
    return f"{n}" if n < 1000 else f"{n / 1000:.1f}k"
