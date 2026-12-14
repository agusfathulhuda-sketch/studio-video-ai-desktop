"""Agent NASKAH — Claude sebagai sutradara kreatif: dari naskah/product knowledge + aset user,
Claude menyusun scene, narasi, prompt ilustrasi AI, dan penempatan aset (JSON terstruktur).

Dua cara memanggil Claude; akunnya diatur di halaman ⚙️ Pengaturan API (gudang kunci, `kunci.py`):
- akun "login": lewat Claude Code (mode -p) yang login dengan langganan Claude (Pro/Max/Team) di PC ini. Kredensialnya
                disimpan Claude Code sendiri; aplikasi ini tidak pernah membaca atau menyalinnya.
- akun "api"  : lewat Claude API dengan API key Anthropic (bayar per pemakaian).
Boleh lebih dari satu akun: kalau akun teratas kena batas pemakaian atau ditolak, akun berikutnya dicoba otomatis.
"""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import anthropic

import kunci
from agents import assets as assets_store
from agents.animator import ACTIONS
from config import ART_STYLES, DEFAULT_PALETTE, find_claude_cli

LAYOUTS = ["illustration", "animation", "asset", "statement", "list", "stat", "cta"]
MOTIONS = ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down"]
ASSET_STYLES = ["hero", "phone", "full", "card", "logo"]
POSITIONS = ["left", "center", "right"]
SIZES = ["small", "medium", "large"]
NAME_RE = re.compile(r"^[a-z0-9_]{1,24}$")

S = {"type": "string"}


def script_schema(asset_ids: list[str]) -> dict:
    scene = {
        "type": "object",
        "properties": {
            "narration": S,
            "highlight": {"type": "array", "items": S},
            "layout": {"type": "string", "enum": LAYOUTS},
            "image_prompt": S,
            "motion": {"type": "string", "enum": MOTIONS},
            "asset": {"type": "string", "enum": [""] + asset_ids},
            "asset_style": {"type": "string", "enum": ASSET_STYLES},
            "text": S,
            "subtext": S,
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"icon": S, "label": S},
                    "required": ["icon", "label"],
                    "additionalProperties": False,
                },
            },
            "actors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": S,
                        "action": {"type": "string", "enum": ACTIONS},
                        "position": {"type": "string", "enum": POSITIONS},
                        "size": {"type": "string", "enum": SIZES},
                        "facing": {"type": "string", "enum": ["right", "left"]},
                        "cue": S,
                    },
                    "required": ["name", "action", "position", "size", "facing", "cue"],
                    "additionalProperties": False,
                },
            },
        },
        "additionalProperties": False,
    }
    scene["required"] = list(scene["properties"])
    palette = {
        "type": "object",
        "properties": {"bg": S, "accent": S, "highlight": S},
        "required": ["bg", "accent", "highlight"],
        "additionalProperties": False,
    }
    cast = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"name": S, "description": S},
            "required": ["name", "description"],
            "additionalProperties": False,
        },
    }
    top = {
        "title": S,
        "art_style": S,
        "palette": palette,
        "cast": cast,
        "voice_instructions": S,
        "social_caption": S,
        "scenes": {"type": "array", "items": scene},
    }
    return {"type": "object", "properties": top, "required": list(top), "additionalProperties": False}


