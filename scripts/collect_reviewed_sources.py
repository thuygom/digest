"""Bounded public-data collection for review. No database access or third-party code."""
import argparse
import asyncio
import calendar
from collections import Counter, defaultdict
from datetime import datetime, timezone, date
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from digest.support import canonical_company_name, secret_for_env
from connector.core import record, grade

ROOT = RAW = CUTOFF = AT = KEY = INDEX = COHORT = None
PERIODS = []
MAX_REQUESTS = 500
SEM = asyncio.Semaphore(3)
REQUESTS = []
STOP = False

def save(name, obj, private=False):
    path = (RAW if private else ROOT) / name
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')
    if private:
        os.chmod(path, 0o600)

async def get(client, endpoint, params, label):
    global STOP
    async with SEM:
        if STOP or len(REQUESTS) >= MAX_REQUESTS:
            return {'status': 'local_stopped'}
        meta = {'label': label, 'endpoint': endpoint, 'collected_at': AT}
        REQUESTS.append(meta)
        try:
            async with client.stream('GET', endpoint, params=params) as response:
                meta['http_status'] = response.status_code
                if response.status_code in (401, 403, 429):
                    STOP = True
                    meta['retry_after'] = response.headers.get('retry-after')
                    return {'status': 'http_' + str(response.status_code)}
                response.raise_for_status()
                chunks = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 4 * 1024 * 1024:
                        raise ValueError('response_too_large')
                    chunks.append(chunk)
                result = json.loads(b''.join(chunks))
                status = result.get('status') if isinstance(result, dict) else None
                meta['provider_status'] = status
                if status in ('010', '011', '012', '020', '021'):
                    STOP = True
                save(label + '.json', result, True)
                return result
        except Exception as error:
            meta['error_class'] = type(error).__name__
            return {'status': 'request_failed', 'error_class': type(error).__name__}

async def dart(client, operation, params, label):
    return await get(client, 'https://opendart.fss.or.kr/api/' + operation + '.json', {'crtfc_key': KEY, **params}, label)

def normalize(source, title, url, data, as_of, *, identity='verified', kind='company_data'):
    # Values remain raw strings, including original units and reporting-period labels.
    row = record(title, url, '\n'.join(f'{k}: {v}' for k, v in data.items() if v not in ('', None)),
                 as_of=as_of, identity=identity, kind=kind, data=data)
    row.update({'source': source, 'provider': source, 'collected_at': AT})
    row['source_id'] = 'connector-' + source + '-' + hashlib.sha256((url + row['text']).encode()).hexdigest()[:16]
    row['tier'], row['tier_reason'] = grade(row, CUTOFF, 'primary')
    return row

def reporting_date(row, year, report):
    value = str(row.get('stlm_dt') or '').strip().replace('.', '-').replace(' ', '')
    try:
        return date.fromisoformat(value).isoformat(), 'reported_settlement_date'
    except ValueError:
        month = {'11013': 3, '11012': 6, '11014': 9, '11011': 12}[report]
        return f'{year}-{month:02}-{calendar.monthrange(int(year), month)[1]}', 'requested_report_period_end'

