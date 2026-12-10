import argparse
import logging
import os
import signal
import threading
from pathlib import Path

from .server import ApiServer
from .service import ModemService
from .store import Store

DEFAULT_DB = Path.home() / "Library" / "Application Support" / "zte-modem" / "messages.db"


def main():
    p = argparse.ArgumentParser(prog="zte-modem", description="Headless service + web UI for a ZTE USB modem")
    p.add_argument("--host", default="127.0.0.1", help="listen address (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--token", default=os.environ.get("ZTE_MODEM_TOKEN"), help="bearer token for the API (env ZTE_MODEM_TOKEN)")
    p.add_argument("--db", default=str(DEFAULT_DB), help=f"SQLite message store (default {DEFAULT_DB})")
    p.add_argument("--iface", type=int, default=None, help="USB interface of the AT port (default: auto-detect)")
    p.add_argument("--webhook", default=os.environ.get("ZTE_MODEM_WEBHOOK"), help="POST incoming SMS as JSON to this URL")
    p.add_argument("--delete-from-sim", action="store_true", help="delete messages from the SIM once stored locally")
    p.add_argument("--poll", type=int, default=15, help="status refresh interval in seconds")
    p.add_argument("--storage-dir", default=None, help="for testing: serve this folder in the Storage tab instead of the memory card")
    p.add_argument("--log-level", default="INFO")
    args = p.parse_args()

    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.token:
        p.error("--token is required when listening on a non-loopback address")

    store = Store(args.db)
    service = ModemService(store, iface=args.iface, webhook=args.webhook, delete_from_sim=args.delete_from_sim, poll_interval=args.poll)
    server = ApiServer((args.host, args.port), service, store, token=args.token, storage_dir=args.storage_dir)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())

    service.start()
    logging.getLogger("zte").info("web UI and API on http://%s:%d", "localhost" if args.host == "127.0.0.1" else args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()  # free the port first so a restart can bind immediately
        service.stop()


if __name__ == "__main__":
    main()
