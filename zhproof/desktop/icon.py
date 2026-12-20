"""品牌图标绘制：白底圆角文档卡片 + 蓝色侧栏 + 翠绿校对勾。

配色参考 ``wps-addin/images/open-pane.svg``，使用矢量坐标 + 超采样绘制，
保证 16x16 到 256x256 的 ICO 各尺寸都保持清晰。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ICO_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)

# 与 open-pane.svg 保持一致的品牌色
SLATE = (51, 65, 85, 255)  # #334155
SLATE_MID = (100, 116, 139, 255)  # #64748B
SLATE_LIGHT = (148, 163, 184, 255)  # #94A3B8
BLUE = (37, 99, 235, 255)  # #2563EB
BLUE_LIGHT = (219, 234, 254, 255)  # #DBEAFE
GREEN = (16, 185, 129, 255)  # #10B981
WHITE = (255, 255, 255, 255)
SHADOW = (15, 23, 42, 36)
TRANSPARENT = (0, 0, 0, 0)


def _rounded_line(
    draw: ImageDraw.ImageDraw,
    start: tuple[float, float],
    end: tuple[float, float],
    fill: tuple[int, int, int, int],
    width: int,
) -> None:
    draw.line([start, end], fill=fill, width=width)
    radius = width / 2.0
    for cx, cy in (start, end):
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=fill)


def create_app_image(size: int = 256) -> Image.Image:
    """生成指定边长的 RGBA 品牌图标（超采样后缩小，边缘抗锯齿）。"""
    size = int(size)
    if size <= 0:
        raise ValueError("size 必须为正整数")
    factor = 8 if size < 64 else 4
    canvas = size * factor
    k = canvas / 256.0

    image = Image.new("RGBA", (canvas, canvas), TRANSPARENT)
    draw = ImageDraw.Draw(image)

    def sc(value: float) -> float:
        return value * k

    def box(x0: float, y0: float, x1: float, y1: float) -> list[float]:
        return [sc(x0), sc(y0), sc(x1), sc(y1)]

    def w(value: float) -> int:
        return max(1, int(round(value * k)))

    small = size <= 24

    # 柔和投影
    draw.rounded_rectangle(box(26, 26, 214, 224), radius=sc(30), fill=SHADOW)
    # 白色文档卡片
    draw.rounded_rectangle(box(20, 18, 208, 216), radius=sc(30), fill=WHITE)
    # 右侧浅蓝侧栏（右侧圆角沿用卡片，左侧抹平）
    draw.rounded_rectangle(box(150, 18, 208, 216), radius=sc(30), fill=BLUE_LIGHT)
    draw.rectangle(box(150, 18, 182, 216), fill=BLUE_LIGHT)
    # 蓝色分隔线
    draw.line(
        [(sc(150), sc(30)), (sc(150), sc(204))],
        fill=BLUE,
        width=w(7),
    )
    # 文档横线
    line_width = 11 if small else 9
    _rounded_line(draw, (sc(46), sc(68)), (sc(124), sc(68)), SLATE_MID if not small else SLATE, w(line_width))
    _rounded_line(draw, (sc(46), sc(98)), (sc(112), sc(98)), SLATE_LIGHT, w(line_width))
    if not small:
        _rounded_line(draw, (sc(46), sc(126)), (sc(126), sc(126)), SLATE_LIGHT, w(line_width))
        _rounded_line(draw, (sc(46), sc(152)), (sc(92), sc(152)), SLATE_LIGHT, w(line_width))
    # 侧栏里的蓝色短横线
    if not small:
        for y, x1 in ((68, 194), (94, 194), (120, 186)):
            _rounded_line(draw, (sc(168), sc(y)), (sc(x1), sc(y)), BLUE, w(7))
    # 卡片描边（覆盖在侧栏上方）
    draw.rounded_rectangle(box(20, 18, 208, 216), radius=sc(30), outline=SLATE, width=w(9))
    # 右下角翠绿校对徽章
    cx, cy, radius = 196.0, 192.0, 46.0
    ring = 10 if not small else 12
    draw.ellipse(
        box(cx - radius, cy - radius, cx + radius, cy + radius),
        fill=GREEN,
        outline=WHITE,
        width=w(ring),
    )
    # 白色对勾（折线 + 圆头端点）
    check_width = 14 if not small else 17
    points = [(sc(175), sc(193)), (sc(190), sc(208)), (sc(218), sc(177))]
    draw.line(points, fill=WHITE, width=w(check_width), joint="curve")
    cap = (check_width * k) / 2.0
    for px, py in (points[0], points[-1]):
        draw.ellipse([px - cap, py - cap, px + cap, py + cap], fill=WHITE)

    if image.size != (size, size):
        image = image.resize((size, size), Image.Resampling.LANCZOS)
    return image


def save_app_ico(output_path: Path | str) -> Path:
    """生成包含 16/24/32/48/64/128/256 多尺寸的 Windows ICO 文件。"""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    images = [create_app_image(size) for size in ICO_SIZES]
    largest = images[-1]
    largest.save(
        str(path),
        format="ICO",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=images[:-1],
    )
    return path.resolve()
