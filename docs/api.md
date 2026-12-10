<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · **HTTP API** · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# HTTP API

- [Endpoints](#endpoints)
  - [Status](#status)
  - [SMS](#sms)
  - [USSD and AT commands](#ussd-and-at-commands)
  - [Mobile data](#mobile-data)
  - [Memory card](#memory-card)
  - [Settings and device](#settings-and-device)
- [Examples](#examples)
- [Webhook](#webhook)

All endpoints return JSON. `POST` and `DELETE` requests must send `Content-Type: application/json`;
the one exception is a memory-card upload, which sends the raw file as `application/octet-stream`.
Both make browsers ask permission before a cross-site request (see [Security](security.md)).
If the service runs with `--token`, send `Authorization: Bearer <token>`.

## Endpoints

### Status

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/status` | | Device, SIM, signal, network and SMS storage |

### SMS

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/messages` | | Messages; query `direction=in\|out`, `limit` (default 200) |
| `POST` | `/api/messages` | `{"to", "text"}` | Send an SMS |
| `DELETE` | `/api/messages/{id}` | | Delete a message locally and from the SIM |
| `POST` | `/api/messages/sync` | | Read the SIM now; returns the number of new messages |

### USSD and AT commands

| Method | Path | Body | Description |
|---|---|---|---|
| `POST` | `/api/ussd` | `{"code"}` | Run a USSD code or menu reply and wait for the answer |
| `POST` | `/api/ussd/cancel` | | End the USSD session |
| `POST` | `/api/at` | `{"command"}` | Send a raw AT command |

### Mobile data

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/data` | | Mobile data state: IP, uptime, speeds, usage and the last 3 minutes of samples |
| `POST` | `/api/data` | `{"on": true}` | Turn mobile data on (kept connected) or off |
| `POST` | `/api/data/test` | | Open a data session, report the IP, close it again |

### Memory card

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/storage` | | Memory card state (`ready`, `no_card`, `unmounted`, `unreadable`, `no_reader`), name, size and free space |
| `GET` | `/api/storage/files?path=/DCIM` | | List a folder (`&hidden=1` includes hidden files) |
| `GET` | `/api/storage/download?path=/DCIM/a.jpg` | | Download a file (`&preview=1` shows JPEG/PNG/GIF/WebP/BMP inline) |
| `POST` | `/api/storage/upload?path=/DCIM&name=a.jpg` | raw file bytes | Upload with `Content-Type: application/octet-stream`; add `&overwrite=1` to replace |
| `POST` | `/api/storage/mkdir` | `{"path": "/", "name": "Photos"}` | Make a folder |
| `POST` | `/api/storage/rename` | `{"path": "/a.jpg", "name": "b.jpg"}` | Rename a file or folder |
| `DELETE` | `/api/storage/files?path=/old` | | Delete a file, or a folder with everything in it |
| `POST` | `/api/storage/mount`, `/api/storage/eject` | | Mount the card, or unmount it so it can be removed |

### Settings and device

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/settings` | | APN, data session, network mode, operator selection, radio, SMS centre |
| `POST` | `/api/settings/apn` | `{"apn", "type", "auth", "username", "password"}` | Set the APN (`type` `IP`/`IPV6`, `auth` `none`/`pap`/`chap`) |
| `POST` | `/api/settings/own-number` | `{"number": "+1555…"}` | Store the SIM's own number (on the SIM, or on this Mac if the SIM refuses); empty clears it |
| `POST` | `/api/settings/network-mode` | `{"mode"}` | `auto`, `prefer_3g`, `prefer_2g`, `3g` or `2g` |
| `POST` | `/api/network/scan` | | List operators in range (takes up to a few minutes) |
| `POST` | `/api/network/select` | `{"plmn", "act"}` | Register on an operator; `{"plmn": null}` for automatic |
| `POST` | `/api/settings/radio` | `{"on"}` | Radio on, or off for airplane mode |
| `POST` | `/api/settings/smsc` | `{"number"}` | Set the SMS centre |
| `POST` | `/api/device/reboot` | | Restart the modem; it reconnects by itself in about 15 seconds |
| `POST` | `/api/settings/usb-mode` | `{"cd_enabled"}` | Whether the stick shows its virtual CD when plugged in (stored in the stick) |

## Examples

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
    "operator": "Example Mobile", "operator_code": "00101", "technology": "EDGE",
    "lac": "1A2B", "cell_id": "3C4D",
    "data": { "registration": "home", "attached": true }
  },
  "sms_storage": { "memory": "SM", "used": 0, "total": 50 },
  "data_link": { "state": "connected", "ip": "10.…", "rate": { "rx": 36000, "tx": 9000 }, "…": "…" },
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

## Webhook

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

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · **HTTP API** · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
