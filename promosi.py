"""Video produk (halaman 🎬 Video Produk, 2.28): video promosi pendek TANPA narasi dari aset realistis pustaka.

Claude menjadi sutradaranya (bidikan kamera, kapan tiap benda masuk dan dengan cara apa, efek cahaya), Blender
merendernya (mesin cepat). Sejak 2.32 panggungnya juga dirancang Claude dari arahan pengguna (kode panggung), lalu
diperiksa mesin (kesalahan dikirim balik ke Claude) dan ditinjau Claude dari beberapa gambar uji sebelum render
panjangnya. Produknya sendiri tidak pernah diubah: hanya digerakkan, disinari, dibidik.
Folder kerja tiap video: studio3d/out/promosi_<id>/
  minta.json    permintaan (aset, durasi, bentuk, mutu, panggung, arahan; panggung "bebas" = dirancang dari arahan
                (2.32), "air"/"polos" = panggung siap pakai video 2.31, tanpa "panggung" = studio polos)
  koreo.json    koreografi tulisan Claude yang sudah dirapikan (dipakai lagi oleh "Render ulang", tanpa Claude)
  status.json   status pekerjaan terakhir
  video.mp4     hasilnya, sampul.jpg = gambar sampulnya
Satu video dalam satu waktu; boleh berjalan bersamaan dengan film atau pembuatan aset (hanya lebih lambat)."""
import os
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

import pustaka
from agents import blender_agent as B
from agents import promosi_studio as P
from projects_store import process_alive, read_json, write_json  # noqa: F401 (read_json dipakai app.py)

ID_RE = re.compile(r"^v\d{8}_\d{6}(?:_\d{1,2})?$")
BERKAS = ("video.mp4", "sampul.jpg")       # berkas folder kerja yang boleh dibuka halaman
MODES = {"buat": "Membuat video produk", "render": "Merender ulang video produk"}
LOG_KEEP = 200

_lock = threading.Lock()
_tulis = threading.Lock()
_aktif: dict = {"id": None, "batal": False}
_status: dict[str, dict] = {}


# ------------------------------------------------------------------ berkas
def _cek(vid: str) -> None:
    if not ID_RE.match(vid or ""):
        raise ValueError("Video tidak dikenal")


def kerja(vid: str) -> Path:
    _cek(vid)
    return B.OUT_DIR / f"promosi_{vid}"


def servable(vid: str, name: str) -> bool:
    return name in BERKAS and (kerja(vid) / name).is_file()


def busy() -> str | None:
    """Id video yang sedang dikerjakan server ini (None kalau tidak ada)."""
    with _lock:
        return _aktif["id"]


# ------------------------------------------------------------------ status pekerjaan
def status(vid: str) -> dict:
    with _lock:
        st = dict(_status[vid]) if vid in _status else None
        here = _aktif["id"] == vid
    if st is None:
        st = read_json(kerja(vid) / "status.json") or {"state": "idle", "progress": 0, "message": "", "log": []}
    st.pop("plog", None)
    st["running"] = here
    if st.get("state") == "running" and not here:
        proc = st.get("proc")
        if proc and proc != os.getpid() and process_alive(proc):
            st["running"] = st["external"] = True
        else:
            st["state"] = "error"
            st["message"] = "Proses terhenti karena aplikasi ditutup atau dijalankan ulang. Klik tombolnya lagi."
    return st


def _set(vid: str, collapse: bool = False, **kw) -> None:
    with _lock:
        st = dict(_status.get(vid) or {})
        log = list(st.get("log", []))
        msg = kw.get("message")
        if msg:
            line = f"{time.strftime('%H:%M:%S')}  {str(msg).rstrip()}"
            if collapse and st.get("plog") and log and log[-1][10:22] == str(msg).rstrip()[:12]:
                log[-1] = line
            else:
                log.append(line)
            st["plog"] = collapse
            kw["message"] = str(msg).strip().splitlines()[0][:300] if str(msg).strip() else ""
        st.update(kw)
        st["log"] = log[-LOG_KEEP:]
        st["updated"] = time.time()
        st["proc"] = os.getpid()
        _status[vid] = st
        snapshot = dict(st)
    with _tulis:
        try:
            d = kerja(vid)
            if d.is_dir():      # video yang baru saja dihapus tidak dibuat lagi oleh pesan terakhirnya
                write_json(d / "status.json", snapshot)
        except OSError:
            pass


