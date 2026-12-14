"""Agent ILUSTRASI — OpenAI Image API menggambar ilustrasi per scene dari prompt yang ditulis Claude.

Nama file gambar = hash dari (gaya + prompt + versi). Jadi:
- gambar yang sudah ada tidak dibuat ulang (tidak bayar dua kali),
- mengubah prompt / gaya otomatis membuat gambar baru saat langkah Ilustrasi/Render,
- tombol "Gambar ulang" menaikkan versi (image_variant) untuk dapat variasi baru.
"""
import base64
import hashlib
import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import kunci
from agents.assets import media_dir
from config import DEFAULT_IMAGE_QUALITY, IMAGE_QUALITIES, OPENAI_IMAGE_MODEL, OPENAI_IMAGE_SIZE, TEXT_LAYOUTS

FALLBACK_SIZE = "1024x1536"
_size_lock = threading.Lock()
_size = {"value": OPENAI_IMAGE_SIZE}

RULES = (
    "Vertical 9:16 composition for a phone screen. Keep the main subject in the upper two thirds; "
    "the lower third should be calm and uncluttered. Absolutely no text, letters, numbers, captions, "
    "logos, user interface elements or watermarks."
)


PLATE_RULES = (
    "This image is only a background plate: the user's real product photo will be placed on top of it in the center. "
    "No people, no characters, no products, no bottles or packaging. Keep the center of the frame empty and calm."
)


STAGE_RULES = (
    "This image is only an empty stage for a 2D cut-out animation: animated characters and objects will be placed "
    "on top of it. No people, no characters, no animals, no vehicles and no main objects. Show the location with a "
    "clear ground or floor surface filling the lower part of the frame (horizon or floor line at about 55% from the "
    "top), so characters can stand on it. Keep the middle area open and uncluttered."
)

SPRITE_RULES = (
    "A single standalone cut-out sprite for a 2D animation, isolated on a fully transparent background. "
    "The whole subject is visible with nothing cropped, centered with a small margin. If it is a person, animal "
    "or character: full body, standing, three-quarter view facing toward the right side of the frame. If it is an "
    "object with a front, it faces right. Clean crisp edges, no ground, no cast shadow, no background scenery, "
    "no frame. Absolutely no text, letters, numbers or logos."
)


def base_style(script: dict) -> str:
    """art_style tanpa kalimat "Recurring character" (untuk latar & sprite yang punya deskripsi sendiri)."""
    return (script.get("art_style") or "").split("Recurring character")[0].strip()


def is_plate(scene: dict) -> bool:
    """Gambar di belakang aset (produk melayang / HP / kartu / logo) → hanya latar, tanpa orang."""
    return bool(scene.get("asset")) and scene.get("layout") in ("asset", "cta") and scene.get("asset_style") != "full"


def full_prompt(script: dict, scene: dict) -> str:
    style = (script.get("art_style") or "").strip()
    stage = scene.get("layout") == "animation"
    if style and (stage or is_plate(scene)):
        # Deskripsi karakter di art_style membuat model ikut menggambar orang; untuk latar cukup gayanya saja.
        style = base_style(script)
    extra = STAGE_RULES if stage else PLATE_RULES if is_plate(scene) else ""
    parts = [f"Art style: {style}" if style else "", f"Scene: {scene['image_prompt']}", extra, RULES]
    return "\n\n".join(p for p in parts if p)


# ----------------------------------------------------------------------------- sprite (pemeran animasi)
def sprites_dir(pdir: Path) -> Path:
    d = media_dir(pdir) / "sprites"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sprite_prompt(script: dict, member: dict) -> str:
    style = base_style(script)
    parts = [f"Art style: {style}" if style else "", f"Subject: {member['description']}", SPRITE_RULES]
    return "\n\n".join(p for p in parts if p)


