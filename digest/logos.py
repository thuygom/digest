"""Acquire the official brand logo (never a favicon) before slow content work."""
import asyncio
import base64
import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

TYPES = {'image/svg+xml','image/png','image/jpeg','image/webp','image/gif'}
# Client/partner/project grids also label their images "logo"; their ancestors say whose logos they are.
THIRD_PARTY = re.compile(r'client|partner|customer|reference|portfolio|project|sponsor|award|certif|family|고객|협력|파트너|프로젝트', re.I)
BRANDING = re.compile(r'logo|brand|\bci\b', re.I)
CSS_URL = re.compile(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)')


def light_svg(body):
    """True when most drawn shapes are near-white: a logo for dark headers, invisible on the white report."""
    text = body.decode('utf-8', 'ignore') if isinstance(body, bytes) else str(body)
    def light(color):
        color = color.strip().lower()
        if color in {'white', '#fff', '#ffffff'}:
            return True
        match = re.fullmatch(r'#([0-9a-f]{6})', color)
        return bool(match) and all(int(match[1][i:i + 2], 16) >= 0xe6 for i in (0, 2, 4))
    classes = {name: light(color) for name, color in re.findall(r'\.([\w-]+)\s*\{[^}]*?fill\s*:\s*([^;}]+)', text)}
    shapes = re.findall(r'<(?:path|rect|circle|ellipse|polygon|polyline|text)\b[^>]*>', text)
    marks = []
    for shape in shapes:
        fill = re.search(r'fill\s*[=:]\s*["\']?([#\w]+)', shape)
        names = re.search(r'class=["\']([^"\']+)', shape)
        if fill and fill.group(1).lower() != 'none':
            marks.append(light(fill.group(1)))
        elif names and any(name in classes for name in names.group(1).split()):
            marks.append(any(classes.get(name) for name in names.group(1).split()))
    return bool(marks) and sum(marks) * 2 > len(marks)


def third_party(img):
    if THIRD_PARTY.search(str(img.get('alt', ''))):
        return True
    for parent in list(img.parents)[:8]:
        label = ' '.join([' '.join(parent.get('class') or []), str(parent.get('id') or '')]) if hasattr(parent, 'get') else ''
        if THIRD_PARTY.search(label):
            return True
    return False


def branding_classes(soup):
    """Class names of image-less branding elements in the header or h1 (logo drawn by CSS)."""
    names = []
    for scope in soup.find_all(['header', 'h1'])[:4]:
        for element in [scope, *scope.find_all(True)][:200]:
            classes = element.get('class') or []
            if element.find('img') or element.find('svg') or not any(BRANDING.search(name) for name in classes):
                continue
            names.extend(name for name in classes if BRANDING.search(name) and name not in names)
    return names[:4]


def css_backgrounds(css, names):
    """Default background image for each class: the shortest selector ending in that class wins over state variants."""
    found = []
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
        match = CSS_URL.search(body) if 'background' in body else None
        if not match or match.group(1).startswith('data:'):
            continue
        for selector in selectors.split(','):
            selector = ' '.join(selector.split())
            for name in names:
                if re.search(r'\.' + re.escape(name) + r'$', selector):
                    found.append((len(selector), match.group(1)))
    return [url for _, url in sorted(found)][:2]


async def css_brand_candidates(web, soup, page_url):
    """Same-site stylesheets that paint the header logo as a background image."""
    from .sources import MAX_TEXT, same_site
    names = branding_classes(soup)
    if not names:
        return []
    sheets = [urljoin(page_url, link['href']) for link in soup.find_all('link', href=True)
              if 'stylesheet' in (link.get('rel') or [])]
    # Site stylesheets first; plugin, font and icon bundles rarely paint the brand.
    vendor = re.compile(r'plugin|vendor|lib/|slick|swiper|bootstrap|jquery|font|icon|animate|aos', re.I)
    ordered = sorted((url for url in sheets if same_site(url, page_url)), key=lambda url: bool(vendor.search(url)))
    result = []
    for sheet in ordered[:4]:
        try:
            resolved, status, headers, body = await asyncio.wait_for(web.fetch(sheet, limit=MAX_TEXT), 10)
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
            continue
        if status != 200 or not body:
            continue
        for rank, url in enumerate(css_backgrounds(body.decode('utf-8', 'ignore'), names)):
            result.append((90 - rank, urljoin(resolved, url), 'header_brand_css'))
        if result:
            break
    return result


def candidates(soup, page_url):
    result=[]
    for script in soup.find_all('script',type='application/ld+json'):
        import json
        try: value=json.loads(script.string or script.get_text())
        except (ValueError,TypeError): continue
        def visit(node):
            if isinstance(node,dict):
                types=node.get('@type',[]);types=[types] if isinstance(types,str) else types
                if isinstance(types,list) and any(t in {'Organization','Corporation','LocalBusiness'} for t in types if isinstance(t,str)):
                    logo=node.get('logo');logo=logo.get('url') or logo.get('contentUrl') if isinstance(logo,dict) else logo
                    if isinstance(logo,str):result.append((100,urljoin(page_url,logo),'organization_schema'))
                for child in node.values():visit(child)
            elif isinstance(node,list):
                for child in node:visit(child)
        visit(value)
    for img in soup.find_all('img'):
        label=' '.join([str(img.get(k,'')) for k in ('src','data-src','alt','id','class')])
        if re.search(r'partner|customer|facebook|youtube|instagram|고객|협력',label,re.I) or third_party(img):continue
        if re.search(r'logo|로고|\bci\b',label,re.I):
            src=next((v for v in (img.get('src'),img.get('data-src'),(img.get('srcset') or '').split(' ')[0]) if v and not v.startswith('data:')),None)
            if src and not src.startswith('data:'):
                result.append((80 if img.find_parent(['header','h1']) else 60,urljoin(page_url,src),'official_brand_image'))
    # Browser tab icons (favicons) are never used: too small to stand for the company.
    return result