# ------------------------------------------------------------------ daftar
def aset_pilihan() -> list[dict]:
    """Aset REALISTIS yang sudah jadi (bisa dijadikan video produk), terbaru dulu."""
    return [{"id": a["id"], "nama": a["nama"], "gambar": a.get("gambar"), "deskripsi": a.get("deskripsi") or ""}
            for a in pustaka.daftar() if a["jenis"] == "benda" and a.get("jadi") and a.get("realis")]


def _berkas_url(vid: str, name: str) -> dict | None:
    p = kerja(vid) / name
    return {"url": f"/promosi/{vid}/file/{name}", "v": int(p.stat().st_mtime)} if p.is_file() else None


def _baris(vid: str, minta: dict) -> dict:
    st = status(vid)
    return {"id": vid, "aset": minta.get("aset") or "", "nama": minta.get("nama") or minta.get("aset") or vid,
            "durasi": minta.get("durasi"), "bentuk": minta.get("bentuk") or "tegak", "mutu": minta.get("mutu") or "cepat",
            "fps": P.fps_mutu(minta.get("mutu") or "cepat", minta.get("fps")),
            "panggung": minta.get("panggung") if (minta.get("panggung") in P.PANGGUNG or minta.get("panggung") == "bebas")
            else "polos",
            "waktu": minta.get("dibuat") or 0, "sampul": _berkas_url(vid, "sampul.jpg"),
            "jadi": (kerja(vid) / "video.mp4").is_file(), "running": st["running"],
            "gagal": st.get("state") == "error" and not st["running"]}


def daftar() -> list[dict]:
    """Semua video produk (terbaru dulu), termasuk yang masih dibuat atau gagal dibuat."""
    out = []
    if B.OUT_DIR.exists():
        for p in B.OUT_DIR.glob("promosi_*/minta.json"):
            vid = p.parent.name[len("promosi_"):]
            m = read_json(p)
            if ID_RE.match(vid) and isinstance(m, dict) and m.get("id") == vid:
                out.append(_baris(vid, m))
    return sorted(out, key=lambda v: v["waktu"], reverse=True)


def lihat(vid: str) -> dict | None:
    """Semua yang ditampilkan halaman satu video. None kalau video itu tidak ada."""
    d = kerja(vid)
    minta = read_json(d / "minta.json")
    if not isinstance(minta, dict) or minta.get("id") != vid:
        return None
    koreo = read_json(d / "koreo.json") or {}
    out = _baris(vid, minta)
    spec = pustaka.muat("benda", minta["aset"]) if pustaka.ID_RE.match(str(minta.get("aset") or "")) else None
    out.update(
        catatan=minta.get("catatan") or "", video=_berkas_url(vid, "video.mp4"), status=status(vid), sibuk=busy(),
        blender=bool(B.find_blender()), aset_ada=bool(spec and spec.get("realis")),
        bentuk_label=P.BENTUK.get(out["bentuk"], P.BENTUK["tegak"])[0], mutu_label=P.MUTU.get(out["mutu"], ""),
        panggung_label=P.PANGGUNG.get(out["panggung"]) or "Dirancang dari arahan",
        koreo=bool(koreo.get("kamera")), ringkasan=[str(x) for x in koreo.get("ringkasan") or []][:6],
        isi={"bidikan": len(koreo.get("kamera") or []),
             "gerak": sorted({str(g.get("jenis")) for g in koreo.get("gerak") or []}),
             "efek": sorted({str(e.get("jenis")) for e in koreo.get("efek") or []})},
        ukuran=P.BENTUK.get(out["bentuk"], P.BENTUK["tegak"])[1])
    return out


# ------------------------------------------------------------------ membuat
def _durasi(v) -> int:
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return 12
    return v if v in P.DURASI else 12


def _fps(v) -> int | None:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if v in P.FPS_PILIH else None


def buat(aset: str, durasi=12, bentuk: str = "tegak", mutu: str = P.MUTU_BAWAAN, catatan: str = "", fps=None) -> str:
    """Daftarkan video baru (folder kerja + minta.json). Mengembalikan id-nya; pekerjaannya dimulai dengan mulai().
    Panggung, kamera dan gaya gambarnya dirancang Claude dari `catatan` (arahan pengguna)."""
    aset = str(aset or "")
    spec = pustaka.muat("benda", aset) if pustaka.ID_RE.match(aset) else None
    if not spec or not spec.get("realis") or not spec.get("kode"):
        raise ValueError("Pilih dulu aset realistis yang akan dijadikan video.")
    with _lock:
        vid, k = "v" + time.strftime("%Y%m%d_%H%M%S"), 2
        base = vid
        while (B.OUT_DIR / f"promosi_{vid}").exists():
            vid, k = f"{base}_{k}", k + 1
        d = B.OUT_DIR / f"promosi_{vid}"
        d.mkdir(parents=True)
    write_json(d / "minta.json", {
        "id": vid, "aset": aset, "nama": spec.get("nama") or aset, "durasi": _durasi(durasi),
        "bentuk": bentuk if bentuk in P.BENTUK else "tegak", "mutu": mutu if mutu in P.MUTU else P.MUTU_BAWAAN,
        "panggung": "bebas", **({"fps": _fps(fps)} if _fps(fps) else {}),
        "catatan": str(catatan or "").strip()[:P.CATATAN_MAKS], "dibuat": time.time()})
    return vid


