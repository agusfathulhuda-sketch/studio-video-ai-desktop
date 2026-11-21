"""Render: Remotion membuat video (tanpa suara), FFmpeg menggabungkan voiceover (+ musik opsional)."""
import re
import subprocess
from pathlib import Path

from config import ASSETS_DIR, FFMPEG, NODE, REMOTION_DIR
from projects_store import write_json

REMOTION_CLI = REMOTION_DIR / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_streaming(cmd: list[str], cwd: Path, on_line) -> None:
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=NO_WINDOW,
    )
    buf, tail = b"", []
    assert proc.stdout is not None
    try:
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            if ch in (b"\n", b"\r"):
                line = buf.decode("utf-8", "replace").strip()
                buf = b""
                if line:
                    tail = (tail + [line])[-25:]
                    on_line(line)
            else:
                buf += ch
    except BaseException:
        proc.kill()  # jangan tinggalkan proses render "yatim" kalau ada error di sisi Python
        proc.wait()
        raise
    if proc.wait() != 0:
        raise RuntimeError("Render gagal:\n" + "\n".join(tail[-12:]))


def render_video(pdir: Path, props: dict, progress=lambda pct, msg: None) -> Path:
    if not REMOTION_CLI.exists():
        raise RuntimeError("Remotion belum terpasang. Jalankan: cd remotion && npm install")
    props_path = pdir / "props.json"
    write_json(props_path, props)
    silent = pdir / "video_silent.mp4"
    total_frames = max(1, round(props["duration"] * props["fps"]))
    rx = re.compile(r"(\d+)\s*/\s*(\d+)")

    def on_line(line: str) -> None:
        low = line.lower()
        if "bundl" in low:
            progress(22, "Menyiapkan Remotion (bundling)...")
        elif "download" in low and "chrome" in low:
            progress(22, "Download Chrome Headless (sekali saja)...")
        m = rx.search(line)
        if m and ("render" in low or "frame" in low):
            done, total = int(m.group(1)), int(m.group(2))
            if total >= total_frames * 0.9:
                progress(25 + int(63 * done / total), f"Render frame {done}/{total}")

    progress(20, "Mulai render Remotion...")
    media = pdir / "media"  # aset user + ilustrasi AI; di Remotion dipanggil lewat staticFile()
    media.mkdir(exist_ok=True)
    _run_streaming(
        [NODE, str(REMOTION_CLI), "render", "src/index.ts", "Main", str(silent),
         f"--props={props_path}", f"--public-dir={media}", "--codec=h264", "--crf=18", "--log=info"],
        REMOTION_DIR, on_line,
    )
    return silent


def find_bgm(settings: dict) -> Path | None:
    name = settings.get("bgm") or ""
    if name:
        p = (ASSETS_DIR / Path(name).name)
        if p.exists():
            return p
    return None


def mux(pdir: Path, silent: Path, settings: dict, progress=lambda pct, msg: None) -> Path:
    progress(90, "Menggabungkan suara dengan FFmpeg...")
    out = pdir / "final.mp4"
    voice = pdir / "voice.wav"
    bgm = find_bgm(settings)
    vol = float(settings.get("bgm_volume") or 0.12)
    voice_chain = "loudnorm=I=-15:TP=-1.5:LRA=11,aresample=48000,apad"
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(silent), "-i", str(voice)]
    if bgm:
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]
        fc = (f"[1:a]{voice_chain}[v];[2:a]aresample=48000,volume={vol}[b];"
              f"[v][b]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        fc = f"[1:a]{voice_chain}[a]"
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg gagal: " + r.stderr[-800:])
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", "0.9", "-i", str(out), "-frames:v", "1",
                    "-vf", "scale=360:-1", str(pdir / "cover.jpg")], capture_output=True, creationflags=NO_WINDOW)
    progress(100, "Video selesai!")
    return out
