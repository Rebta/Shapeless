# Installing Shapeless

Shapeless is a desktop widget & liquid-glass UI platform built for **KDE Plasma 6 (Wayland / Qt 6)**.

It ships as a **lean core** (Clock & Pomodoro, Music Player, Mailbox & Alerts, Settings Hub, and the 6-step Setup Wizard) so you do not pull in extra bloat you do not use. Optional applets (**osu! Profile**, **Anime Planning**, **Steam Library**, **Market Portfolio**, **AI Companion**) and **Custom Themes** can be installed at any time as standalone packages.

---

## 1. Requirements

- **Desktop Environment:** KDE Plasma 6 on Wayland (`kwin_wayland`)
- **Python:** 3.11+ (automatically isolated inside a dedicated `.venv`; `uv` is used automatically if installed, otherwise standard `python3 -m venv`)
- **Qt 6 & KDE Frameworks runtime libraries:** `qt6-base`, `qt6-declarative`, `qt6-multimedia`, `layer-shell-qt`, `kwindowsystem`, `kconfig`

### System Dependencies by Distribution

<details>
<summary><strong>Arch Linux / CachyOS / EndeavourOS</strong></summary>

```bash
# Core runtime (usually already present on KDE Plasma 6)
sudo pacman -S --needed python qt6-base qt6-declarative qt6-multimedia layer-shell-qt kwindowsystem kconfig

# Optional: only needed if you compile the native KWin 6 Liquid Glass blur/refraction plugin
sudo pacman -S --needed base-devel cmake ninja extra-cmake-modules kwin qt6-shadertools vulkan-headers
```

</details>

<details>
<summary><strong>Fedora KDE / Nobara</strong></summary>

```bash
# Core runtime
sudo dnf install python3 python3-pip qt6-qtbase qt6-qtdeclarative qt6-qtmultimedia layer-shell-qt kf6-kwindowsystem kf6-kconfig

# Optional: only needed to build the KWin 6 Liquid Glass plugin
sudo dnf install cmake ninja-build gcc-c++ extra-cmake-modules kwin-devel qt6-qtshadertools-devel
```

</details>

<details>
<summary><strong>Debian / Ubuntu / Kubuntu / KDE Neon</strong></summary>

```bash
# Core runtime
sudo apt install python3 python3-venv python3-pip qt6-base-dev qml6-module-qtquick liblayershellqtinterface6

# Optional: only needed to build the KWin 6 Liquid Glass plugin
sudo apt install build-essential cmake ninja-build extra-cmake-modules kwin-dev qt6-shader-tools
```

</details>

---

## 2. Installation Methods

### Option A: Universal Linux Archive (`.zip` or `.tar.zst` — Recommended, No Root Required for Core)

Copy and paste this command in a terminal to download **Shapeless Beta 0.2**, install it into `~/.local/opt/shapeless`, and open the Setup Wizard automatically:

```bash
mkdir -p ~/shapeless-install && cd ~/shapeless-install && \
curl -fLO https://github.com/Rebta/Shapeless/releases/download/v0.2-beta/shapeless-0.2-beta-linux-x86_64.zip && \
unzip -o shapeless-0.2-beta-linux-x86_64.zip && \
cd shapeless-0.2-beta && \
./packaging/universal/install.sh && \
~/.local/bin/shapeless --setup
```

Or if you downloaded the `.tar.zst` archive manually:

```bash
tar --zstd -xf shapeless-0.2-beta-linux-x86_64.tar.zst
cd shapeless-0.2-beta
./packaging/universal/install.sh && ~/.local/bin/shapeless --setup
```

**Installer flags:**

| Flag | What it does |
| --- | --- |
| *(none)* | Installs core Shapeless into `~/.local/opt/shapeless`, creates an isolated `.venv`, registers `shapeless` & `shapeless-cli` in `~/.local/bin`, installs the desktop launcher, and registers the user-local KWin Window Tracker script. **Zero `sudo` required.** |
| `--with-kwin-plugin` | Also compiles and installs the native C++ **KWin 6 Liquid Glass** refraction/blur plugin into `/usr/lib/qt6/plugins/kwin/effects/plugins/` (prompts for `sudo`/`pkexec`, and installs a pacman rebuild hook on Arch-based distros). |
| `--with-ai` | Also installs Python dependencies for the optional Local AI Companion (`[ai]` extras). |
| `--prefix <dir>` | Installs into a custom directory instead of `~/.local/opt/shapeless`. |

