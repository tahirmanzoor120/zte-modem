<sub>[← README](../README.md) · **Web UI** · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# Web UI

Open **http://localhost:8765**. The page follows your system's light or dark appearance, and
every tab has its own address (`#dashboard`, `#messages`, `#ussd`, `#console`, `#storage`,
`#settings`), so you can bookmark one.

- [Dashboard](#dashboard)
- [Messages](#messages)
- [USSD](#ussd)
- [AT Console](#at-console)
- [Storage](#storage)
- [Settings](#settings)

## Dashboard

- **Network**: signal bars with a quality word (hover for dBm and CSQ), the operator with a
  2G/3G badge, the access technology (for example EDGE), and the location area and cell ID.
- **Chips** for home or roaming registration and for mobile data; the data chip links to Settings.
- **Mobile data card**: on/off switch, IP address, how long it's been connected (or offline),
  live download and upload speed, a chart of the last 3 minutes (hover for exact values), and
  data used this session, today, this month and in total.
- **SIM card**, **Device** and **Messages** cards: SIM state, number, IMSI, ICCID and SMS
  storage; model, firmware, IMEI and USB details; message counts and the latest message.

The header shows the connection state on every tab. While the modem restarts it says so, and
the page notices by itself when it's back.

## Messages

A chat-style view: conversations on the left (with search), the thread on the right, and a
composer at the bottom. Start a new conversation with the pencil button, and delete a whole
conversation from its header. Long messages are split and merged for you.

## USSD

A phone-style screen with a dialer keypad. Dial a code such as `*123#`; replies appear on the
screen, and when the network opens a menu you answer it with the keypad. Long menus scroll
inside the screen. You can also type: digits, `*` and `#`, Enter to send, Delete to erase.

## AT Console

A terminal for raw AT commands, with quick-command buttons and history (up and down arrows).
Useful for anything the UI doesn't cover; see the [HTTP API](api.md) for scripting.

## Storage

The microSD card in the stick: browse folders, preview photos, download files, upload by button
or drag and drop (with progress), rename, delete, make folders, and eject the card safely.
See [Memory card](memory-card.md).

## Settings

- **Mobile data**: keep it connected or not, the APN (with PAP/CHAP), and a connection test.
- **Network operator**: scan for networks and pick one, or go back to automatic.
- **Network mode**: automatic, prefer 3G or 2G, or 3G or 2G only.
- **Device**: radio on/off (airplane mode), the SIM's own number, the SMS centre, the stick's
  start mode (virtual CD or straight to modem), and a restart button.

## Token

If the service runs with `--token`, the page asks for the token once and remembers it in the
browser. See [Security](security.md).

---

<sub>[← README](../README.md) · **Web UI** · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
