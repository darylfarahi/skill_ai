---
name: product-video-script-generator
description: Buat script Python mandiri (single-file) untuk merender video penjelasan atau bedah komposisi produk vertikal (1080x1920) bergaya komik pop-art lengkap dengan narasi Edge-TTS, efek suara (SFX), BGM sintetis, dan animasi Pillow/NumPy/FFmpeg. Gunakan skill ini ketika pengguna meminta pembuatan script video review produk, bedah komposisi label makanan/minuman, video edukasi produk vertikal untuk TikTok/Reels/Shorts, atau meminta AI mengadaptasi template video komposisi produk ke produk lain.
---

# Product Video Script Generator

Skill ini membekali AI kemampuan untuk menghasilkan script Python lengkap dan siap jalan (kompatibel di Termux, Linux, macOS, maupun Windows) yang merender video vertikal `1080x1920` bergaya buku komik (*comic book pop-art*) untuk membedah komposisi, nilai gizi, dan kesimpulan produk secara otomatis menggunakan `Pillow`, `NumPy`, `edge-tts`, dan `FFmpeg`.

## Kapan Menggunakan Skill Ini

- Pengguna meminta dibuatkan script Python untuk video penjelasan produk, bedah label gizi, atau review komposisi produk (makanan, minuman, skincare, suplemen, dsb.).
- Pengguna memberikan foto/teks label produk dan meminta video vertikal (TikTok/Reels/Shorts) otomatis berbasis Python.
- Pengguna ingin mereplikasi gaya video komik interaktif dengan narasi suara otomatis (`edge-tts`) tanpa bergantung pada video editor eksternal.

## Arsitektur & Struktur Script

Setiap script yang dihasilkan harus merupakan **satu file Python mandiri** (misalnya `<nama_produk>_komposisi.py`) dengan struktur modular berikut:

1. **Header & Dependensi**:
   - Mencantumkan instruksi instalasi di bagian docstring (`pkg install python python-pillow python-numpy ffmpeg` dan `pip install edge-tts`), serta dukungan flag `--fast` (15 FPS untuk tes cepat) dan mode default (30 FPS untuk render penuh).
   - Library standar + `numpy`, `PIL` (`Image`, `ImageDraw`, `ImageEnhance`, `ImageFilter`, `ImageFont`, `ImageOps`), dan `edge_tts`.
2. **Konfigurasi & Data Produk**:
   - Resolusi tetap vertikal `W, H = 1080, 1920`, suara default bahasa Indonesia `VOICE = "id-ID-ArdiNeural"` (atau `id-ID-GadisNeural` jika lebih cocok dengan produk).
   - Dictionary `NUT` (atau `SPECS` untuk non-makanan) yang menyimpan angka kunci dari label produk.
   - Daftar `SCENES`: list of dict berisi `key`, `title`, `tcolor`, `bg`, `dot`, dan `lines` berupa pasangan tuple `(teks_ucapan_tts, teks_caption_layar)`.
     - **Penting untuk `lines`**: Teks pertama adalah ejaan fonetik untuk TTS agar pelafalan akurat (contoh: `"u ha te"`, `"dua belas"`, `"seratus persen"`), sedangkan teks kedua adalah teks rapi untuk caption layar (contoh: `"UHT"`, `"12"`, `"100%"`).
   - Aset foto produk (`FRONT_B64`, `BACK_B64`) atau generator ilustrasi vektor kemasan jika pengguna tidak melampirkan foto.
3. **Engine Grafis Gaya Komik (Supersampled)**:
   - Fungsi easing (`e_out`, `e_back`, `e_io`) dan helper animasi (`prog`, `bob`).
   - Manajemen font dengan fallback otomatis (mengunduh `Bangers-Regular.ttf` ke cache lokal atau memakai font sistem bold yang tersedia).
   - Kelas `SD` (Supersampled Draw, faktor `k=3`) untuk menggambar vektor anti-aliased tajam: starburst (`spr_burst`), kartu komik berbayangan keras (`card`), balon kata (`spr_bubble`), ikon lingkaran (`icon_circle`), banner judul miring (`title_card`), dan latar belakang halftone diagonal bergerak (`make_halftone`).
   - Fungsi `chrome()` untuk bingkai putih komik di tepi layar, kartu judul adegan, dan kotak caption kuning di bagian bawah (`y = 1665`).
4. **Alur Adegan (9 Babak Standar Bedah Produk)**:
   Sesuaikan fungsi `s_<key>(cv, d, t, ls)` dengan kategori produk:
   - `cover`: Judul besar, banner varian, gambar/ilustrasi produk memantul masuk, dan starburst ajakan ("BONGKAR KOMPOSISI!").
   - `bahan`: Ilustrasi/ikon bahan utama dan 3 kartu poin keunggulan komposisi.
   - `takaran`: Visualisasi isi bersih kemasan dan pembagian per takaran saji.
   - `energi`: Angka kalori/kandungan utama yang berhitung naik (*count-up*), bar proporsi, dan kartu/potongan label nilai gizi.
   - `makro`: 4 kartu horizontal dengan progress bar AKG (Lemak Total, Lemak Jenuh, Protein, Karbohidrat) + kartu/potongan label.
   - `gula` (atau zat aktif/sorotan khusus): Perbandingan kandungan alami vs tambahan dengan ikon larangan (`spr_no`) pada angka `0 g`.
   - `vitamin` (atau manfaat tambahan): Grid 2 kolom kartu mikro-nutrisi/manfaat beserta ilustrasi pendukung.
   - `catatan`: Pita peringatan garis miring bergerak dan 3 kartu peringatan/kontraindikasi (alergen, batas usia, dll.).
   - `final`: Sinar berputar (*sunburst rays*), konfeti, tanda centang/kesimpulan, rekomendasi konsumsi harian, dan kartu saran alternatif.