async def company_bundle(client, company, profile, cohort_type):
    code = profile['corp_code']
    identity = {k: profile.get(k, '') for k in ('corp_code', 'bizr_no', 'jurir_no')}
    out = {'company': company, 'cohort_type': cohort_type, 'identity_verification': {
        'method': 'full_business_number_exact_match', 'endpoint': 'https://opendart.fss.or.kr/api/company.json',
        **identity, 'verified_at': AT}, 'records': [], 'errors': []}
    fields = ('corp_code','corp_name','corp_name_eng','stock_name','stock_code','corp_cls','jurir_no','bizr_no','adres','hm_url','induty_code','est_dt','acc_mt')
    data = {k: profile[k] for k in fields if k in profile}
    data['scope'] = 'legal_entity'
    data['source_date_status'] = 'not_provided_by_company_api'
    out['records'].append(normalize('dart_company', 'DART 기업개황',
        'https://opendart.fss.or.kr/api/company.json?corp_code=' + code, data, None))
    for year, report in PERIODS:
        for operation, source, extra in (
                ('empSttus', 'dart_staff', {}),
                ('fnlttSinglAcntAll', 'dart_financial', {'fs_div': 'CFS'}),
                ('fnlttSinglAcntAll', 'dart_financial', {'fs_div': 'OFS'})):
            label = f'dart_{code}_{operation}_{year}_{report}_{extra.get("fs_div", "staff")}'
            payload = await dart(client, operation, {'corp_code': code, 'bsns_year': year, 'reprt_code': report, **extra}, label)
            if payload.get('status') != '000':
                out['errors'].append({'source': source, 'year': year, 'report': report, **extra, 'status': payload.get('status')})
                continue
            for index, row in enumerate(payload.get('list', [])):
                receipt = str(row.get('rcept_no') or '')
                if row.get('corp_code') != code or not re.fullmatch(r'\d{14}', receipt) or receipt[:8] > CUTOFF.strftime('%Y%m%d'):
                    out['errors'].append({'source': source, 'status': 'invalid_entity_or_receipt', 'row_index': index})
                    continue
                # Direct fields plus independently checked registry IDs; no CEO or individual salary details.
                allowed = ('rcept_no','corp_code','corp_name','corp_cls','bsns_year','reprt_code','fo_bbm','sexdstn',
                           'rgllbr_co','rgllbr_abacpt_labrr_co','cnttk_co','cnttk_abacpt_labrr_co','sm','stlm_dt',
                           'sj_div','sj_nm','account_id','account_nm','account_detail','thstrm_nm','thstrm_amount',
                           'thstrm_add_amount','frmtrm_nm','frmtrm_amount','frmtrm_q_nm','frmtrm_q_amount',
                           'frmtrm_add_amount','bfefrmtrm_nm','bfefrmtrm_amount','ord','currency')
                data = {k: row[k] for k in allowed if k in row and isinstance(row[k], (str, int, float, bool, type(None)))}
                as_of, date_basis = reporting_date(row, year, report)
                concept = str(data.pop('account_id', '') or '')
                if re.fullmatch(r'(?:ifrs-full|dart)_[A-Za-z0-9_]+', concept) or concept == '-표준계정코드 미사용-':
                    data['financial_concept_id'] = concept
                data.update(identity)
                data.update({'bsns_year': year, 'reprt_code': report, 'scope': 'legal_entity_workforce' if source == 'dart_staff' else ('consolidated' if extra['fs_div'] == 'CFS' else 'separate'),
                             'period_end_basis': date_basis, 'published_at': f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}', 'source_row_index': index})
                data.update(extra)
                if source == 'dart_staff':
                    data['aggregation_rule'] = 'sex_division_subtotals_do_not_sum_overlapping_total_rows'
                out['records'].append(normalize(source, 'DART 직원 현황' if source == 'dart_staff' else 'DART 재무제표',
                    'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + receipt, data, as_of))
    return out

async def main():
    cohort = json.loads(COHORT.read_text())
    if not isinstance(cohort, list) or any(not isinstance(c, dict) for c in cohort):
        raise ValueError('Cohort must be a JSON array of company objects')
    ix = defaultdict(dict)
    for el in ET.parse(INDEX).getroot():
        row = {node.tag: node.text for node in el}
        for field in ('corp_name', 'corp_eng_name'):
            name = canonical_company_name(row.get(field))
            if name:
                ix[name][row['corp_code']] = row
    candidates = {}
    audit = []
    for company in cohort:
        found = {code: row for name in (company.get('name'), company.get('nameEn'))
                 for code, row in ix.get(canonical_company_name(name), {}).items()}
        entry = {'company': company, 'candidate_codes': sorted(found)}
        if not re.fullmatch(r'\d{10}', str(company.get('bizNo') or '')):
            entry['status'] = 'missing_full_business_number'
        elif not found:
            entry['status'] = 'no_exact_name_in_cached_dart_index'
        else:
            entry['status'] = 'pending_company_verification'
            candidates.update(found)
        audit.append(entry)
    async with httpx.AsyncClient(timeout=25, follow_redirects=False, headers={'User-Agent': 'Digest-reviewed-public-data/1.0'}) as client:
        profiles = await asyncio.gather(*(dart(client, 'company', {'corp_code': code}, 'dart_company_' + code) for code in sorted(candidates)))
        profile_map = dict(zip(sorted(candidates), profiles))
        matched = []
        for entry in audit:
            if entry['status'] != 'pending_company_verification':
                continue
            valid = [profile_map[code] for code in entry['candidate_codes']
                     if profile_map[code].get('status') == '000'
                     and profile_map[code].get('bizr_no') == entry['company']['bizNo']
                     and re.fullmatch(r'\d{13}', str(profile_map[code].get('jurir_no') or ''))]
            if len(valid) == 1:
                entry['status'] = 'verified_full_business_number'
                entry['dart_corp_code'] = valid[0]['corp_code']
                matched.append((entry['company'], valid[0]))
            else:
                entry['status'] = 'no_exact_business_number_match' if not valid else 'ambiguous_business_number_match'
        save('company-identity-audit.json', audit)
        print('identity', dict(Counter(x['status'] for x in audit)), flush=True)
        # Three workers mean at most three in-flight HTTP requests throughout.
        queue = asyncio.Queue()
        for pair in matched:
            queue.put_nowait(pair)
        bundles = []
        async def worker():
            while not queue.empty():
                company, profile = queue.get_nowait()
                bundle = await company_bundle(client, company, profile, 'registered')
                bundles.append(bundle)
                save('dart-bundles.json', bundles)
                print('collected', len(bundles), 'records', sum(len(x['records']) for x in bundles), flush=True)
                queue.task_done()
        await asyncio.gather(*(worker() for _ in range(3)))
        ecos = await get(client, 'https://ecos.bok.or.kr/api/KeyStatisticList/sample/json/kr/1/10/', {}, 'ecos_key_statistics_sample')
        stats = []
        for index, row in enumerate(ecos.get('KeyStatisticList', {}).get('row', [])):
            data = {k: v for k, v in row.items() if isinstance(v, (str, int, float, bool, type(None)))}
            data.update({'scope': 'industry', 'industry_key': 'industry:macro:kr', 'source_row_index': index})
            stats.append(normalize('ecos', '한국은행 ECOS 주요통계', 'https://ecos.bok.or.kr/', data,
                row.get('TIME') or row.get('CYCLE'), identity='industry', kind='industry_statistics'))
        save('ecos-records.json', stats)
    save('request-audit.json', REQUESTS)
    save('collection-summary.json', {'collected_at': AT, 'cutoff': CUTOFF.isoformat(), 'registered_cohort': len(cohort),
        'identity_status_counts': dict(Counter(x['status'] for x in audit)), 'matched_companies': len(matched),
        'dart_records': sum(len(x['records']) for x in bundles), 'ecos_records': len(stats), 'requests': len(REQUESTS), 'quota_stop': STOP,
        'source_counts': dict(Counter(r['source'] for b in bundles for r in b['records'])),
        'provider_status_counts': dict(Counter(str(r.get('provider_status')) for r in REQUESTS))})
    print(json.dumps(json.loads((ROOT / 'collection-summary.json').read_text()), ensure_ascii=False), flush=True)

def cli():
    global ROOT, RAW, CUTOFF, AT, KEY, INDEX, COHORT, PERIODS, MAX_REQUESTS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cohort', type=Path, required=True, help='JSON array with name, nameEn and full bizNo')
    parser.add_argument('--dart-index', type=Path, required=True, help='Existing official CORPCODE.xml; no archive download')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--cutoff', type=date.fromisoformat, required=True)
    parser.add_argument('--period', action='append', required=True, metavar='YEAR:QUARTER')
    parser.add_argument('--dart-key-file', type=Path, help='Optional; otherwise API_K_DART or API_K_DART_FILE')
    parser.add_argument('--max-requests', type=int, default=500)
    args = parser.parse_args()
    if not 1 <= args.max_requests <= 500:
        parser.error('--max-requests must be 1..500')
    periods = []
    for period in args.period:
        try:
            year, quarter = map(int, period.split(':'))
            if not 2015 <= year <= args.cutoff.year or quarter not in (1, 2, 3, 4):
                raise ValueError
            month = quarter * 3
            if date(year, month, calendar.monthrange(year, month)[1]) > args.cutoff:
                raise ValueError
            periods.append((str(year), {1:'11013',2:'11012',3:'11014',4:'11011'}[quarter]))
        except ValueError:
            parser.error('Invalid or future --period: ' + period)
    if args.dart_key_file:
        os.environ['API_K_DART_FILE'] = str(args.dart_key_file)
    KEY = secret_for_env('API_K_DART')
    if not KEY:
        parser.error('DART credential unavailable')
    ROOT, INDEX, COHORT, CUTOFF = args.output_dir, args.dart_index, args.cohort, args.cutoff
    PERIODS, MAX_REQUESTS = list(dict.fromkeys(periods)), args.max_requests
    AT = datetime.now(timezone.utc).isoformat()
    ROOT.mkdir(parents=True, exist_ok=True)
    RAW = ROOT / 'raw-private'
    RAW.mkdir(exist_ok=True, mode=0o700)
    os.chmod(RAW, 0o700)
    asyncio.run(main())


if __name__ == '__main__':
    cli()
