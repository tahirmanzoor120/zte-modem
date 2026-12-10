"""SMS PDU encoding and decoding (3GPP TS 23.040 / 23.038).

Supports GSM 7-bit (with the extension table) and UCS-2, and concatenated (multipart) messages.
"""
import random
from datetime import datetime, timedelta, timezone

GSM7_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
assert len(GSM7_BASIC) == 128
GSM7_EXT = {"\f": 0x0A, "^": 0x14, "{": 0x28, "}": 0x29, "\\": 0x2F, "[": 0x3C, "~": 0x3D, "]": 0x3E, "|": 0x40, "€": 0x65}
ESC = 0x1B
_BASIC_INDEX = {c: i for i, c in enumerate(GSM7_BASIC) if i != ESC}
_EXT_REVERSE = {v: k for k, v in GSM7_EXT.items()}

GSM7_SINGLE, GSM7_PART = 160, 153  # septets
UCS2_SINGLE, UCS2_PART = 140, 134  # octets


# ---------------------------------------------------------------- GSM 7-bit
def gsm7_encode(text):
    """Text -> list of septets, or None if the text needs UCS-2."""
    out = []
    for ch in text:
        if ch in _BASIC_INDEX:
            out.append(_BASIC_INDEX[ch])
        elif ch in GSM7_EXT:
            out += [ESC, GSM7_EXT[ch]]
        else:
            return None
    return out


def gsm7_decode(septets):
    out, escaped = [], False
    for s in septets:
        if escaped:
            out.append(_EXT_REVERSE.get(s, " " if s == ESC else GSM7_BASIC[s]))
            escaped = False
        elif s == ESC:
            escaped = True
        else:
            out.append(GSM7_BASIC[s])
    return "".join(out)


def pack_septets(septets, pad=0):
    """Pack septets into octets, preceded by `pad` zero fill bits."""
    out, acc, nbits = bytearray(), 0, pad
    for s in septets:
        acc |= (s & 0x7F) << nbits
        nbits += 7
        while nbits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nbits -= 8
    if nbits > 0:
        out.append(acc & 0xFF)
    return bytes(out)


def unpack_septets(data, count, pad=0):
    out, acc, nbits = [], 0, -pad
    for b in data:
        if nbits < 0:  # first octet: drop the fill bits
            acc, nbits = b >> pad, 8 - pad
        else:
            acc |= b << nbits
            nbits += 8
        while nbits >= 7 and len(out) < count:
            out.append(acc & 0x7F)
            acc >>= 7
            nbits -= 7
    return out


# ---------------------------------------------------------------- fields
def _semi_octets(digits):
    nibbles = [{"*": 0xA, "#": 0xB}.get(c) if c in "*#" else int(c) for c in digits]
    if len(nibbles) % 2:
        nibbles.append(0xF)
    return bytes(nibbles[i] | (nibbles[i + 1] << 4) for i in range(0, len(nibbles), 2))


def decode_semi_octets(data):
    chars = "0123456789*#abc"
    out = []
    for b in data:
        for n in (b & 0x0F, b >> 4):
            if n != 0xF:
                out.append(chars[n])
    return "".join(out)


def normalize_number(number):
    n = "".join(ch for ch in str(number).strip() if ch not in " -().")
    digits = n[1:] if n.startswith("+") else n
    if not digits or len(digits) > 20 or not all(c in "0123456789*#" for c in digits):
        raise ValueError(f"invalid phone number: {number!r}")
    return n


def encode_address(number):
    n = normalize_number(number)
    intl = n.startswith("+")
    digits = n.lstrip("+")
    return bytes([len(digits), 0x91 if intl else 0x81]) + _semi_octets(digits)