Make sure `~/.local/bin` is in your `PATH` (add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` or `~/.zshrc` if `shapeless` is not found in a new terminal).

---

### Option B: Arch Linux / CachyOS Native Package (`PKGBUILD`)

From the repository root (or extracted source tree):

```bash
cd packaging/arch
makepkg -si
```

This builds and installs Shapeless to `/opt/shapeless`, compiles the KWin 6 Liquid Glass effect, installs `/etc/pacman.d/hooks/90-shapeless-kwin-glass.hook` so KWin ABI updates automatically trigger a rebuild, and puts `shapeless` and `shapeless-cli` in `/usr/bin`.

---

### Option C: From Source (Developers)

```bash
git clone https://github.com/Rebta/Shapeless.git
cd Shapeless
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
./scripts/launch_smart_widgets.sh --setup
```

To build your own distributable core tarball and standalone optional widget packs:

```bash
./packaging/universal/build_bundle.sh --core-only --out ./dist
```

---

## 3. First Launch & Setup Wizard

Start Shapeless from your KDE Application Launcher (**Shapeless**) or terminal:

```bash
shapeless
```

On first launch, Shapeless opens the **6-Sheet Setup Wizard** automatically (you can re-open it anytime with `shapeless --setup` or from **Settings Hub → System**):

1. **System & Integrations** — Verifies KDE Plasma 6 Wayland + KWin Window Tracker, offers one-click KWin 6 Liquid Glass plugin install, and guides you through loading the Chromium browser bridge extension (`extensions/youtube-media-bridge/`) for YouTube & YouTube Music live sync.
2. **AI Companion Tier** — Automatically probes your CPU, RAM, GPU VRAM, and disk (`shapeless-cli hardware-check`) and locks tiers your hardware cannot safely run:
   - **No AI (0 MB)** — Pure widget suite, zero AI overhead.
   - **Lightest AI** — Tiny local model (~1–2 GB) with optional cloud/Antigravity (`agy`) terminal offloading helper.
   - **Medium AI (GPU)** — Dedicated GPU inference when sufficient VRAM is detected.
   - **Strong AI (Smart Hybrid)** — Automatically computes an optimal GPU/CPU layer split (`-ngl`) for large local models.
3. **Appearance & Theme Presets** — Quick toggles for presets (Liquid Glass, Matte Frost, Obsidian Flat, Tactile Soft), sharp square vs. rounded corners, tint color, and transparency, plus an **Advanced** toggle for full neumorphic lighting & inner panel rounding controls.
4. **Widgets & Layout** — Enable/disable widgets, choose the **Dev Layout** preset or customize anchor zones, multi-monitor targets, and grouped clusters.
5. **Hotspots & Shortcuts** — Configure screen-edge hotspots, auto-hide behavior, and global KDE shortcuts.
6. **API & Account Setup** — Dynamically shows only the credentials needed for the optional applets you enabled (e.g., osu! OAuth, MyAnimeList, Steam, Gmail/cTrader).

---

## 4. Managing Optional Widgets & Custom Themes

Optional first-party widgets (`shapeless-widget-osu`, `shapeless-widget-anime`, `shapeless-widget-steam`, `shapeless-widget-market`, `shapeless-widget-ai`) and community widgets ship as `.shapeless-widget` archives.

```bash
# Install or remove an optional / community widget
shapeless-cli install-widget shapeless-widget-osu-1.2.0.shapeless-widget
shapeless-cli list-widgets
shapeless-cli uninstall-widget shapeless-widget-osu

# Scaffold & package your own widget (add --with-backend for Python services)
shapeless-cli new-widget my-widget --name "My Widget" --anchor top_right
shapeless-cli pack-widget ./my-widget --out ./dist
```

Custom themes support two tiers:
- **Tier A (`.shapeless-theme`)** — Safe, data-only visual presets (colors, tint, blur, rounding, neumorphism, shadows) shareable directly from **Settings Hub → Appearance**.
- **Tier B (`.shapeless-theme-pack`)** — Full shader & QML chrome overrides (requires explicit opt-in with `--trust-code`).

```bash
# Import / export / create custom themes
shapeless-cli import-theme my-preset.shapeless-theme
shapeless-cli import-theme arcane.shapeless-theme-pack --trust-code
shapeless-cli export-theme my-preset --out ./dist
shapeless-cli new-theme my-custom-theme --name "My Custom Theme" --base-style glassy
```

---

## 5. Useful Runtime Commands

```bash
shapeless                 # Start Shapeless (opens Setup Wizard on first run)
shapeless --setup         # Open the 6-Sheet Setup Wizard
shapeless --settings      # Open the Settings Hub directly
shapeless --restart       # Cleanly restart all widgets & services
shapeless --stop          # Stop the running Shapeless daemon
shapeless-cli hardware-check  # Print detected CPU/RAM/VRAM & AI tier eligibility
```

---

## 6. Browser Extension Setup (Optional)

For full **YouTube Music** track/lyrics sync and **Gmail** mailbox actions:

1. Open Chromium, Brave, Vivaldi, Edge, or Helium and navigate to `chrome://extensions`.
2. Enable **Developer mode** (top-right).
3. Click **Load unpacked** and select:
   - Universal install: `~/.local/opt/shapeless/extensions/youtube-media-bridge`
   - Arch package install: `/opt/shapeless/extensions/youtube-media-bridge`

---

## 7. Community & Support

- **Discord:** https://discord.gg/RKnhFxPhMB
- **Support on Ko-fi:** https://ko-fi.com/rebta

---

## 8. Uninstalling

### Universal Tarball Install

```bash
~/.local/opt/shapeless/packaging/universal/uninstall.sh
```

This stops Shapeless, unregisters the KWin scripts/plugin, removes launchers and `~/.local/opt/shapeless`, and preserves your personal settings in `~/.config/smart-widgets` (delete that folder manually if you want a full wipe).

### Arch / CachyOS Package

```bash
sudo pacman -R shapeless
```

---

## 9. Troubleshooting

- **`shapeless: command not found` after universal install:** Add `~/.local/bin` to your `PATH` (`export PATH="$HOME/.local/bin:$PATH"`) or launch via `~/.local/bin/shapeless`.
- **Widgets show translucent fallback instead of liquid glass refraction:** Install the optional KWin 6 Liquid Glass plugin (`./packaging/universal/install.sh --with-kwin-plugin` or via Setup Wizard Sheet 1), then enable **Shapeless Glass** in **KDE System Settings → Window Management → Desktop Effects**.
- **KWin updated and glass effect stopped loading:** On Arch/CachyOS, the installed pacman hook rebuilds it automatically. On other distros, re-run `~/.local/opt/shapeless/scripts/install_kwin_glass_plugin.sh`.
- **Logs:** Runtime logs are written to `~/.local/share/smart-widgets/smart-widgets.log`.

