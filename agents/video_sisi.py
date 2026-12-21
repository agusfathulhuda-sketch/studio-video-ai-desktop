"""Aset realistis dari VIDEO produk (halaman 🧱 Aset, 2.30). Pengguna merekam produknya berkeliling (depan, samping,
belakang, atas, bawah). Program ini mengambil puluhan gambar dari video itu, Claude memilih gambar yang paling lurus
dan tajam untuk tiap sisi lalu menandai sudut-sudut sisi itu, dan tiap sisi diluruskan (dipotong dan dibuat tegak
lurus, tidak pernah dicerminkan, warnanya tidak diubah). Hasilnya menjadi gambar acuan (depan) dan foto sisi lain,
lalu aset realistisnya dibangun lewat jalur foto multi-sisi yang sudah ada (aset_studio)."""
import json
import shutil
import subprocess
from pathlib import Path

from agents import aset_studio as S
from agents import blender_agent as B
from agents import script_agent
from agents.assets import probe_video
from config import FFMPEG

VIDEO_EKSTENSI = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".3gp")
VIDEO_MAKS = 2 * 1024 ** 3        # 2 GB
DETIK_MIN, DETIK_MAKS = 2.0, 600.0
CALON = 36                        # gambar calon yang diperlihatkan ke Claude
SAMPEL = 3                        # tiap calon = yang paling tajam dari 3 gambar berurutan
SISI_SEMUA = {"depan": "Depan", **S.SISI}
SISI_ARAH = {
    "depan": "the FRONT: the face with the brand name / main design",
    "belakang": "the BACK: the face opposite the front",
    "kiri": "the LEFT side: the face that joins the front along the front's LEFT edge (as you look at the front)",
    "kanan": "the RIGHT side: the face that joins the front along the front's RIGHT edge",
    "atas": "the TOP, seen from above",
    "bawah": "the BOTTOM, seen from below",
}
TEGAK = {          # arah "atas" gambar yang sudah diluruskan (harus cocok dengan K.gambar hadap=... di pahat.py)
    "depan": "upright, as a person standing in front of that face sees it",
    "belakang": "upright, as a person standing behind the product sees it",
    "kiri": "upright, as a person standing at that side sees it",
    "kanan": "upright, as a person standing at that side sees it",
    "atas": "seen from above, with the edge that touches the BACK face at the TOP of the picture and the left side at "
            "the left",
    "bawah": "seen from below, with the edge that touches the FRONT face at the TOP of the picture and the product's "
             "right side at the right",
}


def periksa(berkas: Path) -> dict:
    """Video unggahan bisa dipakai? Mengembalikan {"duration", "w", "h"}; ValueError kalau tidak."""
    berkas = Path(berkas)
    if berkas.suffix.lower() not in VIDEO_EKSTENSI:
        raise ValueError("Video produk harus berkas MP4, MOV, M4V, WebM, MKV, AVI atau 3GP.")
    if not berkas.is_file() or berkas.stat().st_size == 0:
        raise ValueError("Video produknya kosong.")
    if berkas.stat().st_size > VIDEO_MAKS:
        raise ValueError("Video produknya terlalu besar (paling besar 2 GB).")
    try:
        info = probe_video(berkas)
    except ValueError as e:
        raise ValueError("Video produknya tidak bisa dibaca. Coba simpan ulang sebagai MP4.") from e
    if info["duration"] < DETIK_MIN:
        raise ValueError("Video produknya terlalu pendek (paling sedikit 2 detik).")
    if info["duration"] > DETIK_MAKS:
        raise ValueError("Video produknya terlalu panjang (paling lama 10 menit). Potong bagian yang berkeliling saja.")
    if min(info["w"], info["h"]) < 240:
        raise ValueError("Video produknya terlalu kecil (paling kecil 240 piksel). Rekam dengan mutu lebih tinggi.")
    return info