5. **Pipeline Audio & Rendering Paralel**:
   - **Timeline Dinamis (`build_timeline`)**: Durasi tiap adegan dan kemunculan elemen visual (`ls`) dihitung otomatis dari panjang klip audio TTS hasil generate, sehingga animasi selalu sinkron dengan suara.
   - **Sintesis Audio (`make_sfx`, `make_bgm`, `mix_audio`)**: Efek suara prosedural gelombang sinus/noise (`pop`, `whoosh`, `boom`, `ding`, `alert`, `tada`) dan BGM arpeggio ringan berbasis NumPy tanpa butuh file MP3 eksternal.
   - **Multiprocessing Render (`render_video`)**: Menggunakan `multiprocessing.Pool` (dengan pengecekan `"fork"` agar aman di Windows maupun Linux/Termux) yang menyalurkan frame mentah `rgb24` langsung ke stdin `ffmpeg` untuk dikodekan ke MP4 (`libx264`, `yuv420p`, `aac`).

## Langkah Pembuatan Script

1. **Kumpulkan Informasi Produk**: Ekstrak nama produk, varian, bahan utama, takaran saji, informasi nilai gizi/kandungan, keunggulan, serta peringatan dari input pengguna. Jika pengguna tidak menyertakan foto produk, buat ilustrasi vektor kemasan produk dan kartu tabel gizi menggunakan kelas `SD` sebagai pengganti `FRONT_B64`/`BACK_B64` agar script tetap bisa langsung dijalankan tanpa error `base64`.
2. **Rancang Naskah 9 Adegan (`SCENES`)**: Buat kalimat pendek, padat, dan komunikatif (total durasi ideal 45-75 detik). Pisahkan teks pelafalan TTS (angka dan singkatan dieja) dengan teks caption layar.
3. **Adaptasi Template Kode**: Gunakan arsitektur kode pada bagian **Template Dasar Script** di bawah ini sebagai kerangka wajib. Ganti palet warna (`bg`, `dot`, `tcolor`), ikon vektor (`SD`), data `NUT`, teks `SCENES`, dan perhitungan bar grafik agar sesuai dengan produk baru.
4. **Verifikasi Kelengkapan Kode**: Pastikan tidak ada potongan kode yang disingkat (`...`), seluruh import lengkap, penanganan error `ffmpeg`/`edge-tts` tersedia, dan direktori output otomatis mendeteksi folder penyimpanan (`~/storage/movies` di Termux atau folder kerja saat ini).

## Hal yang Perlu Dihindari (Gotchas)

- **Jangan menyingkat kode**: Script video membutuhkan seluruh fungsi helper (`SD`, `tsp`, `put`, `mix_audio`, `render_video`) agar bisa dieksekusi langsung oleh pengguna.
- **Pelafalan TTS vs Teks Layar**: Jangan memasukkan simbol seperti `%`, `g`, `kkal`, atau angka desimal mentah ke elemen pertama tuple `lines` karena `edge-tts` bisa membacanya kurang natural. Selalu tulis ejaan katanya di elemen pertama tuple.
- **Kompatibilitas Multiprocessing**: Selalu buat `Pool` sebelum `subprocess.Popen(["ffmpeg", ...])` dan batasi penggunaan `"fork"` hanya pada sistem yang mendukungnya agar proses render tidak menggantung (*hang*) saat selesai.
- **Ketiadaan Gambar Base64**: Jika pengguna tidak memberikan gambar dalam format base64 atau file gambar, jangan tinggalkan string base64 kosong yang menyebabkan `binascii.Error` atau `PIL.UnidentifiedImageError`. Gunakan generator grafis kelas `SD` untuk menggambar kemasan produk dan kartu label gizi.

---

## Template Dasar Script (Desain Komik Pop-Art)

Gunakan struktur lengkap berikut saat menghasilkan script Python baru:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
<NAMA PRODUK> - Bongkar Komposisi
Video 1080x1920 | gaya Comic Book | narasi Edge-TTS (id-ID-ArdiNeural)

Termux:
  pkg update && pkg install python python-pillow python-numpy ffmpeg
  pip install edge-tts
Jalankan:
  python <nama_produk>_komposisi.py          # render penuh (30 FPS)
  python <nama_produk>_komposisi.py --fast   # tes cepat (15 FPS)
