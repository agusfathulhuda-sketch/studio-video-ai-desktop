"""Sinkronisasi: cari waktu tiap kata (faster-whisper), lalu susun data untuk Remotion.

Kata-kata caption SELALU diambil dari naskah (bukan hasil transkripsi), whisper hanya
dipakai untuk mencari KAPAN kata itu diucapkan. Kalau whisper gagal/tidak tersedia,
waktu diperkirakan dari panjang kata (tetap cukup rapi karena per scene pendek).
"""
import re
import threading
from difflib import SequenceMatcher
from pathlib import Path

from agents import assets as assets_store
from agents import animator, image_agent
from config import DEFAULT_PALETTE, FPS, LEAD_FRAMES, SCENE_GAP, TAIL, TRANS_FRAMES, USE_WHISPER, WHISPER_MODEL

_model = None
_model_lock = threading.Lock()

def norm(token: str) -> str:
    return re.sub(r"[^\w]", "", token.lower(), flags=re.UNICODE).replace("_", "")


def lang_code(language: str) -> str | None:
    lang = (language or "").lower()
    for key, code in [("indonesia", "id"), ("inggris", "en"), ("english", "en"), ("melayu", "ms"),
                      ("malay", "ms"), ("jawa", "jw"), ("sunda", "su")]:
        if key in lang:
            return code
    return None


def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            _model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        return _model


def load_audio_16k(wav: Path):
    """Baca WAV mono 16-bit → float32 16 kHz (format yang diminta whisper).

    Sengaja tidak memakai decoder bawaan faster-whisper (PyAV) karena versi PyAV baru
    tidak kompatibel dengan faster-whisper 1.2.x.
    """
    import wave

    import numpy as np

    with wave.open(str(wav), "rb") as w:
        rate = w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    audio = pcm.astype(np.float32) / 32768.0
    if rate != 16000 and len(audio):
        n_out = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n_out), np.arange(len(audio)), audio).astype(np.float32)
    return audio


def whisper_words(wav: Path, prompt: str, language: str | None) -> list[dict]:
    model = _get_model()
    segments, _info = model.transcribe(
        load_audio_16k(wav), language=language, word_timestamps=True, initial_prompt=prompt[:800],
        condition_on_previous_text=False, beam_size=5,
    )
    out = []
    for seg in segments:
        for w in seg.words or []:
            if norm(w.word):
                out.append({"t": norm(w.word), "start": float(w.start), "end": float(w.end)})
    return out


def align(words: list[str], heard: list[dict], duration: float) -> list[tuple[float, float]]:
    """Beri waktu (start, end) untuk setiap kata naskah."""
    n = len(words)
    times: list[tuple[float, float] | None] = [None] * n
    if heard:
        a = [norm(w) for w in words]
        b = [h["t"] for h in heard]
        for blk in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
            for k in range(blk.size):
                h = heard[blk.b + k]
                times[blk.a + k] = (h["start"], h["end"])

    # Isi kata yang tidak ketemu: bagi rata (berdasar panjang huruf) di antara jangkar terdekat.
    lead, trail = min(0.08, duration * 0.05), min(0.15, duration * 0.05)
    i = 0
    while i < n:
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < n and times[j] is None:
            j += 1
        t0 = times[i - 1][1] if i > 0 else lead
        t1 = times[j][0] if j < n else max(t0 + 0.2 * (j - i), duration - trail)
        weights = [max(len(words[k]), 2) for k in range(i, j)]
        total = sum(weights)
        cur = t0
        for k, wgt in zip(range(i, j), weights):
            step = (t1 - t0) * wgt / total
            times[k] = (cur, cur + step)
            cur += step
        i = j

    # Pastikan urut & di dalam durasi scene.
    fixed, last = [], 0.0
    for s, e in times:  # type: ignore[misc]
        s = min(max(s, last), duration)
        e = min(max(e, s + 0.05), duration)
        fixed.append((round(s, 3), round(e, 3)))
        last = s
    return fixed


