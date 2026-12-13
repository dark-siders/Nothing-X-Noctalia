# nothing-x

A [Noctalia](https://noctalia.dev) v5 plugin that controls CMF / Nothing earbuds from the bar: per-bud battery, noise control, transparency, equalizer presets, and a connection card. The earbuds are driven over RFCOMM with Nothing's own vendor protocol, so the Nothing X phone app is not required.

Tested on **CMF Buds 2a** (firmware 1.0.1.60, channel 6). Other CMF / Nothing models use the same protocol family, but their command set and presets may differ.

## Features

- **Noise control**: ANC, transparency, off; ANC levels High / Adaptive / Mid / Low.
- **Battery**: left bud, right bud, and the case (the case reports a level only while the lid is open).
- **Equalizer**: Balanced, Rock, Electronic, Pop, Vocals, Classical (the list depends on the model).
- **Bar widget**: glyph plus the lowest earbud level; left click opens the panel, right click forces a refresh.
- **Panel**: large battery readout, noise mode, presets, connect and disconnect.
- **Connection card**: a Nothing-style layer card that appears when the buds connect or the case opens and hides itself after a few seconds.
- **Idle-friendly**: while the earbuds are disconnected the daemon only asks BlueZ for the device state now and then; no RFCOMM link is kept open.

All Bluetooth work lives in a small Python daemon (standard library only). The Luau side renders the UI and sends commands over a Unix socket, so a stuck Bluetooth link can never block the bar.

## Screenshot

<p align="center">
  <img src="assets/Screen.png" alt="Nothing X panel: connected CMF Buds 2a, noise mode, and equalizer presets" width="900">
</p>

## Requirements

- Noctalia **5.5+** (the plugin declares `plugin_api = 48`) with plugins enabled.
- NixOS or any system with BlueZ; the earbuds must be paired (`bluetoothctl devices`).
- Python 3.10+ and the BlueZ tools `bluetoothctl` / `sdptool` (the `bluez` package).
- Bluetooth enabled:

```nix
hardware.bluetooth.enable = true;
services.bluetooth.enable = true;
```

## Installation

### Flake + Home Manager

Add the repository as a flake input:

```nix
{
  inputs.nothing-x.url = "git+https://altlinux.space/dark-siders/Nothing-X-Noctalia.git";
}
```

Import the module and enable the plugin:

```nix
{ inputs, ... }:
{
  imports = [ inputs.nothing-x.homeManagerModules.default ];

  programs.nothing-x.enable = true;
}
```

The module has to be imported **into Home Manager** (`home-manager.sharedModules` or `home.nix`), not into the NixOS module list: in a NixOS evaluation it only declares the options and warns that nothing will be applied.

What it does:

1. When Noctalia itself is configured through its Home Manager module (`programs.noctalia.enable = true`), it adds the repository as a `path` plugin source and enables `dark_siders/nothing-x`.
2. When that module provides `extraPackages` (Noctalia's own module), `python3` and `bluez` go there; otherwise they go into `home.packages`.
3. When Noctalia's config is managed by hand (`settings.toml`, dotfiles) with `programs.noctalia.enable` off, the source has to be registered manually:

```toml
[plugins]
enabled = [ "dark_siders/nothing-x" ]

[[plugins.source]]
name = "nothing-x"
kind = "path"
enabled = true
```

The `location` field of this block must point at the directory where the repository is cloned; no concrete path is shown here on purpose.

After rebuilding, add the widget to a bar (**Settings → Bar → Add widget → Nothing X**), or configure it by hand:

```toml
[widget.nothing_x]
type = "dark_siders/nothing-x:buds"

[bar.default]
end = ["nothing_x"]
```

The panel opens when the widget is clicked. Bind a compositor shortcut to open it elsewhere, for example in niri:

```kdl
binds {
  Mod+X { spawn "noctalia" "msg" "panel-toggle" "dark_siders/nothing-x:panel"; }
}
```

### Published version through a git source

If you do not need the flake, the repository can be registered as a Noctalia **git source**: Noctalia clones it and updates it on demand. The repository root contains `catalog.toml` for that.

```sh
noctalia msg plugins source add nothing-x git https://altlinux.space/dark-siders/Nothing-X-Noctalia.git
noctalia msg plugins update nothing-x
noctalia msg plugins enable dark_siders/nothing-x
```

The same source in `settings.toml`:

```toml
[[plugins.source]]
name = "nothing-x"
kind = "git"
location = "https://altlinux.space/dark-siders/Nothing-X-Noctalia.git"
enabled = true
```

A git source needs `git` in `PATH`. Noctalia keeps the clone in `~/.local/state/noctalia/plugins/sources/nothing-x` and only sees pushed commits: local edits are ignored. Use `kind = "path"` (see below) while developing and `git` for everyday use.

### Manual, without the module

1. Add the **repository root** (the directory containing `nothing-x/`) as a `path` plugin source in **Settings → Plugins → Add source**, or write it into `settings.toml` (see the `kind = "path"` block above).
2. Enable **Nothing X**.
3. Make sure Noctalia can see `python3` and `bluetoothctl`. On NixOS:

```nix
environment.systemPackages = with pkgs; [ python3 bluez ];
# or, with Home Manager:
# home.packages = with pkgs; [ python3 bluez ];
```

If Noctalia is managed by its own Home Manager module, the same packages can go into `programs.noctalia.extraPackages` (that option only exists in the module shipped by the Noctalia repository, not in upstream Home Manager).

## Settings

The plugin settings live under **Settings → Plugins → Nothing X** (the gear on the plugin row). With Noctalia's Home Manager module they can be set declaratively:

```nix
programs.noctalia.settings.plugin_settings."dark_siders/nothing-x" = {
  device_mac = "AA:BB:CC:DD:EE:FF"; # empty = auto-detect
  poll_seconds = 30;
  auto_connect = true;
  popup_enabled = true;
  popup_seconds = 4;
  accent = "#D71921";
};
```

With a hand-written `settings.toml` it is the same block:

```toml
[plugin_settings."dark_siders/nothing-x"]
device_mac = "AA:BB:CC:DD:EE:FF"
poll_seconds = 30
auto_connect = true
popup_enabled = true
popup_seconds = 4
accent = "#D71921"
```

| Key | Default | Meaning |
| --- | --- | --- |
| `device_mac` | empty | Earbuds MAC. Empty auto-detects a paired Nothing / CMF device. |
| `device_name` | empty | Optional name fragment used during auto-detection. |
| `rfcomm_channel` | `0` | Manual RFCOMM channel. `0` detects it over SDP. Only needed when detection picks the wrong channel. |
| `poll_seconds` | `30` | How often battery and mode are read while connected. |
| `auto_connect` | `true` | Reconnect the earbuds when the daemon starts. |
| `popup_enabled` | `true` | Show the card on connection and case open. |
| `popup_seconds` | `4` | How long the card stays on screen (2–15). |
| `accent` | `#D71921` | Accent color for the widget, panel, and card. |
| `log_frames` | `true` | Log every protocol frame to `daemon.log` (debugging). |

The widget also has its own settings: `bar_battery` (lowest bud, left, right, case, or no percentage) and `bar_glyph` (a Tabler glyph).

## Fonts

The plugin bundles **Doto** (SIL OFL, `assets/fonts/Doto.ttf`), a dot-matrix face used for numbers and technical captions. It is always used and needs no installation.

The full Nothing look uses **Ndot 55**, **Ndot 57**, and **Nothing Type**. These are proprietary, so they are not shipped. Put files you own under these names:

```
nothing-x/assets/fonts/Ndot55.ttf
nothing-x/assets/fonts/Ndot57.ttf
nothing-x/assets/fonts/NothingType.ttf
```

With the Home Manager module, pass them declaratively:

```nix
programs.nothing-x.fonts = {
  "Ndot55.ttf" = ./fonts/Ndot55.ttf;
  "Ndot57.ttf" = ./fonts/Ndot57.ttf;
  "NothingType.ttf" = ./fonts/NothingType.ttf;
};
```

Without them everything still works on Doto and the system grotesk; the panel shows a hint about the missing faces.

## Debugging

Plugin data directory: `~/.local/state/noctalia/plugins/data/dark_siders/nothing-x` (holds `state.json`, `daemon.sock`, `daemon.log`). After installation the plugin itself is materialized under `~/.local/state/noctalia/plugins/materialized/...`; for manual runs it is easier to use the checkout:

```bash
STATE=~/.local/state/noctalia/plugins/data/dark_siders/nothing-x
CLI=./nothing-x/bin/nothingxd

# current snapshot
python3 -B "$CLI" status --state-dir "$STATE"

# last lines of daemon.log
python3 -B "$CLI" log --state-dir "$STATE" --lines 80

# discovered Nothing / CMF devices
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"devices"}'

# switch ANC
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"set_anc","mode":"anc","level":"adaptive"}'

# change the sound preset
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"set_eq","preset":"rock"}'

# stop the daemon
python3 -B "$CLI" stop --state-dir "$STATE"
```

`rpc` autostarts the daemon unless `--no-autostart` is given. To watch the log live, run the daemon in a terminal:

```bash
./nothing-x/bin/nothingxd daemon --device-mac AA:BB:CC:DD:EE:FF --log-frames
```

### Troubleshooting

| Symptom | Check |
| --- | --- |
| `not_paired` | The buds are not paired: `bluetoothctl devices`, then pair them in the Bluetooth settings. |
| `audio_disconnected` | The device is paired but the audio profile is down. Connect the buds in the system settings. |
| `connect_failed` | The buds are off or held by a phone. Disconnect them there and retry. |
| `daemon_unreachable` | `python3` or `bluetoothctl` is missing from Noctalia's `PATH`; check that the packages from `programs.nothing-x.packages` (or `home.packages`) are actually installed. |
| Case battery shows `--` | Normal when the lid is closed; the case reports a level only while open. |
| Connected in Bluetooth but no data | Inspect `daemon.log`. If RFCOMM does not open, set `rfcomm_channel` manually (for example `6`). |
| Empty panel/card | Verify the plugin is enabled and the daemon answers `status`; Luau errors are in the Noctalia log. |
| Plugin missing from Noctalia's list | Noctalia's config is managed by hand: add `[[plugins.source]]` and the `enabled` entry to `settings.toml` (see Installation). |
| Warning that the module was imported into NixOS | Move the `inputs.nothing-x.homeManagerModules.default` import from the NixOS module list into Home Manager (`home-manager.sharedModules` or `home.nix`). |

## Limitations

- One device at a time; multipoint is not tracked.
- Firmware updates and gesture settings are not supported.
- The card is positioned for a top bar (`margins.top = 46` in `plugin.toml`); adjust the margin for bottom bars.
- ANC levels and EQ presets are model-dependent: the list lives in `bin/nothingx/protocol.py`.

## Layout

The repository root contains `catalog.toml`, the plugin index used by Noctalia git sources.

```
nothing-x/
├── plugin.toml            manifest: settings, widget, panel, layer, service
├── widget.luau            bar widget
├── panel.luau             panel
├── popup.luau             connection card (layer)
├── service.luau           service: daemon, state channel, popup
├── lib/                   shared Luau modules (paths, fonts, UI primitives)
├── translations/          en.json, ru.json
├── assets/fonts/          Doto + OFL
├── bin/nothingxd          daemon CLI wrapper
├── bin/nothingx/          protocol, BlueZ, RFCOMM, daemon, RPC
└── tests/                 offline protocol tests
```

Frame format, commands, and parsers are documented in [docs/protocol_en.md](docs/protocol_en.md).

## License

Plugin code is MIT-licensed. Doto is distributed under the SIL Open Font License 1.1 (`assets/fonts/Doto-OFL.txt`).
