# zte-modem

A headless service and web UI for the **ZTE MF190** USB modem on **macOS**.

Plug the stick in and the service finds it, switches it into modem mode and connects.
You get live network status, an SMS inbox and outbox, USSD and a raw AT console,
in your browser and through a small HTTP API.

No driver to install: macOS has none for this stick, so the service talks to the modem
directly over USB with libusb.

---

## Features

- **Hands-off connection.** Ejects the stick's virtual installer CD to put it into modem mode,
  finds the AT port by itself, and reconnects after a replug.
- **Live status.** Signal (dBm and bars), operator, registration, access technology, cell
  (LAC/CI), data attach, SIM state, IMSI, ICCID and SIM storage.
- **SMS.**
  - Sending and receiving in PDU mode, with its own encoder and decoder.
  - GSM 7-bit and Unicode (UCS-2), so Urdu, Arabic and emoji work.
  - Long messages are split into linked parts on send and merged on receive.
  - New messages arrive at once through the modem's `+CMTI` notifications.
  - Kept in a local SQLite database.
- **Webhook.** Optionally POST every received SMS as JSON to a URL you choose.
- **USSD.** Balance checks and menus, including replies to interactive menus.
- **AT console.** Send any AT command from the browser or the API.
- **Mobile data.** Dials the stick over PPP and makes it the Mac's internet connection, kept up
  and reconnected automatically. The dashboard shows the IP, uptime or downtime, live
  download and upload speed with a 3-minute chart, and data used per session, day and month.
- **Memory card.** Browse the stick's microSD card, preview photos, download, upload (drag
  and drop, with progress), rename, delete, make folders, and eject the card safely.
- **Network settings.** APN (with PAP/CHAP), a data-connection test, 2G/3G mode, operator
  scan and manual selection, airplane mode, SMS centre, and the SIM's own number.
- **Self-healing.** If the modem's AT port stops answering, the service drops it and reconnects.
- **Private logs.** SMS text, USSD replies and menu inputs (such as PINs) are never logged.
- **Safe by default.** Listens on localhost only and refuses cross-site requests,
  so a web page in your browser can't make it send SMS.
- **Runs in the background** as a macOS LaunchAgent, if you want it to.

## Requirements

