# zte-modem

Headless service and web UI for a ZTE MF190 USB modem on macOS: status, SMS inbox/outbox, sending SMS
(Unicode and multipart included), USSD and a raw AT console, over a local HTTP API.

macOS has no driver for the stick's serial ports, so the service talks to the AT port directly over USB
with libusb. It also switches the stick out of its virtual-CD mode by itself and reconnects after a replug.

## Run

```sh
brew install libusb        # once
./run.sh                   # UI + API on http://localhost:8765
./run.sh --help            # options: --webhook URL, --delete-from-sim, --token, --host, --port, --db
```

To keep it running in the background while you're logged in:

```sh
./install-agent.sh                  # or: ./install-agent.sh --webhook https://example.com/sms
./install-agent.sh --uninstall
tail -f ~/Library/Logs/zte-modem.log
```

Only one program can hold the modem's AT port at a time, so stop the service before using another AT tool.

Messages are kept in `~/Library/Application Support/zte-modem/messages.db`. They stay on the SIM too
(50 slots) unless you start with `--delete-from-sim`; when the SIM is full, new SMS stop arriving.

## API

| Method | Path | Body | |
|---|---|---|---|
| GET | `/api/status` | | device, SIM, signal, network, SMS storage |
| GET | `/api/messages?direction=in\|out&limit=200` | | multipart messages come merged |
| POST | `/api/messages` | `{"to": "+15551234567", "text": "..."}` | send an SMS |
| DELETE | `/api/messages/{id}` | | deletes locally and from the SIM |
| POST | `/api/messages/sync` | | re-read the SIM now |
| POST | `/api/ussd` | `{"code": "*123#"}` | waits for the network's reply; also used for menu replies |
| POST | `/api/ussd/cancel` | | end a USSD session |
| POST | `/api/at` | `{"command": "AT+CSQ"}` | raw AT command |

POST and DELETE need `Content-Type: application/json`. Example:

```sh
curl -s localhost:8765/api/status
curl -s -X POST -H 'Content-Type: application/json' -d '{"command":"AT+CSQ"}' localhost:8765/api/at
```

With `--webhook URL`, each received SMS (once all its parts arrive) is POSTed as
`{"event": "sms.received", "id", "from", "text", "timestamp"}`.

## Security

It listens on 127.0.0.1 only by default. A web page open in your browser can't drive it: API calls
must be JSON (so browsers need a CORS preflight, which is never granted), cross-site `Origin`s are
refused, and the `Host` header must be localhost (blocks DNS rebinding). Listening on another address
(`--host 0.0.0.0`) requires `--token`, sent as `Authorization: Bearer <token>`.

## Tests

```sh
.venv/bin/python -m unittest -v
```
