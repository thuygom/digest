"""Shared text, identity and configuration helpers."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import unicodedata
from collections.abc import Mapping
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

_KOREAN_LONG_FORM = r"(?:주식회사|유한책임회사|유한회사|합자회사|합명회사|사단법인|재단법인)"


_KOREAN_ABBREVIATION = r"(?:주|유|합|사|재|" + _KOREAN_LONG_FORM + r")"


_KOREAN_FORM = r"(?:" + _KOREAN_LONG_FORM + r"|\(\s*" + _KOREAN_ABBREVIATION + r"\s*\)|\[\s*" + _KOREAN_ABBREVIATION + r"\s*\])"


_PREFIX = re.compile(r"^\s*" + _KOREAN_FORM + r"\s*")


_SUFFIX = re.compile(r"\s*" + _KOREAN_FORM + r"\s*$")


_ENGLISH_FORM = r"(?:(?:pte|pvt)\.?\s+ltd\.?|co\.?\s*,?\s*ltd\.?|incorporated|inc\.?|limited|ltd\.?|l\.?l\.?[cp]\.?|plc\.?|corporation|corp\.?|gmbh)"


_ENGLISH_SUFFIX = re.compile(r"(?:\s*,\s*|\s+)" + _ENGLISH_FORM + r"\s*$", re.I)


_OCR_INVISIBLE = str.maketrans("", "", "\u200b\u2060\ufeff")


_NON_NAME_STEMS = {"a", "an", "the"}


def company_search_name(value: object) -> str:
    """Strip only legal forms at name boundaries (유한양행/주성엔지니어링 stay)."""
    original = " ".join(unicodedata.normalize("NFKC", str(value or "")).translate(_OCR_INVISIBLE).split())
    text = original
    while True:
        korean_trimmed = _SUFFIX.sub("", _PREFIX.sub("", text)).strip()
        english_suffix = _ENGLISH_SUFFIX.search(korean_trimmed)
        trimmed = _ENGLISH_SUFFIX.sub("", korean_trimmed).strip()
        if (trimmed.casefold() in _NON_NAME_STEMS and english_suffix
                and english_suffix.group().strip(" ,").casefold() in {"limited", "corporation", "incorporated"}):
            trimmed = korean_trimmed
        if trimmed == text or not trimmed:
            break
        text = trimmed
    return text

TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "spm",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
}


def compact_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def canonicalize_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_QUERY_KEYS
    ]
    query = urlencode(sorted(query_pairs), doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def soup_title(soup: BeautifulSoup, fallback: str = "") -> str:
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string
    if not title:
        meta = soup.find("meta", attrs={"property": "og:title"}) or soup.find("meta", attrs={"name": "title"})
        title = str(meta.get("content") or "") if meta else ""
    return compact_text(title) or fallback


def soup_main_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "svg", "canvas"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    return compact_text(main.get_text(" "))

def canonical_company_name(value: object) -> str:
    text = str(value or "").casefold()
    text = re.sub(
        r"주식회사|유한책임회사|유한회사|합자회사|합명회사|사단법인|재단법인|"
        r"[\(\[]\s*(?:주|사|재)\s*[\)\]]|\(\s*유\s*\)|㈜",
        " ",
        text,
    )
    text = re.sub(r"\b(?:co|ltd|inc|corp|corporation|company|limited)\b", " ", text)
    return re.sub(r"[^0-9a-z가-힣]+", "", text)


@lru_cache(maxsize=2)
def _read_dart_index(path_string: str, modified_ns: int) -> dict[str, tuple[dict[str, str], ...]]:
    del modified_ns  # part of the cache key
    grouped: dict[str, list[dict[str, str]]] = {}
    for node in ET.parse(path_string).getroot().findall("list"):
        record = {
            "corp_code": (node.findtext("corp_code") or "").strip(),
            "corp_name": (node.findtext("corp_name") or "").strip(),
            "corp_eng_name": (node.findtext("corp_eng_name") or "").strip(),
            "stock_code": (node.findtext("stock_code") or "").strip(),
            "modify_date": (node.findtext("modify_date") or "").strip(),
        }
        if not record["corp_code"]:
            continue
        for name in (record["corp_name"], record["corp_eng_name"], record["stock_code"]):
            key = canonical_company_name(name)
            if key and record not in grouped.setdefault(key, []):
                grouped[key].append(record)
    return {key: tuple(values) for key, values in grouped.items()}


def _dart_candidates(index: Mapping[str, tuple[dict[str, str], ...]], names: list[str]) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for name in names:
        for candidate in index.get(canonical_company_name(name), ()):
            code = candidate["corp_code"]
            if code not in seen:
                seen.add(code)
                candidates.append(candidate)
    return candidates

def extract_response_text(payload: Mapping[str, Any]) -> str:
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()
    parts: list[str] = []
    output = payload.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for chunk in content:
                if not isinstance(chunk, dict):
                    continue
                text = chunk.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
    return "\n".join(parts).strip()


def parse_json_object(text: str) -> dict[str, Any]:
    clean = text.strip()
    if clean.startswith("```"):
        clean = clean.strip("`")
        if clean.startswith("json"):
            clean = clean[4:]
    parsed = json.loads(clean)
    if not isinstance(parsed, dict):
        raise ValueError("LLM confidence response was not a JSON object")
    return parsed


# No default key file: a key is named by its environment variable or its *_FILE.
DEFAULT_SECRET_FILES = {}


def secret_for_env(name):
    value = os.getenv(name, "").strip()
    if value:
        return value
    filename = os.getenv(name + "_FILE")
    if filename:  # a named file is the configured source; never fall back to another key
        try:
            return Path(filename).expanduser().read_text().strip() or None
        except OSError:
            return None
    default = DEFAULT_SECRET_FILES.get(name)
    if default:
        try:
            return default.read_text().strip() or None
        except OSError:
            return None
    return None


def database_url():
    return secret_for_env("DIGEST_DATABASE_URL")


def openai_responses_url():
    return os.getenv("DIGEST_OPENAI_RESPONSES_URL", "https://api.openai.com/v1/responses")


GATEWAY_RETRY_STATUSES = {502, 503}
GATEWAY_RETRY_DELAYS = (2.0, 5.0)


async def post_once_more(client, url, **kwargs):
    """A refused or stalled connect is never billed; one reconnect absorbs the host
    resolver's intermittent 5-10 s lookups instead of failing an analysis stage.
    The LLM gateway answers 502/503 when it could not reach the model at all (2026-11-18: five 502s
    cut two reports short); those are retried twice after 2 s and 5 s. 504 is not retried: the model
    may have finished and billed the call."""
    import asyncio
    import httpx

    async def once():
        try:
            return await client.post(url, **kwargs)
        except (httpx.ConnectTimeout, httpx.ConnectError):
            return await client.post(url, **kwargs)

    response = await once()
    for delay in GATEWAY_RETRY_DELAYS:
        if response.status_code not in GATEWAY_RETRY_STATUSES:
            break
        logging.getLogger("digest.usage").warning("model gateway %d; retrying in %.0f s", response.status_code, delay)
        await asyncio.sleep(delay)
        response = await once()
    return response


def llm_usage_headers(context):
    headers = {"X-LLM-Source": "digest", "X-LLM-Workflow": "digest", "X-LLM-Purpose": "company_report"}
    return headers


def record_api_usage(provider, operation, *, ok, metadata):
    logging.getLogger("digest.usage").info(json.dumps({"provider": provider, "operation": operation,
        "ok": ok, **metadata}, ensure_ascii=False))