| | |
|---|---|
| Modem | ZTE MF190 (USB `19d2:2000` in CD mode, `19d2:0117` in modem mode). Other ZTE sticks with a vendor-specific AT interface may work. |
| OS | macOS (Apple Silicon or Intel) |
| Software | Python 3.10+, [Homebrew](https://brew.sh) `libusb` |

## Quick start

```sh
brew install libusb
cd ~/Projects/Tools/zte-modem
./run.sh
```

Then open **http://localhost:8765**.

`run.sh` creates the virtual environment and installs dependencies on first run.
Any options you add are passed through to the service (see [Configuration](#configuration)).

## Mobile data

The stick can be this Mac's internet connection. macOS's built-in `pppd` does the dial-up, and
it must run as root, so mobile data needs a one-time setup:

```sh
sudo ./install-ppp-helper.sh             # install
sudo ./install-ppp-helper.sh --uninstall # remove
```

This installs `ppp-helper/zte-modem-ppp-helper` root-owned in `/Library/PrivilegedHelperTools`,
and adds `/etc/sudoers.d/zte-modem`, which lets your account (and only yours) run that one
script as root without a password. The helper does three things, and checks every argument:
it runs `pppd` on the pseudo-terminal the service provides, makes the link the primary
connection (routes and DNS), and removes those again when the link ends.

Then turn on **Keep mobile data connected** in Settings, or on the dashboard's Mobile data card.
The setting is remembered, so data comes back after a modem restart or a service restart.

While it's on:

- **All of the Mac's traffic** goes over the stick and counts against your mobile data. Wi-Fi
  and Ethernet stay connected but stop carrying traffic. Turn mobile data off to go back.
- If the link drops, it redials after 5 seconds, backing off to once a minute.
- Data use is counted from the `ppp0` interface and stored per day.

How it works: the modem's second vendor interface (#2) is its dial-up port. The service dials
`ATD*99#` there, then bridges the USB endpoints to a pseudo-terminal, because `pppd` needs a
tty and macOS offers no driver for this stick. To hang up it drops DTR (the MF190 ignores `+++`).

## Memory card

The MF190 has a microSD slot. In modem mode the stick exposes a card reader ("ZTE MMC Storage")
next to its virtual CD, and macOS mounts a card in it like any other disk. The Storage tab finds
that volume under the stick and works inside it: every path is resolved against the card and
refused if it would leave it. Uploads are written to a temporary file and renamed when complete,
so an interrupted upload never leaves half a file. Files are always downloaded as attachments;
only common image formats are shown inline, in a sandbox, so a file on the card can't run as a
web page. The card needs a file system macOS reads (FAT32 or exFAT, as phones use).

To try the tab without a card, start the service with `--storage-dir <folder>`.

## Running in the background

Install a LaunchAgent so the service starts at login and restarts if it stops:

```sh
./install-agent.sh                                     # default options
./install-agent.sh --webhook https://example.com/sms   # with options
./install-agent.sh --uninstall                         # remove it

tail -f ~/Library/Logs/zte-modem.log                   # follow the log
```

Run `./install-agent.sh` again to change options; it replaces the existing agent.

## Web UI

The page at `http://localhost:8765` has:

- **Status cards** for signal, network, SIM and device, refreshed every 10 seconds
- **Inbox and Sent** tabs, with delete and a **Sync** button that re-reads the SIM
- **Send SMS**, with a live count of characters, encoding and number of messages
- **USSD**, which keeps the session open for menu replies, plus a cancel button
- **AT console**
- **Mobile data** card: on/off, IP, connected or offline time, live speeds with a chart, and
  data used this session, today, this month and in total
- **Storage**: the microSD card's files, with upload, download, photo preview, rename, delete
  and new folder, plus free space and a safe-eject button
- **Settings**: mobile data on/off, APN and a data-connection test, network mode (2G/3G), operator scan and
  manual selection, radio on/off, the SIM's own number, SMS centre, the stick's start mode, and a restart button

It follows your system's light or dark appearance.

## Configuration

| Option | Default | Description |
|---|---|---|
| `--host` | `127.0.0.1` | Address to listen on. Anything other than loopback requires `--token`. |
| `--port` | `8765` | HTTP port. |
| `--token` | env `ZTE_MODEM_TOKEN` | Bearer token required for the API. |
| `--db` | `~/Library/Application Support/zte-modem/messages.db` | SQLite message store. |
| `--iface` | auto | USB interface of the AT port (`1` on the MF190). |
| `--webhook` | env `ZTE_MODEM_WEBHOOK` | URL that receives each incoming SMS as JSON. |
| `--delete-from-sim` | off | Delete messages from the SIM once they're stored locally. |
| `--poll` | `15` | Status refresh interval, in seconds. |
| `--log-level` | `INFO` | Use `DEBUG` to log every AT command and modem response. |

## API

All endpoints return JSON. `POST` and `DELETE` requests must send `Content-Type: application/json`.

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/status` | | Device, SIM, signal, network and SMS storage |
| `GET` | `/api/messages` | | Messages; query `direction=in\|out`, `limit` (default 200) |
| `POST` | `/api/messages` | `{"to", "text"}` | Send an SMS |
| `DELETE` | `/api/messages/{id}` | | Delete a message locally and from the SIM |
| `POST` | `/api/messages/sync` | | Read the SIM now; returns the number of new messages |
| `POST` | `/api/ussd` | `{"code"}` | Run a USSD code or menu reply and wait for the answer |
| `POST` | `/api/ussd/cancel` | | End the USSD session |
| `POST` | `/api/at` | `{"command"}` | Send a raw AT command |
| `GET` | `/api/settings` | | APN, data session, network mode, operator selection, radio, SMS centre |
| `POST` | `/api/settings/apn` | `{"apn", "type", "auth", "username", "password"}` | Set the APN (`type` `IP`/`IPV6`, `auth` `none`/`pap`/`chap`) |
| `GET` | `/api/data` | | Mobile data state: IP, uptime, speeds, usage and the last 3 minutes of samples |
| `POST` | `/api/data` | `{"on": true}` | Turn mobile data on (kept connected) or off |
| `POST` | `/api/settings/own-number` | `{"number": "+1555…"}` | Store the SIM's own number (on the SIM, or on this Mac if the SIM refuses); empty clears it |
| `GET` | `/api/storage` | | Memory card state (`ready`, `no_card`, `unmounted`, `unreadable`, `no_reader`), name, size and free space |
| `GET` | `/api/storage/files?path=/DCIM` | | List a folder (`&hidden=1` includes hidden files) |
| `GET` | `/api/storage/download?path=/DCIM/a.jpg` | | Download a file (`&preview=1` shows JPEG/PNG/GIF/WebP/BMP inline) |
| `POST` | `/api/storage/upload?path=/DCIM&name=a.jpg` | raw file bytes | Upload with `Content-Type: application/octet-stream`; add `&overwrite=1` to replace |
| `POST` | `/api/storage/mkdir` | `{"path": "/", "name": "Photos"}` | Make a folder |
| `POST` | `/api/storage/rename` | `{"path": "/a.jpg", "name": "b.jpg"}` | Rename a file or folder |
| `DELETE` | `/api/storage/files?path=/old` | | Delete a file, or a folder with everything in it |
| `POST` | `/api/storage/mount`, `/api/storage/eject` | | Mount the card, or unmount it so it can be removed |
| `POST` | `/api/data/test` | | Open a data session, report the IP, close it again |
| `POST` | `/api/settings/network-mode` | `{"mode"}` | `auto`, `prefer_3g`, `prefer_2g`, `3g` or `2g` |
| `POST` | `/api/network/scan` | | List operators in range (takes up to a few minutes) |
| `POST` | `/api/network/select` | `{"plmn", "act"}` | Register on an operator; `{"plmn": null}` for automatic |
| `POST` | `/api/settings/radio` | `{"on"}` | Radio on, or off for airplane mode |
| `POST` | `/api/settings/smsc` | `{"number"}` | Set the SMS centre |
| `POST` | `/api/device/reboot` | | Restart the modem; it reconnects by itself in about 15 seconds |
| `POST` | `/api/settings/usb-mode` | `{"cd_enabled"}` | Whether the stick shows its virtual CD when plugged in (stored in the stick) |

### Examples

```sh
# Status
curl -s localhost:8765/api/status

# Received messages
curl -s 'localhost:8765/api/messages?direction=in&limit=20'

# Send an SMS
curl -s -X POST localhost:8765/api/messages \
  -H 'Content-Type: application/json' \
  -d '{"to": "+15551234567", "text": "Hello from the modem"}'

# USSD
curl -s -X POST localhost:8765/api/ussd \
  -H 'Content-Type: application/json' \
  -d '{"code": "*123#"}'

# Raw AT command
curl -s -X POST localhost:8765/api/at \
  -H 'Content-Type: application/json' \
  -d '{"command": "AT+CSQ"}'
```

<details>
<summary>Sample <code>/api/status</code> response</summary>

```json
{
  "service": { "state": "connected", "message": "ZTE CORPORATION MF190", "since": "2026-01-15T09:30:00+00:00" },
  "device": { "usb_id": "19d2:0117", "at_interface": 1, "manufacturer": "ZTE CORPORATION",
              "model": "MF190", "firmware": "…", "imei": "…" },
  "sim": { "state": "READY", "imsi": "…", "iccid": "…", "number": null },
  "network": {
    "signal": { "csq": 18, "dbm": -77, "bars": 3 },
    "registration": "home", "registered": true,
    "operator": "Example Mobile", "operator_code": "00101", "technology": "GSM",
    "lac": "1A2B", "cell_id": "3C4D",
    "data": { "registration": "home", "attached": true }
  },
  "sms_storage": { "memory": "SM", "used": 0, "total": 50 },
  "updated_at": "2026-01-15T09:30:00+00:00"
}
```

`service.state` is one of `starting`, `no_device`, `switching`, `connecting`, `connected`,
`disconnected`, `rebooting` or `error`.

</details>

<details>
<summary>Sample message</summary>

```json
{
  "id": 12,
  "ids": [12, 13],
  "direction": "in",
  "number": "MyBank",
  "text": "…",
  "timestamp": "2026-01-15T09:41:22+00:00",
  "stored_at": "2026-01-15T09:41:37+00:00",
  "status": "received",
  "parts": 2,
  "total_parts": 2,
  "complete": true,
  "on_sim": true,
  "meta": null
}
```

A long message received in several parts is returned as one entry: `ids` lists the parts,
and deleting any of them deletes the whole message.

</details>

### Webhook

With `--webhook URL`, each received SMS is POSTed once all its parts have arrived:

```json
{
  "event": "sms.received",
  "id": 12,
  "from": "+15551234567",
  "text": "Hello",
  "timestamp": "2026-01-15T09:41:22+00:00"
}
```

Failed deliveries are logged and not retried.

## Security

By default the service is only reachable from this Mac. Because any web page open in your
browser can still send requests to `localhost`, the API also:

- requires `Content-Type: application/json` on `POST` and `DELETE`, which makes browsers ask
  permission first (a CORS preflight); the service never grants it
- refuses requests whose `Origin` is a different site
- checks that the `Host` header is `localhost`, which blocks DNS-rebinding attacks

To reach it from other devices, listen on another address and set a token:

```sh
./run.sh --host 0.0.0.0 --token "$(openssl rand -hex 24)"
curl -H "Authorization: Bearer <token>" http://<mac-ip>:8765/api/status
```

The web UI asks for the token once and remembers it in the browser.
Remember that anyone holding the token can send SMS and run any AT command.

## How it works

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

## Troubleshooting

**State stays at `switching`.** The virtual CD hasn't mounted yet, or the eject failed. Eject
the stick's virtual CD (usually named after the carrier that sold the stick) in Finder, or unplug and replug the stick.

**`no USB interface answered AT`.** Another program has the modem open. Only one program can
use the AT port at a time, so stop any other AT tool, or quit the background agent with
`./install-agent.sh --uninstall`.

**SIM shows `SIM failure`.** No SIM, a badly seated one, or an unsupported type. Power the
stick down (unplug it) before inserting the SIM.

**Registration says `not registered`.** Give it a minute after a replug. The MF190 is a 3G
stick (UMTS 2100 MHz, plus GSM). Operators whose 3G uses other bands (for example 850 MHz)
only reach it over 2G, so it needs that operator's 2G coverage.

**New SMS stop arriving.** The SIM is full (`sms_storage.used` = `total`). Delete messages,
or run with `--delete-from-sim`.

**USSD says "the network did not complete the USSD request".** The modem accepted the code,
but the network rejected or dropped it. Some operators answer by SMS instead, so check the inbox.
If the same code works with the SIM in a phone, run with `--log-level DEBUG` and look at the
`+CUSD` lines in the log.

**Status stops updating / commands time out.** The MF190 occasionally wedges its AT
interface. After two unanswered commands the service drops the port and reconnects; the log
shows "AT port stopped responding". If it keeps happening, unplug and replug the stick.

**Mobile data says "Setup needed".** Run `sudo ./install-ppp-helper.sh` once (see Mobile data).

**Mobile data keeps reconnecting.** Check the APN in Settings with mobile data off, using
"Test connection". With `--log-level DEBUG` the log shows `pppd`'s own messages.

**No internet after turning mobile data off.** The helper removes its routes and DNS when the
link ends. If the service was killed hard, run
`sudo /Library/PrivilegedHelperTools/zte-modem-ppp-helper down`, or toggle Wi-Fi.

**Storage says "No memory card" with a card inserted.** Reseat the card, or use Restart modem in
Settings: some sticks only look for a card when they start.

**Debugging.** `--log-level DEBUG` logs every AT command, response and unsolicited message.

## Limitations

- Mobile data needs the one-time root setup above, and is IPv4 only.
- On EDGE the link is slow (a few hundred kbit/s at best).
- Voice calls aren't handled; incoming calls are only logged.
- Received multipart messages are merged by sender, reference number and part count. If one
  sender reuses a reference number, two messages can very rarely be merged by mistake.

## Project layout

```
zte_modem/
  __main__.py     command-line entry point
  transport.py    libusb access and AT-port detection
  modeswitch.py   find the stick's CD and card reader; eject the CD to switch into modem mode
  at.py           AT command channel and unsolicited-message routing
  pdu.py          SMS PDU encoder and decoder (GSM 7-bit, UCS-2, multipart)
  store.py        SQLite message store
  service.py      modem lifecycle, status, SMS and USSD
  ppp.py          mobile data: dial, USB-to-pty bridge, pppd supervision, traffic stats
  storage.py      memory card: find the card's volume, safe file operations inside it
  server.py       HTTP API and request protections
  ui.html         web UI
tests/
  test_pdu.py     PDU tests, including published reference messages
  test_storage.py memory-card file operations, including path-escape attempts
run.sh            start the service (creates the virtual environment on first run)
install-agent.sh  install or remove the LaunchAgent
install-ppp-helper.sh  one-time root setup for mobile data
ppp-helper/       the root helper that runs pppd and sets routes and DNS
```

## Development

```sh
.venv/bin/python -m unittest -v   # tests
./run.sh --log-level DEBUG        # run in the foreground with full AT logging
```

Only one instance can hold the modem at a time. If the LaunchAgent is installed, remove it
first with `./install-agent.sh --uninstall`, and reinstall it when you're done.
