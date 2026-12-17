"""Konfigurasi aplikasi. Nilai dibaca dari file .env (lihat .env.example)."""
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
# Bagian upload YouTube (halaman Channel Harian + panel "Upload ke YouTube"): "" = bawaan (disembunyikan di aplikasi
# desktop, tampil kalau dibuka lewat start.bat di browser), "1" = selalu tampil, "0" = selalu disembunyikan.
YOUTUBE_UPLOAD = (os.getenv("YOUTUBE_UPLOAD") or "").strip()
# Halaman "Video satuan" (video 2D dari naskah): dihilangkan dari aplikasi sejak 2.22. "1" = tampilkan lagi.
# Proyek lama di folder projects/ tidak dihapus.
VIDEO_SATUAN = (os.getenv("VIDEO_SATUAN") or "").strip()

PROJECTS_DIR = BASE_DIR / "projects"
REMOTION_DIR = BASE_DIR / "remotion"
ASSETS_DIR = BASE_DIR / "assets"
CHANNEL_DIR = BASE_DIR / "channel"  # Channel Harian: pengaturan, riwayat, login YouTube (tidak di-commit)
PROJECTS_DIR.mkdir(exist_ok=True)
ASSETS_DIR.mkdir(exist_ok=True)
CHANNEL_DIR.mkdir(exist_ok=True)

# Dijalankan dari PAKET aplikasi desktop (ada folder runtime/ berisi Python bawaan)? Kalau ya, alat bawaan paket
# (FFmpeg, Node) didahulukan daripada yang kebetulan terpasang di PC itu, supaya hasilnya sama di semua PC.
PACKAGED = (BASE_DIR / "runtime" / "python").is_dir()

# --- Agent naskah (Claude) ---
# Akun & API key Claude diatur di halaman ⚙️ Pengaturan API (kunci.py). Nilai .env di bawah hanya dipakai sebagai
# isi awal saat gudang kunci pertama kali dibuat, dan sebagai bawaan model/ketelitian.
# "claude_max" = lewat Claude Code yang login dengan langganan Claude Max/Pro (tanpa API key)
# "api"        = lewat Claude API (butuh ANTHROPIC_API_KEY, bayar per pemakaian)
SCRIPT_PROVIDER = os.getenv("SCRIPT_PROVIDER", "claude_max")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.getenv("CLAUDE_EFFORT", "medium")  # low | medium | high | xhigh | max
CLAUDE_CLI = os.getenv("CLAUDE_CLI", "")  # opsional: path ke claude.exe kalau tidak terdeteksi otomatis

# --- Agent suara (OpenAI) ---
# CATATAN: semua model /v1/audio/speech (gpt-4o-mini-tts, tts-1, tts-1-hd) dijadwalkan
# mati 6 Januari 2027. Penggantinya (gpt-realtime-2.1-mini) hanya lewat Realtime API.
OPENAI_TTS_MODEL = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
OPENAI_VOICES = ["marin", "cedar", "coral", "nova", "shimmer", "sage", "alloy", "ash",
                 "ballad", "echo", "fable", "onyx", "verse"]
DEFAULT_VOICE = os.getenv("OPENAI_TTS_VOICE", "marin")

# --- Agent suara (ElevenLabs) ---
# Kalau ELEVENLABS_API_KEY diisi, proyek baru otomatis memakai ElevenLabs.
DEFAULT_VOICE_PROVIDER = os.getenv("VOICE_PROVIDER") or ("elevenlabs" if os.getenv("ELEVENLABS_API_KEY") else "openai")

# --- Agent ilustrasi (OpenAI Image) ---
# gpt-image-2.6-flare = cepat & bagus untuk sehari-hari; gpt-image-2.6-sunburst = lebih detail (lebih lambat).
OPENAI_IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare")
OPENAI_IMAGE_SIZE = os.getenv("OPENAI_IMAGE_SIZE", "864x1536")  # 9:16; lebar & tinggi kelipatan 16
# hemat = latar "low" + pemeran "medium" + scene teks tanpa gambar AI (default, paling seimbang)
IMAGE_QUALITIES = ["hemat", "low", "medium", "high"]
DEFAULT_IMAGE_QUALITY = os.getenv("OPENAI_IMAGE_QUALITY", "hemat")
TEXT_LAYOUTS = ["statement", "list", "stat", "cta"]  # di mode hemat/low: latar gradasi, tanpa gambar AI