SYSTEM_PROMPT = """You are the creative director and scriptwriter of short vertical videos (Instagram Reels / TikTok / Shorts, 1080x1920).
The user gives you source material (a story, a script, or product knowledge) and possibly their own media assets (product photos, screenshots, logos, short clips). You plan the whole video: the narration, the scene breakdown, what is on screen in every scene, which AI illustrations to generate, and where each asset appears. Your JSON is rendered automatically, so it is the whole video.

HOW THE VIDEO IS MADE
- Each scene is one beat. Its narration is spoken by a text-to-speech voice and the scene lasts exactly as long as that narration (typically 2-6 seconds).
- Captions show the narration word by word in the lower part of the screen. `highlight` = the 1-3 words or short phrases per scene that carry the meaning, copied exactly from that scene's narration; they are emphasized in color.
- `layout` chooses what fills the screen:
  - "illustration": a full-screen AI illustration generated from `image_prompt`. `text` = optional tiny kicker label shown at the top (max 3 words, e.g. "MASALAHNYA"), or "".
  - "animation": a simple 2D cut-out animation (characters and objects move like paper puppets over a background; rendered with FFmpeg). `image_prompt` = the empty stage: the location only, with NO people, characters, animals or vehicles, and a ground or floor across the lower part. `actors` = 1-3 performers on that stage, each:
      name: a cast member's name, or the id of a user asset that has a transparent background (e.g. the product). User assets are shown exactly as they are: never mirrored, rotated or altered, so they only use pop_in, drop_in, bounce, walk_in (slides in), float or rise, and their facing is ignored
      action: walk_in (walks in from the side and stops), walk_across (walks through the whole frame), pop_in (appears with a small hop, then idles), bounce (jumps repeatedly: excited, happy), wobble (rocks side to side: talking, waving, laughing), shake (trembles: scared, shocked, cold), drop_in (falls from above and bounces: surprise, arrival), float (hovers in the air: balloons, birds, ideas), rise (rises from low to high: lift-off, growth), fly_across (flies through the frame in an arc: planes, birds), spin (rotates: coins, gears, wheels)
      position: left | center | right (ground actions stand on the floor; air actions ignore it)
      size: small | medium | large (a person close to the camera = large)
      facing: right | left (where the actor looks or moves)
      cue: a word or short phrase copied exactly from this scene's narration; the actor appears when it is spoken ("" = at the start)
    Movement is whole-body only (no moving limbs or mouths), so choose actions that read clearly that way. `text` = optional tiny kicker label at the top, or "".
  - "asset": one of the user's assets (`asset` = its id), displayed according to `asset_style`:
      hero  = the product/object floating in the center with a glow (best for product photos, ideally with a transparent background)
      phone = inside a smartphone frame (app screenshots, websites, social posts; long screenshots scroll)
      full  = full screen with a slow camera move (lifestyle photos, video clips)
      card  = a tilted photo card (photos, testimonials, documents)
      logo  = a logo reveal (brand logos)
    `image_prompt` (optional) = an AI background plate behind a hero/phone/card/logo asset: a place or atmosphere only, with no people and an empty center (the asset covers it); "" = a soft color gradient. `text` = optional short label (e.g. the product name), `subtext` = optional (e.g. the key benefit).
  - "statement": a big kinetic-typography phrase. `text` = max 6 words, `subtext` = optional short line. `image_prompt` optional (shown dimmed behind the words).
  - "list": `text` = heading (max 4 words), `items` = 2-5 {icon: one emoji, label: 1-3 words}. Each item pops in when its label is spoken, so every label must appear word-for-word in this scene's narration, in the same order. `image_prompt` optional (dimmed background).
  - "stat": a number that counts up. `text` = the number with its unit, e.g. "87%", "3x", "10.000+"; `subtext` = what it measures (max 6 words). Only numbers stated in the source material. `image_prompt` optional.
  - "cta": the closing call to action. `text` = headline (max 5 words), `subtext` = the action (e.g. "Klik link di bio"), `asset` = optional logo or product id shown above the headline. `image_prompt` optional.
- Unused fields: "" (or [] for items and actors). Always fill `motion` (the camera move over the image: zoom_in, zoom_out, pan_left, pan_right, pan_up, pan_down; vary them) and `asset_style` (use "hero" when no asset is shown).

ILLUSTRATIONS
- The video must feel illustrated: give most scenes an `image_prompt` that visualizes what that scene's narration says (a concrete moment, situation, or visual metaphor), not generic stock imagery. Scenes that show an asset full screen don't need one.
- Image prompts are in English, 1-3 sentences: subject, action, setting, composition, mood. Don't restate the art style there (it is prepended from `art_style`). Never ask for text, letters, numbers, logos, user interfaces or watermarks inside the image.
- Keep the main subject in the upper two thirds of the frame; the lower third is covered by captions.
- When several scenes happen in the same place, reuse exactly the same image_prompt text for them: the background is then generated only once and the location stays consistent (the actors and camera motion still make each scene different).
- `art_style`: one English paragraph defining ONE consistent look for every illustration (medium, rendering, color palette, lighting, mood). If a recurring character appears, end the paragraph with a sentence starting exactly "Recurring character:" that fixes their age, appearance and clothing so they stay consistent across scenes. Follow the user's requested style if given.
- The image model cannot reproduce the user's real product, packaging or logo faithfully, so never ask it to draw them; show the real asset instead (you may illustrate people, places and situations around it).

CAST (for "animation" scenes)
- `cast` lists every character or object that performs in animation scenes. Each is drawn ONCE as an isolated full-body cut-out and reused across scenes, so it stays consistent. name = short lowercase id (letters, digits, underscore, e.g. "sari", "balloon", "sari_worried"); description = an English standalone visual description (appearance, clothing, colors, expression, pose) that fits art_style.
- The same character with another emotion or pose = a separate entry with the identical appearance description plus the new expression/pose. Keep the cast small (max 6 entries).
- Never put the user's product or logo in the cast; use its asset id as the actor name instead. `cast` = [] if no animation scenes are used.

ASSETS
- Use every relevant asset at least once, where it supports what is being said: the product when it is first named, a screenshot when that feature is explained, the logo in the closing scene, and so on. Refer to assets only by their ids. Skip assets that don't fit the story.

WRITING
- Write for the ear: natural, conversational, short sentences, 1-2 per scene. Write numbers and names the way they are spoken.
- Scene 1 is the hook and must stop the scroll (a surprising claim, a relatable problem, a bold question). The last scene uses the "cta" layout.
- Stay faithful to the source material: never invent product claims, prices, numbers, features or facts that are not in it.
- Vary the layouts; never use the same layout more than twice in a row.

ALSO WRITE
- palette: three hex colors (#rrggbb) that match the art style: bg = a dark base color for backgrounds and caption shading; accent = UI elements (labels, progress, buttons); highlight = emphasized caption words (must be clearly readable on dark backgrounds).
- voice_instructions: 1-2 English sentences telling the TTS voice how to speak (language and accent, tone, pace). Example: "Speak natural, casual Indonesian like a friendly Jakarta creator; warm and energetic, medium-fast pace."
- social_caption: a ready-to-post caption in the narration language (short hook, key points, a few hashtags)."""


