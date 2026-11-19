"""Companies similar to the subject, by industry and by product group, each checked against the registry.

The model proposes candidates from the subject's own filings and business lines. A candidate stays
only when its name is quoted in a supplied source, or when the DART registry confirms the company
exists (then its registered facts are attached). A foreign or unlisted name the model merely knows
is dropped: it cannot be checked here."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

from . import dartplus
from .insight import _CALL_ERRORS, _call
from .support import _dart_candidates, _read_dart_index, canonical_company_name, secret_for_env

PEER = {"type": "object", "additionalProperties": False, "required": ["name", "country", "reason", "mentioned", "source_id", "quote"], "properties": {
    "name": {"type": "string"}, "country": {"type": "string"}, "reason": {"type": "string"}, "mentioned": {"type": "boolean"},
    "source_id": {"type": "string"}, "quote": {"type": "string"}}}
PEERS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["industry", "products"], "properties": {
    "industry": {"type": "array", "items": PEER},
    "products": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["group", "peers"], "properties": {
        "group": {"type": "string"}, "peers": {"type": "array", "items": PEER}}}}}}

PEERS_BRIEF = """대상 회사와 비슷한 회사를 두 방향으로 고른다.
industry: 대상과 같은 산업군(같은 업종에서 같은 종류의 고객에게 파는 회사). 최대 6개.
products: 대상의 제품·서비스 묶음(group)마다 같은 기능을 제공하는 회사. group은 입력의 주요사업 이름을 그대로 쓰고 최대 4개, group마다 최대 4개.
회사 이름은 공식 법인명으로 쓴다. 한국 회사는 공시에 등록된 법인명 표기를 그대로 쓰고(영문 약어로 등록된 회사는 영문 약어 그대로), 외국 회사는 원문 표기로 쓴다. 대상 회사 자신은 넣지 않는다.
reason: 두 회사가 겹치는 지점과 갈리는 지점을 한 문장에 담는다. 겹치는 쪽은 대상의 입력 사실에서, 갈리는 쪽은 고객층·제공 방식·제품 형태처럼 확실히 말할 수 있는 것만 쓴다. 확실한 차이가 없으면 겹치는 지점만 짧게 쓴다. 후보의 실적·순위·평가는 쓰지 않고, 문장 틀을 후보마다 반복하지 않는다.
공시의_경쟁_언급에 이름이 나온 회사는 mentioned=true로 하고 source_id와 quote에 그 원문에서 이름이 든 구절을 그대로 복사한다. 이름이 입력에 없는 회사는 mentioned=false이고 source_id와 quote는 빈 문자열이다.
확실하지 않은 회사는 넣지 않는다. 개수를 채우려고 지어내지 않는다."""

_RIVAL = re.compile(r"경쟁|점유율|동종|유사 업종|동일 업종|시장 참여자")


def rival_snippets(texts, limit=8):
    out = []
    for source_id, text in texts.items():
        flat = " ".join(str(text or "").split())
        for match in _RIVAL.finditer(flat):
            start = max(0, match.start() - 160)
            out.append({"source_id": source_id, "text": flat[start:match.end() + 360]})
            break
        if len(out) >= limit:
            break
    return out


def _flat(text):
    return "".join(str(text or "").split())


# Group prefixes are registered in either script ("LG이노텍", "에스케이쉴더스"); both are tried.
_PREFIX = {"LG": "엘지", "SK": "에스케이", "KT": "케이티", "CJ": "씨제이", "GS": "지에스", "LS": "엘에스", "HD": "에이치디",
           "HL": "에이치엘", "KG": "케이지", "DB": "디비", "OCI": "오씨아이", "KCC": "케이씨씨", "NHN": "엔에이치엔", "NAVER": "네이버"}
_LEGAL = re.compile(r"주식회사|유한회사|㈜|[\(\[（]\s*[주유]\s*[\)\]）]")
_TAIL = re.compile(r"(?:코퍼레이션|코퍼레이숀|인터내셔널|홀딩스|그룹|코리아)$")


def name_variants(name):
    """The name as written, with the group prefix in the other script, and (last) without a generic tail word."""
    plain = " ".join(_LEGAL.sub(" ", str(name or "")).split())
    out = [plain]
    for latin, hangul in _PREFIX.items():
        if plain.upper().startswith(latin) and not plain[len(latin):len(latin) + 1].isascii():
            out.append(hangul + plain[len(latin):].lstrip())
        elif plain.startswith(hangul):
            out.append(latin + plain[len(hangul):].lstrip())
    return [n for i, n in enumerate(out) if n and n not in out[:i]]


async def registry_check(name, client, key, index):
    """The DART registry's record for one Korean company name, or None when it is absent or ambiguous."""
    chosen = None
    for variant in name_variants(name):
        candidates = _dart_candidates(index, [variant])
        listed = [c for c in candidates if c.get("stock_code", "").strip()]
        chosen = listed[0] if len(listed) == 1 else candidates[0] if len(candidates) == 1 else None
        if chosen:
            break
    if not chosen:
        # A renamed company keeps only its short registered name ("이글루코퍼레이션" is now "이글루").
        # Accepted only for a single listed company, the strictest reading.
        short = _TAIL.sub("", name_variants(name)[0]).strip()
        if short and short != name_variants(name)[0]:
            listed = [c for c in _dart_candidates(index, [short]) if c.get("stock_code", "").strip()]
            chosen = listed[0] if len(listed) == 1 else None
    if not chosen:
        return None
    await dartplus.pace()
    response = await client.get("https://opendart.fss.or.kr/api/company.json", params={"crtfc_key": key, "corp_code": chosen["corp_code"]})
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "000":
        return None
    return {"corp_code": chosen["corp_code"], "corp_name": body.get("corp_name"), "listed": bool(body.get("stock_code", "").strip()),
            "ceo": body.get("ceo_nm"), "established": body.get("est_dt"), "homepage": body.get("hm_url"),
            "induty_code": body.get("induty_code")}


