"""Consume a news collector's approved cache; never search or rejudge news value.

Name-only cache identities are confirmed per article through Decisions before use.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import re
from urllib.parse import urlsplit

from .support import database_url, company_search_name, canonicalize_url
from .freshness import in_window, recent_text, start as evidence_start, today as evidence_today
from .storage import load_document
from . import decisions

NEWS_CACHE_VERSION = 'v5.6-company-news'
NEWS_POLICY = 'target_context/v7'
LEGACY_CACHE_VERSION = 'v5.3-company-news-cache'
LEGACY_NEWS_POLICY = 'target_context/v4'
RELATIVE_CACHE_VERSION = 'v5.7-company-relative-news'
RELATIVE_NEWS_POLICY = 'target_context/v8-company-relative'
# Collector versions after v5.7 added selection logic (section/sentiment, prominence, focus,
# overflow selection) and kept the approval record this consumer validates (target_context/v7 +
# business_value/v2). They are accepted only through that unchanged strict contract.
PRODUCER_STRICT_VERSIONS = ('v5.7-section-sentiment', 'v5.8-target-prominence',
                            'v5.9-target-focus', 'v6.0-overflow-selection')
SUPPORTED_RESULT_VERSIONS = (NEWS_CACHE_VERSION, RELATIVE_CACHE_VERSION, *PRODUCER_STRICT_VERSIONS,
                             LEGACY_CACHE_VERSION)
SUPPORTED_HISTORY_VERSIONS = (*SUPPORTED_RESULT_VERSIONS, 'v5.2-company-news-cache')
SUPPORTED_NEWS_POLICIES = (NEWS_POLICY, RELATIVE_NEWS_POLICY, LEGACY_NEWS_POLICY)
_PUBLIC_COMPANY_FIELDS = ('회사명', '사업자번호', '법인번호', '홈페이지', '업종', '주소',
                          '주요제품/서비스', '대표자', '별칭', '국가')
_ACCEPTED_ROLES = {'target_professional_event', 'target_new_development'}
_ACCEPTED_INTENTS = {'congratulate', 'check_in', 'conversation_topic'}
IDENTITY_ACCEPT = 0.6
IDENTITY_REJECT = 0.4
IDENTITY_BATCH = 20


def _company_identified(company):
    digits = lambda value: re.sub(r'\D', '', str(value or ''))
    return any(digits(company.get(k)) for k in ('bizNo', 'businessNumber', 'jurirNo', 'corporateNumber')) or bool(
        str(company.get('homepage') or '').strip())


def _name_key(value):
    """Identity comparison key: spacing is not identity ('SK 하이닉스' registered, 'SK하이닉스' in the news)."""
    return re.sub(r'\s+', '', company_search_name(value).casefold())


def search_names(company):
    """Name keys to read stored news with: spaced and joined spellings, because registrations and news disagree."""
    names = []
    for key in ('name', 'nameEn'):
        if company.get(key):
            base = company_search_name(company.get(key)).casefold()
            names.extend([base, re.sub(r'\s+', '', base)])
    return list(dict.fromkeys(name for name in names if name))


def _identity_status(company, cached):
    """'match', 'conflict', or 'unverified' (same name, the cache lacks identifiers).

    Different names or different identifiers are a conflict and never merge.
    A name-only cache row for an identified company is unverified: the caller
    confirms it per article instead of discarding it.
    """
    if not isinstance(cached, dict):
        return 'conflict'
    names = {_name_key(company.get(k)) for k in ('name', 'nameEn') if company.get(k)}
    if _name_key(cached.get('회사명')) not in names:
        return 'conflict'
    digits = lambda value: re.sub(r'\D', '', str(value or ''))
    matched = False
    has_identifier = False
    for aliases, field in ((('bizNo', 'businessNumber'), '사업자번호'),
                           (('jurirNo', 'corporateNumber'), '법인번호')):
        supplied = {digits(company[k]) for k in aliases if company.get(k)}
        if len(supplied) > 1:
            return 'conflict'
        left, right = next(iter(supplied), ''), digits(cached.get(field))
        has_identifier |= bool(left)
        if left and right:
            if left != right:
                return 'conflict'
            matched = True
    def host(value):
        value = str(value or '')
        return (urlsplit(value if '://' in value else 'https://' + value).hostname or '').lower().removeprefix('www.')
    left, right = host(company.get('homepage')), host(cached.get('홈페이지'))
    if left and right:
        if left != right:
            return 'conflict'
        matched = True
    if matched or not (has_identifier or left):
        return 'match'
    return 'unverified'


def _identity_matches(company, cached):
    """Compare cache ownership, not article semantics; never merge namesakes."""
    return _identity_status(company, cached) == 'match'


def _identity_question(name, index):
    return (f"state.articles[{index}]가 말하는 '{name}'이 state.company와 같은 회사인가? "
            "state.company의 회사명·업종·주요 제품·홈페이지와 기사 제목·요약을 대조한다. "
            "기사 내용이 이 회사의 업종·제품·사업과 맞으면 같은 회사다. "
            "같은 이름의 다른 회사, 또는 같은 이름의 브랜드·제품·서비스·로봇·인물을 다루는 기사면 아니다.")


def _verify_identity(company, articles, meta):
    """Keep name-only cache articles only when Decisions says they are about this company."""
    pending = [article for article in articles if article.get('_unverified')]
    check = {'method': 'decisions', 'checked': len(pending), 'accepted': 0, 'rejected': 0,
             'undecided': 0, 'status': 'not_needed' if not pending else 'ok', 'usage': {}}
    meta['identity_check'] = check
    if not pending:
        return articles
    profile = {key: company.get(key) for key in ('name', 'nameEn', 'industry', 'ksicName', 'mainProducts', 'homepage')
               if company.get(key)}
    name = company.get('name') or ''
    keep = set()
    usage_total = {'input_tokens': 0, 'output_tokens': 0}
    for start in range(0, len(pending), IDENTITY_BATCH):
        batch = pending[start:start + IDENTITY_BATCH]
        state = {'company': profile, 'articles': [
            {'title': a.get('title'), 'snippet': (a.get('snippet') or '')[:600], 'publisher': a.get('publisher'),
             'published_at': a.get('published_at')} for a in batch]}
        questions = {f'article_{i}': _identity_question(name, i) for i in range(len(batch))}
        try:
            answers, usage = decisions.ask_predicates(state, questions)
        except decisions.DecisionError as exc:
            check['status'] = 'error'
            check['error'] = str(exc)[:200]
            check['undecided'] += len(batch)
            continue
        for key in ('input_tokens', 'output_tokens'):
            usage_total[key] += int(usage.get(key) or 0)
        for i, article in enumerate(batch):
            probability = answers.get(f'article_{i}')
            if probability is not None and probability >= IDENTITY_ACCEPT:
                check['accepted'] += 1
                keep.add(id(article))
                article['news_review']['identity'] = {'method': 'decisions', 'probability': round(probability, 4)}
            elif probability is not None and probability <= IDENTITY_REJECT:
                check['rejected'] += 1
            else:
                check['undecided'] += 1
    check['usage'] = usage_total
    result = [a for a in articles if not a.get('_unverified') or id(a) in keep]
    for article in result:
        article.pop('_unverified', None)
    return result


def _ambiguous_identity_scopes(candidates):
    """Treat compatible added fields as enrichment, not a different company."""
    def scope(identity):
        digits=lambda key:re.sub(r'\D','',str(identity.get(key) or ''))
        raw=str(identity.get('홈페이지') or '')
        try:
            host=(urlsplit(raw if '://' in raw else 'https://'+raw).hostname or '').lower().removeprefix('www.') if raw else ''
        except ValueError:
            host='!invalid:'+raw
        return (digits('사업자번호'),digits('법인번호'),host)
    scopes=list(dict.fromkeys(scope(row[0]) for row in candidates))
    for index,left in enumerate(scopes):
        for right in scopes[index+1:]:
            common=[(a,b) for a,b in zip(left,right) if a and b]
            if not common or any(a != b for a,b in common):
                return True
    return False


def _finite_probability(value, minimum):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and minimum <= value <= 1)


def _valid_relative_context(context, relevance, value):
    if not isinstance(context, dict) or context.get('clear_count') != 0 or type(context.get('eligible_count')) is not int:
        return False
    n=context['eligible_count']; low=context.get('minimum'); high=context.get('maximum')
    if not _finite_probability(low, 0) or not _finite_probability(high, 0) or low > high:
        return False
    score=min(relevance,value)
    if not low-1e-9 <= score <= high+1e-9:
        return False
    reason=context.get('reason')
    if reason == 'single_candidate': return n == 1 and low == high
    if reason == 'equal_scores': return n >= 2 and low == high
    if reason == 'narrow_spread': return n >= 2 and 0 < high-low < .05
    if reason == 'relative_selection':
        threshold=min(.75,n/(n+2)) if n >= 2 else None
        return (n >= 2 and low < high and context.get('normalized_threshold') == threshold
                and (score-low)/(high-low) >= threshold)
    return False


def _approved_news_contract(quality, version, identity):
    """Validate the producer's traceable approval contract, without rejudging news."""
    if not isinstance(quality, dict) or not isinstance(identity, dict):
        return False
    verdict=quality.get('target_relevance')
    if (not isinstance(verdict, dict) or verdict.get('status') != 'confirmed'
            or not isinstance(verdict.get('target_role'), str) or verdict['target_role'] not in _ACCEPTED_ROLES):
        return False
    if version in {LEGACY_CACHE_VERSION, 'v5.2-company-news-cache'}:
        intents=quality.get('value_intents')
        return (verdict.get('policy') == LEGACY_NEWS_POLICY and _finite_probability(verdict.get('confidence'), .8)
                and isinstance(intents, list) and any(isinstance(x, str) and x in _ACCEPTED_INTENTS for x in intents))
    if version not in {NEWS_CACHE_VERSION, RELATIVE_CACHE_VERSION, *PRODUCER_STRICT_VERSIONS}:
        return False
    selection=quality.get('value_selection'); snapshot=quality.get('decision_input')
    if not isinstance(selection, dict) or not isinstance(snapshot, dict):
        return False
    policy=selection.get('policy'); role_policy=verdict.get('policy')
    relative=(version == RELATIVE_CACHE_VERSION and policy == 'business_value/v3-company-relative'
              and role_policy == RELATIVE_NEWS_POLICY)
    strict=(policy == 'business_value/v2' and role_policy == NEWS_POLICY)
    if not (relative or strict): return False
    relevance=verdict.get('confidence'); value=selection.get('confidence')
    if (not _finite_probability(relevance, .7 if relative else .8)
            or not _finite_probability(value, .6 if relative else .8)
            or selection.get('status') != 'approved' or selection.get('choice') != 'show'):
        return False
    if relative and (not _finite_probability(verdict.get('role_confidence'), .7)
                     or verdict.get('role_confidence') != relevance
                     or not _valid_relative_context(selection.get('threshold_context'),relevance,value)):
        return False
    article=snapshot.get('article');target=snapshot.get('target');evidence=selection.get('evidence')
    if (set(snapshot) != {'article','target'} or not isinstance(article, dict)
            or not isinstance(target, dict) or not isinstance(evidence, dict)
            or target.get('scope') == 'academic_research'
            or set(target) - {'company','reference_time','news_target_mode','query'}
            or target.get('news_target_mode') not in (None,'company')):
        return False
    public_identity={key:identity[key][:500] for key in _PUBLIC_COMPANY_FIELDS
                     if isinstance(identity.get(key),str) and identity[key].strip()}
    if target.get('company') != public_identity:
        return False
    if set(article) != {'title','snippet','body_lead','mention_contexts','dates'}:
        return False
    contexts=article['mention_contexts'];dates=article['dates']
    if (any(not isinstance(article.get(key),str) or len(article[key])>limit
            for key,limit in (('title',300),('snippet',600),('body_lead',400)))
            or not isinstance(contexts,list) or len(contexts)>8
            or any(not isinstance(x,str) for x in contexts) or sum(map(len,contexts))>1800
            or not isinstance(dates,dict) or set(dates)!={'published_at','event_at','reference_time'}
            or any(not isinstance(x,str) or len(x)>80 for x in dates.values())):
        return False
    source_ids=[key for key in ('title','snippet','body_lead') if article[key]]
    source_ids.extend(f'mention_contexts[{i}]' for i,x in enumerate(contexts) if x)
    digest=hashlib.sha256(json.dumps(article,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return (bool(source_ids) and evidence.get('scope')=='supplied_context_not_model_citation'
            and isinstance(evidence.get('body_available'),bool) and evidence.get('sha256')==digest
            and evidence.get('source_ids')==source_ids and all(evidence.get(k)==v for k,v in dates.items())
            and verdict.get('evidence')==evidence)


def _read_history(conn, names, reference):
    """Read independently retained approvals, never URL-only raw candidates."""
    if not conn.execute("SELECT to_regclass('websearchagent.company_news_history')").fetchone()[0]:
        return [], 'not_installed'
    stored = conn.execute("""SELECT company_identity_toon,company_identity,article_toon,article,last_seen,analysis_version
        FROM websearchagent.company_news_history
        WHERE company_search_name=ANY(%s::text[])
          AND policy=ANY(%s::text[]) AND published_at BETWEEN %s AND %s
        ORDER BY is_valuable DESC NULLS LAST,
                 published_at DESC, last_seen DESC LIMIT 100""",
        (names, list(SUPPORTED_NEWS_POLICIES), evidence_start(reference), reference)).fetchall()
    rows=[(load_document(identity,legacy_identity),load_document(article,legacy_article),seen,version)
          for identity,legacy_identity,article,legacy_article,seen,version in stored]
    return rows, 'available'


def load_articles(company, *, diagnostics=None, verify_uncertain=True):
    """Read approved accumulated news and the fresh result cache without search."""
    import psycopg
    meta = diagnostics if diagnostics is not None else {}
    meta.update(owner='news_collector', source='company_news_history+news_cache/result', status='miss',
                analysis_version=NEWS_CACHE_VERSION, accepted_count=0, skipped_count=0,
                history_status='not_checked', model_calls=0, search_calls=0)
    names = search_names(company)
    if not names or not database_url():
        meta['status'] = 'unavailable' if names else 'identity_missing'
        return []
    reference = evidence_today()
    with psycopg.connect(database_url(), connect_timeout=3,
                        options='-c statement_timeout=3000') as conn:
        try:
            stored = conn.execute("""SELECT payload_toon,payload_json,stored_at,expires_at
                FROM websearchagent.news_cache
                WHERE cache_layer='result' AND expires_at>CURRENT_TIMESTAMP
                  AND analysis_version=ANY(%s::text[])
                  AND company_search_name=ANY(%s::text[])
                ORDER BY stored_at DESC LIMIT 30""", (list(SUPPORTED_RESULT_VERSIONS), names)).fetchall()
        except psycopg.errors.UndefinedTable:  # the collector that fills this cache is not installed
            meta['status'] = 'not_installed'
            return []
        rows = []
        for encoded, legacy, stored_at, expires_at in stored:
            value = load_document(encoded, legacy)
            rows.append((value.get('company_identity'),value.get('items'),
                         (value.get('search_metadata') or {}).get('quality'),stored_at,expires_at))
        try:
            with conn.transaction():
                history, meta['history_status'] = _read_history(conn, names, reference)
        except Exception:
            history, meta['history_status'] = [], 'unavailable'
    now = datetime.now(timezone.utc)
    history_rows = [(identity, [article], {'analysis_version': version, 'value_llm': {'status': 'ok'}},
                     seen_at, None, True) for identity, article, seen_at, version in history]
    candidates = []
    for row in [*(tuple(row) + (False,) for row in rows), *history_rows]:
        status = _identity_status(company, row[0])
        if status == 'match' or (status == 'unverified' and verify_uncertain):
            candidates.append(row + (status == 'unverified',))
    if not candidates:
        return []
    # A name-only request cannot choose between different companies' cached results.
    # Identified requests already dropped conflicting rows; only a name-only request is ambiguous.
    if not _company_identified(company) and _ambiguous_identity_scopes(candidates):
        meta['status'] = 'ambiguous_identity'
        return []
    # Each history row represents one verified item; the fresh response can
    # contain several. Process fresh first, then rank the union for the report.
    valid_items = []
    for identity, items, quality, stored_at, expires_at, from_history, unverified in candidates:
        if ((not from_history and (not isinstance(expires_at, datetime) or expires_at.tzinfo is None or expires_at <= now))
                or not isinstance(items, list) or not isinstance(quality, dict)
                or (quality.get('analysis_version') not in (SUPPORTED_HISTORY_VERSIONS if from_history else SUPPORTED_RESULT_VERSIONS))
                or (quality.get('value_llm') or {}).get('status') != 'ok'):
            continue
        meta['status'] = 'hit'
        if expires_at is not None:
            meta.update(stored_at=stored_at.isoformat(), expires_at=expires_at.isoformat())
        valid_items.extend((item, stored_at, from_history, quality.get('analysis_version'), identity, unverified)
                           for item in items[:20])
    if not valid_items and candidates and meta['status'] != 'hit':
        meta['status'] = 'invalid_or_expired'
    articles, seen = [], set()
    for item, stored_at, from_history, analysis_version, identity, unverified in valid_items:
        if not isinstance(item, dict):
            meta['skipped_count'] += 1
            continue
        q = item.get('news_quality') or {}
        verdict = q.get('target_relevance') if isinstance(q, dict) else None
        # Validate provenance and versioned approval; never infer semantics or call a model.
        if not _approved_news_contract(q, analysis_version, identity):
            meta['skipped_count'] += 1
            continue
        url, title = item.get('article_url') or item.get('url'), item.get('title')
        try:
            parsed = urlsplit(url) if isinstance(url, str) else None
            valid = parsed and parsed.scheme in {'http', 'https'} and parsed.hostname and not parsed.username and not parsed.password
        except ValueError:
            valid = False
        if not valid or not isinstance(title, str) or not title.strip():
            meta['skipped_count'] += 1
            continue
        canonical = canonicalize_url(url)
        if canonical in seen:
            continue
        date = item.get('published_at')
        match = re.match(r'(20\d{2})[-./](\d{1,2})[-./](\d{1,2})', date or '') if isinstance(date, str) else None
        published = None
        if match:
            try: published = datetime(*map(int, match.groups())).date().isoformat()
            except ValueError: pass
        if not published or not in_window(published, reference):
            meta['skipped_count'] += 1
            continue
        text = lambda value, limit: recent_text(value[:limit], reference, bare=True) if isinstance(value, str) else ''
        verification = item.get('content_verification')
        body = item.get('article_text_preview') or (verification.get('text_preview') if isinstance(verification, dict) else None)
        article = {'title': text(title, 300), 'url': url, 'snippet': text(item.get('snippet'), 2500),
                   'publisher': text(item.get('source'), 300), 'published_at': published,
                   'stored_at': stored_at.isoformat(), 'article_text_preview': text(body, 12000),
                   'value_status': q.get('value_status'),
                   'news_review': {'status': 'accepted', 'owner': 'news_collector',
                                   'target_role': verdict['target_role'], 'policy': verdict['policy'],
                                   'analysis_version': analysis_version,
                                   'source': 'company_news_history' if from_history else 'result_cache'}}
        if not article['title']:
            meta['skipped_count'] += 1
            continue
        seen.add(canonical)
        for field in ('article_id', 'cluster_id', 'cluster_role'):
            if isinstance(item.get(field), str): article[field] = item[field][:200]
        if unverified:
            article['_unverified'] = True
        articles.append(article)
    articles = _verify_identity(company, articles, meta)
    if not articles and meta['status'] == 'hit' and meta['identity_check']['checked']:
        meta['status'] = 'identity_unconfirmed'
    articles.sort(key=lambda item: (item.get('value_status') == 'valuable', item['published_at']), reverse=True)
    articles = articles[:20]
    meta['accepted_count'] = len(articles)
    if meta['skipped_count']: meta['status'] = 'partial'
    return articles


def article_rank(article):
    """Relative dates help ordering only; they never establish a report quarter."""
    if article.get('published_at'):
        published = datetime.fromisoformat(article['published_at'])
        return (published if published.tzinfo else published.replace(tzinfo=timezone.utc)).timestamp()
    match = re.search(r'(\d+)\s*(년|개월|달|주|일|시간|분)\s*전',article.get('date_hint') or '')
    seen = datetime.fromisoformat(article['stored_at']).timestamp()
    if match:
        seconds = {'년':365*86400,'개월':30*86400,'달':30*86400,'주':7*86400,'일':86400,'시간':3600,'분':60}
        return seen - int(match[1])*seconds[match[2]]
    return seen - 100*365*86400


def article_sources(articles):
    result = []
    for index, article in enumerate(articles):
        if 'news_review' in article and (not isinstance(article['news_review'], dict)
                                        or article['news_review'].get('status') != 'accepted'):
            continue
        date = article.get('published_at')
        result.append({'source_id': f'news-{index+1}', 'page_url': article['url'],
            'title': article['title'], 'kind': 'stored_news',
            'text': article['title'] + '\n' + (article.get('article_text_preview') or article.get('snippet','')),
            'news_review': article.get('news_review'),
            'published_at': date, 'report_year': int(date[:4]) if date else None,
            'report_quarter': (int(date[5:7])-1)//3+1 if date else None})
    return result


def cost_estimate(research, report, budget=None, identity_usage=None, selection_usage=None):
    """Standard USD estimate from observed usage, never an invoice claim."""
    stages = {}
    entries = [('web_research',research), *(('analysis_'+stage,data) for stage,data in report.get('analyses',{}).items()), ('synthesis',report)]
    if identity_usage:
        entries.append(('news_identity', {'model': decisions.decision_model(), 'usage': identity_usage}))
    if selection_usage:
        entries.append(('source_selection', {'model': decisions.decision_model(), 'usage': selection_usage}))
    for name, value in entries:
        usage = value.get('usage') or {}
        inputs, outputs = int(usage.get('input_tokens') or 0), int(usage.get('output_tokens') or 0)
        details = usage.get('input_tokens_details') or {}
        cached = min(inputs,int(details.get('cached_tokens') or 0))
        writes = min(inputs-cached,int(details.get('cache_write_tokens') or details.get('cache_creation_tokens') or 0))
        calls = int(value.get('tool_calls') or 0)
        supported = value.get('model') == 'gpt-6-luna' or value.get('status') == 'not_needed' or (name != 'web_research' and (value.get('status') == 'no_sources' or value.get('method') == 'registered_company_facts'))
        usage_missing = not usage and value.get('status') in {'generation_failed','unavailable'}
        tokens = ((inputs-cached-writes)*.10 + cached*.01 + writes*.125 + outputs*.50)/1_000_000 if supported and not usage_missing else None
        stages[name] = {'model':value.get('model'),'input_tokens':inputs,'cached_input_tokens':cached,'cache_write_tokens':writes,
            'output_tokens':outputs,'web_search_calls':calls,'token_usd':round(tokens,8) if tokens is not None else None,
            'tool_usd':round(calls*.01,8),'estimated_usd':round(tokens+calls*.01,8) if tokens is not None else None}
    total = sum(stage['estimated_usd'] for stage in stages.values()) if all(stage['estimated_usd'] is not None for stage in stages.values()) else None
    result = {'currency':'USD','pricing_as_of':'2026-10-15','basis':'observed_usage_at_standard_prices',
        'pricing_url':'https://developers.openai.com/api/docs/pricing','stages':stages,
        'estimated_total_usd':round(total,8) if total is not None else None,
        'excluded':['tax','exchange_rate','infrastructure','gateway_markup',
                    'managed_crawling_and_other_connector_charges']}
    if budget is not None:
        result['budget'] = budget.summary(total, 'research_done_evidence_exhausted' if research.get('tool_calls') else None)
    return result
