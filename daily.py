"""Proses harian Channel ("Peristiwa masa lampau yang terjadi pada tanggal ini").

Dijalankan otomatis oleh Windows Task Scheduler (aktifkan dari halaman Channel Harian), atau manual:
    .venv\\Scripts\\python daily.py                    buat video hari ini (+ upload kalau mode otomatis)
    .venv\\Scripts\\python daily.py --date 2026-11-22  buat video untuk tanggal lain
    .venv\\Scripts\\python daily.py --force            buat ulang dengan peristiwa lain
Log proses terjadwal: channel/daily.log
"""
import argparse
import datetime as dt
import os
import sys
import time
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
sys.path.insert(0, str(BASE))


def main() -> int:
    ap = argparse.ArgumentParser(description="Video harian: peristiwa masa lampau pada tanggal ini")
    ap.add_argument("--date", help="tanggal YYYY-MM-DD (default: hari ini)")
    ap.add_argument("--force", action="store_true", help="buat ulang dengan peristiwa lain")
    ap.add_argument("--scheduled", action="store_true", help="dipanggil Task Scheduler (hormati status aktif)")
    args = ap.parse_args()

    if args.scheduled or sys.stdout is None:  # pythonw: tidak ada konsol → tulis ke file log
        log_path = BASE / "channel" / "daily.log"
        log_path.parent.mkdir(exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > 2_000_000:
            log_path.replace(log_path.with_suffix(".log.1"))
        sys.stdout = sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)
    elif hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    def log(msg: str) -> None:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}", flush=True)

    import channel  # setelah stdout dialihkan (config memuat .env)

    settings = channel.load_settings()
    if args.scheduled and not settings["enabled"]:
        log("Channel Harian nonaktif, tidak ada yang dikerjakan.")
        return 0
    try:
        date = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    except ValueError:
        log(f"Format tanggal salah: {args.date} (pakai YYYY-MM-DD)")
        return 2
    log(f"Mulai Channel Harian untuk {date.isoformat()} (mode: {settings['mode']})")
    try:
        e = channel.run_day(date, force=args.force, log=log)
    except Exception as ex:  # noqa: BLE001
        log(f"GAGAL: {ex}")
        traceback.print_exc()
        return 1
    log(f"Selesai: {channel.STATUS_LABEL.get(e.get('status', ''), e.get('status', ''))}"
        + (f" → {e['youtube']['url']}" if e.get("youtube") else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