def _brief(settings: dict) -> str:
    style_key = settings.get("art_style") or "auto"
    style_desc = ART_STYLES.get(style_key, ART_STYLES["auto"])[1]
    notes = (settings.get("art_notes") or "").strip()
    if style_desc and notes:
        style = f"{style_desc}. Extra notes from the user: {notes}"
    elif style_desc or notes:
        style = style_desc or notes
    else:
        style = "your choice: pick a distinctive look that fits the content and audience"

    content = (settings.get("content") or "").strip()
    if not content:  # proyek versi lama: topik + detail
        content = "\n".join(filter(None, [settings.get("topic", ""), settings.get("details", "")]))

    if settings.get("narration_mode") == "verbatim":
        narration = (
            "The user's source material below IS the narration. Use it verbatim: same words, same order, nothing "
            "added, removed or paraphrased (you may only fix obvious typos and drop headings or stage directions). "
            "Split it into scenes at natural sentence boundaries, about 6-22 words per scene."
        )
    else:
        duration = int(settings.get("duration") or 45)
        narration = (
            "Write the narration yourself from the source material, selecting what matters most. "
            f"Target length: about {duration} seconds of speech, so roughly {round(duration * 2.4)} words in total, "
            f"over about {max(4, round(duration / 5))} scenes."
        )

    mode = settings.get("visual_mode") or "animation"
    visual = {
        "animation": 'Visual approach: 2D animation. Use the "animation" layout for most scenes (at least half), '
                     "especially story and action moments; use other layouts for products, numbers, lists and the "
                     "closing scene.",
        "mixed": 'Visual approach: a mix. Use "animation" where someone or something acts, "illustration" for '
                 "atmosphere and places, plus the other layouts where they fit.",
        "illustration": 'Visual approach: still illustrations with camera motion. Don\'t use the "animation" layout; '
                        "cast = [].",
    }.get(mode, "")
    if settings.get("image_quality", "hemat") in ("hemat", "low"):
        visual += (' Image budget is limited: leave image_prompt empty ("") for statement, list, stat and cta scenes '
                   "(they get a color gradient), and reuse backgrounds where the location repeats.")
    lines = [
        f"Title / topic: {settings.get('topic', '').strip() or '(derive it from the material)'}",
        f"Narration language: {settings.get('language', 'Bahasa Indonesia')}",
        f"Tone: {settings.get('style', '').strip() or 'casual, friendly, to the point'}",
    ]
    if settings.get("audience"):
        lines.append(f"Target audience: {settings['audience']}")
    if settings.get("brand"):
        lines.append(f"Brand / account name: {settings['brand']}")
    if (settings.get("brief_notes") or "").strip():  # mis. arahan dari Channel Harian
        lines.append(f"Extra directions: {settings['brief_notes'].strip()}")
    lines += [
        f"Illustration style: {style}",
        visual,
        f"Narration: {narration}",
        "",
        "SOURCE MATERIAL",
        "<<<",
        content or "-",
        ">>>",
    ]
    return "\n".join(lines)


