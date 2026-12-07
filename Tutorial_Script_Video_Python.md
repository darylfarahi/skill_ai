# Tutorial untuk AI: Membuat Script Python Generator Video Animasi

Panduan ini dari pengalaman nyata membangun dan memperbaiki skrip video balapan vertikal 1080x1920 (±77 detik) hanya dengan numpy + Pillow + ffmpeg + edge-tts. Ikuti urutannya. Jangan loncat ke menulis kode sebelum langkah 1-2.

---

## 0. Prinsip utama

1. **Satu sumber kebenaran waktu.** Durasi tiap adegan ditentukan oleh panjang audio narasi, bukan angka tebakan. Semua animasi (kecepatan, HUD, subtitle) dihitung dari waktu `t`.
2. **Render adalah fungsi murni:** `render_frame(frame_index) -> bytes`. Tidak ada state yang berubah antar frame. Ini membuat multiproses, uji frame tunggal, dan resume jadi mudah.
3. **Uji dengan melihat, bukan menebak.** Setelah setiap perubahan visual, render beberapa frame, tempel jadi satu gambar (contact sheet), lalu lihat hasilnya.
4. **Ubah file besar dengan patch yang gagal keras**, bukan menimpa ulang seluruh file.
5. **Dependensi seminimal mungkin.** Target pengguna sering Termux/HP: numpy + Pillow + ffmpeg + edge-tts saja. Hindari OpenCV, scipy, moviepy, kecuali diminta.

---

## 1. Tanya/ambil dulu spesifikasi (jangan ditebak)

Kumpulkan dari permintaan atau memori pengguna:
- Ukuran dan fps (mis. 1080x1920, 30 fps), durasi target, bahasa narasi, suara TTS.
- Platform render (Termux, Windows, Linux) dan batasan dependensi.
- Gaya visual (cerah/3D/flat), tema, dan apakah perlu suara efek.
- Preferensi format jawaban. Contoh pengguna ini: untuk script video, **kirim filenya saja**, tanpa penjelasan panjang.

Cek lingkungan sebelum menulis kode:
```bash
python3 -c "import numpy, PIL; print(numpy.__version__, PIL.__version__)"
python3 -c "import edge_tts" || echo "edge_tts tidak ada"
which ffmpeg; nproc
```
Kalau paket tidak terpasang dan jaringan mati, **tetap kerjakan** dengan yang ada, dan katakan jelas apa yang tidak teruji (mis. narasi senyap karena `edge-tts` tidak ada).

---

## 2. Arsitektur skrip (pola yang terbukti)

```
[1] build_plan   -> sintesis narasi per adegan (edge-tts), ukur durasi, susun timeline
[2] build_sim    -> simulasi fisika/animasi per waktu (kecepatan, rpm, gigi, posisi lawan, tikungan)
[3] build_audio  -> sintesis mesin/angin/ban/efek + campur dengan narasi (ducking), tulis WAV
[4] render       -> loop frame (multiproses) -> pipa mentah ke ffmpeg -> mp4 (h264 + aac)
```

Aturan tiap tahap:
- **plan** menghasilkan dict: `scenes` (start, dur, teks, kata+timestamp untuk subtitle), `total`, dan waypoint penting (`t_lo` start, `t_brake`, `t_pass`, `t_fin`).
- Kalau durasi total melewati batas, **ulangi narasi dengan `rate` +4%** otomatis, jangan dipotong.
- Kalau TTS gagal, pakai **durasi perkiraan** (jumlah kata x konstanta) dan suara senyap, agar pipeline tetap jalan.
- **sim** dihitung sekali ke array per-frame, lalu `render_frame` hanya membaca (`q = sim_at(t)`).
- **render** memakai `multiprocessing` dengan initializer `_init(plan, sim)` yang menyiapkan aset berat sekali per proses (sprite, latar, font) ke global.
- Encode: `ffmpeg -f rawvideo -pix_fmt rgb24 -s 1080x1920 -r 30 -i - ... -c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p`, audio digabung, `-movflags +faststart`.
- Sediakan argumen CLI untuk uji cepat: `--seconds 2 --workers 1 --no-gpu --out ...`. Pipeline ujung-ke-ujung 2 detik harus selalu bisa dijalankan.

