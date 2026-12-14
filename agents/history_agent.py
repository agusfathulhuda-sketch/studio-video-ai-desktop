"""Agent Sejarah: mencari peristiwa yang terjadi pada tanggal ini.

Sumber fakta = Wikipedia ("On this day" + isi artikelnya), bukan ingatan AI, supaya tanggal dan detail tidak
ngawur. Claude hanya memilih peristiwa yang paling menarik lalu menulis naskah dari artikel tersebut.
Feed "On this day" belum tersedia dalam bahasa Indonesia, jadi sumbernya Wikipedia bahasa Inggris.
"""
import datetime as dt
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from agents import script_agent

FEED = "https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/all/{mm:02d}/{dd:02d}"
WIKI_API = "https://en.wikipedia.org/w/api.php"
UA = "StudioVideoAI/1.0 (personal video tool; python-urllib)"

BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
         "November", "Desember"]
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


def _get(url: str, params: dict | None = None, timeout: int = 30) -> dict:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers={"User-Agent": UA, "Accept": "application/json"})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise RuntimeError(f"Wikipedia menolak permintaan ({e.code}).") from e
            last = e
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("Tidak bisa terhubung ke Wikipedia. Cek koneksi internet.") from last


def year_label(year: int) -> str:
    return f"{-year} SM" if year <= 0 else str(year)


def years_ago(year: int, today: dt.date) -> int:
    return today.year - year - (1 if year <= 0 else 0)  # tidak ada tahun 0


def event_key(year: int, text: str) -> str:
    return f"{year}-{hashlib.sha1(text.strip().lower().encode('utf-8')).hexdigest()[:10]}"


def _page(p: dict) -> dict:
    titles = p.get("titles") or {}
    return {
        "title": titles.get("normalized") or p.get("normalizedtitle") or str(p.get("title", "")).replace("_", " "),
        "description": p.get("description") or "",
        "extract": p.get("extract") or "",
        "url": ((p.get("content_urls") or {}).get("desktop") or {}).get("page", ""),
    }


_feed_cache: dict = {}


def events_on(month: int, day: int) -> list[dict]:
    """Peristiwa pada tanggal ini (pilihan editor Wikipedia + daftar lengkap), tanpa duplikat."""
    ck = (month, day, dt.date.today().isoformat())
    if ck in _feed_cache:
        return _feed_cache[ck]
    data = _get(FEED.format(mm=month, dd=day))
    out, seen = [], set()
    for kind in ("selected", "events"):
        for e in data.get(kind) or []:
            text = str(e.get("text") or "").strip()
            try:
                year = int(e.get("year"))
            except (TypeError, ValueError):
                continue
            key = event_key(year, text)
            if not text or key in seen:
                continue
            seen.add(key)
            out.append({"key": key, "year": year, "text": text, "selected": kind == "selected",
                        "pages": [_page(p) for p in (e.get("pages") or [])[:6]]})
    _feed_cache.clear()
    _feed_cache[ck] = out
    return out


_CUT_SECTIONS = re.compile(r"\n==+\s*(See also|References|Notes|Footnotes|Citations|Sources|Bibliography|"
                           r"Further reading|External links)\s*==+.*", re.S | re.I)


def article(title: str, max_chars: int = 14000) -> dict:
    """Teks polos artikel Wikipedia (tanpa daftar pustaka), dipotong supaya tidak terlalu panjang."""
    data = _get(WIKI_API, {"action": "query", "prop": "extracts|info", "explaintext": 1, "redirects": 1,
                           "inprop": "url", "format": "json", "formatversion": 2, "titles": title})
    pages = (data.get("query") or {}).get("pages") or []
    if not pages or pages[0].get("missing"):
        return {"title": title, "url": "", "text": ""}
    p = pages[0]
    text = _CUT_SECTIONS.sub("", p.get("extract") or "").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n[...]"
    return {"title": p.get("title", title), "url": p.get("fullurl", ""), "text": text}


# ----------------------------------------------------------------------------- memilih peristiwa
PICK_SYSTEM = """You are the editor of an Indonesian YouTube Shorts channel. Its concept: "Peristiwa masa lampau yang terjadi pada tanggal ini" (what happened on this day in history, anywhere in the world).

Every day you choose ONE event from the candidate list. All candidates happened on today's calendar date, according to Wikipedia. Pick the one that makes the most engaging 30-90 second vertical video for a general Indonesian audience.

Prefer events that:
- tell a clear story with a surprising, curious, inspiring or human angle (firsts, inventions, discoveries, explorations, records, science, space, culture, sport, famous people, odd history);
- are well documented: the event has a dedicated Wikipedia page among its pages;
- can be understood without much background knowledge; global significance or a link to Indonesia / Asia is a plus;
- keep the channel varied (not always wars or politics).
{tragedy}
{notes}
Answer with:
- index: the candidate number;
- page_title: the Wikipedia page that best covers this event, copied exactly from that candidate's pages;
- headline: a catchy Indonesian title for the video, max 70 characters, WITHOUT the date or year, no emoji, no misleading clickbait;
- summary: one Indonesian sentence (max 200 characters) saying what happened;
- angle: the story angle / opening hook in Indonesian (1-2 sentences);
- reason: why this one (short, Indonesian)."""

