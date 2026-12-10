<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · **Memory card** · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# Memory card

The MF190 has a microSD slot. In modem mode the stick exposes a card reader ("ZTE MMC Storage")
next to its virtual CD, and macOS mounts a card in it like any other disk. The Storage tab finds
that volume under the stick and works inside it: every path is resolved against the card and
refused if it would leave it. Uploads are written to a temporary file and renamed when complete,
so an interrupted upload never leaves half a file. Files are always downloaded as attachments;
only common image formats are shown inline, in a sandbox, so a file on the card can't run as a
web page. The card needs a file system macOS reads (FAT32 or exFAT, as phones use).

To try the tab without a card, start the service with `--storage-dir <folder>`.

In the web UI this is the **Storage** tab. For scripting, see the
[memory card endpoints](api.md#memory-card).

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · **Memory card** · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