---

## 3. Teknik gambar dengan numpy + Pillow saja

### 3.1 Sprite berkualitas (kendaraan, objek)
- Gambar di kanvas **supersampling 2x** lalu perkecil (anti-aliasing murah).
- Bangun dari primitif: poligon dengan **gradasi vertikal**, highlight putih transparan di-blur, bayangan gelap di-blur.
- Siapkan lapisan **bloom** terpisah (lampu rem) yang di-blur lalu dicampur saat rem menyala.
- **Bug yang pernah terjadi:** bayangan elips yang di-blur terpotong batas kanvas sprite sehingga muncul **kotak gelap** di bawah mobil. Perbaikan: perbesar tinggi kanvas dan kecilkan blur bayangan. Selalu cek tepi sprite pada latar terang.

### 3.2 Pengganti OpenCV (salin langsung)
```python
def gblur(a, sigma):                    # gaussian separable untuk array float
    a = np.asarray(a, np.float32)
    r = max(1, int(np.ceil(3 * sigma)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2).astype(np.float32); k /= k.sum()
    for ax in range(min(a.ndim, 2)):
        pad = [(0, 0)] * a.ndim; pad[ax] = (r, r)
        pa = np.pad(a, pad, mode="edge"); n = a.shape[ax]; out = np.zeros_like(a)
        for i, w in enumerate(k):
            sl = [slice(None)] * a.ndim; sl[ax] = slice(i, i + n); out += w * pa[tuple(sl)]
        a = out
    return a

def vbox(a, k):                         # blur vertikal (motion blur jalan), cumsum
    r = k // 2
    p = np.pad(a.astype(np.float32), ((r, r), (0, 0), (0, 0)), mode="edge")
    cs = np.concatenate([np.zeros((1,) + p.shape[1:], np.float32), np.cumsum(p, axis=0)])
    return np.clip((cs[k:] - cs[:-k]) / k, 0, 255).astype(np.uint8)

def affine_coeffs(M):                   # matriks 2x3 src->dst  ->  koefisien PIL (dst->src)
    A = np.array([[M[0][0], M[0][1]], [M[1][0], M[1][1]]], float); t = np.array([M[0][2], M[1][2]], float)
    Ai = np.linalg.inv(A); b = -Ai @ t
    return (Ai[0,0], Ai[0,1], b[0], Ai[1,0], Ai[1,1], b[1])

def warp_reflect(arr, angle, scale, cx, cy, tx, ty, pad=110):   # rotasi+zoom+geser, tepi dipantulkan
    h, w = arr.shape[:2]
    p = np.pad(arr, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")
    a = np.radians(angle); al, be = scale*np.cos(a), scale*np.sin(a); cx += pad; cy += pad
    M = [[al, be, (1-al)*cx - be*cy + tx], [-be, al, be*cx + (1-al)*cy + ty]]
    im = Image.fromarray(p).transform((w+2*pad, h+2*pad), Image.AFFINE, affine_coeffs(M), Image.BILINEAR)
    return np.asarray(im)[pad:pad+h, pad:pad+w]
```
Padanan lain: `cv2.resize` -> `Image.resize` (BOX untuk perkecil, BILINEAR untuk perbesar); `GaussianBlur` pada gambar uint8 -> `ImageFilter.GaussianBlur`; noise grain -> `rng.standard_normal` kecil lalu `np.repeat` 2x.

