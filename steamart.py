#!/usr/bin/env python3
"""Match non-Steam games to SteamGridDB entries. Read-only for now."""
import argparse
import json
import re
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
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


API = "https://www.steamgriddb.com/api/v2"


def load_api_key():
    env = Path(__file__).resolve().parent / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, _, value = line.partition("=")
            value = value.strip().strip("\"'")
            if key.strip() == "STEAMGRIDDB_API_KEY" and value:
                return value
    sys.exit(f"STEAMGRIDDB_API_KEY not found in {env}")


def clean_name(name):
    name = re.sub(r"\.exe$", "", name, flags=re.I).replace("_", " ")
    name = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", name)
    name = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z]|[0-9])", " ", name)
    return " ".join(name.split())


def search(query, key):
    request = urllib.request.Request(
        f"{API}/search/autocomplete/{urllib.parse.quote(query, safe='')}",
        headers={"Authorization": f"Bearer {key}", "User-Agent": "steamart/0.1"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response).get("data", [])


def normalize(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def load_overrides():
    path = Path(__file__).resolve().parent / "overrides.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        sys.exit(f"overrides.json is not valid JSON: {e}")
    if not isinstance(data, dict) or not all(type(v) is int for v in data.values()):
        sys.exit('overrides.json should look like {"Game Name.exe": 12345}')
    return data


def dry_run(games):
    key = load_api_key()
    overrides = load_overrides()
    for name, _ in games:
        if name in overrides:
            print(f"{name}\n  match:  id {overrides[name]} (from overrides.json)\n")
            continue
        query = clean_name(name)
        print(f"{name}\n  search: {query}")
        try:
            results = search(query, key)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                sys.exit("  SteamGridDB rejected the API key. Check .env")
            print(f"  error: HTTP {e.code} {e.reason}\n")
            continue
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"  error: {e}\n")
            continue
        wanted = normalize(query)
        match = next((r for r in results if wanted and normalize(r["name"]) == wanted), None)
        if match:
            print(f"  match:  {match['name']} (id {match['id']})\n")
        elif results:
            print("  no confident match, skipping. Candidates:")
            for r in results[:5]:
                print(f"    {r['id']:<9} {r['name']}")
            print()
        else:
            print("  no results, skipping\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="show what each game matches, download nothing")
    args = parser.parse_args()
    path = find_shortcuts_file()
    games = load_games(path)
    if args.dry_run:
        return dry_run(games)
    print(f"{path}\n{len(games)} non-Steam game(s)\n")
    for name, appid in games:
        print(f"{appid if appid is not None else 'no appid':<12} {name}")


if __name__ == "__main__":
    main()