def decode_address(b, i):
    length, toa = b[i], b[i + 1]
    nbytes = (length + 1) // 2
    raw = b[i + 2:i + 2 + nbytes]
    if (toa & 0x70) == 0x50:  # alphanumeric sender, e.g. "MyBank"
        number = gsm7_decode(unpack_septets(raw, length * 4 // 7))
    else:
        number = decode_semi_octets(raw)[:length]
        if (toa & 0x70) == 0x10:
            number = "+" + number
    return number, i + 2 + nbytes


def decode_scts(b):
    def bcd(x):
        return (x & 0x0F) * 10 + (x >> 4)

    try:
        year, month, day, hour, minute, second = (bcd(x) for x in b[:6])
        tzb = b[6]
        quarters = (tzb & 0x07) * 10 + (tzb >> 4)
        sign = -1 if tzb & 0x08 else 1
        tz = timezone(timedelta(minutes=15 * quarters * sign))
        return datetime(2000 + year, month, day, hour, minute, second, tzinfo=tz).isoformat()
    except (ValueError, IndexError):
        return None


def dcs_alphabet(dcs):
    if dcs & 0xC0 in (0x00, 0x40):  # general data coding (incl. auto-deletion group)
        return ("gsm7", "8bit", "ucs2", "gsm7")[(dcs >> 2) & 0x03]
    group = dcs & 0xF0
    if group in (0xC0, 0xD0):
        return "gsm7"
    if group == 0xE0:
        return "ucs2"
    if group == 0xF0:
        return "8bit" if dcs & 0x04 else "gsm7"
    return "gsm7"


def _parse_udh(h):
    concat, i = None, 0
    while i + 1 < len(h):
        iei, length = h[i], h[i + 1]
        v = h[i + 2:i + 2 + length]
        if iei == 0x00 and length == 3:
            concat = (v[0], v[1], v[2])
        elif iei == 0x08 and length == 4:
            concat = ((v[0] << 8) | v[1], v[2], v[3])
        i += 2 + length
    return concat


def _decode_ud(ud, udl, dcs, udhi):
    alphabet, concat = dcs_alphabet(dcs), None
    if alphabet == "gsm7":
        if udhi:
            udhl = ud[0]
            concat = _parse_udh(ud[1:1 + udhl])
            header_bits = (udhl + 1) * 8
            pad = (7 - header_bits % 7) % 7
            septets = unpack_septets(ud[udhl + 1:], udl - (header_bits + pad) // 7, pad)
        else:
            septets = unpack_septets(ud, udl)
        text = gsm7_decode(septets)
    else:
        body = ud[:udl]
        if udhi:
            udhl = body[0]
            concat = _parse_udh(body[1:1 + udhl])
            body = body[1 + udhl:]
        text = body.decode("utf-16-be", errors="replace") if alphabet == "ucs2" else body.hex()
    return text, concat, alphabet


# ---------------------------------------------------------------- public API
def decode_pdu(hexstr):
    """Decode a PDU as listed by AT+CMGL/AT+CMGR in PDU mode (SMSC prefix included)."""
    b = bytes.fromhex(hexstr.strip())
    smsc_len = b[0]
    smsc = None
    if smsc_len:
        smsc = decode_semi_octets(b[2:1 + smsc_len])
        if (b[1] & 0x70) == 0x10:
            smsc = "+" + smsc
    i = 1 + smsc_len
    fo = b[i]
    i += 1
    mti, udhi = fo & 0x03, bool(fo & 0x40)
    msg = {"smsc": smsc, "timestamp": None, "concat": None, "alphabet": None}

    if mti == 0:  # SMS-DELIVER
        msg["type"] = "deliver"
        msg["number"], i = decode_address(b, i)
        dcs = b[i + 1]
        i += 2
        msg["timestamp"] = decode_scts(b[i:i + 7])
        i += 7
        udl = b[i]
        msg["text"], msg["concat"], msg["alphabet"] = _decode_ud(b[i + 1:], udl, dcs, udhi)
    elif mti == 1:  # SMS-SUBMIT (a stored outgoing message)
        msg["type"] = "submit"
        msg["number"], i = decode_address(b, i + 1)  # skip TP-MR
        dcs = b[i + 1]
        i += 2
        i += {0: 0, 2: 1, 1: 7, 3: 7}[(fo >> 3) & 0x03]  # validity period
        udl = b[i]
        msg["text"], msg["concat"], msg["alphabet"] = _decode_ud(b[i + 1:], udl, dcs, udhi)
    elif mti == 2:  # SMS-STATUS-REPORT
        msg["type"] = "status_report"
        msg["number"], i = decode_address(b, i + 1)
        msg["timestamp"] = decode_scts(b[i + 7:i + 14])  # discharge time
        status = b[i + 14]
        msg["text"] = "delivered" if status == 0 else f"delivery status 0x{status:02X}"
    else:
        raise ValueError(f"unsupported PDU type {mti}")
    return msg


def message_parts(text):
    """(alphabet, number_of_parts) for a text, matching what encode_submit will produce."""
    septets = gsm7_encode(text)
    if septets is not None:
        return "gsm7", len(_split_gsm7(septets))
    return "ucs2", len(_split_ucs2(text.encode("utf-16-be")))


def _split_gsm7(s):
    if len(s) <= GSM7_SINGLE:
        return [s]
    parts, i = [], 0
    while i < len(s):
        end = min(i + GSM7_PART, len(s))
        if end < len(s) and s[end - 1] == ESC:  # never split an escape pair
            end -= 1
        parts.append(s[i:end])
        i = end
    return parts


def _split_ucs2(data):
    if len(data) <= UCS2_SINGLE:
        return [data]
    parts, i = [], 0
    while i < len(data):
        end = min(i + UCS2_PART, len(data))
        if end < len(data) and 0xD8 <= data[end - 2] <= 0xDB:  # never split a surrogate pair
            end -= 2
        parts.append(data[i:end])
        i = end
    return parts


def encode_submit(number, text, status_report=False, ref=None):
    """Build SMS-SUBMIT PDUs. Returns [(tpdu_length_for_CMGS, hex_pdu_with_default_smsc), ...]."""
    da = encode_address(number)
    septets = gsm7_encode(text)
    if septets is not None:
        dcs, chunks = 0x00, _split_gsm7(septets)
    else:
        dcs, chunks = 0x08, _split_ucs2(text.encode("utf-16-be"))
    total = len(chunks)
    if total > 255:
        raise ValueError("message too long")
    if ref is None:
        ref = random.randint(0, 255)

    pdus = []
    for seq, chunk in enumerate(chunks, 1):
        fo = 0x01 | 0x10 | (0x20 if status_report else 0) | (0x40 if total > 1 else 0)
        udh = bytes([5, 0x00, 3, ref, total, seq]) if total > 1 else b""
        if dcs == 0x00:
            header_bits = len(udh) * 8
            pad = (7 - header_bits % 7) % 7 if udh else 0
            udl = (header_bits + pad) // 7 + len(chunk)
            ud = udh + pack_septets(chunk, pad)
        else:
            udl = len(udh) + len(chunk)
            ud = udh + chunk
        tpdu = bytes([fo, 0x00]) + da + bytes([0x00, dcs, 0xAA, udl]) + ud
        pdus.append((len(tpdu), "00" + tpdu.hex().upper()))
    return pdus
