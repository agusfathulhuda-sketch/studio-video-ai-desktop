"""Animasi 2D cut-out dengan FFmpeg.

Karakter/benda digambar SEKALI oleh AI sebagai potongan berlatar transparan (sprite), lalu
FFmpeg menggerakkannya di atas latar tempat kejadian: berjalan masuk, melompat, bergoyang,
melayang, naik, terbang melintas, berputar, jatuh memantul, dst. Hasilnya klip MP4 per scene
yang dipakai Remotion sebagai latar scene (caption & transisi tetap dari Remotion).

Supaya gerakan halus dan bebas glitch:
- dirender 2x lebih besar lalu diperkecil (posisi jadi presisi setengah piksel, tepi lebih halus),
- komposit dalam YUV 4:4:4 (overlay tidak dibulatkan ke piksel genap),
- area kosong hasil rotate diisi transparan (bukan "none" yang menyisakan serpihan acak),
- karakter yang bergoyang diputar dari KAKI (bukan dari tengah) supaya kaki tidak terseret,
- kurva gerak memakai sinus/kosinus halus, getaran pelan.

Aset milik user (produk, logo) diperlakukan "kaku": tidak pernah dicerminkan, diputar, atau diubah;
hanya digeser.
"""
import hashlib
import json
import subprocess
from pathlib import Path

from config import FFMPEG, FPS

W, H = 1080, 1920
SS = 2  # faktor supersampling
GROUND = 1170  # garis "lantai": kaki karakter berdiri di sini (caption mulai y≈1210)
POSITIONS = {"left": 300, "center": 540, "right": 780}
SIZES = {"small": 360, "medium": 620, "large": 860}  # sisi terpanjang sprite (px, ukuran video)
ACTIONS = ["walk_in", "walk_across", "pop_in", "bounce", "wobble", "shake", "drop_in",
           "float", "rise", "fly_across", "spin"]
