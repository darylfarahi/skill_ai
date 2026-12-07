#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MUSCLE CAR RACE  -  "Muscle Car, Raja Tenaga V8"  (golden-hour + color grading, tanpa OpenCV)
1080x1920 (9:16) | 30 FPS | otomatis 62-78 detik | animasi 3D-semu ala Pillow (RGBA blend,
gaussian blur shadow, gradasi, rim light, bloom) | narasi edge-tts (id-ID-ArdiNeural)
Durasi tiap adegan MENGIKUTI durasi suara narasi. Mesin mobil, angin, tikungan, ban, penonton,
burung, dll. disintesis dari data simulasi yang SAMA dengan animasi (RPM, gigi, jarak, Doppler).

INSTALL (sekali):
    pip install -U numpy pillow edge-tts
    + ffmpeg ada di PATH  (build "full" dari gyan.dev sudah bawa QSV)

JALANKAN:
    python race_video.py                 # render penuh -> output/video_balapan.mp4
    python race_video.py --seconds 8     # preview cepat 8 detik pertama
    python race_video.py --no-gpu        # paksa encoder CPU (libx264)
    python race_video.py --workers 6     # jumlah proses render

GPU Intel Arc A380: encode H.264 lewat Quick Sync (h264_qsv) otomatis, jatuh ke libx264 bila gagal.
Gambar digambar paralel di semua core CPU (Pillow/numpy), lalu di-encode oleh GPU.
"""
from __future__ import annotations

import argparse
import asyncio
import bisect
import hashlib
import json
import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


# ------------------------------------------------------------------ helper gambar (numpy + Pillow saja)
def gblur(a, sigma):
    """Gaussian blur separable untuk array float 1D/2D/3D."""
    a = np.asarray(a, np.float32)
    r = max(1, int(math.ceil(3 * sigma)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2).astype(np.float32)
    k /= k.sum()
    for ax in range(min(a.ndim, 2)):
        pad = [(0, 0)] * a.ndim
        pad[ax] = (r, r)
        pa = np.pad(a, pad, mode="edge")
        n = a.shape[ax]
        out = np.zeros_like(a)
        for i, w in enumerate(k):
            sl = [slice(None)] * a.ndim
            sl[ax] = slice(i, i + n)
            out += w * pa[tuple(sl)]
        a = out
    return a


def vbox(a, k):
    """Box blur vertikal (tinggi k, ganjil) pada gambar uint8 HxWx3."""
    r = k // 2
    p = np.pad(a.astype(np.float32), ((r, r), (0, 0), (0, 0)), mode="edge")
    cs = np.concatenate([np.zeros((1,) + p.shape[1:], np.float32), np.cumsum(p, axis=0)])
    return np.clip((cs[k:] - cs[:-k]) / k, 0, 255).astype(np.uint8)


def pil_blur(a, sigma):
    """Blur uint8 HxWx3 lewat Pillow."""
    return np.asarray(Image.fromarray(np.ascontiguousarray(a)).filter(ImageFilter.GaussianBlur(sigma)))


def affine_coeffs(M):
    """Matriks 2x3 (src->dst) -> koefisien PIL.transform (dst->src)."""
    A = np.array([[M[0][0], M[0][1]], [M[1][0], M[1][1]]], np.float64)
    t = np.array([M[0][2], M[1][2]], np.float64)
    Ai = np.linalg.inv(A)
    b = -Ai @ t
    return (Ai[0, 0], Ai[0, 1], b[0], Ai[1, 0], Ai[1, 1], b[1])


def rot_scale_matrix(cx, cy, angle_deg, scale):
    a = math.radians(angle_deg)
    al, be = scale * math.cos(a), scale * math.sin(a)
    return [[al, be, (1 - al) * cx - be * cy], [-be, al, be * cx + (1 - al) * cy]]


def warp_reflect(arr, angle, scale, cx, cy, tx, ty, pad=110):
    """Rotasi + zoom + geser, tepi dipantulkan supaya tidak ada pinggiran hitam."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")
    M = rot_scale_matrix(cx + pad, cy + pad, angle, scale)
    M[0][2] += tx
    M[1][2] += ty
    im = Image.fromarray(p).transform((w + 2 * pad, h + 2 * pad), Image.AFFINE, affine_coeffs(M), Image.BILINEAR)
    return np.asarray(im)[pad:pad + h, pad:pad + w]

# ------------------------------------------------------------------ konfigurasi
W, H = 1080, 1920
FPS = 30
HOR = 690                      # garis horizon (px)
HW, HH = W // 2, H // 2
HOR2 = HOR // 2
FOCAL = 2053.0                 # panjang fokus (px)
F2 = FOCAL / 2.0
ROAD_HALF = 6.0                # setengah lebar aspal (m)
SR = 32000                     # sample rate sintesis audio
SIM_HZ = 120                   # resolusi simulasi
TMIN, TMAX = 62.0, 78.0        # target durasi total (detik)
VOICE = "id-ID-ArdiNeural"
OUT_DIR = Path("output")
DISPLAY_LAT, DISPLAY_LONG = 1.4, 1.5      # pengali tampilan G (efek dramatis)

SCENES = [
    dict(key="intro", text="Suara menggelegar, asap ban mengepul, dan tenaga V8 yang buas! "
                           "Inilah balapan muscle car, raja jalanan Amerika."),
    dict(key="start", text="Lima lampu merah menyala satu per satu. Lalu padam, dan balapan dimulai!"),
    dict(key="v8", text="Jantungnya adalah mesin V8 berkapasitas besar. Delapan silinder meledak bergantian, "
                        "menghasilkan ratusan tenaga kuda dan torsi yang menghentak sejak putaran rendah."),
    dict(key="brake", text="Bobotnya yang berat membuat pengereman jadi tantangan. Rem cakram besar bekerja keras "
                           "sebelum tikungan, hingga cakramnya membara."),
    dict(key="corner", text="Di tikungan, tenaga besar membuat ban belakang mudah selip. Pembalap harus menekan gas "
                            "dengan halus, supaya mobil tidak terseret keluar lintasan."),
    dict(key="slip", text="Di lintasan lurus, tenaga mentah muscle car benar-benar bicara. Membuntuti lawan memberi "
                          "slipstream, lalu saatnya menyalip dengan satu hentakan gas!"),
    dict(key="finish", text="Garis finis di depan! Raungan V8 membahana, dan pemenang ditentukan oleh selisih "
                            "sepersekian detik, hasil dari tenaga, nyali, dan kerja tim."),
    dict(key="outro", text="Itulah keganasan muscle car. Ikuti untuk fakta seru lainnya!"),
]


# ------------------------------------------------------------------ util umum
def clamp(x, a, b):
    return a if x < a else b if x > b else x


def sstep(a, b, x):
    t = clamp((x - a) / (b - a + 1e-9), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def win(t, t0, t1, fi=0.45, fo=0.35):
    return sstep(t0, t0 + fi, t) * (1.0 - sstep(t1 - fo, t1, t))


def ease_out(x):
    x = clamp(x, 0.0, 1.0)
    return 1 - (1 - x) ** 3


def ease_out_back(x):
    x = clamp(x, 0.0, 1.0)
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def shade(c, k):
    return tuple(int(clamp(v * k, 0, 255)) for v in c[:3])


def tint(c, k):
    return tuple(int(v + (255 - v) * k) for v in c[:3])


def mixc(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient_img(w, h, stops, horizontal=False):
    """stops: [(pos 0..1, (r,g,b[,a])), ...]"""
    n = max(1, w if horizontal else h)
    pos = np.linspace(0, 1, n)
    ch = len(stops[0][1])
    xs = [p for p, _ in stops]
    arr = np.zeros((n, ch), np.float32)
    for c in range(ch):
        arr[:, c] = np.interp(pos, xs, [col[c] for _, col in stops])
    if horizontal:
        arr = np.tile(arr[None, :, :], (h, 1, 1))
    else:
        arr = np.tile(arr[:, None, :], (1, w, 1))
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA" if ch == 4 else "RGB")


# ------------------------------------------------------------------ font
_FONTS = {}
_BOLD = ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/verdanab.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf"]
_HEAVY = ["C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/segoeuib.ttf"]


def font(size, heavy=False):
    size = int(max(6, size))
    key = (size, heavy)
    if key not in _FONTS:
        f = None
        for p in (_HEAVY if heavy else []) + _BOLD:
            try:
                f = ImageFont.truetype(p, size)
                break
            except Exception:
                continue
        if f is None:
            f = ImageFont.load_default(size)
        _FONTS[key] = f
    return _FONTS[key]


def text_w(txt, size, heavy=False):
    return font(size, heavy).getlength(txt)


def composite(dst, src, x, y):
    """alpha_composite dengan clipping (dst & src RGBA)."""
    x, y = int(x), int(y)
    sw, sh = src.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dst.width, x + sw), min(dst.height, y + sh)
    if x1 <= x0 or y1 <= y0:
        return
    crop = src.crop((x0 - x, y0 - y, x1 - x, y1 - y))
    dst.alpha_composite(crop, (x0, y0))


def fade_layer(layer, k):
    if k >= 0.999:
        return layer
    a = layer.getchannel("A").point([int(v * k) for v in range(256)])
    layer = layer.copy()
    layer.putalpha(a)
    return layer


class G:
    """Kanvas RGBA supersample 2x supaya garis/lingkaran halus (anti-alias)."""

    def __init__(self, w, h, ss=2):
        self.w, self.h, self.ss = w, h, ss
        self.im = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def P(self, pts):
        s = self.ss
        return [(x * s, y * s) for x, y in pts]

    def line(self, pts, fill, width=2):
        self.d.line(self.P(pts), fill=fill, width=max(1, int(width * self.ss)), joint="curve")

    def poly(self, pts, fill):
        self.d.polygon(self.P(pts), fill=fill)

    def ellipse(self, box, fill=None, outline=None, width=1):
        s = self.ss
        self.d.ellipse([box[0] * s, box[1] * s, box[2] * s, box[3] * s], fill=fill, outline=outline,
                       width=max(1, int(width * s)))

    def circle(self, c, r, fill=None, outline=None, width=1):
        self.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=fill, outline=outline, width=width)

    def rrect(self, box, r, fill=None, outline=None, width=1):
        s = self.ss
        self.d.rounded_rectangle([box[0] * s, box[1] * s, box[2] * s, box[3] * s], radius=r * s, fill=fill,
                                 outline=outline, width=max(1, int(width * s)))

    def text(self, xy, txt, size, fill=(255, 255, 255, 255), anchor="la", heavy=True, stroke=0,
             stroke_fill=(0, 0, 0, 255)):
        s = self.ss
        self.d.text((xy[0] * s, xy[1] * s), txt, font=font(size * s, heavy), fill=fill, anchor=anchor,
                    stroke_width=int(stroke * s), stroke_fill=stroke_fill)

    def grad_rect(self, box, stops, horizontal=False, radius=0):
        s = self.ss
        x0, y0, x1, y1 = [int(v * s) for v in box]
        g = gradient_img(x1 - x0, y1 - y0, stops, horizontal)
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, x1 - x0 - 1, y1 - y0 - 1], radius=int(radius * s), fill=255)
        if g.mode == "RGBA":
            m = ImageChops.multiply(m, g.getchannel("A"))
            g = g.convert("RGB")
        self.im.paste(g, (x0, y0), m)

    def paste_img(self, img, xy, scale=1.0):
        s = self.ss
        if scale != 1.0:
            img = img.resize((max(1, int(img.width * scale * s)), max(1, int(img.height * scale * s))), Image.BILINEAR)
        elif s != 1:
            img = img.resize((img.width * s, img.height * s), Image.BILINEAR)
        composite(self.im, img, xy[0] * s, xy[1] * s)

    def done(self):
        return self.im.resize((self.w, self.h), Image.LANCZOS)


class Cv:
    """Kanvas gambar sprite (supersample) dengan fill gradien berbentuk poligon."""

    def __init__(self, w, h, ss=2):
        self.w, self.h, self.ss = w, h, ss
        self.im = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))

    def _bb(self, pts, pad=0):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0 = int(max(0, min(xs) - pad))
        y0 = int(max(0, min(ys) - pad))
        x1 = int(min(self.im.width, max(xs) + pad + 1))
        y1 = int(min(self.im.height, max(ys) + pad + 1))
        return x0, y0, x1, y1

    def fill(self, pts, stops, horizontal=False, alpha=255):
        s = self.ss
        pts = [(x * s, y * s) for x, y in pts]
        x0, y0, x1, y1 = self._bb(pts)
        if x1 <= x0 or y1 <= y0:
            return
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).polygon([(x - x0, y - y0) for x, y in pts], fill=alpha)
        g = gradient_img(x1 - x0, y1 - y0, stops, horizontal)
        if g.mode == "RGBA":
            m = ImageChops.multiply(m, g.getchannel("A"))
            g = g.convert("RGB")
        self.im.paste(g, (x0, y0), m)

    def rfill(self, box, r, stops, horizontal=False):
        s = self.ss
        x0, y0, x1, y1 = [int(v * s) for v in box]
        g = gradient_img(x1 - x0, y1 - y0, stops, horizontal)
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, x1 - x0 - 1, y1 - y0 - 1], radius=int(r * s), fill=255)
        if g.mode == "RGBA":
            m = ImageChops.multiply(m, g.getchannel("A"))
            g = g.convert("RGB")
        self.im.paste(g, (x0, y0), m)

    def overlay(self, pts, rgba, blur=0.0, ellipse=False):
        s = self.ss
        pts = [(x * s, y * s) for x, y in pts]
        pad = int(blur * s * 3) + 2
        x0, y0, x1, y1 = self._bb(pts, pad)
        if x1 <= x0 or y1 <= y0:
            return
        lay = Image.new("RGBA", (x1 - x0, y1 - y0), rgba[:3] + (0,))
        d = ImageDraw.Draw(lay)
        if ellipse:
            d.ellipse([pts[0][0] - x0, pts[0][1] - y0, pts[1][0] - x0, pts[1][1] - y0], fill=rgba)
        else:
            d.polygon([(x - x0, y - y0) for x, y in pts], fill=rgba)
        if blur > 0:
            lay = lay.filter(ImageFilter.GaussianBlur(blur * s))
        self.im.alpha_composite(lay, (x0, y0))

    def circle(self, c, r, stops, horizontal=False):
        s = self.ss
        x0, y0, x1, y1 = [int(v * s) for v in (c[0] - r, c[1] - r, c[0] + r, c[1] + r)]
        g = gradient_img(x1 - x0, y1 - y0, stops, horizontal)
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).ellipse([0, 0, x1 - x0 - 1, y1 - y0 - 1], fill=255)
        self.im.paste(g.convert("RGB"), (x0, y0), m)

    def line(self, pts, fill, width=2):
        s = self.ss
        ImageDraw.Draw(self.im).line([(x * s, y * s) for x, y in pts], fill=fill, width=max(1, int(width * s)))

    def text(self, xy, txt, size, fill, anchor="mm", heavy=True):
        s = self.ss
        ImageDraw.Draw(self.im).text((xy[0] * s, xy[1] * s), txt, font=font(size * s, heavy), fill=fill,
                                     anchor=anchor)

    def done(self):
        return self.im.resize((self.w, self.h), Image.LANCZOS)


