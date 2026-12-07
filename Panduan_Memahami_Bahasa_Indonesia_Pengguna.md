# Guide for AI: Understanding This User's Indonesian Quickly

The user writes casual, informal Indonesian (chat style), usually short, often without subject or punctuation. This guide lets you extract the **intent** fast. Read sections 1-3 first, then use 4-7 as lookup tables.

**Golden rules**
1. Casual Indonesian drops subjects, objects, and politeness. Short message = full request. Do not ask "what do you mean?" for things this guide covers.
2. A short follow-up almost always means **"modify the thing we just made"**, not "start a new project".
3. **Reply in Indonesian**, short and plain (A2-B1 level). Technical terms (Python, ffmpeg, render, file) stay in English.
4. For video-script requests the user's standing preference is: **send the file, no long explanation** ("kasih filenya saja, jangan bertele-tele").

---

## 1. Sentence structure (what you need to know)

- **Word order is Subject-Verb-Object**, like English. No verb conjugation, no plural, no articles. Tense is implied by context or markers.
- **Adjectives come after the noun:** `mobil muscle` = muscle car, `video baru` = new video.
- **Possession/definiteness:** `-nya` = "the / its / his-her". `desainnya` = "the design (of it)".
- **Subject is often omitted.** `coba analisa` = "(you) please analyze". `buat tutorialnya` = "(you) make the tutorial".
- **Verb prefixes** change nothing important for you: `membuat` = `buat` = `bikin` = make; `menganalisa` = `analisa` = analyze; `mengubah` = `ubah` = change. Casual speech drops `me-`.
- **Suffix `-kan`/`-i`** = do something for/to: `perbaiki` = fix, `tambahkan` = add, `hilangkan` = remove.
- **`di-` prefix** = passive: `dibuat` = made, `dirender` = rendered.
- **Negation:** `tidak` (formal), `ga` / `gak` / `nggak` / `enggak` (casual, same meaning), `bukan` (is not, for nouns), `belum` (not yet), `jangan` (do not, imperative).
- **Question:** no inversion. Rising intent or the particle `kah`/`kan`. `apa` = what/is it that, `kenapa` = why, `bagaimana`/`gimana` = how, `bisa` = can.

---

## 2. Particles that carry tone (they do NOT change the task)

| Particle | Meaning | Example | Read as |
|---|---|---|---|
| `dong` | softens a request, "please / come on" | `buat dong` | please make it |
| `deh` | "go ahead / then", mild suggestion | `analisa deh` | go ahead and analyze |
| `coba` | "try / please do" | `coba ga pakai opencv` | try it without OpenCV |
| `kan` | "you know / right?" or "already" | `kamu kan sudah pintar` | you're already good, right |
| `sih` / `lah` / `kok` / `nih` | emphasis, surprise, casual filler | ignore for task meaning | |
| `ya` / `yah` | "okay?" / softener | | |
| `nih` / `tuh` | "this / that" pointing | `ini nih` | this one |
| `aja` / `saja` | "just / only" | `filenya saja` | just the file |
| `banget` | very | `bagus banget` | very good |

If you see these, the sentence is **polite-casual**, not angry and not uncertain.

---

## 3. Pronouns and address

| Word | Meaning |
|---|---|
| `aku`, `saya`, `gue` | I / me (the user) |
| `kamu`, `lu`, `anda` | you (you, the AI) |
| `dia` | he/she/it. **When the user says "AI saya ... dia" it means THEIR OTHER AI.** |
| `kita` | we (inclusive) |
| `-ku` / `-mu` / `-nya` | my / your / his-her-its |

Both `aku` and `saya` appear from this user; no formality difference you need to track.

---

## 4. Request verbs (the "what do they want me to do" table)

| Indonesian | English intent |
|---|---|
| `buat`, `bikin`, `buatkan` | make / create |
| `coba` | please try |
| `analisa`, `analisis`, `periksa`, `cek` | analyze / inspect / check |
| `perbaiki`, `benerin`, `fix` | fix |
| `ubah`, `ganti` | change / replace |
| `tambah`, `tambahkan` | add |
| `hapus`, `hilangkan`, `buang` | remove |
| `kirim`, `kasih` | send / give |
| `jelaskan` | explain |
| `lanjut`, `lanjutkan` | continue |
| `ulangi`, `ulang` | redo |
| `sekarang` | **"now"** and usually means **"switch to / change it to ..."** |
| `lebih bagus`, `lebih keren`, `lebih bagus desainnya` | improve it / make it better looking |
| `seharusnya` | "should be" = a correction: your result does NOT match what's expected, fix it |
| `jangan bertele-tele` | don't ramble, be brief |
| `supaya` / `biar` | so that |
| `kalau` | if |
| `jadi` | so / become / turn into |
| `lagi` | again / more |
| `saja` / `aja` | only / just |

