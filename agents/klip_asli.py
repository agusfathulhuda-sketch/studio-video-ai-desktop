"""Klip video ASLI milik pengguna di dalam Film 3D: film berpindah antara animasi dan rekaman asli.

Satu adegan film bisa memutar potongan klip unggahan pengguna (rekaman produk, cara pakai, testimoni) sebagai ganti
animasi. Modul ini:
  - memeriksa berkas video unggahan (baca) dan membuat lembar cuplikannya untuk dilihat Claude (lembar);
  - menyiapkan klip sebuah adegan dari potongan video itu (render). Bentuk keluarannya sama dengan
    blender_agent.render(), jadi sutradara memakainya lewat jalur yang sama dengan adegan animasi;
  - mengambil suara asli potongan itu (suara) untuk klip yang diputar dengan suaranya sendiri.

Isi gambar video TIDAK diubah: tidak dicerminkan, tidak diwarnai ulang, tidak ditarik. Yang dilakukan hanya:
menegakkan menurut tanda rotasi kamera, menyesuaikan ke ukuran film ("utuh": seluruh gambar tampil, sisa layar diisi
bayangan kabur video itu sendiri; "penuh": memenuhi layar, tepinya terpotong), menyamakan ke 24 fps, dan mengubah
rekaman HDR (iPhone/Android baru) ke warna layar biasa supaya tidak tampak pucat.

Hanya butuh ffmpeg (ffprobe tidak ikut di paket aplikasi).
"""
import array
import io
import json
import math
import re
import shutil
import subprocess
import time
from pathlib import Path

from config import FFMPEG

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
MAKS = 6                 # klip terbanyak per film
MIN_DETIK = 1.5          # klip lebih pendek dari ini tidak berguna untuk satu adegan
RATE = 24000             # suara film: PCM 16-bit mono 24 kHz (sama dengan suara narator)
RMS_SUARA = 4200         # kekerasan suara asli klip disamakan ke kisaran suara narator (terukur ±-18 dBFS)
LAJU_MIN = 0.5           # klip yang lebih pendek dari adegannya diperlambat paling jauh sampai setengah kecepatan
# tulisan pilihan di formulir (pendek supaya muat di kotak pilihannya; penjelasan panjangnya ada di bawah formulir)
SUARA = {"narator": "Narator bicara di atasnya",       # suara video dimatikan
         "asli": "Pakai suara asli video"}              # narator diam selama klip ini
TAMPILAN = {"utuh": "Utuh (sisa layar dikaburkan)",     # seluruh gambar tampil
            "penuh": "Penuhi layar (tepi terpotong)"}


