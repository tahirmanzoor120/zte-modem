"""Find the stick's storage units, and switch it from virtual-CD mode to modem mode by ejecting its CD
(the stick reacts to SCSI eject)."""
import logging
import re
import subprocess

log = logging.getLogger("zte.modeswitch")
PRODUCT = "ZTE WCDMA Technologies MSM"
CDROM, DISK = 5, 0  # SCSI peripheral device types


def storage_units(product_name=PRODUCT):
    """The stick's SCSI logical units: [{"lun", "type", "product", "disks"}]. On the MF190, LUN 0 is the
    virtual CD and LUN 1 the microSD reader ("MMC Storage"); "disks" is empty when the reader has no card."""
    out = subprocess.run(["ioreg", "-r", "-n", product_name, "-l", "-w0"], capture_output=True, text=True, timeout=10).stdout
    units, cur = [], None
    for line in out.splitlines():
        if m := re.search(r"\+-o IOSCSILogicalUnitNub@(\d+)", line):
            cur = {"lun": int(m.group(1)), "type": None, "product": None, "disks": []}
            units.append(cur)
        elif cur is None:
            continue
        elif (m := re.search(r'"Peripheral Device Type" = (\d+)', line)) and cur["type"] is None:
            cur["type"] = int(m.group(1))
        elif (m := re.search(r'"Product Identification" = "([^"]*)"', line)) and cur["product"] is None:
            cur["product"] = m.group(1).strip()
        elif m := re.search(r'"BSD Name" = "(disk\w+)"', line):
            if m.group(1) not in cur["disks"]:
                cur["disks"].append(m.group(1))
    return units


def zte_disks(product_name=PRODUCT):
    """Whole-disk BSD names of the stick's virtual CD (never the memory card)."""
    disks = set()
    for u in storage_units(product_name):
        if u["type"] == CDROM:
            disks.update(re.match(r"disk\d+", d).group(0) for d in u["disks"])
    return sorted(disks)


def eject_virtual_cd(product_name=PRODUCT):
    """Eject the modem's virtual CD. Returns True if an eject was sent."""
    disks = zte_disks(product_name)
    for disk in disks:
        r = subprocess.run(["diskutil", "eject", disk], capture_output=True, text=True)
        log.info("diskutil eject %s: %s", disk, (r.stdout or r.stderr).strip())
    return bool(disks)
