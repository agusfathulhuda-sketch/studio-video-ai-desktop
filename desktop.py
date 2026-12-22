"""Studio Video AI sebagai APLIKASI DESKTOP: server-nya dijalankan diam-diam dan tampil di jendela sendiri.

Dipanggil oleh "Studio Video AI.exe" (peluncur kecil) atau langsung:  pythonw desktop.py

Cara kerjanya:
- Server Flask yang sama dengan `app.py` berjalan di proses ini pada port lokal tersendiri (127.0.0.1 saja).
- Jendelanya adalah jendela Windows asli (pywebview + WebView2, mesin tampilan yang sudah ada di Windows 10/11),
  dijalankan sebagai proses anak: `pythonw desktop.py --jendela <url>`. Kalau pywebview atau WebView2 tidak bisa
  dipakai, proses anak keluar dengan kode 3 dan aplikasi memakai jendela aplikasi Microsoft Edge (mode --app), lalu
  Chrome, lalu browser bawaan.
- Membuka aplikasi untuk kedua kalinya hanya membuka jendela baru ke server yang sudah berjalan (lewat berkas tanda
  pengaturan/jendela_baru, supaya proses utama mengawasi semua jendelanya).
- Menutup jendela: kalau tidak ada yang sedang diproses, aplikasi berhenti. Kalau ada film/video yang masih diproses,
  pengguna ditanya: biarkan selesai di latar belakang (aplikasi berhenti sendiri sesudahnya) atau hentikan sekarang.

Catatan proses: pengaturan/desktop.log
Uji tanpa jendela: set STUDIO_TANPA_JENDELA=1 (server tetap jalan; berhenti dengan menghentikan prosesnya).
"""
import ctypes
import hashlib
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

TITLE = "Studio Video AI"
DATA = BASE / "pengaturan"
LOCK = DATA / "desktop.lock"
LOG = DATA / "desktop.log"
MINTA = DATA / "jendela_baru"      # tanda dari pembukaan kedua: "buka satu jendela lagi"
PORTS = range(5610, 5640)          # port lokal milik aplikasi desktop (server pengembangan `app.py` memakai 5000)
FOLDER_ID = hashlib.sha1(str(BASE).lower().encode("utf-8")).hexdigest()[:16]     # sama dengan FOLDER_ID di app.py
HEADLESS = os.environ.get("STUDIO_TANPA_JENDELA") == "1"
STATE = {"proc": None, "jendela": [], "edge": False}   # proses jendela asli yang diawasi; edge = pernah memakai Edge
GRACE = float(os.environ.get("STUDIO_MASA_TUNGGU") or 60)   # detik menunggu kabar pertama dari jendela (diperpendek saat uji)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MB_OK, MB_YESNO, MB_ICONERROR, MB_ICONQUESTION, MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x0, 0x4, 0x10, 0x20, 0x40000, 0x10000, 6


def message(text: str, flags: int = MB_OK) -> int:
    try:
        return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | MB_TOPMOST | MB_SETFOREGROUND)
    except Exception:  # noqa: BLE001 - bukan Windows / tanpa layar
        print(text, flush=True)
        return 0


def setup_log() -> None:
    """pythonw tidak punya konsol: semua keluaran ditulis ke pengaturan/desktop.log (dipotong di 2 MB)."""
    DATA.mkdir(exist_ok=True)
    if sys.stdout is None or sys.stderr is None or not sys.stdout.isatty():
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".log.1"))
        sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)    # tanpa satu baris per permintaan


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}", flush=True)


def answers(port: int) -> dict | None:
    """Server Studio Video AI yang menjawab di port ini (None kalau bukan / tidak ada)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/_version", timeout=3) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data if data.get("app") == "studio-video-ai" else None
    except Exception:  # noqa: BLE001
        return None


def disk_version() -> str:
    """APP_VERSION kode yang terpasang di folder ini (dibaca dari app.py tanpa mengimpornya)."""
    try:
        m = re.search(r'^APP_VERSION = "([^"]+)"', (BASE / "app.py").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def busy_of(port: int) -> list[str]:
    """Pekerjaan yang sedang berjalan di server lama (versi lama tanpa /api/_aktivitas: tidak diketahui)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/_aktivitas", timeout=3) as r:
            return [str(x) for x in json.loads(r.read().decode("utf-8")).get("aktif") or []]
    except Exception:  # noqa: BLE001
        return []


