#!/usr/bin/env python3
"""Иконки «YouTube без рекламы»: светящаяся янтарная кнопка «плей» на тёмном градиенте + перечёркнутый значок AD."""
from PIL import Image, ImageDraw, ImageFont, ImageFilter
FONT = '/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf'
AMBER, AMBER2, RED = (255, 184, 48), (255, 122, 24), (232, 52, 52)

def gradient(w, h):
    bg = Image.new('RGB', (w, h))
    px = bg.load(); cx, cy = w * 0.5, h * 0.42; r = max(w, h) * 0.75
    for y in range(h):
        for x in range(w):
            t = min(1, ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / r)
            px[x, y] = (int(46 - 32 * t), int(34 - 22 * t), int(58 - 40 * t))   # фиолетово-графитовый центр → почти чёрный край
    return bg

def draw(w, h, path, text=True):
    s = min(w, h)
    im = gradient(w, h).convert('RGBA')
    bw, bh = int(s * 0.54), int(s * 0.38)
    x0, y0 = (w - bw) // 2, int(h * (0.14 if text else 0.31))
    # свечение
    glow = Image.new('RGBA', (w, h), (0, 0, 0, 0)); g = ImageDraw.Draw(glow)
    g.rounded_rectangle([x0 - s * .03, y0 - s * .03, x0 + bw + s * .03, y0 + bh + s * .03], radius=int(bh * .32), fill=AMBER2 + (150,))
    im = Image.alpha_composite(im, glow.filter(ImageFilter.GaussianBlur(s * 0.05)))
    # кнопка с вертикальным градиентом
    btn = Image.new('RGBA', (bw, bh)); bp = btn.load()
    for y in range(bh):
        t = y / bh; c = tuple(int(AMBER[i] * (1 - t) + AMBER2[i] * t) for i in range(3))
        for x in range(bw): bp[x, y] = c + (255,)
    mask = Image.new('L', (bw, bh), 0); ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=int(bh * .28), fill=255)
    im.paste(btn, (x0, y0), mask)
    d = ImageDraw.Draw(im)
    cx, cy, t = w // 2, y0 + bh // 2, int(bh * 0.25)
    d.polygon([(cx - t * .75, cy - t), (cx - t * .75, cy + t), (cx + t * 1.05, cy)], fill=(28, 20, 34))
    # перечёркнутый значок AD в углу кнопки
    br = int(s * 0.085); bx, by = x0 + bw - br // 3, y0 + br // 3
    d.ellipse([bx - br, by - br, bx + br, by + br], fill=(255, 255, 255), outline=RED, width=max(4, br // 6))
    fa = ImageFont.truetype(FONT, int(br * 0.8)); aw = d.textlength('AD', font=fa)
    d.text((bx - aw / 2, by - br * 0.62), 'AD', font=fa, fill=(40, 40, 40))
    o = br * 0.68; d.line([(bx - o, by + o), (bx + o, by - o)], fill=RED, width=max(5, br // 5))
    if text:
        f1, f2 = ImageFont.truetype(FONT, int(s * 0.12)), ImageFont.truetype(FONT, int(s * 0.085))
        for txt, f, y, col in (('YouTube', f1, y0 + bh + s * .07, (245, 245, 245)), ('без рекламы', f2, y0 + bh + s * .22, AMBER)):
            tw = d.textlength(txt, font=f); d.text(((w - tw) / 2, y), txt, font=f, fill=col)
    im.convert('RGB').save(path)

draw(1024, 1024, 'src/icon.png')
draw(1920, 1080, 'src/icon_16b9.png')
