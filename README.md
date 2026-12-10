# zte-modem

A headless service and web UI for the **ZTE MF190** USB modem on **macOS**.

Plug the stick in and the service finds it, switches it into modem mode and connects.
You get live network status, SMS, USSD, mobile data for your Mac, the stick's memory card
and a raw AT console, in your browser and through a small HTTP API.

No driver to install: macOS has none for this stick, so the service talks to the modem
directly over USB with libusb.

**Contents:** [Features](#features) · [Requirements](#requirements) · [Quick start](#quick-start) ·
[Running in the background](#running-in-the-background) · [Documentation](#documentation) ·
[Limitations](#limitations)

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
Any options you add are passed through to the service (see [Configuration](docs/configuration.md)).

To use the stick as your Mac's internet connection, there's a one-time setup: see
[Mobile data](docs/mobile-data.md).

## Running in the background

Install a LaunchAgent so the service starts at login and restarts if it stops:

```sh
./install-agent.sh                                     # default options
./install-agent.sh --webhook https://example.com/sms   # with options
./install-agent.sh --uninstall                         # remove it

tail -f ~/Library/Logs/zte-modem.log                   # follow the log
```

Run `./install-agent.sh` again to change options; it replaces the existing agent.

## Documentation

| Page | What's in it |
|---|---|
| [Web UI](docs/web-ui.md) | Every tab and what it shows |
| [Mobile data](docs/mobile-data.md) | Using the stick as the Mac's internet connection: one-time setup, how it stays connected |
| [Memory card](docs/memory-card.md) | Browsing and transferring files on the stick's microSD card |
| [Configuration](docs/configuration.md) | Command-line options |
| [HTTP API](docs/api.md) | All endpoints by topic, curl examples, sample responses, webhook |
| [Security](docs/security.md) | What protects the API, the card files and the root helper |
| [How it works](docs/how-it-works.md) | USB interfaces, mode switching, the AT channel, PPP and the card reader |
| [Troubleshooting](docs/troubleshooting.md) | Fixes for common problems |
| [Development](docs/development.md) | Project layout, tests and debugging |

## Limitations

- Mobile data needs a [one-time root setup](docs/mobile-data.md), and is IPv4 only.
- On EDGE the link is slow (a few hundred kbit/s at best).
- Voice calls aren't handled; incoming calls are only logged.
- Received multipart messages are merged by sender, reference number and part count. If one
  sender reuses a reference number, two messages can very rarely be merged by mistake.
