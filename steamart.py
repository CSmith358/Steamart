#!/usr/bin/env python3
"""List non-Steam games and their artwork appids. Read-only for now."""
import struct
import sys
from pathlib import Path


def parse_binary_vdf(data):
    pos = 0

    def read_string():
        nonlocal pos
        end = data.index(b"\x00", pos)
        value = data[pos:end].decode("utf-8", errors="replace")
        pos = end + 1
        return value

    def read_map():
        nonlocal pos
        result = {}
        while pos < len(data):
            kind = data[pos]
            pos += 1
            if kind == 0x08:
                break
            key = read_string().lower()
            if kind == 0x00:
                result[key] = read_map()
            elif kind == 0x01:
                result[key] = read_string()
            elif kind == 0x02:
                result[key] = struct.unpack_from("<i", data, pos)[0]
                pos += 4
            elif kind == 0x07:
                result[key] = struct.unpack_from("<Q", data, pos)[0]
                pos += 8
            else:
                raise ValueError(f"unknown field type {kind:#x} at byte {pos}")
        return result

    return read_map()


def find_shortcuts_file():
    root = Path.home() / ".steam/steam/userdata"
    files = sorted(root.glob("*/config/shortcuts.vdf"))
    if not files:
        sys.exit(f"No shortcuts.vdf found under {root}")
    if len(files) > 1:
        sys.exit("Multiple Steam users found:\n" + "\n".join(map(str, files)))
    return files[0]


def load_games(path):
    shortcuts = parse_binary_vdf(path.read_bytes()).get("shortcuts", {})
    games = []
    for entry in shortcuts.values():
        name = entry.get("appname", "<no name>")
        appid = entry.get("appid")
        games.append((name, None if appid is None else appid & 0xFFFFFFFF))
    return games


def main():
    path = find_shortcuts_file()
    games = load_games(path)
    print(f"{path}\n{len(games)} non-Steam game(s)\n")
    for name, appid in games:
        print(f"{appid if appid is not None else 'no appid':<12} {name}")


if __name__ == "__main__":
    main()