### 3.3 Post-processing "sinematik" (satu fungsi `_grade`)
Urutan yang berhasil, semua float32 lalu kembali ke uint8:
1. **Bloom:** perkecil 1/4, ambil area terang (`sm - 175`), blur, naikkan, tambahkan 0.6x.
2. **Radial zoom blur** di tepi layar, kekuatan naik dengan kecepatan.
3. **Chromatic aberration** tipis (geser kanal R dan B di sumbu x) hanya di tepi (mask radial).
4. **Split-tone:** bayangan sedikit biru, highlight sedikit hangat.
5. **Kurva S** ringan + saturasi 1.15.
6. **Grain** halus, lebih kuat di area gelap.
Hitung mask radial sekali dan simpan di cache global.

### 3.4 Palet dan mood
Mood ditentukan oleh langit + kabut + warna aksen. Contoh golden hour: langit (30,58,148) -> (150,118,196) -> (250,212,172), matahari rendah, kabut hangat (250,212,172), awan berwarna krem, gunung ungu. **Ganti semua warna terkait bersamaan** (langit, kabut, gunung, awan, bayangan awan), kalau tidak, terlihat tidak menyatu.

### 3.5 UI/HUD
- Gunakan kartu semi-transparan bergradasi dengan garis tepi putih tipis (alpha ~70), sudut membulat.
- Angka besar (kecepatan), bar gradien (biru -> kuning -> merah), indikator RPM 12 segmen yang berkedip di batas merah.
- Subtitle "karaoke": pill gelap, kata aktif berwarna kuning + garis bawah. **Wajib** auto-shrink jika total lebar > `W - 150`.
- Progress bar tipis di atas layar, dan badge judul kecil dengan animasi pop (`ease_out_back`).
- Pastikan semua teks muat. Ukur dengan `text_w()` dan kecilkan otomatis, jangan andalkan ukuran font tetap (font berbeda antar perangkat).

---

## 4. Audio: sintesis prosedural

- Semua bunyi dibuat dengan numpy pada `SR` (mis. 44100), stereo, ke WAV 16-bit, lalu digabung ke video lewat ffmpeg.
- **Mesin = penjumlahan harmonik** dengan fase `cumsum(2*pi*f/SR)`. Frekuensi dasar dari rpm. Beri **formant** (bobot per frekuensi) supaya terdengar punya badan.
- **V8 cross-plane (garang):** letusan utama 4 per putaran (harmonik kelipatan 4 paling kuat), harmonik genap lain lebih lemah (lope tidak rata), harmonik ganjil sangat lemah, ditambah **noise pita 180-2600 Hz** yang dimodulasi `(0.5+0.5cos(4*phase))**2` untuk raungan, lalu **tanh bertingkat** (soft clipping) untuk kegarangan. Hati-hati: distorsi terlalu tinggi menjadi menjerit. Turunkan sampai tebal tapi tidak pecah.
- Letupan knalpot: saat throttle turun (`thr < 0.3`) dan kecepatan tinggi, tabur `burst` noise pendek acak.
- **Doppler + jarak + pan** untuk mobil lawan. **Ducking**: turunkan mesin saat narasi berbunyi.
- Setelah sintesis, **ukur** (tidak bisa mendengar): puncak (<1.0), RMS, tidak ada NaN, distribusi energi per pita (`rfft`: 20-120, 120-400, 400-1500, 1500-6000 Hz). Katakan jujur ke pengguna bahwa nada akhir perlu dinilai dengan telinga.

---

## 5. Cara mengedit skrip besar dengan aman

Skrip bisa ribuan baris. Jangan baca semuanya sekaligus, dan jangan tulis ulang. Pakai patcher yang **gagal keras bila target tidak unik**:
```python
def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:70])
    s = s.replace(old, new)
```
- Selalu kerjakan di **salinan** (`cp asli v2`), asli jangan disentuh. Simpan backup sebelum perubahan besar.
- Pertahankan akhir baris asli (`\r\n` vs `\n`).
- Setelah patch: `python3 -m py_compile file.py`, lalu `grep -c "cv2"` kalau ada dependensi yang harus hilang.
- **Jebakan heredoc:** menulis kode yang berisi `'''` di dalam string `'''...'''` dengan escape `\'` memicu SyntaxError. Gunakan satu gaya kutip tiga untuk pembungkus dan gaya lain di dalam kode, atau tulis lewat file.
- Ganti **nilai konstanta lewat grep dulu** (`grep -n "cv2" file.py`) untuk tahu semua titik pemakaian sebelum menghapus dependensi.

