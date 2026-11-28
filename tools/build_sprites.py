# -*- coding: utf-8 -*-
"""tools/sprites_src/<id>.txt (x y w h #color 한 줄씩, 40x32 캔버스) → characters/<id>/sprite.png
실행: .venv\\Scripts\\python.exe tools\\build_sprites.py
"""
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tools" / "sprites_src"
OUT = ROOT / "characters"
W, H = 40, 32


def build(txt):
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    px = im.load()
    n = 0
    for line in txt.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 5:
            continue
        x, y, w, h = map(int, parts[:4])
        c = parts[4].lstrip("#")
        rgb = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if 0 <= xx < W and 0 <= yy < H:
                    px[xx, yy] = rgb + (255,)
        n += 1
    return im, n


if __name__ == "__main__":
    for txt in sorted(SRC.glob("*.txt")):
        im, n = build(txt)
        out = OUT / txt.stem / "sprite.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out)
        print(f"{txt.stem}: {n} rects -> {out}")
