"""Bridge between the ROM and the lab. Call tick() after each pyboy.tick().

Run as a script with a menu number, this file does the checks and prints two
lines. No addresses are shown, because the game may be public.

Actions (5-7) only run with NETCONTROL=1, at most once per COOLDOWN seconds
across all rooms, using an SSH key that the Pi-holes limit to these commands.
"""
import os
import socket
import subprocess
import sys
import time
import json
from collections import defaultdict
from pathlib import Path

# addresses live outside the repo; anything missing just shows DOWN
H = defaultdict(lambda: "unset.invalid")
try:
    H.update(json.loads((Path(__file__).resolve().parent.parent / "gbserver-data" / "netbridge.json").read_text()))
except (OSError, ValueError):
    pass

def dns(server, name="pi.hole"):
    r = subprocess.run(["dig", "@" + server, name, "+short", "+time=1", "+tries=1"],
                       capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip())

def port(host, number):
    try:
        with socket.create_connection((host, number), timeout=1):
            return True
    except OSError:
        return False

# menu number -> two (label, check) pairs; the game can only pick from this list
MENU = {
    1: [("dns", lambda: dns(H["dns"])), ("dns2", lambda: dns(H["dns2"]))],
    2: [("DC", lambda: port(H["dc"], 389)), ("DC2", lambda: port(H["dc2"], 389))],
    3: [("NAS", lambda: port(H["nas"], 445)), ("PROXMOX", lambda: port(H["proxmox"], 8006))],
    4: [("INTERNET", lambda: port("1.1.1.1", 443)),
        ("LOOKUPS", lambda: dns(H["dns"], "cloudflare.com"))],
}

DATA = Path(__file__).resolve().parent.parent / "gbserver-data"
COOLDOWN = 300
ACTIONS = {5: "pause", 6: "dns", 7: "dns2"}

def remote(name, command):
    try:
        r = subprocess.run(["ssh", "-i", str(DATA / "netcontrol_key"), "-o", "BatchMode=yes",
                            "-o", "ConnectTimeout=3", "netctl@" + H[name], command],
                           capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0

def action(number):
    """Run one action and return the two lines to show."""
    import fcntl  # Linux only; imported here so the Windows build still loads
    if os.getenv("NETCONTROL") != "1":
        return "Controls are off", "on this server"
    with open(DATA / "netcontrol.stamp", "a+") as stamp:
        try:
            fcntl.flock(stamp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "Someone else is", "using controls"
        stamp.seek(0)
        try:
            left = COOLDOWN - (time.time() - float(stamp.read()))
        except ValueError:
            left = 0
        if left > 0:
            return "Cooling down", f"wait {int(left) + 1} sec"

        def used():
            stamp.seek(0)
            stamp.truncate()
            stamp.write(str(time.time()))
            stamp.flush()

        if ACTIONS[number] == "pause":
            used()
            done = [remote("dns", "pause"), remote("dns2", "pause")]
            if all(done):
                return "Ads allowed for", "60 seconds"
            return ("Only one paused" if any(done) else "Pause FAILED"), "Check the lab"

        target = ACTIONS[number]
        other = "dns2" if target == "dns" else "dns"
        if not dns(H[other]):
            return f"{other} is DOWN", "Not restarting"
        used()
        if remote(target, "restart"):
            for _ in range(8):
                if dns(H[target]):
                    return f"{target} restarted", "All is well"
                time.sleep(1)
        return f"{target} restart", "FAILED"

def encode(text):
    """ASCII to the game's character set (letters, digits, space, colon)."""
    out = []
    for c in text:
        if "A" <= c <= "Z":
            out.append(0x80 + ord(c) - ord("A"))
        elif "a" <= c <= "z":
            out.append(0xA0 + ord(c) - ord("a"))
        elif c.isdigit():
            out.append(0xF6 + int(c))
        else:
            out.append({":": 0x9C}.get(c, 0x7F))
    return out

class NetBridge:
    def __init__(self, pyboy, sym_path):
        self.pyboy = pyboy
        syms = {}
        with open(sym_path) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[1].startswith("wNet"):
                    syms[parts[1]] = int(parts[0].split(":")[1], 16)
        self.cmd, self.result, self.text = syms["wNetCmd"], syms["wNetResult"], syms["wNetText"]
        self.command = [sys.executable, __file__]
        self.proc = None
        self.seen = 0
        self.running = 0

    def tick(self):
        cmd = self.pyboy.memory[self.cmd]
        if cmd != self.seen:            # new request (or cleared)
            self.seen = cmd
            if self.proc and self.running not in ACTIONS:  # never cut an action off
                self.proc.kill()
                self.proc.wait()
                self.proc = None
            if self.proc is None and (cmd in MENU or cmd in ACTIONS):
                self.running = cmd
                self.proc = subprocess.Popen(self.command + [str(cmd)],
                                             stdout=subprocess.PIPE, text=True)
        if self.proc and self.proc.poll() is not None:
            lines = self.proc.stdout.read().splitlines()
            self.proc.stdout.close()
            self.proc = None
            # a late reply to an abandoned request is dropped
            if len(lines) == 2 and self.pyboy.memory[self.cmd] == self.running:
                # 0x4F = next line, 0x50 = end of string
                data = encode(lines[0][:17]) + [0x4F] + encode(lines[1][:17]) + [0x50]
                for i, byte in enumerate(data):
                    self.pyboy.memory[self.text + i] = byte
                self.pyboy.memory[self.result] = 1

if __name__ == "__main__":
    number = int(sys.argv[1])
    if number in ACTIONS:
        print(*action(number), sep="\n")
    else:
        for label, check in MENU[number]:
            print(f"{label}: {'UP' if check() else 'DOWN'}")