def sprite_key(script: dict, member: dict) -> str:
    raw = f"{sprite_prompt(script, member)}|v{member.get('sprite_variant', 0)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def trim_sprite(data_or_path, dest: Path) -> None:
    """Buang ruang transparan di sekeliling sprite supaya posisi berdiri di 'lantai' pas."""
    from PIL import Image

    im = Image.open(data_or_path if isinstance(data_or_path, Path) else io.BytesIO(data_or_path)).convert("RGBA")
    alpha = im.getchannel("A").point(lambda a: 255 if a > 24 else 0)
    box = alpha.getbbox()
    if box:
        pad = 6
        box = (max(0, box[0] - pad), max(0, box[1] - pad), min(im.width, box[2] + pad), min(im.height, box[3] + pad))
        im = im.crop(box)
    tmp = dest.with_suffix(".part.png")
    im.save(tmp, "PNG")
    tmp.replace(dest)


def cast_by_name(script: dict) -> dict[str, dict]:
    return {m["name"]: m for m in script.get("cast", [])}


def sprite_path(pdir: Path, script: dict, name: str) -> Path | None:
    """File sprite untuk pemeran `name` (atau aset user, mis. 'a1'), None kalau belum ada."""
    from agents import assets as assets_store

    member = cast_by_name(script).get(name)
    if member:
        p = sprites_dir(pdir) / f"{sprite_key(script, member)}.png"
        return p if p.exists() else None
    asset = assets_store.by_id(pdir).get(name)
    if asset and asset["kind"] == "image" and asset.get("alpha"):
        src = assets_store.assets_dir(pdir) / asset["file"]
        p = sprites_dir(pdir) / f"asset_{asset['id']}_{int(src.stat().st_mtime)}.png"
        if not p.exists() and src.exists():
            trim_sprite(src, p)
        return p if p.exists() else None
    return None


def used_cast(script: dict) -> list[str]:
    names = []
    for sc in script["scenes"]:
        if sc.get("layout") == "animation":
            for a in sc.get("actors", []):
                if a["name"] in cast_by_name(script) and a["name"] not in names:
                    names.append(a["name"])
    return names


def missing_sprites(pdir: Path, script: dict) -> list[str]:
    return [n for n in used_cast(script) if not sprite_path(pdir, script, n)]


def image_key(script: dict, scene: dict) -> str:
    raw = f"{full_prompt(script, scene)}|v{scene.get('image_variant', 0)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def images_dir(pdir: Path) -> Path:
    d = media_dir(pdir) / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def image_rel(pdir: Path, script: dict, scene: dict) -> str | None:
    """Path relatif terhadap media/ (untuk Remotion), atau None kalau belum ada."""
    if not scene.get("image_prompt"):
        return None
    name = f"{image_key(script, scene)}.jpg"
    return f"images/{name}" if (images_dir(pdir) / name).exists() else None


def quality_plan(settings: dict) -> dict:
    """Kualitas untuk latar & pemeran, dan apakah scene teks diberi gambar AI."""
    q = settings.get("image_quality") if settings.get("image_quality") in IMAGE_QUALITIES else DEFAULT_IMAGE_QUALITY
    if q == "hemat":
        return {"name": q, "bg": "low", "sprite": "medium", "text_images": False}
    if q == "low":
        return {"name": q, "bg": "low", "sprite": "low", "text_images": False}
    return {"name": q, "bg": q, "sprite": q, "text_images": True}


def needs_image(scene: dict, settings: dict | None) -> bool:
    if not scene.get("image_prompt"):
        return False
    if settings is not None and not quality_plan(settings)["text_images"]:
        # scene teks (kalimat besar, daftar, angka, penutup) cukup latar gradasi
        return scene.get("layout") not in TEXT_LAYOUTS or bool(scene.get("asset"))
    return True


