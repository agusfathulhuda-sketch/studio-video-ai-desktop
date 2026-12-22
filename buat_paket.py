"""Buat paket aplikasi desktop "Studio Video AI" untuk dibagikan ke tim konten.

  .venv\\Scripts\\python buat_paket.py          folder siap pakai:  dist\\Studio Video AI\\
  .venv\\Scripts\\python buat_paket.py --zip    + dist\\Studio-Video-AI-<versi>.zip  (satu berkas untuk dikirim / flashdisk)
  .venv\\Scripts\\python buat_paket.py --kode   hanya perbarui kodenya + dist\\Pembaruan-<versi>.zip (kecil; tim cukup
                                               mengekstraknya ke atas folder aplikasi mereka)
  tambahan:  --tanpa-manusia  lewati data manusia realistis (±390 MB)
             --ulang          salin ulang semua bagian berat walau sudah ada

Isi paket: kode aplikasi, Python + semua pustakanya, Blender, FFmpeg, Node + Remotion. PC tim tidak perlu memasang apa pun
selain Claude Code (ada tombolnya di halaman ⚙️ Pengaturan API); Microsoft Edge sudah ada di Windows 10/11.

TIDAK PERNAH ikut: .env, pengaturan/ (kunci API), channel/ (login YouTube), projects/, studio3d/out/ (hasil film),
isi assets/. Kunci API dipindahkan terpisah lewat tombol "Ekspor kunci API" di halaman ⚙️ Pengaturan API.
Sebelum selesai, paket diperiksa: kalau ada kunci/token milik PC ini yang terbawa, pembuatan paket dibatalkan.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
NAMA = "Studio Video AI"
DIST = BASE / "dist"
OUT = DIST / NAMA
EXE = f"{NAMA}.exe"
BAT = f"{NAMA} (cadangan).bat"

KODE_BERKAS = ["app.py", "channel.py", "config.py", "daily.py", "desktop.py", "film3d.py", "films.py", "jobs.py",
               "kunci.py", "projects_store.py", "promosi.py", "pustaka.py", "siapkan_manusia.py", "uji3d.py", "requirements.txt", "README.md",
               "PANDUAN_TIM.md", ".env.example"]
KODE_FOLDER = ["agents", "templates", "static", "alat"]
# pengaturan NON-rahasia dari .env yang ikut ke paket (kunci/token tidak pernah)
ENV_BOLEH = ["SCRIPT_PROVIDER", "CLAUDE_MODEL", "CLAUDE_EFFORT", "ELEVENLABS_MODEL", "OPENAI_IMAGE_MODEL",
             "OPENAI_IMAGE_SIZE", "OPENAI_IMAGE_QUALITY", "OPENAI_TTS_MODEL", "OPENAI_TTS_VOICE", "VOICE_PROVIDER",
             "WHISPER_MODEL", "USE_WHISPER", "HF_HUB_DISABLE_SYMLINKS_WARNING", "YOUTUBE_UPLOAD"]
# folder yang tidak pernah masuk zip (data pribadi / hasil kerja kalau paket sempat dijalankan di PC ini)
PRIBADI = ("pengaturan/", "projects/", "channel/", "studio3d/out/", "assets/")
BERAT = ("runtime/", "blender/", "ffmpeg/", "remotion/node_modules/", "studio3d/manusia/")
# Pustaka Python yang baru dipakai sesudah paket lengkap terakhir dibagikan: ikut juga di zip pembaruan (--kode), supaya
# PC tim mendapatkannya tanpa mengunduh paket lengkap lagi. 2.33: jendela Windows asli (pywebview + pythonnet).
PUSTAKA_BARU = ("webview", "pythonnet", "clr.py", "clr_loader", "proxy_tools", "bottle.py",
                "pywebview-*.dist-info", "pythonnet-*.dist-info", "clr_loader-*.dist-info", "proxy_tools-*.dist-info",
                "bottle-*.dist-info")


def kata(msg: str) -> None:
    print(msg, flush=True)


def versi() -> str:
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (BASE / "app.py").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "0"


def robo(src: Path, dst: Path, xd=(), xf=(), mirror: bool = True) -> None:
    """Salin folder dengan robocopy (cepat, tahan path panjang). Folder di /XD juga tidak dihapus di tujuan."""
    cmd = ["robocopy", str(src), str(dst), "/MIR" if mirror else "/E", "/MT:16", "/R:1", "/W:1",
           "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    if xd:
        cmd += ["/XD", *[str(x) for x in xd]]
    if xf:
        cmd += ["/XF", *[str(x) for x in xf]]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode >= 8:
        raise SystemExit(f"Gagal menyalin {src} -> {dst}:\n{(r.stdout or '')[-1500:]}")


def ukuran(p: Path) -> float:
    total = 0
    for d, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total / 1e6


def perlu(dst: Path, tanda: str, ulang: bool) -> bool:
    """Bagian berat disalin sekali saja; berkas tanda dipakai untuk tahu apakah sudah lengkap."""
    return ulang or not (dst / tanda).exists()


# ------------------------------------------------------------------ peluncur

def kompilasi_peluncur() -> Path:
    exe = BASE / EXE
    src, ico = BASE / "alat" / "peluncur.cs", BASE / "static" / "ikon.ico"
    if exe.exists() and exe.stat().st_mtime >= max(src.stat().st_mtime, ico.stat().st_mtime):
        return exe
    win = Path(os.environ.get("WINDIR", r"C:\Windows"))
    csc = next((p for p in [win / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
                            win / "Microsoft.NET/Framework/v4.0.30319/csc.exe"] if p.exists()), None)
    if not csc:
        raise SystemExit("csc.exe (.NET Framework 4) tidak ditemukan; peluncur .exe tidak bisa dibuat.")
    r = subprocess.run([str(csc), "/nologo", "/target:winexe", "/optimize", "/platform:anycpu", f"/win32icon:{ico}",
                        f"/out:{exe}", str(src)], capture_output=True, text=True, errors="replace")
    if r.returncode or not exe.exists():
        raise SystemExit(f"Peluncur gagal dikompilasi:\n{r.stdout}\n{r.stderr}")
    kata(f"  peluncur dikompilasi: {exe.name}")
    return exe


BAT_ISI = """@echo off
rem Cadangan kalau "Studio Video AI.exe" diblokir Windows: klik dua kali berkas ini.
cd /d "%~dp0"
if exist "runtime\\python\\pythonw.exe" (
  start "" "runtime\\python\\pythonw.exe" desktop.py
) else (
  start "" ".venv\\Scripts\\pythonw.exe" desktop.py
)
"""


# ------------------------------------------------------------------ bagian paket

def salin_kode(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in KODE_BERKAS:
        src = BASE / name
        if src.exists():
            shutil.copy2(src, out / name)
        elif name == "PANDUAN_TIM.md":
            kata("  (PANDUAN_TIM.md belum ada, dilewati)")
    for name in KODE_FOLDER:
        robo(BASE / name, out / name, xd=["__pycache__"])
    # mesin Film 3D: kode + pustaka benda/tokoh; hasil film & data manusia diurus terpisah
    bunyi = Path("studio3d") / "bunyi"   # pustaka efek suara (dibuat ElevenLabs, memakai kredit): hanya DITAMBAH,
    gerak = Path("studio3d") / "gerak"   # pustaka gerak (dirancang Claude): juga hanya DITAMBAH
    robo(BASE / "studio3d", out / "studio3d", xd=["__pycache__", BASE / "studio3d" / "out", BASE / "studio3d" / "manusia",
                                                 out / "studio3d" / "out", out / "studio3d" / "manusia",
                                                 BASE / bunyi, out / bunyi, BASE / gerak, out / gerak])
    for lib in (bunyi, gerak):           # yang sudah dibuat di salinan paket tidak pernah dihapus
        if (BASE / lib).is_dir():
            robo(BASE / lib, out / lib, mirror=False)
    robo(BASE / "remotion", out / "remotion", xd=[BASE / "remotion" / "node_modules", out / "remotion" / "node_modules",
                                                 BASE / "remotion" / "out", "__pycache__"])
    shutil.copy2(kompilasi_peluncur(), out / EXE)
    (out / BAT).write_text(BAT_ISI.replace("\n", "\r\n"), encoding="ascii")
    (out / "assets").mkdir(exist_ok=True)
    (out / "assets" / ".gitkeep").touch()
    tulis_env(out)
    tulis_panduan(out)


def _sebaris(s: str) -> str:
    """Markdown dalam satu baris -> HTML: **tebal**, *miring*, `kode`."""
    import html
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![\w*])\*([^*]+)\*(?![\w*])", r"<i>\1</i>", s)


def md_ke_html(md: str) -> str:
    """Pengubah Markdown kecil, cukup untuk PANDUAN_TIM.md: judul, paragraf, daftar, daftar bernomor, tabel."""
    out, par, lst, kind = [], [], [], ""

    def tutup():
        nonlocal par, lst, kind
        if par:
            out.append(f"<p>{_sebaris(' '.join(par))}</p>")
        if lst:
            out.append(f"<{kind}>" + "".join(f"<li>{_sebaris(' '.join(x))}</li>" for x in lst) + f"</{kind}>")
        par, lst, kind = [], [], ""

    lines = md.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"(#{1,3}) (.+)", ln)
        if m:
            tutup()
            out.append(f"<h{len(m.group(1))}>{_sebaris(m.group(2))}</h{len(m.group(1))}>")
        elif ln.startswith("|"):
            tutup()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            body = [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            out.append("<table><tr>" + "".join(f"<th>{_sebaris(c)}</th>" for c in rows[0]) + "</tr>" + "".join(
                "<tr>" + "".join(f"<td>{_sebaris(c)}</td>" for c in r) + "</tr>" for r in body) + "</table>")
            continue
        elif re.match(r"(- |\d+\. )", ln):
            want = "ul" if ln.startswith("- ") else "ol"
            if par or (lst and kind != want):
                tutup()
            kind = want
            lst.append([re.sub(r"^(- |\d+\. )", "", ln).strip()])
        elif not ln.strip():
            tutup()
        elif lst and ln.startswith(" "):
            lst[-1].append(ln.strip())          # lanjutan butir daftar
        else:
            par.append(ln.strip())
        i += 1
    tutup()
    return "\n".join(out)


PANDUAN_CSS = """body{margin:0;background:#0e1015;color:#e9ecf2;font:16px/1.65 "Segoe UI",system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:36px 22px 80px}h1{font-size:30px;margin:0 0 14px}
h2{font-size:21px;margin:38px 0 10px;padding-top:18px;border-top:1px solid #2a303c}p,li{color:#d5d9e3}
li{margin:6px 0}b{color:#fff}code{background:#1d222c;border:1px solid #2a303c;border-radius:6px;padding:1px 6px;font-size:14px}
table{border-collapse:collapse;width:100%;margin:14px 0}th,td{border:1px solid #2a303c;padding:9px 12px;text-align:left;vertical-align:top}
th{background:#161a22;color:#fff}td{color:#d5d9e3}
@media print{body{background:#fff;color:#000}p,li,td{color:#000}b,th{color:#000}th{background:#eee}code{background:#f2f2f2}}"""


def tulis_panduan(out: Path) -> None:
    """Panduan Tim.html: PANDUAN_TIM.md dalam bentuk yang enak dibaca (klik dua kali -> terbuka di browser)."""
    src = BASE / "PANDUAN_TIM.md"
    if not src.exists():
        return
    body = md_ke_html(src.read_text(encoding="utf-8"))
    (out / "Panduan Tim.html").write_text(
        f'<!doctype html>\n<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
        f'initial-scale=1"><title>Panduan Tim · {NAMA}</title><style>{PANDUAN_CSS}</style></head>\n<body><main>\n{body}\n'
        f'</main></body></html>\n', encoding="utf-8")


def tulis_env(out: Path) -> None:
    """.env paket: hanya pengaturan non-rahasia (model, suara bawaan, dll.). Tidak ada kunci di dalamnya."""
    from dotenv import dotenv_values
    asal = dotenv_values(BASE / ".env") if (BASE / ".env").exists() else {}
    nilai = {k: asal[k] for k in ENV_BOLEH if asal.get(k)}
    try:        # model & ketelitian Claude yang sedang dipakai di halaman Pengaturan API
        opsi = json.loads((BASE / "pengaturan" / "kunci.json").read_text(encoding="utf-8")).get("opsi") or {}
        if opsi.get("claude_model"):
            nilai["CLAUDE_MODEL"] = opsi["claude_model"]
        if opsi.get("claude_effort"):
            nilai["CLAUDE_EFFORT"] = opsi["claude_effort"]
    except (OSError, ValueError):
        pass
    lines = ["# Pengaturan bawaan paket (bukan rahasia). Kunci API diisi di halaman Pengaturan API, bukan di sini."]
    lines += [f"{k}={v}" for k, v in nilai.items()]
    (out / ".env").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def salin_python(out: Path, ulang: bool) -> None:
    dst = out / "runtime" / "python"
    if not perlu(dst, "_lengkap", ulang):
        kata("  Python: sudah ada")
        return
    base = Path(sys.base_prefix)
    kata(f"  Python {sys.version.split()[0]} + pustaka ...")
    lib = base / "Lib"
    robo(base, dst, xd=["__pycache__", lib / "site-packages", lib / "test", lib / "idlelib", lib / "tkinter",
                        lib / "turtledemo", lib / "ensurepip", lib / "venv", base / "Doc", base / "tcl", base / "Tools",
                        base / "Scripts", base / "include", base / "libs", base / "share"],
         xf=["NEWS.txt", "_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "*.pdb"])
    venv_sp = Path(sys.prefix) / "Lib" / "site-packages"
    robo(venv_sp, dst / "Lib" / "site-packages", xd=["__pycache__", venv_sp / "pip"])
    # jalur impor tetap (tidak terpengaruh Python/PYTHONPATH yang mungkin ada di PC tim): pustaka + folder aplikasi
    ver = f"python{sys.version_info.major}{sys.version_info.minor}"
    (dst / f"{ver}._pth").write_text("Lib\r\nDLLs\r\nLib\\site-packages\r\n..\\..\r\nimport site\r\n", encoding="ascii")
    # pustaka C++ Microsoft yang dibutuhkan beberapa pustaka Python (PC tim belum tentu punya)
    sys32 = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32"
    for name in ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
                 "msvcp140_codecvt_ids.dll", "concrt140.dll", "vcomp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"]:
        if (sys32 / name).exists() and not (dst / name).exists():
            shutil.copy2(sys32 / name, dst / name)
    (dst / "_lengkap").write_text(sys.version, encoding="utf-8")


def salin_pustaka_baru(out: Path) -> list[str]:
    """Salin PUSTAKA_BARU ke runtime paket (juga saat --kode). -> jalur relatifnya (untuk zip pembaruan)."""
    sp = Path(sys.prefix) / "Lib" / "site-packages"
    dst = out / "runtime" / "python" / "Lib" / "site-packages"
    if not dst.exists():
        return []
    hasil = []
    for pola in PUSTAKA_BARU:
        for src in sp.glob(pola):
            tujuan = dst / src.name
            if src.is_dir():
                robo(src, tujuan, xd=["__pycache__"])
            else:
                shutil.copy2(src, tujuan)
            hasil.append(tujuan.relative_to(out).as_posix())
    return hasil


def salin_node(out: Path, ulang: bool) -> None:
    dst = out / "runtime" / "node"
    if perlu(dst, "node.exe", ulang):
        node = shutil.which("node")
        if not node:
            raise SystemExit("node.exe tidak ditemukan di PC ini (dibutuhkan untuk render video satuan).")
        kata("  Node ...")
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(node, dst / "node.exe")
        for lic in ("LICENSE", "LICENSE.md"):
            if (Path(node).parent / lic).exists():
                shutil.copy2(Path(node).parent / lic, dst / lic)
    nm = out / "remotion" / "node_modules"
    if perlu(nm, "@remotion/cli/remotion-cli.js", ulang):
        kata("  Remotion (node_modules, ±900 MB) ...")
        robo(BASE / "remotion" / "node_modules", nm)


def salin_blender(out: Path, ulang: bool) -> None:
    if not perlu(out / "blender", "blender.exe", ulang):
        kata("  Blender: sudah ada")
        return
    if not (BASE / "blender" / "blender.exe").exists():
        raise SystemExit("Folder blender/ tidak ada di proyek ini.")
    kata("  Blender (±900 MB) ...")
    robo(BASE / "blender", out / "blender", xf=["blender.pdb"])


def salin_ffmpeg(out: Path, ulang: bool) -> None:
    dst = out / "ffmpeg"
    if not perlu(dst, "bin/ffmpeg.exe", ulang):
        kata("  FFmpeg: sudah ada")
        return
    # FFmpeg yang benar-benar dipakai PC ini (yang sudah teruji), bukan sekadar yang ada di folder ffmpeg/
    exe = shutil.which("ffmpeg") or str(BASE / "ffmpeg" / "bin" / "ffmpeg.exe")
    if not Path(exe).exists():
        raise SystemExit("ffmpeg.exe tidak ditemukan di PC ini.")
    kata(f"  FFmpeg ({Path(exe).parent.parent.name}) ...")
    (dst / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, dst / "bin" / "ffmpeg.exe")
    for extra in ("LICENSE", "LICENSE.txt", "README.txt"):
        if (Path(exe).parent.parent / extra).exists():
            shutil.copy2(Path(exe).parent.parent / extra, dst / extra)


def salin_manusia(out: Path, ulang: bool) -> None:
    src, dst = BASE / "studio3d" / "manusia", out / "studio3d" / "manusia"
    if not (src / "dasar").is_dir():
        kata("  data manusia realistis: tidak ada di PC ini (dilewati)")
        return
    if perlu(dst, "dasar/3dobjs/base.obj", ulang):
        kata("  data manusia realistis (±390 MB) ...")
        robo(src, dst, xd=[src / "_unduhan", src / "cache"])


# ------------------------------------------------------------------ pemeriksaan & zip

def _rahasia() -> list[bytes]:
    """Nilai kunci/token milik PC ini (hanya untuk dicari di paket; tidak pernah dicetak)."""
    found: set[str] = set()
    env = BASE / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*#?\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", line)
            if m and re.search(r"KEY|SECRET|TOKEN|PASSWORD", m.group(1), re.I):
                found.add(m.group(2).strip().strip("'\""))

    def walk(x, key=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, str(k))
        elif isinstance(x, list):
            for v in x:
                walk(v, key)
        elif (isinstance(x, str) and re.search(r"nilai|token|secret|refresh|client_id|key", key, re.I)
              and not x.startswith(("http://", "https://"))):      # alamat (mis. token_uri) bukan rahasia
            found.add(x.strip())

    for p in [BASE / "pengaturan" / "kunci.json", *(BASE / "channel").glob("*.json")]:
        try:
            walk(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return [s.encode("utf-8") for s in found if len(s) >= 16]


def periksa(out: Path) -> None:
    """Batalkan kalau ada rahasia PC ini di dalam paket (kode, templat, pengaturan bawaan, pustaka benda)."""
    for rel in ("kunci_impor.json", "channel/client_secret.json", "channel/youtube_token.json"):
        if (out / rel).exists():
            raise SystemExit(f"BATAL: {rel} ada di dalam paket. Hapus dulu berkas itu dari {out}.")
    secrets = _rahasia()
    n = 0
    for d, dirs, files in os.walk(out):
        rel = Path(d).relative_to(out).as_posix() + "/"
        if rel.startswith(BERAT) or rel.startswith(PRIBADI):
            dirs[:] = []
            continue
        for f in files:
            p = Path(d) / f
            if p.stat().st_size > 5_000_000:
                continue
            n += 1
            data = p.read_bytes()
            if any(s in data for s in secrets):
                raise SystemExit(f"BATAL: berkas {p.relative_to(out)} berisi kunci/token milik PC ini. Paket tidak aman dibagikan.")
    kata(f"  pemeriksaan rahasia: {n} berkas diperiksa terhadap {len(secrets)} kunci/token PC ini -> bersih")


def data_pribadi(out: Path) -> list[str]:
    """Data pribadi PC ini yang ada di FOLDER paket karena aplikasinya pernah dijalankan dari sana (zip tidak memuatnya)."""
    ada = []
    try:
        data = json.loads((out / "pengaturan" / "kunci.json").read_text(encoding="utf-8"))
        n = sum(1 for v in (data.get("kunci") or {}).values() for e in v if e.get("jenis") == "api" and e.get("nilai"))
        if n:
            ada.append(f"{n} kunci API (pengaturan/kunci.json)")
    except (OSError, ValueError, AttributeError):
        pass

    def isi(rel: str) -> int:
        d = out / rel
        return sum(1 for p in d.iterdir() if p.name != ".gitkeep") if d.is_dir() else 0

    for rel, apa in (("channel", "login/riwayat YouTube"), ("projects", "proyek video"), ("studio3d/out", "film"),
                     ("assets", "berkas musik")):
        if isi(rel):
            ada.append(f"{apa} ({rel}/)")
    return ada


def buat_zip(out: Path, dest: Path, hanya_kode: bool = False, tambahan: tuple = ()) -> None:
    kata(f"  menulis {dest.name} ...")
    tmp = dest.with_suffix(".zip.tmp")
    n = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=5, allowZip64=True) as z:
        for d, dirs, files in os.walk(out):
            rel = Path(d).relative_to(out).as_posix() + "/"
            ikut = any(rel == t + "/" or rel.startswith(t + "/") for t in tambahan)
            if not ikut and hanya_kode and rel.startswith(BERAT) and any(t.startswith(rel) for t in tambahan):
                # folder di atas pustaka baru: hanya berkas yang memang termasuk pustaka baru
                for f in files:
                    if (rel + f) in tambahan:
                        z.write(Path(d) / f, rel + f)
                        n += 1
                dirs[:] = [x for x in dirs if any(t == rel + x or t.startswith(rel + x + "/") for t in tambahan)]
                continue
            if rel != "./" and not ikut and (rel.startswith(PRIBADI) or (hanya_kode and rel.startswith(BERAT))):
                dirs[:] = []
                continue
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for f in files:
                if f.endswith((".log", ".pyc")) or f in ("kunci_impor.json", "desktop.lock"):
                    continue
                if hanya_kode and rel == "./" and f == ".env":
                    continue            # pembaruan kode tidak menimpa pengaturan bawaan di PC tim
                p = Path(d) / f
                z.write(p, (Path(NAMA) / p.relative_to(out)).as_posix() if not hanya_kode else p.relative_to(out).as_posix())
                n += 1
    os.replace(tmp, dest)
    kata(f"  {dest.name}: {n} berkas, {dest.stat().st_size / 1e6:.0f} MB")


def main() -> None:
    ap = argparse.ArgumentParser(description="Buat paket aplikasi desktop Studio Video AI")
    ap.add_argument("--zip", action="store_true", help="buat juga satu berkas zip")
    ap.add_argument("--kode", action="store_true", help="hanya perbarui kode + zip pembaruan kecil")
    ap.add_argument("--tanpa-manusia", action="store_true", help="lewati data manusia realistis")
    ap.add_argument("--ulang", action="store_true", help="salin ulang semua bagian berat")
    a = ap.parse_args()
    t0, v = time.time(), versi()
    kata(f"Paket {NAMA} versi {v} -> {OUT}")
    salin_kode(OUT)
    kata("  kode aplikasi: selesai")
    baru = salin_pustaka_baru(OUT)
    if baru:
        kata(f"  pustaka Python baru: {len(baru)} bagian")
    if not a.kode:
        salin_python(OUT, a.ulang)
        salin_node(OUT, a.ulang)
        salin_blender(OUT, a.ulang)
        salin_ffmpeg(OUT, a.ulang)
        if not a.tanpa_manusia:
            salin_manusia(OUT, a.ulang)
    periksa(OUT)
    if a.kode:
        buat_zip(OUT, DIST / f"Pembaruan-{v}.zip", hanya_kode=True, tambahan=tuple(baru))
    elif a.zip:
        buat_zip(OUT, DIST / f"Studio-Video-AI-{v}.zip")
    kata(f"Selesai dalam {time.time() - t0:.0f} detik. Ukuran folder: {ukuran(OUT) / 1e3:.2f} GB")
    if a.kode or a.zip:
        kata(f"Bagikan ke tim: berkas ZIP di {DIST} — lalu kunci API lewat tombol Ekspor di halaman Pengaturan API.")
    else:
        kata("Untuk dibagikan ke tim: jalankan lagi dengan --zip lalu kirim berkas zip-nya.")
    pribadi = data_pribadi(OUT)
    if pribadi:
        kata("PERINGATAN: jangan membagikan atau menyalin FOLDER paketnya. Aplikasi pernah dijalankan dari folder itu, "
             "jadi di dalamnya ada data pribadi PC ini: " + "; ".join(pribadi) + ". Berkas zip TIDAK memuatnya.")
    else:
        kata("Yang dibagikan zip-nya, bukan foldernya: begitu aplikasi dijalankan dari folder itu, kunci dan hasil "
             "kerja tersimpan di dalamnya.")


if __name__ == "__main__":
    main()
