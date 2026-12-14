"""TEKS DI LAYAR untuk film 3D: balon kata, label, kartu angka, dan pita judul — digambar FFmpeg (berkas ASS) di atas
video hasil Blender pada ukuran video akhir, jadi tetap tajam dan bisa diubah TANPA merender ulang adegannya.

Butir teks (ditulis sutradara di tiap adegan, waktu = pecahan 0..1 panjang adegan):
    {"jenis": "balon" | "label" | "kartu" | "pita", "teks": "...", "sub": "...", "ikut": "<id tokoh/benda>",
     "mulai": 0.2, "selesai": 0.7}
  balon  balon kata di atas kepala tokoh `ikut`
  label  papan nama yang menunjuk benda/tokoh `ikut` (+ `sub` satu keterangan pendek)
  kartu  angka/istilah besar di tengah layar, gambar di belakangnya diredupkan (+ `sub`)
  pita   judul / penawaran / ajakan di bagian atas layar (+ `sub`)
Titik tempel (jangkar.json dari mesin 3D): posisi layar kepala tokoh & puncak benda tiap 2 frame.
"""
import json
import math
import subprocess
from pathlib import Path

from PIL import ImageFont

FONT_FILE = Path(r"C:\Windows\Fonts\arialbd.ttf")
FONT_NAME = "Arial"
EM = 1.117            # ukuran huruf ASS = tinggi baris -> em Pillow = ukuran / 1,117 (Arial)
FPS = 24
KINDS = ("balon", "label", "kartu", "pita")
MAX_CHARS = {"balon": 70, "label": 28, "kartu": 16, "pita": 44}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Bentuk,{font},20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: Huruf,{font},40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _bgr(hex_):
    h = hex_.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def _ts(t):
    """Waktu ASS (perseratus detik, dibulatkan KE BAWAH supaya tiap frame tepat memakai butirnya sendiri)."""
    cs = int(max(0.0, t) * 100 + 1e-6)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _width(text, size):
    try:
        return ImageFont.truetype(str(FONT_FILE), max(4, int(round(size / EM)))).getlength(text)
    except OSError:
        return 0.56 * size * len(text)


def _wrap(text, size, max_w):
    lines, cur = [], ""
    for word in text.split():
        cand = (cur + " " + word).strip()
        if cur and _width(cand, size) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    return lines + [cur] if cur else lines


def _fit(text, size, max_w, floor=0.5):
    """Perkecil huruf sampai teks muat dalam max_w (paling kecil `floor` x ukuran awal)."""
    s = size
    while _width(text, s) > max_w and s > size * floor:
        s *= 0.94
    return s


def _rrect(w, h, r):
    r = min(r, w / 2, h / 2)
    k = r * 0.5523
    f = lambda *v: " ".join(str(int(round(x))) for x in v)   # noqa: E731
    return (f"m {f(r, 0)} l {f(w - r, 0)} b {f(w - r + k, 0, w, r - k, w, r)} l {f(w, h - r)} "
            f"b {f(w, h - r + k, w - r + k, h, w - r, h)} l {f(r, h)} b {f(r - k, h, 0, h - r + k, 0, h - r)} "
            f"l {f(0, r)} b {f(0, r - k, r - k, 0, r, 0)}")


def _clean(text, limit):
    """Teks satu baris yang aman untuk ASS (tanpa kurung kurawal/garis miring terbalik/baris baru)."""
    t = " ".join(str(text or "").replace("{", "(").replace("}", ")").replace("\\", "/").split())
    return t[:limit].rstrip()


def clean_items(items, ids=None) -> list[dict]:
    """Rapikan butir teks tulisan sutradara: jenis dikenal, teks tidak kosong, waktu 0..1 dan cukup lama terbaca,
    `ikut` hanya id yang ada di adegan (balon/label tanpa `ikut` yang sah dibuang)."""
    out = []
    for it in items or []:
        if not isinstance(it, dict) or it.get("jenis") not in KINDS:
            continue
        kind = it["jenis"]
        text = _clean(it.get("teks"), MAX_CHARS[kind])
        if not text:
            continue
        try:
            a, b = float(it.get("mulai") or 0.0), float(it.get("selesai") if it.get("selesai") is not None else 1.0)
        except (TypeError, ValueError):
            a, b = 0.0, 1.0
        a = min(max(a, 0.0), 0.9)
        b = min(max(b, a + 0.2), 1.0)
        ikut = str(it.get("ikut") or "").strip()
        if kind in ("balon", "label"):
            if not ikut or (ids is not None and ikut not in ids):
                continue
        else:
            ikut = ""
        out.append({"jenis": kind, "teks": text, "sub": _clean(it.get("sub"), 60) if kind != "balon" else "",
                    "ikut": ikut, "mulai": round(a, 3), "selesai": round(b, 3)})
    return out


