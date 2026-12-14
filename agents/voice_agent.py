"""Agent SUARA — OpenAI Text-to-Speech, satu klip per scene, lalu digabung jadi voice.wav.

Kenapa per scene: durasi tiap scene jadi pasti (= panjang klip suaranya), jadi visual
selalu pas dengan narasi tanpa perlu menebak.

Provider:
- "elevenlabs": ElevenLabs (butuh ELEVENLABS_API_KEY). Juga memberi waktu tiap kata → caption pas tanpa Whisper.
- "openai"  : OpenAI /v1/audio/speech (butuh OPENAI_API_KEY).
- "windows" : suara bawaan Windows (gratis, offline) — hanya untuk TES alur tanpa API key.
"""
import subprocess
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import kunci
from agents import elevenlabs
from config import DEFAULT_VOICE, OPENAI_TTS_MODEL, SCENE_GAP

SAMPLE_RATE = 24000  # OpenAI "pcm" = 24 kHz, 16-bit signed little-endian, mono
BYTES_PER_SEC = SAMPLE_RATE * 2


def _openai_tts(text: str, voice: str, instructions: str, speed: float) -> bytes:
    """Suara OpenAI; kunci yang ditolak atau kuotanya habis dilewati otomatis (gudang kunci)."""
    return kunci.jalankan("openai", lambda k: _openai_tts_with(k["nilai"], text, voice, instructions, speed))


def _openai_tts_with(key: str, text: str, voice: str, instructions: str, speed: float) -> bytes:
    import openai

    client = openai.OpenAI(api_key=key)
    kwargs = {
        "model": OPENAI_TTS_MODEL,
        "voice": voice or DEFAULT_VOICE,
        "input": text,
        "response_format": "pcm",
    }
    if instructions and not OPENAI_TTS_MODEL.startswith("tts-1"):
        kwargs["instructions"] = instructions
    if speed and abs(speed - 1.0) > 0.01:
        kwargs["speed"] = speed
    try:
        return client.audio.speech.create(**kwargs).content
    except openai.AuthenticationError as e:
        raise kunci.Ganti("salah", "API key OpenAI ditolak (salah atau dicabut). Periksa di ⚙️ Pengaturan API.") from e
    except openai.RateLimitError as e:
        raise kunci.Ganti("kuota", "Kena rate limit / kuota OpenAI habis. Cek billing OpenAI kamu.") from e
    except openai.NotFoundError as e:
        raise RuntimeError(f"Model TTS '{OPENAI_TTS_MODEL}' tidak tersedia. Cek OPENAI_TTS_MODEL di .env.") from e
    except openai.BadRequestError as e:
        raise RuntimeError(f"Permintaan TTS ditolak OpenAI: {e.message}") from e
    except openai.APIConnectionError as e:
        raise RuntimeError("Tidak bisa terhubung ke OpenAI. Cek koneksi internet.") from e
    except openai.APIStatusError as e:
        raise RuntimeError(f"Error dari server OpenAI ({e.status_code}).") from e