def missing(pdir: Path, script: dict, settings: dict | None = None) -> list[int]:
    """Scene yang butuh gambar tapi belum ada. Prompt yang sama persis cukup digambar sekali."""
    out, seen = [], set()
    for i, sc in enumerate(script["scenes"]):
        if needs_image(sc, settings) and not image_rel(pdir, script, sc):
            key = image_key(script, sc)
            if key not in seen:
                seen.add(key)
                out.append(i)
    return out


class Skip(Exception):
    """Gambar scene ini dilewati (mis. ditolak filter keamanan), proses lain jalan terus."""


_clients: dict = {}
_client_lock = threading.Lock()


def _client(key: str):
    """Satu klien OpenAI per kunci (dipakai ulang antar gambar)."""
    import openai

    with _client_lock:
        if key not in _clients:
            _clients[key] = openai.OpenAI(api_key=key, timeout=300, max_retries=3)
        return _clients[key]


def _generate_one(prompt: str, quality: str, sprite: bool = False) -> bytes:
    """Satu gambar; kunci yang ditolak atau kuotanya habis dilewati otomatis (gudang kunci)."""
    return kunci.jalankan("openai", lambda k: _generate_with(_client(k["nilai"]), prompt, quality, sprite))


def _generate_with(client, prompt: str, quality: str, sprite: bool = False) -> bytes:
    import openai

    with _size_lock:
        size = _size["value"]
    if sprite:  # potongan karakter/benda berlatar transparan
        kwargs = dict(model=OPENAI_IMAGE_MODEL, prompt=prompt, size="1024x1024", quality=quality, n=1,
                      background="transparent", output_format="png")
    else:
        kwargs = dict(model=OPENAI_IMAGE_MODEL, prompt=prompt, size=size, quality=quality, n=1,
                      output_format="jpeg", output_compression=90)
    try:
        result = client.images.generate(**kwargs)
    except openai.BadRequestError as e:
        msg = str(e.message).lower()
        if "size" in msg and not sprite and size != FALLBACK_SIZE:
            with _size_lock:
                _size["value"] = FALLBACK_SIZE  # ukuran custom ditolak → pakai ukuran standar
            result = client.images.generate(**{**kwargs, "size": FALLBACK_SIZE})
        elif "moderation" in msg or "safety" in msg or "policy" in msg:
            raise Skip("ditolak filter keamanan OpenAI — ubah prompt-nya") from e
        else:
            raise RuntimeError(f"Permintaan gambar ditolak OpenAI: {e.message}") from e
    except openai.AuthenticationError as e:
        raise kunci.Ganti("salah", "API key OpenAI ditolak (salah atau dicabut). Periksa di ⚙️ Pengaturan API.") from e
    except openai.PermissionDeniedError as e:
        raise kunci.Ganti(
            "lain",
            "Akun OpenAI belum boleh memakai model gambar. Biasanya organisasi perlu diverifikasi dulu di "
            "platform.openai.com → Settings → Organization → General (Verify Organization). "
            f"Detail: {e.message}"
        ) from e
    except openai.NotFoundError as e:
        raise RuntimeError(f"Model gambar '{OPENAI_IMAGE_MODEL}' tidak tersedia. Cek OPENAI_IMAGE_MODEL di .env.") from e
    except openai.RateLimitError as e:
        raise kunci.Ganti("kuota", "Kena rate limit / kuota OpenAI habis. Tunggu sebentar atau cek billing OpenAI.") from e
    except openai.APIConnectionError as e:
        raise RuntimeError("Tidak bisa terhubung ke OpenAI. Cek koneksi internet.") from e
    except openai.APIStatusError as e:
        raise RuntimeError(f"Error dari server OpenAI saat membuat gambar ({e.status_code}).") from e
    return base64.b64decode(result.data[0].b64_json)