def _asset_blocks(pdir: Path) -> list[dict]:
    items = assets_store.for_claude(pdir)
    if not items:
        return [{"type": "text", "text": "ASSETS: none. Don't use the \"asset\" layout."}]
    blocks = [{"type": "text", "text": f"ASSETS ({len(items)}). Each one is described, followed by the image:"}]
    for desc, media_type, b64 in items:
        blocks.append({"type": "text", "text": desc})
        if b64:
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}})
    return blocks


def _call(content: list[dict], pdir: Path) -> dict:
    asset_ids = [a["id"] for a in assets_store.load(pdir)]
    schema = script_schema(asset_ids)
    return clean_script(_claude(content, schema), asset_ids)


def _claude(content: list[dict], schema: dict, system: str | None = None, timeout: int = 900) -> dict:
    """Satu permintaan ke Claude lewat akun teratas di gudang kunci; akun yang kena batas/ditolak dilewati otomatis."""
    def satu(akun: dict) -> dict:
        if akun["jenis"] == "api":
            return _call_api(content, schema, system, akun["nilai"])
        return _call_claude_code(content, schema, system, timeout, akun)

    return kunci.jalankan("claude", satu)


# ----------------------------------------------------------------------------- Claude Code (login langganan)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Variabel ini dibuang supaya Claude Code memakai login langganannya, bukan API key / sesi lain.
_STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")


def _cli_env(akun: dict | None = None) -> dict:
    """Lingkungan untuk menjalankan Claude Code. Akun login tambahan punya folder login sendiri (CLAUDE_CONFIG_DIR);
    akun bawaan memakai login Claude Code PC ini apa adanya."""
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
    prof = kunci.profil(akun) if akun else None
    if prof:
        prof.mkdir(parents=True, exist_ok=True)
        env["CLAUDE_CONFIG_DIR"] = str(prof)
        env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)   # token di lingkungan akan mengalahkan login folder ini
    return env


