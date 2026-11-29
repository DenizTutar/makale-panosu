"""Sources. Each one returns a list of paper records in the same shape.

A record is a dict:
    id            "arxiv:2611.29097" or "biorxiv:10.1101/2025.11.07.687144" (version-free)
    source        "arxiv" | "biorxiv"
    title, abstract, authors (list of str)
    date          first-version date, "YYYY-MM-DD"; None when only a revision was seen
                  (bioRxiv lists revisions without the first version's date)
    version       int, latest version seen
    categories    list of arXiv categories (arXiv only)
    primary_category
    biorxiv_category (bioRxiv only)
    abs_url, pdf_url, doi
    hf_upvotes, hf_date (only from Hugging Face Daily Papers)

Any failure raises FetchError; a source never returns a partial list silently.
"""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from urllib.parse import quote, urlencode

from .http import FetchError, Http, Retryable

ARXIV_API = os.environ.get("ARXIV_API_URL", "https://export.arxiv.org/api/query")
BIORXIV_API = os.environ.get("BIORXIV_API_URL", "https://api.biorxiv.org")
HF_API = os.environ.get("HF_API_URL", "https://huggingface.co/api/daily_papers")

ARXIV_PAGE = 1000      # docs: slices of at most 2000
ARXIV_MAX_TOTAL = 30000  # docs: max_results limited to 30000
ARXIV_ID_CHUNK = 100
HF_PAGE = 100

NS = {
    "a": "http://www.w3.org/2005/Atom",
    "os": "http://a9.com/-/spec/opensearch/1.1/",
    "arxiv": "http://arxiv.org/schemas/atom",
}
_VERSION = re.compile(r"^(?P<base>.+?)(?:v(?P<v>\d+))?$")
_ARXIV_ID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})$")


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


class ArxivApiError(Exception):
    pass


# ---------------------------------------------------------------- arXiv