def _run(args: list, timeout: float = 600, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run([FFMPEG, "-hide_banner", *[str(a) for a in args]], capture_output=True, timeout=timeout,
                          creationflags=NO_WINDOW, **({} if binary else {"text": True, "encoding": "utf-8",
                                                                         "errors": "replace"}))


# ------------------------------------------------------------------ memeriksa berkas
def baca(path) -> dict:
    """Keterangan sebuah berkas video: {durasi (detik), w, h (ukuran TAMPIL, sudah ditegakkan), fps, audio, hdr}.
    ValueError (pesan untuk pengguna) kalau berkasnya bukan video yang bisa dipakai."""
    path = Path(path)
    try:
        text = _run(["-i", path], timeout=120).stderr
    except (OSError, subprocess.SubprocessError):
        raise ValueError("berkas video tidak bisa dibaca") from None
    lines = [ln for ln in text.splitlines() if re.search(r"Stream #\d+:\d+.*?: Video:", ln) and "attached pic" not in ln]
    if not lines:
        raise ValueError("berkas ini tidak berisi gambar video (atau formatnya tidak dikenali)")
    line = lines[0]
    m = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", text)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
    if dur <= 0:   # wadah tanpa keterangan durasi: hitung dari paketnya (cepat, tanpa membuka gambarnya)
        try:
            tail = _run(["-i", path, "-map", "0:V:0", "-c", "copy", "-f", "null", "-"], timeout=300).stderr
            hit = re.findall(r"time=(\d+):(\d\d):(\d\d(?:\.\d+)?)", tail)
            dur = int(hit[-1][0]) * 3600 + int(hit[-1][1]) * 60 + float(hit[-1][2]) if hit else 0.0
        except (OSError, subprocess.SubprocessError):
            dur = 0.0
    if dur < MIN_DETIK:
        raise ValueError(f"videonya terlalu pendek (minimal {MIN_DETIK:g} detik)".replace(".", ","))
    hdr = bool(re.search(r"smpte2084|arib-std-b67", line))
    try:   # satu gambar pertama: memastikan videonya benar-benar bisa dibuka + ukuran tampilnya (rotasi kamera ikut)
        png = _run(["-v", "error", "-i", path, "-map", "0:V:0", "-frames:v", "1", "-vf", "scale=iw*sar:ih,setsar=1",
                    "-f", "image2pipe", "-vcodec", "png", "-"], timeout=180, binary=True).stdout
        from PIL import Image
        w, h = Image.open(io.BytesIO(png)).size
    except Exception:  # noqa: BLE001 - rusak / codec tidak dikenal
        raise ValueError("gambar videonya tidak bisa dibuka (berkas rusak atau jenis videonya tidak didukung)") from None
    if min(w, h) < 120:
        raise ValueError("ukuran videonya terlalu kecil")
    f = re.search(r"([\d.]+) fps", line)
    return {"durasi": round(dur, 2), "w": int(w), "h": int(h), "fps": round(float(f[1]), 2) if f else 0.0,
            "audio": bool(re.search(r"Stream #\d+:\d+.*?: Audio:", text)), "hdr": hdr}


# ------------------------------------------------------------------ penyesuaian gambar
def _warna(hdr: bool) -> str:
    """Rekaman HDR (HLG / PQ) -> warna layar biasa (bt709). Video biasa tidak disentuh."""
    if not hdr:
        return ""
    return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")


def _pas(w: int, h: int, sw: int, sh: int, tampilan: str, hdr: bool = False) -> str:
    """Rangkaian filter: gambar sumber (sw x sh) -> tepat w x h. Tidak pernah menarik (mengubah perbandingan) gambar."""
    head = "scale=iw*sar:ih,setsar=1,"
    if hdr:   # pengubahan warna HDR berat: kecilkan dulu sampai sebesar yang nanti dipakai
        head += f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=bicubic,"
    head += _warna(hdr)
    beda = abs((sw / sh) / (w / h) - 1.0)
    if tampilan == "penuh" or beda < 0.015:
        return head + f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"
    bw, bh = max(2, w // 8 * 2), max(2, h // 8 * 2)
    return (head + "split[a][b];"
            f"[a]scale={bw}:{bh}:force_original_aspect_ratio=increase:flags=bilinear,crop={bw}:{bh},"
            f"gblur=sigma=14,scale={w}:{h}:flags=bilinear,lutyuv=y=val*0.55[bg];"
            f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")


def _gambar(src: Path, t: float, w: int, h: int, info: dict, tampilan: str = "utuh"):
    """Satu gambar klip pada detik t, sudah disesuaikan ke w x h (PIL.Image)."""
    from PIL import Image
    t = min(max(t, 0.0), max(float(info["durasi"]) - 0.15, 0.0))
    r = _run(["-v", "error", "-ss", f"{t:.3f}", "-i", src, "-map", "0:V:0", "-frames:v", "1",
              "-vf", _pas(w, h, info["w"], info["h"], tampilan, info.get("hdr")), "-f", "image2pipe", "-vcodec", "png",
              "-"], timeout=180, binary=True)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(f"gambar klip {src.name} pada detik {t:.1f} tidak bisa diambil: "
                           f"{r.stderr.decode('utf-8', 'replace')[-300:]}")
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def _huruf(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "segoeuib.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def lembar(path, info: dict, out, label: str = "") -> Path:
    """Lembar cuplikan klip untuk dilihat Claude: 6-10 gambar berurutan, masing-masing diberi detiknya."""
    from PIL import Image, ImageDraw
    path, out = Path(path), Path(out)
    dur = float(info["durasi"])
    n = 6 if dur < 12 else (8 if dur < 40 else 10)
    k = 360 / max(info["w"], info["h"])
    tw, th = max(2, int(info["w"] * k / 2) * 2), max(2, int(info["h"] * k / 2) * 2)
    cols = min(range(1, n + 1), key=lambda c: abs(c * tw - math.ceil(n / c) * th))
    rows, gap, top = math.ceil(n / cols), 6, 40
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * gap, top + rows * th + (rows + 1) * gap), (18, 20, 26))
    draw = ImageDraw.Draw(sheet, "RGBA")
    draw.text((gap + 2, 8), f"{label}  ·  {dur:.1f} s  ·  {info['w']}x{info['h']}".strip(" ·"), fill=(235, 238, 245),
              font=_huruf(22))
    small = _huruf(20)
    for i in range(n):
        t = dur * (i + 0.5) / n
        tile = _gambar(path, t, tw, th, info)
        x, y = gap + (i % cols) * (tw + gap), top + gap + (i // cols) * (th + gap)
        sheet.paste(tile, (x, y))
        text = f"{t:.1f} s"
        draw.rounded_rectangle((x + 6, y + 6, x + 18 + draw.textlength(text, font=small), y + 34), 6, fill=(10, 12, 18, 215))
        draw.text((x + 12, y + 9), text, fill=(255, 255, 255, 255), font=small)
    sheet.save(out, "JPEG", quality=86)
    return out


# ------------------------------------------------------------------ potongan untuk satu adegan
def rencana(klip: dict, dur: float) -> dict:
    """Bagian klip yang diputar untuk adegan sepanjang `dur` detik.

    klip = {"id", "durasi_klip", "dari", ...}. Mengembalikan {"dari", "laju", "tahan", "kurang", "catatan"}:
    laju < 1 = diperlambat; tahan = detik gambar terakhir ditahan; kurang = bagian adegan (0..1) yang tidak tertutup
    klip pada kecepatan asli; catatan = kalimat untuk pengguna ("" kalau klipnya cukup)."""
    total = max(float(klip.get("durasi_klip") or 0.0), 0.1)
    dari = min(max(float(klip.get("dari") or 0.0), 0.0), max(total - 0.2, 0.0))
    laju, tahan, kurang, catatan = 1.0, 0.0, 0.0, ""
    if total - dari < dur - 0.08:
        if total >= dur - 0.08:   # klipnya cukup panjang: mulai lebih awal supaya tidak habis di tengah adegan
            awal = max(0.0, total - dur)
            catatan = (f"klip {klip.get('id')} diputar mulai detik {awal:.1f} (bukan {dari:.1f}) supaya cukup untuk adegan "
                       f"{dur:.1f} dtk")
            dari = awal
        else:
            kurang = 1.0 - total / dur
            dari, laju = 0.0, max(LAJU_MIN, total / dur)
            tahan = max(0.0, dur - total / laju)
            catatan = (f"klip {klip.get('id')} hanya {total:.1f} dtk, adegan ini {dur:.1f} dtk: klip diperlambat jadi "
                       f"{laju:.2f}x".replace(".", ",") +
                       (f" dan gambar terakhirnya ditahan {tahan:.1f} dtk".replace(".", ",") if tahan > 0.1 else "") +
                       ". Lewat Tata ulang: pendekkan narasi adegan ini atau pakai klip lain.")
    return {"dari": round(dari, 3), "laju": round(laju, 4), "tahan": round(tahan, 3), "kurang": round(kurang, 3),
            "catatan": catatan}


def _laporan(scene: dict, plan: dict, perkiraan: bool) -> dict:
    """Laporan pemeriksaan adegan klip (bentuk yang sama dengan laporan mesin 3D)."""
    rep = {"figuran": [], "peringatan": [], "serius": [], "shot": [],
           "klip": {"id": scene["klip_asli"].get("id"), **{k: plan[k] for k in ("dari", "laju", "tahan")}}}
    if plan["catatan"]:
        # saat rencana masih bisa dikoreksi (cuplikan), klip yang jauh lebih pendek dari narasinya = masalah serius
        if perkiraan and plan["kurang"] > 0.2:
            k = scene["klip_asli"]
            rep["serius"].append(
                f"klip {k.get('id')} terlalu pendek untuk adegan ini: narasinya butuh ±{scene['durasi']:.0f} dtk, klipnya "
                f"hanya {float(k.get('durasi_klip') or 0):.0f} dtk. Pendekkan narasi adegan ini (±1,6 kata per detik "
                "klip), pakai klip lain, atau jadikan adegan animasi.")
        else:
            rep["peringatan"].append(plan["catatan"])
    return rep


def render(scene: dict, out_dir: Path, preview: bool = False, progress=None, log=print,
           stills: list[int] | None = None, audit: bool = False) -> dict:
    """Klip satu adegan dari potongan video asli. Tanda tangan & keluarannya sama dengan blender_agent.render():
    stills=[frame, ...] = hanya gambar diam (cuplikan pemeriksaan); audit=True = hanya laporan pemeriksaan."""
    k = scene["klip_asli"]
    src = Path(str(k.get("berkas") or ""))
    if not src.is_file():
        raise RuntimeError(f"Berkas klip {k.get('id')} tidak ditemukan ({src}). Klip itu diunggah saat film dibuat; "
                           "kalau folder filmnya dipindah, kembalikan berkasnya ke folder aset film.")
    fps = int(scene.get("fps", 24))
    w, h = scene.get("resolusi", [1080, 1920])
    dur = float(scene["durasi"])
    info = {"durasi": float(k.get("durasi_klip") or 0.0), "w": int(k.get("w") or w), "h": int(k.get("h") or h),
            "hdr": bool(k.get("hdr"))}
    plan = rencana(k, dur)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "scene.json").write_text(json.dumps(scene, ensure_ascii=False, indent=1), encoding="utf-8")
    report = _laporan(scene, plan, perkiraan=bool(stills))
    (out_dir / "laporan.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    t0 = time.time()
    if audit:
        return {"report": report, "seconds": 0.0}
    frames = out_dir / "frames"
    shutil.rmtree(frames, ignore_errors=True)
    tampilan = k.get("tampilan") if k.get("tampilan") in TAMPILAN else "utuh"
    if stills:
        frames.mkdir(parents=True, exist_ok=True)
        if preview:
            w, h = w // 2, h // 2
        pngs = []
        for f in stills:
            t = plan["dari"] + (max(int(f), 1) - 1) / fps * plan["laju"]
            img = _gambar(src, t, w, h, info, tampilan)
            p = frames / f"f_{int(f):04d}.png"
            img.save(p, "PNG")
            pngs.append(p)
        seconds = time.time() - t0
        return {"images": pngs, "frames": len(pngs), "seconds": seconds, "per_frame": seconds / max(len(pngs), 1),
                "report": report}
    if preview:
        w, h = w // 2, h // 2
    n = max(1, round(dur * fps))
    mp4 = out_dir / f"{scene.get('id', 'adegan')}.mp4"
    tmp = mp4.with_name(mp4.stem + ".tmp.mp4")
    vf = (f"setpts=(PTS-STARTPTS)/{plan['laju']:.4f}," + _pas(w, h, info["w"], info["h"], tampilan, info["hdr"]) +
          f",fps={fps},tpad=stop_mode=clone:stop_duration={plan['tahan'] + 2.0:.2f},format=yuv420p")
    cmd = [FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
           "-ss", f"{plan['dari']:.3f}", "-t", f"{dur * plan['laju'] + 0.5:.3f}", "-i", str(src), "-map", "0:V:0", "-an",
           "-vf", vf, "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
           "-movflags", "+faststart", str(tmp)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    try:
        for line in proc.stdout:
            m = re.match(r"frame=\s*(\d+)", line)
            if m and progress:
                progress(min(int(m[1]), n), n)
        err = proc.stderr.read()
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    if rc != 0 or not tmp.exists() or tmp.stat().st_size < 1000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Klip video asli {k.get('id')} gagal disiapkan:\n{(err or '')[-1200:]}")
    tmp.replace(mp4)
    if progress:
        progress(n, n)
    seconds = time.time() - t0
    return {"video": mp4, "frames": n, "seconds": seconds, "per_frame": seconds / n, "report": report}


# ------------------------------------------------------------------ suara asli
def senyap(dur: float) -> bytes:
    return b"\x00\x00" * max(0, round(dur * RATE))


def suara(klip: dict, dari: float, dur: float) -> bytes:
    """Suara asli potongan klip (PCM 16-bit mono 24 kHz, tepat `dur` detik). Kekerasannya disamakan ke kisaran suara
    narator supaya tidak melompat keras/pelan saat film berpindah. Klip tanpa suara -> senyap."""
    want = max(0, round(dur * RATE))
    if not klip.get("audio"):
        return senyap(dur)
    r = _run(["-v", "error", "-ss", f"{max(dari, 0.0):.3f}", "-t", f"{dur:.3f}", "-i", klip["berkas"], "-map", "0:a:0",
              "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], timeout=600, binary=True)
    if r.returncode != 0:
        raise RuntimeError(f"Suara klip {klip.get('id')} tidak bisa diambil: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    a = array.array("h")
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    loud = [x for x in a if abs(x) > 300]
    if len(loud) > RATE // 10:
        rms = math.sqrt(sum(x * x for x in loud) / len(loud))
        peak = max(abs(x) for x in a) or 1
        gain = min(max(RMS_SUARA / max(rms, 1.0), 0.3), 6.0, 30000 / peak)
        if abs(gain - 1.0) > 0.05:
            a = array.array("h", (max(-32768, min(32767, int(x * gain))) for x in a))
    pcm = a.tobytes()[:want * 2]
    return pcm + b"\x00" * (want * 2 - len(pcm))
