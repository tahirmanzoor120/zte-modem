<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · **Troubleshooting** · [Development](development.md)</sub>

# Troubleshooting

- [State stays at `switching`](#state-stays-at-switching)
- [`no USB interface answered AT`](#no-usb-interface-answered-at)
- [SIM shows `SIM failure`](#sim-shows-sim-failure)
- [Registration says `not registered`](#registration-says-not-registered)
- [New SMS stop arriving](#new-sms-stop-arriving)
- [USSD says "the network did not complete the USSD request"](#ussd-says-the-network-did-not-complete-the-ussd-request)
- [Status stops updating / commands time out](#status-stops-updating--commands-time-out)
- [Mobile data says "Setup needed"](#mobile-data-says-setup-needed)
- [Mobile data keeps reconnecting](#mobile-data-keeps-reconnecting)
- [No internet after turning mobile data off](#no-internet-after-turning-mobile-data-off)
- [Storage says "No memory card" with a card inserted](#storage-says-no-memory-card-with-a-card-inserted)
- [Debugging](#debugging)

## State stays at `switching`

The virtual CD hasn't mounted yet, or the eject failed. Eject
the stick's virtual CD (usually named after the carrier that sold the stick) in Finder, or unplug and replug the stick.

## `no USB interface answered AT`

Another program has the modem open. Only one program can
use the AT port at a time, so stop any other AT tool, or quit the background agent with
`./install-agent.sh --uninstall`.

## SIM shows `SIM failure`

No SIM, a badly seated one, or an unsupported type. Power the
stick down (unplug it) before inserting the SIM.

## Registration says `not registered`

Give it a minute after a replug. The MF190 is a 3G
stick (UMTS 2100 MHz, plus GSM). Operators whose 3G uses other bands (for example 850 MHz)
only reach it over 2G, so it needs that operator's 2G coverage.

## New SMS stop arriving

The SIM is full (`sms_storage.used` = `total`). Delete messages,
or run with `--delete-from-sim`.

## USSD says "the network did not complete the USSD request"

The modem accepted the code,
but the network rejected or dropped it. Some operators answer by SMS instead, so check the inbox.
If the same code works with the SIM in a phone, run with `--log-level DEBUG` and look at the
`+CUSD` lines in the log.

## Status stops updating / commands time out

The MF190 occasionally wedges its AT
interface. After two unanswered commands the service drops the port and reconnects; the log
shows "AT port stopped responding". If it keeps happening, unplug and replug the stick.

## Mobile data says "Setup needed"

Run `sudo ./install-ppp-helper.sh` once (see [Mobile data](mobile-data.md)).

## Mobile data keeps reconnecting

Check the APN in Settings with mobile data off, using
"Test connection". With `--log-level DEBUG` the log shows `pppd`'s own messages.

## No internet after turning mobile data off

The helper removes its routes and DNS when the
link ends. If the service was killed hard, run
`sudo /Library/PrivilegedHelperTools/zte-modem-ppp-helper down`, or toggle Wi-Fi.

## Storage says "No memory card" with a card inserted

Reseat the card, or use Restart modem in
Settings: some sticks only look for a card when they start.

## Debugging

`--log-level DEBUG` logs every AT command, response and unsolicited message.

---

<sub>[← README](../README.md) · [Web UI](web-ui.md) · [Mobile data](mobile-data.md) · [Memory card](memory-card.md) · [Configuration](configuration.md) · [HTTP API](api.md) · [Security](security.md) · [How it works](how-it-works.md) · **Troubleshooting** · [Development](development.md)</sub>
