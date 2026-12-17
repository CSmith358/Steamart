# steamart

Adds artwork from [SteamGridDB](https://www.steamgriddb.com) to your non-Steam games in Steam: poster, grid, hero, logo and icon.

## Features

- Reads your games from Steam's `shortcuts.vdf`
- Only accepts a match if the name lines up, otherwise skips the game
- Never overwrites existing artwork
- Backs up `shortcuts.vdf` before setting icons
- `--dry-run` to preview matches

## Install

Needs Python 3 and a free [SteamGridDB API key](https://www.steamgriddb.com/profile/preferences/api). No pip packages.

```bash
git clone https://github.com/CSmith358/steamart.git
cd steamart
echo "STEAMGRIDDB_API_KEY=your_key" > .env
```

## Usage

Preview matches:

```bash
python3 steamart.py --dry-run
```

Download and apply (closes Steam and reopens it when done, so quit any running games first):

```bash
python3 steamart.py
```

To pick a match yourself, create `overrides.json` with the game's name in Steam and its SteamGridDB ID:

```json
{"MyGame_v1.3.exe": 12345}
```

## Notes

- Built with AI assistance
- Tested on Linux Mint 22.3 with 5 non-Steam games.
- If the game cannot be found on [SteamGridDB](https://www.steamgriddb.com), it will skip it.
- Expects Steam at `~/.steam/steam` with one user account. Flatpak Steam will not work.