TRAGEDY_RULE = ("- AVOID events whose core is mass death, terrorism, disasters, massacres, executions, assassinations "
                "or graphic violence: the channel keeps a positive tone and YouTube limits ads on such topics. Only pick "
                "one if every other candidate is unusable.")

PICK_SCHEMA = {
    "type": "object",
    "properties": {
        "index": {"type": "integer"},
        "page_title": {"type": "string"},
        "headline": {"type": "string"},
        "summary": {"type": "string"},
        "angle": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["index", "page_title", "headline", "summary", "angle", "reason"],
    "additionalProperties": False,
}


def pick(date: dt.date, avoid_keys: set[str] | None = None, avoid_tragedy: bool = True, notes: str = "",
         only_key: str | None = None) -> dict:
    """Pilih satu peristiwa untuk tanggal ini. only_key = peristiwa sudah dipilih pengguna (Claude hanya
    membuat judul & sudut cerita)."""
    events = events_on(date.month, date.day)
    if only_key:
        cands = [e for e in events if e["key"] == only_key]
        if not cands:
            raise RuntimeError("Peristiwa yang dipilih tidak ditemukan lagi di Wikipedia. Pilih yang lain.")
    else:
        cands = [e for e in events if e["key"] not in (avoid_keys or set()) and e["pages"]]
    if not cands:
        raise RuntimeError(f"Tidak ada peristiwa baru untuk {date.day} {BULAN[date.month - 1]} di Wikipedia.")
    cands = cands[:80]
    lines = []
    for i, e in enumerate(cands):
        pages = "; ".join(p["title"] for p in e["pages"])
        lines.append(f"[{i}] {year_label(e['year'])}: {e['text']}  | pages: {pages}")
    system = PICK_SYSTEM.format(tragedy=TRAGEDY_RULE if avoid_tragedy else "",
                                notes=f"Extra wishes from the channel owner: {notes.strip()}" if notes.strip() else "")
    text = (f"Today is {date.day} {BULAN[date.month - 1]} {date.year}.\n"
            + ("The owner already chose this event; write the headline, summary and angle for it.\n" if only_key else "")
            + "CANDIDATES\n" + "\n".join(lines))
    ans = script_agent.ask(text, PICK_SCHEMA, system)
    try:
        idx = int(ans.get("index", 0))
    except (TypeError, ValueError):
        idx = 0
    ev = cands[idx] if 0 <= idx < len(cands) else cands[0]
    want = str(ans.get("page_title", "")).strip().lower()
    page = next((p for p in ev["pages"] if p["title"].lower() == want), None) or ev["pages"][0]
    return {
        "key": ev["key"], "year": ev["year"], "text": ev["text"], "page": {"title": page["title"], "url": page["url"]},
        "headline": str(ans.get("headline", "")).strip()[:90] or page["title"],
        "summary": str(ans.get("summary", "")).strip()[:300],
        "angle": str(ans.get("angle", "")).strip()[:400],
        "reason": str(ans.get("reason", "")).strip()[:400],
        "pages": [p["title"] for p in ev["pages"]],
    }


def source_material(event: dict, date: dt.date) -> tuple[str, str]:
    """→ (materi untuk agent naskah, URL sumber). Berisi artikel Wikipedia utama peristiwa itu."""
    art = article(event["page"]["title"])
    if len(art["text"]) < 600:  # artikel utama terlalu pendek → tambahkan ringkasan halaman terkait
        events = {e["key"]: e for e in events_on(date.month, date.day)}
        extra = [p["extract"] for p in events.get(event["key"], {}).get("pages", []) if p.get("extract")]
        art["text"] = (art["text"] + "\n\n" + "\n\n".join(extra)).strip()
    url = art["url"] or event["page"].get("url", "")
    ago = years_ago(event["year"], date)
    text = (
        'CHANNEL: "Peristiwa masa lampau yang terjadi pada tanggal ini"\n'
        f"Video date (today): {HARI[date.weekday()]}, {date.day} {BULAN[date.month - 1]} {date.year}\n"
        f"Event date: {date.day} {BULAN[date.month - 1]} {year_label(event['year'])} ({ago} years ago)\n"
        f"Event (Wikipedia 'On this day'): {event['text']}\n"
        f"Story angle chosen by the editor: {event.get('angle', '')}\n\n"
        f'Source article (Wikipedia: "{art["title"]}", {url}). Use only facts from this source; '
        "if a detail is not in it, leave it out:\n"
        f"{art['text'] or '(article text unavailable; stay with the event description above)'}"
    )
    return text, url
