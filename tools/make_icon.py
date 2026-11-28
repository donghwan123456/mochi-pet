# -*- coding: utf-8 -*-
"""프로그램 아이콘 만들기: 화면의 모찌와 같은 모양을 그려 assets/mochi.ico (Windows), mochi.icns (macOS), mochi.png (원본) 로 저장

  .venv\\Scripts\\python tools\\make_icon.py

만든 파일은 저장소에 같이 올라가므로, 모양을 바꿀 때만 다시 실행하면 됨.
"""
from pathlib import Path

from PIL import Image, ImageDraw

BODY, LINE, CHEEK, EAR_IN, EYE = "#fff4e6", "#5b463c", "#ffb3c1", "#ffc9d4", "#2d2320"
OUT = Path(__file__).resolve().parent.parent / "assets"


def bezier(p0, p1, p2, n=40):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t ** 2 * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t ** 2 * p2[1]) for t in (i / n for i in range(n + 1))]


def draw(size):
    """size×size 투명 그림. 크게 그린 뒤 줄여서 가장자리를 매끈하게"""
    big = size * 4
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    S = big / 118.0                     # 그림 전체(귀 끝~발)가 꽉 차게 들어가는 배율
    cx, base = big / 2, big - 5 * S
    bw, bh = 46 * S, 37 * S
    lw = max(1, round(2.6 * S))
    bottom = base - 4 * S
    cy = bottom - bh
    top = cy - bh

    for side in (-1, 1):                # 발
        fx = cx + side * 20 * S
        d.ellipse((fx - 8 * S, base - 9 * S, fx + 8 * S, base), fill=BODY, outline=LINE, width=lw)
    for side in (-1, 1):                # 귀 (바깥 + 분홍 안쪽)
        ex, ey = cx + side * 26 * S, top + 12 * S
        tip = (ex + side * 12 * S, top - 30 * S)
        pts = bezier((ex - 14 * S, ey), tip, (ex + 14 * S, ey))
        d.polygon(pts, fill=BODY)
        d.line(pts, fill=LINE, width=lw, joint="curve")
        inner = bezier((ex - 6 * S, ey - 2 * S), (ex + side * 8 * S, top - 14 * S), (ex + 6 * S, ey - 2 * S))
        d.polygon(inner, fill=EAR_IN)
    d.ellipse((cx - bw, cy - bh, cx + bw, cy + bh), fill=BODY, outline=LINE, width=lw)     # 몸
    eye_y = cy - 3 * S
    for side in (-1, 1):
        ex = cx + side * 16 * S
        d.ellipse((ex + side * 5 * S - 7 * S, eye_y + 8 * S, ex + side * 5 * S + 7 * S, eye_y + 15 * S), fill=CHEEK)
        d.ellipse((ex - 4.5 * S, eye_y - 6 * S, ex + 4.5 * S, eye_y + 6 * S), fill=EYE)
        d.ellipse((ex - 2.5 * S, eye_y - 4.5 * S, ex + 0.5 * S, eye_y - 1.5 * S), fill="white")
    mx, my = cx, eye_y + 10 * S         # 입 (ω 모양)
    for a, b in (((mx - 6 * S, my), (mx, my)), ((mx, my), (mx + 6 * S, my))):
        mid = ((a[0] + b[0]) / 2, my + 6 * S)
        d.line(bezier(a, mid, b, 16), fill=LINE, width=max(1, round(2 * S)), joint="curve")
    return im.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(exist_ok=True)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = [draw(s) for s in sizes]
    images[-1].save(OUT / "mochi.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=images[:-1])
    big = draw(1024)
    big.save(OUT / "mochi.png")
    # macOS 앱 아이콘: 가장자리에 여백을 조금 둠 (Dock 의 다른 아이콘과 크기가 비슷해 보이게)
    pad = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    pad.alpha_composite(big.resize((860, 860), Image.LANCZOS), (82, 82))
    pad.save(OUT / "mochi.icns", format="ICNS")
    print("saved:", OUT / "mochi.ico", (OUT / "mochi.ico").stat().st_size, "bytes /", OUT / "mochi.png", "/", OUT / "mochi.icns")


if __name__ == "__main__":
    main()
