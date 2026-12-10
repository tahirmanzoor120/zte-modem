"""Raw USB access to the modem's AT port through libusb.

macOS has no driver for ZTE's vendor-specific serial interfaces, so no /dev/cu.* port appears.
We claim the interface ourselves and talk over its bulk endpoints.
"""
import logging
import os
import time

import usb.backend.libusb1
import usb.core
import usb.util

log = logging.getLogger("zte.usb")

ZTE_VID = 0x19D2
CDROM_PIDS = {0x2000}  # "ZeroCD" mode: the stick pretends to be an installer CD
LIBUSB_PATHS = ("/opt/homebrew/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib")


def get_backend():
    for path in LIBUSB_PATHS:
        if os.path.exists(path):
            return usb.backend.libusb1.get_backend(find_library=lambda _name, p=path: p)
    backend = usb.backend.libusb1.get_backend()
    if backend is None:
        raise RuntimeError("libusb not found; install it with: brew install libusb")
    return backend


def find_device(backend):
    return usb.core.find(idVendor=ZTE_VID, backend=backend)


def _active_config(dev):
    try:
        return dev.get_active_configuration()
    except usb.core.USBError:
        dev.set_configuration()
        return dev.get_active_configuration()


def _bulk(intf, direction):
    return usb.util.find_descriptor(
        intf,
        custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == direction
        and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK,
    )


class UsbAtPort:
    """A claimed USB interface used as a byte pipe."""

    def __init__(self, dev, iface):
        self.dev, self.iface = dev, iface
        intf = _active_config(dev)[(iface, 0)]
        self.ep_in = _bulk(intf, usb.util.ENDPOINT_IN)
        self.ep_out = _bulk(intf, usb.util.ENDPOINT_OUT)
        if self.ep_in is None or self.ep_out is None:
            raise ValueError(f"interface {iface} has no bulk endpoint pair")
        usb.util.claim_interface(dev, iface)
        self._released = False
        for ep in (self.ep_in, self.ep_out):  # recover from a transfer left stalled by an earlier session
            try:
                dev.clear_halt(ep)
            except usb.core.USBError:
                pass

    def read(self, timeout_ms=200):
        try:
            return bytes(self.ep_in.read(4096, timeout=timeout_ms))
        except usb.core.USBTimeoutError:
            return b""

    def write(self, data, timeout_ms=5000):
        self.ep_out.write(data, timeout=timeout_ms)

    def set_dtr(self, on):
        """CDC SET_CONTROL_LINE_STATE (DTR+RTS). Dropping DTR makes the modem hang up a data call."""
        self.dev.ctrl_transfer(0x21, 0x22, 0x03 if on else 0x00, self.iface, None, timeout=2000)

    def release(self):
        if not self._released:
            self._released = True
            try:
                usb.util.release_interface(self.dev, self.iface)
            except usb.core.USBError:
                pass

    def close(self):
        self.release()
        usb.util.dispose_resources(self.dev)


def _answers_at(port):
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and port.read(100):
        pass  # flush anything stale
    port.write(b"AT\r")
    buf, deadline = b"", time.monotonic() + 2.0
    while time.monotonic() < deadline:
        buf += port.read(200)
        if b"OK" in buf:
            return True
    return False


def open_at_port(dev, preferred=None, exclude=()):
    """Find the interface that answers AT. On the MF190 (19d2:0117) that is interface 1.
    `exclude` skips interfaces in use elsewhere (the data link's PPP port)."""
    cfg = _active_config(dev)
    vendor = [i.bInterfaceNumber for i in cfg if i.bAlternateSetting == 0 and i.bInterfaceClass == 0xFF]
    order = [preferred] if preferred is not None else [n for n in (1, 2, 0) if n in vendor] + vendor
    tried = set()
    for n in order:
        if n in tried or n in exclude:
            continue
        tried.add(n)
        try:
            port = UsbAtPort(dev, n)
        except (usb.core.USBError, ValueError, KeyError) as e:
            log.debug("interface %s unusable: %s", n, e)
            continue
        try:
            if _answers_at(port):
                log.info("AT port is USB interface %d", n)
                return port
        except usb.core.USBError as e:
            log.debug("interface %s probe failed: %s", n, e)
        port.release()
    raise RuntimeError(f"no USB interface answered AT (tried {sorted(tried)}); is another program using the modem?")