AIR_ACTIONS = {"float", "rise", "fly_across", "spin"}
# Aset user tidak boleh diputar → gerakan yang intinya rotasi diganti gerakan geser.
RIGID_ACTION = {"wobble": "pop_in", "shake": "pop_in", "spin": "float"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _num(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


def _motion(action: str, facing: str, cx: float, sw: float, sh: float, t0: float, clip: float) -> dict:
    """Ekspresi FFmpeg (dalam piksel video 1080x1920) untuk posisi & sudut sebagai fungsi waktu t.

    Untuk aktor di lantai, (cx, cy) = titik KAKI; untuk aktor di udara = titik tengah sprite."""
    u = f"(t-{_num(t0)})"
    rest = max(clip - t0, 0.5)
    p = f"min(max({u}/{_num(rest)},0),1)"
    from_left = facing != "left"
    off_l, off_r = -(sw * 0.6), W + sw * 0.6
    breathe_y = f"3*sin(2*PI*0.5*{u})"
    breathe_a = f"0.012*sin(2*PI*0.35*{u})"
    cx_e, cy = _num(cx), float(GROUND)
    dx, dy, angle = "0", "0", "0"

    if action == "walk_in":
        start = off_l if from_left else off_r
        walk = 1.6
        k = f"min(max({u}/{walk},0),1)"
        walking = f"lt({u},{walk})"
        dx = f"({_num(start - cx)})*pow(1-{k},3)"
        dy = f"-14*0.5*(1-cos(2*PI*1.8*{u}))*{walking}+({breathe_y})*(1-{walking})"
        angle = f"0.035*sin(2*PI*0.9*{u})*{walking}+({breathe_a})*(1-{walking})"
    elif action == "walk_across":
        a, b = (off_l, off_r) if from_left else (off_r, off_l)
        cx_e = f"({_num(a)}+({_num(b - a)})*{p})"
        dy = f"-14*0.5*(1-cos(2*PI*1.8*{u}))"
        angle = f"0.035*sin(2*PI*0.9*{u})"
    elif action == "pop_in":
        k = f"min(max({u}/0.45,0),1)"
        dy = f"70*pow(1-{k},3)+{breathe_y}"
        angle = breathe_a
    elif action == "bounce":
        dy = f"-100*abs(sin(PI*1.4*max({u},0)))"
        angle = f"0.03*sin(PI*1.4*{u})"
    elif action == "wobble":
        dy = f"-6*0.5*(1-cos(2*PI*2.2*{u}))"
        angle = f"0.07*sin(2*PI*1.1*{u})"
    elif action == "shake":
        dx = f"4*sin(2*PI*4.5*{u})"
        angle = f"0.012*sin(2*PI*4.5*{u})"
    elif action == "drop_in":
        dy = f"-1300*exp(-3.2*max({u},0))*abs(cos(PI*2.2*max({u},0)))"
    elif action == "float":
        cy = 680
        dy = f"22*sin(2*PI*0.4*{u})"
        dx = f"14*sin(2*PI*0.2*{u})"
        angle = f"0.04*sin(2*PI*0.3*{u})"
    elif action == "rise":
        cy = 760
        dy = f"620-1250*(3*pow({p},2)-2*pow({p},3))"
        dx = f"20*sin(2*PI*0.3*{u})"
        angle = f"0.035*sin(2*PI*0.4*{u})"
    elif action == "fly_across":
        a, b = (off_l, off_r) if from_left else (off_r, off_l)
        cx_e = f"({_num(a)}+({_num(b - a)})*{p})"
        cy = 560
        dy = f"-150*sin(PI*{p})"
        angle = f"0.05*sin(2*PI*0.7*{u})"
    elif action == "spin":
        cy = 680
        dy = f"12*sin(2*PI*0.5*{u})"
        angle = f"2*PI*0.4*{u}"
    return {"cx": cx_e, "cy": cy, "dx": dx, "dy": dy, "angle": angle, "ground": action not in AIR_ACTIONS}


def _sprite_size(path: Path, size_key: str) -> tuple[int, int]:
    """Ukuran sprite di video (px), sisi terpanjang = ukuran pilihan, lebar maks 900."""
    from PIL import Image

    with Image.open(path) as im:
        w, h = im.size
    s = SIZES.get(size_key, SIZES["medium"]) / max(w, h)
    s = min(s, 900 / w)
    return max(2, round(w * s)), max(2, round(h * s))


def _shadow_png(path: Path) -> None:
    if path.exists():
        return
    from PIL import Image, ImageDraw, ImageFilter

    im = Image.new("RGBA", (400, 120), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([40, 30, 360, 90], fill=(0, 0, 0, 110))
    im.filter(ImageFilter.GaussianBlur(14)).save(path)


def _gradient_png(path: Path, palette: dict) -> None:
    from PIL import Image, ImageDraw, ImageFilter

    def rgb(hex_: str):
        h = hex_.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    bg, accent, hl = rgb(palette["bg"]), rgb(palette["accent"]), rgb(palette["highlight"])
    im = Image.new("RGB", (W // 4, H // 4), bg)
    d = ImageDraw.Draw(im)
    d.ellipse([-60, 40, 200, 300], fill=tuple(int(b * 0.5 + a * 0.5) for a, b in zip(accent, bg)))
    d.ellipse([120, 260, 380, 520], fill=tuple(int(b * 0.7 + a * 0.3) for a, b in zip(hl, bg)))
    d.rectangle([0, GROUND // 4, W // 4, H // 4], fill=tuple(int(c * 0.75) for c in bg))
    im.filter(ImageFilter.GaussianBlur(40)).resize((W, H)).save(path, quality=92)


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def build_clip(pdir: Path, background: str | None, actors: list[dict], clip: float, palette: dict) -> str:
    """Render satu klip animasi.

    actors: [{sprite: Path, action, position, size, facing, t0, rigid}] — rigid=True untuk aset user.
    Mengembalikan path relatif terhadap media/ (dipakai Remotion lewat staticFile)."""
    media = pdir / "media"
    out_dir = media / "anim"
    out_dir.mkdir(parents=True, exist_ok=True)
    bg_path = media / background if background else None
    if bg_path is None or not bg_path.exists():
        bg_path = out_dir / f"gradient_{palette['bg'][1:]}_{palette['accent'][1:]}_{palette['highlight'][1:]}.jpg"
        if not bg_path.exists():
            _gradient_png(bg_path, palette)

    spec = {"bg": bg_path.name, "clip": round(clip, 2),
            "actors": [{**{k: v for k, v in a.items() if k != "sprite"}, "sprite": a["sprite"].name,
                        "t0": round(a["t0"], 2)} for a in actors], "v": 5}
    key = hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    out = out_dir / f"{key}.mp4"
    if out.exists():
        return f"anim/{out.name}"

    shadow = out_dir / "shadow.png"
    _shadow_png(shadow)
    clip_s = _num(clip)
    BW, BH = W * SS, H * SS
    loop = ["-loop", "1", "-framerate", str(FPS), "-t", clip_s]
    inputs = [*loop, "-i", str(bg_path)]
    chains = [
        # latar: sedikit diperbesar lalu digeser pelan (efek kamera)
        f"[0:v]scale={int(BW * 1.1)}:{int(BH * 1.1)}:force_original_aspect_ratio=increase:flags=bicubic,"
        f"crop={int(BW * 1.1)}:{int(BH * 1.1)},"
        f"crop={BW}:{BH}:x='(iw-ow)*(0.15+0.7*t/{clip_s})':y='(ih-oh)/2',setsar=1,format=yuv444p[base0]"
    ]
    base, n_in = "base0", 1
    for k, a in enumerate(actors):
        rigid = bool(a.get("rigid"))
        action = a.get("action", "pop_in")
        if rigid:
            action = RIGID_ACTION.get(action, action)
        facing = "right" if rigid else a.get("facing", "right")
        sw, sh = _sprite_size(a["sprite"], a.get("size", "medium"))
        cx = POSITIONS.get(a.get("position", "center"), 540)
        m = _motion(action, facing, cx, sw, sh, a["t0"], clip)
        angle = "0" if rigid else m["angle"]
        t0 = _num(a["t0"])
        # semua ukuran & posisi dikali SS (kanvas render 2x)
        x_expr = f"({m['cx']})*{SS}+({m['dx']})*{SS}-w/2"
        y_expr = f"{_num(m['cy'] * SS)}+({m['dy']})*{SS}-h/2"
        ssw, ssh = _even(sw * SS), _even(sh * SS)

        if m["ground"]:
            # bayangan lembut di lantai: ikut bergeser horizontal, tidak ikut melompat
            shw, shh = _even(sw * 0.8 * SS), _even(max(20, sw * 0.16) * SS)
            inputs += [*loop, "-i", str(shadow)]
            chains.append(f"[{n_in}:v]format=rgba,scale={shw}:{shh},fade=t=in:st={t0}:d=0.3:alpha=1[sh{k}]")
            chains.append(f"[{base}][sh{k}]overlay=x='{x_expr}':y={_num(GROUND * SS)}-h/2:"
                          f"enable='gte(t,{t0})':format=yuv444[b{k}s]")
            base, n_in = f"b{k}s", n_in + 1

        inputs += [*loop, "-i", str(a["sprite"])]
        flip = ",hflip" if facing == "left" else ""
        prep = f"[{n_in}:v]format=rgba,scale={ssw}:{ssh}:flags=lanczos{flip},fade=t=in:st={t0}:d=0.3:alpha=1"
        if angle == "0":
            # tanpa rotasi: titik acuan di kaki (lantai) atau di tengah (udara)
            if m["ground"]:
                prep += f",pad={ssw}:{ssh * 2}:0:0:color=black@0"
            chains.append(prep + f"[a{k}]")
        else:
            if m["ground"]:
                # pad ke bawah supaya KAKI ada di titik tengah → rotasi berporos di kaki
                prep += f",pad={ssw}:{ssh * 2}:0:0:color=black@0"
                ph = ssh * 2
                ow, oh = _even(ssw + ph * 0.16), _even(ph + ssw * 0.16)
            elif action == "spin":
                ow = oh = _even((ssw ** 2 + ssh ** 2) ** 0.5 + 4)
            else:
                ow, oh = _even(ssw + ssh * 0.16), _even(ssh + ssw * 0.16)
            chains.append(prep + f",rotate=a='{angle}':c=black@0:ow={ow}:oh={oh}:bilinear=1[a{k}]")
        chains.append(f"[{base}][a{k}]overlay=x='{x_expr}':y='{y_expr}':enable='gte(t,{t0})':format=yuv444[b{k}]")
        base, n_in = f"b{k}", n_in + 1

    chains.append(f"[{base}]scale={W}:{H}:flags=area,format=yuv420p[out]")
    part = out.with_suffix(".part.mp4")
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(chains), "-map", "[out]",
           "-t", clip_s, "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p", "-an", str(part)]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
    if r.returncode != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError("FFmpeg gagal membuat animasi: " + r.stderr[-600:])
    part.replace(out)
    return f"anim/{out.name}"