class Sheet:
    def __init__(self, w, h):
        self.w, self.h, self.rows = w, h, []

    def shape(self, layer, t0, t1, x, y, path, color, alpha=0, fx=""):
        self.rows.append(f"Dialogue: {layer},{_ts(t0)},{_ts(t1)},Bentuk,,0,0,0,,{{\\an7\\pos({int(x)},{int(y)})"
                         f"\\1c{_bgr(color)}\\1a&H{min(255, max(0, int(alpha))):02X}&{fx}\\p1}}{path}{{\\p0}}")

    def text(self, layer, t0, t1, x, y, lines, size, color, fx="", alpha=0):
        body = "\\N".join(lines)
        self.rows.append(f"Dialogue: {layer},{_ts(t0)},{_ts(t1)},Huruf,,0,0,0,,{{\\an5\\pos({int(x)},{int(y)})"
                         f"\\fs{int(size)}\\1c{_bgr(color)}\\alpha&H{min(255, max(0, int(alpha))):02X}&{fx}}}{body}")

    def box(self, layer, t0, t1, cx, cy, lines, size, fill, ink, pad, radius, tail=None, fade=0.0):
        """Kotak bersudut bulat berisi teks, berpusat di (cx, cy); tail = titik (x, y) yang ditunjuk ekornya.
        fade 0..1 = seberapa tembus pandang (untuk muncul/menghilang halus)."""
        al = int(255 * fade)
        lh = size * 1.08
        bw = max(_width(ln, size) for ln in lines) + 2 * pad[0]
        bh = lh * len(lines) + 2 * pad[1]
        x0, y0 = cx - bw / 2, cy - bh / 2
        self.shape(layer, t0, t1, x0 + 5, y0 + 7, _rrect(bw, bh, radius), "#000000", 0xB8 + (255 - 0xB8) * fade)
        if tail:
            tx, ty = tail
            bx = min(max(tx, x0 + radius + 18), x0 + bw - radius - 18)
            by = y0 + bh - 2 if ty > cy else y0 + 2
            tri = f"m {int(bx - 16)} {int(by)} l {int(bx + 16)} {int(by)} l {int(tx)} {int(ty)}"
            self.shape(layer + 1, t0, t1, 0, 0, tri, fill, al)
        self.shape(layer + 1, t0, t1, x0, y0, _rrect(bw, bh, radius), fill, al)
        self.text(layer + 2, t0, t1, cx, cy, lines, size, ink, alpha=al)

    def dump(self):
        return HEAD.format(w=self.w, h=self.h, font=FONT_NAME) + "\n".join(self.rows) + "\n"


# ------------------------------------------------------------------ titik tempel
def _track(jangkar, key, nframes):
    """Posisi layar titik tempel `key` untuk tiap frame 1..nframes: [(x, y) | None]. Disisipkan di antara frame
    yang dicatat, lalu dihaluskan (kepala yang naik-turun saat berjalan tidak membuat balon ikut berguncang);
    lompatan besar = pergantian shot kamera: tidak dihaluskan melewatinya."""
    frames = (jangkar or {}).get("frame") or {}
    pts = {}
    for f, row in frames.items():
        v = (row or {}).get(key)
        if v and len(v) >= 3 and v[2] > 0.05:
            pts[int(f)] = (float(v[0]), float(v[1]))
    if not pts:
        return [None] * nframes
    known = sorted(pts)
    raw = []
    for f in range(1, nframes + 1):
        lo = max((k for k in known if k <= f), default=None)
        hi = min((k for k in known if k >= f), default=None)
        if lo is None or hi is None:
            near = lo if hi is None else hi
            raw.append(pts[near] if abs(near - f) <= 3 else None)
        elif hi == lo:
            raw.append(pts[lo])
        elif hi - lo > 4 or math.hypot(pts[hi][0] - pts[lo][0], pts[hi][1] - pts[lo][1]) > 0.12:
            raw.append(pts[lo] if f - lo <= hi - f else pts[hi])     # celah / pergantian shot: tidak disisipkan
        else:
            u = (f - lo) / (hi - lo)
            raw.append((pts[lo][0] + (pts[hi][0] - pts[lo][0]) * u, pts[lo][1] + (pts[hi][1] - pts[lo][1]) * u))
    out = []
    for i, p in enumerate(raw):
        if p is None:
            out.append(None)
            continue
        acc, n = [0.0, 0.0], 0
        for d in (0, -1, 1, -2, 2, -3, 3, -4, 4):
            j = i + d
            q = raw[j] if 0 <= j < len(raw) else None
            if q is None or math.hypot(q[0] - p[0], q[1] - p[1]) > 0.1:
                if d:
                    continue
            acc[0] += q[0]
            acc[1] += q[1]
            n += 1
        out.append((acc[0] / n, acc[1] / n))
    return out


