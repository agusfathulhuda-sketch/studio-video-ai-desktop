"""ElevenLabs Text-to-Speech + Sound Effects (REST API, tanpa paket tambahan).

Dipakai endpoint "with-timestamps": selain audio (PCM 24 kHz, sama dengan pipeline), ElevenLabs
mengembalikan waktu tiap huruf, jadi waktu tiap kata caption diketahui pasti (tanpa Whisper).

API key diambil dari gudang kunci (halaman ⚙️ Pengaturan API). Boleh lebih dari satu: kalau kredit kunci teratas habis
atau kuncinya ditolak, klip berikutnya otomatis memakai kunci di bawahnya.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import kunci

API = "https://api.elevenlabs.io"
MODELS = {
    "eleven_v4": "Eleven v4 — paling ekspresif (1 kredit/karakter)",
    "eleven_flash_v2_5": "Flash v2.5 — hemat 50%, cepat",
    "eleven_multilingual_v2": "Multilingual v2 — paling stabil",
    "eleven_v3": "Eleven v3 — ekspresif",
}
DEFAULT_MODEL = os.getenv("ELEVENLABS_MODEL", "eleven_v4")


def api_key() -> str:
    """Kunci yang sedang di urutan teratas ('' kalau belum ada)."""
    k = kunci.utama("elevenlabs")
    return k["nilai"] if k else ""


def _request(method: str, path: str, params: dict | None = None, body: dict | None = None, timeout: int = 180,
             key: str | None = None) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "xi-api-key": key if key is not None else api_key(), "Content-Type": "application/json",
        "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _error_detail(e: urllib.error.HTTPError) -> tuple[str, str]:
    """(status, pesan) dari body error ElevenLabs, mis. ('quota_exceeded', '...')."""
    try:
        detail = json.loads(e.read().decode("utf-8", "replace")).get("detail")
    except Exception:  # noqa: BLE001
        return "", ""
    if isinstance(detail, dict):
        return str(detail.get("status") or detail.get("code") or ""), str(detail.get("message") or "")
    if isinstance(detail, list):  # 422: [{loc, msg, type}]
        return "validation", "; ".join(str(d.get("msg", "")) for d in detail if isinstance(d, dict))
    return "", str(detail or "")


# Kategori suara yang bisa dipakai lewat API di paket gratis; sisanya (Voice Library, kloning) perlu paket berbayar.
FREE_CATEGORIES = {"premade", "generated"}
CATEGORY_LABEL = {"premade": "bawaan, gratis", "generated": "Voice Design, gratis", "cloned": "kloning, berbayar",
                  "professional": "Voice Library, berbayar", "famous": "Voice Library, berbayar",
                  "high_quality": "Voice Library, berbayar"}


def _friendly(e: urllib.error.HTTPError, status: str, msg: str) -> RuntimeError:
    low = f"{status} {msg}".lower()
    if e.code == 402 or "library voice" in low or "upgrade your subscription" in low:
        return RuntimeError(
            "Suara ini dari Voice Library ElevenLabs dan hanya bisa dipakai lewat API dengan paket berbayar (Starter ke atas). "
            "Pilih suara bertanda 'gratis' (bawaan / Voice Design) di Pengaturan, atau upgrade paket ElevenLabs.")
    if "quota" in low or "credit" in low:
        return RuntimeError("Kredit ElevenLabs habis untuk bulan ini. Tunggu reset bulanan atau upgrade paket di elevenlabs.io.")
    if e.code == 401 or "api_key" in low or "unauthorized" in low:
        return RuntimeError("API key ElevenLabs ditolak (salah atau dicabut). Periksa di ⚙️ Pengaturan API.")
    if "unusual_activity" in low or "free tier" in low:
        return RuntimeError(f"ElevenLabs membatasi akun gratis ini: {msg or status}. Biasanya perlu paket berbayar.")
    if e.code == 404:
        return RuntimeError("Suara (voice ID) ElevenLabs tidak ditemukan. Pilih suara lain di Pengaturan.")
    return RuntimeError(f"ElevenLabs menolak permintaan ({e.code}): {msg or status or 'tanpa keterangan'}")


def _switch(e: urllib.error.HTTPError, status: str, msg: str) -> kunci.Ganti | None:
    """Kesalahan yang melekat pada AKUN-nya (bukan pada isi permintaan): pantas dicoba dengan kunci berikutnya."""
    low = f"{status} {msg}".lower()
    text = str(_friendly(e, status, msg))
    if e.code == 402 or "library voice" in low or "upgrade your subscription" in low:
        return kunci.Ganti("lain", text)            # suara berbayar: akun lain mungkin paketnya cukup
    if "quota" in low or "credit" in low:
        return kunci.Ganti("kuota", text)
    if e.code == 401 or "api_key" in low or "unauthorized" in low:
        return kunci.Ganti("salah", text)
    if "unusual_activity" in low or "free tier" in low:
        return kunci.Ganti("lain", text)
    if e.code == 404:
        return kunci.Ganti("lain", text)            # suara buatan sendiri hanya ada di akun pembuatnya
    return None


# Efek suara (Sound Effects API): model terbaru dulu; v2 dihentikan ElevenLabs pada 1 Maret 2027.
SOUND_MODELS = ("eleven_text_to_sound_v3", "eleven_text_to_sound_v2")
SOUND_MAX = 30.0       # detik terpanjang satu efek suara


def sound(text: str, seconds: float, loop: bool = False) -> tuple[bytes, int]:
    """Efek suara dari keterangan teks (bahasa Inggris) -> (MP3 44,1 kHz stereo, kredit yang terpakai menurut
    ElevenLabs; 0 = tidak diberitahukan). Kunci yang kreditnya habis/ditolak/tanpa izin dilewati otomatis."""
    return kunci.jalankan("elevenlabs", lambda k: _sound(k["nilai"], text, seconds, loop))


def _sound(key: str, text: str, seconds: float, loop: bool) -> tuple[bytes, int]:
    body = {"text": " ".join(str(text).split())[:450], "prompt_influence": 0.4,
            "duration_seconds": round(min(max(float(seconds), 0.5), SOUND_MAX), 1)}
    if loop:
        body["loop"] = True
    models = list(SOUND_MODELS)
    body["model_id"] = models.pop(0)
    url = API + "/v1/sound-generation?" + urllib.parse.urlencode({"output_format": "mp3_44100_128"})
    for attempt in range(7):
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={
            "xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = r.read()
                try:
                    cost = int(float(r.headers.get("character-cost") or 0))
                except ValueError:
                    cost = 0
            if len(data) < 400:
                raise RuntimeError("ElevenLabs tidak mengirim audio efek suara. Coba lagi.")
            return data, cost
        except urllib.error.HTTPError as e:
            status, msg = _error_detail(e)
            low = f"{status} {msg}".lower()
            if e.code == 429 or e.code >= 500:
                if "quota" in low:
                    raise _switch(e, status, msg) or _friendly(e, status, msg) from e
                time.sleep(2 * (attempt + 1))
                continue
            if "permission" in low:
                raise kunci.Ganti("lain", "API key ElevenLabs ini belum diberi izin membuat efek suara (Sound Effects). "
                                          "Aktifkan di elevenlabs.io → Developers → API Keys → edit key.") from e
            if e.code in (400, 422) and body.get("loop"):   # model ini tidak menerima `loop`: sambungannya dibuat sendiri
                body.pop("loop")
                continue
            if e.code in (400, 404, 422) and models:        # model belum/tidak lagi tersedia untuk akun ini
                body["model_id"] = models.pop(0)
                continue
            if e.code == 404:
                raise RuntimeError("Layanan efek suara ElevenLabs tidak ditemukan (404).") from e
            raise _switch(e, status, msg) or _friendly(e, status, msg) from e
        except urllib.error.URLError as e:
            if attempt < 2:
                time.sleep(2)
                continue
            raise RuntimeError("Tidak bisa terhubung ke ElevenLabs. Cek koneksi internet.") from e
    raise RuntimeError("ElevenLabs sedang sibuk (terlalu banyak permintaan). Coba lagi sebentar lagi.")


def words_from_alignment(al: dict | None) -> list[dict]:
    """Waktu per huruf → waktu per kata (dipisah spasi), relatif terhadap awal klip."""
    if not al:
        return []
    chars = al.get("characters") or []
    starts = al.get("character_start_times_seconds") or []
    ends = al.get("character_end_times_seconds") or []
    words, cur, cs, ce = [], "", 0.0, 0.0
    for c, s, e in zip(chars, starts, ends):
        if c.isspace():
            if cur:
                words.append({"text": cur, "start": round(cs, 3), "end": round(ce, 3)})
                cur = ""
        else:
            if not cur:
                cs = float(s)
            cur += c
            ce = float(e)
    if cur:
        words.append({"text": cur, "start": round(cs, 3), "end": round(ce, 3)})
    return words


def tts(text: str, voice_id: str, model: str, speed: float = 1.0, language: str | None = None,
        previous_text: str = "", next_text: str = "") -> tuple[bytes, list[dict]]:
    """→ (PCM 16-bit mono 24 kHz, [{text, start, end}]). Kunci yang kreditnya habis/ditolak dilewati otomatis."""
    if not voice_id:
        raise RuntimeError("Belum memilih suara ElevenLabs. Pilih di Pengaturan → Suara ElevenLabs.")
    return kunci.jalankan("elevenlabs", lambda k: _tts(k["nilai"], text, voice_id, model, speed, language,
                                                      previous_text, next_text))


def _tts(key: str, text: str, voice_id: str, model: str, speed: float, language: str | None, previous_text: str,
         next_text: str) -> tuple[bytes, list[dict]]:
    body = {
        "text": text,
        "model_id": model or DEFAULT_MODEL,
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True,
                           "speed": round(min(max(speed or 1.0, 0.7), 1.2), 2)},
    }
    if language and body["model_id"] != "eleven_multilingual_v2":
        body["language_code"] = language
    if previous_text:
        body["previous_text"] = previous_text[-400:]  # konteks supaya intonasi antar scene nyambung
    if next_text:
        body["next_text"] = next_text[:400]
    path = f"/v1/text-to-speech/{urllib.parse.quote(voice_id)}/with-timestamps"
    simplified = False
    for attempt in range(5):
        try:
            data = _request("POST", path, {"output_format": "pcm_24000"}, body, key=key)
            pcm = base64.b64decode(data.get("audio_base64") or "")
            if not pcm:
                raise RuntimeError("ElevenLabs tidak mengirim audio. Coba lagi.")
            return pcm, words_from_alignment(data.get("alignment"))
        except urllib.error.HTTPError as e:
            status, msg = _error_detail(e)
            if e.code == 429 or e.code >= 500:  # terlalu banyak permintaan sekaligus / server sibuk
                if "quota" in f"{status} {msg}".lower():
                    raise _switch(e, status, msg) or _friendly(e, status, msg) from e
                time.sleep(2 * (attempt + 1))
                continue
            if e.code in (400, 422) and not simplified:
                # model tertentu tidak menerima language_code / previous_text: ulangi dengan isian minimal
                simplified = True
                for k in ("language_code", "previous_text", "next_text"):
                    body.pop(k, None)
                continue
            raise _switch(e, status, msg) or _friendly(e, status, msg) from e
        except urllib.error.URLError as e:
            if attempt < 2:
                time.sleep(2)
                continue
            raise RuntimeError("Tidak bisa terhubung ke ElevenLabs. Cek koneksi internet.") from e
    raise RuntimeError("ElevenLabs sedang sibuk (terlalu banyak permintaan). Coba lagi sebentar lagi.")


_voices_cache: dict = {}   # nilai kunci -> {"t", "value", "error"}


def _keys() -> list[dict]:
    return kunci.daftar("elevenlabs")


def voices_error() -> str:
    """Alasan daftar suara tidak bisa diambil (untuk ditampilkan di UI), atau ''. Dengan beberapa kunci: hanya
    dilaporkan kalau TIDAK ADA satu pun kunci yang daftar suaranya bisa diambil."""
    errs = [(_voices_cache.get(k["nilai"]) or {}).get("error", "") for k in _keys()]
    return errs[0] if errs and all(errs) else ""


def list_voices() -> list[dict]:
    """Suara yang bisa dipakai (premade + yang ditambahkan ke My Voices), digabung dari semua kunci aktif. Suara yang
    hanya ada di sebagian akun diberi keterangan akunnya. Suara berbahasa Indonesia ditaruh paling atas."""
    keys = _keys()
    if not keys:
        return []
    merged: dict[str, dict] = {}
    for k in keys:
        for v in _voices_of(k["nilai"]):
            m = merged.setdefault(v["voice_id"], {**v, "akun": []})
            m["akun"].append(k["nama"])
    out = list(merged.values())
    for v in out:
        if len(keys) > 1 and len(v["akun"]) < len(keys):
            v["tag"] = f"{v['tag']}; hanya akun {', '.join(v['akun'])}"
    # suara yang bisa dipakai gratis di atas; di dalamnya suara berbahasa Indonesia duluan
    out.sort(key=lambda v: (not v["free"], not v["indo"], v["category"] != "generated", v["name"].lower()))
    return out


def _voices_of(key: str) -> list[dict]:
    """Daftar suara satu akun. Di-cache 10 menit (30 detik kalau gagal, mis. izin key baru diubah)."""
    c = _voices_cache.get(key)
    if c and time.time() - c["t"] < (30 if c["error"] else 600):
        return c["value"]
    out = []
    try:
        data = _request("GET", "/v2/voices", {"page_size": 100}, timeout=20, key=key)
        for v in data.get("voices", []):
            labels = v.get("labels") or {}
            langs = {str(x.get("language", "")).lower() for x in (v.get("verified_languages") or []) if isinstance(x, dict)}
            indo = str(labels.get("language", "")).lower() in ("id", "indonesian") or "id" in langs or "indonesian" in langs
            desc = ", ".join(str(labels[k]) for k in ("gender", "age", "accent") if labels.get(k))
            category = v.get("category", "")
            out.append({"voice_id": v.get("voice_id", ""), "name": v.get("name", ""), "indo": indo,
                        "desc": desc, "category": category, "free": category in FREE_CATEGORIES,
                        "tag": CATEGORY_LABEL.get(category, category)})
    except urllib.error.HTTPError as e:
        status, msg = _error_detail(e)
        if "permission" in f"{status} {msg}".lower():
            err = ("API key ini belum punya izin melihat daftar suara (Voices → Read). Aktifkan di elevenlabs.io → "
                   "Developers → API Keys → edit key, atau tempel voice ID secara manual.")
        else:
            err = f"Daftar suara ElevenLabs tidak bisa diambil ({e.code}): {msg or status}"
        _voices_cache[key] = {"t": time.time(), "value": [], "error": err}
        return []
    except Exception as e:  # noqa: BLE001 - daftar suara hanya pelengkap UI
        _voices_cache[key] = {"t": time.time(), "value": [], "error": f"Daftar suara ElevenLabs tidak bisa diambil: {e}"}
        return []
    _voices_cache[key] = {"t": time.time(), "value": out, "error": ""}
    return out


def check(key: str) -> str:
    """Uji satu kunci (tanpa memakai kredit): paket dan sisa kreditnya. RuntimeError kalau kuncinya tidak bisa dipakai."""
    try:
        sub = _request("GET", "/v1/user/subscription", timeout=20, key=key)
        used, limit = int(sub.get("character_count") or 0), int(sub.get("character_limit") or 0)
        left = f"{max(limit - used, 0):,}".replace(",", ".")
        return f"Kunci berlaku. Paket {sub.get('tier') or '?'}: sisa {left} dari {limit:,} kredit bulan ini.".replace(",", ".")
    except urllib.error.HTTPError as e:
        status, msg = _error_detail(e)
        low = f"{status} {msg}".lower()
        if "permission" not in low:
            raise _friendly(e, status, msg) from e
    except urllib.error.URLError as e:
        raise RuntimeError("Tidak bisa terhubung ke ElevenLabs. Cek koneksi internet.") from e
    try:    # kunci tanpa izin membaca langganan: cukup buktikan kuncinya diterima
        _request("GET", "/v2/voices", {"page_size": 1}, timeout=20, key=key)
        return "Kunci berlaku (kunci ini tidak diberi izin membaca sisa kredit)."
    except urllib.error.HTTPError as e:
        status, msg = _error_detail(e)
        if "permission" in f"{status} {msg}".lower():
            return "Kunci berlaku, tetapi izinnya terbatas (tanpa izin membaca suara/kredit). Membuat suara tetap bisa dicoba."
        raise _friendly(e, status, msg) from e
    except urllib.error.URLError as e:
        raise RuntimeError("Tidak bisa terhubung ke ElevenLabs. Cek koneksi internet.") from e


def default_voice() -> str:
    """Suara default: yang pasti bisa dipakai di paket gratis (Voice Design / bawaan)."""
    voices = list_voices()
    free = [v for v in voices if v["free"]]
    return (free or voices)[0]["voice_id"] if voices else ""
