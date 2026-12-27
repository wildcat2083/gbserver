"""Read-only bridge between the ROM and the lab. Call tick() after each pyboy.tick().

Run as a script with a menu number, this file does the checks and prints two
lines. It only reports up/down: no addresses, because the game may be public.
"""
import socket
import subprocess
import sys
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

    def tick(self):
        cmd = self.pyboy.memory[self.cmd]
        if cmd != self.seen:            # new request (or cleared)
            self.seen = cmd
            if self.proc:
                self.proc.kill()
                self.proc.wait()
                self.proc = None
            if cmd in MENU:
                self.proc = subprocess.Popen(self.command + [str(cmd)],
                                             stdout=subprocess.PIPE, text=True)
        if self.proc and self.proc.poll() is not None:
            lines = self.proc.stdout.read().splitlines()
            self.proc.stdout.close()
            self.proc = None
            if len(lines) == 2:
                # 0x4F = next line, 0x50 = end of string
                data = encode(lines[0][:17]) + [0x4F] + encode(lines[1][:17]) + [0x50]
                for i, byte in enumerate(data):
                    self.pyboy.memory[self.text + i] = byte
                self.pyboy.memory[self.result] = 1

if __name__ == "__main__":
    for label, check in MENU[int(sys.argv[1])]:
        print(f"{label}: {'UP' if check() else 'DOWN'}")