def _band(w, h):
    """Rentang tinggi layar yang dipakai teks narasi (teks layar tidak boleh menimpanya)."""
    return (h * 0.86, h) if w > h else (h * 0.67, h * 0.76)


def _place(sh, kind, it, ax, ay, k, side):
    """Ukuran & posisi kotak balon/label untuk titik tempel (ax, ay) dalam piksel -> dict gambar."""
    w, h = sh.w, sh.h
    if kind == "balon":
        size = 46 * k
        lines = _wrap(it["teks"], size, 430 * k)
        pad, radius = (30 * k, 18 * k), 26 * k
        bw = max(_width(ln, size) for ln in lines) + 2 * pad[0]
        bh = size * 1.08 * len(lines) + 2 * pad[1]
        cx, cy = ax + side * 90 * k, ay - 54 * k - bh / 2
        tail = (ax + side * 8 * k, ay - 8 * k)
        fill, ink = "#ffffff", "#2a2b36"
    else:
        size = _fit(it["teks"], 40 * k, w * 0.7)
        lines = [it["teks"]]
        pad, radius = (24 * k, 12 * k), 9 * k
        bw = _width(it["teks"], size) + 2 * pad[0]
        bh = size * 1.08 + 2 * pad[1]
        cx, cy = ax, ay - 34 * k - bh / 2 - (40 * k if it.get("sub") else 0)
        tail = (ax, ay - 6 * k)
        fill, ink = "#e0364d", "#ffffff"
    cx = min(max(cx, bw / 2 + 24), w - bw / 2 - 24)
    cy = min(max(cy, bh / 2 + 24), h - bh / 2 - 24)
    b0, b1 = _band(w, h)
    if cy + bh / 2 > b0 and cy - bh / 2 < b1:      # menimpa teks narasi: naik ke atasnya
        cy = b0 - bh / 2 - 10
    if tail[1] < cy + bh / 2:                      # titik tempel tertutup kotaknya sendiri: ekor ditiadakan
        tail = None
    return dict(lines=lines, size=size, pad=pad, radius=radius, cx=cx, cy=cy, bw=bw, bh=bh, tail=tail, fill=fill, ink=ink)


def _draw_fixed(sh, kind, it, t0, t1, layer, k, fade=0.0):
    w, h = sh.w, sh.h
    al = int(255 * fade)
    if kind == "kartu":     # angka / istilah besar di tengah layar, gambar di belakangnya diredupkan
        sh.shape(layer, t0, t1, 0, 0, f"m 0 0 l {w} 0 l {w} {h} l 0 {h}", "#0b1020", 0x70 + (255 - 0x70) * fade)
        size = _fit(it["teks"], 150 * k, w * 0.86)
        sub = _wrap(it.get("sub") or "", 50 * k, w * 0.78)
        cy = h * (0.45 if w > h else 0.4) - (30 * k * len(sub) if sub else 0)
        sh.text(layer + 2, t0, t1, w / 2, cy, [it["teks"]], size, "#ffffff", "\\shad5\\4c&H000000&\\4a&H90&", al)
        if sub:
            sh.text(layer + 2, t0, t1, w / 2, cy + size * 0.62 + 34 * k + 28 * k * (len(sub) - 1), sub, 50 * k, "#ffffff",
                    "\\shad3\\4c&H000000&\\4a&H90&", al)
    else:                   # pita: judul / penawaran / ajakan di bagian atas layar
        size = _fit(it["teks"], 58 * k, w * 0.8)
        cy = h * (0.105 if w > h else 0.12)
        sh.box(layer, t0, t1, w / 2, cy, [it["teks"]], size, "#ffd23f", "#20222c", (38 * k, 18 * k), 16 * k, fade=fade)
        if it.get("sub"):
            sub = _wrap(it["sub"], 36 * k, w * 0.82)
            sh.text(layer + 4, t0, t1, w / 2, cy + size * 0.54 + 18 * k + 22 * k * len(sub), sub, 36 * k, "#ffffff",
                    "\\bord3\\3c&H2A2320&\\shad0", al)


def _draw_anchored(sh, kind, it, t0, t1, layer, k, g, fade=0.0):
    al = int(255 * fade)
    if kind == "label" and it.get("sub"):
        sh.text(layer + 4, t0, t1, g["cx"], g["cy"] + g["bh"] / 2 + 24 * k, [it["sub"]],
                _fit(it["sub"], 30 * k, sh.w * 0.8), "#ffffff", "\\bord3\\3c&H2A2320&\\shad0", al)
    sh.box(layer, t0, t1, g["cx"], g["cy"], g["lines"], g["size"], g["fill"], g["ink"], g["pad"], g["radius"],
           tail=g["tail"], fade=fade)


