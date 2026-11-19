"""Public document registry: type, immutable bytes, physical pages and evidence."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from importlib.metadata import version

from .publication import atomic_write

async def structured_parse(path):
    """Extract text and table coordinates with the public pdfplumber package."""
    output = path.with_suffix('.pdfplumber-' + version('pdfplumber') + '.json')
    if output.exists(): return json.loads(output.read_text())
    code = r'''import json,sys
try:
 import resource
 resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
 resource.setrlimit(resource.RLIMIT_CPU,(45,45))
except ImportError:
 pass
import pdfplumber
texts=[];tables=[];text_size=0;table_size=0
with pdfplumber.open(sys.argv[1]) as pdf:
 for number,page in enumerate(pdf.pages[:80],1):
  text=(page.extract_text() or '')[:12000]
  texts.append(text);text_size+=len(text)
  for table in page.find_tables()[:20]:
   rows=[[(cell or '')[:512] for cell in row[:30]] for row in table.extract()[:80]]
   value={'page':number,'bounding_box':list(table.bbox),'rows':rows}
   table_size+=len(json.dumps(value))
   if table_size>200000:break
   tables.append(value)
  if text_size>=160000 or table_size>200000:break
print(json.dumps({'engine_used':'pdfplumber','markdown':'\n'.join(texts),'tables':tables,
                  'raw_json':{'pages_processed':len(texts)}},ensure_ascii=False))
'''
    process = await asyncio.create_subprocess_exec(sys.executable,"-c",code,str(path),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        data,_ = await asyncio.wait_for(process.communicate(),60)
        if process.returncode != 0: return {"engine_used":"unavailable","markdown":"","tables":[],"raw_json":None}
        result=json.loads(data)
        atomic_write(output,data)
        return result
    except (ValueError,asyncio.TimeoutError):
        return {"engine_used":"unavailable","markdown":"","tables":[],"raw_json":None}
    finally:
        if process.returncode is None:
            process.kill();await process.communicate()


def document_kind(title, url, context=""):
    label = title + " " + url
    if re.search(r"증권사|리서치|기업분석|analyst|equity.?research", title, re.I): return "analyst_report"
    if re.search(r"회사소개서|기업소개서|company.?profile|corporate.?brochure", label, re.I): return "company_brochure"
    if re.search(r"실적\s*발표|사업\s*보고|분기\s*보고|반기\s*보고|기업\s*설명회|earnings|annual.report|investor|\bIR(?:자료|북|book|\b)", label, re.I): return "issuer_ir_pdf"
    return "product_document"


async def pdf_pages(body):
    code = '''import io,json,sys
try:
 import resource
 resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
 resource.setrlimit(resource.RLIMIT_CPU,(10,10))
except ImportError:
 pass
from pypdf import PdfReader
reader=PdfReader(io.BytesIO(sys.stdin.buffer.read()),strict=False)
pages=[];total=0
for i,page in enumerate(reader.pages[:80],1):
 text=(page.extract_text() or '')[:12000]
 pages.append({'page_no':i,'text':text});total+=len(text)
 if total>=160000:break
sys.stdout.write(json.dumps(pages,ensure_ascii=False))
'''
    process = await asyncio.create_subprocess_exec(sys.executable,"-c",code,stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        output,_ = await asyncio.wait_for(process.communicate(body),12)
        return json.loads(output) if process.returncode == 0 else []
    except (ValueError, asyncio.TimeoutError):
        return []
    finally:
        if process.returncode is None:
            process.kill();await process.communicate()


async def register_pdf(body, candidate, resolved):
    digest = hashlib.sha256(body).hexdigest()
    root = Path(os.getenv("DIGEST_DOCUMENT_DIR","outputs/documents"))
    path = root / (digest+".pdf")
    if not path.exists(): atomic_write(path,body)
    structured = await structured_parse(path)
    pages = await pdf_pages(body)
    readable = sum(len(re.sub(r"[^가-힣A-Za-z0-9]","",page["text"]))>=40 for page in pages)
    needs_ocr = bool(pages) and readable < len(pages)*.5
    kind = candidate.get("kind") or document_kind(candidate["title"],resolved,candidate.get("context",""))
    return {"document_id":digest,"content_sha256":digest,"document_kind":kind,
        "title":candidate["title"],"download_url":resolved,"parent_url":candidate.get("parent_url",candidate["source_url"]),
        "anchor_text":candidate["title"],"discovery_method":candidate.get("discovery_method","official_page_link"),
        "file_path":str(path),"media_type":"application/pdf","retrieved_at":datetime.now(timezone.utc).isoformat(),
        "state":"PARSED_PARTIAL_NEEDS_OCR" if needs_ocr else "FOUND_VERIFIED" if any(p["text"].strip() for p in pages) or structured.get("markdown") or structured.get("tables") else "FETCHED_PARSE_FAILED",
        "text_coverage":{"physical_pages":len(pages),"readable_pages":readable,"requires_ocr":needs_ocr},
        "structured_parse_status":"ok" if structured.get("raw_json") is not None else "fallback" if structured.get("markdown") else "failed",
        "publisher_verification":"official_site_hosted_not_authorship_proof","pages":pages,
        "parser":{"source":"pdfplumber+pypdf","pdfplumber_version":version("pdfplumber"),"engine":structured.get("engine_used"),"pypdf_version":version("pypdf")},
        "structured":structured}