def _call_claude_code(content: list[dict], schema: dict, system: str | None = None, timeout: int = 900,
                      akun: dict | None = None) -> dict:
    exe = find_claude_cli()
    if not exe:
        raise kunci.Ganti("salah", "Claude Code belum terpasang di PC ini. Buka ⚙️ Pengaturan API → Pasang Claude Code, "
                                   "lalu login dengan akun Claude.")
    pilihan = kunci.opsi()
    cmd = [
        exe, "-p",
        "--input-format", "stream-json",   # supaya gambar aset bisa ikut dikirim
        "--output-format", "stream-json", "--verbose",
        "--json-schema", json.dumps(schema),
        "--system-prompt-file", "",        # diisi di bawah: aturan dikirim lewat berkas, bukan lewat baris perintah
        "--model", pilihan["claude_model"],
        "--effort", pilihan["claude_effort"],
        "--tools", "",                 # tidak perlu tool apa pun, hanya menulis
        "--setting-sources", "",       # abaikan hook/plugin/setting pribadi
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]
    message = {"type": "user", "message": {"role": "user", "content": content}}
    # Aturan (system prompt) dikirim lewat BERKAS. Windows membatasi baris perintah 32.767 huruf, dan aturan sutradara
    # 3D + skema JSON sudah mendekati batas itu: sedikit lebih panjang saja -> [WinError 206] dan film gagal dibuat.
    with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as side:  # cwd kosong: tidak membaca file proyek
        rules = Path(side) / "aturan.txt"
        rules.write_text(system or SYSTEM_PROMPT, encoding="utf-8")
        cmd[cmd.index("--system-prompt-file") + 1] = str(rules)
        if len(subprocess.list2cmdline(cmd)) > 32000:
            raise RuntimeError("Permintaan ke Claude Code terlalu panjang untuk Windows (skema jawaban terlalu besar).")
        try:
            r = subprocess.run(
                cmd, input=json.dumps(message) + "\n", capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=cwd, env=_cli_env(akun), timeout=timeout, creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"Claude Code terlalu lama menjawab (>{timeout // 60} menit). Coba lagi.") from e
    data = {}
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            data = ev
    if r.returncode != 0 or data.get("is_error") or not data:
        detail = str(data.get("result") or r.stderr or r.stdout[-400:] or "").strip()[:400]
        low = detail.lower()
        if "login" in low or "auth" in low or "api key" in low:
            _auth_cache.clear()
            raise kunci.Ganti("salah", "Claude Code belum login. Buka ⚙️ Pengaturan API lalu klik Login pada akun Claude itu.")
        if "limit" in low or "usage" in low:
            raise kunci.Ganti("kuota", f"Kuota langganan Claude sedang habis / kena batas pemakaian. Tunggu reset lalu "
                                       f"coba lagi. ({detail})")
        raise RuntimeError(f"Claude Code gagal: {detail or 'tidak ada keterangan'}")
    script = data.get("structured_output")
    if not script:
        try:
            script = json.loads(data.get("result") or "")
        except json.JSONDecodeError as e:
            raise RuntimeError("Jawaban Claude bukan JSON yang valid. Coba generate ulang.") from e
    return script


_auth_cache: dict = {}   # folder login ("" = bawaan PC) -> {"t", "value"}


def _mask_email(email: str) -> str:
    name, _, domain = str(email or "").partition("@")
    return f"{name[:2]}…@{domain}" if name and domain else ""


def claude_status(akun: dict | None = None, fresh: bool = False) -> dict:
    """Status login Claude Code untuk satu akun login (di-cache 5 menit supaya halaman tetap cepat).
    -> {found, logged_in, plan, akun}; `akun` = alamat email yang disamarkan (untuk membedakan beberapa login)."""
    prof = kunci.profil(akun) if akun else None
    key = str(prof or "")
    c = _auth_cache.get(key)
    if c and not fresh and time.time() - c["t"] < 300:
        return c["value"]
    exe = find_claude_cli()
    value = {"found": bool(exe), "logged_in": False, "plan": "", "akun": ""}
    if exe:
        try:
            r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=_cli_env(akun), timeout=30, creationflags=NO_WINDOW)
            info = json.loads(r.stdout or "{}")
            value["logged_in"] = bool(info.get("loggedIn"))
            value["plan"] = info.get("planTier") or info.get("subscriptionType") or info.get("authMethod") or ""
            value["akun"] = _mask_email(info.get("email") or "")
        except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
            pass
    _auth_cache[key] = {"t": time.time(), "value": value}
    return value


def claude_max_status() -> dict:
    """(Nama lama.) Status login Claude Code bawaan PC ini."""
    return claude_status(None)


def cli_version() -> str:
    """Versi Claude Code yang terpasang ('' kalau tidak ada)."""
    exe = find_claude_cli()
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=20, creationflags=NO_WINDOW)
        return (r.stdout or "").strip().splitlines()[0][:60] if r.stdout.strip() else ""
    except (subprocess.SubprocessError, OSError):
        return ""


NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


def open_login(akun: dict) -> None:
    """Buka jendela terminal yang menjalankan login Claude Code untuk akun ini. Login dilakukan pengguna sendiri di
    browser (halaman resmi Claude); aplikasi ini tidak pernah melihat kata sandi atau token-nya."""
    exe = find_claude_cli()
    if not exe:
        raise RuntimeError("Claude Code belum terpasang di PC ini. Klik 'Pasang Claude Code' dulu.")
    _auth_cache.clear()
    subprocess.Popen(["cmd", "/k", exe, "auth", "login"], env=_cli_env(akun), creationflags=NEW_CONSOLE)


