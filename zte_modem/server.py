"""HTTP API and web UI.

Security: by default it listens on 127.0.0.1 only. Because a web page in your browser could otherwise
POST to localhost (e.g. to send paid SMS), API requests must carry Content-Type: application/json
(which forces a CORS preflight we never approve), a cross-site Origin is refused, and the Host header
is checked to block DNS rebinding. Listening on other addresses requires a bearer token.
"""
import errno
import hmac
import json
import logging
import re
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import usb.core

from .at import ATTimeout, ModemGone
from .service import ModemError, ServiceUnavailable
from .storage import CardStorage, StorageUnavailable

log = logging.getLogger("zte.http")
UI_FILE = Path(__file__).with_name("ui.html")
PREVIEW_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
                 ".webp": "image/webp", ".bmp": "image/bmp"}  # never SVG/HTML: they could run script here
OS_ERRORS = {errno.EROFS: "the card is read-only (check the lock switch on the card or adapter)",
             errno.ENOSPC: "not enough free space on the card", errno.EACCES: "permission denied",
             errno.ENOTEMPTY: "the folder isn't empty"}


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, service, store, token=None, storage_dir=None):
        super().__init__(addr, Handler)
        self.service, self.store, self.token = service, store, token
        self.storage = CardStorage(storage_dir)
        host, port = addr
        self.loopback = host in ("127.0.0.1", "localhost", "::1")
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}


