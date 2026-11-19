#!/usr/bin/env python3
"""Generate one company's report; cache hits perform no collection or generation."""
import argparse
import json
import os
from pathlib import Path
import httpx
from .report import ENDPOINT
from .support import secret_for_env
from .publication import render_report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request",required=True,type=Path,help="JSON file containing accountId, companyId, company and report period")
    parser.add_argument("--url",default=f"http://127.0.0.1:{os.getenv('DIGEST_PORT','9104')}")
    parser.add_argument("--output",type=Path,help="Output basename; writes .json and .html")
    args=parser.parse_args()
    request=json.loads(args.request.read_text(encoding="utf-8"))
    if not isinstance(request,dict): parser.error("request must be a JSON object")
    token=secret_for_env('DIGEST_API_TOKEN')
    if not token: parser.error('DIGEST_API_TOKEN or DIGEST_API_TOKEN_FILE is required')
    # Keep CLI and HTTP work under the same generation lock and cache owner.
    with httpx.Client(timeout=httpx.Timeout(930,connect=5),trust_env=False) as client:
        response=client.post(args.url.rstrip('/')+ENDPOINT,json=request,headers={'Authorization':'Bearer '+token})
    if response.status_code!=200: raise SystemExit(f'Digest request failed (HTTP {response.status_code})')
    result=response.json()
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        from .publication import atomic_write
        atomic_write(args.output.with_suffix('.json'),json.dumps(result,ensure_ascii=False,indent=2).encode())
        atomic_write(args.output.with_suffix('.html'),render_report(result).encode())
        print(json.dumps({"status":result["status"],"is_deliverable":result["is_deliverable"],"cache":result["cache"],"output":str(args.output)},ensure_ascii=False))
    else:
        print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
