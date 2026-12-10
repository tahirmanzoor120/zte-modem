<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · **Configuration** · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# Configuration

Options go after `./run.sh` (or `./install-agent.sh`, which passes them to the background service):

```sh
./run.sh --port 9000 --log-level DEBUG
```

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
| `--storage-dir` | off | For testing: serve this folder in the Storage tab instead of the memory card. |
| `--log-level` | `INFO` | Use `DEBUG` to log every AT command and modem response. |

The message database also stores settings (such as whether mobile data is on) and daily data usage.

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · **Configuration** · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