async def acquire(web, items, page_url, result):
    from .sources import MAX_TEXT,stable_link
    if result.get('logo'):return
    attempted=result.setdefault('logo_collection',{}).setdefault('attempted_urls',[])
    for _,url,method in sorted(set(items),reverse=True)[:4]:
        if url in attempted or len(attempted)>=12:continue
        attempted.append(url)
        try:
            resolved,status,headers,body=await asyncio.wait_for(web.fetch(url,limit=2*MAX_TEXT),6)
            mime=headers.get('content-type','').split(';')[0].lower()
            if mime == 'image/svg+xml' and light_svg(body or b''):
                result['logo_collection'].setdefault('skipped_light_svg',[]).append(resolved); continue
            if status==200 and stable_link(resolved) and mime in TYPES and body and len(body)<=2*MAX_TEXT:
                result['logo']={'image_url':resolved,'source_url':page_url,'method':method,
                    'data_url':'data:'+mime+';base64,'+base64.b64encode(body).decode()}
                result['logo_collection']['status']='acquired';return
        except (httpx.HTTPError,asyncio.TimeoutError,ValueError,OSError):continue


def store_keys(company):
    """The store's keys for this company, most specific first."""
    from .sources import homepage,host
    keys=[]
    biz=re.sub(r'\D','',str(company.get('bizNo') or ''))
    if len(biz)==10:keys.append('biz:'+biz)
    site=homepage(company.get('homepage'))
    if site and host(site):keys.append('host:'+host(site))
    name=re.sub(r'\s+|\(주\)|㈜|주식회사|\(유\)|유한회사','',str(company.get('name') or '')).casefold()
    if name:keys.append('name:'+name)
    return keys


def stored_logo(company):
    """A logo a separate collector already stored (websearchagent.company_logo, six-month rows), or None.
    Only unexpired 'ready' rows count; anything else falls back to Digest's own collection."""
    from .support import database_url
    from .sources import homepage,host
    keys=store_keys(company)
    if not keys or not database_url():return None
    site=host(homepage(company.get('homepage'))) if company.get('homepage') else ''
    sites=[f'{s}://{w}{site}/' for s in ('https','http') for w in ('','www.')] if site else []
    import psycopg
    try:
        with psycopg.connect(database_url(),connect_timeout=3,options='-c statement_timeout=3000') as conn:
            rows=conn.execute("""SELECT logo_key,logo_image_url,logo_data_url,logo_source_url,logo_method,homepage
                FROM websearchagent.company_logo WHERE (logo_key=ANY(%s) OR homepage=ANY(%s)) AND status='ready'
                AND expires_at>now() AND logo_data_url IS NOT NULL""",(keys,sites)).fetchall()
    except Exception:
        return None
    # A row under one of our keys first (biz > host > name), then one whose stored homepage is ours.
    row=min(rows,key=lambda r:keys.index(r[0]) if r[0] in keys else len(keys),default=None)
    if row is None:return None
    return {'image_url':row[1],'data_url':row[2],'source_url':row[3],'method':row[4],'store_key':row[0].split(':')[0],
            'store_homepage':row[5]}


async def collect_logo(company,result):
    from .sources import homepage,OfficialWeb,MAX_HTML,MAX_TEXT,same_site
    stored=await asyncio.to_thread(stored_logo,company)
    if stored:
        result['logo']={k:stored[k] for k in ('image_url','data_url','source_url','method')}
        result['logo_collection']={'status':'acquired','source':'logo_store','store_key':stored['store_key']}
        return
    site=homepage(company.get('homepage'))
    if not site:return
    result.setdefault('logo_collection',{})['status']='searching'
    async with httpx.AsyncClient(timeout=8,follow_redirects=False,trust_env=False) as client:
        web=OfficialWeb(client)
        try:
            page,status,headers,body=await web.fetch(site,site=site)
            if status in {403,429,503}:
                result['logo_collection']['status']='blocked';return
            if status==200 and len(body)<=MAX_HTML and 'html' in headers.get('content-type',''):
                soup=BeautifulSoup(body,'html.parser')
                await acquire(web,candidates(soup,page)+await css_brand_candidates(web,soup,page),page,result)
        except (httpx.HTTPError,asyncio.TimeoutError,ValueError,OSError):pass
        if result.get('logo'):return
        try:
            from .browser import capture_brand
            value=await capture_brand(site)
            if same_site(value.get('url',''),site) and value.get('status_code',200) not in {403,429,503}:
                for item in value.get('brand_assets',[])[:3]:
                    data=item.get('data_url','')
                    if not data.startswith('data:image/png;base64,'):continue
                    body=base64.b64decode(data.split(',',1)[1],validate=True)
                    if not body.startswith(b'\x89PNG\r\n\x1a\n') or len(body)>2*MAX_TEXT:continue
                    result['logo']={'image_url':None,'data_url':data,'source_url':value['url'],
                        'method':item.get('method','browser_brand_capture')}
                    result['logo_collection']['status']='acquired';return
        except (httpx.HTTPError,asyncio.TimeoutError,ValueError,OSError):pass
    result['logo_collection']['status']='not_found'