def _tajam(p: Path) -> float:
    """Ketajaman gambar (makin besar makin tajam): ragam tepi pada salinan kecil."""
    from PIL import Image, ImageFilter, ImageStat
    with Image.open(p) as im:
        g = im.convert("L")
        g.thumbnail((480, 480))
        return float(ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0])


def ambil_gambar(video: Path, out_dir: Path, log=print) -> list[dict]:
    """CALON gambar dari seluruh video (tiap gambar = yang paling tajam dari SAMPEL gambar berurutan, supaya gambar
    yang kabur karena tangan bergerak tidak terpilih). Mengembalikan [{"no", "berkas", "detik"}]."""
    info = periksa(video)
    dur = info["duration"]
    mentah = out_dir / "mentah"
    shutil.rmtree(mentah, ignore_errors=True)
    mentah.mkdir(parents=True)
    n = CALON * SAMPEL
    awal, rentang = dur * 0.01, dur * 0.98
    laju = n / rentang
    log(f"Mengambil gambar dari video ({dur:.1f} detik, {info['w']}x{info['h']}) ...")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", f"{awal:.3f}", "-t", f"{rentang:.3f}", "-i", str(video),
                    "-vf", f"fps={laju:.6f},scale='if(gt(iw,ih),min(1600,iw),-2)':'if(gt(iw,ih),-2,min(1600,ih))'",
                    "-q:v", "2", str(mentah / "m_%04d.jpg")],
                   check=True, creationflags=B.NO_WINDOW, timeout=1800, capture_output=True)
    semua = sorted(mentah.glob("m_*.jpg"))
    if len(semua) < 6:
        raise RuntimeError("Gambar dari video ini terlalu sedikit. Coba video lain (MP4, minimal 2 detik).")
    calon_dir = out_dir / "calon"
    shutil.rmtree(calon_dir, ignore_errors=True)
    calon_dir.mkdir(parents=True)
    kelompok = max(1, round(len(semua) / CALON))
    out = []
    for i in range(0, len(semua), kelompok):
        grup = semua[i:i + kelompok]
        terbaik = max(grup, key=_tajam)
        no = len(out) + 1
        tujuan = calon_dir / f"{out_dir.parent.name[:40]}_c_{no:02d}.jpg"      # nama unik (salinan kecil di out/acuan)
        shutil.copy2(terbaik, tujuan)
        k = semua.index(terbaik)
        out.append({"no": no, "berkas": tujuan, "detik": round(awal + (k + 0.5) / laju, 2)})
    shutil.rmtree(mentah, ignore_errors=True)
    return out


def lembar(calon: list[dict], out_dir: Path, per: int = 18, kolom: int = 6) -> list[Path]:
    """Lembar kontak bernomor (untuk Claude dan untuk halaman aset)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        huruf = ImageFont.truetype("arialbd.ttf", 30)
    except OSError:
        huruf = ImageFont.load_default()
    hasil = []
    for k in range(0, len(calon), per):
        grup = calon[k:k + per]
        ims = []
        for c in grup:
            im = Image.open(c["berkas"]).convert("RGB")
            im.thumbnail((300, 300))
            ims.append(im)
        w, h = max(i.width for i in ims), max(i.height for i in ims)
        baris = (len(ims) + kolom - 1) // kolom
        sheet = Image.new("RGB", (kolom * (w + 6) + 6, baris * (h + 6) + 6), (30, 30, 30))
        d = ImageDraw.Draw(sheet)
        for i, (c, im) in enumerate(zip(grup, ims)):
            x, y = 6 + (i % kolom) * (w + 6), 6 + (i // kolom) * (h + 6)
            sheet.paste(im, (x + (w - im.width) // 2, y + (h - im.height) // 2))
            d.rectangle([x, y, x + 52, y + 36], fill=(255, 230, 0))
            d.text((x + 6, y + 2), str(c["no"]), fill=(0, 0, 0), font=huruf)
        p = out_dir / f"lembar_{len(hasil) + 1}.jpg"
        sheet.save(p, "JPEG", quality=88)
        hasil.append(p)
    return hasil


# ------------------------------------------------------------------ Claude 1: memilih gambar tiap sisi
PILIH_SYSTEM = """You prepare reference pictures for a 3D artist who will rebuild a real product as a photorealistic
3D model. The client filmed the product from several sides (walking around it, turning it in the hand, lifting it to
show the top or the bottom). You get contact sheets of numbered frames taken evenly through that video.

