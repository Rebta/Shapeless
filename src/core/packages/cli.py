"""Shapeless Authoring & Package CLI (`shapeless-cli`).

Commands:
  new-widget <package_id> --name "..." [--with-backend] [--anchor top_right] [--out ./dir]
  pack-widget <source_dir> [--out ./dist]
  install-widget <archive.shapeless-widget>
  uninstall-widget <package_id>
  list-widgets
  pack-official-widgets [--out ./dist/widgets]
  new-theme <theme_id> --name "..." [--base-style glassy] [--out ./dir]
  export-theme <theme_id> [--out ./dist]
  import-theme <archive.shapeless-theme[-pack]> [--trust-code]
  list-themes
  hardware-check
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.packages.widget_manager import OPTIONAL_OFFICIAL_WIDGETS, WidgetPackageManager
from core.system.hardware_profiler import evaluate_ai_tiers, probe_hardware
from core.themes.registry import ThemeRegistry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shapeless-cli",
        description="Shapeless widget & custom theme authoring, packaging, and diagnostics CLI.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # Widget commands
    p_nw = sub.add_parser("new-widget", help="Scaffold a new external widget package directory")
    p_nw.add_argument("package_id", help="Lowercase slug, e.g. my-clock-widget")
    p_nw.add_argument("--name", default="", help="Display name")
    p_nw.add_argument("--author", default="Community", help="Author name")
    p_nw.add_argument("--anchor", default="top_right", help="Default screen anchor zone")
    p_nw.add_argument("--with-backend", action="store_true", help="Include Python BaseWidgetService skeleton")
    p_nw.add_argument("--out", default=".", help="Parent directory for generated widget folder")

    p_pw = sub.add_parser("pack-widget", help="Validate and pack a widget folder into .shapeless-widget")
    p_pw.add_argument("source_dir", help="Widget folder containing widget.json")
    p_pw.add_argument("--out", default="./dist", help="Output file or directory")

    p_iw = sub.add_parser("install-widget", help="Validate and install a .shapeless-widget archive")
    p_iw.add_argument("archive", help="Path to .shapeless-widget file")

    p_uw = sub.add_parser("uninstall-widget", help="Uninstall an external widget by package_id")
    p_uw.add_argument("package_id")

    sub.add_parser("list-widgets", help="List installed external widget packages")

    p_po = sub.add_parser("pack-official-widgets", help="Pack first-party optional widgets (osu, anime, steam, market, ai)")
    p_po.add_argument("--out", default="./dist/widgets", help="Output directory")
    p_po.add_argument("--only", nargs="*", default=[], help="Optional subset of widget_ids")

    # Theme commands
    p_nt = sub.add_parser("new-theme", help="Scaffold a Tier B custom code/shader theme pack")
    p_nt.add_argument("theme_id", help="Lowercase slug, e.g. arcane-grimoire")
    p_nt.add_argument("--name", default="", help="Display name")
    p_nt.add_argument("--author", default="Artist")
    p_nt.add_argument("--base-style", default="glassy", choices=["glassy", "matte_frost", "obsidian_flat", "tactile_soft"])
    p_nt.add_argument("--out", default=".")

    p_et = sub.add_parser("export-theme", help="Export an installed custom theme to .shapeless-theme[-pack]")
    p_et.add_argument("theme_id")
    p_et.add_argument("--out", default="./dist")

    p_it = sub.add_parser("import-theme", help="Import a .shapeless-theme or .shapeless-theme-pack archive")
    p_it.add_argument("archive")
    p_it.add_argument("--trust-code", action="store_true", help="Trust custom QML/shader code inside a code theme pack")

    sub.add_parser("list-themes", help="List installed custom themes")
    sub.add_parser("hardware-check", help="Inspect host hardware and AI tier eligibility (JSON)")

    args = parser.parse_args(argv)
    wm = WidgetPackageManager()
    tr = ThemeRegistry()

    if args.cmd == "new-widget":
        dest = Path(args.out).expanduser().resolve() / args.package_id
        created = wm.scaffold_widget(
            dest,
            args.package_id,
            args.name or args.package_id,
            pure_qml=not args.with_backend,
            anchor=args.anchor,
            author=args.author,
        )
        print(f"Created widget scaffold at {created}")
        return 0

    if args.cmd == "pack-widget":
        out = wm.pack_directory(args.source_dir, args.out)
        print(f"Packed widget archive: {out}")
        return 0

    if args.cmd == "install-widget":
        installed = wm.install_from_archive(args.archive)
        print(f"Installed {installed.manifest.name} ({installed.manifest.package_id}) -> {installed.install_dir}")
        return 0

    if args.cmd == "uninstall-widget":
        ok = wm.uninstall(args.package_id)
        print("Uninstalled." if ok else f"Package not found: {args.package_id}")
        return 0 if ok else 1

    if args.cmd == "list-widgets":
        items = [p.to_ui_dict() for p in wm.list_installed()]
        print(json.dumps(items, indent=2))
        return 0

    if args.cmd == "pack-official-widgets":
        targets = args.only if args.only else list(OPTIONAL_OFFICIAL_WIDGETS.keys())
        for wid in targets:
            out = wm.pack_official_optional_widget(wid, args.out)
            print(f"Packed {wid} -> {out}")
        return 0

    if args.cmd == "new-theme":
        dest = Path(args.out).expanduser().resolve() / args.theme_id
        created = tr.scaffold_code_theme(
            dest,
            args.theme_id,
            args.name or args.theme_id,
            base_style=args.base_style,
            author=args.author,
        )
        print(f"Created code theme scaffold at {created}")
        return 0

    if args.cmd == "export-theme":
        out = tr.export_theme(args.theme_id, args.out)
        print(f"Exported theme: {out}")
        return 0

    if args.cmd == "import-theme":
        inst = tr.import_theme(args.archive, trust_code=args.trust_code)
        print(f"Imported theme '{inst.manifest.name}' ({inst.manifest.theme_id}, kind={inst.manifest.kind})")
        return 0

    if args.cmd == "list-themes":
        print(json.dumps([t.to_ui_dict() for t in tr.list_themes()], indent=2))
        return 0

    if args.cmd == "hardware-check":
        hw = probe_hardware()
        tiers = [t.to_dict() for t in evaluate_ai_tiers(hw)]
        print(json.dumps({"hardware": hw.to_dict(), "ai_tiers": tiers}, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