def highlight_mask(words: list[str], phrases: list[str]) -> list[bool]:
    a = [norm(w) for w in words]
    mask = [False] * len(words)
    for phrase in phrases:
        p = [norm(t) for t in phrase.split() if norm(t)]
        if not p:
            continue
        for i in range(len(a) - len(p) + 1):
            if a[i:i + len(p)] == p:
                for k in range(i, i + len(p)):
                    mask[k] = True
    return mask


def make_chunks(words: list[str], times, mask, duration: float) -> list[dict]:
    chunks, cur = [], []
    for i, w in enumerate(words):
        if cur:
            prev = words[i - 1]
            chars = sum(len(words[k]) for k in cur)
            gap = times[i][0] - times[i - 1][1]
            if len(cur) >= 3 or prev[-1] in ",.!?;:" or chars + len(w) > 22 or gap > 0.6:
                chunks.append(cur)
                cur = []
        cur.append(i)
    if cur:
        chunks.append(cur)
    out = []
    for ci, idxs in enumerate(chunks):
        start = times[idxs[0]][0]
        end = times[chunks[ci + 1][0]][0] if ci + 1 < len(chunks) else duration
        out.append({
            "start": start,
            "end": round(end, 3),
            "words": [{"text": words[k], "start": times[k][0], "end": times[k][1], "hl": mask[k]} for k in idxs],
        })
    return out


def find_word_time(words, times, label: str, cursor: int) -> tuple[float | None, int]:
    toks = [norm(t) for t in re.split(r"[\s/]+", label) if norm(t)]
    if not toks:
        return None, cursor
    first = toks[0]
    a = [norm(w) for w in words]
    for i in range(cursor, len(a)):
        if a[i] == first or (len(first) >= 4 and (a[i].startswith(first) or first.startswith(a[i]) and len(a[i]) >= 4)):
            return times[i][0], i + 1
    return None, cursor


def default_spread(n: int, duration: float) -> list[float]:
    start = min(0.4, duration * 0.1)
    span = max(duration * 0.75 - start, 0.1)
    return [round(start + span * i / max(n, 1), 3) for i in range(n)]


def list_times(items: list[dict], words, times, duration: float) -> list[float]:
    """Kapan tiap item list muncul: saat labelnya diucapkan (atau dibagi rata)."""
    spread = default_spread(len(items), duration)
    out, cursor, last = [], 0, -1.0
    for k, item in enumerate(items):
        t, cursor = find_word_time(words, times, item.get("label", ""), cursor)
        if t is None:
            t = spread[k]
        t = max(t, last + 0.25)
        out.append(round(min(t, duration - 0.3), 3))
        last = t
    return out


def _animation_clip(pdir: Path, script: dict, sc: dict, i: int, voice: dict, visual_dur: float,
                    words, times, image: str | None, palette: dict) -> str | None:
    """Klip animasi FFmpeg untuk satu scene. Panjangnya = lama layer scene di Remotion (termasuk transisi)."""
    vt = voice["scenes"][i]
    lead = LEAD_FRAMES / FPS if i > 0 else 0.0
    nxt = voice["scenes"][i + 1]["start"] if i + 1 < len(voice["scenes"]) else None
    until = nxt - LEAD_FRAMES / FPS + TRANS_FRAMES / FPS if nxt is not None else vt["start"] + visual_dur
    clip_len = until - (vt["start"] - lead) + 0.1
    actors = []
    for k, a in enumerate(sc.get("actors", [])):
        sprite = image_agent.sprite_path(pdir, script, a["name"])
        if not sprite:
            continue
        t = None
        if a.get("cue"):
            t, _ = find_word_time(words, times, a["cue"], 0)
        if t is None:
            t = 0.05 + k * 0.4
        rigid = a["name"] not in image_agent.cast_by_name(script)  # aset user: produk/logo
        actors.append({**a, "sprite": sprite, "t0": t + lead, "rigid": rigid,
                       "facing": "right" if rigid else a.get("facing", "right")})
    if not actors:
        return None
    return animator.build_clip(pdir, image, actors, clip_len, palette)


