# Shapeless

<p align="center">
  <img src="assets/branding/shapeless_logo.svg" alt="Shapeless Logo" width="96" />
</p>

<p align="center">
  <strong>Adaptive Liquid-Glass &amp; Neumorphic Desktop Widget Suite for KDE Plasma 6 (Wayland)</strong>
</p>

<p align="center">
  <a href="INSTALL.md"><strong>Installation Guide</strong></a> &bull;
  <a href="https://discord.gg/RKnhFxPhMB"><strong>Discord Community</strong></a> &bull;
  <a href="https://ko-fi.com/rebta"><strong>Support on Ko-fi</strong></a>
</p>

---

## Highlights

- **4 Visual Themes + Custom Theme Engine:** Ships with **Tactile Soft** (default, crisp and readable out of the box), **Glassy** (liquid refraction with optional native 144 Hz KWin 6 C++ blur/refraction plugin), **Matte Frost**, and **Obsidian Flat** — plus per-preset corner rounding (`0px` square to `40px` soft), automatic inner-panel rounding, neumorphic lighting controls, and two-tier importable themes (`.shapeless-theme` and `.shapeless-theme-pack`).
- **Organic Mitosis Transitions & Multi-Monitor Anchoring:** Place widgets on any monitor and any 3x3 anchor zone, group multiple widgets into morphing cluster pagers, or split them cleanly with screen-edge hotspot summoning and automatic fullscreen-game hiding.
- **Lean Core + Modular Optional Widgets:** Core ships light (**Clock & Pomodoro**, **Music Player** with synced lyrics & YouTube bridge, **Mailbox & Alerts**, **Settings Hub**, and the **6-Sheet Setup Wizard**). Optional applets (**osu! Profile**, **Anime Planning**, **Steam Library**, **Market Portfolio**, **AI Companion**) and community widgets install cleanly as standalone `.shapeless-widget` packages.
- **Hardware-Gated Local AI Companion (Optional):** Probes CPU, RAM, GPU VRAM, and disk automatically — supporting No AI, Lightest AI (with optional cloud terminal offload), GPU Medium AI, and Smart Hybrid GPU/CPU layer splitting.

---

## Quick Install (Command Line — Copy & Paste)

Runs on any **KDE Plasma 6 (Wayland)** Linux distribution with **no root required** for core installation, and automatically opens the 6-step Setup Wizard once installed:

```bash
mkdir -p ~/shapeless-install && cd ~/shapeless-install && \
curl -fLO https://github.com/Rebta/Shapeless/releases/download/v0.2-beta/shapeless-0.2-beta-linux-x86_64.zip && \
unzip -o shapeless-0.2-beta-linux-x86_64.zip && \
cd shapeless-0.2-beta && \
./packaging/universal/install.sh && \
~/.local/bin/shapeless --setup
```

Optional widgets (such as **osu! Profile**, **Anime Planning**, **Steam Library**, **Market Portfolio**, or **AI Companion**) are included in `~/shapeless-install/optional-widgets/` and can be added anytime:

```bash
~/.local/bin/shapeless-cli install-widget ~/shapeless-install/optional-widgets/shapeless-widget-osu-*.shapeless-widget
```

See **[INSTALL.md](INSTALL.md)** for full distro dependencies, Arch `PKGBUILD` (`makepkg -si`), custom themes, browser extension setup, and troubleshooting.

---

## Project Layout

```text
Shapeless/
├── INSTALL.md                 # Full installation, wizard, CLI & troubleshooting guide
├── LICENSE                    # MIT (kwin_plugin/ is GPL-2.0-or-later)
├── pyproject.toml             # Python packaging & dependencies
├── src/                       # Core Wayland/Qt6 runtime, themes, package manager & widgets
├── kwin_plugin/               # Optional native KWin 6 C++ Liquid Glass effect plugin
├── extensions/                # Chromium/Brave/Vivaldi YouTube & YouTube Music bridge
├── packaging/                 # Arch PKGBUILD & universal Linux installer/bundler
├── scripts/                   # Launchers, shapeless-cli, KWin plugin installer
├── assets/                    # Pure vector SVG icons, branding, avatar assets
├── config/                    # Design & shader tokens
├── docs/                      # Architecture & widget documentation
└── tests/                     # Pytest core, widget & integration test suites
```

---

## Credits & Inspirations

- **osu! Profile Widget:** Inspired by **[osu-stats-signature](https://osu-sig.s23.moe/)** by **solstice23** — public repository at [github.com/solstice23/osu-stats-signature](https://github.com/solstice23/osu-stats-signature).

---

## Community & Support

- **Discord:** https://discord.gg/RKnhFxPhMB
- **Ko-fi:** https://ko-fi.com/rebta