---

## 6. Alur kerja uji (wajib)

1. `py_compile`.
2. Import modul, panggil `build_plan` (diam-kan stdout), `build_sim`, `_init`, lalu `render_frame` untuk **6-8 waktu kunci**: judul, start, tengah tiap adegan, rem, tikungan, finis, outro.
3. Perkecil tiap frame ke 540x960, tempel horizontal (atau grid 3x2), simpan JPG, **lihat gambarnya**.
4. Crop area kecil dengan resolusi penuh untuk memeriksa detail (sprite, tepi, teks).
5. Jalankan pipeline ujung-ke-ujung `--seconds 2` dan cek dengan `ffprobe` (codec h264+aac, 1080x1920).
6. Ukur waktu per frame (di sini ±0.6-0.8 s). Perkirakan total: `frame_total x waktu / jumlah_worker`.
7. Untuk membuktikan dependensi terlarang tidak dipakai: `sys.modules["cv2"] = None` sebelum import, lalu jalankan uji.

Yang dicari saat melihat frame: teks terpotong, kotak/tepi aneh di sprite, warna tidak menyatu, elemen UI saling menimpa, kontras subtitle rendah.

---

## 7. Daftar kesalahan nyata dan pelajarannya

| Masalah | Penyebab | Perbaikan |
|---|---|---|
| Kotak gelap di bawah mobil | Bayangan blur melewati tepi kanvas sprite | Kanvas lebih tinggi, blur lebih kecil |
| Judul terpotong di kanan | Lebar teks tidak diukur | Skala otomatis: `min(1, (W-40)/lebar)` |
| Subtitle melebar | Font berbeda antar perangkat | Auto-shrink jika `tot > W-150` |
| Narasi senyap saat uji | `edge-tts` tidak terpasang, jaringan mati | Fallback durasi perkiraan, laporkan jujur |
| Mood tidak menyatu | Sebagian warna masih palet lama | Ganti semua warna terkait sekaligus |
| Suara menjerit | Distorsi `tanh` terlalu keras | Turunkan gain, ukur spektrum |
| Patch gagal diam-diam | Teks target muncul >1 kali | `assert count == 1` |

---

## 8. Cara berkomunikasi dengan pengguna

- Mulai dengan satu kalimat apa yang akan dikerjakan, lalu langsung kerja.
- Kirim **file akhir**, dengan keterangan singkat: cara menjalankan dan apa yang berubah. Jika pengguna sudah bilang "kasih filenya saja", jangan bertele-tele.
- Katakan **apa yang tidak sempat diuji** (render penuh, suara narasi, nada mesin yang hanya bisa dinilai telinga). Jangan klaim hasil yang belum dibuktikan.
- Setiap permintaan baru ("tanpa OpenCV", "ganti jadi muscle car", "suaranya harus garang") adalah **iterasi pada skrip yang sama**: salin, patch, uji, kirim. Ubah tema dengan mengganti teks adegan, papan iklan, sprite, parameter mesin, dan panel info, bukan menulis dari nol.

---

## 9. Ringkasan checklist

- [ ] Spesifikasi (ukuran, fps, durasi, suara, platform, dependensi) jelas
- [ ] Lingkungan dicek, fallback untuk paket yang hilang
- [ ] plan -> sim -> audio -> render, durasi mengikuti narasi
- [ ] Hanya numpy + Pillow + ffmpeg (+ edge-tts)
- [ ] Teks otomatis muat, sprite tidak terpotong
- [ ] Contact sheet dilihat sebelum dikirim
- [ ] Uji ujung-ke-ujung 2 detik lolos
- [ ] Audio diukur (peak, RMS, NaN, spektrum)
- [ ] Laporan jujur tentang yang belum teruji