def build(pdir: Path, script: dict, voice: dict, settings: dict, progress=lambda pct, msg: None) -> dict:
    language = lang_code(settings.get("language", ""))
    use_whisper = USE_WHISPER
    assets = assets_store.by_id(pdir)
    palette = {**DEFAULT_PALETTE, **(script.get("palette") or {})}
    scenes_out = []
    n = len(script["scenes"])
    for i, (sc, vt) in enumerate(zip(script["scenes"], voice["scenes"])):
        words = sc["narration"].split()
        dur = float(vt["duration"])
        heard = []
        el_words = vt.get("words")
        if el_words:  # ElevenLabs sudah memberi waktu tiap kata → tidak perlu Whisper
            heard = [{"t": norm(w["text"]), "start": float(w["start"]), "end": float(w["end"])}
                     for w in el_words if norm(w["text"])]
        elif use_whisper:
            try:
                if i == 0 and _model is None:
                    progress(5, f"Memuat model whisper '{WHISPER_MODEL}' (pemakaian pertama: download ±460 MB)...")
                heard = whisper_words(pdir / "audio" / f"scene_{i + 1:02d}.wav", sc["narration"], language)
            except Exception as e:  # noqa: BLE001 - whisper opsional, lanjut dengan perkiraan
                progress(10, f"Whisper tidak bisa dipakai ({e}); pakai perkiraan waktu.")
                use_whisper = False
        times = align(words, heard, dur)
        mask = highlight_mask(words, sc.get("highlight", []))
        is_last = i == n - 1
        visual_dur = dur + (TAIL if is_last else SCENE_GAP)

        asset = None
        a = assets.get(sc.get("asset") or "")
        if a and (assets_store.assets_dir(pdir) / a["file"]).exists():
            asset = {"src": f"assets/{a['file']}", "kind": a["kind"], "w": a["w"], "h": a["h"],
                     "alpha": bool(a.get("alpha")), "duration": a.get("duration", 0)}
        layout = sc.get("layout", "statement")
        image = image_agent.image_rel(pdir, script, sc)
        if layout == "asset" and not asset:
            layout = "illustration" if image else "statement"
        video = None
        if layout == "animation":
            video = _animation_clip(pdir, script, sc, i, voice, visual_dur, words, times, image, palette)
            if video:
                progress(10 + int(85 * (i + 1) / n), f"Animasi FFmpeg scene {i + 1}/{n}")
            else:
                layout = "illustration" if image else "statement"
        items = sc.get("items", [])
        scenes_out.append({
            "index": i,
            "start": vt["start"],
            "duration": round(visual_dur, 3),
            "chunks": make_chunks(words, times, mask, visual_dur),
            "layout": layout,
            "image": image,
            "video": video,
            "motion": sc.get("motion", "zoom_in"),
            "asset": asset,
            "assetStyle": sc.get("asset_style", "hero"),
            "text": sc.get("text", "") or ("" if layout != "statement" else " ".join(words[:5])),
            "subtext": sc.get("subtext", ""),
            "items": items,
            "times": list_times(items, words, times, dur) if layout == "list" else [],
        })
        progress(10 + int(85 * (i + 1) / n), f"Sinkron kata scene {i + 1}/{n}")

    last = scenes_out[-1]
    return {
        "fps": FPS,
        "timing": {"lead": LEAD_FRAMES, "trans": TRANS_FRAMES},
        "duration": round(last["start"] + last["duration"], 3),
        "brand": settings.get("brand", ""),
        "palette": palette,
        "scenes": scenes_out,
        "whisper": bool(use_whisper),
    }
