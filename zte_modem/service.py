"""Owns the modem: finds it, switches it into modem mode, keeps status fresh, and handles SMS and USSD."""
import csv
import json
import logging
import re
import threading
import time
import urllib.request

import usb.core
import usb.util

from . import modeswitch, pdu, transport
from .at import ATChannel, ATTimeout, ModemGone
from .store import Store, now_iso

log = logging.getLogger("zte.service")

REG_STATES = {0: "not registered", 1: "home", 2: "searching", 3: "denied", 4: "unknown", 5: "roaming"}
ACCESS_TECH = {0: "GSM", 1: "GSM Compact", 2: "UMTS", 3: "EDGE", 4: "HSDPA", 5: "HSUPA", 6: "HSPA", 7: "LTE"}
USSD_RE = re.compile(r"^[0-9*#+]{1,32}$")


class ServiceUnavailable(Exception):
    pass


class ModemError(Exception):
    pass


def fields(value):
    if not value:
        return []
    return [f.strip() for f in next(csv.reader([value], skipinitialspace=True))]


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def signal_from_csq(rssi):
    if rssi is None or rssi == 99:
        return {"csq": rssi, "dbm": None, "bars": 0}
    bars = 0 if rssi < 2 else 1 if rssi < 10 else 2 if rssi < 15 else 3 if rssi < 20 else 4
    return {"csq": rssi, "dbm": -113 + 2 * rssi, "bars": bars}