def open_install() -> None:
    """Buka jendela PowerShell yang menjalankan pemasang resmi Claude Code (https://claude.ai/install.ps1)."""
    subprocess.Popen(["powershell", "-NoExit", "-ExecutionPolicy", "Bypass", "-Command",
                      "Write-Host 'Memasang Claude Code dari claude.ai (pemasang resmi Anthropic)...'; "
                      "irm https://claude.ai/install.ps1 | iex; "
                      "Write-Host ''; Write-Host 'Selesai. Tutup jendela ini, lalu klik Muat ulang di Pengaturan API.'"],
                     creationflags=NEW_CONSOLE)


def forget_login(akun: dict) -> None:
    """Hapus folder login tambahan sebuah akun (login bawaan PC tidak disentuh)."""
    import shutil

    prof = kunci.profil(akun)
    if prof and prof.exists() and kunci.PROFILES in prof.parents:
        shutil.rmtree(prof, ignore_errors=True)
    _auth_cache.clear()


# ----------------------------------------------------------------------------- Claude API
def check_api(key: str) -> str:
    """Uji satu API key Anthropic tanpa biaya (membaca daftar model). RuntimeError kalau tidak bisa dipakai."""
    model = kunci.opsi()["claude_model"]
    try:
        client = anthropic.Anthropic(api_key=key, timeout=30.0, max_retries=1)
        ids = {m.id for m in client.models.list(limit=100).data}
    except anthropic.AuthenticationError as e:
        raise RuntimeError("API key Anthropic ditolak (salah atau dicabut).") from e
    except anthropic.PermissionDeniedError as e:
        raise RuntimeError(f"API key Anthropic tidak punya akses: {e.message}") from e
    except anthropic.RateLimitError as e:
        raise RuntimeError("Kunci diterima, tetapi sedang kena rate limit. Coba lagi sebentar lagi.") from e
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Error dari server Claude ({e.status_code}). Coba lagi nanti.") from e
    except anthropic.APIConnectionError as e:
        raise RuntimeError("Tidak bisa terhubung ke Claude. Cek koneksi internet.") from e
    note = "" if model in ids else f" Catatan: model '{model}' tidak ada di daftar akun ini."
    return "Kunci berlaku (saldo tidak bisa dibaca lewat API; cek di platform.claude.com → Billing)." + note


def _call_api(content: list[dict], schema: dict, system: str | None = None, key: str = "") -> dict:
    messages = [{"role": "user", "content": content}]
    pilihan = kunci.opsi()
    model = pilihan["claude_model"]
    try:
        # Jawaban sutradara 3D bisa sangat panjang: dialirkan (stream) supaya tidak terpotong batas waktu HTTP.
        with anthropic.Anthropic(api_key=key).beta.messages.stream(
            model=model,
            max_tokens=64000,
            # Kalau model menolak karena kebijakan keamanan, server otomatis mencoba model cadangan.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={
                "effort": pilihan["claude_effort"],
                "format": {"type": "json_schema", "schema": schema},
            },
            system=system or SYSTEM_PROMPT,
            messages=messages,
        ) as stream:
            response = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise kunci.Ganti("salah", "API key Anthropic ditolak (salah atau dicabut). Periksa di ⚙️ Pengaturan API.") from e
    except anthropic.PermissionDeniedError as e:
        raise kunci.Ganti("salah", f"API key Claude tidak punya akses: {e.message}") from e
    except anthropic.NotFoundError as e:
        raise RuntimeError(f"Model '{model}' tidak ditemukan. Ganti modelnya di ⚙️ Pengaturan API.") from e
    except anthropic.RateLimitError as e:
        raise kunci.Ganti("kuota", "Kena rate limit / batas pemakaian API Claude. Tunggu sebentar lalu coba lagi.") from e
    except anthropic.BadRequestError as e:
        if "credit balance" in str(e.message).lower() or "billing" in str(e.message).lower():
            raise kunci.Ganti("kuota", f"Saldo API Claude habis: {e.message}") from e
        raise RuntimeError(f"Permintaan ke Claude ditolak: {e.message}") from e
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Error dari server Claude ({e.status_code}). Coba lagi nanti.") from e
    except anthropic.APIConnectionError as e:
        raise RuntimeError("Tidak bisa terhubung ke Claude. Cek koneksi internet.") from e

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude menolak materi ini. Coba ubah isinya.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Naskah terpotong (terlalu panjang). Kurangi durasi target lalu coba lagi.")

    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text)


