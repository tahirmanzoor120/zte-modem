"""Switch the stick from virtual-CD mode to modem mode by ejecting its CD (the stick reacts to SCSI eject)."""
import logging
import re
import subprocess

log = logging.getLogger("zte.modeswitch")


def zte_disks(product_name="ZTE WCDMA Technologies MSM"):
    out = subprocess.run(["ioreg", "-r", "-n", product_name, "-l", "-w0"], capture_output=True, text=True).stdout
    return sorted(set(re.findall(r'"BSD Name" = "(disk\d+)"', out)))


def eject_virtual_cd(product_name=None):
    """Eject the modem's virtual CD. Returns True if an eject was sent."""
    disks = zte_disks(product_name) if product_name else zte_disks()
    for disk in disks:
        r = subprocess.run(["diskutil", "eject", disk], capture_output=True, text=True)
        log.info("diskutil eject %s: %s", disk, (r.stdout or r.stderr).strip())
    return bool(disks)
