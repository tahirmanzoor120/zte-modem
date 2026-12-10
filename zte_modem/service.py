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
from .ppp import DataLink
from .store import Store, now_iso

log = logging.getLogger("zte.service")

REG_STATES = {0: "not registered", 1: "home", 2: "searching", 3: "denied", 4: "unknown", 5: "roaming"}
ACCESS_TECH = {0: "GSM", 1: "GSM Compact", 2: "UMTS", 3: "EDGE", 4: "HSDPA", 5: "HSUPA", 6: "HSPA", 7: "LTE"}
USSD_RE = re.compile(r"^[0-9*#+]{1,32}$")
# AT+ZPAS? service names that are real access technologies (others: "No Service", "Limited Service")
ZPAS_TECH = {"GSM", "GPRS", "EDGE", "UMTS", "HSDPA", "HSUPA", "HSPA", "HSPA+", "LTE"}
# ZTE AT+ZSNT=<cm_mode>,<net_sel_mode>,<pref_acq>
NETWORK_MODES = {"auto": (0, 0, 0), "2g": (1, 0, 0), "3g": (2, 0, 0), "prefer_2g": (0, 0, 1), "prefer_3g": (0, 0, 2)}
AUTH_TYPES = {"none": 0, "pap": 1, "chap": 2}
PDP_TYPES = ("IP", "IPV6")
APN_RE = re.compile(r"^[A-Za-z0-9._-]{0,62}$")
CRED_RE = re.compile(r'^[^"\r\n\x1a\x1b]{0,64}$')
COPS_STATUS = {0: "unknown", 1: "available", 2: "current", 3: "forbidden"}
COPS_ENTRY_RE = re.compile(r'\((\d),"([^"]*)","([^"]*)","(\d+)"(?:,(\d))?\)')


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
        self._net_lock = threading.Lock()
        self._phonebook_lock = threading.Lock()
        self._ussd_waiter = None
        self._ussd_session_open = False
        self._sim_info = {}
        self._sms_ready = False
        self.port = self.chan = None
        self._stop = threading.Event()
        self._refresh_now = threading.Event()
        self._thread = None
        self._reboot_started = None
        self._reboot_dropped = False
        self._dev = None
        self.data = DataLink(self, store)

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._thread = threading.Thread(target=self._run, name="modem", daemon=True)
        self._thread.start()
        self.data.start()

    def stop(self):
        self._stop.set()
        self._refresh_now.set()
        self.data.stop()  # hang up first, so the Mac's routes and DNS are restored
        if self._thread:
            self._thread.join(timeout=5)
        self._disconnect()

    REBOOT_GRACE = 120  # seconds a restart may take before a missing modem counts as a real problem
    REBOOT_DROP_WAIT = 25  # seconds to wait for the stick to leave USB after a restart command

    def _set_state(self, state, message=""):
        with self._lock:
            # While the modem restarts, its disappearing from USB is expected: report that instead.
            if self._reboot_started is not None:
                if state == "connected" or time.monotonic() - self._reboot_started > self.REBOOT_GRACE:
                    self._reboot_started = None
                elif state != "error":
                    state, message = "rebooting", "Modem is restarting; it reconnects by itself"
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
                if self._reboot_started is not None and not self._reboot_dropped:
                    # The stick keeps answering for several seconds after AT+CFUN=1,1 before it
                    # leaves USB. Don't reconnect until it has actually gone (or clearly won't).
                    if dev is not None and time.monotonic() - self._reboot_started < self.REBOOT_DROP_WAIT:
                        usb.util.dispose_resources(dev)
                        self._set_state("rebooting")
                        self._sleep(1)
                        continue
                    self._reboot_dropped = True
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
        held = self.data.iface_in_use if self.data.holds(dev) else None
        self.port = transport.open_at_port(dev, self.iface, exclude={held} if held is not None else ())
        self._dev = dev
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
        self.chan = self.port = self._dev = None
        self._sms_ready = False
        self._sim_info = {}
        with self._lock:
            self.status = {}
        if chan:
            chan.close()
        if port:
            try:
                if self.data.holds(port.dev):
                    port.release()  # the data link still uses this device: keep it open
                else:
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

    # ------------------------------------------------------------ data link hooks
    def data_device(self):
        """(usb device, AT interface) when the modem is ready for the data link to dial, else None."""
        with self._lock:
            ready = self.state == "connected" and self.chan is not None and self.chan.alive and self._dev is not None
            return (self._dev, self.port.iface) if ready else None

    def uses_device(self, dev):
        return dev is not None and dev is self._dev

    def set_mobile_data(self, on):
        snap = self.data.set_wanted(on)
        self._refresh_now.set()
        return snap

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
        sim["number"] = self._read_own_number()
        sim["number_source"] = "sim" if sim["number"] else None
        if not sim["number"]:
            saved = self.store.get_setting("own_number")
            if saved and saved.get("iccid") == sim["iccid"]:  # only for the SIM it was saved for
                sim["number"], sim["number_source"] = saved["number"], "mac"
        return sim

    def _read_own_number(self):
        r = self._at("AT+CNUM")
        f = fields(r.value("+CNUM")) if r.ok else []
        return f[1] if len(f) >= 2 and f[1] else None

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
        # Network-supplied names can carry GSM 0x00 padding, which the modem prints as "@".
        net["operator"] = (f[2].rstrip("@ ").strip() or None) if len(f) >= 3 else None
        act = to_int(f[3]) if len(f) >= 4 else None
        net["technology"] = ACCESS_TECH.get(act) if act is not None else None
        self._at("AT+COPS=3,2")
        f = fields(self._at("AT+COPS?").value("+COPS"))
        net["operator_code"] = f[2] if len(f) >= 3 else None

        # ZTE's own report is more precise than AT+COPS (e.g. EDGE where COPS just says GSM)
        r = self._at("AT+ZPAS?")
        f = fields(r.value("+ZPAS")) if r.ok else []
        if f and f[0].upper() in ZPAS_TECH:
            net["technology"] = f[0].upper()
        net["service"] = f[0] if f else None

        r = self._at("AT+CGREG?")
        f = fields(r.value("+CGREG")) if r.ok else []
        r2 = self._at("AT+CGATT?")
        net["data"] = {
            "registration": REG_STATES.get(to_int(f[1]) if len(f) >= 2 else None, "unknown"),
            "attached": r2.ok and r2.value("+CGATT") == "1",
            **self._data_session(),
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
                "data_link": self.data.snapshot(),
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
            log.info("SMS from %s (%d characters)", g["number"], len(g["text"]))  # never log content: OTPs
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
            # menu replies can be PINs, so only the opening code is logged
            log.info("USSD >> %s", "(menu reply)" if self._ussd_session_open else code)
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
                log.info("USSD << reply (%d characters%s)", len(result["text"]), ", menu open" if result["session_open"] else "")
                return result
            finally:
                self._ussd_waiter = None

    def ussd_cancel(self):
        self._ussd_session_open = False
        return self._at("AT+CUSD=2").as_dict()

    # ------------------------------------------------------------ network & data settings
    def _data_session(self, cid=1):
        """APN of the context and whether a data session (PDP context) is active, with its IP."""
        out = {"apn": None, "active": False, "ip": None}
        r = self._at("AT+CGDCONT?")
        for line in r.lines if r.ok else []:
            f = fields(line.split(":", 1)[1]) if line.startswith("+CGDCONT:") else []
            if len(f) >= 3 and to_int(f[0]) == cid:
                out["apn"] = f[2]
        r = self._at("AT+CGACT?")
        for line in r.lines if r.ok else []:
            f = fields(line.split(":", 1)[1]) if line.startswith("+CGACT:") else []
            if len(f) >= 2 and to_int(f[0]) == cid:
                out["active"] = f[1] == "1"
        if out["active"]:
            f = fields(self._at(f"AT+CGPADDR={cid}").value("+CGPADDR"))
            out["ip"] = f[1] if len(f) >= 2 and f[1] not in ("", "0.0.0.0") else None
        return out

    def get_settings(self):
        s = {}
        ctx = {"cid": 1, "type": "IP", "apn": "", "auth": "none", "username": ""}
        r = self._at("AT+CGDCONT?")
        for line in r.lines if r.ok else []:
            f = fields(line.split(":", 1)[1]) if line.startswith("+CGDCONT:") else []
            if len(f) >= 3 and to_int(f[0]) == 1:
                ctx["type"], ctx["apn"] = f[1], f[2]
        r = self._at("AT$QCPDPP?")
        for line in r.lines if r.ok else []:
            f = fields(line.split(":", 1)[1]) if line.startswith("$QCPDPP:") else []
            if len(f) >= 2 and to_int(f[0]) == 1:
                ctx["auth"] = {v: k for k, v in AUTH_TYPES.items()}.get(to_int(f[1]), "none")
                ctx["username"] = f[2] if len(f) >= 3 else ""
        s["apn"] = ctx
        s["data"] = self._data_session()

        f = fields(self._at("AT+ZSNT?").value("+ZSNT"))
        mode = tuple(to_int(x) for x in f[:3]) if len(f) >= 3 else None
        s["network_mode"] = next((k for k, v in NETWORK_MODES.items() if v == mode), "custom" if mode else None)

        f = fields(self._at("AT+COPS?").value("+COPS"))
        s["operator_selection"] = {"0": "auto", "1": "manual", "2": "deregistered", "4": "manual"}.get(f[0] if f else "", "unknown")

        r = self._at("AT+CFUN?")
        s["radio"] = r.ok and r.value("+CFUN") == "1"
        f = fields(self._at("AT+CSCA?").value("+CSCA"))
        s["smsc"] = f[0] if f else None
        return s

    def set_apn(self, apn, pdp_type="IP", auth="none", username="", password=""):
        apn, pdp_type, auth = apn.strip(), pdp_type.upper(), auth.lower()
        if not APN_RE.match(apn):
            raise ValueError("APN may only contain letters, digits, dots, dashes and underscores")
        if pdp_type not in PDP_TYPES:
            raise ValueError(f"type must be one of {', '.join(PDP_TYPES)}")
        if auth not in AUTH_TYPES:
            raise ValueError("auth must be none, pap or chap")
        if not (CRED_RE.match(username) and CRED_RE.match(password)):
            raise ValueError("username and password can't contain quotes or line breaks")
        r = self._at(f'AT+CGDCONT=1,"{pdp_type}","{apn}"')
        if not r.ok:
            raise ModemError(f"setting the APN failed: {r.final}")
        if auth == "none":
            self._at("AT$QCPDPP=1,0")
        else:
            r = self._at(f'AT$QCPDPP=1,{AUTH_TYPES[auth]},"{password}","{username}"')
            if not r.ok:
                raise ModemError(f"setting APN authentication failed: {r.final}")
        log.info("APN set to %r (%s, auth %s)", apn, pdp_type, auth)
        self._refresh_now.set()
        return self.get_settings()

    def test_data(self):
        """Open a data session on the APN to prove it works, report the IP, then close it again."""
        if self.data.active:
            raise ModemError("Mobile data is on, which already uses the APN; turn it off to run the test")
        with self._net_lock:
            r = self._at("AT+CGACT=1,1", timeout=90)
            if not r.ok:
                return {"ok": False, "ip": None, "error": r.error or r.final}
            try:
                session = self._data_session()
            finally:
                self._at("AT+CGACT=0,1", timeout=30)
            self._refresh_now.set()
            return {"ok": bool(session["ip"]), "ip": session["ip"], "apn": session["apn"],
                    "error": None if session["ip"] else "the network gave no IP address"}

    def set_network_mode(self, mode):
        if mode not in NETWORK_MODES:
            raise ValueError(f"mode must be one of {', '.join(NETWORK_MODES)}")
        r = self._at("AT+ZSNT=%d,%d,%d" % NETWORK_MODES[mode], timeout=30)
        if not r.ok:
            raise ModemError(f"changing the network mode failed: {r.final}")
        log.info("network mode set to %s", mode)
        self._refresh_now.set()
        return {"network_mode": mode}

    def scan_networks(self):
        """List the operators in range (AT+COPS=?). The modem needs up to a few minutes."""
        with self._net_lock:
            r = self._at("AT+COPS=?", timeout=240)
        if not r.ok:
            raise ModemError(f"network scan failed: {r.final}")
        networks = []
        for m in COPS_ENTRY_RE.finditer(" ".join(r.lines)):
            act = to_int(m.group(5))
            networks.append({
                "status": COPS_STATUS.get(int(m.group(1)), "unknown"), "name": m.group(2), "short_name": m.group(3),
                "plmn": m.group(4), "technology": ACCESS_TECH.get(act) if act is not None else None, "act": act,
            })
        return {"networks": networks}

    def select_operator(self, plmn=None, act=None):
        if plmn is None:
            cmd = "AT+COPS=0"
        else:
            plmn = str(plmn)
            if not re.fullmatch(r"\d{5,6}", plmn):
                raise ValueError("plmn must be 5 or 6 digits, e.g. 00101")
            cmd = f'AT+COPS=1,2,"{plmn}"' + (f",{int(act)}" if act is not None else "")
        with self._net_lock:
            r = self._at(cmd, timeout=120)
        if not r.ok:
            raise ModemError(f"registration failed: {r.error or r.final}")
        log.info("operator selection: %s", "automatic" if plmn is None else plmn)
        self._refresh_now.set()
        return {"operator_selection": "auto" if plmn is None else "manual", "plmn": plmn}

    def set_radio(self, on):
        r = self._at("AT+CFUN=1" if on else "AT+CFUN=4", timeout=30)
        if not r.ok:
            raise ModemError(f"switching the radio failed: {r.final}")
        log.info("radio %s", "on" if on else "off (airplane mode)")
        self._refresh_now.set()
        return {"radio": bool(on)}

    def set_own_number(self, number):
        """Store the SIM's own phone number in its "ON" (own numbers) list, where AT+CNUM and phones
        read it. If the SIM refuses (some operators lock that list), keep it on this Mac instead.
        An empty number clears it from both places."""
        number = number.strip()
        n = pdu.normalize_number(number) if number else ""
        if n and not n.lstrip("+").isdigit():
            raise ValueError("a phone number may only contain digits and a leading +")
        iccid = (self._sim_info or {}).get("iccid") or self._read_sim_info().get("iccid")
        with self._phonebook_lock:
            sim_error = None
            r = self._at('AT+CPBS="ON"')
            try:
                if not r.ok:
                    sim_error = r.error or r.final
                elif n:
                    r = self._at(f'AT+CPBW=1,"{n}",{145 if n.startswith("+") else 129},"My number"')
                    sim_error = None if r.ok else (r.error or r.final)
                else:
                    r = self._at("AT+CPBW=1")
                    sim_error = None if r.ok or "not found" in (r.error or "") else (r.error or r.final)
            finally:
                self._at('AT+CPBS="SM"')
            on_sim = self._read_own_number()
        if n and sim_error is None and on_sim != n:
            sim_error = f"the SIM reports {on_sim or 'no number'} after writing"
        if n and sim_error:
            self.store.set_setting("own_number", {"number": n, "iccid": iccid})
            where = "mac"
        else:
            self.store.set_setting("own_number", None)
            where = "sim" if n else None
        log.info("own number %s (%s)", "cleared" if not n else "saved", where or "-")
        with self._lock:
            self._sim_info = {}  # re-read on the next status poll
        self._refresh_now.set()
        return {"number": n or None, "saved_on": where, "sim_error": sim_error}

    def set_smsc(self, number):
        n = pdu.normalize_number(number)
        r = self._at(f'AT+CSCA="{n}",{145 if n.startswith("+") else 129}')
        if not r.ok:
            raise ModemError(f"setting the SMS centre failed: {r.final}")
        return {"smsc": n}

    def set_usb_mode(self, cd_enabled):
        """ZTE AT+ZCDRUN: 8 = start straight in modem mode, 9 = show the virtual CD again. Persists in the stick."""
        r = self._at("AT+ZCDRUN=9" if cd_enabled else "AT+ZCDRUN=8")
        if not r.ok:
            raise ModemError(f"changing the USB start mode failed: {r.final}")
        log.info("virtual CD at startup %s", "enabled" if cd_enabled else "disabled")
        return {"cd_enabled": bool(cd_enabled), "modem_says": " ".join(r.lines)}

    def reboot(self):
        """Restart the modem (AT+CFUN=1,1). It drops off USB and the service reconnects when it's back."""
        chan = self.chan
        if chan is None or not chan.alive:
            raise ServiceUnavailable(self.state_message or "modem not connected")
        log.info("restarting the modem")
        with self._lock:
            self._reboot_started = time.monotonic()
            self._reboot_dropped = False
        try:
            r = self._at("AT+CFUN=1,1", timeout=8)
            if not r.ok:
                with self._lock:
                    self._reboot_started = None
                raise ModemError(f"the modem refused to restart: {r.final}")
        except (ATTimeout, ModemGone, usb.core.USBError):
            pass  # it often resets before it can answer
        self._set_state("rebooting")
        chan.alive = False  # end the session now; the run loop waits for the modem to come back
        chan.close()
        return {"rebooting": True}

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
                log.info("unsolicited USSD message (%d characters)", len(result["text"]))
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
