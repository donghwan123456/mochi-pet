# -*- coding: utf-8 -*-
"""캐릭터 이미지 그리기 (기본 캐릭터 PNG / 사용자 이미지) + 배경 제거"""
from pathlib import Path

import characters
KEY_RGB = (1, 2, 3)   # 창 투명색 (#010203)


def clean_image(path, max_px=512):
    """사용자가 고른 이미지에서 단색 배경을 지우고 여백을 잘라 RGBA 이미지로 반환"""
    from PIL import Image, ImageChops, ImageDraw

    im = Image.open(path).convert("RGBA")
    im.thumbnail((max_px, max_px), Image.LANCZOS)
    # 알파가 없거나 전부 불투명하면 모서리 색을 배경으로 보고 지움 (단색 배경 사진용)
    if im.getchannel("A").getextrema()[0] >= 250:
        rgb = im.convert("RGB")
        w, h = rgb.size
        magic = (255, 0, 255) if rgb.getpixel((0, 0)) != (255, 0, 255) else (0, 255, 0)
        for pt in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            if rgb.getpixel(pt) != magic:
                ImageDraw.floodfill(rgb, pt, magic, thresh=48)
        diff = ImageChops.difference(rgb, Image.new("RGB", (w, h), magic)).split()
        mask = ImageChops.lighter(ImageChops.lighter(diff[0], diff[1]), diff[2])
        im.putalpha(mask.point(lambda v: 255 if v else 0))
    bbox = im.getchannel("A").getbbox()
    if bbox:
        im = im.crop(bbox)
    return im


class Sprite:
    def __init__(self, path, S, pixel=False):
        from PIL import Image
        self.pixel = pixel
        self.src = Image.open(path).convert("RGBA")
        w, h = self.src.size
        box = 118 * S
        k = min(box / w, box / h)
        if pixel:
            k = max(1, round(k))        # 픽셀아트는 정수 배로 또렷하게
        self.w, self.h = max(8, int(w * k)), max(8, int(h * k))
        self.base = self.src.resize((self.w, self.h), Image.NEAREST if pixel else Image.LANCZOS)
        self.cache = {}

    def frame(self, sx, sy, flip):
        """찌그러짐/뒤집기 적용된 PhotoImage (캐시)"""
        from PIL import Image, ImageTk
        w, h = max(4, int(round(self.w * sx))), max(4, int(round(self.h * sy)))
        key = (w, h, flip)
        img = self.cache.get(key)
        if img is None:
            if len(self.cache) > 80:
                self.cache.clear()
            im = self.base.resize((w, h), Image.NEAREST if self.pixel else Image.BILINEAR)
            if flip:
                im = im.transpose(Image.FLIP_LEFT_RIGHT)
            bg = Image.new("RGB", (w, h), KEY_RGB)
            bg.paste(im, mask=im.getchannel("A"))
            img = ImageTk.PhotoImage(bg)
            self.cache[key] = img
        return img, w, h


def thumbnail(path, size, pixel=False):
    """설정 화면용 미리보기 PhotoImage"""
    from PIL import Image, ImageTk
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    k = min(size / w, size / h)
    if pixel:
        k = max(1, int(k))
    im = im.resize((max(1, int(w * k)), max(1, int(h * k))),
                   Image.NEAREST if pixel else Image.LANCZOS)
    return ImageTk.PhotoImage(im)


def load(S, cfg):
    """설정된 캐릭터의 스프라이트. None 이면 코드로 그리는 기본 모찌"""
    c = characters.get(cfg["pet"].get("character", "mochi"))
    path = c.get("sprite_path")
    if not path or not Path(path).exists():
        return None
    try:
        return Sprite(path, S, pixel=bool(c.get("pixel")))
    except Exception:
        return None