_SUFFIX = re.compile(r"\b(?:incorporated|inc|corporation|corp|company|co|ltd|limited|plc|holdings|group)\b\.?", re.I)
_US = ("미국", "us", "usa", "united states", "u.s.")


def _plain(name):
    return re.sub(r"[^0-9a-z]+", "", _SUFFIX.sub(" ", str(name or "").casefold().replace(",", " ")))


async def sec_check(name, client, tickers):
    """The SEC registrant for a US-listed company name (exact name after dropping legal suffixes), or None."""
    wanted = _plain(name)
    if not wanted:
        return None
    hits = [row for row in tickers.values() if _plain(row.get("title")) == wanted]
    if len(hits) != 1 and len({row["cik_str"] for row in hits}) != 1:
        return None
    row = hits[0]
    return {"corp_code": "", "corp_name": row["title"], "listed": True, "ceo": None, "established": None, "homepage": None,
            "induty_code": None, "ticker": row.get("ticker"), "registry": "SEC"}


def industry_match(target, other):
    target, other = str(target or ""), str(other or "")
    if not target or not other:
        return ""
    if target == other:
        return "업종코드 일치"
    for length in (4, 3):
        if target[:length] == other[:length]:
            return f"업종코드 앞 {length}자리 일치"
    return "업종코드 다름"


async def build(result, texts, *, model, key, context=None, effort="high", dart_key=None, cache_path=None, target_code=None):
    """Returns ({"industry": [...], "products": [{"group", "peers": [...]}]} | None, usage list, stats)."""
    from .insight import company_facts
    facts = company_facts(result)
    pack = {"회사": {**facts, "업종코드": target_code}, "공시의_경쟁_언급": rival_snippets(texts)}
    stats = {"calls": 0, "candidates": 0, "kept": 0, "dropped": []}
    if not facts.get("주요사업") and not pack["공시의_경쟁_언급"]:
        stats["skipped"] = "no_inputs"
        return None, [], stats
    try:
        raw, used = await _call(pack, PEERS_BRIEF, PEERS_SCHEMA, "peers", model=model, key=key, context=context, effort=effort)
    except _CALL_ERRORS as exc:
        stats["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return None, [], stats
    stats["calls"] = 1
    own = canonical_company_name(facts.get("이름"))
    cache = Path(cache_path or os.getenv("DIGEST_DART_CACHE", ".run/cache/opendart/CORPCODE.xml"))
    index = _read_dart_index(str(cache), cache.stat().st_mtime_ns) if cache.is_file() else {}
    dart_key = dart_key or secret_for_env("API_K_DART")
    lookups, tickers, looked = 0, None, {}

    async def keep(peer, client, seen):
        stats["candidates"] += 1
        name = str(peer.get("name") or "").strip()
        canonical = canonical_company_name(name)
        if not name or canonical == own or canonical in seen:
            return None
        quote = str(peer.get("quote") or "")
        mentioned = bool(peer.get("mentioned")) and len(quote) >= 4 and _flat(quote) in _flat(texts.get(peer.get("source_id"), "")) \
            and _flat(name) in _flat(quote)
        registry = None
        nonlocal lookups, tickers
        if canonical in looked:
            registry = looked[canonical]
        elif index and dart_key and lookups < 16 and re.search(r"[가-힣]", name):
            lookups += 1
            try:
                registry = await registry_check(name, client, dart_key, index)
            except _CALL_ERRORS:
                registry = None
            looked[canonical] = registry
        elif not re.search(r"[가-힣]", name) and str(peer.get("country") or "").strip().casefold() in _US:
            try:
                if tickers is None:
                    response = await client.get("https://www.sec.gov/files/company_tickers.json", headers={"User-Agent": "Digest/1.0"})
                    response.raise_for_status()
                    tickers = response.json()
                registry = await sec_check(name, client, tickers)
            except _CALL_ERRORS:
                registry = None
            looked[canonical] = registry
        if registry and registry["corp_code"] and registry["corp_code"] == (result.get("dart_corp_code") or ""):
            return None
        if not mentioned and not registry:
            if name not in stats["dropped"]:
                stats["dropped"].append(name)
            return None
        seen.add(canonical)
        out = {"name": (registry or {}).get("corp_name") or name, "country": str(peer.get("country") or ""), "reason": str(peer.get("reason") or ""),
               "evidence": "공시 언급" if mentioned else ("SEC 등록 법인 · 닮은 점은 AI 추정" if (registry or {}).get("registry") == "SEC" else "공시 등록 법인 · 닮은 점은 AI 추정"),
               "quote": quote if mentioned else "",
               "source_id": peer.get("source_id") if mentioned else ""}
        if registry:
            out.update(listed=registry["listed"], ceo=registry["ceo"], established=registry["established"], homepage=registry["homepage"],
                       industry_match=industry_match(target_code, registry["induty_code"]))
        stats["kept"] += 1
        return out

    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        # The industry list and each product group answer different questions: a company may appear in both.
        industry_seen = set()
        industry = [p for peer in raw.get("industry") or [] if (p := await keep(peer, client, industry_seen))][:6]
        products = []
        for block in (raw.get("products") or [])[:4]:
            group_seen = set()
            peers = [p for peer in block.get("peers") or [] if (p := await keep(peer, client, group_seen))][:4]
            if peers and block.get("group"):
                products.append({"group": block["group"], "peers": peers})
    if not industry and not products:
        return None, [used], stats
    return {"industry": industry, "products": products}, [used], stats