class Handler(BaseHTTPRequestHandler):
    server_version = "zte-modem/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.debug("%s " + fmt, self.client_address[0], *args)

    # ------------------------------------------------------------ helpers
    def _send(self, code, payload=None, body=None, ctype="application/json; charset=utf-8"):
        if body is None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            log.debug("client went away before the response was sent")

    def _send_file(self, path, size, name, preview=False):
        ext = Path(name).suffix.lower()
        ctype = PREVIEW_TYPES.get(ext) if preview else None
        ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", name) or "download"
        disposition = "inline" if ctype else "attachment"
        try:
            with open(path, "rb") as f:
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
                self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; img-src 'self'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 256 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            log.debug("download cancelled by the client")

    def _error(self, code, message):
        self._send(code, {"error": message})

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64 * 1024:
            raise ValueError("request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _host_ok(self):
        if not self.server.loopback:
            return True  # token-protected
        return (self.headers.get("Host") or "") in self.server.allowed_hosts

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return urlparse(origin).netloc == self.headers.get("Host")

    def _authorized(self, query=None):
        token = self.server.token
        if not token:
            return True
        auth = self.headers.get("Authorization", "")
        given = auth[7:] if auth.startswith("Bearer ") else self.headers.get("X-Token", "")
        if not given and query and urlparse(self.path).path == "/api/storage/download":
            given = (query.get("token") or [""])[0]  # plain links (downloads) can't send a header
        return hmac.compare_digest(given.encode(), token.encode())

    # ------------------------------------------------------------ routing
    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method):
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        if not self._host_ok():
            return self._error(403, "unexpected Host header")
        if path == "/" and method == "GET":
            return self._send(200, body=UI_FILE.read_bytes(), ctype="text/html; charset=utf-8")
        if not path.startswith("/api/"):
            return self._error(404, "not found")
        if not self._origin_ok():
            return self._error(403, "cross-site request refused")
        query = parse_qs(url.query)
        if not self._authorized(query):
            return self._error(401, "missing or wrong token")
        ctype = self.headers.get("Content-Type") or ""
        if path == "/api/storage/upload":
            self.close_connection = True  # if the upload fails midway, don't parse the rest of the body as a request
            if method != "POST" or not ctype.startswith("application/octet-stream"):
                return self._error(415, "upload with POST and Content-Type: application/octet-stream")
        elif method in ("POST", "DELETE") and not ctype.startswith("application/json"):
            return self._error(415, "Content-Type must be application/json")
        try:
            self._route(method, path, query)
        except KeyError as e:
            self._error(404, f"not found: {e}")
        except (ValueError, json.JSONDecodeError) as e:
            self._error(400, str(e))
        except StorageUnavailable as e:
            self._error(503, str(e))
        except FileNotFoundError as e:
            self._error(404, str(e.strerror or e) if not e.args or isinstance(e.args[0], int) else str(e))
        except FileExistsError as e:
            self._error(409, str(e) if e.args and not isinstance(e.args[0], int) else "it already exists")
        except (ServiceUnavailable, ModemGone, usb.core.USBError) as e:
            self._error(503, f"modem unavailable: {e}")
        except ATTimeout as e:
            self._error(504, str(e))
        except ModemError as e:
            self._error(502, str(e))
        except OSError as e:
            self._error(500, OS_ERRORS.get(e.errno) or str(e))
        except Exception as e:
            log.exception("request failed")
            self._error(500, str(e))

    def _route(self, method, path, query):
        svc, store = self.server.service, self.server.store
        if method == "GET" and path == "/api/status":
            return self._send(200, svc.get_status())
        if method == "GET" and path == "/api/messages":
            direction = (query.get("direction") or [None])[0]
            if direction not in (None, "in", "out"):
                raise ValueError("direction must be 'in' or 'out'")
            limit = int((query.get("limit") or ["200"])[0])
            return self._send(200, {"messages": store.list_messages(direction, limit)})
        if method == "POST" and path == "/api/messages":
            body = self._json_body()
            msg = svc.send_sms(str(body.get("to", "")), str(body.get("text", "")))
            return self._send(201, {"message": msg})
        if method == "DELETE" and path.startswith("/api/messages/"):
            ids = svc.delete_message(int(path.rsplit("/", 1)[1]))
            return self._send(200, {"deleted": ids})
        if method == "POST" and path == "/api/messages/sync":
            return self._send(200, {"new": svc.sync_sms()})
        if method == "POST" and path == "/api/ussd":
            body = self._json_body()
            return self._send(200, svc.ussd(str(body.get("code", ""))))
        if method == "POST" and path == "/api/ussd/cancel":
            return self._send(200, svc.ussd_cancel())
        if method == "GET" and path == "/api/settings":
            return self._send(200, svc.get_settings())
        if method == "POST" and path == "/api/settings/apn":
            b = self._json_body()
            return self._send(200, svc.set_apn(str(b.get("apn", "")), str(b.get("type", "IP")), str(b.get("auth", "none")),
                                               str(b.get("username", "")), str(b.get("password", ""))))
        if method == "POST" and path == "/api/settings/network-mode":
            return self._send(200, svc.set_network_mode(str(self._json_body().get("mode", ""))))
        if method == "POST" and path == "/api/settings/radio":
            return self._send(200, svc.set_radio(bool(self._json_body().get("on"))))
        if method == "POST" and path == "/api/settings/own-number":
            return self._send(200, svc.set_own_number(str(self._json_body().get("number", ""))))
        if method == "POST" and path == "/api/settings/smsc":
            return self._send(200, svc.set_smsc(str(self._json_body().get("number", ""))))
        if method == "POST" and path == "/api/settings/usb-mode":
            return self._send(200, svc.set_usb_mode(bool(self._json_body().get("cd_enabled"))))
        if method == "POST" and path == "/api/network/scan":
            return self._send(200, svc.scan_networks())
        if method == "POST" and path == "/api/network/select":
            b = self._json_body()
            return self._send(200, svc.select_operator(b.get("plmn"), b.get("act")))
        if method == "POST" and path == "/api/device/reboot":
            return self._send(202, svc.reboot())
        if method == "GET" and path == "/api/data":
            return self._send(200, svc.data.snapshot())
        if method == "POST" and path == "/api/data":
            on = self._json_body().get("on")
            if not isinstance(on, bool):
                raise ValueError('send {"on": true} or {"on": false}')
            return self._send(200, svc.set_mobile_data(on))
        if method == "POST" and path == "/api/data/test":
            return self._send(200, svc.test_data())
        if path.startswith("/api/storage"):
            return self._storage(method, path, query)
        if method == "POST" and path == "/api/at":
            body = self._json_body()
            return self._send(200, svc.raw_at(str(body.get("command", ""))))
        raise KeyError(f"{method} {path}")

    def _storage(self, method, path, query):
        st = self.server.storage
        q = lambda k, d="": (query.get(k) or [d])[0]  # noqa: E731
        if method == "GET" and path == "/api/storage":
            return self._send(200, st.info(fresh=q("fresh") == "1"))
        if method == "GET" and path == "/api/storage/files":
            return self._send(200, st.list(q("path", "/"), show_hidden=q("hidden") == "1"))
        if method == "GET" and path == "/api/storage/download":
            return self._send_file(*st.file_for_download(q("path")), preview=q("preview") == "1")
        if method == "POST" and path == "/api/storage/upload":
            length = self.headers.get("Content-Length")
            if length is None or not length.isdigit():
                raise ValueError("Content-Length is required")
            return self._send(201, st.upload(q("path", "/"), q("name"), self.rfile, int(length), overwrite=q("overwrite") == "1"))
        if method == "POST" and path == "/api/storage/mkdir":
            b = self._json_body()
            return self._send(201, st.mkdir(str(b.get("path", "/")), str(b.get("name", ""))))
        if method == "POST" and path == "/api/storage/rename":
            b = self._json_body()
            return self._send(200, st.rename(str(b.get("path", "")), str(b.get("name", ""))))
        if method == "DELETE" and path == "/api/storage/files":
            return self._send(200, st.delete(q("path")))
        if method == "POST" and path == "/api/storage/mount":
            return self._send(200, st.mount())
        if method == "POST" and path == "/api/storage/eject":
            return self._send(200, st.eject())
        raise KeyError(f"{method} {path}")
