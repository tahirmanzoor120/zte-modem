<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · **Security** · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# Security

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

## Memory card files

- Every path is resolved inside the card's mount point; anything that would leave it is refused.
- Files are downloaded as attachments. Only JPEG, PNG, GIF, WebP and BMP are shown inline (for
  photo previews), with a sandbox policy, so an HTML or SVG file on the card can never run as a
  page on this origin and call the API.

## Mobile data helper

`pppd` must run as root. `install-ppp-helper.sh` installs one root-owned script in
`/Library/PrivilegedHelperTools` and a sudoers rule that lets only your account run that script
without a password. The script accepts four commands (`check`, `run`, `up`, `down`), validates
every argument (a pseudo-terminal path, an interface name, IP addresses), and never runs anything
passed to it. Remove both with `sudo ./install-ppp-helper.sh --uninstall`.

## Logs

SMS text, USSD replies, USSD menu inputs (which can be PINs) and APN passwords are never written
to the log, even at `DEBUG` level.

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · **Security** · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
