<sub>[← README](../README.md) · [Web UI](web-ui.md) · **Mobile data** · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>

# Mobile data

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

Related: [Troubleshooting mobile data](troubleshooting.md#mobile-data-says-setup-needed) ·
the `/api/data` endpoints in the [HTTP API](api.md#mobile-data).

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · **Mobile data** · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)</sub>
