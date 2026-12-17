#!/usr/bin/env python3
"""Add SteamGridDB artwork to your non-Steam games in Steam."""
import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
import time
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


def parse_raw(data):
    """Parse keeping every byte, so the file can be written back unchanged."""
    pos = 0

    def read_string():
        nonlocal pos
        end = data.index(b"\x00", pos)
        value = data[pos:end]
        pos = end + 1
        return value

    def read_map():
        nonlocal pos
        items = []
        while True:
            kind = data[pos]
            pos += 1
            if kind == 0x08:
                return items
            key = read_string()
            if kind == 0x00:
                value = read_map()
            elif kind == 0x01:
                value = read_string()
            elif kind in (0x02, 0x07):
                size = 4 if kind == 0x02 else 8
                value = data[pos:pos + size]
                pos += size
            else:
                raise ValueError(f"unknown field type {kind:#x} at byte {pos}")
            items.append([kind, key, value])

    return read_map()


def dump_raw(items):
    out = bytearray()
    for kind, key, value in items:
        out += bytes([kind]) + key + b"\x00"
        if kind == 0x00:
            out += dump_raw(value)
        elif kind == 0x01:
            out += value + b"\x00"
        else:
            out += value
    return bytes(out) + b"\x08"


def shortcut_entries(root):
    for _, key, value in root:
        if key.lower() == b"shortcuts":
            for _, _, fields in value:
                lookup = {f[1].lower(): f for f in fields}
                if b"appid" in lookup:
                    appid = int.from_bytes(lookup[b"appid"][2], "little")
                    yield appid, fields, lookup.get(b"icon")


def is_image(value):
    path = Path(value)
    return path.suffix.lower() in (".png", ".jpg", ".jpeg", ".ico") and path.is_file()


def appids_with_icons(path):
    return {appid for appid, _, icon in shortcut_entries(parse_raw(path.read_bytes()))
            if icon and is_image(icon[2].decode(errors="replace").strip('"'))}


def find_icon_file(folder, appid):
    path = folder / f"{appid}_icon.png"
    return path if path.exists() else None


def save_icons(path, folder):
    data = path.read_bytes()
    root = parse_raw(data)
    if dump_raw(root) != data:
        print("shortcuts.vdf has an unexpected format, not touching it. Icons not set.")
        return
    have = appids_with_icons(path)
    changed = 0
    for appid, fields, icon in shortcut_entries(root):
        file = find_icon_file(folder, appid)
        if appid in have or not file:
            continue
        value = str(file).encode()
        if icon:
            icon[2] = value
        else:
            fields.append([0x01, b"icon", value])
        changed += 1
    if not changed:
        return
    shutil.copy2(path, path.with_name("shortcuts.vdf.bak"))
    temp = path.with_name("shortcuts.vdf.tmp")
    temp.write_bytes(dump_raw(root))
    temp.replace(path)
    print(f"Set {changed} icon(s). Backup saved as shortcuts.vdf.bak")


def steam_is_running():
    return subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode == 0


def close_steam(timeout=60):
    print("Closing Steam...")
    subprocess.run(["steam", "-shutdown"], capture_output=True)
    deadline = time.monotonic() + timeout
    while steam_is_running():
        if time.monotonic() > deadline:
            sys.exit("Steam didn't close. Exit it manually (Steam > Exit) and try again.")
        time.sleep(1)


def open_steam():
    print("Opening Steam...")
    subprocess.Popen(["steam"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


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


# label, filename suffix, API endpoint, extra query parameters
ART = [
    ("poster", "p", "grids", {"dimensions": "600x900"}),
    ("grid", "", "grids", {"dimensions": "460x215,920x430"}),
    ("hero", "_hero", "heroes", {}),
    ("logo", "_logo", "logos", {}),
]


def has_art(folder, stem):
    exts = (".png", ".jpg", ".jpeg", ".webp")
    return any((folder / (stem + ext)).exists() for ext in exts)


def find_image(endpoint, params, game_id, key):
    mimes = [("image/png", ".png")]
    if endpoint not in ("logos", "icons"):
        mimes.append(("image/jpeg", ".jpg"))
    for mime, ext in mimes:
        query = urllib.parse.urlencode({**params, "types": "static", "mimes": mime})
        results = api_get(f"{endpoint}/game/{game_id}?{query}", key)
        if results:
            return results[0]["url"], ext
    return None


def download(url, dest):
    request = urllib.request.Request(url, headers={"User-Agent": "steamart/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    temp = dest.with_name(dest.name + ".part")
    temp.write_bytes(data)
    temp.replace(dest)


def fetch_art(game_id, appid, folder, key, need_icon):
    art = ART + ([("icon", "_icon", "icons", {})] if need_icon else [])
    for label, suffix, endpoint, params in art:
        stem = f"{appid}{suffix}"
        if has_art(folder, stem):
            print(f"    {label}: already exists")
            continue
        try:
            found = find_image(endpoint, params, game_id, key)
            if not found:
                print(f"    {label}: none available")
                continue
            url, ext = found
            download(url, folder / (stem + ext))
            print(f"    {label}: saved {stem + ext}")
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"    {label}: failed ({e})")


def search(query, key):
    return api_get(f"search/autocomplete/{urllib.parse.quote(query, safe='')}", key)


def api_get(path, key):
    request = urllib.request.Request(
        f"{API}/{path}",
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


def run(games, folder, dry, have_icons):
    if not dry:
        folder.mkdir(exist_ok=True)
    key = load_api_key()
    overrides = load_overrides()
    for name, appid in games:
        if appid is None:
            print(f"{name}\n  no appid in shortcuts.vdf, skipping\n")
            continue
        need_icon = appid not in have_icons
        if not need_icon and all(has_art(folder, f"{appid}{a[1]}") for a in ART):
            print(f"{name}\n  already has all artwork, skipping\n")
            continue
        if name in overrides:
            game_id = overrides[name]
            print(f"{name}\n  match:  id {game_id} (from overrides.json)")
            if not dry:
                fetch_art(game_id, appid, folder, key, need_icon)
            print()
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
            print(f"  match:  {match['name']} (id {match['id']})")
            if not dry:
                fetch_art(match["id"], appid, folder, key, need_icon)
            print()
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
    if args.dry_run:
        run(load_games(path), path.parent / "grid", True, appids_with_icons(path))
        return
    load_api_key()  # fail on a missing key before closing Steam
    load_overrides()
    if steam_is_running():
        close_steam()
    try:
        folder = path.parent / "grid"
        run(load_games(path), folder, False, appids_with_icons(path))
        save_icons(path, folder)
    finally:
        open_steam()


if __name__ == "__main__":
    main()
