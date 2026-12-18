import json
import re
import subprocess
from pathlib import Path

DRIVER = re.compile(r"failed to pin framebuffer|not enough memory for command submission|"
                    r"REG_WAIT|GPU (?:reset|fault|hang)|ring .*timeout|amdgpu.*(?<![A-Za-z])(?:timeouts?|faults?|errors?)(?![A-Za-z])|"
                    r"VM_L2_PROTECTION_FAULT|page fault.*gpu|device lost from bus|"
                    r"SMU is in hanged state|SMU: bus error|MES failed to respond", re.I)
OOM = re.compile(r"oom.kill|out of memory|killed process|memory cgroup out of memory", re.I)
INTEREST = re.compile(r"amdgpu|gpu memory|drm.*error|cache|flash.att|offload|rocm|vulkan|"
                      r"library=|context|truncat|error|memory|\b500\b|runner|parallel", re.I)


def classify(message):
    if DRIVER.search(message):
        return "driver"
    if OOM.search(message):
        return "oom"
    if re.search(r"truncat(?:ing|ed).*(prompt|input)", message, re.I):
        return "truncation"
    if INTEREST.search(message):
        return "diagnostic"


def journal(since=None, previous=False, *, cursor=None):
    """since is CLOCK_MONOTONIC seconds for this boot; ts remains epoch seconds.

    cursor is optional mutable polling state, owned by a single log reader.
    Advance it only after a successful complete read, including unclassified rows.
    """
    args = ["journalctl", "--no-pager", "-q", "-o", "json", "-b", "-1" if previous else "0",
            "--output-fields=MESSAGE,_SYSTEMD_UNIT,_TRANSPORT,_COMM"]
    if previous:
        args += ["-n", "20000"]
    elif cursor is not None and cursor.get("value"):
        args += ["--after-cursor", cursor["value"]]
    args += ["_TRANSPORT=kernel", "+", "_SYSTEMD_UNIT=ollama.service", "+",
             "_COMM=ollama", "+", "_COMM=gnome-shell", "+", "_SYSTEMD_UNIT=systemd-oomd.service"]
    events = []
    try:
        if since is not None and previous:
            raise ValueError("A current-boot monotonic cutoff cannot filter a previous boot")
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "").lower()
        proc = subprocess.run(args, timeout=8 if previous or not (cursor and cursor.get("value")) else 2,
                              capture_output=True, text=True)
        if proc.returncode:
            return [], proc.stderr.strip() or "journal unavailable"
        last_cursor = None
        for line in proc.stdout.splitlines():
            item = json.loads(line)
            if not previous:
                if str(item["_BOOT_ID"]).replace("-", "").lower() != boot:
                    raise ValueError("Unexpected boot ID in current-boot journal")
                last_cursor = item["__CURSOR"]
                if since is not None and int(item["__MONOTONIC_TIMESTAMP"]) / 1e6 < since:
                    continue
            msg = str(item.get("MESSAGE", ""))
            kind = classify(msg)
            if kind:
                events.append(dict(ts=int(item["__REALTIME_TIMESTAMP"]) / 1e6,
                                   source=item.get("_COMM") or item.get("_TRANSPORT"),
                                   kind=kind, message=msg[:2048]))
        error = proc.stderr.strip() or None
        if cursor is not None and not previous and not error and last_cursor:
            cursor["value"] = last_cursor
        return events, error
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        # Never discard already parsed severe events because a later row is malformed.
        return events, str(exc)
