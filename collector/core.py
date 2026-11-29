"""Config, matching, merging and the run itself. No network code here: sources are injected."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone

import yaml

from .http import FetchError, Http
from . import sources

SOURCE_NAMES = ("arxiv", "biorxiv", "huggingface")
_ARXIV_CAT = re.compile(r"^[a-z][a-z\-]*(\.[A-Za-z][A-Za-z\-]*)?$")


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- time helpers

def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- config

def _str_list(value, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{where}: boş olmayan metinlerden oluşan bir liste olmalı")
    return [v.strip() for v in value]


def load_config(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{path} okunamadı: {e}") from e
    return validate_config(raw)


def validate_config(raw) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml bir sözlük olmalı")
    cfg = {}
    for key, default, minimum in (("history_days", 30, 1), ("lookback_days", 10, 1),
                                  ("stale_after_hours", 26, 1)):
        val = raw.get(key, default)
        if not isinstance(val, int) or val < minimum:
            raise ConfigError(f"{key}: en az {minimum} olan bir tam sayı olmalı")
        cfg[key] = val
    fields = raw.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ConfigError("fields: en az bir alan tanımlanmalı")
    seen, out = set(), []
    for i, f in enumerate(fields, 1):
        where = f"fields[{i}]"
        if not isinstance(f, dict):
            raise ConfigError(f"{where}: sözlük olmalı")
        name = f.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"{where}: name gerekli")
        name = name.strip()
        if name in seen:
            raise ConfigError(f"'{name}' alanı iki kez tanımlı")
        seen.add(name)
        unknown = set(f) - {"name", "include", "exclude", *SOURCE_NAMES}
        if unknown:
            raise ConfigError(f"'{name}': bilinmeyen anahtar(lar): {', '.join(sorted(unknown))}")
        field = {"name": name,
                 "include": _str_list(f.get("include"), f"'{name}'.include"),
                 "exclude": _str_list(f.get("exclude"), f"'{name}'.exclude"),
                 "sources": {}}
        for src in SOURCE_NAMES:
            if src not in f:
                continue
            spec = f[src] if f[src] is not None else {}
            allowed = {"categories", "min_upvotes"} if src == "huggingface" else {"categories"}
            if not isinstance(spec, dict) or set(spec) - allowed:
                raise ConfigError(f"'{name}'.{src}: yalnızca {', '.join(sorted(allowed))} anahtarı olabilir")
            cats = _str_list(spec.get("categories"), f"'{name}'.{src}.categories")
            extra = {}
            if src == "huggingface":
                mu = spec.get("min_upvotes", 0)
                if not isinstance(mu, int) or isinstance(mu, bool) or mu < 0:
                    raise ConfigError(f"'{name}'.huggingface.min_upvotes: 0 ya da daha büyük bir tam sayı olmalı")
                extra["min_upvotes"] = mu
            if src == "arxiv":
                if not cats:
                    raise ConfigError(f"'{name}'.arxiv: en az bir kategori gerekli")
                bad = [c for c in cats if not _ARXIV_CAT.match(c)]
                if bad:
                    raise ConfigError(f"'{name}'.arxiv: geçersiz kategori {bad} "
                                      "(joker * belgelenmediği için kabul edilmiyor; alt kategorileri tek tek yazın)")
            if src == "biorxiv":
                cats = [c.lower().replace("_", " ") for c in cats]
            field["sources"][src] = {"categories": cats, **extra}
        if not field["sources"]:
            raise ConfigError(f"'{name}': en az bir kaynak (arxiv, biorxiv, huggingface) gerekli")
        out.append(field)
    cfg["fields"] = out
    return cfg


def unit_key(field: dict, source: str) -> str:
    """A fetch unit is one field's one source. Changing its definition gives a new key, so the
    new definition gets a full history fetch instead of only the days since the last run."""
    blob = json.dumps({"s": source, "c": field["sources"][source]["categories"],
                       "i": field["include"], "e": field["exclude"]}, sort_keys=True)
    extra = {k: v for k, v in field["sources"][source].items() if k != "categories" and v}
    if extra:  # only added when set, so existing keys (and their history) stay unchanged
        blob += json.dumps(extra, sort_keys=True)
    return f"{source}:{hashlib.sha1(blob.encode()).hexdigest()[:12]}"


# ---------------------------------------------------------------- matching

def _pattern(keyword: str) -> re.Pattern:
    # Case-insensitive, must start at a word boundary, may continue ("transformer" ⊂ "transformers").
    words = [re.escape(w) for w in keyword.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words), re.IGNORECASE)


def keywords_match(paper: dict, include: list[str], exclude: list[str]) -> bool:
    text = f"{paper.get('title', '')} {paper.get('abstract', '')}"
    if any(_pattern(k).search(text) for k in exclude):
        return False
    return not include or any(_pattern(k).search(text) for k in include)


def source_matches(paper: dict, source: str, spec: dict) -> bool:
    cats = spec["categories"]
    if source == "arxiv":
        return paper["source"] == "arxiv" and bool(set(paper.get("categories", [])) & set(cats))
    if source == "huggingface":
        # Votes keep coming in for days; the lookback re-reads them, so a paper that crosses
        # the threshold later is picked up then.
        return (paper["source"] == "arxiv" and paper.get("hf_upvotes") is not None
                and paper["hf_upvotes"] >= spec.get("min_upvotes", 0)
                and (not cats or bool(set(paper.get("categories", [])) & set(cats))))
    if source == "biorxiv":
        return paper["source"] == "biorxiv" and (not cats or paper.get("biorxiv_category") in cats)
    return False


def field_matches(paper: dict, field: dict) -> bool:
    return (any(source_matches(paper, s, spec) for s, spec in field["sources"].items())
            and keywords_match(paper, field["include"], field["exclude"]))


def tag(paper: dict, fields: list[dict]) -> list[str]:
    return [f["name"] for f in fields if field_matches(paper, f)]


# ---------------------------------------------------------------- merging

META_KEYS = ("title", "abstract", "authors", "updated", "version", "categories", "primary_category",
             "biorxiv_category", "abs_url", "pdf_url", "doi")


def merge(store: dict[str, dict], rec: dict, now: datetime, cutoff: str, added_at: str | None = None) -> str:
    """Fold one record into the store. Returns 'added', 'updated' or 'skipped'."""
    old = store.get(rec["id"])
    if old is None:
        if rec.get("date") is None or rec["date"] < cutoff:
            return "skipped"  # a revision of a paper we never had, or older than the window
        new = {k: v for k, v in rec.items() if v is not None}
        new["added_at"] = added_at or iso(now)
        store[rec["id"]] = new
        return "added"
    if rec.get("version", 0) >= old.get("version", 0):
        for k in META_KEYS:
            if rec.get(k) is not None:
                old[k] = rec[k]
    for k in ("hf_upvotes", "hf_date"):
        if rec.get(k) is not None:
            old[k] = rec[k]
    return "updated"


# ---------------------------------------------------------------- the run

def empty_data() -> dict:
    return {"papers": [], "units": {}, "sources": {}}


def load_data(path: str) -> dict:
    if not os.path.exists(path):
        return empty_data()
    with open(path, encoding="utf-8") as f:
        data = json.load(f)  # a corrupt file raises: never overwrite what we cannot read
    if not isinstance(data, dict) or not isinstance(data.get("papers"), list):
        raise ValueError(f"{path} beklenen biçimde değil")
    data.setdefault("units", {})
    data.setdefault("sources", {})
    return data


def fetch_unit(http: Http, field: dict, source: str, start: datetime, end: datetime) -> list[dict]:
    cats = field["sources"][source]["categories"]
    if source == "arxiv":
        return sources.fetch_arxiv(http, cats, start, end)
    if source == "biorxiv":
        if not cats:
            return sources.fetch_biorxiv(http, start.date(), end.date())
        out = []
        for c in cats:
            out.extend(sources.fetch_biorxiv(http, start.date(), end.date(), c))
        return out
    if source == "huggingface":
        return sources.fetch_huggingface(http, start.date(), end.date())
    raise ValueError(source)


def run(cfg: dict, data: dict, http: Http, now: datetime, fetch=fetch_unit, log=print) -> tuple[dict, bool]:
    """One collection pass. Returns (new data, ok). Never drops a paper because a source failed."""
    history_start = now - timedelta(days=cfg["history_days"])
    cutoff = history_start.strftime("%Y-%m-%d")
    store = {p["id"]: dict(p) for p in data["papers"]}
    old_units = data.get("units", {})
    units, ok = {}, True
    matched_ids: dict[str, set] = {}  # per source, ids matched this run (fields overlap, so no plain sum)

    for field in cfg["fields"]:
        for source in field["sources"]:
            key = unit_key(field, source)
            prev = old_units.get(key, {})
            last = prev.get("last_success")
            start = history_start
            if last:
                start = max(history_start, parse_iso(last) - timedelta(days=cfg["lookback_days"]))
            unit = {"field": field["name"], "source": source, "last_success": last,
                    "fetched": prev.get("fetched"), "last_attempt": iso(now), "error": None}
            label = f"{field['name']} / {source}"
            try:
                records = fetch(http, field, source, start, now)
                if not records:
                    raise FetchError(f"{start:%Y-%m-%d}..{now:%Y-%m-%d} aralığında hiç kayıt dönmedi; "
                                     "bu kadar uzun bir aralık için kaynak boş dönmez, bozulma sayıldı")
            except Exception as e:  # noqa: BLE001 — any surprise fails this unit loudly, the others still save
                ok = False
                unit["error"] = str(e) if isinstance(e, FetchError) else f"{type(e).__name__}: {e}"
                log(f"HATA  {label}: {e}")
                units[key] = unit
                continue
            counts = {"added": 0, "updated": 0, "skipped": 0}
            matched = 0
            unit_ids = matched_ids.setdefault(source, set())
            # A new or changed field back-fills a month. Only papers inside the normal daily window
            # count as "new" on the page; older back-filled ones get their own date as added_at.
            backfill_before = None
            if last is None and data["papers"]:
                backfill_before = (now - timedelta(days=cfg["lookback_days"])).strftime("%Y-%m-%d")
            # First versions before revisions, so a revision seen in the same pass can update it.
            for rec in sorted(records, key=lambda r: r.get("version", 1)):
                if not field_matches(rec, field) and not (rec.get("date") is None and rec["id"] in store):
                    continue
                matched += 1
                unit_ids.add(rec["id"])
                added_at = None
                if backfill_before and rec.get("date") and rec["date"] < backfill_before:
                    added_at = rec["date"] + "T00:00:00Z"
                counts[merge(store, rec, now, cutoff, added_at)] += 1
            unit.update(last_success=iso(now), fetched=matched)
            units[key] = unit
            log(f"OK    {label}: {len(records)} kayıt tarandı ({start:%Y-%m-%d} sonrası), "
                f"{matched} eşleşti, {counts['added']} yeni, {counts['updated']} güncellendi")

    # Re-tag everything against the current config: removed fields disappear, new ones apply.
    papers = []
    for p in store.values():
        if p.get("date", "") < cutoff:
            continue
        p["fields"] = tag(p, cfg["fields"])
        if p["fields"]:
            papers.append(p)
    papers.sort(key=lambda p: (p["date"], p["id"]), reverse=True)

    src_summary = {}
    for source in SOURCE_NAMES:
        us = [u for u in units.values() if u["source"] == source]
        if not us:
            continue
        lasts = [u["last_success"] for u in us]
        src_summary[source] = {
            # The stalest unit decides: a source is only as fresh as its oldest successful fetch.
            "last_success": None if None in lasts else min(lasts),
            "last_attempt": iso(now),
            "ok": all(u["error"] is None for u in us),
            # Distinct papers matched in this run; if every unit of the source failed, the last known figure.
            "fetched": (len(matched_ids[source]) if source in matched_ids
                        else (data.get("sources", {}).get(source) or {}).get("fetched")),
            "on_board": sum(1 for p in papers if p["source"] == ("arxiv" if source == "huggingface" else source)
                            and (source != "huggingface" or p.get("hf_upvotes") is not None)),
            "errors": [f"{u['field']}: {u['error']}" for u in us if u["error"]],
        }

    new_data = {
        "generated_at": iso(now),
        "config": {"history_days": cfg["history_days"], "stale_after_hours": cfg["stale_after_hours"],
                   "fields": [f["name"] for f in cfg["fields"]]},
        "sources": src_summary,
        "units": dict(sorted(units.items())),
        "papers": papers,
    }
    return new_data, ok


def write_data(path: str, data: dict) -> None:
    """Atomic write: a crash mid-write never leaves a half file behind."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
