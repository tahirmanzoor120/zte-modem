<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · **Development**</sub>

# Development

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

## Tests and debugging

```sh
.venv/bin/python -m unittest -v   # tests
./run.sh --log-level DEBUG        # run in the foreground with full AT logging
```

Only one instance can hold the modem at a time. If the LaunchAgent is installed, remove it
first with `./install-agent.sh --uninstall`, and reinstall it when you're done.

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · **Development**</sub>