def catat(vid: str, msg: str) -> None:
    """Tampilkan pesan di halaman video tanpa menjalankan apa pun (mis. pekerjaan belum bisa dimulai)."""
    _set(vid, state="idle", progress=0, message=msg)


def mulai(vid: str, mode: str, **params) -> str | None:
    """Mulai pekerjaan video di latar belakang. Mengembalikan pesan kesalahan, atau None kalau berhasil dimulai."""
    import films   # (diimpor di sini: films mengimpor pustaka, yang ikut dimuat modul ini)
    _cek(vid)
    if mode not in MODES:
        return "Pekerjaan tidak dikenal."
    minta = read_json(kerja(vid) / "minta.json")
    if not isinstance(minta, dict):
        return "Video ini tidak ditemukan."
    if status(vid).get("external"):
        return "Video ini sedang dikerjakan proses lain."
    old = films.stale_code()
    if old:
        return films.RESTART.format(name=old).replace("lalu klik Lanjutkan", "lalu klik tombolnya lagi")
    if not B.find_blender():
        return "Blender belum ada. Unduh Blender portable (zip) dan ekstrak ke folder 'blender' proyek ini."
    if mode == "render" and not (read_json(kerja(vid) / "koreo.json") or {}).get("kamera"):
        return "Video ini belum punya koreografi. Klik \"Coba lagi\" supaya Claude menulisnya dulu."
    if pustaka.busy() == f"benda:{minta.get('aset')}":
        return "Aset video ini sedang dikerjakan di halaman Aset. Tunggu sampai selesai dulu."
    with _lock:
        if _aktif["id"]:
            return ("Video ini masih dikerjakan." if _aktif["id"] == vid
                    else "Video produk lain masih dikerjakan. Tunggu sampai selesai dulu.")
        _aktif["id"], _aktif["batal"] = vid, False
        _status.pop(vid, None)
    threading.Thread(target=_run, args=(vid, mode, params), daemon=True).start()
    return None


def batal(vid: str) -> bool:
    """Hentikan pekerjaan video yang sedang berjalan (Blender berhenti seketika; panggilan Claude yang sedang
    berjalan selesai dulu, hasilnya tidak dipakai). True kalau memang ada yang dihentikan."""
    _cek(vid)
    with _lock:
        if _aktif["id"] != vid:
            return False
        _aktif["batal"] = True
    B.stop_renders(kerja(vid))
    return True


class _Batal(Exception):
    pass


def _cek_batal() -> None:
    with _lock:
        if _aktif["batal"]:
            raise _Batal()


def _produk(spec: dict, ids: list[str]) -> str:
    """Id pemain yang merupakan PRODUK-nya: bagian pertama susunan (lihat pustaka._buat_realis), atau aset itu sendiri."""
    for b in ((spec.get("studio") or {}).get("bagian") or []):
        if b in ids:
            return b
    return ids[0] if ids else spec["id"]


