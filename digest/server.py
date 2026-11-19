"""Independent internal HTTP provider. News consumers only use the cache route."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from urllib.parse import parse_qs, urlsplit

from . import isolate
from .report import ENDPOINT, SCHEMA_VERSION, DigestError, complete_digest, lookup_news_profile
from .support import secret_for_env
from .publication import INSIGHT_CSP_EXTRA, REPORT_CSP, read_public_file
from .public import public_result

CACHE_ENDPOINT = "/v1/cache/company"
MAX_BODY = 65536
_LOG = logging.getLogger(__name__)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, token):
        if not token:
            raise ValueError("DIGEST_API_TOKEN or DIGEST_API_TOKEN_FILE is required")
        self.api_token = token
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send_json(self, value, status=200):
        from .storage import json_response_body
        try:
            body = json_response_body(value)
        except (ValueError,TypeError):
            status = 500
            body = b'{"error":{"code":"INVALID_RESPONSE","message":"Invalid JSON response payload"}}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def error(self, code, message, status):
        self.send_json({"error": {"code": code, "message": message}}, status)

    def authorized(self) -> bool:
        authorization = self.headers.get("Authorization", "")
        return hmac.compare_digest(authorization.encode(), ("Bearer " + self.server.api_token).encode())

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/health":
            self.send_json({"ok": True, "service": "digest", "schema_version": SCHEMA_VERSION})
        else:
            try:
                body, media_type = read_public_file(self.path)
            except (OSError, ValueError):
                self.error("NOT_FOUND", "리포트를 찾을 수 없습니다.", 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(body)))
            cache = ("no-store" if media_type.startswith("text/html")
                     else "public, max-age=31536000, immutable" if media_type == "font/woff2" else "public, max-age=300")
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", REPORT_CSP + (INSIGHT_CSP_EXTRA if "_insight_" in self.path else ""))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        if not self.authorized():
            self.error("UNAUTHORIZED", "서비스 인증이 필요합니다.", 401)
            return
        path = urlsplit(self.path).path
        if path not in {ENDPOINT, CACHE_ENDPOINT}:
            self.error("NOT_FOUND", "경로를 확인하십시오.", 404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > MAX_BODY:
                self.error("INVALID_REQUEST", "JSON 본문은 1~65536바이트여야 합니다.", 400 if size <= 0 else 413)
                return
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("object required")
        except (ValueError, UnicodeError, OSError):
            self.error("INVALID_REQUEST", "올바른 JSON 객체가 필요합니다.", 400)
            return
        try:
            with isolate.in_flight():
                if path == CACHE_ENDPOINT:
                    self.send_json({"profile": public_result(lookup_news_profile(payload))})
                # Heavy work runs in a fresh child process per request (isolate.py) so its memory leaves with it.
                else:
                    # Article bodies and article quotes stay internal.
                    self.send_json(public_result(isolate.call("digest.report:complete_digest", payload, local=complete_digest)))
        except DigestError as exc:
            self.error(exc.code, str(exc), exc.status)
        except Exception as exc:
            _LOG.error("Request failed (%s)", type(exc).__name__)
            self.error("DIGEST_UNAVAILABLE", "기업 리포트 처리에 실패했습니다.", 503)

    def log_message(self, format, *args):
        # Paths, credentials and request bodies never enter the access log.
        _LOG.info("HTTP request complete")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server = Server((os.getenv("DIGEST_HOST", "127.0.0.1"), int(os.getenv("DIGEST_PORT", "9104"))),
                    secret_for_env("DIGEST_API_TOKEN"))
    isolate.start_recycle_guard(server.shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
