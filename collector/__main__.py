"""python -m collector [--config config.yaml] [--data data/papers.json] [--dry-run]

Exit codes: 0 every source succeeded; 1 at least one source failed (data from the others is still
saved, nothing is deleted); 2 the config or the data file could not be read (nothing is written).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone

from .core import ConfigError, load_config, load_data, run, write_data
from .http import Http


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="collector", description="Makale panosu için yeni makaleleri toplar.")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--data", default="data/papers.json")
    ap.add_argument("--dry-run", action="store_true", help="dosya yazmadan özet bas")
    args = ap.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    try:
        cfg = load_config(args.config)
        data = load_data(args.data)
    except (ConfigError, ValueError, OSError) as e:
        print(f"HATA: {e}", file=sys.stderr)
        return 2

    before = {p["id"] for p in data["papers"]}
    http = Http()
    new_data, ok = run(cfg, data, http, datetime.now(timezone.utc))

    after = new_data["papers"]
    added = [p for p in after if p["id"] not in before]
    per_field = Counter(f for p in after for f in p["fields"])
    print()
    print(f"Panoda {len(after)} makale ({len(added)} yeni, {len(before - {p['id'] for p in after})} düştü); "
          f"{http.requests} istek.")
    for f in cfg["fields"]:
        print(f"  {f['name']}: {per_field.get(f['name'], 0)}")
    for p in added[:5]:
        print(f"  + {p['date']} {p['title'][:90]}  {p['abs_url']}")

    if args.dry_run:
        print("--dry-run: dosya yazılmadı.")
    else:
        write_data(args.data, new_data)
        print(f"{args.data} yazıldı.")
    if not ok:
        print("En az bir kaynak başarısız oldu; o kaynağın eski verisi korundu.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