def parse_arxiv_feed(body: bytes) -> tuple[int, list[dict]]:
    """Parse one arXiv Atom response into (totalResults, records)."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ArxivApiError(f"arXiv yanıtı XML değil: {e}") from e
    if root.tag != f"{{{NS['a']}}}feed":
        raise ArxivApiError("arXiv yanıtı Atom feed değil")
    total_el = root.find("os:totalResults", NS)
    if total_el is None or not (total_el.text or "").strip().isdigit():
        raise ArxivApiError("arXiv yanıtında totalResults yok")
    total = int(total_el.text.strip())
    records = []
    for entry in root.findall("a:entry", NS):
        raw_id = _clean(entry.findtext("a:id", namespaces=NS))
        if "/api/errors" in raw_id:
            raise ArxivApiError("arXiv hata döndürdü: " + _clean(entry.findtext("a:summary", namespaces=NS)))
        tail = raw_id.split("/abs/", 1)[-1]
        m = _VERSION.match(tail)
        base, version = m.group("base"), int(m.group("v") or 1)
        published = _clean(entry.findtext("a:published", namespaces=NS))
        primary = entry.find("arxiv:primary_category", NS)
        cats = []
        for c in entry.findall("a:category", NS):
            term = c.get("term")
            if term and term not in cats:
                cats.append(term)
        records.append({
            "id": f"arxiv:{base}",
            "source": "arxiv",
            "title": _clean(entry.findtext("a:title", namespaces=NS)),
            "abstract": _clean(entry.findtext("a:summary", namespaces=NS)),
            "authors": [_clean(a.findtext("a:name", namespaces=NS)) for a in entry.findall("a:author", NS)],
            "date": published[:10] or None,
            "updated": _clean(entry.findtext("a:updated", namespaces=NS)) or None,
            "version": version,
            "categories": cats,
            "primary_category": primary.get("term") if primary is not None else (cats[0] if cats else None),
            "abs_url": f"https://arxiv.org/abs/{base}",
            "pdf_url": f"https://arxiv.org/pdf/{base}",
            "doi": _clean(entry.findtext("arxiv:doi", namespaces=NS)) or None,
        })
    return total, records


def _arxiv_validate(body: bytes) -> None:
    try:
        parse_arxiv_feed(body)
    except ArxivApiError as e:
        # arXiv reports overload as an error entry inside a normal-looking feed: ask again.
        raise Retryable(str(e)) from e


def _arxiv_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M")


def fetch_arxiv(http: Http, categories: list[str], start: datetime, end: datetime) -> list[dict]:
    """Every paper in `categories` submitted between start and end (UTC), all pages."""
    cats = " OR ".join(f"cat:{c}" for c in categories)
    query = f"({cats}) AND submittedDate:[{_arxiv_time(start)} TO {_arxiv_time(end)}]"
    records: list[dict] = []
    offset, total = 0, None  # total is fixed by the first page; later pages may not lower it
    while total is None or offset < total:
        params = {"search_query": query, "sortBy": "submittedDate", "sortOrder": "descending",
                  "start": offset, "max_results": ARXIV_PAGE}
        url = f"{ARXIV_API}?{urlencode(params)}"

        def validate(body: bytes, _offset=offset, _first=total) -> None:
            _arxiv_validate(body)
            t, recs = parse_arxiv_feed(body)
            if _first is not None and t < _first:
                raise Retryable(f"arXiv toplamı sayfalama sırasında düştü ({_first} → {t}, start={_offset})")
            if not recs and _offset < max(t, _first or 0):
                raise Retryable(f"arXiv boş sayfa döndürdü (start={_offset}, toplam={_first or t})")

        page_total, page = parse_arxiv_feed(http.get(url, validate=validate))
        if total is None:
            if page_total > ARXIV_MAX_TOTAL:
                raise FetchError(f"arXiv sorgusu {page_total} sonuç veriyor; API en fazla {ARXIV_MAX_TOTAL} "
                                 "döndürür. Alanı daraltın ya da lookback_days'i küçültün.")
            total = page_total
        if not page:
            break
        records.extend(page)
        offset += len(page)
    if total and len(records) < total:
        raise FetchError(f"arXiv {total} sonuç bildirdi ama {len(records)} geldi")
    return records


def fetch_arxiv_ids(http: Http, ids: list[str]) -> list[dict]:
    """Metadata for specific arXiv ids (version-free, e.g. '2611.34051')."""
    records = []
    for i in range(0, len(ids), ARXIV_ID_CHUNK):
        chunk = ids[i:i + ARXIV_ID_CHUNK]
        url = f"{ARXIV_API}?{urlencode({'id_list': ','.join(chunk), 'max_results': len(chunk)})}"
        _, page = parse_arxiv_feed(http.get(url, validate=_arxiv_validate))
        records.extend(page)
    return records


# ---------------------------------------------------------------- bioRxiv

def parse_biorxiv_record(r: dict) -> dict:
    doi = r["doi"].strip()
    version = int(r.get("version") or 1)
    return {
        "id": f"biorxiv:{doi}",
        "source": "biorxiv",
        "title": _clean(r.get("title")),
        "abstract": _clean(r.get("abstract")),
        "authors": [a.strip() for a in (r.get("authors") or "").split(";") if a.strip()],
        # `date` is the posting date of this version; only version 1 tells the paper's own date.
        "date": r.get("date") if version == 1 else None,
        "updated": r.get("date"),
        "version": version,
        "biorxiv_category": _clean(r.get("category")).lower() or None,
        "abs_url": f"https://www.biorxiv.org/content/{doi}v{version}",
        "pdf_url": f"https://www.biorxiv.org/content/{doi}v{version}.full.pdf",
        "doi": doi,
    }


def fetch_biorxiv(http: Http, start: date, end: date, category: str | None = None) -> list[dict]:
    """Every bioRxiv record (new papers and revisions) posted between start and end, all pages."""
    records: list[dict] = []
    cursor, total = 0, None
    suffix = f"?category={quote(category.replace(' ', '_'))}" if category else ""
    while total is None or cursor < total:
        url = f"{BIORXIV_API}/details/biorxiv/{start.isoformat()}/{end.isoformat()}/{cursor}{suffix}"
        try:
            data = json.loads(http.get(url))
        except ValueError as e:
            raise FetchError(f"bioRxiv yanıtı JSON değil: {url}") from e
        msg = (data.get("messages") or [{}])[0]
        status = msg.get("status")
        coll = data.get("collection") or []
        if status == "no posts found":
            if total is None:
                return []  # the interval is genuinely empty
            raise FetchError(f"bioRxiv {total} kayıt bildirdi ama cursor={cursor}'da kesildi")
        if status != "ok":
            raise FetchError(f"bioRxiv durumu beklenmedik: {status!r}")
        try:
            page_total = int(msg.get("total"))
            page = [parse_biorxiv_record(r) for r in coll]
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise FetchError(f"bioRxiv yanıtı beklenen biçimde değil (cursor={cursor}): {e!r}") from e
        if total is None:
            total = page_total
        elif page_total < total:
            raise FetchError(f"bioRxiv toplamı sayfalama sırasında düştü ({total} → {page_total})")
        if not page:
            raise FetchError(f"bioRxiv boş sayfa döndürdü (cursor={cursor}, toplam={total})")
        records.extend(page)
        cursor += len(page)
    return records


# ---------------------------------------------------------------- Hugging Face Daily Papers

def parse_hf_day(body: bytes) -> list[dict]:
    try:
        items = json.loads(body)
    except ValueError as e:
        raise FetchError("Hugging Face yanıtı JSON değil") from e
    if not isinstance(items, list):
        raise FetchError("Hugging Face yanıtı liste değil")
    out = []
    for it in items:
        p = it.get("paper") or {}
        pid = (p.get("id") or "").strip()
        if not pid:
            continue
        out.append({"arxiv_id": pid, "upvotes": int(p.get("upvotes") or 0),
                    "hf_date": (p.get("submittedOnDailyAt") or "")[:10] or None})
    return out


def fetch_huggingface(http: Http, start: date, end: date) -> list[dict]:
    """Papers featured on Daily Papers between start and end, confirmed and described by arXiv."""
    featured: dict[str, dict] = {}
    day = start
    while day <= end:
        page = 0
        while True:
            url = f"{HF_API}?{urlencode({'date': day.isoformat(), 'limit': HF_PAGE, 'p': page})}"
            items = parse_hf_day(http.get(url))
            for it in items:
                prev = featured.get(it["arxiv_id"])
                if prev is None or it["upvotes"] >= prev["upvotes"]:
                    featured[it["arxiv_id"]] = it
            if len(items) < HF_PAGE:
                break
            page += 1
        day += timedelta(days=1)
    if not featured:
        return []
    # A malformed id would make arXiv reject the whole id_list batch; such ids are not papers anyway.
    ids = sorted(i for i in featured if _ARXIV_ID.match(i))
    records = []
    for rec in fetch_arxiv_ids(http, ids):
        base = rec["id"].split(":", 1)[1]
        hf = featured.get(base)
        if hf is None:
            continue
        rec["hf_upvotes"] = hf["upvotes"]
        rec["hf_date"] = hf["hf_date"]
        records.append(rec)
    # Ids arXiv does not confirm are left out: the board shows nothing arXiv cannot vouch for.
    return records