# ----------------------------------------------------------------------------- validasi
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _upgrade_old_visual(sc: dict) -> dict:
    """Proyek versi lama (visual: title/card/terminal/...) → format scene baru."""
    v = sc.get("visual") or {}
    kind = v.get("type")
    out = {"layout": "statement", "text": "", "subtext": "", "items": []}
    if kind == "list":
        out.update(layout="list", text=v.get("heading", ""),
                   items=[{"icon": it.get("icon", "•"), "label": it.get("label", "")} for it in v.get("items", [])])
    elif kind == "big_text":
        text = v.get("text", "")
        out.update(layout="stat" if re.match(r"^\D{0,2}\d", text) else "statement", text=text, subtext=v.get("sub", ""))
    elif kind == "outro":
        out.update(layout="cta", text=v.get("title", ""), subtext=v.get("cta", ""))
    elif kind == "warning":
        out.update(text=v.get("right", ""), subtext=v.get("wrong", ""))
    else:  # title, card, terminal
        out.update(text=v.get("title") or v.get("window_title", ""), subtext=v.get("subtitle", ""))
    return out


def clean_scene(sc: dict, asset_ids: list[str] | None, cast_names: set[str] | None = None) -> dict | None:
    narration = " ".join(str(sc.get("narration", "")).split())
    if not narration:
        return None
    if "layout" not in sc and "visual" in sc:
        sc = {**sc, **_upgrade_old_visual(sc)}
    low = narration.lower()
    highlight = [h.strip() for h in sc.get("highlight", []) if isinstance(h, str) and h.strip() and h.strip().lower() in low]
    layout = sc.get("layout") if sc.get("layout") in LAYOUTS else "statement"
    asset = str(sc.get("asset") or "")
    if asset_ids is not None and asset not in asset_ids:
        asset = ""
    image_prompt = " ".join(str(sc.get("image_prompt") or "").split())
    if layout == "asset" and not asset:
        layout = "illustration" if image_prompt else "statement"
    if layout == "illustration" and not image_prompt:
        layout = "statement"
    items = []
    for it in sc.get("items") or []:
        if isinstance(it, dict) and str(it.get("label", "")).strip():
            items.append({"icon": str(it.get("icon") or "•").strip()[:8], "label": str(it["label"]).strip()})
    if layout == "list" and not items:
        layout = "statement"
    actors = []
    for a in sc.get("actors") or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "").strip().lower()
        known = (cast_names is None or name in cast_names) or (
            re.fullmatch(r"a\d+", name) and (asset_ids is None or name in asset_ids))
        if not name or not known:
            continue
        is_asset = bool(re.fullmatch(r"a\d+", name)) and (cast_names is None or name not in cast_names)
        action = a.get("action") if a.get("action") in ACTIONS else "pop_in"
        if is_asset:  # produk/logo tidak boleh diputar atau dicerminkan
            action = {"wobble": "pop_in", "shake": "pop_in", "spin": "float", "walk_across": "walk_in",
                      "fly_across": "float"}.get(action, action)
        actors.append({
            "name": name,
            "action": action,
            "position": a.get("position") if a.get("position") in POSITIONS else "center",
            "size": a.get("size") if a.get("size") in SIZES else "medium",
            "facing": "left" if a.get("facing") == "left" and not is_asset else "right",
            "cue": " ".join(str(a.get("cue") or "").split()),
        })
    if layout == "animation" and not actors:
        layout = "illustration" if image_prompt else "statement"
    out = {
        "narration": narration,
        "highlight": highlight,
        "layout": layout,
        "image_prompt": image_prompt,
        "motion": sc.get("motion") if sc.get("motion") in MOTIONS else "zoom_in",
        "asset": asset,
        "asset_style": sc.get("asset_style") if sc.get("asset_style") in ASSET_STYLES else "hero",
        "text": str(sc.get("text") or "").strip(),
        "subtext": str(sc.get("subtext") or "").strip(),
        "items": items[:5],
        "actors": actors[:3] if layout == "animation" else [],
    }
    if layout == "statement" and not out["text"]:
        out["text"] = " ".join(narration.split()[:5])
    variant = sc.get("image_variant")
    if isinstance(variant, int) and variant > 0:
        out["image_variant"] = variant  # versi gambar (naik saat "Gambar ulang" diklik)
    return out


