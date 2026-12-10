"""Mobile data over PPP.

The modem's data port (a second vendor USB interface) is dialled with ATD*99#, then bridged to a
pseudo-terminal, because pppd needs a tty and macOS has no driver that would give us one. pppd runs as
root through a narrow sudo helper (see ppp-helper/), which also makes ppp0 the Mac's primary connection.
DataLink keeps the link up when wanted, reconnects with backoff, and measures traffic on the interface.
"""
import collections
import logging
import os
import re
import select
import subprocess
import threading
import time
import tty

import usb.core
import usb.util

from . import transport
from .store import now_iso

log = logging.getLogger("zte.data")

HELPER = "/Library/PrivilegedHelperTools/zte-modem-ppp-helper"
INSTALL_HINT = "Run once in Terminal: sudo ./install-ppp-helper.sh (in the zte-modem folder)"
DIAL = "ATD*99#"
BACKOFF = (5, 10, 20, 40, 60)
SAMPLE_EVERY = 2.0
HISTORY = 90  # samples: 3 minutes at 2 s
_IP = r"(\d{1,3}(?:\.\d{1,3}){3})"


def helper_installed():
    if not os.path.exists(HELPER):
        return False
    try:
        return subprocess.run(["sudo", "-n", HELPER, "check"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def iface_counters(iface):
    """(rx_bytes, tx_bytes) of a network interface, from netstat."""
    out = subprocess.run(["netstat", "-ibn", "-I", iface], capture_output=True, text=True, timeout=5).stdout
    for line in out.splitlines()[1:]:
        cols = line.split()
        if cols and cols[0] == iface and "<Link" in line:
            return int(cols[-5]), int(cols[-2])  # ... Ibytes Opkts Oerrs Obytes Coll
    return None


def ppp_iface_for(local_ip):
    out = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout
    current = None
    for line in out.splitlines():
        if line and not line[0].isspace():
            current = line.split(":", 1)[0]
        elif current and current.startswith("ppp") and f"inet {local_ip} " in line + " ":
            return current
    return None


class DialError(Exception):
    pass


class DataLink:
    def __init__(self, service, store):
        self.svc, self.store = service, store
        self.want = bool(store.get_setting("data_wanted", False))
        self.state, self.message = "off", ""
        self.helper_ok = None
        self.info = {}
        self.connected_since = None
        self.down_since = now_iso()
        self.session = {"rx": 0, "tx": 0}
        self.rate = {"rx": 0.0, "tx": 0.0}
        self.history = collections.deque(maxlen=HISTORY)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._proc = self._port = None
        self._fds = ()
        self._bridge_stop = threading.Event()
        self._bridge = []
        self._end_lock = threading.Lock()
        self._sid = 0  # session number: a sampler stops as soon as its session is over
        self._thread = threading.Thread(target=self._loop, name="data-link", daemon=True)

    # ------------------------------------------------------------ public
    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._end_session()
        self._thread.join(timeout=15)

    def set_wanted(self, on):
        self.want = bool(on)
        self.store.set_setting("data_wanted", self.want)
        log.info("mobile data %s", "on (kept connected)" if on else "off")
        if not on:
            self._end_session()
        self._wake.set()
        return self.snapshot()

    @property
    def active(self):
        return self.state not in ("off", "needs_setup", "waiting")

    def holds(self, dev):
        port = self._port
        return port is not None and port.dev is dev

    @property
    def iface_in_use(self):
        port = self._port
        return port.iface if port is not None else None

    def snapshot(self, history=True):
        with self._lock:
            snap = {
                "state": self.state, "message": self.message, "wanted": self.want,
                "helper_installed": self.helper_ok, "setup_hint": None if self.helper_ok else INSTALL_HINT,
                "iface": self.info.get("iface"), "ip": self.info.get("local"), "peer": self.info.get("remote"),
                "dns": self.info.get("dns", []), "connected_since": self.connected_since, "down_since": self.down_since,
                "session": dict(self.session), "rate": dict(self.rate), "usage": self.store.usage_summary(),
            }
            if history:
                snap["history"] = list(self.history)
            return snap

    # ------------------------------------------------------------ supervisor
    def _set(self, state, message=""):
        with self._lock:
            if (state, message) != (self.state, self.message):
                log.info("data: %s %s", state, message)
            was_up = self.state == "connected"
            self.state, self.message = state, message
            if state == "connected" and not was_up:
                self.connected_since, self.down_since = now_iso(), None
            elif state != "connected" and was_up:
                self.connected_since, self.down_since = None, now_iso()

    def _loop(self):
        attempt = 0
        while not self._stop.is_set():
            if not self.want:
                if self.helper_ok is None or (not self.helper_ok and os.path.exists(HELPER)):
                    self.helper_ok = helper_installed()  # so the UI can show the setup step up front
                self._set("off")
                self._wake.wait(5)
                self._wake.clear()
                continue
            self.helper_ok = helper_installed()
            if not self.helper_ok:
                self._set("needs_setup", INSTALL_HINT)
                self._wake.wait(10)
                self._wake.clear()
                continue
            target = self.svc.data_device()
            if target is None:
                self._set("waiting", "Waiting for the modem")
                self._wake.wait(3)
                self._wake.clear()
                continue
            started, error = time.monotonic(), None
            try:
                self._session(*target)
            except Exception as e:
                error = str(e) or e.__class__.__name__
                log.warning("data session ended: %s", error)
            finally:
                self._end_session()
            if self._stop.is_set() or not self.want:
                continue
            attempt = 0 if time.monotonic() - started > 120 else attempt + 1
            delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            self._set("reconnecting", f"{error or 'Link dropped'}; retrying in {delay}s")
            self._wake.wait(delay)
            self._wake.clear()

    # ------------------------------------------------------------ one session
    def _session(self, dev, at_iface):
        self._sid += 1
        self._set("dialing", "Dialing the modem")
        # Interface 2 is the MF190's modem (PPP) port; use 1 if the AT session had to fall back to 2.
        port = transport.UsbAtPort(dev, 2 if at_iface != 2 else 1)
        self._port = port
        self._dial(port)

        master, slave = os.openpty()
        tty.setraw(slave)  # no echo: modem bytes must never bounce back to it
        self._fds = (master, slave)
        path = os.ttyname(slave)
        self._bridge_stop.clear()
        self._bridge = [threading.Thread(target=self._usb_to_pty, args=(port, master), name="ppp-rx", daemon=True),
                        threading.Thread(target=self._pty_to_usb, args=(port, master), name="ppp-tx", daemon=True)]
        for t in self._bridge:
            t.start()

        self._set("negotiating", "Starting PPP")
        proc = subprocess.Popen(["sudo", "-n", HELPER, "run", path], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, start_new_session=True)
        self._proc = proc
        info = {"dns": []}
        self.info = info
        timer = None
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            log.debug("pppd: %s", line)
            if m := re.search(r"(?:Connect:|Using interface)\s+(ppp\d+)", line):
                info["iface"] = m.group(1)
            elif m := re.search(r"local\s+IP address " + _IP, line):
                info["local"] = m.group(1)
            elif m := re.search(r"remote IP address " + _IP, line):
                info["remote"] = m.group(1)
                timer = threading.Timer(1.0, self._bring_up, args=(info,))  # DNS lines follow immediately
                timer.start()
            elif m := re.search(r"(?:primary|secondary)\s+DNS address " + _IP, line):
                info["dns"].append(m.group(1))
            elif re.search(r"Modem hangup|Connection terminated|LCP terminated|timeout sending Config-Requests", line):
                log.info("pppd: %s", line)
        if timer:
            timer.cancel()
        code = proc.wait()
        if self.want and not self._stop.is_set():
            raise DialError(f"PPP ended (pppd exit code {code})")

    def _bring_up(self, info):
        if "local" not in info or self._proc is None or self._proc.poll() is not None:
            return
        info.setdefault("iface", ppp_iface_for(info["local"]))
        if not info.get("iface"):
            log.warning("PPP is up but its interface wasn't found")
            return
        r = subprocess.run(["sudo", "-n", HELPER, "up", info["iface"], info["local"], info.get("remote", info["local"]),
                            *info["dns"][:2]], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            log.warning("making the link primary failed: %s", (r.stderr or r.stdout).strip())
        self._set("connected", f"{info['iface']} · {info['local']}")
        threading.Thread(target=self._sample, args=(info["iface"], self._sid), name="data-stats", daemon=True).start()

    def _sample(self, iface, sid):
        start = iface_counters(iface)
        if start is None:
            return
        base_rx, base_tx = start
        last_rx, last_tx, last_t = base_rx, base_tx, time.monotonic()
        with self._lock:
            self.session = {"rx": 0, "tx": 0}
            self.history.clear()
        while sid == self._sid and self.state == "connected" and not self._bridge_stop.is_set():
            time.sleep(SAMPLE_EVERY)
            try:
                c = iface_counters(iface)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if c is None:
                break
            rx, tx = c
            now = time.monotonic()
            dt = max(now - last_t, 0.001)
            d_rx, d_tx = max(rx - last_rx, 0), max(tx - last_tx, 0)
            with self._lock:
                self.rate = {"rx": d_rx * 8 / dt, "tx": d_tx * 8 / dt}  # bits per second
                self.session = {"rx": rx - base_rx, "tx": tx - base_tx}
                self.history.append([round(time.time(), 1), round(self.rate["rx"]), round(self.rate["tx"])])
            if d_rx or d_tx:
                self.store.add_usage(d_rx, d_tx)
            last_rx, last_tx, last_t = rx, tx, now
        if sid == self._sid:
            with self._lock:
                self.rate = {"rx": 0.0, "tx": 0.0}

    # ------------------------------------------------------------ modem I/O
    @staticmethod
    def _expect(port, cmd, want=(b"OK",), timeout=5.0):
        port.write(cmd.encode() + b"\r")
        buf, end = b"", time.monotonic() + timeout
        while time.monotonic() < end:
            buf += port.read(200)
            if any(w in buf for w in want):
                return buf
            for bad in (b"NO CARRIER", b"ERROR", b"BUSY", b"NO DIALTONE"):
                if bad in buf:
                    raise DialError(f"{cmd} failed: {bad.decode()}")
        raise DialError(f"no answer to {cmd}")

    @staticmethod
    def _hangup(port):
        """Drop DTR: the MF190 ignores +++ during PPP but hangs up (NO CARRIER) on DTR loss."""
        port.set_dtr(False)
        time.sleep(1.0)
        port.set_dtr(True)
        end = time.monotonic() + 3
        while time.monotonic() < end and port.read(200):
            pass

    def _dial(self, port):
        port.set_dtr(True)
        while port.read(100):
            pass
        try:
            self._expect(port, "AT", timeout=2)
        except DialError:
            self._hangup(port)  # still in data mode from an earlier session
            self._expect(port, "AT", timeout=4)
        self._expect(port, "ATE0")
        self._expect(port, DIAL, want=(b"CONNECT",), timeout=45)

    def _usb_to_pty(self, port, master):
        try:
            while not self._bridge_stop.is_set():
                data = port.read(200)
                if data:
                    os.write(master, data)
                    if b"NO CARRIER" in data:
                        log.info("modem reported NO CARRIER")
                        self._terminate()
                        return
        except (usb.core.USBError, OSError) as e:
            if not self._bridge_stop.is_set():
                log.warning("data port read failed: %s", e)
                self._terminate()

    STALL_LIMIT = 60  # seconds the modem may refuse upload data before the link counts as dead

    def _pty_to_usb(self, port, master):
        stalled_since = None
        try:
            while not self._bridge_stop.is_set():
                ready, _, _ = select.select([master], [], [], 0.5)
                if ready:
                    data = os.read(master, 4096)
                    if data:
                        try:
                            port.write(data, timeout_ms=10000)
                            stalled_since = None
                        except usb.core.USBTimeoutError:
                            # Flow control: the uplink (EDGE: ~60 kbit/s) is slower than what the Mac sends, and the
                            # stick stops taking data until its buffer drains. Drop this chunk (TCP resends it).
                            stalled_since = stalled_since or time.monotonic()
                            if time.monotonic() - stalled_since > self.STALL_LIMIT:
                                raise
                            log.debug("data port busy (upload faster than the network); dropped %d bytes", len(data))
        except (usb.core.USBError, OSError) as e:
            if not self._bridge_stop.is_set():
                log.warning("data port write failed: %s", e)
                self._terminate()

    # ------------------------------------------------------------ teardown
    def _terminate(self):
        proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()  # sudo relays it; the helper stops pppd and removes routes/DNS

    def _end_session(self):
        """Stop pppd, the bridge and the call. Safe to call from any thread, and more than once."""
        with self._end_lock:  # take ownership, so concurrent callers clean up exactly once
            proc, port, fds, bridge = self._proc, self._port, self._fds, self._bridge
            self._proc = self._port = None
            self._fds, self._bridge = (), []
        if proc and proc.poll() is None:
            proc.terminate()
        if proc:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._bridge_stop.set()
        for t in bridge:
            if t is not threading.current_thread():
                t.join(timeout=2)
        if port:
            try:
                self._hangup(port)  # so the next dial starts clean
            except (usb.core.USBError, OSError):
                pass
            port.release()
            if not self.svc.uses_device(port.dev):
                usb.util.dispose_resources(port.dev)  # the modem session has moved on (or the stick is gone)
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        if proc:
            subprocess.run(["sudo", "-n", HELPER, "down"], capture_output=True, timeout=10)
        if self.state in ("connected", "dialing", "negotiating"):
            self._set("reconnecting" if self.want and not self._stop.is_set() else "off", "")