Hasil: ~/storage/movies (jika sudah termux-setup-storage) atau folder saat ini.
"""
import asyncio, base64, io, math, multiprocessing as mp, os, random, shutil
import subprocess, sys, tempfile, time, urllib.request, wave
from functools import lru_cache
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

# ======================= KONFIGURASI =======================
W, H = 1080, 1920
FPS = 15 if "--fast" in sys.argv else 30
VOICE = "id-ID-ArdiNeural"
RATE, PITCH = "+0%", "+0Hz"          # naikkan RATE ke "+6%" bila durasi terlalu panjang
OUT_NAME = "<nama_produk>_komposisi.mp4"
LEAD, GAP, TAIL, END_HOLD, TRANS = 0.40, 0.15, 0.30, 1.8, 0.45
WORKERS = max(1, min(4, os.cpu_count() or 1))
BGM_VOL, SFX_VOL, SR = 0.09, 0.50, 44100
BANGERS_URL = "[https://raw.githubusercontent.com/google/fonts/main/ofl/bangers/Bangers-Regular.ttf](https://raw.githubusercontent.com/google/fonts/main/ofl/bangers/Bangers-Regular.ttf)"

# Data label gizi produk (isi sesuai data label pengguna)
NUT = dict(kcal=150, kcal_fat=70, fat="8", fat_pct=13, sat="3,5", sat_pct=18,
           protein="6", protein_pct=10, carb="12", carb_pct=4, sugar="10")

INK = "#111111"
# (say = ucapan TTS fonetik, show = teks caption layar)
SCENES = [
 dict(key="cover", title=None, bg="#E63946", dot="#B5172A", lines=[
  ("<Nama Produk>.", "<Nama Produk>."),
  ("<Deskripsi produk singkat>.", "<Deskripsi produk singkat>."),
  ("Tapi apa sih isi di dalamnya? Yuk, bedah labelnya!", "Tapi apa sih isi di dalamnya? Yuk, bedah labelnya!")]),
 dict(key="bahan", title="BAHAN UTAMA", tcolor="#FFD60A", bg="#4CC9F0", dot="#2AA7D6", lines=[
  ("<Bahan produk utama>.", "<Bahan produk utama>."),
  ("<Keunggulan 2>.", "<Keunggulan 2>."),
  ("<Keunggulan 3>.", "<Keunggulan 3>.")]),
 dict(key="takaran", title="BERAPA ISINYA?", tcolor="#FF4F9A", bg="#FFD60A", dot="#F9A602", lines=[
  ("<Isi bersih dan jumlah kemasan sajian>.", "<Isi bersih dan jumlah kemasan sajian>."),
  ("<Ukuran per saji takaran>.", "<Ukuran per saji takaran>.")]),
 dict(key="energi", title="ENERGI", tcolor="#FFD60A", bg="#FF4F9A", dot="#D62E7B", lines=[
  ("Satu sajian: <angka> kilokalori.", "Satu sajian: <angka> kkal."),
  ("<Detail kalori sumber>.", "<Detail kalori sumber>.")]),
 dict(key="makro", title="MAKRONUTRIEN", tcolor="#FFD60A", bg="#4CC764", dot="#2E9E4A", lines=[
  ("Lemak total <angka> gram, lemak jenuh <angka> gram.", "Lemak total <angka> g, lemak jenuh <angka> g."),
  ("Protein <angka> gram.", "Protein <angka> g."),
  ("Karbohidrat <angka> gram.", "Karbohidrat <angka> g.")]),
 dict(key="gula", title="SOAL GULA", tcolor="#FFD60A", bg="#9B5DE5", dot="#7436C2", lines=[
  ("<Penjelasan aktif gula/garam/zat kadar>.", "<Penjelasan aktif gula/garam/zat kadar>."),
  ("<Sorotan khusus>.", "<Sorotan khusus>.")]),
 dict(key="vitamin", title="VITAMIN & MINERAL", tcolor="#FFD60A", bg="#3A86FF", dot="#1F5FD6", lines=[
  ("<Daftar vitamin/mikronutrisi>.", "<Daftar vitamin/mikronutrisi>."),
  ("<Persentase AKG mineral>.", "<Persentase AKG mineral>."),
  ("<Manfaat kesehatan utama>.", "<Manfaat kesehatan utama>.")]),
 dict(key="catatan", title="TAPI, PERHATIKAN!", tcolor="#FFFFFF", bg="#FF8C1A", dot="#E55B13", lines=[
  ("<Catatan 1 peringatan>.", "<Catatan 1 peringatan>."),
  ("<Catatan 2 peringatan>.", "<Catatan 2 peringatan>."),
  ("<Catatan 3 peringatan>.", "<Catatan 3 peringatan>.")]),
 dict(key="final", title="KESIMPULAN", tcolor="#FFD60A", bg="#3DDC84", dot="#1FAE5E", lines=[
  ("Jadi, sehat atau tidak?", "Jadi, sehat atau tidak?"),
  ("<Kesimpulan utama>.", "<Kesimpulan utama>."),
  ("<Saran harian porsi>.", "<Saran harian porsi>."),
  ("<Saran alternatif khusus kondisi>.", "<Saran alternatif khusus kondisi>."),
  ("Sampai jumpa!", "Sampai jumpa!")]),
]

# ======================= UTIL =======================
def clamp(x, a=0.0, b=1.0): return a if x < a else (b if x > b else x)
def e_out(x): x = clamp(x); return 1 - (1 - x) ** 3
def e_back(x, s=1.9): x = clamp(x) - 1; return 1 + (s + 1) * x ** 3 + s * x ** 2
def e_io(x): x = clamp(x); return 4 * x ** 3 if x < .5 else 1 - (-2 * x + 2) ** 3 / 2
def prog(t, t0, dur=0.45, e=e_back): return e((t - t0) / dur)
def bob(t, amp, sp, ph=0.0): return amp * math.sin(t * sp + ph)
def rgb(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

# ======================= FONT =======================
_FP = None
def font_path():
    global _FP
    if _FP is not None: return _FP
    cache = os.path.join(os.path.expanduser("~"), ".cache", "comic_video")
    bp = os.path.join(cache, "Bangers-Regular.ttf")
    try:
        os.makedirs(cache, exist_ok=True)
        if not os.path.exists(bp) or os.path.getsize(bp) < 20000:
            req = urllib.request.Request(BANGERS_URL, headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=20).read()
            if len(data) > 20000:
                with open(bp, "wb") as f: f.write(data)
    except Exception:
        pass
    for p in [bp, "/system/fonts/Roboto-Black.ttf", "/system/fonts/Roboto-Bold.ttf",
              "/system/fonts/GoogleSans-Bold.ttf", "/system/fonts/DroidSans-Bold.ttf",
              "/system/fonts/NotoSans-Bold.ttf", "/system/fonts/Roboto-Regular.ttf",
              "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"]:
        if os.path.exists(p):
            try:
                ImageFont.truetype(p, 20); _FP = p; return p
            except Exception:
                pass
    _FP = ""; return ""

@lru_cache(maxsize=256)
def font(size):
    size = max(8, int(size)); p = font_path()
    if p: return ImageFont.truetype(p, size)
    try: return ImageFont.load_default(size)
    except TypeError: return ImageFont.load_default()

@lru_cache(maxsize=2048)
def tsp(text, size, fill="#FFD60A", stroke=10, sfill=INK, shadow=8, maxw=0, lg=0.95):
    """Sprite teks komik (outline + bayangan keras), multi-baris dengan \\n."""
    lines = text.split("\n")
    while True:
        f = font(size); m = ImageDraw.Draw(Image.new("L", (4, 4)))
        ws = [m.textlength(s, font=f) + 2 * stroke for s in lines]
        if not maxw or max(ws) <= maxw or size <= 20: break
        size -= 3
    asc, desc = f.getmetrics(); lh = int((asc + desc) * lg)
    pad = stroke + shadow + 4
    w = int(max(ws)) + 2 * pad; h = lh * (len(lines) - 1) + asc + desc + 2 * pad
    sp = Image.new("RGBA", (w, h), (0, 0, 0, 0)); d = ImageDraw.Draw(sp)
    for i, s in enumerate(lines):
        y = pad + asc + i * lh
        if shadow:
            d.text((w / 2 + shadow, y + shadow), s, font=f, fill=sfill, anchor="ms", stroke_width=stroke, stroke_fill=sfill)
        d.text((w / 2, y), s, font=f, fill=fill, anchor="ms", stroke_width=stroke, stroke_fill=sfill)
    return sp

def put(cv, spr, cx, cy, s=1.0, rot=0.0, a=1.0):
    if s <= 0.02 or a <= 0: return
    if abs(s - 1) > 0.004:
        spr = spr.resize((max(1, int(spr.width * s)), max(1, int(spr.height * s))), Image.BICUBIC)
    if abs(rot) > 0.05: spr = spr.rotate(rot, resample=Image.BICUBIC, expand=True)
    if a < 0.999:
        spr = spr.copy(); spr.putalpha(spr.getchannel("A").point(lambda v: int(v * a)))
    cv.paste(spr, (int(cx - spr.width / 2), int(cy - spr.height / 2)), spr)

def ptext(cv, txt, size, cx, cy, fill="#FFD60A", stroke=10, shadow=8, s=1.0, rot=0.0, maxw=0, x_left=None, sfill=INK):
    sp = tsp(txt, size, fill, stroke, sfill, shadow, maxw)
    if x_left is not None: cx = x_left + sp.width * s / 2
    put(cv, sp, cx, cy, s, rot)

def card(d, cx, cy, w, h, fill="#FFFFFF", ow=8, sh=12):
    x0, y0 = cx - w / 2, cy - h / 2
    d.rectangle((x0 + sh, y0 + sh, x0 + w + sh, y0 + h + sh), fill=INK)
    d.rectangle((x0, y0, x0 + w, y0 + h), fill=fill, outline=INK, width=ow)

# ======================= SPRITE (supersampled) =======================
class SD:
    def __init__(s, w, h, k=3):
        s.w, s.h, s.k = int(w), int(h), k
        s.im = Image.new("RGBA", (s.w * k, s.h * k), (0, 0, 0, 0)); s.d = ImageDraw.Draw(s.im)
    def _p(s, pts): return [(x * s.k, y * s.k) for x, y in pts]
    def poly(s, pts, fill=None, ol=None, ow=0):
        p = s._p(pts)
        if fill: s.d.polygon(p, fill=fill)
        if ol and ow: s.d.line(p + [p[0]], fill=ol, width=int(ow * s.k), joint="curve")
    def ell(s, b, fill=None, ol=None, ow=0):
        k = s.k; kw = dict(fill=fill)
        if ol and ow: kw.update(outline=ol, width=int(ow * k))
        s.d.ellipse((b[0] * k, b[1] * k, b[2] * k, b[3] * k), **kw)
    def rect(s, b, fill=None, ol=None, ow=0, r=0):
        k = s.k; kw = dict(fill=fill)
        if ol and ow: kw.update(outline=ol, width=int(ow * k))
        bb = (b[0] * k, b[1] * k, b[2] * k, b[3] * k)
        if r: s.d.rounded_rectangle(bb, radius=r * k, **kw)
        else: s.d.rectangle(bb, **kw)
    def line(s, pts, fill, w): s.d.line(s._p(pts), fill=fill, width=int(w * s.k), joint="curve")
    def text(s, xy, t, size, fill=INK, stroke=0, sfill=INK):
        s.d.text((xy[0] * s.k, xy[1] * s.k), t, font=font(size * s.k), fill=fill, anchor="mm",
                 stroke_width=int(stroke * s.k), stroke_fill=sfill)
    def union(s, items, fill, ol=INK, ow=7):
        for it in items:
            if it[0] == "p": s.poly(it[1], fill=ol, ol=ol, ow=2 * ow)
            else:
                b = it[1]; g = (b[0] - ow, b[1] - ow, b[2] + ow, b[3] + ow)
                if it[0] == "e": s.ell(g, fill=ol)
                else: s.rect(g, fill=ol, r=it[2] + ow)
        for it in items:
            if it[0] == "p": s.poly(it[1], fill=fill)
            elif it[0] == "e": s.ell(it[1], fill=fill)
            else: s.rect(it[1], fill=fill, r=it[2])
    def out(s): return s.im.resize((s.w, s.h), Image.LANCZOS)

def spr_burst(w, h, fill, n=14, inner=0.72, seed=1, sh=12):
    rnd = random.Random(seed); s = SD(w + sh + 20, h + sh + 20); cx, cy = w / 2 + 10, h / 2 + 10; pts = []
    for i in range(n * 2):
        a = math.pi * i / n - math.pi / 2
        r = (0.93 + 0.07 * rnd.random()) if i % 2 == 0 else inner * (0.85 + 0.3 * rnd.random())
        pts.append((cx + w / 2 * r * math.cos(a), cy + h / 2 * r * math.sin(a)))
    s.poly([(x + sh, y + sh) for x, y in pts], fill=INK)
    s.poly(pts, fill=fill, ol=INK, ow=9); return s.out()

def burst_text(txt, w, h, fill, tfill, size, seed=1):
    b = spr_burst(w, h, fill, seed=seed); t = tsp(txt, size, tfill, 8, INK, 5, maxw=int(w * 0.72))
    b.alpha_composite(t, ((b.width - t.width) // 2, (b.height - t.height) // 2)); return b

def spr_product_box(w=420, h=640, title="PRODUK", sub="VARIAN", col="#1D4ED8", accent="#FFD60A"):
    """Generator ilustrasi kemasan produk bergaya komik (pengganti foto jika tidak ada base64)."""
    s = SD(w + 30, h + 30)
    s.rect((22, 22, w + 14, h + 14), fill=INK, r=24)
    s.rect((8, 8, w, h), fill=col, ol=INK, ow=10, r=24)
    s.rect((28, 36, w - 20, 140), fill="#FFFFFF", ol=INK, ow=6, r=14)
    s.text((w / 2 + 4, 88), title, 52, INK)
    s.ell((w * 0.16, h * 0.30, w * 0.84, h * 0.68), fill=accent, ol=INK, ow=8)
    s.text((w / 2 + 4, h * 0.49), sub, 46, "#E63946", stroke=4, sfill=INK)
    s.rect((36, h * 0.75, w - 28, h - 36), fill="#FFFFFF", ol=INK, ow=6, r=12)
    s.text((w / 2 + 4, h * 0.84), "BEDAH LABEL", 36, INK)
    return s.out()

def spr_label_card(lines, w=880, tag="DATA LABEL GIZI"):
    """Kartu ringkasan informasi nilai gizi bergaya komik (pengganti crop label asli)."""
    h = 70 + len(lines) * 52
    s = SD(w + 24, h + 24)
    s.rect((18, 18, w + 12, h + 12), fill=INK)
    s.rect((4, 4, w, h), fill="#FFFFFF", ol=INK, ow=8)
    s.rect((4, 4, w, 58), fill="#FFD60A", ol=INK, ow=8)
    s.text((w / 2, 31), tag, 32, INK)
    for idx, (k, v) in enumerate(lines):
        y = 92 + idx * 50
        s.line([(28, y + 24), (w - 28, y + 24)], "#CCCCCC", 3)
        s.d.text((36 * s.k, y * s.k), k, font=font(30 * s.k), fill=INK, anchor="lm")
        s.d.text(((w - 36) * s.k, y * s.k), v, font=font(30 * s.k), fill="#E63946", anchor="rm")
    return s.out()

def spr_glass():
    w, h = 180, 250; P = [(8, 6), (172, 6), (146, 244), (34, 244)]
    a = SD(w, h); a.poly(P, "#CFEFFF"); m = SD(w, h); m.poly(P, "#FFFFFF")
    m.poly([(120, 6), (172, 6), (146, 244), (112, 244)], "#DDEBF7")
    f = SD(w, h); f.poly(P, ol=INK, ow=9); f.poly([(30, 30), (46, 30), (60, 200), (46, 200)], (255, 255, 255, 150))
    return a.out(), m.out(), f.out()

def spr_drop(col="#3FA9F5", S=200):
    s = SD(S, S + 50)
    s.union([("e", (25, 85, 175, 235)), ("p", [(100, 14), (158, 128), (42, 128)])], col)
    s.ell((58, 150, 84, 190), "#FFFFFF"); return s.out()

def spr_cube(S=150):
    s = SD(S, S); h = S
    s.poly([(S / 2, 5), (S - 5, h * .27), (S / 2, h * .5), (5, h * .27)], "#FFFFFF", INK, 6)
    s.poly([(5, h * .27), (S / 2, h * .5), (S / 2, h - 5), (5, h * .73)], "#E7EDF5", INK, 6)
    s.poly([(S / 2, h * .5), (S - 5, h * .27), (S - 5, h * .73), (S / 2, h - 5)], "#C6D3E6", INK, 6); return s.out()

def spr_flame():
    s = SD(160, 220)
    s.poly([(80, 8), (105, 55), (138, 95), (150, 140), (132, 190), (80, 214), (28, 190), (10, 140), (28, 100), (48, 70), (52, 40)], "#FF8A00", INK, 8)
    s.poly([(80, 95), (100, 130), (108, 165), (80, 195), (52, 165), (58, 130)], "#FFE14D"); return s.out()

def spr_check(S=240, col="#2EC76B"):
    s = SD(S, S); s.ell((6, 6, S - 6, S - 6), col, INK, 11); k = S / 240
    pts = [(62 * k, 125 * k), (105 * k, 168 * k), (180 * k, 80 * k)]
    s.line(pts, INK, 44 * k); s.line(pts, "#FFFFFF", 28 * k); return s.out()

def spr_no(S=120):
    s = SD(S, S); s.ell((0, 0, S, S), ol=INK, ow=S * .22); s.ell((S * .05, S * .05, S * .95, S * .95), ol="#E63946", ow=S * .12)
    s.line([(S * .2, S * .2), (S * .8, S * .8)], INK, S * .2); s.line([(S * .2, S * .2), (S * .8, S * .8)], "#E63946", S * .1); return s.out()

def spr_warn(S=140):
    s = SD(S, S); s.poly([(S / 2, 8), (S - 8, S - 16), (8, S - 16)], "#FFD60A", INK, 10)
    s.text((S / 2, S * .64), "!", int(S * .55), INK); return s.out()

def spr_spark(S=100):
    s = SD(S, S); p = [(.5, 0), (.6, .4), (1, .5), (.6, .6), (.5, 1), (.4, .6), (0, .5), (.4, .4)]
    s.poly([(x * S, y * S) for x, y in p], "#FFFFFF", INK, 4); return s.out()

def spr_bubble(txt, w=300, h=150):
    s = SD(w + 20, h + 50); box = (8, 8, w - 8, h - 8); tail = [(w * .28, h * .8), (w * .1, h + 30), (w * .5, h * .9)]
    s.poly(tail, INK, INK, 16); s.ell((0, 0, w, h), fill=INK); s.poly(tail, "#FFFFFF"); s.ell(box, fill="#FFFFFF")
    b = s.out(); t = tsp(txt, 66, "#E63946", 5, INK, 0, maxw=w - 60); b.alpha_composite(t, ((w - t.width) // 2 + 10, (h - t.height) // 2)); return b

def icon_circle(inner, col, S=130):
    s = SD(S, S); s.ell((4, 4, S - 4, S - 4), col, INK, 8); b = s.out()
    if inner is not None:
        sc = min(S * .66 / inner.width, S * .66 / inner.height); i2 = inner.resize((int(inner.width * sc), int(inner.height * sc)), Image.LANCZOS)
        b.alpha_composite(i2, ((S - i2.width) // 2, (S - i2.height) // 2))
    return b

def banner(txt, size, fill, tfill, maxw=900, pad=34):
    t = tsp(txt, size, tfill, 0, INK, 0, maxw=maxw - 2 * pad); w, h = t.width + 2 * pad, t.height + pad
    sp = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0)); d = ImageDraw.Draw(sp)
    d.rectangle((14, 14, w + 14, h + 14), fill=INK); d.rectangle((0, 0, w, h), fill=fill, outline=INK, width=8)
    sp.paste(t, ((w - t.width) // 2, (h - t.height) // 2), t); return sp

# ======================= ASET & HALFTONE =======================
SPR, HT, TL = {}, {}, []
HT_P = 34

def make_halftone(bg, dot, P=HT_P):
    pad = 3 * P; hh, ww = H + 2 * pad, W + 2 * pad
    xs, ys = np.meshgrid(np.arange(ww, dtype=np.float32), np.arange(hh, dtype=np.float32))
    u = (xs + ys) * 0.70710678; v = (xs - ys) * 0.70710678
    dist = np.hypot(u - (np.floor(u / P) + .5) * P, v - (np.floor(v / P) + .5) * P)
    r = P * 0.5 * (0.10 + 0.78 * (ys / hh) ** 1.3)
    a = np.clip(r - dist + 0.7, 0, 1)[..., None]
    out = (np.array(rgb(bg), np.float32) * (1 - a) + np.array(rgb(dot), np.float32) * a).astype(np.uint8)
    return Image.fromarray(out, "RGB")

def init_assets():
    font_path()
    # Kemasan vektor default (atau ganti dengan Image.open jika ada foto base64)
    SPR["front_big"] = spr_product_box(460, 680, "<NAMA>", "<VARIAN>")
    SPR["front_small"] = spr_product_box(260, 390, "<NAMA>", "<VARIAN>")
    SPR["strip_energy"] = spr_label_card([("Energi Total", f"{NUT['kcal']} kkal"), ("Energi dari Lemak", f"{NUT['kcal_fat']} kkal")])
    SPR["strip_macro"] = spr_label_card([("Lemak Total", f"{NUT['fat']} g ({NUT['fat_pct']}%)"),
                                          ("Protein", f"{NUT['protein']} g ({NUT['protein_pct']}%)"),
                                          ("Karbohidrat", f"{NUT['carb']} g ({NUT['carb_pct']}%)")])
    SPR["strip_sugar"] = spr_label_card([("Gula Total", f"{NUT['sugar']} g"), ("Gula Tambahan", "0 g")])
    SPR["glass"] = spr_glass(); SPR["drop"] = spr_drop(); SPR["cube"] = spr_cube()
    SPR["flame"] = spr_flame(); SPR["check"] = spr_check(); SPR["no"] = spr_no()
    SPR["warn"] = spr_warn(); SPR["spark"] = spr_spark()
    SPR["bubble_wow"] = spr_bubble("CEK!")
    SPR["burst_bongkar"] = burst_text("BONGKAR\nKOMPOSISI!", 440, 400, "#FFD60A", "#E63946", 70, 3)
    SPR["burst_isi"] = burst_text("<ISI BERSIH>", 470, 330, "#E63946", "#FFFFFF", 96, 5)
    SPR["burst_bonus"] = burst_text("BONUS\nGIZI!", 300, 270, "#FFD60A", "#E63946", 70, 8)
    SPR["burst_bye"] = burst_text("BYE!", 300, 260, "#FFD60A", "#E63946", 90, 9)
    SPR["ic_drop"] = icon_circle(spr_drop("#FFFFFF"), "#3FA9F5")
    SPR["ic_no"] = icon_circle(SPR["no"], "#FFFFFF")
    SPR["ic_check"] = icon_circle(SPR["check"], "#FFFFFF")
    SPR["ic_warn"] = icon_circle(SPR["warn"], "#FFFFFF")
    for i, sc in enumerate(SCENES): HT[i] = make_halftone(sc["bg"], sc["dot"])

# ======================= CHROME =======================
@lru_cache(maxsize=32)
def title_card(text, fill):
    t = tsp(text, 96, INK, 0, INK, 0, maxw=800); w, h = t.width + 120, 150
    s = SD(w + 30, h + 30, 2); pts = [(34, 0), (w, 0), (w - 34, h), (0, h)]
    s.poly([(x + 14, y + 14) for x, y in pts], INK); s.poly(pts, fill, INK, 9); b = s.out()
    b.alpha_composite(t, ((w - t.width) // 2, (h - t.height) // 2)); return b

def wrap(text, f, maxw):
    out, cur = [], ""
    for wd in text.split():
        tr = (cur + " " + wd).strip()
        if f.getlength(tr) <= maxw or not cur: cur = tr
        else: out.append(cur); cur = wd
    return out + [cur] if cur else out

@lru_cache(maxsize=64)
def caption_sprite(text, maxw=900):
    txt = text.upper()
    for size in (68, 62, 56, 50, 44, 40):
        f = font(size); lines = wrap(txt, f, maxw - 80)
        if len(lines) <= 3: break
    asc, desc = f.getmetrics(); lh = int((asc + desc) * 0.98); h = lh * len(lines) + 70
    sp = Image.new("RGBA", (maxw + 30, h + 30), (0, 0, 0, 0)); d = ImageDraw.Draw(sp)
    d.rectangle((16, 16, 16 + maxw, 16 + h), fill=INK); d.rectangle((0, 0, maxw, h), fill="#FFE14D", outline=INK, width=8)
    for i, l in enumerate(lines): d.text((maxw // 2, 35 + asc + i * lh), l, font=f, fill=INK, anchor="ms")
    return sp

def rays(d, cx, cy, t, col, n=18, spd=6):
    R, rot = 2400, math.radians(t * spd)
    for i in range(n):
        a0 = rot + 2 * math.pi * i / n; a1 = a0 + math.pi / n
        d.polygon([(cx, cy), (cx + R * math.cos(a0), cy + R * math.sin(a0)), (cx + R * math.cos(a1), cy + R * math.sin(a1))], fill=col)

def chrome(cv, d, si, lt, tl):
    m = 22
    for b in ((0, 0, W, m), (0, H - m, W, H), (0, 0, m, H), (W - m, 0, W, H)): d.rectangle(b, fill="#FFFFFF")
    d.rectangle((m, m, W - m, H - m), outline=INK, width=12)
    sc = SCENES[si]
    if sc.get("title"):
        p = prog(lt, 0.10, 0.5); put(cv, title_card(sc["title"], sc["tcolor"]), 540, 175 - (1 - p) * 260, rot=-1.5)
    idx = -1
    for i, s_ in enumerate(tl["ls"]):
        if lt >= s_: idx = i
    if idx >= 0:
        p = prog(lt, tl["ls"][idx], 0.28); put(cv, caption_sprite(sc["lines"][idx][1]), 540, 1665, s=0.75 + 0.25 * p)

def draw_glass(cv, cx, cy, frac, s=1.0, rot=0.0):
    bg, milk, fg = SPR["glass"]; w, h = bg.size; comp = bg.copy()
    if frac > 0.01:
        ch = int(h * min(frac, 1)); comp.alpha_composite(milk.crop((0, h - ch, w, h)), (0, h - ch))
    comp.alpha_composite(fg); put(cv, comp, cx, cy, s, rot)

def sparkles(cv, t, pts, t0=0.0):
    for i, (x, y) in enumerate(pts):
        if t >= t0: put(cv, SPR["spark"], x, y, 0.55 + 0.25 * math.sin(t * 5 + i * 1.7), rot=t * 40 * (1 if i % 2 else -1))

# ======================= ADEGAN (SESUAIKAN PER PRODUK) =======================
def L(ls, i): return ls[min(i, len(ls) - 1)]

def s_cover(cv, d, t, ls):
    rays(d, 540, 900, t, "#F25C69", 18, 6)
    ptext(cv, "<JUDUL UTAMA>", 190, 540, 330, "#FFD60A", 16, 12, s=prog(t, 0.08, 0.6), rot=-3, maxw=940)
    put(cv, banner("<SUBJUDUL VARIAN>", 100, "#FFFFFF", "#E63946", 700), 540, 520, s=prog(t, 0.4, 0.55), rot=2)
    if t >= ls[1]:
        p = prog(t, ls[1], 0.8)
        put(cv, SPR["front_big"], 540, 1075 + (1 - p) * 1100 + bob(t, 8, 3), rot=-3 + bob(t, 1.2, 2))
    if t >= ls[2]:
        p = prog(t, ls[2], 0.6); put(cv, SPR["burst_bongkar"], 835, 770, s=p, rot=(1 - p) * -70 + 8)
        ptext(cv, "?", 230, 160, 900, "#FFD60A", 14, 10, s=prog(t, ls[2] + .2, .5), rot=-15)
        ptext(cv, "?", 230, 950, 1290, "#FFD60A", 14, 10, s=prog(t, ls[2] + .35, .5), rot=12)
    sparkles(cv, t, [(110, 640), (980, 480), (130, 1300)], 0.6)

# Implementasikan fungsi s_bahan, s_takaran, s_energi, s_makro, s_gula, s_vitamin, s_catatan, s_final
# dengan layout card(), ptext(), put(), icon_circle(), dan rays() sesuai data produk.

_r = random.Random(7)
CONF = [(_r.uniform(40, W - 40), _r.uniform(160, 420), _r.uniform(9, 16), _r.choice(["#FFD60A", "#FF4F9A", "#3FC1F0", "#FFFFFF", "#FF8C1A"]),
         _r.random(), _r.uniform(-4, 4)) for _ in range(70)]
SCENE_FN = [s_cover, s_bahan, s_takaran, s_energi, s_makro, s_gula, s_vitamin, s_catatan, s_final]

# ======================= KOMPOSISI FRAME =======================
def draw_scene(si, lt):
    ox = (lt * 26 + si * 40) % (HT_P * 1.41421356); oy = (lt * 15) % (HT_P * 1.41421356)
    l, tp = int(ox) + HT_P, int(oy) + HT_P
    cv = HT[si].crop((l, tp, l + W, tp + H)); d = ImageDraw.Draw(cv)
    SCENE_FN[si](cv, d, lt, TL[si]["ls"]); chrome(cv, d, si, lt, TL[si]); return cv

def wipe(old, new, q):
    q = e_io(q); ex = -300 + q * (W + 600); sl = 250
    m = Image.new("L", (W, H), 0); ImageDraw.Draw(m).polygon([(0, 0), (ex + sl, 0), (ex - sl, H), (0, H)], fill=255)
    old.paste(new, (0, 0), m); d = ImageDraw.Draw(old)
    d.polygon([(ex + sl - 45, 0), (ex + sl + 45, 0), (ex - sl + 45, H), (ex - sl - 45, H)], fill=INK)
    d.polygon([(ex + sl - 22, 0), (ex + sl + 22, 0), (ex - sl + 22, H), (ex - sl - 22, H)], fill="#FFD60A"); return old

def compose(t):
    si = len(TL) - 1
    for i, s in enumerate(TL):
        if t < s["end"]: si = i; break
    lt = t - TL[si]["start"]; cv = draw_scene(si, lt)
    if si > 0 and lt < TRANS:
        cv = wipe(draw_scene(si - 1, TL[si - 1]["dur"] + lt), cv, lt / TRANS)
    return cv

def render_frame(f): return compose(f / FPS).tobytes()

# ======================= AUDIO & RENDER =======================
def build_timeline(durs):
    tl, t = [], 0.0
    for si in range(len(SCENES)):
        start = t; t += LEAD; ls, le = [], []
        for dd in durs[si]:
            ls.append(t - start); t += dd; le.append(t - start); t += GAP
        t += TAIL - GAP
        if si == len(SCENES) - 1: t += END_HOLD
        tl.append(dict(start=start, end=t, dur=t - start, ls=ls, le=le))
    return tl

def hz(m): return 440.0 * 2 ** ((m - 69) / 12)
def tone(f, dur, vol, dec=6.0, harm=0.35):
    t = np.arange(int(dur * SR)) / SR
    return (np.sin(2 * np.pi * f * t) + harm * np.sin(4 * np.pi * f * t)) * np.exp(-t * dec) * vol

def add(buf, x, at):
    i = int(at * SR)
    if i >= len(buf): return
    n = min(len(x), len(buf) - i); buf[i:i + n] += x[:n]

def sfx_sound(kind):
    n = lambda s: np.arange(int(s * SR)) / SR
    if kind == "pop":
        t = n(.14); return np.sin(2 * np.pi * np.cumsum(700 * np.exp(-t * 18) + 250) / SR) * np.exp(-t * 28) * .8
    if kind == "whoosh":
        t = n(.45); nz = np.convolve(np.random.randn(len(t)), np.ones(24) / 24, "same") * 4
        ch = np.sin(2 * np.pi * np.cumsum(300 + 1800 * (t / .45) ** 2) / SR)
        return (0.6 * nz + 0.3 * ch) * np.sin(np.pi * t / .45) ** 2 * .7
    if kind == "boom":
        t = n(.6); return (np.sin(2 * np.pi * 70 * t) + .3 * np.random.randn(len(t)) * np.exp(-t * 30)) * np.exp(-t * 7)
    if kind == "ding": return tone(1568, .7, .6, 5) + tone(2093, .7, .3, 6)
    if kind == "alert":
        o = np.zeros(int(.35 * SR)); add(o, tone(520, .15, .5, 8, .6), 0); add(o, tone(390, .18, .5, 8, .6), .15); return o
    o = np.zeros(int(1.2 * SR))
    for i, m in enumerate((72, 76, 79, 84)): add(o, tone(hz(m), 1.0, .4, 3.5), .08 * i)
    return o

def make_sfx(total):
    buf = np.zeros(int((total + 1) * SR), np.float32); add(buf, sfx_sound("boom"), 0.1)
    for si, s in enumerate(TL):
        if si: add(buf, sfx_sound("whoosh"), s["start"])
        for li, l in enumerate(s["ls"]):
            k = "pop"
            if SCENES[si]["key"] == "catatan": k = "alert"
            if SCENES[si]["key"] == "gula" and li == 1: k = "ding"
            if SCENES[si]["key"] == "final" and li == 1: k = "tada"
            add(buf, sfx_sound(k), s["start"] + l)
    return buf

def make_bgm(total):
    buf = np.zeros(int((total + 1) * SR), np.float32); beat = 60 / 118
    ch = [(36, (60, 64, 67)), (33, (57, 60, 64)), (29, (53, 57, 60)), (31, (55, 59, 62))]
    for b in range(int((total + 1) / beat) + 1):
        root, arp = ch[(b // 4) % 4]; at = b * beat
        add(buf, tone(hz(root + 12), beat * .9, .5, 4, .5), at)
        for j in range(2): add(buf, tone(hz(arp[(b * 2 + j) % 3] + 12), beat, .22, 7, .2), at + j * beat / 2)
    return buf

def load_clip(path):
    with wave.open(path) as w: a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    idx = np.where(np.abs(a) > 0.015)[0]
    if len(idx): a = a[max(0, idx[0] - int(.03 * SR)): idx[-1] + int(.10 * SR)]
    k = int(.008 * SR); a = a.copy(); a[:k] *= np.linspace(0, 1, k); a[-k:] *= np.linspace(1, 0, k); return a

def tts_clips(tmp):
    items = [(si, li, ln[0]) for si, sc in enumerate(SCENES) for li, ln in enumerate(sc["lines"])]
    try: import edge_tts
    except ImportError: sys.exit("edge-tts belum terpasang: pip install edge-tts")
    async def run():
        try:
            vs = await edge_tts.list_voices()
            if not any(v.get("ShortName") == VOICE for v in vs): sys.exit(f"Suara {VOICE} tidak tersedia.")
        except SystemExit: raise
        except Exception: pass
        sem = asyncio.Semaphore(4)
        async def one(si, li, txt):
            p = os.path.join(tmp, f"c{si}_{li}.mp3"); err = None
            async with sem:
                for k in range(4):
                    try:
                        await edge_tts.Communicate(txt, VOICE, rate=RATE, pitch=PITCH).save(p)
                        if os.path.getsize(p) > 1000: return
                    except Exception as e: err = e
                    await asyncio.sleep(1.5 * (k + 1))
            raise RuntimeError(f"TTS gagal ({si},{li}): {err} - cek koneksi internet.")
        await asyncio.gather(*(one(*i) for i in items))
    asyncio.run(run()); out = {}
    for si, li, _ in items:
        mp3 = os.path.join(tmp, f"c{si}_{li}.mp3"); wav = mp3[:-4] + ".wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mp3, "-ar", str(SR), "-ac", "1", wav], check=True)
        out[(si, li)] = load_clip(wav)
    return out

def mix_audio(clips, path):
    total = TL[-1]["end"]; nar = np.zeros(int((total + 1) * SR), np.float32)
    for si, s in enumerate(TL):
        for li, l in enumerate(s["ls"]): add(nar, clips[(si, li)], s["start"] + l)
    nar /= max(0.01, float(np.abs(nar).max())) / 0.88
    m = nar + make_bgm(total) * BGM_VOL + make_sfx(total) * SFX_VOL
    pk = float(np.abs(m).max()); m = m / pk * 0.95 if pk > 0.95 else m
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((m[:int(total * SR)] * 32767).astype(np.int16).tobytes())

def render_video(wav, out, tmp):
    total = int(round(TL[-1]["end"] * FPS)); log = open(os.path.join(tmp, "ffmpeg.log"), "w")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", out]
    can_fork = "fork" in mp.get_all_start_methods()
    nw = WORKERS if can_fork else 1
    pool = mp.get_context("fork").Pool(nw) if nw > 1 else None; B = nw * 6
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log); t0 = time.time()
    try:
        for s in range(0, total, B):
            r = range(s, min(total, s + B))
            for b in (pool.map(render_frame, r, chunksize=2) if pool else map(render_frame, r)): pr.stdin.write(b)
            done = min(total, s + B); el = time.time() - t0
            print(f"\rRender {done}/{total} ({done * 100 // total}%) sisa ~{int(el / done * (total - done))}s   ", end="", flush=True)
        pr.stdin.close(); pr.wait(); print()
    finally:
        if pool: pool.close()
    if pr.returncode != 0:
        log.close(); sys.exit("FFmpeg gagal:\n" + open(os.path.join(tmp, "ffmpeg.log")).read())

def pick_out_dir():
    h = os.path.expanduser("~")
    for p in (h + "/storage/movies", h + "/storage/shared/Movies"):
        if os.path.isdir(p): return p
    return os.getcwd()

def main():
    global TL
    if not shutil.which("ffmpeg"): sys.exit("ffmpeg belum terpasang: pkg install ffmpeg")
    out = os.path.join(pick_out_dir(), OUT_NAME); tmp = tempfile.mkdtemp(prefix="vid_"); t0 = time.time()
    try:
        print("1/4 Membuat narasi (Edge-TTS)..."); clips = tts_clips(tmp)
        TL = build_timeline([[len(clips[(si, li)]) / SR for li in range(len(sc["lines"]))] for si, sc in enumerate(SCENES)])
        print(f"    Durasi video: {TL[-1]['end']:.1f} dtk" + ("  (>85 dtk: naikkan RATE)" if TL[-1]["end"] > 85 else ""))
        print("2/4 Menyiapkan aset..."); init_assets()
        for si in range(len(SCENES)): draw_scene(si, TL[si]["dur"])
        print("3/4 Mixing audio..."); wav = os.path.join(tmp, "mix.wav"); mix_audio(clips, wav)
        print(f"4/4 Render {W}x{H} @ {FPS} FPS ({WORKERS} proses)..."); render_video(wav, out, tmp)
        print(f"Selesai dalam {int(time.time() - t0)} dtk: {out}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

if __name__ == "__main__":
    main()