1. Find THE PRODUCT: the main object the video keeps showing (not the table, the hand or the room).
2. Decide which face is its FRONT: the face with the brand name and the main design (follow the client's
   description when it says which side is the front).
3. For each side choose the ONE frame that shows that side best: the face looks as straight at the camera as
   possible, the whole face is in the picture, it is sharp (not motion-blurred) and nothing covers it (no fingers
   over the print). A slightly angled but sharp and complete view beats a straight but blurred or cut-off one.
   Write 0 when the video never shows that side clearly. Never pick the same frame for two sides.
   The sides:
__SISI__
4. Describe the product in Indonesian for the client (what it is, the shape of the packaging, its colours, the
   main text on it) in 1-3 sentences, and name it in 1-4 words.

Write `catatan` in Indonesian: one short sentence per side you chose (why that frame) or skipped."""
PILIH_SCHEMA = S._obj({
    "nama": S.STR,
    "deskripsi": S.STR,
    "bentuk": S._enum(("kotak", "tabung", "botol", "kantong", "lain")),
    "sisi": {"type": "array", "items": S._obj({"sisi": S._enum(tuple(SISI_SEMUA)), "gambar": {"type": "integer"}})},
    "catatan": {"type": "array", "items": S.STR},
})

# ------------------------------------------------------------------ Claude 2: menandai sisi di gambarnya
SUDUT_SYSTEM = """You mark product faces in video frames so that a program can cut them out and straighten them.
Each attached frame comes twice: plain, then with a coordinate grid (a line every 0.05, labelled every 0.1; x runs
left to right and y top to bottom, both from 0 to 1). For each listed side, read the coordinates off the grid.

FLAT FACE (a box, a carton, a flat pouch, a label on a flat panel): `datar` = true and `sudut` = the FOUR corners of
that face in the frame, in this order: the corner that will be TOP-LEFT once the face is straightened, then
TOP-RIGHT, BOTTOM-RIGHT, BOTTOM-LEFT. "Straightened" means:
__TEGAK__
Put each corner exactly on the face's own corner (on the printed panel's edge, not on its shadow and not on the
table). The program cuts a little outside your corners, so be accurate rather than generous.

CURVED SIDE (a bottle, a can, a jar, a round tube): `datar` = false, `kotak` = [x0, y0, x1, y1] = a tight box around
the product as seen in that frame, and `putar` = 0, 90, 180 or 270 = how many degrees CLOCKWISE the cut-out must turn
to be straightened as described above.