# ================================================================== ASET VISUAL
class Sprite:
    """Sprite RGBA dengan mipmap supaya resize cepat & halus. anchor = titik pijakan di tanah."""

    def __init__(self, img, anchor, levels=6):
        self.w, self.h = img.size
        self.anchor = anchor
        self.levels = [img]
        for _ in range(1, levels):
            p = self.levels[-1]
            self.levels.append(p.resize((max(1, p.width // 2), max(1, p.height // 2)), Image.LANCZOS))

    def get(self, scale):
        if scale <= 0:
            return None
        tw, th = int(round(self.w * scale)), int(round(self.h * scale))
        if tw < 2 or th < 2:
            return None
        lvl = 0
        if scale < 1:
            lvl = int(min(len(self.levels) - 1, max(0, math.floor(math.log2(1.0 / scale)))))
        base = self.levels[lvl]
        im = base if (base.width == tw and base.height == th) else base.resize((tw, th), Image.BILINEAR)
        return im, self.anchor[0] * scale, self.anchor[1] * scale


def radial_alpha(size, power=2.0):
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    c = (size - 1) / 2.0
    r = np.sqrt(((xx - c) / c) ** 2 + ((yy - c) / c) ** 2)
    return Image.fromarray((np.clip(1 - r, 0, 1) ** power * 255).astype(np.uint8), "L")


def add_glow(img, cx, cy, radius, color, strength, glow_l):
    if strength <= 0.01 or radius < 2:
        return
    d = int(radius * 2)
    g = glow_l.resize((d, d), Image.BILINEAR)
    m = g.point([int(v * min(1.0, strength)) for v in range(256)])
    x0, y0 = int(cx - radius), int(cy - radius)
    img.paste(color, (x0, y0, x0 + d, y0 + d), m)


def sphere_img(r, base, light=(0.55, -0.62, 0.56), amb=0.46, spec=0.18, seed=0, tex=0.14):
    d = int(2 * r) + 4
    yy, xx = np.mgrid[0:d, 0:d].astype(np.float32)
    c = (d - 1) / 2.0
    nx, ny = (xx - c) / r, (yy - c) / r
    rr = nx * nx + ny * ny
    nz = np.sqrt(np.clip(1 - rr, 0, 1))
    L = np.array(light, np.float32)
    L /= np.linalg.norm(L)
    dot = np.clip(nx * L[0] + ny * L[1] + nz * L[2], 0, 1)
    rng = np.random.default_rng(seed)
    t = gblur(rng.random((d, d)).astype(np.float32), max(1.0, r / 22.0))
    t = (t - t.mean()) / (t.std() + 1e-6)
    sh = (amb + (1 - amb) * dot) * (1 + tex * t)
    col = np.array(base, np.float32)[None, None, :] * sh[..., None]
    col += ((dot ** 14) * spec * 255)[..., None]
    a = np.clip((1 - np.sqrt(rr)) * r, 0, 1) * 255
    return Image.fromarray(np.dstack([np.clip(col, 0, 255), a]).astype(np.uint8), "RGBA")


def make_tree(kind, seed):
    rng = np.random.default_rng(seed)
    Wc, Hc, base_y, cx = 760, 1120, 1050, 380
    im = Image.new("RGBA", (Wc, Hc), (0, 0, 0, 0))
    sh = Image.new("RGBA", (Wc, Hc), (10, 40, 20, 0))
    ImageDraw.Draw(sh).ellipse([cx - 340, base_y - 36, cx + 100, base_y + 50], fill=(10, 40, 20, 100))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(22)))
    tr_h = 340 if kind != 2 else 150
    tw = 44 if kind != 2 else 34
    tg = gradient_img(tw, tr_h, [(0, (62, 40, 26)), (0.65, (150, 104, 66)), (1, (112, 76, 48))], True)
    m = Image.new("L", (tw, tr_h), 0)
    ImageDraw.Draw(m).polygon([(6, 0), (tw - 6, 0), (tw, tr_h), (0, tr_h)], fill=255)
    im.paste(tg, (cx - tw // 2, base_y - tr_h), m)
    if kind in (0, 1):
        k = 1.0 if kind == 0 else 1.12
        cy = base_y - tr_h - 80
        sp = [(-130, 40, 150), (135, 20, 158), (0, -70, 190), (-20, -230, 142), (95, -205, 104), (-110, -150, 96)]
        greens = [(64, 168, 84), (80, 182, 90), (56, 154, 80), (96, 196, 96)]
        for i, (dx, dy, r) in sorted(enumerate(sp), key=lambda e: -e[1][1]):
            col = greens[(i + seed) % 4] if kind == 0 else tuple(int(v * 0.95) for v in greens[(i + seed + 1) % 4])
            s_img = sphere_img(r * k, col, seed=seed * 7 + i)
            im.alpha_composite(s_img, (int(cx + dx * k - s_img.width / 2), int(cy + dy * k - s_img.height / 2)))
        if kind == 1:  # buah / bunga kecil
            d = ImageDraw.Draw(im)
            for _ in range(16):
                px, py = cx + rng.normal(0, 130), cy + rng.normal(-60, 120)
                d.ellipse([px - 7, py - 7, px + 7, py + 7], fill=(255, 120, 130, 255))
    else:
        cvs = Cv(Wc, Hc, 1)
        tiers = [(base_y - 130, 250, 170), (base_y - 280, 215, 170), (base_y - 420, 175, 160), (base_y - 540, 130, 150)]
        for i, (yb, hw, hh) in enumerate(tiers):
            apex = yb - hh
            pts = [(cx, apex), (cx + hw, yb), (cx + hw * 0.55, yb + 18), (cx, yb + 8), (cx - hw * 0.55, yb + 18), (cx - hw, yb)]
            cvs.fill(pts, [(0, (30, 110, 70)), (0.55, (52, 148, 88)), (1, (86, 182, 104))], True)
            cvs.overlay([(cx + 8, apex + 10), (cx + hw, yb), (cx + hw * 0.5, yb + 14), (cx + 8, yb + 4)],
                        (255, 255, 255, 34), blur=6)
        im.alpha_composite(cvs.im)
    return Sprite(im, (cx, base_y), 7)


def make_bush(seed):
    Wc, Hc = 320, 190
    im = Image.new("RGBA", (Wc, Hc), (0, 0, 0, 0))
    sh = Image.new("RGBA", (Wc, Hc), (10, 40, 20, 0))
    ImageDraw.Draw(sh).ellipse([10, 150, 250, 186], fill=(10, 40, 20, 95))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(9)))
    for i, (dx, dy, r) in enumerate([(-70, 0, 54), (70, 4, 58), (0, -22, 70)]):
        s = sphere_img(r, [(70, 170, 84), (88, 186, 92), (60, 156, 78)][(i + seed) % 3], seed=seed * 5 + i)
        im.alpha_composite(s, (int(160 + dx - s.width / 2), int(150 + dy - s.height / 2) - 30))
    d = ImageDraw.Draw(im)
    rng = np.random.default_rng(seed)
    for _ in range(9):
        px, py = 160 + rng.normal(0, 60), 90 + rng.normal(0, 22)
        d.ellipse([px - 5, py - 5, px + 5, py + 5], fill=[(255, 230, 90, 255), (255, 140, 160, 255)][int(rng.integers(0, 2))])
    return Sprite(im, (160, 168), 5)


def make_billboard(text, c1, c2):
    Wc, Hc = 780, 370
    cv = Cv(Wc, Hc, 2)
    cv.overlay([(40, 330), (700, 366)], (10, 30, 20, 105), blur=10, ellipse=True)
    for x in (150, 600):
        cv.fill([(x, 220), (x + 26, 220), (x + 26, 348), (x, 348)], [(0, (150, 154, 164)), (1, (86, 90, 102))], True)
    cv.rfill((26, 30, 754, 244), 22, [(0, (250, 250, 252)), (1, (190, 194, 204))])
    cv.rfill((40, 44, 740, 230), 14, [(0, c1), (1, c2)])
    cv.overlay([(48, 50), (732, 50), (732, 112), (48, 126)], (255, 255, 255, 52), blur=3)
    for x0 in (60, 120):
        cv.overlay([(x0, 54), (x0 + 36, 54), (x0 - 28, 224), (x0 - 64, 224)], (255, 255, 255, 60))
    cv.text((392, 140), text, 108, (255, 255, 255, 255), "mm")
    cv.text((392, 142), text, 108, (255, 255, 255, 0), "mm")
    return Sprite(cv.done(), (390, 346), 6)


def make_stand(seed):
    Wc, Hc = 1560, 620
    rng = np.random.default_rng(seed)
    cv = Cv(Wc, Hc, 1)
    cv.overlay([(40, 570), (1500, 610)], (10, 30, 20, 100), blur=14, ellipse=True)
    cv.fill([(40, 570), (40, 170), (1520, 170), (1520, 570)], [(0, (212, 216, 228)), (1, (140, 148, 164))])
    pal = [(235, 70, 70), (250, 200, 50), (70, 130, 235), (255, 255, 255), (60, 190, 120), (240, 140, 60), (170, 90, 220)]
    for row in range(7):
        y = 215 + row * 50
        cv.fill([(40, y + 30), (1520, y + 30), (1520, y + 48), (40, y + 48)], [(0, (120, 128, 146)), (1, (96, 104, 122))])
        for x in range(64, 1500, 27):
            c = pal[int(rng.integers(0, len(pal)))]
            xx = x + rng.uniform(-3, 3)
            cv.circle((xx, y + 14), 12, [(0, shade(c, 1.12)), (1, shade(c, 0.7))])
            cv.circle((xx + 1, y - 6), 8.5, [(0, (246, 206, 170)), (1, (206, 150, 116))])
    cv.fill([(0, 175), (1560, 175), (1520, 70), (40, 70)], [(0, (240, 80, 80)), (1, (168, 28, 40))])
    cv.overlay([(40, 72), (1520, 72), (1530, 98), (30, 98)], (255, 255, 255, 70), blur=3)
    cv.fill([(40, 150), (1520, 150), (1524, 175), (36, 175)], [(0, (255, 255, 255)), (1, (205, 210, 220))])
    for x in range(50, 1530, 190):
        cv.fill([(x, 175), (x + 16, 175), (x + 16, 570), (x, 570)], [(0, (150, 156, 170)), (1, (96, 102, 118))], True)
    cv.fill([(40, 560), (1520, 560), (1520, 575), (40, 575)], [(0, (60, 66, 80)), (1, (40, 44, 56))])
    return Sprite(cv.done(), (780, 580), 7)


def make_banner(text, checker=False):
    Wc, Hc = 1720, 150
    cv = Cv(Wc, Hc, 2)
    cv.rfill((0, 0, Wc, Hc), 18, [(0, (34, 44, 92)), (1, (14, 20, 52))])
    if checker:
        for i in range(0, Wc, 30):
            for j, y in enumerate((0, 30)):
                if ((i // 30) + j) % 2 == 0:
                    cv.fill([(i, y), (i + 30, y), (i + 30, y + 30), (i, y + 30)], [(0, (250, 250, 250)), (1, (230, 230, 235))])
                    cv.fill([(i, Hc - y - 30), (i + 30, Hc - y - 30), (i + 30, Hc - y), (i, Hc - y)],
                            [(0, (250, 250, 250)), (1, (230, 230, 235))])
    cv.overlay([(0, 0), (Wc, 0), (Wc, 60), (0, 74)], (255, 255, 255, 38), blur=2)
    cv.text((Wc / 2 + 4, Hc / 2 + 5), text, 96, (0, 0, 0, 140), "mm")
    cv.text((Wc / 2, Hc / 2), text, 96, (255, 255, 255, 255), "mm")
    return Sprite(cv.done(), (Wc / 2, Hc), 6)


CAR_W, CAR_H, CAR_GROUND = 760, 500, 420
CAR_PX_PER_M = 320.0


def _mir(pts, w=CAR_W):
    return [(w - x, y) for x, y in pts]


def make_car(main, stripe=None, wing_acc=None, plate="RACE"):
    ss = 2
    cv = Cv(CAR_W, CAR_H, ss)
    bl = Cv(CAR_W, CAR_H, ss)                   # lapisan cahaya lampu rem (bloom)
    deep, mid, light = shade(main, .32), shade(main, .80), tint(main, .38)
    wing_acc = wing_acc or tint(main, .15)
    # bayangan kontak (sumber cahaya dari kanan -> bayangan bergeser ke kiri)
    cv.overlay([(30, 396), (730, 446)], (0, 0, 0, 120), blur=11, ellipse=True)
    cv.overlay([(66, 404), (662, 438)], (0, 0, 0, 150), blur=7, ellipse=True)
    # ban belakang
    ts = [(0, (14, 14, 18)), (0.55, (66, 66, 76)), (0.85, (40, 40, 48)), (1, (16, 16, 20))]
    cv.rfill((26, 188, 150, 424), 30, ts, True)
    cv.rfill((610, 188, 734, 424), 30, ts, True)
    for x in (50, 76, 102, 128):
        cv.line([(x, 236), (x, 420)], (8, 8, 10, 110), 2)
        cv.line([(CAR_W - x, 236), (CAR_W - x, 420)], (8, 8, 10, 110), 2)
    cv.overlay([(28, 190), (60, 190), (60, 424), (28, 424)], (255, 255, 255, 18), blur=4)
    # kabin
    cabin = [(150, 214), (186, 104), (250, 62), (510, 62), (574, 104), (610, 214)]
    cv.fill(cabin, [(0, tint(main, .30)), (0.4, main), (1, mid)])
    glass = [(206, 210), (232, 116), (268, 90), (492, 90), (528, 116), (554, 210)]
    cv.fill(glass, [(0, (62, 84, 124)), (0.45, (22, 32, 56)), (1, (8, 12, 24))])
    cv.overlay([(300, 92), (376, 92), (322, 208), (246, 208)], (255, 255, 255, 62), blur=4)
    cv.overlay([(396, 92), (414, 92), (372, 208), (354, 208)], (255, 255, 255, 34), blur=2)
    cv.overlay([(262, 64), (500, 64), (534, 80), (234, 80)], (255, 255, 255, 90), blur=3)
    cv.overlay([(150, 214), (186, 104), (214, 104), (190, 214)], (0, 0, 0, 55), blur=5)
    cv.overlay([(574, 104), (610, 214), (590, 214), (560, 104)], (255, 255, 255, 40), blur=4)
    cv.fill([(336, 98), (424, 98), (422, 108), (338, 108)], [(0, (210, 36, 36)), (1, (120, 10, 14))])
    bl.fill([(336, 98), (424, 98), (422, 108), (338, 108)], [(0, (255, 120, 100)), (1, (255, 60, 50))])
    # deck belakang
    cv.fill([(96, 238), (664, 238), (628, 200), (132, 200)], [(0, tint(main, .12)), (1, main)])
    cv.fill([(250, 208), (510, 208), (522, 232), (238, 232)], [(0, (10, 10, 14)), (1, (34, 34, 42))])
    for x in range(262, 500, 24):
        cv.line([(x, 210), (x - 6, 230)], (90, 94, 108, 190), 3)
    # bodi belakang
    body = [(88, 236), (672, 236), (704, 262), (714, 300), (702, 342), (642, 374), (604, 394),
            (156, 394), (118, 374), (58, 342), (46, 300), (56, 262)]
    cv.fill(body, [(0, tint(main, .10)), (0.32, main), (1, shade(main, .50))])
    cv.overlay([(46, 236), (150, 236), (160, 394), (60, 394)], (0, 0, 0, 74), blur=18)
    cv.overlay([(676, 250), (708, 266), (716, 322), (690, 378), (674, 380)], (255, 255, 255, 86), blur=8)
    cv.overlay([(110, 246), (650, 246), (662, 256), (98, 256)], (255, 255, 255, 62), blur=3)
    cv.overlay([(70, 300), (690, 300), (690, 306), (70, 306)], (0, 0, 0, 90), blur=2)
    # lampu belakang
    for pts in ([(90, 246), (326, 252), (324, 290), (96, 288)],):
        cv.fill(pts, [(0, (14, 14, 18)), (1, (26, 26, 32))])
        cv.fill(_mir(pts), [(0, (14, 14, 18)), (1, (26, 26, 32))])
    l1 = [(98, 254), (318, 260), (316, 282), (104, 280)]
    for pts in (l1, _mir(l1)):
        cv.fill(pts, [(0, (170, 18, 28)), (1, (96, 6, 14))])
        bl.fill(pts, [(0, (255, 110, 90)), (1, (255, 52, 46))])
    cv.fill([(318, 264), (442, 264), (442, 276), (318, 276)], [(0, (130, 10, 18)), (1, (80, 6, 12))])
    bl.fill([(318, 264), (442, 264), (442, 276), (318, 276)], [(0, (255, 90, 80)), (1, (255, 50, 46))])
    cv.overlay([(104, 256), (310, 262), (310, 266), (104, 260)], (255, 255, 255, 70), blur=1)
    # ventilasi
    v1 = [(122, 310), (258, 310), (242, 354), (138, 354)]
    for pts in (v1, _mir(v1)):
        cv.fill(pts, [(0, (14, 14, 18)), (1, (38, 38, 46))])
    for y in range(316, 352, 8):
        cv.line([(130, y), (254, y)], (80, 84, 98, 160), 2)
        cv.line([(CAR_W - 254, y), (CAR_W - 130, y)], (80, 84, 98, 160), 2)
    # plat nomor
    cv.rfill((298, 306, 462, 354), 6, [(0, (252, 252, 248)), (1, (206, 206, 200))])
    cv.text((380, 331), plate, 30, (24, 28, 44, 255), "mm")
    # diffuser & knalpot
    cv.fill([(176, 360), (584, 360), (614, 396), (146, 396)], [(0, (16, 16, 20)), (1, (44, 44, 52))])
    for x in range(214, 548, 38):
        cv.line([(x, 364), (x + (x - 380) * 0.10, 394)], (84, 88, 100, 220), 3)
    for x in (270, 490):
        cv.circle((x, 374), 23, [(0, (232, 236, 244)), (1, (104, 108, 120))])
        cv.circle((x, 374), 16, [(0, (8, 8, 10)), (1, (44, 44, 52))])
        cv.overlay([(x - 20, 354), (x - 4, 362)], (255, 255, 255, 80), blur=2, ellipse=True)
    # garis balap
    if stripe:
        sc = stripe
        cv.fill([(360, 62), (400, 62), (402, 90), (358, 90)], [(0, sc), (1, shade(sc, .8))])
        cv.fill([(352, 200), (408, 200), (412, 238), (348, 238)], [(0, sc), (1, shade(sc, .82))])
        cv.fill([(348, 238), (412, 238), (414, 298), (346, 298)], [(0, sc), (1, shade(sc, .75))])
    # sayap belakang
    for x0 in (212, 516):
        cv.fill([(x0, 192), (x0 + 30, 192), (x0 + 34, 238), (x0 - 2, 238)], [(0, (74, 78, 90)), (1, (26, 28, 34))], True)
    cv.overlay([(60, 198), (700, 198), (684, 220), (76, 220)], (0, 0, 0, 100), blur=7)
    cv.fill([(34, 158), (726, 158), (718, 196), (42, 196)], [(0, (84, 88, 100)), (1, (20, 22, 26))])
    cv.fill([(38, 146), (722, 146), (726, 158), (34, 158)], [(0, tint(wing_acc, .20)), (1, wing_acc)])
    cv.overlay([(50, 148), (710, 148), (712, 152), (48, 152)], (255, 255, 255, 120), blur=1)
    for pts in ([(22, 124), (60, 124), (66, 214), (28, 214)],):
        cv.fill(pts, [(0, wing_acc), (1, shade(wing_acc, .5))], True)
        cv.fill(_mir(pts), [(0, shade(wing_acc, .5)), (1, tint(wing_acc, .15))], True)
    base = cv.done()
    bloom_core = bl.done()
    glow = Image.new("RGBA", bloom_core.size, (255, 60, 50, 0))
    glow.alpha_composite(bloom_core.filter(ImageFilter.GaussianBlur(14)))
    glow2 = bloom_core.filter(ImageFilter.GaussianBlur(5))
    return base, bloom_core, glow, glow2


def make_muscle(main, stripe=None, wing_acc=None, plate="MUSCLE"):
    """Muscle car tampak belakang: bodi lebar, ban belakang tebal, ducktail, dua garis balap, knalpot ganda."""
    ss = 2
    cv = Cv(CAR_W, CAR_H, ss)
    bl = Cv(CAR_W, CAR_H, ss)                   # lapisan cahaya lampu rem (bloom)
    stripe = stripe or (240, 240, 244)
    wing_acc = wing_acc or shade(main, .92)
    cv.overlay([(30, 396), (730, 446)], (0, 0, 0, 120), blur=11, ellipse=True)
    cv.overlay([(64, 406), (696, 440)], (0, 0, 0, 150), blur=7, ellipse=True)
    # ban belakang tebal
    ts = [(0, (12, 12, 16)), (0.5, (72, 72, 82)), (0.85, (40, 40, 48)), (1, (14, 14, 18))]
    cv.rfill((40, 318, 172, 424), 34, ts, True)
    cv.rfill((588, 318, 720, 424), 34, ts, True)
    for x in range(56, 164, 14):
        cv.line([(x, 372), (x + 3, 420)], (8, 8, 10, 120), 2)
        cv.line([(CAR_W - x, 372), (CAR_W - x - 3, 420)], (8, 8, 10, 120), 2)
    cv.overlay([(44, 330), (70, 330), (70, 420), (44, 420)], (255, 255, 255, 22), blur=4)
    # kabin: atap + kaca belakang
    roof = [(214, 66), (546, 66), (600, 120), (628, 206), (132, 206), (160, 120)]
    cv.fill(roof, [(0, tint(main, .30)), (0.4, main), (1, shade(main, .72))])
    glass = [(232, 104), (528, 104), (566, 188), (194, 188)]
    cv.fill(glass, [(0, (66, 88, 128)), (0.45, (22, 30, 54)), (1, (8, 12, 22))])
    cv.overlay([(300, 106), (376, 106), (322, 186), (246, 186)], (255, 255, 255, 60), blur=4)
    cv.overlay([(394, 106), (412, 106), (370, 186), (352, 186)], (255, 255, 255, 32), blur=2)
    cv.overlay([(224, 68), (536, 68), (570, 90), (190, 90)], (255, 255, 255, 85), blur=3)
    cv.overlay([(160, 120), (232, 104), (194, 188), (136, 206)], (0, 0, 0, 60), blur=4)
    cv.overlay([(600, 120), (528, 104), (566, 188), (624, 206)], (255, 255, 255, 35), blur=4)
    hm = [(344, 108), (416, 108), (414, 118), (346, 118)]
    cv.fill(hm, [(0, (210, 36, 36)), (1, (120, 10, 14))])
    bl.fill(hm, [(0, (255, 120, 100)), (1, (255, 60, 50))])
    # bodi
    body = [(98, 200), (662, 200), (692, 222), (708, 258), (710, 300), (702, 350), (680, 382), (646, 398),
            (114, 398), (80, 382), (58, 350), (50, 300), (52, 258), (68, 222)]
    cv.fill(body, [(0, tint(main, .12)), (0.30, main), (1, shade(main, .50))])
    cv.overlay([(50, 214), (150, 214), (160, 398), (58, 398)], (0, 0, 0, 80), blur=16)
    cv.overlay([(676, 230), (710, 262), (716, 330), (692, 384), (676, 384)], (255, 255, 255, 90), blur=8)
    cv.overlay([(110, 206), (650, 206), (686, 226), (74, 226)], (255, 255, 255, 70), blur=3)
    cv.overlay([(66, 292), (694, 292), (694, 298), (66, 298)], (0, 0, 0, 90), blur=2)
    cv.overlay([(66, 299), (694, 299), (694, 303), (66, 303)], (255, 255, 255, 40), blur=1)
    # ducktail
    cv.overlay([(96, 206), (664, 206), (676, 220), (84, 220)], (0, 0, 0, 95), blur=4)
    cv.fill([(108, 188), (652, 188), (668, 206), (92, 206)], [(0, tint(wing_acc, .22)), (1, wing_acc)])
    cv.overlay([(120, 190), (640, 190), (646, 194), (114, 194)], (255, 255, 255, 130), blur=1)
    # dua garis balap
    for x0 in (340, 394):
        cv.fill([(x0, 190), (x0 + 26, 190), (x0 + 26, 282), (x0, 282)], [(0, tint(stripe, .10)), (1, shade(stripe, .86))])
    # lampu belakang (tiga sekat)
    housing = [(86, 226), (330, 230), (328, 282), (92, 282)]
    for pts in (housing, _mir(housing)):
        cv.fill(pts, [(0, (14, 14, 18)), (1, (28, 28, 34))])
    lens = [(94, 234), (322, 238), (320, 274), (98, 274)]
    for pts in (lens, _mir(lens)):
        cv.fill(pts, [(0, (176, 20, 30)), (1, (100, 8, 16))])
        bl.fill(pts, [(0, (255, 110, 90)), (1, (255, 52, 46))])
    for x in (172, 250):
        cv.line([(x, 236), (x - 2, 274)], (20, 20, 26, 255), 5)
        cv.line([(CAR_W - x, 236), (CAR_W - x + 2, 274)], (20, 20, 26, 255), 5)
    cv.overlay([(100, 240), (316, 244), (316, 248), (100, 244)], (255, 255, 255, 80), blur=1)
    cv.overlay([(CAR_W - 316, 244), (CAR_W - 100, 240), (CAR_W - 100, 244), (CAR_W - 316, 248)], (255, 255, 255, 80), blur=1)
    cv.rfill((334, 246, 426, 268), 6, [(0, (240, 242, 248)), (0.5, (130, 136, 150)), (1, (220, 224, 232))])
    # plat nomor
    cv.rfill((298, 288, 462, 328), 6, [(0, (252, 252, 248)), (1, (206, 206, 200))])
    cv.text((380, 309), plate, 26, (24, 28, 44, 255), "mm")
    # bumper krom + valance + knalpot ganda
    cv.rfill((86, 332, 674, 352), 9, [(0, (252, 252, 255)), (0.45, (150, 156, 170)), (1, (226, 230, 238))])
    cv.fill([(140, 352), (620, 352), (646, 398), (114, 398)], [(0, (18, 18, 22)), (1, (46, 46, 56))])
    cv.overlay([(150, 356), (610, 356), (606, 362), (154, 362)], (255, 255, 255, 40), blur=2)
    for x in (236, 524):
        cv.circle((x, 378), 26, [(0, (236, 240, 246)), (1, (100, 104, 116))])
        cv.circle((x, 378), 18, [(0, (6, 6, 8)), (1, (40, 40, 48))])
        cv.overlay([(x - 22, 356), (x - 6, 364)], (255, 255, 255, 90), blur=2, ellipse=True)
    base = cv.done()
    bloom_core = bl.done()
    glow = Image.new("RGBA", bloom_core.size, (255, 60, 50, 0))
    glow.alpha_composite(bloom_core.filter(ImageFilter.GaussianBlur(14)))
    glow2 = bloom_core.filter(ImageFilter.GaussianBlur(5))
    return base, bloom_core, glow, glow2


def car_variants(main, stripe=None, wing_acc=None, plate="MUSCLE"):
    base, core, glow, glow2 = make_muscle(main, stripe, wing_acc, plate)
    out = []
    for k in (0.22, 0.5, 0.78, 1.0):
        im = base.copy()
        im.alpha_composite(fade_layer(core, 0.35 + 0.65 * k))
        im.alpha_composite(fade_layer(glow2, 0.55 * k))
        im.alpha_composite(fade_layer(glow, 0.95 * k))
        out.append(Sprite(im, (CAR_W / 2, CAR_GROUND), 6))
    return out


# ---------------------------------------------------------------- langit & pegunungan
def build_sky():
    t = (np.linspace(0, 1, HOR, dtype=np.float32) ** 1.25)[:, None]
    top, mid, hor = np.array((30, 58, 148), np.float32), np.array((150, 118, 196), np.float32), np.array((250, 212, 172), np.float32)
    a = np.clip(t / 0.55, 0, 1)
    b = np.clip((t - 0.55) / 0.45, 0, 1)
    col = np.where(t < 0.55, top + (mid - top) * a, mid + (hor - mid) * b)
    arr = np.tile(col[:, None, :], (1, W, 1))
    yy, xx = np.mgrid[0:HOR, 0:W].astype(np.float32)
    r = np.hypot(xx - 850, yy - 520)
    g = np.clip(np.exp(-(r / 420) ** 2) * 0.55 + np.exp(-(r / 120) ** 2) * 0.50, 0, 0.96)
    arr = arr * (1 - g[..., None]) + np.array((255, 200, 128), np.float32) * g[..., None]
    disc = np.clip((64 - r) / 5 + 0.5, 0, 1)
    arr = arr * (1 - disc[..., None]) + np.array((255, 246, 222), np.float32) * disc[..., None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


PANW = 3240


def build_range(height, amps, seed, c_top, c_bot, snow=0, base_off=50):
    rng = np.random.default_rng(seed)
    x = np.arange(PANW, dtype=np.float32)
    h = np.zeros(PANW, np.float32)
    for k, a in amps:
        h += a * (1 - np.abs(np.sin(2 * np.pi * k * x / PANW + rng.uniform(0, 6.28))))
    top = height - base_off - h
    rows = np.arange(height, dtype=np.float32)[:, None]
    cov = np.clip(rows - top[None, :] + 0.5, 0, 1)
    tcol = np.clip((rows - top[None, :]) / max(1, height * 0.55), 0, 1)
    c0, c1 = np.array(c_top, np.float32), np.array(c_bot, np.float32)
    col = c0 + (c1 - c0) * np.clip(rows / height, 0, 1)[..., None] * np.ones((1, PANW, 1), np.float32)
    slope = np.gradient(gblur(top[None, :], 3.0)[0])
    lit = np.clip(1 - slope * 0.22, 0.78, 1.18)[None, :, None]
    col = col * lit
    if snow:
        sn = np.clip((snow - (rows - top[None, :])) / 6.0 + 0.5, 0, 1) * (rows >= top[None, :])
        sn = sn * np.clip((h[None, :] - h.max() * 0.55) / 10.0, 0, 1)
        col = col * (1 - sn[..., None] * 0.9) + np.array((255, 228, 210), np.float32) * sn[..., None] * 0.9
    arr = np.dstack([np.clip(col, 0, 255), cov * 255]).astype(np.uint8)
    return np.tile(arr, (1, 2, 1))  # dua kali lebar -> crop tanpa wrap


def build_forest(seed=3, height=130):
    rng = np.random.default_rng(seed)
    im = Image.new("RGBA", (PANW, height), (0, 0, 0, 0))
    for row, (cols, ybase, rr) in enumerate([([(34, 112, 70), (40, 124, 74)], 78, (38, 58)),
                                              ([(56, 148, 80), (70, 164, 88), (84, 176, 94)], 96, (30, 46))]):
        x = -20
        while x < PANW + 20:
            r = float(rng.uniform(*rr))
            s = sphere_img(r, cols[int(rng.integers(0, len(cols)))], seed=int(rng.integers(0, 9999)), amb=0.5)
            for off in (0, -PANW, PANW):
                if -r * 2 < x + off < PANW + r * 2:
                    im.alpha_composite(s, (int(x + off - s.width / 2), int(ybase - s.height / 2 + rng.uniform(-8, 8)))) \
                        if (x + off - s.width / 2) >= 0 and (x + off + s.width / 2) <= PANW else composite(im, s, x + off - s.width / 2, ybase - s.height / 2)
            x += r * float(rng.uniform(1.0, 1.4))
    ar = np.array(im)
    return np.tile(ar, (1, 2, 1))


def build_clouds(seed=11, height=380):
    rng = np.random.default_rng(seed)
    lay = Image.new("RGBA", (PANW, height), (255, 238, 216, 0))
    shade_l = Image.new("RGBA", (PANW, height), (214, 142, 160, 0))
    dw, ds = ImageDraw.Draw(lay), ImageDraw.Draw(shade_l)
    for _ in range(15):
        cx, cy = rng.uniform(0, PANW), rng.uniform(70, height - 110)
        n = int(rng.integers(5, 9))
        sc = rng.uniform(0.8, 1.6)
        for _ in range(n):
            ox, oy, r = rng.normal(0, 70 * sc), rng.normal(0, 14 * sc), rng.uniform(26, 54) * sc
            for off in (-PANW, 0, PANW):
                ds.ellipse([cx + ox + off - r, cy + oy + 16 - r, cx + ox + off + r, cy + oy + 16 + r], fill=(214, 142, 160, 235))
                dw.ellipse([cx + ox + off - r, cy + oy - r, cx + ox + off + r, cy + oy + r], fill=(255, 240, 222, 240))
    shade_l = shade_l.filter(ImageFilter.GaussianBlur(7))
    lay = lay.filter(ImageFilter.GaussianBlur(3.2))
    shade_l.alpha_composite(lay)
    ar = np.array(shade_l)
    return np.tile(ar, (1, 2, 1))


def build_vignette():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    r = np.hypot((xx - W / 2) / (W * 0.72), (yy - H * 0.52) / (H * 0.62))
    a = np.clip((r - 0.55) / 0.75, 0, 1) ** 1.6 * 120
    top = np.clip(1 - yy / 360.0, 0, 1) ** 1.5 * 70
    bot = np.clip((yy - 1480) / 440.0, 0, 1) ** 1.3 * 105
    al = np.clip(a + top + bot, 0, 255)
    arr = np.zeros((H, W, 4), np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2] = 26, 12, 40
    arr[..., 3] = al.astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


# ================================================================== SUARA (edge-tts) & RENCANA WAKTU
def _norm(w):
    return re.sub(r"[^\w]", "", w.lower())


async def _tts_one(text, voice, rate, mp3):
    import edge_tts
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:
        comm = edge_tts.Communicate(text, voice, rate=rate)
    evs = []
    with open(mp3, "wb") as f:
        async for ch in comm.stream():
            t = ch.get("type")
            if t == "audio":
                f.write(ch["data"])
            elif t in ("WordBoundary", "SentenceBoundary"):
                evs.append(dict(type=t, off=ch["offset"] / 1e7, dur=ch["duration"] / 1e7, text=ch["text"]))
    return evs


def _words_from(evs, text, dur):
    ws = [e for e in evs if e["type"] == "WordBoundary"]
    if ws:
        return [(e["text"], e["off"], e["off"] + e["dur"]) for e in ws]
    out = []
    ss = [e for e in evs if e["type"] == "SentenceBoundary"]
    spans = [(e["text"], e["off"], e["dur"]) for e in ss] or [(text, 0.0, dur * 0.97)]
    for txt, off, d in spans:
        toks = txt.split()
        tot = sum(len(t) + 1 for t in toks) or 1
        acc = off
        for tk in toks:
            dt = d * (len(tk) + 1) / tot
            out.append((tk, acc, acc + dt))
            acc += dt
    return out


def _read_wav(path):
    with wave.open(str(path), "rb") as w:
        n, ch = w.getnframes(), w.getnchannels()
        a = np.frombuffer(w.readframes(n), np.int16).astype(np.float32) / 32768.0
    return a.reshape(-1, ch).mean(axis=1) if ch > 1 else a


def synth_scene(idx, text, voice, rate_pct, tmp):
    rate = f"{rate_pct:+d}%"
    key = hashlib.md5(f"{voice}|{rate}|{text}".encode()).hexdigest()[:16]
    mp3, js, wav = tmp / f"{key}.mp3", tmp / f"{key}.json", tmp / f"{key}.wav"
    evs, ok = None, False
    if mp3.exists() and js.exists():
        evs, ok = json.loads(js.read_text(encoding="utf-8")), True
    else:
        try:
            evs = asyncio.run(_tts_one(text, voice, rate, mp3))
            js.write_text(json.dumps(evs), encoding="utf-8")
            ok = True
        except Exception as e:
            print(f"  ! edge-tts gagal ({e}); adegan {idx} pakai suara senyap (durasi perkiraan)")
    if ok:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(mp3), "-ac", "1", "-ar", str(SR), str(wav)], check=True)
        a = _read_wav(wav)
        dur = len(a) / SR
    else:
        dur = max(2.5, len(text) / 14.0 / (1 + rate_pct / 100.0))
        a = np.zeros(int(dur * SR), np.float32)
        evs = []
    return dict(wav=a, dur=dur, words=_words_from(evs, text, dur), real=ok)


def find_word(words, key):
    for w, t0, t1 in words:
        if _norm(w).startswith(key):
            return t0
    return None


def chunk_lines(words):
    lines, cur = [], []
    for w, t0, t1 in words:
        w = w.strip()
        if not w:
            continue
        cur.append((w, t0, t1))
        chars = sum(len(x[0]) + 1 for x in cur)
        if len(cur) >= 4 or chars >= 22 or w[-1] in ".!?,":
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    return lines


def build_plan(args, tmp):
    n = len(SCENES)
    lead, pad, first_lead, end_hold = 0.30, 0.50, 0.90, 2.4
    rate = args.rate
    for _ in range(4):
        vs = [synth_scene(i, s["text"], args.voice, rate, tmp) for i, s in enumerate(SCENES)]
        V = sum(v["dur"] for v in vs)
        fixed = n * (lead + pad) + (first_lead - lead) + end_hold
        total = V + fixed
        if total <= TMAX or rate >= 45:
            break
        ratio = V / (TMAX - 0.5 - fixed)
        rate = min(45, int(math.ceil(((1 + rate / 100.0) * ratio - 1) * 100)) + 1)
        print(f"  durasi {total:.1f}s terlalu panjang -> ulang suara dengan rate {rate:+d}%")
    extra = max(0.0, (TMIN - total) / n)
    scenes, t = [], 0.0
    for i, (s, v) in enumerate(zip(SCENES, vs)):
        ld = first_lead if i == 0 else lead
        d = ld + v["dur"] + pad + extra + (end_hold if i == n - 1 else 0.0)
        words = [(w, t + ld + a, t + ld + b) for w, a, b in v["words"]]
        scenes.append(dict(key=s["key"], start=t, dur=d, vt0=t + ld, vdur=v["dur"], words=words, wav=v["wav"]))
        t += d
    total = t
    sc = scenes
    p = dict(scenes=sc, total=total, fps=FPS)
    p["t_lo"] = find_word(sc[1]["words"], "padam") or sc[1]["start"] + 0.62 * sc[1]["dur"]
    p["t_lit0"] = find_word(sc[1]["words"], "menyala") or sc[1]["start"] + 0.2
    p["t_brake"] = find_word(sc[3]["words"], "rem") or sc[3]["start"] + 0.25 * sc[3]["dur"]
    p["t_pass"] = find_word(sc[5]["words"], "menyalip") or sc[5]["start"] + 0.68 * sc[5]["dur"]
    p["t_fin"] = find_word(sc[6]["words"], "finis") or sc[6]["start"] + 0.35 * sc[6]["dur"]
    gap = max(0.28, (p["t_lo"] - 0.45 - p["t_lit0"]) / 4.0)
    p["t_lights"] = [p["t_lo"] - 0.45 - (4 - k) * gap for k in range(5)]
    allw = [x for s in sc for x in s["words"]]
    p["sublines"] = [dict(t0=l[0][1], t1=l[-1][2], words=l) for l in chunk_lines(allw)]
    return p


# ================================================================== SIMULASI BERSAMA (visual + audio)
def seq(keys, gap=0.4):
    out, last = [], -1e9
    for t, v in keys:
        t = max(t, last + gap)
        out.append((t, v))
        last = t
    return out


def smooth(y, sigma_s):
    sg = max(0.5, sigma_s * SIM_HZ)
    k = np.exp(-0.5 * (np.arange(-int(3 * sg), int(3 * sg) + 1) / sg) ** 2)
    k /= k.sum()
    pad = len(k) // 2
    return np.convolve(np.pad(y, pad, mode="edge"), k, mode="valid")


def kser(keys, T, sig=0.4, gap=0.4):
    ks = seq(keys, gap)
    return smooth(np.interp(T, [k[0] for k in ks], [k[1] for k in ks]), sig)


def curvature(s, curves):
    s = np.asarray(s, np.float64)
    c = np.zeros_like(s)
    for a, b, k in curves:
        u = (s - a) / (b - a)
        c += np.where((u > 0) & (u < 1), k * np.sin(np.pi * np.clip(u, 0, 1)) ** 2, 0.0)
    return c


GEAR_TH = [0, 85, 135, 180, 225, 265, 330]


def gear_rpm(kmh, scale=1.0):
    k = kmh * scale
    g = np.clip(np.searchsorted(GEAR_TH, k, side="right") - 1, 0, 5)
    lo = np.array(GEAR_TH)[g]
    hi = np.array(GEAR_TH)[g + 1]
    fr = np.clip((k - lo) / (hi - lo), 0, 1)
    rpm_lo = np.where(g == 0, 3800.0, 3200.0)
    return rpm_lo + (6900.0 - rpm_lo) * fr, g + 1


def build_sim(plan):
    total = plan["total"]
    T = np.arange(int(total * SIM_HZ) + 2) / SIM_HZ
    dt = 1.0 / SIM_HZ
    sc = plan["scenes"]
    st = [s["start"] for s in sc]
    du = [s["dur"] for s in sc]
    tL, tB, tP, tF = plan["t_lo"], plan["t_brake"], plan["t_pass"], plan["t_fin"]
    k3 = 1 / 3.6
    vk = [(0, 0), (tL + 0.12, 0), (tL + 1.8, 105), (st[2] + 0.25 * du[2], 215), (st[2] + 0.75 * du[2], 280),
          (tB - 0.05, 305), (tB + 2.5, 105), (st[4] + 0.05 * du[4], 100), (st[4] + 0.55 * du[4], 95),
          (st[5] + 0.05 * du[5], 190), (tP, 262), (st[6] + 0.1 * du[6], 290), (tF, 305), (tF + 2.6, 170),
          (st[7] + 0.5 * du[7], 120), (total + 1, 80)]
    v = np.clip(kser([(a, b * k3) for a, b in vk], T, 0.3), 0, None)
    s = -16.0 + np.cumsum(v) * dt
    a = np.gradient(v, dt)

    def s_at(t):
        return float(np.interp(t, T, s))

    tA0, tA1 = st[3] + 0.55 * du[3], st[4] + 0.55 * du[4]
    curves = [(s_at(st[2] + 0.15 * du[2]), s_at(st[2] + 0.5 * du[2]), -0.0016),
              (s_at(st[2] + 0.5 * du[2]), s_at(st[2] + 0.9 * du[2]), 0.0016),
              (s_at(tA0), s_at(tA1), 0.0085),
              (s_at(tA1), s_at(st[5] + 0.2 * du[5]), -0.0060)]
    cs = curvature(s, curves)
    yaw = np.cumsum(cs * v) * dt
    lat_real = np.abs(cs) * v * v / 9.81
    roll = smooth(np.clip(-cs * v * v * 0.22, -3.2, 3.2), 0.2)
    brake = smooth(np.clip(-a / 11.0, 0, 1), 0.08)
    thr = smooth(np.clip(0.45 + a / 7.0, 0.08, 1.0) * (v > 0.3), 0.1)
    heat = np.zeros_like(T)
    h = 0.0
    for i in range(len(T)):
        tau = 0.8 if brake[i] > 0.15 else 3.8
        tgt = min(1.0, brake[i] * 1.6) if brake[i] > 0.15 else 0.0
        h += (tgt - h) * dt / tau
        heat[i] = h
    heat = np.clip(heat * 1.35, 0, 1)
    tmid = 0.5 * (tA0 + tA1)
    tmidB = 0.5 * (tA1 + st[5] + 0.2 * du[5])
    xk = [(0, 0), (st[2], 0), (st[2] + 0.3 * du[2], 2.2), (st[2] + 0.65 * du[2], -1.8), (st[3] + 0.1 * du[3], 0.0),
          (tB + 1.8, -3.3), (tmid, 3.2), (tmidB, -3.4), (st[5] + 0.3 * du[5], -3.8), (tP - 0.7, -3.8),
          (tP + 0.9, 0.2), (st[6] + 0.2 * du[6], 0.6), (tF - 1.0, 0.0), (total + 1, 0.0)]
    xp = kser(xk, T, 0.45, 0.2)
    # ----- lawan
    g_keys = [
        [(0, 10), (tL, 10), (tL + 3, 34), (st[2], 36), (st[3], 34), (st[4], 30), (st[5], 27),
         (max(st[5] + 1.0, tP - 1.8), 6), (tP, 4), (tP + 0.8, -6), (tP + 2.0, -22), (total + 1, -80)],
        [(0, 6), (tL, 6), (tL + 3, 10), (st[2], 14), (st[3], 18), (st[4], 8), (st[5], 6), (st[5] + 0.5 * du[5], -20), (total + 1, -90)],
        [(0, 14), (tL, 14), (tL + 3.5, 50), (st[2], 60), (st[3], 75), (st[4], 70), (st[5], 60), (st[6], 45),
         (tF - 3.5, 28), (tF, -4), (tF + 1.0, -12), (total + 1, -60)]]
    x_keys = [
        [(0, -4), (st[4], -4), (st[4] + 0.3 * du[4], -3.5), (st[4] + 0.55 * du[4], 3.0), (st[5] + 0.1, -4), (total + 1, -4)],
        [(0, 4), (total + 1, 4)],
        [(0, 0), (tL + 3, 0), (st[2] + 0.4 * du[2], 2.0), (st[3], 0), (st[5], 0), (tF - 4, 3.5), (total + 1, 3.5)]]
    opp = []
    for i in range(3):
        g = kser(g_keys[i], T, 0.5, 0.3)
        x = kser(x_keys[i], T, 0.5, 0.2) + 0.25 * np.sin(2 * np.pi * T / (3.7 + i))
        vi = np.clip(v + np.gradient(g, dt), 0, None)
        ai = np.gradient(vi, dt)
        rpm_i, gear_i = gear_rpm(vi * 3.6, 1.0 + 0.03 * (i - 1))
        opp.append(dict(g=g, x=x, v=vi, rpm=np.where(vi > 1, rpm_i, 1000.0), brake=smooth(np.clip(-ai / 11, 0, 1), 0.08)))
    # ----- RPM pemain
    rpm_g, gear = gear_rpm(v * 3.6)
    extra = np.full_like(T, 900.0)
    for b in (st[0] + 0.25 * du[0], st[0] + 0.55 * du[0], st[0] + 0.82 * du[0]):
        extra += 4300 * np.exp(-(((T - b) / 0.32) ** 2))
    t_on = plan["t_lights"][0]
    extra += 4900 * sstep_arr(t_on, t_on + 0.6, T) * (T < tL + 0.2)
    rpm = smooth(np.where(v > 0.4, np.maximum(rpm_g, 2000.0), extra), 0.05)
    # ----- slipstream
    g0, x0 = opp[0]["g"], opp[0]["x"]
    inwake = np.clip(1 - g0 / 26.0, 0, 1) * (g0 > 0) * np.clip(1 - np.abs(xp - x0) / 2.6, 0, 1)
    drag = 100 - 34 * smooth(inwake, 0.15)
    sim = dict(T=T, v=v, s=s, a=a, x=xp, yaw=yaw, roll=roll, brake=brake, thr=thr, heat=heat, rpm=rpm,
               gear=gear.astype(np.float64) * (v > 0.3), lat=lat_real, cs=cs, drag=drag,
               camx=smooth(xp, 0.3) * 0.85, curves=curves, opp=opp)
    # kamera
    ck_h = [(0, 4.6), (st[0] + 0.96 * du[0], 3.0), (st[7], 3.0), (st[7] + 0.9 * du[7], 4.4), (total + 1, 4.4)]
    ck_b = [(0, 17.0), (st[0] + 0.96 * du[0], 8.0), (st[7], 8.0), (st[7] + 0.9 * du[7], 13.5), (total + 1, 13.5)]
    sim["cam_h"] = kser(ck_h, T, 0.5, 0.2)
    sim["cam_back"] = kser(ck_b, T, 0.5, 0.2) + 1.2 * np.clip(v / 85.0, 0, 1)
    sim["s_fin"] = s_at(tF)
    sim["s_end"] = float(s[-1])
    sim["kmh"] = v * 3.6
    # titik peta tikungan (untuk panel)
    sa, sb = curves[2][0] - 70, curves[3][1] + 70
    ss_ = np.arange(sa, sb, 3.0)
    hd = np.cumsum(curvature(ss_, curves)) * 3.0
    px = np.cumsum(np.sin(hd)) * 3.0
    py = -np.cumsum(np.cos(hd)) * 3.0
    sim["map"] = (ss_, px, py)
    # event whoosh
    ev = []
    cam_s = s - sim["cam_back"]
    for name, so in (("start", 0.0), ("fin", sim["s_fin"])):
        j = int(np.searchsorted(cam_s, so))
        if 0 < j < len(T):
            ev.append(dict(t=T[j], kind="gantry", pan=0.0, amp=0.8))
    for i, o in enumerate(opp):
        dist = np.sqrt((o["g"] + sim["cam_back"]) ** 2 + (o["x"] - xp) ** 2 + 4.0)
        j = int(np.argmin(dist))
        if dist[j] < 9 and 0 < j < len(T) - 1 and T[j] > tL + 1:
            ev.append(dict(t=T[j], kind="car", pan=float(np.clip((o["x"][j] - xp[j]) / 6, -1, 1)), amp=0.9 * min(1, 8 / dist[j])))
    sim["events"] = ev
    return sim


def sstep_arr(a, b, x):
    t = np.clip((x - a) / (b - a + 1e-9), 0, 1)
    return t * t * (3 - 2 * t)


# ================================================================== DUNIA 3D-SEMU
G1, G2, GLIGHT = np.array((92, 178, 78), np.float32), np.array((78, 162, 70), np.float32), np.array((132, 206, 92), np.float32)
RUNOFF, ASPH = np.array((150, 156, 168), np.float32), np.array((78, 82, 94), np.float32)
CRED, CWHITE = np.array((232, 52, 56), np.float32), np.array((246, 246, 248), np.float32)
FOGC = np.array((250, 212, 172), np.float32)
FOG_T = (250, 212, 172)
PPM = {0: 140.0, 1: 140.0, 2: 100.0, 3: 70.0}   # px per meter sprite objek


def build_objects(sim, seed=7):
    rng = np.random.default_rng(seed)
    S_END = sim["s_end"] + 800
    rows = []   # (s, lateral, type, variant, size, zmax)
    for k in range(-10, int(S_END / 20) + 2):
        rows.append((5 + 20 * k, 12.5 + rng.uniform(0, 6), 0, int(rng.integers(0, 3)), rng.uniform(.85, 1.35), 520))
        rows.append((12.5 + 20 * k, -(12.5 + rng.uniform(0, 6)), 0, int(rng.integers(0, 3)), rng.uniform(.85, 1.35), 520))
    for k in range(-5, int(S_END / 15) + 2):
        sd = 1 if rng.random() < .5 else -1
        rows.append((15 * k + rng.uniform(0, 8), sd * (26 + rng.uniform(0, 22)), 0, int(rng.integers(0, 3)), rng.uniform(1.2, 1.9), 560))
    for k in range(-5, int(S_END / 9) + 2):
        sd = 1 if k % 2 else -1
        rows.append((9 * k, sd * (10.2 + rng.uniform(0, 1.5)), 1, int(rng.integers(0, 2)), rng.uniform(.8, 1.2), 140))
    for k in range(0, int(S_END / 85) + 2):
        sd = 1 if k % 2 else -1
        rows.append((85 * k + 40, sd * 11.8, 2, k % 6, 1.0, 340))
    for zone in (0.0, sim["s_fin"]):
        for j, s0 in enumerate(range(-110, 80, 24)):
            rows.append((zone + s0, 24.0, 3, j % 2, 1.0, 340))
            rows.append((zone + s0, -24.0, 3, (j + 1) % 2, 1.0, 340))
    rows.sort(key=lambda r: r[0])
    a = np.array(rows, np.float64)
    return dict(s=a[:, 0], lat=a[:, 1], typ=a[:, 2].astype(int), var=a[:, 3].astype(int), size=a[:, 4], zmax=a[:, 5])


def build_assets(plan, sim):
    A = {}
    A["sky"] = build_sky()
    A["clouds"] = Image.fromarray(build_clouds(), "RGBA")
    A["far"] = Image.fromarray(build_range(300, [(2, 62), (5, 30), (11, 14), (23, 7)], 1, (160, 132, 196), (250, 196, 170), snow=28), "RGBA")
    A["near"] = Image.fromarray(build_range(220, [(3, 40), (7, 20), (15, 10), (31, 5)], 2, (98, 104, 152), (226, 164, 150), base_off=30), "RGBA")
    A["forest"] = Image.fromarray(build_forest(), "RGBA")
    rng = np.random.default_rng(1)
    n = rng.random((256, 256)).astype(np.float32)
    n3 = gblur(np.tile(n, (3, 3)), 0.9)
    A["noise"] = n3[256:512, 256:512].copy()
    A["glow"] = radial_alpha(256, 2.2)
    A["vig"] = build_vignette()
    A["trees"] = [make_tree(k, k + 1) for k in range(3)]
    A["bushes"] = [make_bush(i) for i in range(2)]
    ads = [("V8", (240, 70, 70), (150, 24, 44)), ("NITRO", (250, 190, 40), (220, 120, 20)),
           ("DRAG", (60, 130, 240), (24, 60, 160)), ("MUSCLE", (50, 190, 120), (20, 120, 80)),
           ("TORQUE", (170, 90, 230), (90, 40, 150)), ("BURN", (40, 200, 220), (20, 110, 150))]
    A["bills"] = [make_billboard(*a) for a in ads]
    A["stands"] = [make_stand(i) for i in range(2)]
    A["bn_start"], A["bn_fin"] = make_banner("START"), make_banner("FINISH", True)
    A["cars"] = [car_variants((214, 30, 44), (246, 246, 250), None, "MUSCLE"),
                 car_variants((250, 196, 28), (28, 28, 34), None, "V8 KING"),
                 car_variants((44, 112, 238), (240, 244, 252), None, "BURNOUT"),
                 car_variants((255, 118, 24), (250, 250, 250), None, "DRAG 69")]
    A["objs"] = build_objects(sim)
    return A


def stripe(s, period, duty, pxs, center=0.0):
    f = s / period - center
    d = np.abs(((f + 0.5) % 1.0) - 0.5)
    cov = np.clip((duty / 2 - d) * period / pxs + 0.5, 0, 1)
    w = np.clip(pxs / (0.6 * period), 0, 1)
    return cov * (1 - w) + duty * w


class RoadView:
    def __init__(self, cam_h, s_cam, cam_x, curves):
        self.cam_h, self.s_cam, self.cam_x = cam_h, s_cam, cam_x
        dy = np.arange(HH - HOR2, dtype=np.float64) + 0.5
        self.z = F2 * cam_h / dy
        zn = self.z[::-1]
        dz = np.diff(zn, prepend=0.0)
        cn = curvature(s_cam + zn, curves)
        slope = np.cumsum(cn * dz)
        off_n = np.cumsum(slope * dz)
        self.zn, self.off_n, self.off = zn, off_n, off_n[::-1]

    def offz(self, z):
        return float(np.interp(z, self.zn, self.off_n))

    def sx(self, x, z):
        return W / 2 + (x - self.cam_x + self.offz(z)) * FOCAL / z

    def sy(self, h, z):
        return HOR + (self.cam_h - h) * FOCAL / z


def render_ground(v, A, s_fin):
    f = np.float32
    z = v.z.astype(f)[:, None]
    pxm = z / F2
    pxs = (z * z) / (F2 * v.cam_h)
    X = (np.arange(HW, dtype=f) + 0.5 - HW / 2)[None, :]
    xw = X * pxm + (v.cam_x - v.off.astype(f))[:, None]
    ax = np.abs(xw)
    s = (v.s_cam + z).astype(f)

    def ce(d):
        return np.clip(d / pxm + 0.5, 0, 1)

    g = stripe(s, 16.0, 0.5, pxs)
    col = G1 + (G2 - G1) * g[..., None]
    col = col + (GLIGHT - col) * (0.55 * ce(ROAD_HALF + 14 - ax))[..., None]
    m = (ce(ax - ROAD_HALF) * ce(9.4 - ax))[..., None]
    col = col + (RUNOFF - col) * m
    m = (ce(ax - ROAD_HALF) * ce(6.9 - ax))[..., None]
    cc = CRED + (CWHITE - CRED) * stripe(s, 3.0, 0.5, pxs)[..., None]
    col = col + (cc - col) * m
    u = ((xw * 5).astype(np.int32)) % 256
    vv = ((s * 5).astype(np.int32)) % 256
    nz = A["noise"][vv, u]
    fade = np.clip(1 - z / 50.0, 0, 1)
    dl = np.abs(((xw + 2) % 4) - 2)
    rub = 1 - 0.10 * np.exp(-(dl / 0.8) ** 2)
    asph = ASPH * ((1 + (nz - 0.5) * 0.30 * fade) * rub)[..., None]
    road = ce(ROAD_HALF - ax)[..., None]
    col = col + (asph - col) * road
    white = np.array((240, 240, 244), f)
    m = np.maximum(ce(0.13 - np.abs(ax - 5.55)), ce(0.10 - np.abs(ax - 2.0)) * stripe(s, 9.0, 0.33, pxs))
    m = (m * ce(ROAD_HALF - ax))[..., None]
    col = col + (white - col) * m

    def band(s0, s1):
        return np.clip((s - s0) / pxs + 0.5, 0, 1) * np.clip((s1 - s) / pxs + 0.5, 0, 1)

    for s0, s1 in ((0.0, 1.2), (s_fin, s_fin + 1.8)):
        b = band(s0, s1)
        if float(b.max()) > 0.001:
            chk = ((np.floor(xw / 0.6) + np.floor((s - s0) / 0.6)) % 2)
            cc = (30 + chk * 220)[..., None] * np.ones(3, f)
            col = col + (cc - col) * (b * ce(ROAD_HALF - ax))[..., None]
    sh = stripe(s, 20.0, 0.30, pxs, 0.25) * ce(xw - 2.6) * ce(15 - xw)
    sh = sh + stripe(s, 20.0, 0.30, pxs, 0.625) * ce(-9.0 - xw) * ce(xw + 22)
    col = col * (1 - 0.20 * sh)[..., None]
    fog = (1 - np.exp(-z / 650.0))[..., None]
    col = col + (FOGC - col) * fog
    return np.clip(col, 0, 255).astype(np.uint8)


def query(sim, t):
    T = sim["T"]
    q = {k: float(np.interp(t, T, sim[k])) for k in
         ("v", "s", "x", "yaw", "roll", "brake", "thr", "heat", "rpm", "gear", "lat", "cs", "drag", "camx",
          "cam_h", "cam_back", "kmh", "a")}
    q["opp"] = [{k: float(np.interp(t, T, o[k])) for k in ("g", "x", "v", "brake", "rpm")} for o in sim["opp"]]
    return q


def draw_walls(img, view, cam_x):
    d = ImageDraw.Draw(img)
    s_cam, ch = view.s_cam, view.cam_h
    for side in (-1, 1):
        xw = side * 9.6
        k = 0.82 if side > 0 else 1.0
        segs = []
        step = 8.0
        s0 = math.ceil((s_cam + 5.0) / step) * step
        while s0 - s_cam < 170:
            segs.append((s0, s0 + step, False))
            s0 += step
        step = 40.0
        s0 = math.ceil((s_cam + 170) / step) * step
        while s0 - s_cam < 800:
            segs.append((s0, s0 + step, True))
            s0 += step
        for sa, sb, far in reversed(segs):
            za, zb = sa - s_cam, sb - s_cam
            if za < 4.0:
                continue
            xa, xb = view.sx(xw, za), view.sx(xw, zb)
            fa = FOCAL / za
            fb = FOCAL / zb
            ya0, yb0 = HOR + ch * fa, HOR + ch * fb
            ya1, yb1 = HOR + (ch - 1.0) * fa, HOR + (ch - 1.0) * fb
            ya05, yb05 = HOR + (ch - 0.55) * fa, HOR + (ch - 0.55) * fb
            fog = 1 - math.exp(-((za + zb) / 2) / 650.0)

            def fc(c):
                return tuple(int((c[i] * k) * (1 - fog) + FOG_T[i] * fog) for i in range(3))
            if far:
                d.polygon([(xa, ya0), (xb, yb0), (xb, yb1), (xa, ya1)], fill=fc((238, 190, 196)))
            else:
                d.polygon([(xa, ya0), (xb, yb0), (xb, yb05), (xa, ya05)], fill=fc((246, 246, 250)))
                d.polygon([(xa, ya05), (xb, yb05), (xb, yb1), (xa, ya1)], fill=fc((228, 52, 62)))
                d.line([(xa, ya1), (xb, yb1)], fill=fc((255, 255, 255)), width=2)


def draw_gantry(img, view, z, kind, A, t, plan):
    if z < 6.0:
        return
    d = ImageDraw.Draw(img)
    fz = FOCAL / z
    xl, xr = view.sx(-8.8, z), view.sx(8.8, z)
    y0 = view.sy(0, z)
    top = view.sy(7.0, z)
    for xx in (xl, xr):
        w = 0.32 * fz
        d.polygon([(xx - w, y0), (xx + w, y0), (xx + w, top), (xx - w, top)], fill=(150, 156, 170))
        d.polygon([(xx + w * 0.3, y0), (xx + w, y0), (xx + w, top), (xx + w * 0.3, top)], fill=(196, 202, 214))
    yb0, yb1 = view.sy(5.7, z), view.sy(7.0, z)
    d.polygon([(xl, yb0), (xr, yb0), (xr, yb1), (xl, yb1)], fill=(24, 32, 70))
    bn = A["bn_start"] if kind == "start" else A["bn_fin"]
    r = bn.get(fz / 100.0 * 0.96)
    if r:
        im, ax_, ay_ = r
        cx = (xl + xr) / 2
        img.paste(im, (int(cx - ax_), int(yb0 - 0.04 * fz - ay_ + 1.28 * fz * 0.0)), im)
    if kind == "start":
        hx0, hx1 = view.sx(-5.3, z), view.sx(5.3, z)
        hy0, hy1 = view.sy(5.7, z), view.sy(4.4, z)
        d.polygon([(hx0, hy0), (hx1, hy0), (hx1, hy1), (hx0, hy1)], fill=(16, 18, 26))
        n_on = sum(1 for tl in plan["t_lights"] if t >= tl) if t < plan["t_lo"] else 0
        for i in range(5):
            cx_, cy_ = view.sx(-4.0 + 2.0 * i, z), view.sy(5.05, z)
            r_ = 0.46 * fz
            on = i < n_on
            d.ellipse([cx_ - r_, cy_ - r_, cx_ + r_, cy_ + r_], fill=(255, 52, 44) if on else (62, 14, 16))
            if on:
                d.ellipse([cx_ - r_ * .55, cy_ - r_ * .6, cx_ + r_ * .1, cy_ - r_ * .05], fill=(255, 170, 150))
                add_glow(img, cx_, cy_, r_ * 3.2, (255, 60, 50), 0.85, A["glow"])


def blit(img, spr, x, gy, scale, z, rot=0.0, dx=0.0, dy=0.0):
    r = spr.get(scale)
    if r is None:
        return
    im, ax_, ay_ = r
    if abs(rot) > 0.25:
        im = im.rotate(rot, resample=Image.BILINEAR, center=(ax_, ay_))
    px, py = int(x - ax_ + dx), int(gy - ay_ + dy)
    if px > W or px + im.width < 0 or py > H or py + im.height < 0:
        return
    img.paste(im, (px, py), im)
    fog = 1 - math.exp(-z / 600.0)
    if fog > 0.07:
        m = im.getchannel("A").point([int(v * fog) for v in range(256)])
        img.paste(FOG_T, (px, py, px + im.width, py + im.height), m)


def speed_lines(img, t, kmh, vpx):
    k = sstep(150, 285, kmh) * 0.5
    if k < 0.03:
        return
    m = Image.new("L", (HW, HH - HOR2), 0)
    d = ImageDraw.Draw(m)
    rng = np.random.default_rng(5)
    angs = rng.uniform(0.06, 0.94, 38) * math.pi
    ph0 = rng.random(38)
    cx, cy = vpx / 2, 0.0
    for i in range(38):
        ph = (t * (1.5 + (i % 5) * 0.3) + ph0[i]) % 1.0
        r0 = 70 + ph * ph * 560
        r1 = r0 + 40 + ph * 200
        a = angs[i]
        al = int(255 * math.sin(math.pi * ph))
        d.line([(cx + math.cos(a) * r0 * 0.9, cy + math.sin(a) * r0 * 1.15),
                (cx + math.cos(a) * r1 * 0.9, cy + math.sin(a) * r1 * 1.15)], fill=al, width=1 + int(ph * 3))
    m = m.resize((W, H - HOR), Image.BILINEAR).point([int(v * k) for v in range(256)])
    img.paste((255, 255, 255), (0, HOR, W, H), m)


def smoke_and_sparks(img, t, q, px, gy, sc):
    tl_ = C_PLAN[0]["t_lo"] if C_PLAN[0] else 1e9
    launch = sstep(tl_ - 2.4, tl_ - 1.5, t) * (1.0 - sstep(tl_ + 1.4, tl_ + 3.0, t))
    inten = max(clamp((q["lat"] - 0.30) / 0.45, 0, 1), launch)
    if inten > 0.03:
        box = (int(px - 520 * sc * 1.4), int(gy - 220 * sc), int(px + 520 * sc * 1.4), int(gy + 160 * sc))
        bw, bh = box[2] - box[0], box[3] - box[1]
        m = Image.new("L", (bw, bh), 0)
        d = ImageDraw.Draw(m)
        for wheel in (-274, 274):
            for i in range(9):
                a = (t * 1.6 + i / 9.0) % 1.0
                cx = bw / 2 + wheel * sc + (i - 4) * 9 * sc * a + (14 * math.sin(i * 3.1)) * sc
                cy = bh * 0.60 - a * 120 * sc + 40 * sc
                r = (22 + 120 * a) * sc
                al = int(255 * 0.75 * (1 - a) ** 1.2 * min(1, a * 6) * inten)
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=al)
        m = m.filter(ImageFilter.GaussianBlur(max(2.0, 9 * sc * 1.4)))
        img.paste((238, 238, 244), box[:2], m)
    sp = clamp(q["brake"] * 1.6 - 0.4, 0, 1) * clamp((q["kmh"] - 50) / 60, 0, 1)
    if sp > 0.05:
        d = ImageDraw.Draw(img)
        rng = np.random.default_rng(9)
        for i in range(26):
            life = 0.45
            a = ((t * 2.0 + i * 0.173) % life) / life
            vx, vy = rng.normal(0, 380), rng.uniform(80, 520)
            x0, y0 = px + rng.uniform(-170, 170) * sc * 1.6, gy - 30 * sc
            x1, y1 = x0 + vx * a * sc * 1.6, y0 + vy * a * sc * 1.6 + 700 * a * a * sc
            x2, y2 = x0 + vx * (a - .06) * sc * 1.6, y0 + vy * (a - .06) * sc * 1.6 + 700 * (a - .06) ** 2 * sc
            if a > 0.06:
                c = (255, int(210 - 120 * a), int(90 - 60 * a))
                d.line([(x2, y2), (x1, y1)], fill=c, width=max(1, int(3.5 * sc * 1.6 * (1 - a))))
        add_glow(img, px, gy - 20 * sc, 140 * sc * 1.6, (255, 150, 40), 0.35 * sp, C_GLOW[0])


C_GLOW = [None]
C_PLAN = [None]


def render_world(C, t):
    A, sim, plan = C["A"], C["sim"], C["plan"]
    C_GLOW[0] = A["glow"]
    C_PLAN[0] = plan
    q = query(sim, t)
    cam_h, back = q["cam_h"], q["cam_back"]
    s_cam = q["s"] - back
    view = RoadView(cam_h, s_cam, q["camx"], sim["curves"])
    img = Image.new("RGB", (W, H), FOG_T)
    img.paste(A["sky"], (0, 0))
    par = q["yaw"] * FOCAL
    ox = int((par * 0.05 + t * 8) % PANW)
    img.paste(A["clouds"].crop((ox, 0, ox + W, 380)), (0, 90), A["clouds"].crop((ox, 0, ox + W, 380)))
    for key, hgt, fac, dy in (("far", 300, 0.22, -4), ("near", 220, 0.5, -2)):
        o = int((par * fac) % PANW)
        c = A[key].crop((o, 0, o + W, hgt))
        img.paste(c, (0, HOR - hgt + dy), c)
    gr = render_ground(view, A, sim["s_fin"])
    k = int(clamp(q["kmh"] / 45.0, 1, 6)) * 2 + 1
    if k > 1:
        gr = vbox(gr, k)
    img.paste(Image.fromarray(gr).resize((W, H - HOR), Image.BILINEAR), (0, HOR))
    o = int((par * 0.9) % PANW)
    fo = A["forest"].crop((o, 0, o + W, 130))
    img.paste(fo, (0, HOR - 116), fo)
    draw_walls(img, view, q["camx"])
    speed_lines(img, t, q["kmh"], W + view.offz(400.0) * 0)
    O = A["objs"]
    i0, i1 = np.searchsorted(O["s"], s_cam + 5.5), np.searchsorted(O["s"], s_cam + 560)
    zs = O["s"][i0:i1] - s_cam
    ok = np.nonzero(zs <= O["zmax"][i0:i1])[0] + i0
    items = [(O["s"][i] - s_cam, 0, int(i)) for i in ok]
    for k_, o_ in enumerate(q["opp"]):
        z = back + o_["g"]
        if z > 3.6:
            items.append((z, 1, k_))
    items.append((back, 2, 0))
    for kind, so in (("start", 0.0), ("fin", sim["s_fin"])):
        z = so - s_cam
        if z > 6.0:
            items.append((z, 3, kind))
    items.sort(key=lambda e: -e[0])
    shake = clamp(q["kmh"] / 300.0, 0, 1)
    bounce = 2.2 * shake * math.sin(t * 31.0) + 1.5 * shake * math.sin(t * 17.3)
    pinfo = None
    for z, typ, ref in items:
        fz = FOCAL / z
        gy = HOR + cam_h * fz
        if typ == 0:
            i = ref
            ty = int(O["typ"][i])
            var = int(O["var"][i])
            spr = (A["trees"][var % 3], A["bushes"][var % 2], A["bills"][var % 6], A["stands"][var % 2])[ty]
            sc = fz / PPM[ty] * float(O["size"][i])
            x = W / 2 + (O["lat"][i] - q["camx"] + view.offz(z)) * fz
            if x + spr.w * sc * 0.5 < 0 or x - spr.w * sc * 0.5 > W:
                continue
            blit(img, spr, x, gy, sc, z)
        elif typ == 1:
            o_ = q["opp"][ref]
            lv = 0 if o_["brake"] < .05 else 1 if o_["brake"] < .25 else 2 if o_["brake"] < .55 else 3
            x = W / 2 + (o_["x"] - q["camx"] + view.offz(z)) * fz
            blit(img, A["cars"][1 + ref][lv], x, gy, fz / CAR_PX_PER_M, z, dy=bounce * 0.5)
        elif typ == 2:
            lv = 0 if q["brake"] < .05 else 1 if q["brake"] < .25 else 2 if q["brake"] < .55 else 3
            x = W / 2 + (q["x"] - q["camx"] + view.offz(z)) * fz
            vib = 1.6 * math.sin(t * 52) * clamp((q["rpm"] - 3000) / 2500, 0, 1) * (q["v"] < 1)
            sc = fz / CAR_PX_PER_M
            blit(img, A["cars"][0][lv], x + vib, gy, sc, z, rot=q["roll"] * 0.7, dy=bounce + q["brake"] * 6 * sc * 3)
            pinfo = (x, gy, sc)
        else:
            draw_gantry(img, view, z, ref, A, t, plan)
    if pinfo:
        smoke_and_sparks(img, t, q, *pinfo)
    return img, q, view


def _grade(arr, q, t):
    """Bloom, radial speed blur, chromatic aberration, split-tone, kurva S, saturasi, grain."""
    f = arr.astype(np.float32)
    kmh = q["kmh"]
    if "rad" not in _UI:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        r = np.hypot((xx - W / 2) / (W * 0.62), (yy - H * 0.5) / (H * 0.52))
        _UI["rad"] = np.clip((r - 0.30) / 0.85, 0, 1)[..., None]
    rad = _UI["rad"]
    sm = np.asarray(Image.fromarray(arr).resize((W // 4, H // 4), Image.BOX), np.float32)
    b = np.clip(np.clip(sm - 175, 0, None) * 1.4, 0, 255).astype(np.uint8)
    b = Image.fromarray(b).filter(ImageFilter.GaussianBlur(10)).resize((W, H), Image.BILINEAR)
    f += np.asarray(b, np.float32) * 0.62
    kz = 0.55 * sstep(150, 300, kmh)
    if kz > 0.02:
        zc = (1 / 1.04, 0, W / 2 - (W / 2) / 1.04, 0, 1 / 1.04, HOR - HOR / 1.04)
        z = np.asarray(Image.fromarray(arr).transform((W, H), Image.AFFINE, zc, Image.BILINEAR), np.float32)
        f += (z - f) * rad * kz
    s = int(round(0.8 + 2.6 * clamp(kmh / 300.0, 0, 1)))
    ca = f.copy()
    ca[..., 0] = np.roll(f[..., 0], s, axis=1)
    ca[..., 2] = np.roll(f[..., 2], -s, axis=1)
    f += (ca - f) * rad
    x = np.clip(f, 0, 255) / 255.0
    lum = (x[..., 0] * 0.299 + x[..., 1] * 0.587 + x[..., 2] * 0.114)[..., None]
    sh, hi = (1 - lum) ** 2, lum ** 2
    x = x + sh * np.array((-0.035, 0.008, 0.06), np.float32) + hi * np.array((0.07, 0.03, -0.05), np.float32)
    x = np.clip(x, 0, 1)
    x = x * 0.68 + 0.32 * (x * x * (3 - 2 * x))
    lum = (x[..., 0] * 0.299 + x[..., 1] * 0.587 + x[..., 2] * 0.114)[..., None]
    x = lum + (x - lum) * 1.15
    gr = np.random.default_rng(int(t * FPS) + 17).standard_normal((H // 2, W // 2)).astype(np.float32)
    gr = np.repeat(np.repeat(gr, 2, axis=0), 2, axis=1)[..., None] * 0.012
    x = x + gr * (1 - lum * 0.6)
    return (np.clip(x, 0, 1) * 255).astype(np.uint8)


def post_fx(img, q, t):
    arr = np.asarray(img)
    shake = clamp(q["kmh"] / 300.0, 0, 1)
    shx = shake * (2.2 * math.sin(t * 23.0) + 1.2 * math.sin(t * 41.0))
    shy = shake * (2.6 * math.sin(t * 29.0 + 1) + 1.4 * math.sin(t * 47.0))
    arr = warp_reflect(arr, q["roll"], 1.0 + abs(q["roll"]) * 0.006 + 0.012, W / 2, H * 0.58, shx, shy)
    return _grade(arr, q, t)


# ================================================================== UI: judul, panel info, HUD, subtitle
PANEL = (60, 300, 1020, 650)
PW_, PH_ = PANEL[2] - PANEL[0], PANEL[3] - PANEL[1]
_UI = {}


def panel_mask():
    if "pm" not in _UI:
        m = Image.new("L", (PW_ * 3, PH_ * 3), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, PW_ * 3 - 1, PH_ * 3 - 1], radius=84, fill=255)
        _UI["pm"] = np.asarray(m.resize((PW_, PH_), Image.LANCZOS), np.float32)[..., None] / 255.0
    return _UI["pm"]


def text_layer(txt, size, fill, stroke=0, sfill=(0, 0, 0, 255), shadow=True):
    f = font(size, True)
    bb = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), txt, font=f, stroke_width=stroke)
    pad = 26
    w, h = bb[2] - bb[0] + 2 * pad, bb[3] - bb[1] + 2 * pad
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if shadow:
        sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((pad - bb[0], pad - bb[1] + 8), txt, font=f, fill=(0, 0, 0, 150), stroke_width=stroke,
                                stroke_fill=(0, 0, 0, 150))
        lay.alpha_composite(sh.filter(ImageFilter.GaussianBlur(7)))
    ImageDraw.Draw(lay).text((pad - bb[0], pad - bb[1]), txt, font=f, fill=fill, stroke_width=stroke, stroke_fill=sfill)
    return lay


def pop_text(ui, txt, cx, cy, size, fill, stroke=0, sfill=(0, 0, 0, 255), k=1.0, alpha=1.0):
    if k <= 0 or alpha <= 0.01:
        return
    lay = text_layer(txt, size, fill, stroke, sfill)
    sc = (0.55 + 0.45 * ease_out_back(k)) * min(1.0, (W - 40) / lay.width)
    if abs(sc - 1) > 0.01:
        lay = lay.resize((max(1, int(lay.width * sc)), max(1, int(lay.height * sc))), Image.BILINEAR)
    lay = fade_layer(lay, min(1.0, k * 3) * alpha)
    composite(ui, lay, cx - lay.width / 2, cy - lay.height / 2)


def header(g, tag, accent, right=""):
    w = text_w(tag, 24, True) + 38
    g.rrect((24, 20, 24 + w, 62), 21, fill=accent)
    g.text((24 + w / 2, 42), tag, 24, anchor="mm")
    if right:
        g.text((PW_ - 28, 42), right, 20, (170, 190, 225, 255), "rm", heavy=False)


def arrow_down(g, x, y, ln, col):
    g.poly([(x - 7, y), (x + 7, y), (x + 7, y + ln - 18), (x + 18, y + ln - 18), (x, y + ln), (x - 18, y + ln - 18),
            (x - 7, y + ln - 18)], fill=col)


def dashes(g, pts, t, speed, col, width=3.5, on=8, period=15):
    """garis putus-putus yang mengalir sepanjang pts (urutan: dari kanan ke kiri)."""
    run = []
    for i in range(len(pts)):
        if ((i - t * speed) % period) < on:
            run.append(pts[i])
        else:
            if len(run) > 1:
                g.line(run, col, width)
            run = []
    if len(run) > 1:
        g.line(run, col, width)


def panel_down(q, t, A):
    g = G(PW_, PH_)
    header(g, "DOWNFORCE", (255, 92, 72), "Gaya tekan aerodinamika")
    ox, oy, s = 40, 192, 1.2

    def P(x, y):
        return (ox + x * s, oy + y * s)
    # garis aliran udara
    for j, yb in enumerate((0, -16, -34, -54)):
        pts = []
        for i in range(86):
            x = 450 - 6 * i
            y = yb - (16 - j * 2.2) * math.exp(-((x - 215) / 120.0) ** 2) - 10 * math.exp(-((x - 10) / 42.0) ** 2) * (1 if x < 60 else 0)
            pts.append(P(x, y))
        dashes(g, pts, t, 22.0 + j * 2, (200, 238, 255, 235 - j * 22), 4.0)
    pts = [P(450 - 6 * i, 104) for i in range(86)]
    dashes(g, pts, t, 34.0, (255, 214, 120, 235), 3.5, 5, 10)
    # mobil (samping)
    body = [(8, 92), (10, 66), (48, 56), (110, 50), (150, 32), (205, 14), (250, 16), (292, 40), (338, 56), (382, 68), (394, 84), (392, 96), (8, 96)]
    g.poly([P(*p) for p in body], fill=(226, 40, 52, 255))
    g.poly([P(x, y) for x, y in [(60, 56), (150, 32), (205, 14), (240, 15), (200, 34), (110, 54)]], fill=(255, 120, 112, 255))
    g.poly([P(x, y) for x, y in [(10, 80), (390, 80), (392, 96), (8, 96)]], fill=(150, 20, 34, 255))
    g.poly([P(x, y) for x, y in [(168, 36), (206, 21), (246, 22), (276, 42), (176, 44)]], fill=(40, 62, 110, 255))
    g.poly([P(x, y) for x, y in [(-8, 28), (50, 24), (52, 32), (-6, 38)]], fill=(30, 32, 40, 255))
    g.poly([P(x, y) for x, y in [(14, 38), (22, 38), (26, 58), (16, 58)]], fill=(30, 32, 40, 255))
    for cx in (82, 318):
        c = P(cx, 92)
        g.circle(c, 30 * s, fill=(22, 22, 26, 255))
        g.circle(c, 19 * s, fill=(190, 196, 210, 255))
        for a in range(5):
            ang = t * 7 + a * 2 * math.pi / 5
            g.line([c, (c[0] + math.cos(ang) * 18 * s, c[1] + math.sin(ang) * 18 * s)], (90, 96, 110, 255), 3)
        g.circle(c, 5 * s, fill=(60, 64, 76, 255))
    pul = 10 * math.sin(t * 6.5)
    for lx, ly in ((24, -32), (214, -40)):
        x, y = P(lx, ly)
        arrow_down(g, x, y, 56 + pul, (96, 236, 144, 255))
    g.text((36, 332), "TEKANAN KE BAWAH", 17, (110, 240, 160, 255), "lm")
    g.text((610, 332), "ANGIN DIBELOKKAN KE ATAS", 17, (200, 238, 255, 255), "rm")
    df = 0.5 * 1.225 * 3.3 * q["v"] ** 2 / 9.81
    g.text((650, 98), "GAYA TEKAN", 22, (170, 190, 225, 255), "lm")
    g.text((650, 150), f"{int(df):,}".replace(",", ".") + " kg", 66, (255, 255, 255, 255), "lm")
    g.rrect((650, 214, 930, 242), 13, fill=(46, 58, 96, 255))
    fr = clamp(df / 2000.0, 0, 1)
    col = (96, 236, 144, 255) if df > 1000 else (255, 190, 60, 255)
    if fr > 0.02:
        g.rrect((650, 214, 650 + 280 * fr, 242), 13, fill=col)
    g.line([(790, 206), (790, 250)], (255, 255, 255, 255), 3)
    g.text((790, 262), "BOBOT MOBIL 1.000 kg", 18, (230, 238, 255, 255), "mt", heavy=False)
    if df > 1000 and int(t * 3) % 2 == 0:
        g.text((790, 304), "GAYA TEKAN > BOBOT MOBIL!", 20, (255, 224, 90, 255), "mm")
    return g.done()


def panel_v8(q, t, A):
    g = G(PW_, PH_)
    header(g, "MESIN V8", (255, 120, 40), "Delapan silinder, tenaga besar")
    rpm = q["rpm"]
    order = [1, 8, 4, 3, 6, 5, 7, 2]
    ph = t * (4.0 + 9.0 * clamp(rpm / 7000.0, 0, 1))
    f, fr = int(ph) % 8, ph - int(ph)
    cx0, cx1, y0, dy = 150, 350, 124, 52
    g.rrect((cx0 - 52, y0 - 40, cx1 + 52, y0 + dy * 3 + 40), 26, fill=(30, 38, 70, 255), outline=(110, 124, 170, 255), width=3)
    g.grad_rect((cx0 + 70, y0 - 30, cx1 - 70, y0 + dy * 3 + 30), [(0, (120, 128, 146)), (0.5, (214, 220, 234)), (1, (110, 118, 136))], True, 12)
    for bank, x in enumerate((cx0, cx1)):
        for i in range(4):
            n = 1 + bank + 2 * i
            y = y0 + dy * i
            d = (f - order.index(n)) % 8 + fr
            glow = math.exp(-d * 0.8)
            g.line([(x + (28 if bank == 0 else -28), y), (250, y)], (90, 98, 128, 255), 6)
            if glow > 0.05:
                g.circle((x, y), 28 + 16 * glow, fill=(255, 150, 40, int(110 * glow)))
            g.circle((x, y), 28, fill=mixc((34, 40, 70), (255, 176, 52), glow ** 0.7) + (255,), outline=(150, 160, 205, 255), width=3)
            g.circle((x, y), 14, fill=mixc((18, 22, 44), (255, 240, 170), glow) + (255,))
            g.text((x, y), str(n), 18, (255, 255, 255, 235), "mm")
    g.text((250, 338), "URUTAN API 1-8-4-3-6-5-7-2", 16, (200, 238, 255, 255), "mm", heavy=False)
    tq = max(140.0, 1100.0 * (1 - ((rpm - 4300.0) / 4200.0) ** 2))
    hp = tq * rpm / 7121.0
    g.text((520, 98), "TENAGA", 22, (170, 190, 225, 255), "lm")
    g.text((520, 150), f"{int(hp)} HP", 66, (255, 255, 255, 255), "lm")
    g.rrect((520, 200, 930, 228), 14, fill=(46, 58, 96, 255))
    fr_ = clamp(hp / 800.0, 0, 1)
    if fr_ > 0.02:
        g.rrect((520, 200, 520 + 410 * fr_, 228), 14, fill=mixc((96, 236, 144), (255, 120, 60), fr_) + (255,))
    g.text((520, 262), "TORSI", 22, (170, 190, 225, 255), "lm")
    g.text((520, 306), f"{int(tq)} Nm", 48, (255, 214, 80, 255), "lm")
    g.text((930, 262), f"{int(rpm // 100 * 100)} RPM", 22, (200, 215, 240, 255), "rm", heavy=False)
    return g.done()


def panel_brake(q, t, A):
    g = G(PW_, PH_)
    header(g, "REM CAKRAM", (255, 150, 30), "Cakram rem besar")
    cx, cy, R = 215, 205, 118
    heat = q["heat"]
    d = int(R * 3.8)
    glow = Image.new("RGBA", (d, d), (255, 110, 20, 0))
    glow.putalpha(A["glow"].resize((d, d), Image.BILINEAR).point([int(v * heat * 0.95) for v in range(256)]))
    g.paste_img(glow, (cx - d / 2, cy - d / 2))
    steel, hot = (160, 166, 180), (255, 150, 56)
    dc = mixc(steel, hot, heat ** 0.8)
    g.circle((cx, cy), R, fill=dc + (255,), outline=shade(dc, .6) + (255,), width=4)
    for r_ in (R - 12, R - 36, 56):
        g.circle((cx, cy), r_, outline=shade(dc, .78) + (255,), width=2)
    ang0 = t * 2.2 * (0.4 + q["v"] / 85.0)
    for rr, n in ((98, 30), (78, 24)):
        for i in range(n):
            a = ang0 + i * 2 * math.pi / n + (0.1 if rr < 90 else 0)
            hc = mixc((26, 26, 32), (255, 200, 90), heat * 0.9)
            g.circle((cx + math.cos(a) * rr, cy + math.sin(a) * rr), 4.4, fill=hc + (255,))
    g.circle((cx, cy), 46, fill=(58, 60, 72, 255), outline=(30, 32, 40, 255), width=3)
    for i in range(5):
        a = i * 2 * math.pi / 5 + ang0
        g.circle((cx + math.cos(a) * 29, cy + math.sin(a) * 29), 5, fill=(150, 156, 170, 255))
    g.circle((cx, cy), 13, fill=(120, 124, 138, 255))
    a0, a1 = math.radians(-70), math.radians(-12)
    pts = [(cx + math.cos(a0 + (a1 - a0) * i / 14) * 140, cy + math.sin(a0 + (a1 - a0) * i / 14) * 140) for i in range(15)]
    pts += [(cx + math.cos(a1 - (a1 - a0) * i / 14) * 100, cy + math.sin(a1 - (a1 - a0) * i / 14) * 100) for i in range(15)]
    g.poly(pts, fill=(226, 40, 56, 255))
    g.line(pts[:15], (255, 150, 150, 255), 3)
    temp = int(250 + 800 * heat)
    tc = mixc((255, 255, 255), (255, 90, 50), clamp((heat - 0.3) / 0.7, 0, 1))
    g.text((470, 98), "SUHU CAKRAM", 22, (170, 190, 225, 255), "lm")
    g.text((470, 150), f"{temp}\u00b0C", 76, tc + (255,), "lm")
    g.grad_rect((470, 206, 930, 234), [(0, (80, 160, 255)), (0.45, (255, 222, 70)), (0.75, (255, 132, 30)), (1, (255, 50, 40))], True, 14)
    if heat < 0.995:
        g.rrect((470 + 460 * heat, 204, 930, 236), 14, fill=(20, 30, 62, 215))
    g.line([(470 + 460 * heat, 200), (470 + 460 * heat, 240)], (255, 255, 255, 255), 4)
    for i, tx in enumerate(("250\u00b0", "650\u00b0", "1050\u00b0")):
        g.text((470 + 230 * i, 250), tx, 16, (190, 205, 235, 255), ("lt", "mt", "rt")[i], heavy=False)
    gl = clamp(-q["a"] / 9.81 * DISPLAY_LONG, 0, 9.9)
    g.text((470, 288), "PERLAMBATAN", 20, (170, 190, 225, 255), "lm")
    g.text((700, 292), f"{gl:.1f} G", 50, (255, 255, 255, 255), "lm")
    return g.done()


def _map_pts(sim):
    if "map" not in _UI:
        ss_, px, py = sim["map"]
        x0, x1, y0, y1 = px.min(), px.max(), py.min(), py.max()
        sc = min(400 / max(1, x1 - x0), 220 / max(1, y1 - y0))
        pts = [(48 + (x - x0) * sc + (400 - (x1 - x0) * sc) / 2, 304 - (y1 - y) * sc * 0 - (y1 - y) * sc * 1.0 + (y1 - y0) * sc * 0 - 0) for x, y in zip(px, py)]
        # tinggi: petakan agar muat y 86..316
        ys = [p[1] for p in pts]
        mn, mx = min(ys), max(ys)
        pts = [(p[0], 88 + (p[1] - mn) * (222 / max(1, mx - mn)) * min(1, 1.0)) for p in pts]
        _UI["map"] = (ss_, pts)
    return _UI["map"]


def panel_corner(q, t, A, sim):
    g = G(PW_, PH_)
    header(g, "GRIP BAN", (60, 170, 255), "Gaya samping di tikungan")
    ss_, pts = _map_pts(sim)
    step = 2
    sp = pts[::step]
    g.line(sp, (255, 255, 255, 235), 22)
    g.line(sp, (60, 70, 100, 255), 16)
    idx = int(clamp(np.interp(q["s"], ss_, np.arange(len(ss_))), 0, len(ss_) - 1))
    g.line(pts[:idx + 1:step] + [pts[idx]], (255, 200, 60, 255), 6)
    mx_, my_ = pts[idx]
    g.circle((mx_, my_), 15, fill=(255, 255, 255, 255))
    g.circle((mx_, my_), 10, fill=(226, 40, 52, 255))
    cx, cy, R = 640, 205, 100
    g.circle((cx, cy), R, fill=(14, 22, 48, 200), outline=(170, 190, 230, 230), width=3)
    g.circle((cx, cy), R * 0.5, outline=(120, 140, 190, 200), width=2)
    g.line([(cx - R, cy), (cx + R, cy)], (120, 140, 190, 200), 2)
    g.line([(cx, cy - R), (cx, cy + R)], (120, 140, 190, 200), 2)
    g.text((cx, cy - R - 12), "GAS", 15, (170, 190, 230, 255), "mm")
    g.text((cx, cy + R + 14), "REM", 15, (170, 190, 230, 255), "mm")
    T = sim["T"]
    for k in range(14, -1, -1):
        tt = t - k * 0.07
        a_ = float(np.interp(tt, T, sim["a"]))
        cs_ = float(np.interp(tt, T, sim["cs"]))
        v_ = float(np.interp(tt, T, sim["v"]))
        px_ = cx + clamp(cs_ * v_ * v_ / 9.81 * DISPLAY_LAT / 3.0, -1, 1) * R * 0.92
        py_ = cy - clamp(a_ / 9.81 * DISPLAY_LONG / 3.5, -1, 1) * R * 0.92
        if k == 0:
            g.circle((px_, py_), 11, fill=(255, 90, 80, 255), outline=(255, 255, 255, 255), width=3)
        else:
            g.circle((px_, py_), 7 - k * 0.3, fill=(255, 120, 100, int(200 - k * 12)))
    lat = abs(q["cs"]) * q["v"] ** 2 / 9.81 * DISPLAY_LAT
    g.text((780, 98), "G LATERAL", 20, (170, 190, 225, 255), "lm")
    g.text((780, 148), f"{lat:.1f} G", 54, (255, 255, 255, 255), "lm")
    g.text((780, 214), "KECEPATAN", 20, (170, 190, 225, 255), "lm")
    g.text((780, 262), f"{int(q['kmh'])}", 54, (255, 214, 80, 255), "lm")
    g.text((780, 302), "km/jam", 20, (200, 215, 240, 255), "lm", heavy=False)
    return g.done()


def topcar(g, cx, cy, col):
    L, Wd = 36, 16
    g.rrect((cx - L, cy - Wd, cx + L, cy + Wd), 11, fill=col + (255,), outline=shade(col, .55) + (255,), width=2)
    g.poly([(cx - 4, cy - Wd + 3), (cx + 14, cy - Wd + 6), (cx + 14, cy + Wd - 6), (cx - 4, cy + Wd - 3)], fill=(34, 48, 86, 255))
    g.rrect((cx - L - 3, cy - Wd - 2, cx - L + 5, cy + Wd + 2), 3, fill=(24, 26, 32, 255))
    g.line([(cx + 16, cy - 8), (cx + L - 6, cy - 8)], (255, 255, 255, 120), 2)
    g.line([(cx + 16, cy + 8), (cx + L - 6, cy + 8)], (255, 255, 255, 120), 2)


def panel_slip(q, t, A):
    g = G(PW_, PH_)
    header(g, "SLIPSTREAM", (70, 200, 140), "Berlindung dari angin")
    g.rrect((24, 84, 936, 252), 18, fill=(24, 34, 66, 255))
    off = (t * q["kmh"] * 0.5) % 60
    for k in range(-1, 18):
        x = 24 + k * 60 + (60 - off)
        g.line([(max(24, x), 168), (min(936, x + 30), 168)], (120, 140, 190, 140), 3)
    o = q["opp"][0]
    xp, xl = 250, 250 + o["g"] * 15.0 + 74
    yp = 168 + clamp(q["x"], -4.5, 4.5) * 13
    yl = 168 + clamp(o["x"], -4.5, 4.5) * 13
    lead_x = xl if o["g"] > -6 else None
    if lead_x is not None:
        wl = 300
        wx0 = lead_x - 40
        wk = clamp((lead_x - 40) / 940, 0.0, 1)
        if wx0 > 30:
            g.poly([(wx0, yl - 14), (wx0 - wl, yl - 40), (wx0 - wl, yl + 40), (wx0, yl + 14)], fill=(120, 205, 255, 70))
            for k in range(4):
                sx_ = wx0 - 30 - ((t * 120 + k * 70) % 260)
                g.circle((sx_, yl + 10 * math.sin(t * 5 + k)), 6 + k, outline=(180, 230, 255, 170), width=2)
        for j in range(4):
            sgn = 1 if j % 2 == 0 else -1
            yy = yl + sgn * (34 + (j // 2) * 18)
            pts = [(936 - 7 * i, yy + sgn * 7 * math.exp(-((936 - 7 * i - lead_x) / 70.0) ** 2) * 2) for i in range(int(max(2, (936 - (lead_x - 120)) / 7)))]
            pts = [p for p in pts if p[0] > 30]
            dashes(g, pts, t, 24.0, (200, 238, 255, 230), 3.5)
        if lead_x < 920:
            topcar(g, lead_x, yl, (250, 196, 28))
    topcar(g, xp, yp, (226, 36, 46))
    g.text((xp, 100), "KAMU", 16, (255, 255, 255, 255), "mm")
    drag = q["drag"]
    g.text((24, 276), "HAMBATAN ANGIN", 18, (170, 190, 225, 255), "lm")
    g.rrect((24, 296, 400, 322), 13, fill=(46, 58, 96, 255))
    g.rrect((24, 296, 24 + 376 * drag / 100.0, 322), 13, fill=mixc((96, 236, 144), (255, 190, 60), (drag - 66) / 34.0) + (255,))
    g.text((414, 309), f"{int(drag)}%", 30, (255, 255, 255, 255), "lm")
    g.text((560, 276), "TOP SPEED", 18, (170, 190, 225, 255), "lm")
    g.text((560, 308), f"+{int((100 - drag) * 0.42)} km/jam", 32, (110, 240, 160, 255), "lm")
    g.text((800, 276), "JARAK LAWAN", 18, (170, 190, 225, 255), "lm")
    g.text((800, 308), f"{max(0, o['g']):.0f} m", 32, (255, 255, 255, 255), "lm")
    return g.done()


def _hud_card():
    g = G(300, 188)
    g.grad_rect((0, 0, 299, 187), [(0, (22, 32, 70, 215)), (1, (8, 12, 32, 228))], False, 30)
    g.rrect((1, 1, 298, 186), 30, outline=(255, 255, 255, 70), width=2)
    return g


def draw_hud(ui, q, t, alpha):
    if alpha < 0.02:
        return
    kmh = q["kmh"]
    g = _hud_card()
    g.text((150, 74), f"{int(kmh)}", 96, (255, 255, 255, 255), "mm")
    g.text((150, 130), "KM/JAM", 22, (150, 200, 255, 255), "mm")
    fr = clamp(kmh / 330.0, 0, 1)
    g.grad_rect((28, 152, 272, 166), [(0, (80, 200, 255)), (0.6, (255, 214, 80)), (1, (255, 70, 60))], True, 7)
    if fr < 0.995:
        g.rrect((28 + 244 * fr, 150, 274, 168), 8, fill=(14, 22, 50, 255))
    composite(ui, fade_layer(g.done(), alpha), 24, 1170)
    g = _hud_card()
    gr = int(round(q["gear"]))
    g.text((84, 78), f"G{gr}" if gr > 0 else "N", 80, (255, 214, 80, 255), "mm")
    g.text((84, 134), "GIGI", 22, (150, 200, 255, 255), "mm")
    n = int(clamp(q["rpm"] / 7200.0, 0, 1) * 12)
    for i in range(12):
        col = (96, 236, 144) if i < 7 else (255, 200, 60) if i < 10 else (255, 70, 60)
        on = i < n and not (n >= 12 and int(t * 12) % 2 == 0)
        hh = 22 + i * 4.5
        g.rrect((150 + i * 12, 118 - hh, 150 + i * 12 + 8, 118), 3, fill=col + (255,) if on else (50, 60, 100, 255))
    g.text((216, 142), f"{int(q['rpm'] // 100 * 100)}", 28, (255, 255, 255, 255), "mm")
    g.text((216, 166), "RPM", 18, (150, 200, 255, 255), "mm")
    composite(ui, fade_layer(g.done(), alpha), 756, 1170)


def draw_subtitle(ui, plan, t):
    sl = plan["sublines"]
    if "t0s" not in _UI:
        _UI["t0s"] = [l["t0"] for l in sl]
    i = bisect.bisect_right(_UI["t0s"], t + 0.08) - 1
    if i < 0:
        return
    ln = sl[i]
    if t > ln["t1"] + 0.35:
        return
    words = [(w.strip(".,!?;:"), a, b) for w, a, b in ln["words"]]
    size = 62
    sp = 18
    ws = [text_w(w, size, True) for w, _, _ in words]
    tot = sum(ws) + sp * (len(ws) - 1)
    if tot > W - 150:
        size = max(34, int(size * (W - 150) / tot))
        sp = 14
        ws = [text_w(w, size, True) for w, _, _ in words]
        tot = sum(ws) + sp * (len(ws) - 1)
    gw = int(tot + 90)
    g = G(gw, 120)
    g.grad_rect((0, 6, gw - 1, 112), [(0, (24, 32, 74, 220)), (1, (8, 12, 30, 230))], False, 34)
    g.rrect((1, 7, gw - 2, 111), 34, outline=(255, 255, 255, 70), width=2)
    x = 45
    for (w, a, b), wd in zip(words, ws):
        act = a - 0.02 <= t <= b + 0.05
        g.text((x, 60), w, size, (255, 214, 64, 255) if act else (255, 255, 255, 255), "lm", stroke=3, stroke_fill=(10, 16, 36, 255))
        if act:
            g.rrect((x, 94, x + wd, 99), 2, fill=(255, 214, 64, 255))
        x += wd + sp
    k = ease_out(clamp((t - (ln["t0"] - 0.08)) / 0.15, 0, 1))
    lay = fade_layer(g.done(), k)
    composite(ui, lay, (W - gw) / 2, 1560 - 60 + (1 - k) * 14)


def draw_finish(ui, t, tF, plan):
    k = t - tF
    if k < -0.02:
        return
    pop_text(ui, "FINISH!", 540, 380, 170, (255, 214, 64, 255), 10, (120, 50, 0, 255), k=clamp(k / 0.5, 0, 1), alpha=1 - sstep(tF + 5.5, tF + 6.5, t))
    if k > 0.4:
        kk = clamp((k - 0.4) / 0.6, 0, 1)
        g = G(300, 290)
        g.poly([(70, 40), (230, 40), (214, 132), (184, 178), (116, 178), (86, 132)], fill=(255, 196, 40, 255))
        g.poly([(80, 44), (118, 44), (124, 170), (102, 150), (92, 130)], fill=(255, 238, 150, 255))
        g.poly([(186, 44), (226, 44), (212, 130), (182, 176)], fill=(212, 148, 20, 255))
        g.ellipse((26, 58, 92, 134), outline=(255, 196, 40, 255), width=14)
        g.ellipse((208, 58, 274, 134), outline=(212, 148, 20, 255), width=14)
        g.rrect((134, 178, 166, 218), 6, fill=(220, 156, 24, 255))
        g.rrect((92, 216, 208, 252), 10, fill=(150, 98, 20, 255))
        g.rrect((104, 222, 196, 246), 8, fill=(255, 196, 40, 255))
        g.text((150, 98), "1", 84, (150, 92, 10, 255), "mm")
        lay = g.done()
        sc = 0.5 + 0.5 * ease_out_back(kk)
        lay = lay.resize((int(300 * sc * 1.15), int(290 * sc * 1.15)), Image.BILINEAR)
        composite(ui, fade_layer(lay, kk * (1 - sstep(tF + 5.5, tF + 6.5, t))), 540 - lay.width / 2, 600 - lay.height / 2)
    if 0 <= k < 7.0:
        d = ImageDraw.Draw(ui)
        rng = np.random.default_rng(21)
        cols = [(255, 80, 90), (255, 214, 64), (80, 190, 255), (110, 235, 150), (255, 255, 255), (200, 120, 255)]
        for i in range(110):
            x0, dl, sp_, ph, wd = rng.uniform(0, W), rng.uniform(0, 1.2), rng.uniform(260, 620), rng.uniform(0, 6.28), rng.uniform(10, 20)
            a = k - dl
            if a < 0:
                continue
            y = -40 + a * sp_
            if y > H + 40:
                continue
            x = x0 + 60 * math.sin(a * 2.4 + ph)
            ang = a * 6 + ph
            c, s_ = math.cos(ang) * wd, math.sin(ang) * wd * 0.5
            d.polygon([(x - c, y - s_), (x + c, y + s_), (x + c + 3, y + s_ + 9), (x - c + 3, y - s_ + 9)], fill=cols[i % 6] + (255,))


def draw_badge(ui, txt, cx, cy, k, alpha):
    if k <= 0 or alpha <= 0.01:
        return
    w = int(text_w(txt, 30, True) + 80)
    g = G(w, 64)
    g.grad_rect((0, 0, w - 1, 63), [(0, (255, 96, 72, 255)), (1, (255, 170, 60, 255))], True, 32)
    g.text((w / 2, 33), txt, 30, (255, 255, 255, 255), "mm")
    lay = g.done()
    sc_ = ease_out_back(k)
    lay = lay.resize((max(1, int(w * sc_)), max(1, int(64 * sc_))), Image.BILINEAR)
    composite(ui, fade_layer(lay, min(1.0, k * 3) * alpha), cx - lay.width / 2, cy - lay.height / 2)


def draw_outro(ui, t, t0, total):
    k = (t - t0) / 0.6
    if k <= 0:
        return
    pop_text(ui, "IKUTI UNTUK", 540, 380, 104, (255, 255, 255, 255), 7, (20, 40, 100, 255), k=clamp(k, 0, 1))
    pop_text(ui, "FAKTA SERU LAINNYA!", 540, 500, 74, (255, 214, 64, 255), 6, (110, 50, 0, 255), k=clamp(k - 0.3, 0, 1))
    kk = clamp(k - 0.7, 0, 1)
    if kk > 0:
        pul = 1 + 0.05 * math.sin(t * 6)
        g = G(480, 140)
        g.rrect((8, 10, 472, 130), 60, fill=(236, 40, 70, 255), outline=(255, 255, 255, 255), width=5)
        g.text((240, 70), "+ IKUTI", 62, (255, 255, 255, 255), "mm")
        lay = g.done()
        lay = lay.resize((int(480 * pul * ease_out_back(kk)), int(140 * pul * ease_out_back(kk))), Image.BILINEAR)
        composite(ui, lay, 540 - lay.width / 2, 650 - lay.height / 2)


def render_frame(C, i):
    A, sim, plan = C["A"], C["sim"], C["plan"]
    t = i / FPS
    img, q, view = render_world(C, t)
    arr = post_fx(img, q, t)
    sc = plan["scenes"]
    st = [s["start"] for s in sc]
    k = max(0, bisect.bisect_right(st, t) - 1)
    pk = None
    if 2 <= k <= 5:
        t0 = st[k] + 0.15
        t1 = st[k + 1] - 0.1
        pa = win(t, t0, t1)
        if pa > 0.01:
            pk = (k, pa, (1 - ease_out(clamp((t - t0) / 0.5, 0, 1))) * 50)
    if pk:
        x0, y0, x1, y1 = PANEL
        dy = int(pk[2])
        crop = arr[y0 + dy:y1 + dy, x0:x1].astype(np.float32)
        bl = pil_blur(arr[y0 + dy:y1 + dy, x0:x1], 12).astype(np.float32)
        gl = bl * 0.38 + np.array((16, 26, 56), np.float32) * 0.62
        m = panel_mask() * pk[1]
        arr[y0 + dy:y1 + dy, x0:x1] = np.clip(crop * (1 - m) + gl * m, 0, 255).astype(np.uint8)
    base = Image.fromarray(arr).convert("RGBA")
    base.alpha_composite(A["vig"])
    ui = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if pk:
        content = (panel_v8(q, t, A) if pk[0] == 2 else panel_brake(q, t, A) if pk[0] == 3
                   else panel_corner(q, t, A, sim) if pk[0] == 4 else panel_slip(q, t, A))
        composite(ui, fade_layer(content, pk[1]), PANEL[0], PANEL[1] + int(pk[2]))
        bd = G(PW_, PH_)
        bd.rrect((2, 2, PW_ - 3, PH_ - 3), 28, outline=(255, 255, 255, 120), width=3)
        composite(ui, fade_layer(bd.done(), pk[1]), PANEL[0], PANEL[1] + int(pk[2]))
    # judul & efek per adegan
    tt = win(t, 0.25, st[1] + 0.3, 0.7, 0.4)
    if tt > 0:
        kk = clamp((t - 0.25) / 0.7, 0, 1)
        pop_text(ui, "MUSCLE CAR", 540, 215, 92, (255, 255, 255, 255), 8, (18, 44, 110, 255), kk, tt)
        pop_text(ui, "RAJA TENAGA V8!", 540, 335, 112, (255, 214, 64, 255), 9, (110, 50, 0, 255), clamp(kk - 0.25, 0, 1) * 1.33, tt)
        draw_badge(ui, "BALAPAN V8 BUAS", 540, 112, kk, tt)
    tL = plan["t_lo"]
    if tL - 0.05 < t < tL + 1.6:
        k2 = clamp((t - tL) / 0.35, 0, 1)
        pop_text(ui, "GO!", 540, 470, 230, (110, 245, 140, 255), 12, (10, 90, 40, 255), k2, 1 - sstep(tL + 1.0, tL + 1.6, t))
    if tL < t < tL + 0.3:
        base.alpha_composite(Image.new("RGBA", (W, H), (255, 255, 255, int(70 * (1 - (t - tL) / 0.3)))))
    draw_hud(ui, q, t, sstep(st[1] + 0.2, st[1] + 0.9, t))
    if k >= 6:
        draw_finish(ui, t, plan["t_fin"], plan)
    if k >= 7:
        draw_outro(ui, t, st[7] + 0.35, plan["total"])
    draw_subtitle(ui, plan, t)
    pw = int(W * clamp(t / plan["total"], 0, 1))
    dpb = ImageDraw.Draw(ui)
    dpb.rectangle([0, 0, W, 7], fill=(255, 255, 255, 38))
    if pw > 2:
        dpb.rectangle([0, 0, pw, 7], fill=(255, 190, 60, 245))
    base.alpha_composite(ui)
    fd = 1 - sstep(0, 0.5, t) + sstep(plan["total"] - 0.8, plan["total"], t)
    if fd > 0.01:
        base.alpha_composite(Image.new("RGBA", (W, H), (8, 14, 30, int(255 * min(1, fd)))))
    return base.convert("RGB").tobytes()


# ================================================================== AUDIO (sintesis dari data simulasi)
def band_noise(n, lo, hi, rng):
    x = rng.standard_normal(n).astype(np.float32)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    m = 1 / (1 + np.exp(np.clip(-(f - lo) / (0.15 * lo + 8), -50, 50))) / (1 + np.exp(np.clip((f - hi) / (0.15 * hi + 8), -50, 50)))
    y = np.fft.irfft(X * m, n).astype(np.float32)
    return y / (y.std() + 1e-9)


def engine(ffire, rng):
    """Suara V8 cross-plane: lope tidak rata, geraman bass, raungan knalpot, distorsi."""
    fr = ffire.astype(np.float64) / 4.0                      # putaran poros engkol per detik
    ph = np.cumsum(2 * np.pi * fr / SR) % (2 * np.pi)
    out = np.zeros(len(ffire), np.float32)
    for n in range(1, 41):
        fn = fr * n
        form = 0.9 * np.exp(-((fn - 260.0) / 420.0) ** 2) + 0.5 * np.exp(-((fn - 900.0) / 900.0) ** 2) + 0.12
        if n % 4 == 0:
            a_ = 1.0 / (n / 4) ** 0.55                        # letusan utama (4 per putaran)
        elif n % 2 == 0:
            a_ = 0.62 / (n / 2) ** 0.7                        # lope khas V8
        else:
            a_ = 0.30 / n ** 0.5
        wgt = (a_ * form / (1 + (fn / 3200.0) ** 2)).astype(np.float32)
        out += wgt * np.sin((n * ph + 0.9 * n * n) % (2 * np.pi)).astype(np.float32)
    roar = band_noise(len(ffire), 180, 2600, rng) * ((0.5 + 0.5 * np.cos(4 * ph)) ** 2).astype(np.float32)
    out += roar * 0.55
    y = np.tanh(out * 0.7)
    return (np.tanh(y * 1.5) * 0.9).astype(np.float32)


def pan_gains(p):
    a = (np.clip(p, -1, 1) + 1) * np.pi / 4
    return np.cos(a), np.sin(a)


def add_at(L, R, t0, sig, amp=1.0, pan=0.0):
    i0 = int(t0 * SR)
    if i0 < 0 or i0 >= len(L):
        return
    n = min(len(sig), len(L) - i0)
    gl, gr = pan_gains(np.float32(pan))
    L[i0:i0 + n] += sig[:n] * amp * gl
    R[i0:i0 + n] += sig[:n] * amp * gr


def burst(rng, dur=0.05, thump=True):
    n = int(dur * SR)
    x = np.arange(n) / SR
    s = rng.standard_normal(n).astype(np.float32) * np.exp(-x / (dur * 0.30)).astype(np.float32)
    s = np.convolve(s, np.array([.25, .5, .25], np.float32), mode="same")
    if thump:
        s += 1.2 * np.sin(2 * np.pi * 95 * x).astype(np.float32) * np.exp(-x / (dur * 0.35)).astype(np.float32)
    return s


def tone(freq, dur, decay=0.25, vib=0.0):
    x = np.arange(int(dur * SR)) / SR
    return (np.sin(2 * np.pi * freq * x + vib * np.sin(2 * np.pi * 6 * x)) * np.exp(-x / decay)).astype(np.float32)


def movavg(x, w):
    w = max(1, int(w))
    cs = np.cumsum(np.pad(x, (w, 0)), dtype=np.float64)
    y = (cs[w:] - cs[:-w]) / w
    return np.pad(y, (0, len(x) - len(y)), mode="edge").astype(np.float32)


def build_audio(plan, sim, path):
    rng = np.random.default_rng(42)
    total = plan["total"]
    n = int((total + 0.4) * SR)
    t = np.arange(n, dtype=np.float32) / SR
    T = sim["T"]
    dt = 1.0 / SIM_HZ
    sc = plan["scenes"]
    st = [s["start"] for s in sc]

    def ia(a):
        return np.interp(t, T, a).astype(np.float32)
    kmh, rpm, thr, brk, lat, sP = ia(sim["kmh"]), ia(sim["rpm"]), ia(sim["thr"]), ia(sim["brake"]), ia(sim["lat"]), ia(sim["s"])
    L, R = np.zeros(n, np.float32), np.zeros(n, np.float32)
    print("  audio: mesin pemain...")
    lvl = 0.34 + 0.50 * np.clip(thr, 0, 1) + 0.20 * np.clip((rpm - 2000) / 4500.0, 0, 1)
    gv = sim["gear"]
    ch = np.nonzero((np.diff(gv) != 0) & (gv[:-1] > 0) & (gv[1:] > 0))[0]
    dip = np.ones(n, np.float32)
    for j in ch:
        tt = T[j]
        i0, i1 = int(max(0, (tt - 0.25) * SR)), int(min(n, (tt + 0.25) * SR))
        dip[i0:i1] *= 1 - 0.55 * np.exp(-(((t[i0:i1] - tt) / 0.04) ** 2))
        if gv[j + 1] > gv[j]:
            add_at(L, R, tt, burst(rng, 0.07), 0.60, 0.0)
            add_at(L, R, tt + 0.05, burst(rng, 0.05), 0.35, 0.0)
        else:
            for k in range(3):
                add_at(L, R, tt + 0.03 * k + rng.uniform(0, 0.02), burst(rng, 0.045), 0.45, rng.uniform(-.3, .3))
    for i in range(len(T)):
        if sim["brake"][i] > 0.28 and sim["v"][i] > 22 and rng.random() < 16 * dt * sim["brake"][i]:
            add_at(L, R, T[i], burst(rng, rng.uniform(0.03, 0.07)), rng.uniform(.15, .32), rng.uniform(-.4, .4))
    for i in range(len(T)):                      # letupan knalpot saat gas dilepas
        if sim["thr"][i] < 0.30 and sim["v"][i] > 25 and sim["rpm"][i] > 3000 and rng.random() < 14 * dt * (0.30 - sim["thr"][i]) / 0.30:
            add_at(L, R, T[i], burst(rng, rng.uniform(0.03, 0.08)), rng.uniform(0.35, 0.7), rng.uniform(-.3, .3))
    e = engine(rpm / 60.0 * 4.0, rng) * lvl * dip
    L += e * 1.1
    R += e * 1.1
    print("  audio: mesin lawan (Doppler + jarak + pan)...")
    for i, o in enumerate(sim["opp"]):
        dist = np.sqrt((o["g"] + sim["cam_back"]) ** 2 + (o["x"] - sim["x"]) ** 2 + 4.0)
        dop = 343.0 / (343.0 + np.clip(np.gradient(dist, dt), -60, 60))
        f = (o["rpm"] / 60.0 * 4.0 * dop * (1 + 0.012 * (i + 1))).astype(np.float32)
        gain = 1.25 / (1 + (dist / 9.0) ** 1.5)
        pan = np.clip((o["x"] - sim["x"]) / 9.0, -1, 1)
        eg = engine(ia(f), rng) * ia(gain) * (0.45 + 0.5 * ia(np.clip(0.3 + o["v"] / 60.0, 0, 1)))
        gl, gr = pan_gains(ia(pan))
        L += eg * gl
        R += eg * gr
    print("  audio: angin, ban, penonton, burung...")
    wl, wh, rr = band_noise(n, 40, 700, rng), band_noise(n, 1500, 7000, rng), band_noise(n, 60, 280, rng)
    a1, a2 = (kmh / 300.0) ** 1.2, (kmh / 300.0) ** 2.2
    L += wl * 0.40 * a1 + wh * 0.26 * a2 + rr * 0.30 * a1
    R += np.roll(wl, 9001) * 0.40 * a1 + np.roll(wh, 7001) * 0.26 * a2 + np.roll(rr, 5003) * 0.30 * a1
    es = np.clip((lat - 0.30) / 0.35, 0, 1) ** 1.2
    es = movavg(es, 0.08 * SR)
    bo = ((t > plan["t_lo"] - 2.4) & (t < plan["t_lo"] + 1.8)).astype(np.float32)
    es = np.maximum(es, movavg(bo, 0.2 * SR) * 0.9)
    if es.max() > 0.01:
        fq = 1500 + 500 * lat + 70 * np.sin(2 * np.pi * 7 * t)
        sq = 0.5 * np.sin(np.cumsum(2 * np.pi * fq.astype(np.float64) / SR) % (2 * np.pi)).astype(np.float32) \
            + 0.7 * band_noise(n, 1600, 5200, rng) * (0.6 + 0.4 * np.sin(2 * np.pi * 3.1 * t))
        L += sq * es * 0.20
        R += np.roll(sq, 1500) * es * 0.20
    hs = band_noise(n, 3500, 9000, rng) * brk * np.clip(kmh / 150.0, 0, 1) * 0.10
    L += hs
    R += np.roll(hs, 777)
    prox = np.maximum(np.exp(-((sP - 0.0) / 70.0) ** 2), np.exp(-((sP - sim["s_fin"]) / 70.0) ** 2))
    tL, tF = plan["t_lo"], plan["t_fin"]
    crowd = 0.20 * prox + 0.28 * np.exp(-(((t - tL - 0.5) / 1.1) ** 2)) \
        + 0.50 * np.exp(-np.clip(t - tF - 0.3, 0, None) / 1.8) * (t > tF - 0.1)
    cn = band_noise(n, 250, 3200, rng) * (0.75 + 0.25 * movavg(band_noise(n, 0, 3, rng), 0.3 * SR))
    L += cn * crowd * 0.55
    R += cn * crowd * 0.80
    for (a, b, rate) in ((0.3, st[1] + 0.5, 3.0), (st[7] + 0.6, total, 2.0)):
        tt = a
        while tt < b:
            tt += rng.exponential(1.0 / rate)
            f0, sw, d = rng.uniform(2800, 4800), rng.uniform(-1400, 1400), rng.uniform(0.07, 0.16)
            for k in range(int(rng.integers(1, 4))):
                x = np.arange(int(d * SR)) / SR
                fr = f0 + sw * x / d + 220 * np.sin(2 * np.pi * 26 * x)
                ch_ = (np.sin(np.cumsum(2 * np.pi * fr / SR)) * np.sin(np.pi * x / d) ** 2).astype(np.float32)
                add_at(L, R, tt + k * 0.13, ch_, 0.09, rng.uniform(-.8, .8))
    for k, tl in enumerate(plan["t_lights"]):
        add_at(L, R, tl, tone(1150, 0.12, 0.05), 0.25)
        add_at(L, R, tl, burst(rng, 0.05), 0.2)
    x = np.arange(int(0.6 * SR)) / SR
    wh_ = np.sin(np.cumsum(2 * np.pi * (95 * np.exp(-x * 2.0) + 30) / SR)) * np.exp(-x / 0.25)
    add_at(L, R, tL, wh_.astype(np.float32), 0.55)
    wsh = band_noise(int(0.9 * SR), 400, 4500, rng)
    env = np.sin(np.linspace(0, np.pi, len(wsh))) ** 2
    for ev in sim["events"]:
        add_at(L, R, ev["t"] - 0.45, (wsh * env).astype(np.float32), ev["amp"] * 0.55, ev["pan"])
    for k, f0 in enumerate((523.3, 659.3, 784.0, 1046.5)):
        add_at(L, R, tF + 0.25 + 0.11 * k, tone(f0, 0.9, 0.35), 0.16)
    add_at(L, R, st[7] + 0.35 + 0.7, tone(1318, 0.6, 0.2), 0.16)
    print("  audio: campur dengan narasi (ducking)...")
    voice = np.zeros(n, np.float32)
    for s in sc:
        w = s["wav"]
        i0 = int(s["vt0"] * SR)
        m = min(len(w), n - i0)
        if m > 0:
            voice[i0:i0 + m] += w[:m]
    pk = float(np.abs(voice).max())
    if pk > 1e-4:
        voice *= 0.92 / pk
    env = movavg(movavg(np.abs(voice), 0.06 * SR), 0.12 * SR)
    duck = 1 - 0.50 * np.clip(env * 9.0, 0, 1)
    mixL, mixR = L * 0.62 * duck + voice * 0.95, R * 0.62 * duck + voice * 0.95
    mx = max(float(np.abs(mixL).max()), float(np.abs(mixR).max()), 1e-6)
    k = 0.93 / np.tanh(1.1 * mx / 1.0) if mx > 1 else 1.0
    mixL, mixR = np.tanh(mixL * 1.1) / 1.1, np.tanh(mixR * 1.1) / 1.1
    mx = max(float(np.abs(mixL).max()), float(np.abs(mixR).max()), 1e-6)
    out = np.stack([mixL, mixR], 1) * (0.93 / mx)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes())


# ================================================================== RENDER PARALEL + ENCODE
_C = {}


def _init(plan, sim):
    _C.update(A=build_assets(plan, sim), sim=sim, plan=plan)


def _work(i):
    return render_frame(_C, i)


def pick_encoder(no_gpu):
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg tidak ditemukan di PATH. Install ffmpeg dulu.")
    if not no_gpu:
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.3:r=30",
                            "-pix_fmt", "nv12", "-c:v", "h264_qsv", "-f", "null", "-"], capture_output=True)
        if r.returncode == 0:
            return "qsv"
        print("  ! QSV tidak tersedia, pakai libx264 (CPU)")
    return "cpu"


def ffmpeg_cmd(enc, wav, out, dur):
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", str(wav), "-map", "0:v", "-map", "1:a"]
    if enc == "qsv":
        cmd += ["-c:v", "h264_qsv", "-preset", "slow", "-b:v", "16M", "-maxrate", "22M", "-profile:v", "high",
                "-pix_fmt", "nv12"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p"]
    return cmd + ["-g", "60", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{dur:.3f}",
                  "-movflags", "+faststart", str(out)]


def main():
    ap = argparse.ArgumentParser(description="Generator video balapan 1080x1920")
    ap.add_argument("--voice", default=VOICE)
    ap.add_argument("--rate", type=int, default=0, help="kecepatan bicara edge-tts (%%)")
    ap.add_argument("--seconds", type=float, default=0, help="render hanya N detik pertama (preview)")
    ap.add_argument("--workers", type=int, default=max(1, min(10, (os.cpu_count() or 2) - 1)))
    ap.add_argument("--no-gpu", action="store_true")
    ap.add_argument("--out", default="video_muscle.mp4")
    args = ap.parse_args()
    OUT_DIR.mkdir(exist_ok=True)
    tmp = OUT_DIR / "tmp"
    tmp.mkdir(exist_ok=True)
    pick = pick_encoder(args.no_gpu)
    print(f"[1/4] Narasi & rencana waktu (encoder: {'Intel QSV (GPU)' if pick == 'qsv' else 'libx264 CPU'})")
    plan = build_plan(args, tmp)
    print(f"      total {plan['total']:.1f} detik | lampu padam {plan['t_lo']:.1f}s | rem {plan['t_brake']:.1f}s | "
          f"salip {plan['t_pass']:.1f}s | finis {plan['t_fin']:.1f}s")
    print("[2/4] Simulasi balapan")
    sim = build_sim(plan)
    print("[3/4] Sintesis audio")
    wav = OUT_DIR / "audio_mix.wav"
    build_audio(plan, sim, wav)
    nf = int(plan["total"] * FPS)
    if args.seconds > 0:
        nf = min(nf, int(args.seconds * FPS))
    out = OUT_DIR / args.out
    print(f"[4/4] Render {nf} frame dengan {args.workers} proses -> {out}")
    proc = subprocess.Popen(ffmpeg_cmd(pick, wav, out, nf / FPS), stdin=subprocess.PIPE)
    light = dict(plan)
    light["scenes"] = [{k: v for k, v in s.items() if k != "wav"} for s in plan["scenes"]]
    t0 = time.time()

    def prog(i):
        if i % 10 == 0 or i == nf:
            el = time.time() - t0
            eta = el / max(1, i) * (nf - i)
            print(f"\r      {i}/{nf} ({100 * i / nf:4.1f}%)  sisa ~{eta / 60:4.1f} menit ", end="", flush=True)
    try:
        if args.workers <= 1:
            _init(light, sim)
            for i in range(nf):
                proc.stdin.write(_work(i))
                prog(i + 1)
        else:
            with mp.get_context("spawn").Pool(args.workers, initializer=_init, initargs=(light, sim)) as pool:
                pend, nxt, done = deque(), 0, 0
                win_ = args.workers * 3
                while nxt < min(nf, win_):
                    pend.append(pool.apply_async(_work, (nxt,)))
                    nxt += 1
                while pend:
                    proc.stdin.write(pend.popleft().get())
                    done += 1
                    prog(done)
                    if nxt < nf:
                        pend.append(pool.apply_async(_work, (nxt,)))
                        nxt += 1
        proc.stdin.close()
    except BrokenPipeError:
        print("\n  ! ffmpeg berhenti mendadak. Coba: python race_video.py --no-gpu")
    proc.wait()
    print(f"\nSELESAI -> {out.resolve()}  ({time.time() - t0:.0f} detik render)")


if __name__ == "__main__":
    mp.freeze_support()
    main()