def replace_old(port: int, old: str, new: str) -> bool:
    """Server versi LAMA folder ini masih berjalan (mis. aplikasinya ditimpa paket pembaruan saat masih terbuka atau
    masih menyelesaikan film di latar belakang). Jendela baru jangan menyambung ke sana: halaman-halaman baru akan
    404. Tanya pengguna, lalu hentikan server lama. -> True kalau server lama sudah berhenti."""
    busy = busy_of(port)
    log(f"Server versi lama {old} masih berjalan di port {port}; kode terpasang versi {new}.")
    teks = (f"{TITLE} versi lama ({old}) masih berjalan di latar belakang, padahal versi {new} sudah terpasang.\n\n"
            + (f"Yang masih diproses di versi lama: {', '.join(busy)}.\n\n" if busy else "")
            + "Ya = tutup versi lama lalu buka versi baru. Film yang sedang diproses ikut berhenti dan bisa "
              "dilanjutkan nanti dengan tombol Lanjutkan.\n\n"
              "Tidak = jangan buka apa-apa dulu (buka lagi aplikasinya setelah versi lama selesai).")
    if HEADLESS:   # uji tanpa jendela: tidak ada yang bisa menjawab, anggap Ya
        log("Uji tanpa jendela: versi lama dihentikan tanpa bertanya.")
    elif message(teks, MB_YESNO | MB_ICONQUESTION) != IDYES:
        log("Pengguna memilih: jangan tutup versi lama.")
        return False
    pid = int(read_lock().get("pid") or (answers(port) or {}).get("pid") or 0)
    if pid and pid != os.getpid():
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(30):
        if not answers(port):
            LOCK.unlink(missing_ok=True)
            log("Server versi lama sudah berhenti.")
            return True
        time.sleep(0.5)
    message(f"Versi lama {TITLE} tidak bisa ditutup. Mulai ulang komputer, lalu buka aplikasinya lagi.",
            MB_OK | MB_ICONERROR)
    return False