def clean_script(script: dict, asset_ids: list[str] | None = None) -> dict:
    """Rapikan output Claude / editor: layout valid, highlight ada di narasi, aset benar-benar ada, dll."""
    cast, seen = [], set()
    for m in script.get("cast") or []:
        if not isinstance(m, dict):
            continue
        name = re.sub(r"[^a-z0-9_]", "_", str(m.get("name") or "").strip().lower())[:24].strip("_")
        desc = " ".join(str(m.get("description") or "").split())
        if not name or not desc or name in seen:
            continue
        seen.add(name)
        entry = {"name": name, "description": desc}
        if isinstance(m.get("sprite_variant"), int) and m["sprite_variant"] > 0:
            entry["sprite_variant"] = m["sprite_variant"]
        cast.append(entry)
    cast = cast[:8]
    names = {m["name"] for m in cast}
    scenes = [s for s in (clean_scene(sc, asset_ids, names) for sc in script.get("scenes", []) if isinstance(sc, dict)) if s]
    if not scenes:
        raise RuntimeError("Naskah kosong. Coba generate ulang.")
    palette = script.get("palette") if isinstance(script.get("palette"), dict) else {}
    return {
        "title": str(script.get("title") or "").strip(),
        "art_style": str(script.get("art_style") or "").strip(),
        "palette": {k: (palette.get(k) if HEX.match(str(palette.get(k, ""))) else v) for k, v in DEFAULT_PALETTE.items()},
        "cast": cast,
        "voice_instructions": str(script.get("voice_instructions") or "").strip(),
        "social_caption": str(script.get("social_caption") or ""),
        "scenes": scenes,
    }


# ----------------------------------------------------------------------------- publik
def ask(text: str, schema: dict, system: str, images: list | None = None, timeout: int = 900) -> dict:
    """Pertanyaan singkat ke Claude dengan jawaban JSON (dipakai agent lain, mis. memilih peristiwa).

    images = daftar path PNG/JPG yang ikut diperlihatkan ke Claude (mis. hasil render untuk dikoreksi).
    timeout = batas waktu menunggu jawaban Claude Code (detik); jawaban yang sangat panjang butuh lebih lama.
    """
    import base64
    content = [{"type": "text", "text": text}]
    for img in images or []:
        img = Path(img)
        media = "image/png" if img.suffix.lower() == ".png" else "image/jpeg"
        content.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                    "data": base64.b64encode(img.read_bytes()).decode()}})
    return _claude(content, schema, system, timeout)


def write_script(settings: dict, pdir: Path) -> dict:
    content = [{"type": "text", "text": "Plan and write this video.\n\n" + _brief(settings)}]
    return _call(content + _asset_blocks(pdir), pdir)


def revise_script(settings: dict, script: dict, feedback: str, pdir: Path) -> dict:
    slim = json.loads(json.dumps(script))
    for sc in slim.get("scenes", []):
        sc.pop("image_variant", None)
    for m in slim.get("cast", []):
        m.pop("sprite_variant", None)
    content = [{"type": "text", "text": (
        "Here is the brief, the assets and the current plan. Revise the plan according to the feedback and return "
        "the complete updated JSON. Keep everything the feedback doesn't ask to change (including image prompts, "
        "so their illustrations don't have to be regenerated).\n\n"
        f"BRIEF\n{_brief(settings)}\n\n"
        f"CURRENT PLAN (JSON)\n{json.dumps(slim, ensure_ascii=False)}\n\n"
        f"FEEDBACK\n{feedback.strip()}"
    )}]
    revised = _call(content + _asset_blocks(pdir), pdir)
    # Pertahankan versi gambar untuk scene yang prompt-nya tidak berubah.
    old = {sc.get("image_prompt"): sc.get("image_variant") for sc in script.get("scenes", []) if sc.get("image_variant")}
    for sc in revised["scenes"]:
        if sc["image_prompt"] in old:
            sc["image_variant"] = old[sc["image_prompt"]]
    old_cast = {m["description"]: m.get("sprite_variant") for m in script.get("cast", []) if m.get("sprite_variant")}
    for m in revised["cast"]:
        if m["description"] in old_cast:
            m["sprite_variant"] = old_cast[m["description"]]
    return revised