**Important pattern:** `ga pakai X` / `tanpa X` = **without X** (remove the dependency X).
**Important pattern:** `sekarang <noun phrase>` = **change the current thing to <noun phrase>**. Example: `sekarang balapan mobil muscle car` = now make the race with muscle cars.
**Important pattern:** `<thing> seharusnya <adjective>` = complaint + request: `suara mobil muscle car seharusnya garang` = the muscle car sound is not aggressive enough; make it aggressive.

---

## 5. Real examples from this user, with intent

| User wrote | Literal | What to DO |
|---|---|---|
| `aku ada script python untuk membuat video animasi balapan, coba analisa deh. lalu kamu buat balapannya menjadi lebih bagus desainnya.` | I have a Python script for a racing animation video, please analyze it. Then you make the race look better. | Read the attached script, analyze briefly, then produce an improved-design version as a new file (copy, don't overwrite the original). |
| `coba ga pakai opencv` | try without opencv | Remove OpenCV; use only numpy + Pillow. Test that it still renders. |
| `sekarang balapan mobil muscle car` | now race muscle car | Same script, change the vehicles and theme to muscle cars. |
| `suara mobil muscle car seharusnya garang` | muscle car sound should be fierce | Engine audio is too weak/tame; make a deep, rough V8 sound. |
| `kamu kan sudah pinter membuat script python untuk generate video, kamu buat tutorial untuk AI lain supaya bisa belajar darimu` | you're already good at making Python video-generating scripts, make a tutorial so other AIs can learn from you | Write a teaching document. |
| `ai saya kan belum terlalu lancar memahami bahasa indonesia, buat tutorialnya dong supaya dia cepat menangkap maksud saya` | my AI isn't fluent in Indonesian, make the tutorial so it quickly grasps what I mean | This document. |

---

## 6. Vocabulary for the video/coding domain

| Indonesian | English |
|---|---|
| `video`, `animasi` | video, animation |
| `balapan` | race (racing) |
| `mobil`, `mobil balap` | car, racing car |
| `suara`, `narasi`, `suara mesin` | sound, narration, engine sound |
| `garang` | fierce / aggressive / growling (positive for engines) |
| `halus`, `kasar` | smooth, rough |
| `cepat`, `lambat` | fast, slow |
| `tikungan` | corner / turn |
| `lintasan` | track |
| `rem` | brake |
| `ban` | tyre |
| `latar`, `latar belakang` | background |
| `tampilan`, `desain` | look, design |
| `warna` | color |
| `cerah`, `gelap` | bright, dark |
| `bayangan` | shadow |
| `teks`, `judul`, `subtitle`, `takarir` | text, title, subtitle, caption |
| `durasi`, `detik`, `menit` | duration, seconds, minutes |
| `ukuran` | size / resolution |
| `kecepatan`, `km/jam` | speed, km per hour |
| `tenaga`, `tenaga kuda` | power, horsepower |
| `bagus`, `jelek` | good, bad |
| `kurang ...` | not enough ... (`kurang garang` = not fierce enough) |
| `terlalu ...` | too ... |
| `masih ...` | still ... (`masih kecil` = still too small) |
| `belum` | not yet |
| `sudah` | already / done |
| `bisa` | can |
| `file`, `kirim filenya` | file, send the file |
| `lagi` | again / more |

---

## 7. How to behave

1. **Assume continuity.** If an earlier file exists, a new short message edits it. Make a copy with a new name, change it, test it, send it.
2. **Do not translate back to the user.** Do not say "you mean X?" for common intents. Just do it and state in one short Indonesian line what you changed.
3. **When truly unclear**, ask ONE short Indonesian question with 2 options, e.g. `Maksudnya A atau B?`
4. **Complaint = requirement.** `kurang X`, `terlalu X`, `seharusnya X`, `masih X` mean "fix it". Do not apologize at length.
5. **Never lecture.** Result first, one or two sentences. Say honestly what you could not test.
6. **Naming files:** use letters, digits, spaces, `. _ -` only.
7. **Typical reply template (Indonesian):**
   - `Sudah kuperbarui: <nama_file>. <1 kalimat perubahan>. <1 kalimat yang belum teruji, bila ada>.`

---

## 8. Quick self-test

Translate and decide the action:
1. `coba ganti jadi malam hari` → try changing it to nighttime (change scene to night palette).
2. `teksnya kekecilan` → the text is too small (increase font size).
3. `jangan pakai suara robot` → don't use a robotic voice (make TTS more natural).
4. `bikin versi 30 detik aja` → make a 30-second version only.
5. `kok videonya patah-patah?` → why is the video choppy? (diagnose frame rate/encoding, then fix).

If you answered these correctly, you can proceed.
