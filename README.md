# D1 Alpha Community

Play the December 2013 Destiny pre-alpha offline on Windows, using a custom
build of the Xenia Canary emulator and a local replacement for the original
game servers.

**This is a test build.** Character selection, Orbit, destinations chosen in
the game's own Director, movement, combat and reloading work on the
development PC. Complete missions, all dialogue, PvP, multiplayer and other
hardware are not verified yet.

## Install

1. Download the latest ZIP from [d1-alpha-releases](https://github.com/Mikey970/d1-alpha-releases/releases)
   and extract it into a folder with a short path, such as `C:\Games\D1Alpha`
   (not Program Files or OneDrive).
2. Run `Setup.cmd` (if SmartScreen appears: **More info → Run anyway**) and select your untouched
   `Destiny (Dec 3, 2013 prototype).rar`. **The game is not included.**
3. Run `Play D1 Alpha.cmd`, pick a Guardian and press **Play**.

You need Windows 10/11 x64, an AVX-capable CPU, a DirectX 12 GPU and about
25 GB free. The emulator, servers, Python, Node, PowerShell and 7-Zip are all
bundled. An Xbox controller is recommended; keyboard controls are listed in
the launcher's Help page and in `README.txt`.

## Reporting problems

Open an issue with:

- what you did and what happened,
- your CPU, GPU and Windows version,
- the logs (launcher **Help → Open logs**), zipped.

## Repository layout

| Path | Contents |
|---|---|
| `tools/d1a` | Installer, launcher, runtime/process control and the package builder |
| `source/backend` | Local game server source and npm lockfile |
| `source/api` | Local API server |
| `source/emulator` | Xenia source overlays, base patch and build notes |
| `patches` | Byte patches and manifests that setup applies to your own game copy |
| `tests` | Installer and package checks |

See [BUILD.md](BUILD.md) to build a package and [VALIDATION.md](VALIDATION.md)
for what the current release was checked against.

## Legal

Unofficial fan preservation project. Not affiliated with or endorsed by Bungie
or Activision. Destiny is a trademark of Bungie, Inc. This repository and its
releases contain no game files; you supply your own copy. Third-party licenses
are in `licenses/`.
