"""Draw the application icon. Run this to regenerate images/app.ico.

    python images/make_icon.py

Kept as code so the icon is reproducible rather than a binary nobody can change.
"""
from pathlib import Path

from PIL import Image, ImageDraw

S = 256
BG = (16, 30, 44, 255)
GREEN = (61, 220, 132, 255)
RED = (255, 92, 92, 255)
GRID = (255, 255, 255, 22)

# x, wick top, wick bottom, body top, body bottom, colour
CANDLES = [
    (62, 104, 176, 120, 158, GREEN),
    (108, 78, 150, 92, 132, RED),
    (154, 96, 168, 108, 148, GREEN),
    (200, 52, 132, 66, 112, GREEN),
]


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(size * 0.2)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=BG)
    scale = size / 256.0
    for y in (88, 128, 168):
        d.line([(int(34 * scale), int(y * scale)), (size - int(34 * scale), int(y * scale))],
               fill=GRID, width=max(1, int(2 * scale)))
    w = int(14 * scale)
    for x, wtop, wbot, btop, bbot, colour in CANDLES:
        cx = int(x * scale)
        d.line([(cx, int(wtop * scale)), (cx, int(wbot * scale))], fill=colour,
               width=max(2, int(4 * scale)))
        d.rounded_rectangle([cx - w // 2, int(btop * scale), cx + w // 2, int(bbot * scale)],
                            radius=max(1, int(3 * scale)), fill=colour)
    return img


if __name__ == "__main__":
    out = Path(__file__).with_name("app.ico")
    base = draw(256)
    base.save(out, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                        (64, 64), (128, 128), (256, 256)])
    for px in (64, 256):
        draw(px).save(Path(__file__).with_name(f"app-{px}.png"))
    print(f"wrote {out} and app-64.png, app-256.png")