def _run(vid: str, mode: str, params: dict) -> None:
    d = kerja(vid)
    _set(vid, state="running", mode=mode, progress=0, started=time.time(), message=f"Mulai: {MODES[mode]}")
    batas = [0, 100]

    def log(msg) -> None:
        if str(msg).startswith("WARNING") or not str(msg).startswith("INFO"):
            _set(vid, message=str(msg))

    def tahap(frac: float, msg: str = "") -> None:
        kw = {"progress": int(batas[0] + (batas[1] - batas[0]) * min(max(frac, 0.0), 1.0))}
        if msg:
            kw["message"] = msg
        _set(vid, collapse=True, **kw)

    try:
        minta = read_json(d / "minta.json") or {}
        ubah = {k: params[k] for k, pilihan in (("mutu", P.MUTU),)
                if mode == "render" and params.get(k) in pilihan and params[k] != minta.get(k)}
        if mode == "render" and _fps(params.get("fps")) and _fps(params.get("fps")) != minta.get("fps"):
            ubah["fps"] = _fps(params.get("fps"))   # pilihan yang tampil di layar, apa pun mutunya
        if ubah:      # render ulang dengan mutu / gambar per detik lain
            minta.update(ubah)
            write_json(d / "minta.json", minta)
        spec = pustaka.muat("benda", str(minta.get("aset") or ""))
        if not spec or not spec.get("realis"):
            raise RuntimeError("Aset video ini sudah tidak ada di pustaka.")
        durasi, bentuk, mutu = float(_durasi(minta.get("durasi"))), minta.get("bentuk") or "tegak", minta.get("mutu") or "cepat"
        panggung = minta.get("panggung") if (minta.get("panggung") in P.PANGGUNG or minta.get("panggung") == "bebas") \
            else "polos"      # video lama tanpa kunci ini: studio polos
        koreo = read_json(d / "koreo.json") or {}
        if mode == "buat" or not koreo.get("kamera"):
            batas[:] = [0, 4]
            tahap(0.2, "Blender membaca susunan asetnya ...")
            mentah = P.ukur_pemain(spec, d / "ukur", log=lambda _m: None)
            shutil.rmtree(d / "ukur", ignore_errors=True)
            ids = sorted({p["id"] for p in mentah.get("pemain") or []})
            nama = {i: (pustaka.muat("benda", i) or {}).get("nama") or i for i in ids if pustaka.ID_RE.match(i)}
            pemain = P.ringkas_pemain(mentah, nama)
            produk = _produk(spec, [p["id"] for p in pemain["pemain"]])
            _cek_batal()
            batas[:] = [4, 10]
            tahap(0.2, "Claude merancang panggung, cahaya, kamera, gerak dan efeknya ..." if panggung == "bebas"
                  else "Claude menulis koreografinya (kamera, gerak, efek) ...")
            foto = pustaka.kerja("benda", spec["id"]) / "foto.jpg"
            psp = pustaka.muat("benda", produk) if pustaka.ID_RE.match(produk) else spec
            keliling = "belakang" in ((psp or {}).get("gambar") or {})
            koreo = P.rancang_koreo(spec, pemain, produk, durasi, bentuk, minta.get("catatan") or "",
                                    [foto] if foto.is_file() else None, keliling=keliling, panggung=panggung,
                                    hiasan=_hiasan(), log=log)
            write_json(d / "koreo.json", koreo)
            for baris in koreo.get("ringkasan") or []:
                _set(vid, message=f"   {baris}")
            _cek_batal()
            if koreo.get("panggung_kode"):
                batas[:] = [10, 16]
                koreo = _siapkan_panggung(vid, d, spec, koreo, bentuk, durasi, minta.get("catatan") or "", tahap, log)
                write_json(d / "koreo.json", koreo)
                _cek_batal()
        batas[:] = [16 if koreo.get("panggung_kode") and mode == "buat" else 12, 99]
        scene = P.adegan_promosi(spec, koreo, bentuk, mutu, durasi, panggung, minta.get("fps"))
        tahap(0.0, "Blender menyiapkan adegannya ...")
        t0 = time.time()

        def maju(a: int, b: int) -> None:
            sisa = (time.time() - t0) / max(a, 1) * (b - a)
            tahap(a / max(1, b), f"Blender merender gambar {a}/{b} (kira-kira {max(1, round(sisa / 60))} menit lagi) ...")

        try:
            hasil = P.render_promosi(scene, koreo, d, log=log, progress=maju)
        except RuntimeError:
            _cek_batal()
            raise
        _cek_batal()
        _set(vid, state="done", progress=100,
             message=f"Selesai ✓ ({hasil['frames']} gambar, {round(hasil['seconds'] / 60)} menit render)")
    except _Batal:
        shutil.rmtree(d / "frames", ignore_errors=True)
        _set(vid, state="idle", progress=0, message="Dihentikan. Klik tombolnya lagi untuk melanjutkan.")
    except Exception as e:  # noqa: BLE001 - kesalahan apa pun ditampilkan di halaman
        text = str(e).strip() or e.__class__.__name__
        if "\n" in text:
            _set(vid, message=text[-2000:])
        _set(vid, state="error", message=f"Error: {text.splitlines()[0][:300]}")
        try:
            traceback.print_exc()
        except UnicodeError:
            pass
    finally:
        with _lock:
            _aktif["id"], _aktif["batal"] = None, False