def check(key: str) -> str:
    """Uji satu API key OpenAI tanpa biaya (membaca daftar model). RuntimeError kalau kuncinya tidak bisa dipakai."""
    import openai

    try:
        models = openai.OpenAI(api_key=key, timeout=30, max_retries=1).models.list()
    except openai.AuthenticationError as e:
        raise RuntimeError("API key OpenAI ditolak (salah atau dicabut).") from e
    except openai.PermissionDeniedError as e:
        raise RuntimeError(f"API key OpenAI tidak punya izin: {e.message}") from e
    except openai.RateLimitError as e:
        raise RuntimeError("Kunci diterima, tetapi kena rate limit / kuota OpenAI habis. Cek billing OpenAI.") from e
    except openai.APIConnectionError as e:
        raise RuntimeError("Tidak bisa terhubung ke OpenAI. Cek koneksi internet.") from e
    except openai.APIStatusError as e:
        raise RuntimeError(f"Error dari server OpenAI ({e.status_code}).") from e
    ids = {m.id for m in models.data}
    note = "" if OPENAI_IMAGE_MODEL in ids else f" Catatan: model gambar '{OPENAI_IMAGE_MODEL}' tidak ada di daftar akun ini."
    return "Kunci berlaku (saldo tidak bisa dibaca lewat API; cek di platform.openai.com → Billing)." + note


def generate(pdir: Path, script: dict, settings: dict, progress=lambda pct, msg: None,
             only: list[int] | None = None, required: bool = True, only_sprites: list[str] | None = None) -> list[str]:
    """Buat ilustrasi scene + sprite pemeran animasi yang belum ada. Mengembalikan daftar peringatan."""
    if only_sprites is not None:
        scenes_todo, sprites_todo = [], [n for n in missing_sprites(pdir, script) if n in only_sprites]
    else:
        scenes_todo = [i for i in missing(pdir, script, settings) if only is None or i in only]
        sprites_todo = missing_sprites(pdir, script) if only is None else []
    total = len(scenes_todo) + len(sprites_todo)
    if not total:
        progress(100, "Semua ilustrasi sudah ada")
        return []
    if not kunci.ada("openai"):
        if required:
            raise RuntimeError("Belum ada API key OpenAI (isi di ⚙️ Pengaturan API). Ilustrasi AI butuh key OpenAI.")
        progress(100, "API key OpenAI belum diisi: ilustrasi dilewati, scene memakai latar gradasi")
        return ["Ilustrasi dilewati (API key OpenAI belum diisi)"]

    plan = quality_plan(settings)
    out_dir = images_dir(pdir)
    cast = cast_by_name(script)
    warnings: list[str] = []
    what = f"{len(scenes_todo)} ilustrasi" + (f" + {len(sprites_todo)} pemeran animasi" if sprites_todo else "")
    progress(2, f"Menggambar {what} ({OPENAI_IMAGE_MODEL}, mode {plan['name']})...")

    def work_scene(i: int) -> None:
        sc = script["scenes"][i]
        data = _generate_one(full_prompt(script, sc), plan["bg"])
        tmp = out_dir / f"{image_key(script, sc)}.part"
        tmp.write_bytes(data)
        tmp.replace(out_dir / f"{image_key(script, sc)}.jpg")

    def work_sprite(name: str) -> None:
        member = cast[name]
        data = _generate_one(sprite_prompt(script, member), plan["sprite"], sprite=True)
        trim_sprite(data, sprites_dir(pdir) / f"{sprite_key(script, member)}.png")

    done = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(work_scene, i): f"Scene {i + 1}" for i in scenes_todo}
        futures.update({pool.submit(work_sprite, n): f"Pemeran '{n}'" for n in sprites_todo})
        for fut in as_completed(futures):
            label = futures[fut]
            try:
                fut.result()
            except Skip as e:
                warnings.append(f"{label}: {e}")
            except Exception:
                for other in futures:
                    other.cancel()
                raise
            done += 1
            progress(5 + int(95 * done / total), f"Ilustrasi selesai: {done}/{total}")
    for w in warnings:
        progress(100, w)
    return warnings
