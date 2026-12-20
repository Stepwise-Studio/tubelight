"""Read-only smoke test for a signed-in, isolated Android companion on one USB device."""
import re
import subprocess
import time
import xml.etree.ElementTree as ET

PACKAGE = "studio.stepwise.tubelight.isolatedcheck"
ACTIVITY = PACKAGE + "/studio.stepwise.tubelight.MainActivity"


def adb(*args):
    return subprocess.check_output(["adb", "-d", *args], timeout=20)


def screen():
    # UI trees can contain messages. Keep them in memory and retain only known labels.
    raw = adb("exec-out", "uiautomator", "dump", "/dev/tty")
    end = b"</hierarchy>"
    if end not in raw:
        return {}
    root = ET.fromstring(raw[:raw.index(end) + len(end)])
    controls = {}
    for node in root.iter("node"):
        attrs = node.attrib
        if attrs["package"] != PACKAGE:
            continue
        for key in ("text", "content-desc"):
            label = attrs[key].split(",")[0]
            if label in {"Inbox", "Vault", "Tubelight", "Search", "Starred files"}:
                controls[label] = attrs["bounds"]
    return controls


def wait_for(*labels):
    for _ in range(6):
        controls = screen()
        if all(label in controls for label in labels):
            return controls
        time.sleep(1)
    raise RuntimeError("Missing expected controls on isolated build: " + ", ".join(labels))


def tab(controls, label):
    left, top, right, bottom = map(int, re.findall(r"\d+", controls[label]))
    adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))


def check():
    for _ in range(2):
        adb("shell", "am", "force-stop", PACKAGE)
        adb("shell", "am", "start", "-W", "-n", ACTIVITY)
        inbox = wait_for("Tubelight", "Search", "Vault")
        tab(inbox, "Vault")
        vault = wait_for("Starred files", "Inbox")
        tab(vault, "Inbox")
        wait_for("Tubelight", "Search", "Vault")
        print("PASS: signed-in cold launch, vault, return to inbox")


if __name__ == "__main__":
    check()