def _hiasan() -> list[tuple]:
    """Aset pustaka (benda rinci berkode) yang boleh dipakai sutradara sebagai hiasan panggung: (id, nama, lebar, tinggi)."""
    out = []
    for spec in pustaka._pustaka("benda"):
        if spec.get("kode") and pustaka.ID_RE.match(str(spec.get("id") or "")):
            w, h = B.prop_size(spec)
            out.append((spec["id"], str(spec.get("nama") or spec["id"]).replace("\n", " ")[:60], w, h))
    return sorted(out)


def _bersih(galat: list) -> str:
    return "; ".join(str(g) for g in galat[:2])[:300]


def _siapkan_panggung(vid, d: Path, spec: dict, koreo: dict, bentuk: str, durasi: float, catatan: str, tahap, log) -> dict:
    """Sebelum render panjang: (1) mesin menjalankan kode panggungnya; kesalahan dikirim balik ke Claude untuk
    diperbaiki; (2) beberapa gambar uji cepat diperlihatkan ke Claude, yang boleh memperbaiki panggungnya."""
    cek = d / "cek"
    try:
        tahap(0.05, "Mesin memeriksa panggung rancangan Claude ...")
        galat = P.galat_panggung(spec, koreo, cek, bentuk, durasi)
        for n in range(P.PERCOBAAN_PERBAIKI):
            if not galat:
                break
            _set(vid, message=f"Kode panggung belum berjalan bersih ({_bersih(galat)}); "
                              f"Claude memperbaikinya ...")
            _cek_batal()
            koreo = dict(koreo, panggung_kode=P.perbaiki_panggung(koreo["panggung_kode"], galat, spec, koreo, catatan))
            galat = P.galat_panggung(spec, koreo, cek, bentuk, durasi)
        if galat:
            _set(vid, message=f"Peringatan: sebagian panggung tidak bisa dibangun ({_bersih(galat)}); bagian "
                              f"lainnya tetap dipakai.")
        _cek_batal()
        tahap(0.35, "Blender membuat beberapa gambar uji panggungnya ...")
        fps = int((P.MUTU_ATUR["cepat"]).get("fps") or 24)
        n = int(round(durasi * fps))
        mulai = sorted({max(1, int(round(float(sh.get("mulai") or 0) * fps)) + 1) for sh in koreo.get("kamera") or []})
        batas_ = mulai[1:] + [n]
        tengah = [int((a + b) / 2) for a, b in zip(mulai, batas_)]
        pilih = sorted({tengah[0], tengah[len(tengah) // 2], max(1, n - int(0.6 * fps))}) if tengah else [n // 2]
        scene = P.adegan_promosi(spec, koreo, bentuk, "cepat", durasi)
        res = B.render(scene, cek, preview=True, stills=pilih, log=lambda _m: None)
        gambar = [p for p in res.get("images") or []][:4]
        if not gambar:
            return koreo
        _cek_batal()
        tahap(0.6, "Claude meninjau gambar uji panggungnya ...")
        hasil = P.tinjau_panggung(koreo["panggung_kode"], gambar, koreo, catatan)
        if hasil["baik"] or not hasil["panggung"]:
            _set(vid, message="Claude puas dengan panggungnya.")
            return koreo
        for m in hasil["masalah"]:
            _set(vid, message=f"   Diperbaiki: {m}")
        baru = dict(koreo, panggung_kode=hasil["panggung"])
        galat = P.galat_panggung(spec, baru, cek, bentuk, durasi)
        if galat:
            baru = dict(baru, panggung_kode=P.perbaiki_panggung(baru["panggung_kode"], galat, spec, baru, catatan))
            if P.galat_panggung(spec, baru, cek, bentuk, durasi):
                _set(vid, message="Perbaikan panggung tidak berjalan bersih; rancangan pertamanya yang dipakai.")
                return koreo
        return baru
    finally:
        shutil.rmtree(cek, ignore_errors=True)


def hapus(vid: str) -> None:
    """Hapus video ini beserta folder kerjanya (asetnya di pustaka tidak disentuh)."""
    d = kerja(vid)
    if status(vid)["running"]:
        raise ValueError("Video ini masih dikerjakan. Hentikan dulu.")
    if not (d / "minta.json").is_file() or d.parent.resolve() != B.OUT_DIR.resolve():
        raise ValueError("Video tidak dikenal")
    shutil.rmtree(d, ignore_errors=True)
    with _lock:
        _status.pop(vid, None)
