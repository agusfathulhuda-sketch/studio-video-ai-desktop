"""Agent YouTube: login (OAuth) dan upload video lewat YouTube Data API v3.

Kredensial: Client ID + Client secret dari OAuth client "Desktop app" di Google Cloud, diketik di halaman Channel
Harian (disimpan sebagai channel/client_secret.json). Cara lama tetap jalan: unggah berkas JSON client secret, atau isi
YOUTUBE_CLIENT_ID + YOUTUBE_CLIENT_SECRET di .env (dipakai kalau belum ada yang disimpan dari halaman).
Refresh token tidak perlu diisi: setelah login Google sekali, aplikasi mengambilnya sendiri dan menyimpannya di
channel/youtube_token.json, serta mencatat channel-nya di daftar channel supaya bisa berganti channel tanpa login ulang
(jangan dibagikan / di-commit).

Tanpa login ulang: kalau kamu sudah punya BERKAS TOKEN dari alat lain berbentuk
{client_id, client_secret, accounts: [{channel_id, channel_title, refresh_token}]} (boleh berisi banyak channel),
unggah lewat halaman Channel Harian (disimpan sebagai channel/youtube_tokens_export.json), pilih channel-nya, lalu
aplikasi memakai refresh token channel itu. Isi berkas-berkas ini tidak pernah ditampilkan di halaman maupun di log.
"""
import json
import os
import re
import threading
import time
from pathlib import Path

from config import CHANNEL_DIR

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]
CLIENT_FILE = CHANNEL_DIR / "client_secret.json"
TOKEN_FILE = CHANNEL_DIR / "youtube_token.json"
CHANNEL_FILE = CHANNEL_DIR / "youtube_channel.json"
EXPORT_FILE = CHANNEL_DIR / "youtube_tokens_export.json"   # berkas token (banyak channel) yang diunggah pengguna
TOKEN_URI = "https://oauth2.googleapis.com/token"
UPLOAD_SCOPES = {"https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube",
                 "https://www.googleapis.com/auth/youtube.force-ssl"}

CATEGORIES = {"27": "Pendidikan", "22": "Orang & Blog", "24": "Hiburan", "25": "Berita & Politik",
              "19": "Perjalanan & Acara", "28": "Sains & Teknologi"}
PRIVACY = {"public": "Publik", "unlisted": "Tidak publik (unlisted)", "private": "Privat"}

_token_lock = threading.Lock()
_connect = {"state": "idle", "error": "", "url": ""}
_login = {"gen": 0, "port": 0}   # login yang sedang menunggu: nomor urut (yang lama diabaikan) dan port alamat baliknya
LOGIN_PORT = 8765   # alamat balik login = http://localhost:8765/ (client "Web application" harus mendaftarkannya)


