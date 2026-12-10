<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · **How it works** · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# How it works

```
┌──────────────┐  libusb   ┌─────────────────────────┐        ┌──────────────┐
│ ZTE MF190    │◀─────────▶│ transport: claims USB   │        │ SQLite store │
│ if 0: diag   │  bulk     │ interface 1 (AT port)   │        └──────▲───────┘
│ if 1: AT ◀───┼───────────┤ at: AT command channel, │               │
│ if 2: modem  │           │ routes unsolicited msgs │  service: status, SMS,
│ if 3: CD/SD  │           └────────────▲────────────┘  USSD, reconnects
└──────────────┘                        └────────────────────┤
                                                    server: HTTP API + web UI
```

1. **Mode switch.** When plugged in, the stick appears as a CD-ROM (`19d2:2000`) holding the
   carrier's old installer. Ejecting that CD makes it re-enumerate as a modem (`19d2:0117`).
   The service finds the disk under the ZTE device in the I/O Registry and runs `diskutil eject`.
2. **AT port.** The modem's serial interfaces are vendor-specific (class `0xFF`), and macOS
   has no driver that binds to them. The service claims the interface through libusb and uses
   its bulk endpoints as the serial line.
3. **AT channel.** A reader thread splits incoming data into lines. Lines answering the
   current command go to it; unsolicited ones (`+CMTI`, `+CUSD`, `+CREG`…) go to a handler thread.
4. **SMS** run in PDU mode with a built-in 3GPP TS 23.040 encoder and decoder. This avoids
   the firmware's text-mode character-set quirks and makes Unicode and multipart messages reliable.
5. **Mobile data.** Interface 2 is the modem's dial-up port. The service dials `ATD*99#` there
   and bridges the USB endpoints to a pseudo-terminal for macOS's `pppd`, which creates `ppp0`.
   Details in [Mobile data](mobile-data.md).
6. **Memory card.** Interface 3 is a mass-storage device with two units: the virtual CD and the
   microSD reader. macOS mounts the card itself; the service finds that volume under the stick.
   Details in [Memory card](memory-card.md).

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · **How it works** · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