def decode_ussd(raw, dcs):
    """Best-effort USSD text decoding: plain text, UCS-2 hex, or packed GSM 7-bit hex."""
    is_hex = bool(re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", raw or ""))
    if is_hex and dcs is not None and pdu.dcs_alphabet(dcs) == "ucs2":
        return bytes.fromhex(raw).decode("utf-16-be", "replace")
    if is_hex and len(raw) >= 8:
        data = bytes.fromhex(raw)
        text = pdu.gsm7_decode(pdu.unpack_septets(data, len(data) * 8 // 7)).rstrip("\r@")
        if " " in text and all(c.isprintable() or c in "\r\n" for c in text):
            return text
    return raw


class ModemService:
    def __init__(self, store: Store, iface=None, webhook=None, delete_from_sim=False, poll_interval=15, sms_interval=60):
        self.store = store
        self.iface = iface
        self.webhook = webhook
        self.delete_from_sim = delete_from_sim
        self.poll_interval = poll_interval
        self.sms_interval = sms_interval

        self.state, self.state_message, self.state_since = "starting", "", now_iso()
        self.info, self.status = {}, {}
        self._lock = threading.RLock()
        self._sms_lock = threading.Lock()
        self._ussd_lock = threading.Lock()
        self._ussd_waiter = None
        self._ussd_session_open = False
        self._sim_info = {}
        self._sms_ready = False
        self.port = self.chan = None
        self._stop = threading.Event()
        self._refresh_now = threading.Event()
        self._thread = None

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._thread = threading.Thread(target=self._run, name="modem", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._refresh_now.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._disconnect()

    def _set_state(self, state, message=""):
        with self._lock:
            if (state, message) != (self.state, self.state_message):
                log.info("state: %s %s", state, message)
                self.state, self.state_message, self.state_since = state, message, now_iso()

    def _sleep(self, seconds):
        self._stop.wait(seconds)

    def _run(self):
        try:
            backend = transport.get_backend()
        except RuntimeError as e:
            self._set_state("error", str(e))
            return
        while not self._stop.is_set():
            try:
                dev = transport.find_device(backend)
                if dev is None:
                    self._set_state("no_device", "ZTE modem not plugged in")
                elif dev.idProduct in transport.CDROM_PIDS:
                    self._set_state("switching", "Ejecting the virtual CD to switch into modem mode")
                    usb.util.dispose_resources(dev)
                    modeswitch.eject_virtual_cd()
                    self._sleep(4)
                    continue
                else:
                    self._set_state("connecting", f"Found modem 19d2:{dev.idProduct:04x}")
                    self._connect(dev)
                    self._session()
            except (ModemGone, ServiceUnavailable, usb.core.USBError) as e:
                self._set_state("disconnected", f"USB connection lost: {e}")
            except Exception as e:
                log.exception("modem loop error")
                self._set_state("error", str(e))
            finally:
                self._disconnect()
            self._sleep(3)

    def _connect(self, dev):
        self.port = transport.open_at_port(dev, self.iface)
        self.chan = ATChannel(self.port, self._on_urc)
        for cmd in ("ATE0", "AT+CMEE=2", "AT+CREG=2"):
            self._at(cmd)
        info = {"usb_id": f"19d2:{dev.idProduct:04x}", "at_interface": self.port.iface}
        for key, cmd in (("manufacturer", "AT+CGMI"), ("model", "AT+CGMM"), ("firmware", "AT+CGMR"), ("imei", "AT+CGSN")):
            r = self._at(cmd)
            info[key] = r.lines[0] if r.ok and r.lines else None
        with self._lock:
            self.info = info
        self._set_state("connected", f"{info.get('manufacturer') or 'ZTE'} {info.get('model') or ''}".strip())

    def _disconnect(self):
        chan, port = self.chan, self.port
        self.chan = self.port = None
        self._sms_ready = False
        self._sim_info = {}
        with self._lock:
            self.status = {}
        if chan:
            chan.close()
        if port:
            try:
                port.close()
            except Exception:
                pass

    def _session(self):
        last_status = last_sms = 0.0
        while not self._stop.is_set():
            if not self.chan.alive:
                raise ModemGone("USB connection lost")
            now = time.monotonic()
            try:
                if now - last_status >= self.poll_interval:
                    self.refresh_status()
                    last_status = now
                if now - last_sms >= self.sms_interval:
                    if self._ensure_sms_setup():
                        self.sync_sms()
                    last_sms = now
            except ATTimeout as e:
                log.warning("%s", e)
            if self._refresh_now.wait(1):
                self._refresh_now.clear()
                last_status = 0.0

    # ------------------------------------------------------------ AT helpers
    def _at(self, cmd, timeout=10.0, data=None):
        chan = self.chan
        if chan is None or not chan.alive:
            raise ServiceUnavailable(self.state_message or "modem not connected")
        return chan.command(cmd, timeout=timeout, data=data)

    def raw_at(self, cmd, timeout=30.0):
        cmd = cmd.strip()
        if not cmd.upper().startswith("AT") or any(c in cmd for c in "\r\n\x1a\x1b"):
            raise ValueError("command must start with AT and be a single line")
        return self._at(cmd, timeout=timeout).as_dict()

    # ------------------------------------------------------------ status
    def _read_sim_info(self):
        sim = {}
        r = self._at("AT+CIMI")
        sim["imsi"] = next((l for l in r.lines if l.isdigit()), None) if r.ok else None
        r = self._at("AT+CRSM=176,12258,0,0,10")  # EF_ICCID
        f = fields(r.value("+CRSM")) if r.ok else []
        sim["iccid"] = pdu.decode_semi_octets(bytes.fromhex(f[2])) if len(f) >= 3 and f[0] == "144" and f[2] else None
        r = self._at("AT+CNUM")
        f = fields(r.value("+CNUM")) if r.ok else []
        sim["number"] = f[1] if len(f) >= 2 and f[1] else None
        return sim

    def refresh_status(self):
        st = {}
        r = self._at("AT+CPIN?")
        sim_state = r.value("+CPIN") if r.ok else (r.error or "unknown")
        sim = {"state": sim_state}
        if sim_state == "READY":
            if not self._sim_info:
                self._sim_info = self._read_sim_info()
            sim.update(self._sim_info)
        else:
            self._sim_info, self._sms_ready = {}, False
        st["sim"] = sim

        net = {}
        r = self._at("AT+CSQ")
        net["signal"] = signal_from_csq(to_int((fields(r.value("+CSQ")) or [None])[0]) if r.ok else None)

        r = self._at("AT+CREG?")
        f = fields(r.value("+CREG")) if r.ok else []
        stat = to_int(f[1]) if len(f) >= 2 else None
        net["registration"] = REG_STATES.get(stat, "unknown")
        net["registered"] = stat in (1, 5)
        if len(f) >= 4 and f[2] and f[3]:
            net["lac"], net["cell_id"] = f[2].upper().zfill(4), f[3].upper().zfill(4)

        self._at("AT+COPS=3,0")
        f = fields(self._at("AT+COPS?").value("+COPS"))
        net["operator"] = f[2] if len(f) >= 3 else None
        act = to_int(f[3]) if len(f) >= 4 else None
        net["technology"] = ACCESS_TECH.get(act) if act is not None else None
        self._at("AT+COPS=3,2")
        f = fields(self._at("AT+COPS?").value("+COPS"))
        net["operator_code"] = f[2] if len(f) >= 3 else None

        r = self._at("AT+CGREG?")
        f = fields(r.value("+CGREG")) if r.ok else []
        r2 = self._at("AT+CGATT?")
        net["data"] = {
            "registration": REG_STATES.get(to_int(f[1]) if len(f) >= 2 else None, "unknown"),
            "attached": r2.ok and r2.value("+CGATT") == "1",
        }
        st["network"] = net

        if self._sms_ready:
            f = fields(self._at("AT+CPMS?").value("+CPMS"))
            if len(f) >= 3:
                st["sms_storage"] = {"memory": f[0], "used": to_int(f[1]), "total": to_int(f[2])}
        st["updated_at"] = now_iso()
        with self._lock:
            self.status = st

    def get_status(self):
        with self._lock:
            return {
                "service": {"state": self.state, "message": self.state_message, "since": self.state_since},
                "device": dict(self.info) if self.chan else {},
                **{k: v for k, v in self.status.items()},
            }

    # ------------------------------------------------------------ SMS
    def _ensure_sms_setup(self):
        if self._sms_ready:
            return True
        if not (self._sim_info or self.status.get("sim", {}).get("state") == "READY"):
            return False
        ok = self._at("AT+CMGF=0").ok
        self._at('AT+CPMS="SM","SM","SM"')
        cnmi = self._at("AT+CNMI=2,1,0,0,0")
        if not cnmi.ok:
            cnmi = self._at("AT+CNMI=1,1,0,0,0")
        self._sms_ready = ok and cnmi.ok
        if self._sms_ready:
            log.info("SMS ready (PDU mode, new-message notifications on)")
        return self._sms_ready

    def sync_sms(self):
        """Pull every message on the SIM into the local store. Returns the number of new messages."""
        if not self._ensure_sms_setup():
            raise ModemError("SIM not ready for SMS")
        with self._sms_lock:
            r = self._at("AT+CMGL=4", timeout=60)
            if not r.ok:
                raise ModemError(f"listing messages failed: {r.final}")
            entries, lines = [], iter(r.lines)
            for line in lines:
                if line.startswith("+CMGL:"):
                    idx = to_int(fields(line[6:])[0])
                    body = next(lines, "")
                    entries.append((idx, body))
            new_ids = []
            for idx, body in entries:
                row_id, is_new = self.store.add_incoming_pdu(body, idx)
                if is_new and row_id:
                    new_ids.append(row_id)
                if self.delete_from_sim and row_id:
                    if self._at(f"AT+CMGD={idx}").ok:
                        self.store.clear_sim_index(row_id)
            self.store.keep_sim_indices({Store.pdu_hash(b) for _, b in entries} if not self.delete_from_sim else set())
        if new_ids:
            log.info("%d new SMS part(s) stored", len(new_ids))
            self._notify_new(new_ids)
        return len(new_ids)

    def _notify_new(self, row_ids):
        seen = set()
        for row_id in row_ids:
            g = self.store.group_of(row_id)
            if not g or not g["complete"] or g["id"] in seen:
                continue
            seen.add(g["id"])
            log.info("SMS from %s: %s", g["number"], g["text"][:80])
            if self.webhook:
                payload = {"event": "sms.received", "id": g["id"], "from": g["number"], "text": g["text"], "timestamp": g["timestamp"]}
                threading.Thread(target=self._post_webhook, args=(payload,), daemon=True).start()

    def _post_webhook(self, payload):
        req = urllib.request.Request(self.webhook, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                log.info("webhook -> %s", resp.status)
        except Exception as e:
            log.warning("webhook failed: %s", e)

    def send_sms(self, to, text):
        if not text:
            raise ValueError("text is empty")
        number = pdu.normalize_number(to)
        parts = pdu.encode_submit(number, text)
        if not self._ensure_sms_setup():
            raise ModemError("SIM not ready for SMS")
        refs = []
        for length, hexpdu in parts:
            r = self._at(f"AT+CMGS={length}", timeout=60, data=hexpdu + "\x1a")
            if not r.ok:
                meta = {"parts": len(parts), "parts_sent": len(refs), "error": r.final}
                row_id = self.store.add_outgoing(number, text, "failed", meta)
                raise ModemError(f"send failed after {len(refs)}/{len(parts)} part(s): {r.final}")
            refs.append(to_int(r.value("+CMGS")))
        row_id = self.store.add_outgoing(number, text, "sent", {"parts": len(parts), "message_refs": refs})
        log.info("SMS sent to %s (%d part(s))", number, len(parts))
        return self.store.group_of(row_id)

    def delete_message(self, msg_id):
        group = self.store.group_of(msg_id)
        if not group:
            raise KeyError(msg_id)
        for row in self.store.rows_by_ids(group["ids"]):
            if row["sim_index"] is None or not row["pdu"]:
                continue
            r = self._at(f"AT+CMGR={row['sim_index']}")
            body = r.lines[1] if r.ok and len(r.lines) >= 2 else ""
            if Store.pdu_hash(body) == row["pdu_hash"]:  # only delete if that slot still holds this message
                self._at(f"AT+CMGD={row['sim_index']}")
        self.store.delete_ids(group["ids"])
        return group["ids"]

    # ------------------------------------------------------------ USSD
    def ussd(self, code, timeout=30.0, error_grace=10.0):
        code = code.strip()
        if not USSD_RE.match(code):
            raise ValueError("USSD code may only contain digits, * # and +")
        with self._ussd_lock:
            if not self._ussd_session_open:
                self._at("AT+CUSD=2")  # clear a stale session; the modem rejects new codes while one is pending
            event, holder = threading.Event(), {}
            self._ussd_waiter = (event, holder)
            log.info("USSD >> %s", code)
            try:
                r = self._at(f'AT+CUSD=1,"{code}",15', timeout=20)
                if not r.ok:
                    raise ModemError(f"USSD rejected by the modem: {r.final}")
                deadline = time.monotonic() + timeout
                while not event.wait(0.25):
                    now = time.monotonic()
                    # The MF190 reports network-side USSD failures as a late, unsolicited "+CME ERROR".
                    # A reply can still follow it, so give the network a few more seconds.
                    if "error" in holder and now - holder["error_at"] > error_grace:
                        self._ussd_session_open = False
                        raise ModemError(
                            f"the network did not complete the USSD request ({holder['error']}). "
                            "Some operators answer by SMS instead: check the inbox.")
                    if now > deadline:
                        self._ussd_session_open = False
                        raise ATTimeout("no USSD reply from the network; check the inbox in case it answered by SMS")
                result = holder["result"]
                self._ussd_session_open = result["session_open"]
                log.info("USSD << %s", result["text"])
                return result
            finally:
                self._ussd_waiter = None

    def ussd_cancel(self):
        self._ussd_session_open = False
        return self._at("AT+CUSD=2").as_dict()

    # ------------------------------------------------------------ URCs
    def _on_urc(self, line):
        if line.startswith("+CMTI"):
            log.info("new SMS notification: %s", line)
            try:
                self.sync_sms()
            except Exception as e:
                log.warning("SMS sync after notification failed: %s", e)
        elif line.startswith("+CUSD"):
            f = fields(line.split(":", 1)[1])
            status = to_int(f[0]) if f else None
            raw = f[1] if len(f) >= 2 else ""
            dcs = to_int(f[2]) if len(f) >= 3 else None
            result = {"status": status, "session_open": status == 1, "text": decode_ussd(raw, dcs), "raw": raw, "dcs": dcs}
            waiter = self._ussd_waiter
            if waiter:
                waiter[1]["result"] = result
                waiter[0].set()
            else:
                log.info("unsolicited USSD: %s", result["text"])
        elif line.startswith(("+CME ERROR", "+CMS ERROR")):
            waiter = self._ussd_waiter
            if waiter and "error" not in waiter[1]:
                waiter[1]["error"], waiter[1]["error_at"] = line, time.monotonic()
                log.info("USSD: modem reported %s", line)
            else:
                log.debug("unsolicited %s", line)
        elif line.startswith(("+CREG", "+CGREG", "+ZPASR", "+ZUSIMR")):
            self._refresh_now.set()
        elif line == "RING" or line.startswith("+CLIP"):
            log.info("incoming call: %s", line)
        else:
            log.debug("unhandled URC: %s", line)
