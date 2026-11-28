# -*- coding: utf-8 -*-
"""캐릭터 이미지 그리기 (기본 캐릭터 PNG / 사용자 이미지) + 배경 제거"""
import sys
from pathlib import Path

import characters
KEY_RGB = (1, 2, 3)   # 창 투명색 (#010203)
ALPHA_WINDOW = sys.platform == "darwin"     # 투명색이 아니라 알파(반투명)로 비치는 창인지


def clean_image(path, max_px=512):
    """사용자가 고른 이미지에서 단색 배경을 지우고 여백을 잘라 RGBA 이미지로 반환"""
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    im = ImageOps.exif_transpose(Image.open(path)).convert("RGBA")     # 휴대폰 사진의 '세워 찍음' 정보를 반영 (안 하면 옆으로 누움)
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
    alpha = im.getchannel("A")
    # 배경을 지우고 나니 남은 게 거의 없음 (흰 배경의 흰 그림, 통째로 투명한 그림): 보이지 않는 캐릭터를 만들지 않고 이유를 알려줌
    if alpha.width * alpha.height - alpha.histogram()[0] < 0.02 * alpha.width * alpha.height:
        raise ValueError("배경과 구분되는 그림을 찾지 못했어요. 배경이 단색이고 그림이 또렷한 다른 이미지를 골라 주세요.")
    bbox = alpha.getbbox()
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
            if ALPHA_WINDOW:            # macOS: 창이 진짜 투명이라 반투명 이미지를 그대로 씀
                img = ImageTk.PhotoImage(im)
            else:                       # Windows: 투명색(색상 키) 위에 얹음. 반투명 가장자리는 임계값으로 잘라 색 테두리가 안 생기게
                bg = Image.new("RGB", (w, h), KEY_RGB)
                # (알파 그대로 섞으면 가장자리가 투명색(거의 검정)과 섞여 캐릭터 둘레에 거뭇한 테두리가 생김)
                bg.paste(im, mask=im.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
                img = ImageTk.PhotoImage(bg)
            self.cache[key] = img
        return img, w, h


def thumbnail(path, size, pixel=False):
    """설정 화면용 미리보기 PhotoImage"""
    from PIL import Image, ImageTk
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    k = min(size / w, size / h)
    crisp = pixel and k >= 1            # 픽셀아트는 키울 때만 정수 배로 또렷하게. 칸보다 크면 그냥 줄임 (안 줄이면 칸 밖으로 넘침)
    if crisp:
        k = int(k)
    im = im.resize((max(1, int(w * k)), max(1, int(h * k))),
                   Image.NEAREST if crisp else Image.LANCZOS)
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