_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$text = [IO.File]::ReadAllText($args[0], [Text.Encoding]::UTF8)
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
foreach ($v in $s.GetInstalledVoices()) { if ($v.VoiceInfo.Culture.Name -eq $args[2]) { $s.SelectVoice($v.VoiceInfo.Name); break } }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo 24000, ([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen), ([System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($args[1], $fmt)
$s.Speak($text)
$s.Dispose()
"""


def _windows_tts(text: str, culture: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "in.txt").write_text(text, encoding="utf-8")
        (t / "say.ps1").write_text(_PS_SCRIPT, encoding="utf-8")
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(t / "say.ps1"), str(t / "in.txt"), str(t / "out.wav"), culture],
            check=True, capture_output=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        with wave.open(str(t / "out.wav"), "rb") as w:
            return w.readframes(w.getnframes())


def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)


def _lang_iso(language: str) -> str | None:
    lang = (language or "").lower()
    return "id" if "indonesia" in lang else "en" if "english" in lang else "ms" if "melayu" in lang else None


def generate(pdir: Path, script: dict, settings: dict, progress=lambda pct, msg: None) -> dict:
    scenes = script["scenes"]
    provider = settings.get("voice_provider") or kunci.penyedia_suara()
    el_model = settings.get("el_model") or elevenlabs.DEFAULT_MODEL
    el_voice = settings.get("el_voice") or (elevenlabs.default_voice() if provider == "elevenlabs" else "")
    voice = settings.get("voice", DEFAULT_VOICE)
    speed = float(settings.get("speed") or 1.0)
    instructions = " ".join(filter(None, [script.get("voice_instructions", ""), settings.get("voice_notes", "")]))
    lang = (settings.get("language") or "").lower()
    culture = "id-ID" if "indonesia" in lang else "en-US" if "english" in lang else "ms-MY" if "melayu" in lang else ""

    audio_dir = pdir / "audio"
    audio_dir.mkdir(exist_ok=True)
    clips: list[bytes] = [b""] * len(scenes)
    words: list[list | None] = [None] * len(scenes)
    done = 0

    def work(i: int) -> None:
        nonlocal done
        text = scenes[i]["narration"]
        if provider == "elevenlabs":
            prev_text = scenes[i - 1]["narration"] if i > 0 else ""
            next_text = scenes[i + 1]["narration"] if i + 1 < len(scenes) else ""
            pcm, words[i] = elevenlabs.tts(text, el_voice, el_model, speed, _lang_iso(settings.get("language", "")),
                                           prev_text, next_text)
        elif provider == "windows":
            pcm = _windows_tts(text, culture)
        else:
            pcm = _openai_tts(text, voice, instructions, speed)
        if len(pcm) % 2:
            pcm = pcm[:-1]
        clips[i] = pcm
        write_wav(audio_dir / f"scene_{i + 1:02d}.wav", pcm)
        done += 1
        progress(5 + int(85 * done / len(scenes)), f"Suara scene {done}/{len(scenes)} selesai")

    label = {"windows": "Windows - tes", "elevenlabs": f"ElevenLabs {el_model}"}.get(provider, f"OpenAI {voice}")
    progress(3, f"Membuat suara ({label})...")
    # ElevenLabs gratis/Starter membatasi permintaan bersamaan → 2 sekaligus
    workers = {"windows": 1, "elevenlabs": 2}.get(provider, 4)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, range(len(scenes))))

    gap = b"\x00\x00" * int(SAMPLE_RATE * SCENE_GAP)
    full = bytearray()
    timing = []
    for i, pcm in enumerate(clips):
        start = len(full) / BYTES_PER_SEC
        full += pcm
        dur = len(pcm) / BYTES_PER_SEC
        entry = {"index": i, "start": round(start, 3), "duration": round(dur, 3)}
        if words[i]:
            entry["words"] = words[i]  # waktu tiap kata dari ElevenLabs (relatif klip scene)
        timing.append(entry)
        full += gap
    write_wav(pdir / "voice.wav", bytes(full))
    progress(100, "Voiceover selesai")
    return {
        "provider": provider,
        "voice": {"openai": voice, "elevenlabs": el_voice}.get(provider, "windows"),
        "total": round(len(full) / BYTES_PER_SEC, 3),
        "scenes": timing,
        "narrations": [s["narration"] for s in scenes],
        "signature": signature(script, settings),
    }


def signature(script: dict, settings: dict) -> dict:
    """Pengaturan yang memengaruhi suara; kalau berubah, suara perlu dibuat ulang."""
    provider = settings.get("voice_provider") or kunci.penyedia_suara()
    sig = {
        "provider": provider,
        "voice": settings.get("voice", DEFAULT_VOICE),
        "speed": float(settings.get("speed") or 1.0),
        "notes": settings.get("voice_notes", ""),
        "instructions": script.get("voice_instructions", ""),
        "language": settings.get("language", ""),
    }
    if provider == "elevenlabs":
        sig.update(el_voice=settings.get("el_voice", ""), el_model=settings.get("el_model") or elevenlabs.DEFAULT_MODEL)
    return sig