For a flat face write `kotak` [0, 0, 0, 0] and `putar` 0; for a curved side write `sudut` []."""
SUDUT_SCHEMA = S._obj({
    "sisi": {"type": "array", "items": S._obj({
        "sisi": S._enum(tuple(SISI_SEMUA)), "datar": {"type": "boolean"},
        "sudut": {"type": "array", "items": {"type": "array", "items": S.NUM}},
        "kotak": {"type": "array", "items": S.NUM}, "putar": {"type": "integer"}})},
})


def _angka(v, lo=0.0, hi=1.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return min(hi, max(lo, x)) if x == x else None


def pilih_sisi(calon: list[dict], lembar_: list[Path], prompt: str, minta_sisi: list[str], ask=None) -> dict:
    """Satu panggilan Claude: gambar mana untuk tiap sisi. Mengembalikan {"nama", "deskripsi", "bentuk",
    "pilih": {sisi: no}, "catatan"}."""
    ask = ask or script_agent.ask
    daftar = "\n".join(f"   - `{k}`: {SISI_ARAH[k]}" for k in minta_sisi)
    teks = (f"Client's description of the product: {prompt.strip() or '(none)'}\n"
            f"The video gave {len(calon)} frames, numbered 1-{len(calon)} in time order, on {len(lembar_)} contact "
            f"sheet(s) (the number is in the yellow box at each frame's top-left corner). Choose frames for these "
            f"sides: {', '.join(minta_sisi)}.")
    ans = ask(teks, PILIH_SCHEMA, PILIH_SYSTEM.replace("__SISI__", daftar), images=list(lembar_), timeout=600)
    nomor = {c["no"] for c in calon}
    pilih, dipakai = {}, set()
    for it in ans.get("sisi") or []:
        if not isinstance(it, dict):
            continue
        k, no = it.get("sisi"), it.get("gambar")
        if k in minta_sisi and isinstance(no, int) and no in nomor and no not in dipakai and k not in pilih:
            pilih[k] = no
            dipakai.add(no)
    return {"nama": str(ans.get("nama") or "").strip()[:60], "deskripsi": str(ans.get("deskripsi") or "").strip()[:600],
            "bentuk": ans.get("bentuk") if ans.get("bentuk") in ("kotak", "tabung", "botol", "kantong", "lain") else "lain",
            "pilih": pilih, "catatan": [str(x).strip()[:300] for x in ans.get("catatan") or [] if str(x).strip()][:8]}


def tandai_sisi(pilih: dict, calon: list[dict], bentuk: str, ask=None) -> dict:
    """Satu panggilan Claude: sudut-sudut tiap sisi di gambarnya. Mengembalikan {sisi: {"datar", "sudut"|"kotak",
    "putar"}} (hanya yang bisa dipakai)."""
    ask = ask or script_agent.ask
    per_no = {c["no"]: c for c in calon}
    urut = [k for k in SISI_SEMUA if k in pilih]
    gambar, baris = [], []
    for i, k in enumerate(urut):
        a = S._acuan(per_no[pilih[k]]["berkas"])
        gambar += [a["berkas"], a["kisi"]]
        baris.append(f"- frame {i + 1} (images {2 * i + 1}-{2 * i + 2}, {a['w']} x {a['h']} px): `{k}` = {SISI_ARAH[k]}")
    tegak = "\n".join(f"  `{k}`: {TEGAK[k]}" for k in urut)
    teks = (f"The product's shape, as judged from the whole video: {bentuk}.\nMark these sides:\n" + "\n".join(baris))
    ans = ask(teks, SUDUT_SCHEMA, SUDUT_SYSTEM.replace("__TEGAK__", tegak), images=gambar, timeout=600)
    out = {}
    for it in ans.get("sisi") or []:
        if not isinstance(it, dict) or it.get("sisi") not in pilih or it["sisi"] in out:
            continue
        k = it["sisi"]
        if it.get("datar"):
            pts = []
            for p in it.get("sudut") or []:
                if isinstance(p, list) and len(p) == 2 and None not in (_angka(p[0]), _angka(p[1])):
                    pts.append((_angka(p[0]), _angka(p[1])))
            if len(pts) == 4 and _luas(pts) > 0.0004:
                out[k] = {"datar": True, "sudut": pts}
                continue
        kt = [_angka(v) for v in (it.get("kotak") or [])]
        if len(kt) == 4 and None not in kt and kt[2] - kt[0] > 0.02 and kt[3] - kt[1] > 0.02:
            putar = it.get("putar") if it.get("putar") in (0, 90, 180, 270) else 0
            out[k] = {"datar": False, "kotak": kt, "putar": putar}
    return out


def _luas(pts) -> float:
    """Luas segi empat (rumus tali sepatu); bertanda: positif = searah jarum jam di gambar (y ke bawah)."""
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4))


def _koefisien(tujuan, asal):
    """Koefisien Image.PERSPECTIVE: titik keluaran (tujuan) -> titik gambar sumber (asal)."""
    import numpy as np
    A, b = [], []
    for (x, y), (u, v) in zip(tujuan, asal):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b += [u, v]
    return np.linalg.solve(np.array(A, float), np.array(b, float)).tolist()


def luruskan(sumber: Path, tanda: dict, tujuan: Path, lebih: float = 0.025) -> tuple[int, int]:
    """Potong sisi itu dari gambarnya dan buat tegak lurus. Sisi datar: keempat sudutnya ditarik menjadi persegi
    panjang (perspektif dihilangkan). Sisi lengkung: dipotong menurut kotaknya lalu diputar ke tegak. Tidak pernah
    dicerminkan dan warnanya tidak diubah. Sedikit tepi di luar sisi itu ikut (lebih) supaya tidak ada yang
    terpotong."""
    from PIL import Image
    with Image.open(sumber) as im:
        im = im.convert("RGB")
        W, H = im.size
        if tanda["datar"]:
            pts = [(x * W, y * H) for x, y in tanda["sudut"]]
            cx, cy = sum(p[0] for p in pts) / 4, sum(p[1] for p in pts) / 4
            pts = [(cx + (x - cx) * (1 + 2 * lebih), cy + (y - cy) * (1 + 2 * lebih)) for x, y in pts]
            dist = lambda a, b: ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5   # noqa: E731
            lw = (dist(pts[0], pts[1]) + dist(pts[3], pts[2])) / 2
            lh = (dist(pts[0], pts[3]) + dist(pts[1], pts[2])) / 2
            k = max(1.0, min(3.0, 1200.0 / max(lw, lh)))       # gambar kecil diperbesar sedikit (tidak menambah detail)
            ow, oh = max(32, round(lw * k)), max(32, round(lh * k))
            hasil = im.transform((ow, oh), Image.PERSPECTIVE,
                                 _koefisien([(0, 0), (ow, 0), (ow, oh), (0, oh)], pts), Image.BICUBIC)
        else:
            x0, y0, x1, y1 = tanda["kotak"]
            mx, my = (x1 - x0) * lebih, (y1 - y0) * lebih
            box = (max(0, round((x0 - mx) * W)), max(0, round((y0 - my) * H)),
                   min(W, round((x1 + mx) * W)), min(H, round((y1 + my) * H)))
            hasil = im.crop(box)
            if tanda.get("putar"):
                hasil = hasil.rotate(-tanda["putar"], expand=True)       # searah jarum jam
            k = max(1.0, min(3.0, 1200.0 / max(hasil.size)))
            if k > 1.0:
                hasil = hasil.resize((round(hasil.width * k), round(hasil.height * k)), Image.LANCZOS)
        tujuan.parent.mkdir(parents=True, exist_ok=True)
        hasil.save(tujuan, "JPEG", quality=95)
        return hasil.size


def lembar_sisi(hasil: dict, tujuan: Path) -> Path:
    """Satu gambar berisi semua sisi hasil luruskan, berlabel (ditampilkan di halaman aset)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        huruf = ImageFont.truetype("arialbd.ttf", 22)
    except OSError:
        huruf = ImageFont.load_default()
    ims = []
    for k in SISI_SEMUA:
        if k in hasil:
            im = Image.open(hasil[k]["berkas"]).convert("RGB")
            im.thumbnail((260, 260))
            ims.append((k, im))
    ukur = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    sel = []
    for k, im in ims:      # tiap sel selebar gambarnya atau labelnya (dua baris), mana yang lebih lebar
        baris = (SISI_SEMUA[k], f"gambar {hasil[k]['no']} · detik {hasil[k]['detik']:.1f}")
        lebar = max(im.width, *(round(ukur.textlength(t, font=huruf)) for t in baris))
        sel.append((k, im, baris, lebar))
    tinggi = max(im.height for _k, im in ims) + 64
    sheet = Image.new("RGB", (sum(c[3] + 16 for c in sel) + 16, tinggi + 16), (245, 245, 245))
    d = ImageDraw.Draw(sheet)
    x = 16
    for k, im, baris, lebar in sel:
        sheet.paste(im, (x + (lebar - im.width) // 2, 16))
        for j, t in enumerate(baris):
            d.text((x, 16 + im.height + 6 + 26 * j), t, fill=(40, 40, 40) if j == 0 else (110, 110, 110), font=huruf)
        x += lebar + 16
    sheet.save(tujuan, "JPEG", quality=90)
    return tujuan


def dari_video(video: Path, out_dir: Path, prompt: str, punya: set, log=print, tahap=None, ask=None) -> dict:
    """Video produk -> gambar tiap sisi yang sudah diluruskan. punya = sisi yang sudah punya foto unggahan (tidak
    diambil dari video). Mengembalikan {"nama", "deskripsi", "sisi": {sisi: {"berkas", "no", "detik"}},
    "lembar": Path, "catatan"}. Dua panggilan Claude."""
    tahap = tahap or (lambda *_a, **_k: None)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tahap(0.0, "Mengambil gambar dari video ...")
    calon = ambil_gambar(Path(video), out_dir, log)
    lembar_ = lembar(calon, out_dir)
    minta_sisi = [k for k in SISI_SEMUA if k not in punya]
    if not minta_sisi:
        return {"nama": "", "deskripsi": "", "sisi": {}, "lembar": None, "catatan": []}
    tahap(0.25, "Claude memilih gambar terbaik untuk tiap sisi produk ...")
    p = pilih_sisi(calon, lembar_, prompt, minta_sisi, ask)
    for c in p["catatan"]:
        log(f"Video: {c}")
    if "depan" in minta_sisi and "depan" not in p["pilih"]:
        raise RuntimeError("Claude tidak menemukan sisi DEPAN produk di video ini. Rekam ulang dengan sisi depannya "
                           "lurus menghadap kamera beberapa detik, atau unggah foto depannya sebagai gambar acuan.")
    if not p["pilih"]:
        raise RuntimeError("Claude tidak menemukan sisi produk yang jelas di video ini.")
    tahap(0.6, "Claude menandai sudut-sudut tiap sisi ...")
    tanda = tandai_sisi(p["pilih"], calon, p["bentuk"], ask)
    if "depan" in minta_sisi and "depan" not in tanda:
        raise RuntimeError("Sisi depan produk tidak bisa ditandai di gambarnya. Coba video lain, atau unggah foto "
                           "depannya sebagai gambar acuan.")
    per_no = {c["no"]: c for c in calon}
    hasil = {}
    for k in SISI_SEMUA:
        if k not in tanda:
            if k in p["pilih"]:
                log(f"Video: sisi {SISI_SEMUA[k].lower()} dilewati (tidak bisa ditandai).")
            continue
        no = p["pilih"][k]
        f = out_dir / f"sisi_{k}.jpg"
        w, h = luruskan(per_no[no]["berkas"], tanda[k], f)
        hasil[k] = {"berkas": f, "no": no, "detik": per_no[no]["detik"], "w": w, "h": h}
    (out_dir / "pilihan.json").write_text(json.dumps(
        {"pilih": p["pilih"], "tanda": tanda, "bentuk": p["bentuk"], "nama": p["nama"], "deskripsi": p["deskripsi"],
         "catatan": p["catatan"], "calon": [{"no": c["no"], "detik": c["detik"]} for c in calon]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    lembar_hasil = lembar_sisi(hasil, out_dir / "dari_video.jpg")
    log("Sisi dari video: " + ", ".join(f"{SISI_SEMUA[k].lower()} (detik {v['detik']:.1f})" for k, v in hasil.items()))
    tahap(1.0)
    return {"nama": p["nama"], "deskripsi": p["deskripsi"], "sisi": hasil, "lembar": lembar_hasil,
            "catatan": p["catatan"]}

