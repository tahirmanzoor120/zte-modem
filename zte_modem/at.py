"""Line-oriented AT command channel with routing of unsolicited result codes (URCs)."""
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("zte.at")


class ATTimeout(Exception):
    pass


class ModemGone(Exception):
    pass


_PROMPT, _DEAD = object(), object()
_FINAL_OK = {"OK", "CONNECT"}
_FINAL_ERROR = {"ERROR", "NO CARRIER", "BUSY", "NO ANSWER", "NO DIALTONE"}
_ERROR_PREFIXES = ("+CME ERROR", "+CMS ERROR")
_ALWAYS_URC = {"+CMTI", "+CDSI", "+CMT", "+CDS", "+CBM", "+CUSD", "+CLIP", "+CRING", "+CCWA"}
_PREFIX_RE = re.compile(r"^([+^][A-Za-z0-9]+)\s*:")


_REDACT = [
    (re.compile(r'(AT\+CUSD=1,")[^"]*', re.I), r"\1…"),  # USSD codes and menu replies (may be PINs)
    (re.compile(r'(AT\$QCPDPP=\d+,\d+,").*', re.I), r'\1…"'),  # APN password / username
]


def redact(cmd):
    """Hide secrets in commands before they are logged."""
    for pattern, repl in _REDACT:
        cmd = pattern.sub(repl, cmd)
    return cmd


def is_urc(line, cmd):
    """Decide whether a line is unsolicited, given the command currently awaiting a reply (or None)."""
    if line == "RING":
        return True
    m = _PREFIX_RE.match(line)
    if not m:
        return cmd is None
    prefix = m.group(1).upper()
    if cmd is not None and cmd.upper().startswith(f"AT{prefix}?"):
        return False  # e.g. "+CUSD: 1" answering AT+CUSD?
    if prefix in _ALWAYS_URC or prefix.startswith("^") or cmd is None:
        return True
    return prefix not in cmd.upper() and (prefix.startswith("+Z") or prefix in ("+CREG", "+CGREG"))


@dataclass
class ATResult:
    command: str
    lines: list
    final: str

    @property
    def ok(self):
        return self.final in _FINAL_OK

    @property
    def error(self):
        if self.ok:
            return None
        return self.final.split(":", 1)[1].strip() if ":" in self.final else self.final

    def value(self, prefix):
        for line in self.lines:
            if line.startswith(prefix + ":"):
                return line[len(prefix) + 1:].strip()
        return None

    def as_dict(self):
        return {"command": self.command, "ok": self.ok, "lines": self.lines, "final": self.final}


class ATChannel:
    def __init__(self, port, on_urc):
        self.port, self.on_urc = port, on_urc
        self.alive = True
        self._lock = threading.Lock()
        self._resp, self._urc = queue.Queue(), queue.Queue()
        self._current = None
        self._timeouts = 0
        self._stopping = threading.Event()
        threading.Thread(target=self._reader, name="at-reader", daemon=True).start()
        threading.Thread(target=self._urc_loop, name="at-urc", daemon=True).start()

    def close(self):
        self._stopping.set()

    # ------------------------------------------------------------ threads
    def _reader(self):
        buf = b""
        try:
            while not self._stopping.is_set():
                data = self.port.read(200)
                if not data:
                    continue
                buf += data
                while True:
                    m = re.search(rb"[\r\n]", buf)
                    if not m:
                        break
                    raw, buf = buf[:m.start()], buf[m.end():]
                    line = raw.decode("utf-8", "replace").strip()
                    if line:
                        self._dispatch(line)
                if buf.strip() == b">":  # SMS text/PDU input prompt (no line ending)
                    buf = b""
                    if self._current is not None:
                        self._resp.put(_PROMPT)
        except Exception as e:  # USB unplugged, etc.
            if not self._stopping.is_set():
                log.warning("USB read failed: %s", e)
        finally:
            self.alive = False
            self._resp.put(_DEAD)
            self._urc.put(None)

    def _dispatch(self, line):
        cmd = self._current
        if cmd is None or is_urc(line, cmd):
            log.debug("URC %s", "+CUSD: (reply hidden)" if line.startswith("+CUSD:") else line)
            self._urc.put(line)
        else:
            self._resp.put(line)

    def _urc_loop(self):
        while True:
            line = self._urc.get()
            if line is None:
                return
            try:
                self.on_urc(line)
            except Exception:
                log.exception("URC handler failed for %r", line)

    # ------------------------------------------------------------ commands
    MAX_SILENT_TIMEOUTS = 2  # consecutive unanswered commands before the port is declared wedged

    def _mark_wedged(self):
        log.warning("AT port stopped responding; dropping it so the service reconnects")
        self.alive = False
        self._stopping.set()

    def command(self, cmd, timeout=10.0, data=None):
        """Send one AT command and collect its response. `data` answers a '> ' prompt (AT+CMGS)."""
        with self._lock:
            if not self.alive:
                raise ModemGone("modem connection lost")
            while True:
                try:
                    self._resp.get_nowait()
                except queue.Empty:
                    break
            self._current = cmd
            try:
                log.debug(">> %s", redact(cmd))
                self.port.write((cmd + "\r").encode())
                lines, deadline = [], time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    try:
                        item = self._resp.get(timeout=max(remaining, 0))
                    except queue.Empty:
                        if data is not None:
                            self.port.write(b"\x1b")  # abort a pending prompt
                        # The MF190 can wedge one interface completely: every command times out.
                        self._timeouts += 1
                        if self._timeouts >= self.MAX_SILENT_TIMEOUTS:
                            self._mark_wedged()
                        raise ATTimeout(f"no response to {redact(cmd)} within {timeout:.0f}s") from None
                    self._timeouts = 0
                    if item is _DEAD:
                        raise ModemGone("modem connection lost")
                    if item is _PROMPT:
                        self.port.write(data.encode() if data is not None else b"\x1b")
                        continue
                    if item == cmd:  # echo
                        continue
                    if item in _FINAL_OK or item in _FINAL_ERROR or item.startswith(_ERROR_PREFIXES):
                        if cmd.upper().startswith(("AT+CMGL", "AT+CMGR")):
                            log.debug("<< (%d line(s) of SMS data hidden) %s", len(lines), item)
                        else:
                            log.debug("<< %s %s", lines, item)
                        return ATResult(cmd, lines, item)
                    lines.append(item)
            finally:
                self._current = None