def _installed(cid: str, secret: str) -> dict:
    return {"installed": {"client_id": cid, "client_secret": secret,
                          "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                          "token_uri": TOKEN_URI, "redirect_uris": ["http://localhost"]}}


def _client_config() -> dict | None:
    """Client OAuth untuk login: yang disimpan dari halaman (channel/client_secret.json) lebih dulu; kalau belum ada,
    YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET di .env."""
    try:
        data = json.loads(CLIENT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        body = data.get("installed") or data.get("web")   # tipe "web" tetap dicoba; sebaiknya "Desktop app"
        if isinstance(body, dict) and body.get("client_id") and body.get("client_secret"):
            return {"installed": body}
    cid, secret = os.getenv("YOUTUBE_CLIENT_ID", "").strip(), os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    return _installed(cid, secret) if cid and secret else None


def configured() -> bool:
    return _client_config() is not None


def client_hint() -> str:
    """Awal Client ID yang sedang dipakai (untuk ditampilkan; secret-nya tidak pernah ditampilkan)."""
    cid = str(((_client_config() or {}).get("installed") or {}).get("client_id") or "")
    return cid[:10] + "…" if cid else ""


def save_client(client_id: str, client_secret: str) -> str:
    """Simpan Client ID + Client secret yang diketik di halaman. Login yang masih menunggu (dengan client lama)
    dihentikan supaya login berikutnya memakai client yang baru."""
    # yang ditempel sering ikut membawa tanda kutip / koma dari berkas JSON-nya: ambil nilainya saja
    cid, secret = (re.sub(r"\s+", "", v or "").strip("\"',;:") for v in (client_id, client_secret))
    found = re.search(r"[0-9A-Za-z_-]+\.apps\.googleusercontent\.com", cid)
    cid = found.group(0) if found else cid
    found = re.search(r"GOCSPX-[0-9A-Za-z_-]{16,}", secret)
    secret = found.group(0) if found else secret
    if not cid or not secret:
        raise RuntimeError("Isi Client ID dan Client secret, dua-duanya.")
    if not cid.endswith(".apps.googleusercontent.com"):
        swapped = secret.endswith(".apps.googleusercontent.com")
        raise RuntimeError("Client ID dari Google Cloud berakhiran .apps.googleusercontent.com."
                           + (" Sepertinya dua isian itu tertukar." if swapped else " Salin ulang dari Google Cloud."))
    if not re.fullmatch(r"[0-9A-Za-z_-]{10,200}", secret) or len(cid) > 300:
        raise RuntimeError("Client secret itu tidak terlihat benar (terlalu pendek atau berisi karakter yang tidak "
                           "semestinya). Salin ulang dari Google Cloud.")
    _cancel_login()
    CLIENT_FILE.write_text(json.dumps(_installed(cid, secret)), encoding="utf-8")
    return "Client ID dan Client secret tersimpan."


def _save_token(creds) -> None:
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")


def credentials():
    """Kredensial yang masih berlaku (di-refresh otomatis). RuntimeError kalau belum/tidak lagi terhubung."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    with _token_lock:
        if not TOKEN_FILE.exists():
            raise RuntimeError("YouTube belum terhubung. Buka Channel Harian lalu klik 'Hubungkan YouTube'.")
        # izin (scope) diambil dari berkas tokennya sendiri: token dari berkas ekspor bisa punya izin yang berbeda
        # dari SCOPES, dan meminta izin yang tidak dimilikinya membuat Google menolak penyegaran token
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE))
        if creds.valid:
            return creds
        if not creds.refresh_token:
            raise RuntimeError("Login YouTube tidak lengkap. Klik 'Hubungkan YouTube' lagi.")
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise RuntimeError(
                "Sambungan YouTube kedaluwarsa atau dicabut. Klik 'Hubungkan YouTube' lagi. (Tips: di Google Cloud → "
                "OAuth consent screen, ubah status ke 'In production' supaya tidak kedaluwarsa tiap 7 hari.)") from e
        _save_token(creds)
        return creds


def _service():
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=credentials(), cache_discovery=False)


def status() -> dict:
    channel = None
    if CHANNEL_FILE.exists():
        try:
            channel = json.loads(CHANNEL_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            channel = None
    connected = TOKEN_FILE.exists()
    warning = ("Login tersimpan, tetapi channel-nya belum terbaca dari YouTube. Klik 'Periksa sambungan'."
               if connected and channel is None else "")
    return {"configured": configured(), "connected": connected, "channel": channel, "warning": warning,
            "connect": dict(_connect), "accounts": export_accounts(), "client_hint": client_hint()}


# ----------------------------------------------------------------------------- kredensial yang sudah ada
def _export() -> dict | None:
    try:
        data = json.loads(EXPORT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(data, dict) and data.get("client_id") and data.get("client_secret") and isinstance(data.get("accounts"), list)
    return data if ok else None


def _accounts(data: dict) -> list[tuple[str, dict]]:
    """(id pilihan, akun) untuk tiap akun di berkas token yang punya refresh token."""
    return [(str(a.get("channel_id") or f"akun-{i + 1}"), a) for i, a in enumerate(data.get("accounts") or [])
            if isinstance(a, dict) and a.get("refresh_token")]


def export_accounts() -> list[dict]:
    """Channel yang ada di daftar channel / berkas token (TANPA tokennya), untuk dipilih di halaman."""
    return [{"id": aid, "title": str(a.get("channel_title") or aid)} for aid, a in _accounts(_export() or {})]


def _remember_account(creds, channel: dict) -> None:
    """Catat refresh token hasil login ke daftar channel (bersama client yang menerbitkannya), supaya nanti bisa
    berganti channel tanpa login ulang. Channel yang sudah ada di daftar diperbarui tokennya."""
    cid = str(channel.get("id") or "")
    if not (cid and creds.refresh_token and creds.client_id and creds.client_secret):
        return
    data = _export() or {"client_id": creds.client_id, "client_secret": creds.client_secret, "accounts": []}
    entry = {"channel_id": cid, "channel_title": str(channel.get("title") or ""), "refresh_token": creds.refresh_token,
             "client_id": creds.client_id, "client_secret": creds.client_secret}
    data["accounts"] = [a for a in data["accounts"]
                        if not (isinstance(a, dict) and str(a.get("channel_id") or "") == cid)] + [entry]
    EXPORT_FILE.write_text(json.dumps(data), encoding="utf-8")


def save_file(kind: str, raw: bytes) -> str:
    """Simpan berkas kredensial yang diunggah dari halaman. kind = "client" (client secret Google Cloud) atau
    "tokens" (berkas token banyak channel). Mengembalikan keterangan untuk ditampilkan."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise RuntimeError("Berkas itu bukan JSON yang valid.") from e
    if kind == "client":
        body = (data.get("installed") or data.get("web")) if isinstance(data, dict) else None
        if not (isinstance(body, dict) and body.get("client_id") and body.get("client_secret")):
            raise RuntimeError("Ini bukan berkas client secret dari Google Cloud (tidak ada client_id / client_secret).")
        CLIENT_FILE.write_text(json.dumps(data), encoding="utf-8")
        return ("Client secret tersimpan. Klik 'Hubungkan YouTube' untuk login."
                + ("" if "installed" in data else " Tipe kliennya bukan Desktop app; kalau login gagal, buat klien "
                                                  "bertipe Desktop app."))
    if kind == "tokens":
        if isinstance(data, dict) and data.get("refresh_token") and "accounts" not in data:   # token satu akun
            data = {"client_id": data.get("client_id"), "client_secret": data.get("client_secret"),
                    "accounts": [{"channel_id": "", "channel_title": "Akun di berkas token",
                                  "refresh_token": data["refresh_token"]}]}
        ok = (isinstance(data, dict) and data.get("client_id") and data.get("client_secret")
              and isinstance(data.get("accounts"), list) and _accounts(data))
        if not ok:
            raise RuntimeError("Berkas token tidak dikenali. Bentuk yang didukung: {client_id, client_secret, "
                               "accounts: [{channel_id, channel_title, refresh_token}]}.")
        EXPORT_FILE.write_text(json.dumps(data), encoding="utf-8")
        return f"{len(_accounts(data))} channel ditemukan. Pilih channel-nya lalu klik 'Pakai channel ini'."
    raise RuntimeError("Jenis berkas tidak dikenal.")


def _refresh_raw(client_id: str, client_secret: str, refresh_token: str) -> dict:
    """Tukar refresh token dengan access token langsung ke Google: memastikan tokennya masih berlaku dan memberi tahu
    izin (scope) yang dimilikinya."""
    import urllib.error
    import urllib.parse
    import urllib.request

    body = urllib.parse.urlencode({"client_id": client_id, "client_secret": client_secret,
                                   "refresh_token": refresh_token, "grant_type": "refresh_token"}).encode()
    req = urllib.request.Request(TOKEN_URI, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            err = {}
        code = str(err.get("error") or "")
        if code == "invalid_grant":
            raise RuntimeError("Token channel ini sudah tidak berlaku (dicabut, kedaluwarsa, atau dibuat untuk client "
                               "lain). Ekspor token yang baru, atau login lewat 'Hubungkan YouTube'.") from e
        if code in ("invalid_client", "unauthorized_client"):
            raise RuntimeError("Client ID / client secret di berkas token ditolak Google (client-nya dihapus atau "
                               "secret-nya sudah diganti).") from e
        raise RuntimeError(f"Google menolak token ini ({e.code} {code}).") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError("Tidak bisa menghubungi Google. Cek koneksi internet lalu coba lagi.") from e


def use_account(account_id: str) -> dict:
    """Hubungkan aplikasi ke salah satu channel di berkas token, tanpa login ulang. Mengembalikan info channel."""
    data = _export()
    if not data:
        raise RuntimeError("Berkas token belum ada. Unggah dulu berkas tokennya.")
    acc = next((a for aid, a in _accounts(data) if aid == str(account_id)), None)
    if not acc:
        raise RuntimeError("Channel itu tidak ada di berkas token.")
    # token hasil login lewat aplikasi ini membawa client-nya sendiri; token dari berkas ekspor memakai client berkasnya
    client_id = str(acc.get("client_id") or data["client_id"])
    client_secret = str(acc.get("client_secret") or data["client_secret"])
    tok = _refresh_raw(client_id, client_secret, acc["refresh_token"])
    scopes = str(tok.get("scope") or "").split()
    if scopes and not set(scopes) & UPLOAD_SCOPES:
        raise RuntimeError("Token channel ini tidak punya izin mengunggah video. Login lewat 'Hubungkan YouTube' "
                           "supaya izinnya lengkap.")
    info = {"refresh_token": acc["refresh_token"], "token_uri": TOKEN_URI, "client_id": client_id,
            "client_secret": client_secret}
    if scopes:
        info["scopes"] = scopes
    with _token_lock:
        TOKEN_FILE.write_text(json.dumps(info), encoding="utf-8")
    channel = {"id": str(acc.get("channel_id") or ""), "title": str(acc.get("channel_title") or ""), "thumb": ""}
    try:   # nama & gambar channel yang sebenarnya (hanya pelengkap; butuh izin baca)
        items = _service().channels().list(part="snippet", mine=True).execute().get("items", [])
        if items:
            sn = items[0]["snippet"]
            channel = {"id": items[0]["id"], "title": sn.get("title", "") or channel["title"],
                       "thumb": ((sn.get("thumbnails") or {}).get("default") or {}).get("url", "")}
    except Exception:  # noqa: BLE001
        pass
    CHANNEL_FILE.write_text(json.dumps(channel, ensure_ascii=False), encoding="utf-8")
    _connect.update(state="ok", error="", url="")
    return channel


class _CaptureUrl(str):
    """Menangkap URL login dari InstalledAppFlow (supaya bisa ditampilkan di UI kalau browser tidak terbuka)."""

    def format(self, *args, **kw):  # noqa: A003
        _connect["url"] = kw.get("url", "")
        return ""


def _read_channel(creds) -> dict:
    """Baca channel milik login ini dari YouTube, simpan namanya, dan catat di daftar channel. RuntimeError (dengan
    penyebab yang bisa dibaca) kalau YouTube menolak, mis. YouTube Data API v3 belum diaktifkan di proyeknya."""
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    try:
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    except HttpError as e:
        raise RuntimeError(_http_error_message(e)) from e
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("Tidak bisa menghubungi YouTube. Cek koneksi internet lalu coba lagi.") from e
    if items:
        sn = items[0]["snippet"]
        channel = {"id": items[0]["id"], "title": sn.get("title", ""),
                   "thumb": ((sn.get("thumbnails") or {}).get("default") or {}).get("url", "")}
        _remember_account(creds, channel)
    else:
        channel = {"id": "", "title": "(akun ini belum punya channel YouTube)"}
    CHANNEL_FILE.write_text(json.dumps(channel, ensure_ascii=False), encoding="utf-8")
    return channel


def check() -> dict:
    """Uji sambungan yang sekarang: baca channel-nya dari YouTube (sekaligus melengkapi nama channel di halaman)."""
    channel = _read_channel(credentials())
    if _connect["state"] != "waiting":
        _connect.update(state="ok", error="", url="")
    return channel


def _free_port() -> int:
    """Port alamat balik login: LOGIN_PORT kalau sedang bebas, kalau tidak port bebas mana saja."""
    import socket

    for port in (LOGIN_PORT, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
        except OSError:
            continue
    return 0


def _cancel_login() -> None:
    """Hentikan login yang masih menunggu (client-nya baru diganti, atau pengguna mau mengulang): hasilnya diabaikan
    dan server kecil penunggu balasan Google dilepas, supaya login baru bisa langsung dimulai."""
    if _connect["state"] != "waiting":
        return
    _login["gen"] += 1
    _connect.update(state="idle", error="", url="")
    if _login["port"]:
        import urllib.request

        try:   # satu permintaan kosong membuat server penunggu selesai (ia hanya menunggu satu permintaan)
            urllib.request.urlopen(f"http://localhost:{_login['port']}/?error=dibatalkan", timeout=3).read()
        except Exception:  # noqa: BLE001
            pass


def _connect_worker(gen: int, port: int) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    def current() -> bool:   # False = login ini sudah dibatalkan / digantikan login yang lebih baru
        return gen == _login["gen"]

    try:
        flow = InstalledAppFlow.from_client_config(_client_config(), SCOPES)
        creds = flow.run_local_server(   # access_type=offline (bawaan) + prompt=consent: Google memberi refresh token
            host="localhost", port=port, open_browser=True, timeout_seconds=300,
            authorization_prompt_message=_CaptureUrl("x"),
            success_message="YouTube terhubung ke Studio Video AI. Kamu boleh menutup tab ini.",
            prompt="consent",
        )
        if not current():
            return
        if not creds.refresh_token:
            raise RuntimeError("Google tidak memberi refresh token. Klik 'Hubungkan YouTube' lagi dan centang semua "
                               "izin yang diminta.")
        with _token_lock:
            _save_token(creds)
        try:
            _read_channel(creds)
        except RuntimeError as e:   # tokennya sudah tersimpan; yang gagal adalah membaca channel-nya dari YouTube
            CHANNEL_FILE.unlink(missing_ok=True)
            _connect.update(state="error", url="", error=f"Login berhasil, tetapi YouTube belum bisa dipakai: {e}")
            return
        _connect.update(state="ok", error="", url="")
    except Exception as e:  # noqa: BLE001
        if not current():
            return
        msg = str(e)
        if "Timed out" in msg or e.__class__.__name__ == "WSGITimeoutError":
            msg = ("Waktu login habis (5 menit). Kalau halaman Google menampilkan galat, perbaiki dulu penyebabnya, "
                   "lalu klik 'Hubungkan YouTube' lagi.")
        elif "access_denied" in msg:
            msg = "Izin ditolak di halaman Google. Klik 'Hubungkan YouTube' lagi dan pilih Izinkan/Allow."
        elif "invalid_client" in msg or "unauthorized_client" in msg:
            msg = ("Login-nya berhasil, tetapi Google menolak Client secret-nya (biasanya salah salin atau ada karakter "
                   "yang ikut tertempel). Isi ulang Client ID dan Client secret, lalu simpan.")
        elif "redirect_uri_mismatch" in msg:
            msg = (f"Alamat balik login ditolak Google. Pakai OAuth client bertipe 'Desktop app', atau daftarkan "
                   f"http://localhost:{LOGIN_PORT}/ sebagai Authorized redirect URI.")
        _connect.update(state="error", error=msg, url="")


def connect(restart: bool = False) -> dict:
    """Mulai login Google di browser (di background). Status bisa dipantau lewat status()['connect'].
    restart=True: login yang masih menunggu dihentikan dan dimulai lagi dari awal."""
    if not configured():
        raise RuntimeError("Isi dulu Client ID dan Client secret di kartu YouTube.")
    if _connect["state"] == "waiting":
        if not restart:
            return dict(_connect)
        _cancel_login()
    _login["gen"] += 1
    _login["port"] = _free_port()
    _connect.update(state="waiting", error="", url="")
    threading.Thread(target=_connect_worker, args=(_login["gen"], _login["port"]), daemon=True).start()
    return dict(_connect)


def disconnect() -> None:
    with _token_lock:
        TOKEN_FILE.unlink(missing_ok=True)
        CHANNEL_FILE.unlink(missing_ok=True)
    _connect.update(state="idle", error="", url="")


# ----------------------------------------------------------------------------- upload
def clean_title(s: str) -> str:
    s = re.sub(r"[<>]", "", re.sub(r"\s+", " ", s or "")).strip()
    if len(s) > 100:  # maks. 100 karakter; hashtag di akhir (mis. #shorts) dipertahankan
        m = re.search(r"(\s#\w+)+$", s)
        tail = m.group(0) if m and len(m.group(0)) < 40 else ""
        head = s[:len(s) - len(tail)]
        head = head[:100 - len(tail)].rsplit(" ", 1)[0].rstrip(" -–—:,")
        s = head + tail
    return s or "Video"


def clean_description(s: str) -> str:
    s = re.sub(r"[<>]", "", s or "").strip()
    while len(s.encode("utf-8")) > 4900:
        s = s[:-50]
    return s


def clean_tags(tags) -> list[str]:
    if isinstance(tags, str):
        tags = tags.split(",")
    out, total = [], 0
    for t in tags or []:
        t = re.sub(r"[<>,\"]", "", str(t)).strip().lstrip("#")
        if not t or t.lower() in (x.lower() for x in out):
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)  # aturan hitung YouTube: maks 500 karakter
        if total + cost > 480:
            break
        out.append(t)
        total += cost
    return out


def _http_error_message(e) -> str:
    try:
        err = json.loads(e.content.decode("utf-8")).get("error", {})
        reason = (err.get("errors") or [{}])[0].get("reason", "")
        message = err.get("message", "")
    except Exception:  # noqa: BLE001
        reason, message = "", str(e)
    friendly = {
        "quotaExceeded": "Kuota harian YouTube API habis (±6 upload/hari). Coba lagi besok (reset tengah malam waktu Pasifik).",
        "uploadLimitExceeded": "Batas upload harian channel YouTube tercapai. Coba lagi besok.",
        "youtubeSignupRequired": "Akun Google ini belum punya channel YouTube. Buat channel dulu di youtube.com.",
        "forbidden": "YouTube menolak (akses ditolak). Pastikan YouTube Data API v3 sudah diaktifkan di Google Cloud.",
        "accessNotConfigured": "YouTube Data API v3 belum diaktifkan di proyek Google Cloud kamu. Buka Google Cloud "
                               "Console → APIs & Services → Library → cari 'YouTube Data API v3' → Enable, tunggu "
                               "1-2 menit, lalu klik 'Periksa sambungan'.",
        "invalidTitle": "Judul ditolak YouTube (terlalu panjang atau berisi karakter terlarang).",
        "invalidDescription": "Deskripsi ditolak YouTube (terlalu panjang atau berisi karakter terlarang).",
        "invalidTags": "Tag ditolak YouTube. Kurangi jumlah/panjang tag.",
        "invalidPublishAt": "Jadwal tayang ditolak YouTube (harus di masa depan).",
        "invalidCategoryId": "Kategori video tidak valid.",
    }
    if reason in friendly:
        return friendly[reason]
    if e.resp.status in (401,):
        return "Login YouTube tidak berlaku lagi. Klik 'Hubungkan YouTube' lagi."
    return f"YouTube menolak upload ({e.resp.status} {reason}): {message}"


def upload(video: Path, title: str, description: str = "", tags=None, category_id: str = "27",
           privacy: str = "public", publish_at: str | None = None, made_for_kids: bool = False,
           synthetic: bool = True, language: str = "id", playlist_id: str = "", notify: bool = True,
           progress=lambda pct, msg: None, shorts: bool = True) -> dict:
    """Upload MP4 ke channel yang terhubung. publish_at = waktu tayang (RFC 3339, UTC) → video privat sampai jam itu.

    shorts = False untuk video mendatar / lebih dari 3 menit: tautan hasilnya tautan video biasa, bukan Shorts."""
    from googleapiclient.errors import HttpError, ResumableUploadError
    from googleapiclient.http import MediaFileUpload

    if not video or not Path(video).exists():
        raise RuntimeError("File video belum ada. Render dulu.")
    yt = _service()
    status = {"privacyStatus": "private" if publish_at else (privacy if privacy in PRIVACY else "public"),
              "selfDeclaredMadeForKids": bool(made_for_kids), "containsSyntheticMedia": bool(synthetic)}
    if publish_at:
        status["publishAt"] = publish_at
    body = {
        "snippet": {"title": clean_title(title), "description": clean_description(description),
                    "tags": clean_tags(tags), "categoryId": str(category_id or "27"),
                    "defaultLanguage": language, "defaultAudioLanguage": language},
        "status": status,
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=bool(notify))
    progress(1, "Mengunggah ke YouTube...")
    response, errors = None, 0
    while response is None:
        try:
            st, response = req.next_chunk(num_retries=3)
            errors = 0
            if st:
                progress(int(st.progress() * 100), f"Mengunggah ke YouTube {int(st.progress() * 100)}%")
        except (HttpError, ResumableUploadError) as e:
            if getattr(e, "resp", None) is not None and e.resp.status in (500, 502, 503, 504) and errors < 5:
                errors += 1
                time.sleep(3 * errors)
                continue
            raise RuntimeError(_http_error_message(e)) from e
        except (ConnectionError, TimeoutError, OSError) as e:
            if errors < 5:
                errors += 1
                time.sleep(3 * errors)
                continue
            raise RuntimeError("Koneksi terputus saat mengunggah ke YouTube. Coba lagi.") from e
    vid = response["id"]
    got = (response.get("status") or {}).get("privacyStatus", "")
    result = {"id": vid, "url": f"https://www.youtube.com/shorts/{vid}" if shorts else f"https://youtu.be/{vid}",
              "privacy": got,
              "publish_at": publish_at or "", "warning": ""}
    if not publish_at and status["privacyStatus"] != "private" and got == "private":
        result["warning"] = ("YouTube mengunci video ini sebagai privat karena proyek API kamu belum lolos audit. "
                             "Ajukan audit (lihat README) atau publikasikan manual lewat YouTube Studio.")
    if playlist_id:
        try:
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist_id.strip(), "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        except HttpError as e:
            result["warning"] = (result["warning"] + " " if result["warning"] else "") + \
                f"Video terupload, tapi gagal masuk playlist: {_http_error_message(e)}"
    progress(100, "Terupload ke YouTube ✓")
    return result