def _scene(sh, items, jangkar, offset, dur, k, base_layer=0):
    """Tulis butir teks satu adegan ke lembar ASS. offset = detik mulai adegan di film, dur = panjangnya."""
    nframes = max(1, int(round(dur * FPS)))
    for i, it in enumerate(items):
        kind, layer = it["jenis"], base_layer + 10 * (i + 1)
        f0 = min(nframes - 1, max(0, int(round(it["mulai"] * nframes))))
        f1 = min(nframes, max(f0 + 1, int(round(it["selesai"] * nframes))))
        n_in, n_out = min(5, (f1 - f0) // 3), min(4, (f1 - f0) // 3)
        track = _track(jangkar, it["ikut"], nframes) if kind in ("balon", "label") else None
        if track is not None and not any(track[f0:f1]):
            continue                                   # titik tempelnya tidak pernah di layar: butir dilewati
        side, prev, run = None, None, None
        for f in range(f0, f1):
            fade = 0.0
            if f - f0 < n_in:
                fade = 1.0 - (f - f0 + 1) / (n_in + 1)
            elif f1 - 1 - f < n_out:
                fade = 1.0 - (f1 - f) / (n_out + 1)
            t0, t1 = offset + f / FPS, offset + (f + 1) / FPS
            if track is None:
                key = (round(fade, 2),)
                if run and run[0] == key:              # tidak berubah: perpanjang butir sebelumnya
                    run[2] = t1
                    continue
                if run:
                    _draw_fixed(sh, kind, it, run[1], run[2], layer, k, run[3])
                run = [key, t0, t1, fade]
                continue
            p = track[f]
            if p is None:
                prev = None
                continue
            ax, ay = p[0] * sh.w, p[1] * sh.h
            if prev is None or math.hypot(ax - prev[0], ay - prev[1]) > 0.1 * sh.w:
                side = 1 if ax < sh.w * 0.5 else -1    # balon condong ke tengah layar; tetap sampai shot berganti
            prev = (ax, ay)
            g = _place(sh, kind, it, ax, ay + fade * 14 * k, k, side)   # sedikit naik saat muncul
            _draw_anchored(sh, kind, it, t0, t1, layer, k, g, fade)
        if run:
            _draw_fixed(sh, kind, it, run[1], run[2], layer, k, run[3])


def build(scenes, w, h) -> str:
    """Berkas ASS teks layar seluruh film. scenes = [{"mulai": detik, "durasi": detik, "teks": [...], "jangkar": {...}}]."""
    sh = Sheet(w, h)
    k = min(w, h) / 1080
    for sc in scenes:
        items = sc.get("teks") or []
        if items:
            _scene(sh, items, sc.get("jangkar"), float(sc["mulai"]), float(sc["durasi"]), k)
    return sh.dump() if sh.rows else ""


def read_anchors(scene_dir: Path):
    try:
        return json.loads((Path(scene_dir) / "jangkar.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def still(items, jangkar, frame, nframes, w, h) -> str:
    """ASS untuk SATU gambar diam (cuplikan pemeriksaan): butir yang tampil di frame itu, digambar tanpa pudar."""
    sh = Sheet(w, h)
    k = min(w, h) / 1080
    frac = (frame - 0.5) / max(nframes, 1)
    for i, it in enumerate(items or []):
        if not (it["mulai"] <= frac < it["selesai"]):
            continue
        kind, layer = it["jenis"], 10 * (i + 1)
        if kind in ("kartu", "pita"):
            _draw_fixed(sh, kind, it, 0.0, 3600.0, layer, k)
            continue
        v = (((jangkar or {}).get("frame") or {}).get(str(frame)) or {}).get(it["ikut"])
        if not v or v[2] <= 0.05:
            continue
        ax, ay = v[0] * w, v[1] * h
        _draw_anchored(sh, kind, it, 0.0, 3600.0, layer, k, _place(sh, kind, it, ax, ay, k, 1 if ax < w * 0.5 else -1))
    return sh.dump() if sh.rows else ""


def burn_still(ffmpeg, image: Path, ass_text: str, out: Path) -> Path:
    """Tempel teks layar ke satu gambar (dipakai cuplikan pemeriksaan supaya Claude melihat teksnya)."""
    image, out = Path(image), Path(out)
    ass = out.with_suffix(".ass")
    ass.write_text(ass_text, encoding="utf-8")
    subprocess.run([str(ffmpeg), "-y", "-loglevel", "error", "-i", image.name if image.parent == out.parent else str(image),
                    "-vf", f"ass={ass.name}", "-frames:v", "1", out.name], check=True, cwd=str(out.parent),
                   creationflags=NO_WINDOW)
    return out
