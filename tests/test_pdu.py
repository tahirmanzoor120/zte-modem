import unittest

from zte_modem import pdu


def roundtrip(number, text):
    """Encode as SUBMIT parts, decode each, and reassemble."""
    parts = [pdu.decode_pdu(h) for _, h in pdu.encode_submit(number, text, ref=7)]
    for p in parts:
        assert p["number"] == number, p
    if len(parts) > 1:
        parts.sort(key=lambda p: p["concat"][2])
        assert all(p["concat"][:2] == (7, len(parts)) for p in parts)
    return "".join(p["text"] for p in parts), parts


class PduTests(unittest.TestCase):
    def test_known_submit_vector(self):
        [(length, hexpdu)] = pdu.encode_submit("+46708251358", "hellohello", ref=0)
        self.assertEqual(hexpdu, "0011000B916407281553F80000AA0AE8329BFD4697D9EC37")
        self.assertEqual(length, 23)

    def test_known_deliver_vector(self):
        m = pdu.decode_pdu("07911326040000F0040B911346610089F60000208062917314080CC8F71D14969741F977FD07")
        self.assertEqual(m["type"], "deliver")
        self.assertEqual(m["number"], "+31641600986")
        self.assertEqual(m["text"], "How are you?")
        self.assertEqual(m["smsc"], "+31624000000")
        self.assertTrue(m["timestamp"].startswith("2002-08-26T19:37:41"))

    def test_pack_unpack_with_padding(self):
        septets = pdu.gsm7_encode("The quick brown fox")
        for pad in range(7):
            packed = pdu.pack_septets(septets, pad)
            self.assertEqual(pdu.unpack_septets(packed, len(septets), pad), septets)

    def test_gsm7_extension_chars(self):
        text, _ = roundtrip("03001234567", "Price {10€} [a|b] ~^\\")
        self.assertEqual(text, "Price {10€} [a|b] ~^\\")

    def test_long_gsm7_and_escape_not_split(self):
        msg = "a" * 152 + "€" + "b" * 200
        text, parts = roundtrip("+15551234567", msg)
        self.assertEqual(text, msg)
        self.assertEqual(len(parts), 3)

    def test_ucs2_urdu(self):
        text, parts = roundtrip("+15551234567", "السلام علیکم، آپ کیسے ہیں؟")
        self.assertEqual(text, "السلام علیکم، آپ کیسے ہیں؟")
        self.assertEqual(parts[0]["alphabet"], "ucs2")

    def test_long_ucs2_emoji_not_split(self):
        msg = "x" + "😀" * 100
        text, parts = roundtrip("+15551234567", msg)
        self.assertEqual(text, msg)
        self.assertEqual(len(parts), 4)
        self.assertEqual(pdu.message_parts(msg), ("ucs2", 4))

    def test_invalid_number(self):
        with self.assertRaises(ValueError):
            pdu.encode_submit("call me", "hi")


if __name__ == "__main__":
    unittest.main()