# Gaya ilustrasi siap pakai (deskripsi dikirim ke Claude, Claude yang menulis art_style lengkapnya).
ART_STYLES = {
    "auto": ("Biar Claude yang pilih", ""),
    "flat": ("Ilustrasi flat modern", "modern flat vector illustration, clean geometric shapes, soft gradients, friendly characters"),
    "3d": ("3D lembut (clay)", "soft 3D render, clay-like rounded shapes, gentle studio lighting, pastel colors"),
    "photo": ("Foto sinematik", "photorealistic cinematic photography, natural light, shallow depth of field, editorial look"),
    "anime": ("Anime", "anime cel-shaded illustration, vibrant colors, expressive characters, detailed backgrounds"),
    "watercolor": ("Cat air", "hand-painted watercolor and ink illustration on textured paper, warm tones"),
    "isometric": ("Isometrik", "clean isometric 3D illustration, tech style, crisp edges, soft shadows"),
    "comic": ("Komik / pop art", "bold comic book pop-art style, thick outlines, halftone dots, punchy colors"),
    "paper": ("Kertas potong", "layered paper-cut craft illustration, tactile paper textures, soft drop shadows"),
}

# --- Sinkronisasi caption ---
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")  # tiny | base | small | medium
USE_WHISPER = os.getenv("USE_WHISPER", "1") == "1"

# --- Video ---
FPS = 30
SCENE_GAP = 0.15  # jeda (detik) antar scene
TAIL = 0.8  # tambahan di akhir video
LEAD_FRAMES = 6  # transisi scene mulai sekian frame sebelum suara scene berikutnya
TRANS_FRAMES = 14  # durasi transisi antar scene (frame)


def find_ffmpeg() -> str:
    local = BASE_DIR / "ffmpeg" / "bin" / "ffmpeg.exe"
    if PACKAGED and local.exists():
        return str(local)
    return shutil.which("ffmpeg") or (str(local) if local.exists() else "ffmpeg")


def find_node() -> str:
    local = BASE_DIR / "runtime" / "node" / "node.exe"
    if local.exists():
        return str(local)
    return shutil.which("node") or "node"


def pythonw() -> Path:
    """python tanpa jendela konsol milik lingkungan yang sedang berjalan (venv saat pengembangan, runtime/ di paket)."""
    exe = Path(sys.executable)
    cand = exe.with_name("pythonw.exe")
    return cand if cand.exists() else exe


FFMPEG = find_ffmpeg()
NODE = find_node()


def find_claude_cli() -> str | None:
    """Cari Claude Code: .env → PATH → installer resmi → yang ikut ekstensi VS Code (versi terbaru)."""
    if CLAUDE_CLI and Path(CLAUDE_CLI).exists():
        return CLAUDE_CLI
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    local = home / ".local" / "bin" / "claude.exe"   # tempat pemasang resmi (claude.ai/install.ps1) menaruhnya
    if local.exists():
        return str(local)
    candidates = []
    for ext_dir in [".vscode", ".vscode-insiders", ".cursor", ".windsurf"]:
        candidates += (home / ext_dir / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude.exe")
    if not candidates:
        return None

    def version_key(p: Path):
        ver = p.parts[-4].removeprefix("anthropic.claude-code-").split("-")[0]
        return tuple(int(x) if x.isdigit() else 0 for x in ver.split("."))

    return str(max(candidates, key=version_key))

# Warna default kalau Claude tidak memberi palet (bisa diubah di editor naskah).
DEFAULT_PALETTE = {
    "bg": "#101326",
    "accent": "#ff6b4a",
    "highlight": "#ffd166",
}