def read_lock() -> dict:
    try:
        return json.loads(LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def running() -> int:
    """Port server aplikasi INI (folder ini) yang sedang berjalan; 0 kalau tidak ada."""
    old = read_lock()
    port = int(old.get("port") or 0)
    if not port:
        return 0
    data = answers(port)
    return port if data and data.get("pid") == old.get("pid") else 0


def only_one() -> bool:
    """True kalau proses ini satu-satunya (per folder aplikasi). Pegangannya sengaja tidak dilepas sampai proses selesai."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        name = "StudioVideoAI_" + FOLDER_ID
        ctypes.set_last_error(0)
        globals()["_mutex"] = k32.CreateMutexW(None, 0, name)
        return ctypes.get_last_error() != 183          # ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001
        return True


def free_port() -> int:
    for port in PORTS:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"Semua port {PORTS.start}-{PORTS.stop - 1} sedang dipakai program lain.")


def find_browser() -> str | None:
    """Edge (ada di semua Windows 10/11) lebih dulu, lalu Chrome: keduanya punya mode jendela aplikasi (--app)."""
    roots = [os.environ.get(k) for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
        for root in roots:
            if root and (Path(root) / rel).exists():
                return str(Path(root) / rel)
    return None


def window_exe() -> str:
    """Python tanpa konsol untuk proses jendela (pythonw.exe di sebelah python.exe kalau ada)."""
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def native_window(url: str) -> subprocess.Popen | None:
    """Jendela Windows asli (pywebview) sebagai proses anak. None kalau pywebview tidak terpasang."""
    import importlib.util
    if importlib.util.find_spec("webview") is None:
        return None
    try:
        proc = subprocess.Popen([window_exe(), str(BASE / "desktop.py"), "--jendela", url], cwd=str(BASE),
                                creationflags=NO_WINDOW)
    except OSError as e:
        log(f"Jendela asli tidak bisa dijalankan: {e}")
        return None
    STATE["jendela"].append(proc)
    return proc


def open_window(port: int, asli: bool = True) -> subprocess.Popen | None:
    """Buka jendela aplikasi ke server di port ini. -> proses jendelanya (None kalau memakai browser bawaan)."""
    if HEADLESS:
        return None
    url = f"http://127.0.0.1:{port}/"
    if asli and os.environ.get("STUDIO_JENDELA") != "edge":
        proc = native_window(url)
        if proc is not None:
            return proc
    STATE["edge"] = True
    exe = find_browser()
    if not exe:
        webbrowser.open(url)
        return None
    # profil jendela disimpan di folder pengguna Windows (bukan di folder aplikasi): tidak ikut tersalin/terbagi
    profile = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "StudioVideoAI" / "jendela"
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                             "--no-default-browser-check", "--window-size=1440,920", "--disable-features=Translate"])


# Layar tunggu: langsung tampil saat aplikasi dibuka, sementara aplikasinya sendiri masih dimuat (pembukaan pertama
# bisa belasan detik). Halaman ini menanyai /api/_version terus-menerus dan pindah ke aplikasi begitu server siap.
SPLASH = """<!doctype html><html lang="id"><head><meta charset="utf-8"><title>Studio Video AI</title>
<style>html,body{height:100%;margin:0;background:#0e1015;color:#e9ecf2;font-family:"Segoe UI",system-ui,sans-serif}
.w{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px}
.s{width:46px;height:46px;border:4px solid #2a303c;border-top-color:#7c5cff;border-radius:50%;animation:r 1s linear infinite}
@keyframes r{to{transform:rotate(360deg)}}h2{margin:0;font-size:22px}p{margin:0;color:#9aa1b2;font-size:14px}</style></head>
<body><div class="w"><div class="s"></div><h2>Studio Video AI</h2><p>Menyiapkan aplikasi ...</p>
<p id="lama" hidden>Pembukaan pertama memang lebih lama (bisa sampai setengah menit).</p></div>
<script>
setTimeout(function () { document.getElementById('lama').hidden = false; }, 6000);
(function tunggu() {
  fetch('/api/_version', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
    if (j && j.app === 'studio-video-ai') location.replace('/'); else setTimeout(tunggu, 600);
  }).catch(function () { setTimeout(tunggu, 600); });
})();
</script></body></html>""".encode("utf-8")


def splash_server(port: int):
    """Server kecil sementara di port aplikasi: hanya menampilkan layar tunggu. -> server (panggil .shutdown() + .server_close())."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Tunggu(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            belum = self.path.startswith("/api/")
            body = b'{"siap": false}' if belum else SPLASH
            self.send_response(503 if belum else 200)
            self.send_header("Content-Type", "application/json" if belum else "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), Tunggu)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def window_main(url: str) -> int:
    """Proses jendela: satu jendela Windows asli (WebView2) yang menampilkan aplikasinya. Kode 3 = tidak bisa,
    proses utama lalu memakai jendela Edge."""
    try:
        import webview
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 3
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True          # tombol Unduh MP4 dan ekspor kunci
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # tautan ke situs lain dibuka di browser biasa
        if (os.environ.get("STUDIO_UJI_CDP") or "").isdigit():     # hanya untuk uji otomatis (127.0.0.1)
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["STUDIO_UJI_CDP"])
        # penyimpanan jendela (pilihan bagian yang dilipat, dsb.) di folder pengguna Windows, bukan di folder aplikasi
        simpan = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "StudioVideoAI" / "jendela-asli"
        simpan.mkdir(parents=True, exist_ok=True)
        webview.create_window(TITLE, url, width=1440, height=920, min_size=(1100, 700), maximized=True,
                              background_color="#111214", text_select=True)
        ikon = BASE / "static" / "ikon.ico"
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(simpan),
                      icon=str(ikon) if ikon.exists() else None)
    except Exception:  # noqa: BLE001 - WebView2 tidak ada / rusak
        traceback.print_exc()
        return 3
    return 0


def main() -> int:
    setup_log()
    # ---- sudah berjalan (atau sedang dibuka)? cukup minta proses utama membuka jendela baru
    if not only_one():
        for _ in range(40):
            port = running()
            if port:
                old, new = str((answers(port) or {}).get("version") or ""), disk_version()
                if old and new and old != new:
                    # server versi lain (biasanya versi lama sebelum paket pembaruan) masih berjalan: ganti dulu
                    if not replace_old(port, old, new):
                        return 1
                    break
                log(f"Aplikasi sudah berjalan di port {port}: membuka jendela baru.")
                try:
                    MINTA.write_text(str(time.time()), encoding="utf-8")
                except OSError:
                    open_window(port)
                return 0
            time.sleep(1)
        else:
            message("Studio Video AI sedang dibuka tetapi belum siap. Tunggu sebentar lalu coba lagi.")
            return 1

    # server start.bat untuk folder yang sama sedang jalan? jangan jalankan server kedua di atas data yang sama
    dev = int(os.environ.get("PORT") or 5000)
    if (answers(dev) or {}).get("folder") == FOLDER_ID:
        log(f"Server start.bat folder ini sudah berjalan di port {dev}: hanya membuka jendelanya.")
        open_window(dev)
        return 0

    MINTA.unlink(missing_ok=True)       # tanda lama dari sesi sebelumnya
    port = free_port()
    log(f"Memulai {TITLE} (folder {BASE}, port {port}, python {sys.version.split()[0]}) ...")
    splash = splash_server(port)         # jendela langsung muncul dengan layar tunggu
    proc = STATE["proc"] = open_window(port)
    import app as A                      # impor berat (beberapa detik; pembukaan pertama lebih lama): seluruh aplikasi
    from werkzeug.serving import make_server

    A.app.config["DESKTOP"] = True
    splash.shutdown()
    splash.server_close()
    server = make_server("127.0.0.1", port, A.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    LOCK.write_text(json.dumps({"pid": os.getpid(), "port": port, "versi": A.APP_VERSION, "mulai": time.time()}),
                    encoding="utf-8")
    log(f"Server siap (versi {A.APP_VERSION}).")
    ws = A.window_state
    grace = time.time() + GRACE         # masa tunggu: jendela baru dibuka / komputer baru bangun dari tidur

    def window_open(now: float) -> bool:
        nonlocal grace
        if HEADLESS:
            return True
        # jendela asli: terbuka selama salah satu proses jendelanya masih hidup
        hidup = []
        for p in STATE["jendela"]:
            code = p.poll()
            if code is None:
                hidup.append(p)
            elif code == 3:
                log("Jendela asli (WebView2) tidak bisa dipakai: memakai jendela Edge.")
                open_window(port, asli=False)
                grace = now + GRACE                 # beri waktu jendela Edge untuk terhubung
            else:
                log(f"Jendela ditutup (kode {code}).")
        STATE["jendela"] = hidup
        if hidup:
            return True
        if not STATE["edge"]:
            return False
        if now < grace:
            return True
        ping, bye = ws["ping"], ws["bye"]
        left = bool(ping) and bye >= ping           # halaman pamit dan belum ada kabar lagi sesudahnya
        if proc is not None and proc.poll() is None:
            # proses jendelanya masih ada: dianggap tertutup hanya kalau sudah lama pamit tanpa kabar
            # (browser yang tetap hidup di latar belakang setelah jendelanya ditutup)
            return not (left and now - bye > 90)
        if not ping:
            return False                            # tidak pernah ada jendela yang terhubung
        if left:
            return now - bye < 10                   # pindah halaman: kabar baru datang dalam beberapa detik
        return now - ping < 150                     # jendela yang diperkecil mengirim kabar lebih jarang

    background = False      # pengguna memilih membiarkan pekerjaan selesai setelah jendela ditutup
    tick = time.time()
    try:
        while True:
            time.sleep(1.5)
            now = time.time()
            if now - tick > 20:                     # jam melompat = komputer baru bangun dari tidur
                grace = now + 90
            tick = now
            if MINTA.exists():                      # aplikasi dibuka lagi: satu jendela baru
                MINTA.unlink(missing_ok=True)
                open_window(port)
            if window_open(now):
                background = False
                continue
            busy = A.busy_jobs()
            if not busy:
                log("Jendela ditutup dan tidak ada pekerjaan berjalan: aplikasi berhenti.")
                break
            if background:
                continue
            log(f"Jendela ditutup saat masih memproses: {', '.join(busy)}.")
            ans = message(
                f"Masih ada yang diproses: {', '.join(busy)}.\n\n"
                "Ya = biarkan selesai di latar belakang. Aplikasi berhenti sendiri setelah selesai; buka lagi "
                "aplikasinya kapan saja untuk melihat kemajuannya.\n\n"
                "Tidak = hentikan sekarang. Pekerjaan terputus dan bisa dilanjutkan nanti dengan tombol Lanjutkan.",
                MB_YESNO | MB_ICONQUESTION)
            tick = time.time()
            if ans == IDYES:
                background = True
                log("Pengguna memilih: selesaikan di latar belakang.")
            else:
                log("Pengguna memilih: hentikan sekarang.")
                LOCK.unlink(missing_ok=True)
                # hentikan proses ini beserta anak-anaknya (Blender, Claude Code, Node, FFmpeg)
                subprocess.run(["taskkill", "/PID", str(os.getpid()), "/T", "/F"], capture_output=True,
                               creationflags=NO_WINDOW)
                os._exit(0)
    finally:
        if read_lock().get("pid") == os.getpid():
            LOCK.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--jendela":
        setup_log()
        os._exit(window_main(sys.argv[2]))
    try:
        code = main()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        for p in [STATE["proc"], *STATE["jendela"]]:
            if p is not None and p.poll() is None:
                p.terminate()                   # jangan tinggalkan jendela layar tunggu yang tidak akan pernah selesai
        message(f"{TITLE} tidak bisa dibuka:\n\n{e}\n\nRincian ada di:\n{LOG}", MB_OK | MB_ICONERROR)
        code = 1
    os._exit(code)      # thread server (daemon) tidak perlu ditunggu
