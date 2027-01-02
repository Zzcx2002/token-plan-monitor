#!/usr/bin/env python3
"""Stdlib-only cross-platform design-token parity, WCAG 2.1 contrast, and banned-hex checker."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

BANNED_HEXES = ("#CFD6E3", "#D2D8E2", "#7E8799", "#393B44", "#C6CCD8")
# Controlled read-only web-dark allowlist until Wave Site-Polish aligns #6BB6FF -> #70BEFF/#85C2FF.
WEB_DARK_ACCENT_LINK_ALLOWLIST = ("site/src/styles/tokens.css", "#6BB6FF")
WEB_DARK_SURFACES = ("#1C1C1E", "#25262B", "#262F39")
CONTRAST_TOLERANCE = 0.05
HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
CSS_VAR_RE = re.compile(r"(--[a-z0-9-]+)\s*:\s*([^;]+);")
LIGHT_TEXT_BLUE_KEYS = re.compile(
    r"(?:active_text|inactive_text|muted_text|text_hex|accent_link|textPrimary|textSecondary|textMuted|activeText|inactiveText|mutedText|\blink\b|buttonText|disabledText)",
    re.IGNORECASE,
)


def parse_hex(hex_str: str) -> tuple[int, int, int]:
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_str!r}")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def srgb_to_linear_wcag21(channel: int) -> float:
    """Exact WCAG 2.1 sRGB linearization threshold (0.04045)."""
    v = channel / 255.0
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return (
        0.2126 * srgb_to_linear_wcag21(r)
        + 0.7152 * srgb_to_linear_wcag21(g)
        + 0.0722 * srgb_to_linear_wcag21(b)
    )


def composite_rgba_over(fg_rgba: list[int] | tuple[int, int, int, int], bg_hex: str) -> tuple[int, int, int]:
    br, bg, bb = parse_hex(bg_hex)
    fr, fg, fb, fa = fg_rgba
    a = fa / 255.0
    return (
        round(fr * a + br * (1.0 - a)),
        round(fg * a + bg * (1.0 - a)),
        round(fb * a + bb * (1.0 - a)),
    )


def contrast_ratio_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def contrast_ratio_hex(fg_hex: str, bg_hex: str) -> float:
    return contrast_ratio_rgb(parse_hex(fg_hex), parse_hex(bg_hex))


def _rgb_to_hex(triple: tuple[int, int, int]) -> str:
    return f"#{triple[0]:02X}{triple[1]:02X}{triple[2]:02X}"


def _is_ban_assertion_line(line: str, rel: str) -> bool:
    stripped = line.strip()
    low = stripped.lower()
    if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
        return True
    if any(
        tok in low
        for tok in (
            "assert_ne!",
            "assert!(!",
            "!raw.contains",
            "!low.contains",
            "lightaccenthexbannedastext",
            "accenttextbanned",
        )
    ):
        return True
    return rel.endswith("app_icon_tests.rs") and low in ('"#7e8799",',)


def scan_banned_hexes_in_text(text: str, rel: str) -> list[str]:
    hits: list[str] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if _is_ban_assertion_line(line, rel):
            continue
        up = line.upper()
        for banned in BANNED_HEXES:
            if banned in up:
                hits.append(f"{rel}:{idx}: banned hex {banned} in '{line.strip()[:90]}'")
        if "#007AFF" in up:
            # Allow non-text accent/bar/focus/Running icon uses; reject text/link slots.
            non_text_ok = any(
                k in line.lower()
                for k in ("accentnontext", "active_bar", "activebar", "focus_ring", "focusring", "indicator", "running", "selectedaccborder")
            )
            if not non_text_ok and LIGHT_TEXT_BLUE_KEYS.search(line):
                hits.append(f"{rel}:{idx}: banned light text #007AFF in '{line.strip()[:90]}'")
    return hits


def _check_source_of_truth(repo_root: Path, tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    sot = tokens.get("meta", {}).get("sourceOfTruth", "")
    parts = [p.strip() for p in str(sot).split(";") if p.strip()]
    if not parts:
        return ["assets/design-tokens.json meta.sourceOfTruth is empty"]
    for rel in parts:
        if not (repo_root / rel).is_file():
            errors.append(f"meta.sourceOfTruth missing file: {rel}")
    return errors


def _check_contrast_verified(tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    nav = tokens["component"]["sideNavSpec"]
    obs = tokens["primitive"]["color"]["obsidianGauge"]
    for mode in ("dark", "light"):
        colors = nav["colors"][mode]
        verified = nav["contrastVerified"][mode]
        bg = colors["bg"]
        hover = colors["hover"]
        pill = colors["activeBg"]
        pairs: list[tuple[str, float, float]] = [
            ("inactiveTextOnBg", contrast_ratio_hex(colors["inactiveText"], bg), float(verified["inactiveTextOnBg"])),
            ("inactiveTextOnHover", contrast_ratio_hex(colors["inactiveText"], hover), float(verified["inactiveTextOnHover"])),
            ("mutedTextOnBg", contrast_ratio_hex(colors["mutedText"], bg), float(verified["mutedTextOnBg"])),
            ("focusRingOnBg", contrast_ratio_hex(colors["focusRing"], bg), float(verified["focusRingOnBg"])),
        ]
        if mode == "dark":
            bevel_comp = composite_rgba_over(obs["bevelTopRgba"], bg)
            pairs.extend(
                [
                    ("activeTextOnPill", contrast_ratio_hex(colors["activeText"], pill), float(verified["activeTextOnPill"])),
                    ("activeIconOnPill", contrast_ratio_hex(colors["activeIcon"], pill), float(verified["activeIconOnPill"])),
                    ("activeBarOnPill", contrast_ratio_hex(colors["activeBar"], pill), float(verified["activeBarOnPill"])),
                    ("focusRingOnPill", contrast_ratio_hex(colors["focusRing"], pill), float(verified["focusRingOnPill"])),
                    ("obsidianBevelTopOnBg", contrast_ratio_rgb(bevel_comp, parse_hex(bg)), float(verified["obsidianBevelTopOnBg"])),
                    ("obsidianArcOnBg", contrast_ratio_hex(obs["opticalArc"], bg), float(verified["obsidianArcOnBg"])),
                    ("obsidianGlyphOnBg", contrast_ratio_hex(obs["glyph"], bg), float(verified["obsidianGlyphOnBg"])),
                ]
            )
        else:
            pairs.extend(
                [
                    ("activeTextOnCard", contrast_ratio_hex(colors["activeText"], pill), float(verified["activeTextOnCard"])),
                    ("activeIconOnCard", contrast_ratio_hex(colors["activeIcon"], pill), float(verified["activeIconOnCard"])),
                    ("activeBarOnCard", contrast_ratio_hex(colors["activeBar"], pill), float(verified["activeBarOnCard"])),
                    ("focusRingOnCard", contrast_ratio_hex(colors["focusRing"], pill), float(verified["focusRingOnCard"])),
                    ("obsidianBodyTopOnBg", contrast_ratio_hex(obs["bodyTop"], bg), float(verified["obsidianBodyTopOnBg"])),
                    ("obsidianOpticalBodyTopOnBg", contrast_ratio_hex(obs["opticalBodyTop"], bg), float(verified["obsidianOpticalBodyTopOnBg"])),
                ]
            )
        for name, actual, expected in pairs:
            if abs(actual - expected) > CONTRAST_TOLERANCE:
                errors.append(
                    f"contrastVerified.{mode}.{name}: computed={actual:.2f} != recorded={expected:.2f} (tol {CONTRAST_TOLERANCE})"
                )

    for mode in ("dark", "light"):
        bb = tokens["semantic"]["botBadge"][mode]
        actual = contrast_ratio_hex(bb["fg"], bb["bg"])
        if abs(actual - float(bb["contrastRatio"])) > CONTRAST_TOLERANCE:
            errors.append(f"botBadge.{mode}.contrastRatio: computed={actual:.2f} != recorded={bb['contrastRatio']}")
        if actual < 4.5:
            errors.append(f"botBadge.{mode} AA text contrast failed: {actual:.2f} < 4.5")
    return errors


def _check_macos4_contrast(tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    m4 = tokens["semantic"]["macos4Mode"]
    rules = {
        "standardLight": (4.5, 3.0),
        "standardDark": (4.5, 3.0),
        "hcLight": (7.0, 4.5),
        "hcDark": (7.0, 4.5),
    }
    for mode, (text_min, ui_min) in rules.items():
        tbl = m4[mode]
        for fg_key in ("text", "sub", "link"):
            ratio = contrast_ratio_hex(tbl[fg_key], tbl["card"])
            if ratio < text_min:
                errors.append(f"macos4Mode.{mode}.{fg_key} on card={ratio:.2f} < {text_min}")
        btn_ratio = contrast_ratio_hex(tbl["buttonText"], tbl["buttonFill"])
        if btn_ratio < 4.5:
            errors.append(f"macos4Mode.{mode}.buttonText on buttonFill={btn_ratio:.2f} < 4.5")
        wb_ratio = contrast_ratio_hex(tbl["wellBorder"], tbl["card"])
        if wb_ratio < ui_min:
            errors.append(f"macos4Mode.{mode}.wellBorder on card={wb_ratio:.2f} < {ui_min}")
    return errors


def _check_rust_parity(repo_root: Path, tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    tokens_rs = (repo_root / "rust/crates/tpm-core/src/presentation/tokens.rs").read_text(encoding="utf-8")
    sidebar = tokens["primitive"]["color"]["sidebar"]
    rust_sidebar_map = {
        "SIDEBAR_DARK_BG": sidebar["dark"]["bg"],
        "SIDEBAR_DARK_HOVER": sidebar["dark"]["hover"],
        "SIDEBAR_DARK_ACTIVE_BG": sidebar["dark"]["activeBg"],
        "SIDEBAR_DARK_ACTIVE_TEXT": sidebar["dark"]["activeText"],
        "SIDEBAR_DARK_ACTIVE_ICON": sidebar["dark"]["activeIcon"],
        "SIDEBAR_DARK_ACTIVE_BAR": sidebar["dark"]["activeBar"],
        "SIDEBAR_DARK_INACTIVE_TEXT": sidebar["dark"]["inactiveText"],
        "SIDEBAR_DARK_MUTED_TEXT": sidebar["dark"]["mutedText"],
        "SIDEBAR_DARK_FOCUS_RING": sidebar["dark"]["focusRing"],
        "SIDEBAR_LIGHT_BG": sidebar["light"]["bg"],
        "SIDEBAR_LIGHT_HOVER": sidebar["light"]["hover"],
        "SIDEBAR_LIGHT_ACTIVE_BG": sidebar["light"]["activeBg"],
        "SIDEBAR_LIGHT_ACTIVE_TEXT": sidebar["light"]["activeText"],
        "SIDEBAR_LIGHT_ACTIVE_ICON": sidebar["light"]["activeIcon"],
        "SIDEBAR_LIGHT_ACTIVE_BAR": sidebar["light"]["activeBar"],
        "SIDEBAR_LIGHT_INACTIVE_TEXT": sidebar["light"]["inactiveText"],
        "SIDEBAR_LIGHT_MUTED_TEXT": sidebar["light"]["mutedText"],
        "SIDEBAR_LIGHT_FOCUS_RING": sidebar["light"]["focusRing"],
    }
    for const_name, expected in rust_sidebar_map.items():
        m = re.search(rf'pub\s+const\s+{const_name}\s*:\s*&str\s*=\s*"([^"]+)"', tokens_rs)
        if not m or m.group(1).upper() != expected.upper():
            errors.append(f"tokens.rs {const_name}: got={m.group(1) if m else None} != json={expected}")

    surf_rs = (repo_root / "rust/crates/tpm-win/src/render/surface_tokens.rs").read_text(encoding="utf-8")
    for label, key in (("BOT_BADGE_DARK", "dark"), ("BOT_BADGE_LIGHT", "light")):
        m = re.search(rf"pub\s+const\s+{label}\s*:\s*BotBadgeTokens\s*=\s*BotBadgeTokens\s*\{{([^}}]+)\}}", surf_rs)
        if not m or tokens["semantic"]["botBadge"][key]["fg"].upper() not in m.group(1).upper():
            errors.append(f"surface_tokens.rs {label} fg drift")
    for label, key in (("SOFT_MAIN_DARK", "dark"), ("SOFT_MAIN_LIGHT", "light")):
        m = re.search(rf"pub\s+const\s+{label}\s*:\s*SoftMainTokens\s*=\s*SoftMainTokens\s*\{{([^}}]+)\}}", surf_rs)
        if not m:
            errors.append(f"surface_tokens.rs missing {label}")
            continue
        r, g, b = parse_hex(tokens["semantic"]["r10Soft"][key]["toggleOffTrack"])
        expect_arr = f"[0x{r:02X}, 0x{g:02X}, 0x{b:02X}, 255]"
        if expect_arr.lower() not in m.group(1).lower():
            errors.append(f"surface_tokens.rs {label}.toggle_off_track != {expect_arr}")

    phase_rs = (repo_root / "rust/crates/tpm-win/src/render/agent_phase_colors.rs").read_text(encoding="utf-8")
    phase_json = tokens["semantic"]["phaseIconsOptionB"]
    phase_map = {
        "running": "Running",
        "waiting": "Waiting",
        "waitingApproval": "WaitingApproval",
        "completed": "Completed",
        "error": "Error",
        "idle": "Idle",
    }
    mode_map = {
        "standardLight": "StdLight",
        "standardDark": "StdDark",
        "hcLight": "HcLight",
        "hcDark": "HcDark",
    }
    for j_phase, r_phase in phase_map.items():
        for j_mode, r_mode in mode_map.items():
            pat = rf"\(AgentPhase::{r_phase},\s*PhaseColorMode::{r_mode}\)\s*=>\s*\[(0x[0-9A-Fa-f]+),\s*(0x[0-9A-Fa-f]+),\s*(0x[0-9A-Fa-f]+)\]"
            m = re.search(pat, phase_rs)
            if not m:
                errors.append(f"agent_phase_colors.rs missing ({r_phase}, {r_mode})")
                continue
            got_hex = _rgb_to_hex((int(m.group(1), 16), int(m.group(2), 16), int(m.group(3), 16)))
            exp_hex = phase_json[j_phase][j_mode].upper()
            if got_hex != exp_hex:
                errors.append(f"agent_phase_colors.rs ({r_phase}, {r_mode}): {got_hex} != {exp_hex}")

    pal_rs = (repo_root / "rust/crates/tpm-core/src/presentation/palette.rs").read_text(encoding="utf-8")
    if f'surface: "{tokens["semantic"]["surface"]["light"]["l0Top"]}"'.lower() not in pal_rs.lower():
        errors.append("palette.rs LIGHT_PALETTE.surface mismatch vs design-tokens.json")
    if f'accent_link: "{tokens["semantic"]["surface"]["light"]["accentLink"]}"'.lower() not in pal_rs.lower():
        errors.append("palette.rs LIGHT_PALETTE.accent_link mismatch vs design-tokens.json")
    return errors


def _check_swift_parity(repo_root: Path, tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    dt_swift = (repo_root / "macos-app/Sources/TokenPlanMonitorApp/DesignTokens.swift").read_text(encoding="utf-8")
    m4 = tokens["semantic"]["macos4Mode"]
    for mode in ("standardLight", "standardDark", "hcLight", "hcDark"):
        m = re.search(rf"case\s+\.{mode}:\s*return\s+DesignTokens\((.*?)\n\s*\)", dt_swift, re.DOTALL)
        if not m:
            errors.append(f"DesignTokens.swift missing case .{mode}")
            continue
        block = m.group(1)
        block_upper = block.upper()
        for field in ("page", "card", "well", "wellBorder", "rtFill", "text", "sub", "link", "buttonFill", "buttonText", "accentNonText"):
            exp = m4[mode][field].upper()
            needle = f'{field}: RGBA(hex: "{exp}")'.upper()
            if needle not in block_upper:
                errors.append(f"DesignTokens.swift .{mode}.{field} != {exp}")

    comp_swift = (repo_root / "macos-app/Sources/TokenPlanMonitorApp/Components.swift").read_text(encoding="utf-8")
    if "theme.tokens.progressTrack" not in comp_swift:
        errors.append("Components.swift toggle off-track must use theme.tokens.progressTrack")

    motion_swift = (repo_root / "macos-app/Sources/TokenPlanMonitorApp/Motion.swift").read_text(encoding="utf-8")
    pj = tokens["semantic"]["phaseIconsOptionB"]
    for pkey in ("running", "waiting", "waitingApproval", "completed", "idle"):
        for mk in ("standardLight", "standardDark", "hcLight", "hcDark"):
            exp = pj[pkey][mk].upper()
            if f'case (.{pkey}, .{mk}): return RGBA(hex: "{exp}")'.upper() not in motion_swift.upper():
                errors.append(f"Motion.swift d62Color (.{pkey}, .{mk}) != {exp}")
    for label, exp in (("cutout.standardLight", pj["cutout"]["standardLight"]), ("cutout.standardDark", pj["cutout"]["standardDark"]), ("cutout.hcDark", pj["cutout"]["hcDark"])):
        if exp.upper() not in motion_swift.upper():
            errors.append(f"Motion.swift missing {label} {exp}")
    for cap_k, cap_v in pj["waitingCapsule"].items():
        for fld in ("fg", "bg"):
            if cap_v[fld].upper() not in motion_swift.upper():
                errors.append(f"Motion.swift waitingCapsule.{cap_k}.{fld} missing {cap_v[fld]}")

    dtf_swift = (repo_root / "macos-app/Sources/TokenPlanMonitorApp/DesignTokensFeature.swift").read_text(encoding="utf-8")
    bb_dark = tokens["semantic"]["botBadge"]["dark"]
    if bb_dark["fg"].upper() not in dtf_swift.upper() or bb_dark["bg"].upper() not in dtf_swift.upper():
        errors.append("DesignTokensFeature.swift islandBot colors mismatch vs botBadge.dark")
    return errors


def _parse_css_blocks(css_text: str) -> dict[str, dict[str, str]]:
    light: dict[str, str] = {}
    dark_media: dict[str, str] = {}
    dark_attr: dict[str, str] = {}
    blocks = re.split(r":root\[data-theme=\"dark\"\]\s*\{", css_text)
    if len(blocks) == 2:
        for k, v in CSS_VAR_RE.findall(blocks[1]):
            dark_attr[k] = v.strip()
        head = blocks[0]
    else:
        head = css_text
    media_parts = re.split(r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{", head)
    for k, v in CSS_VAR_RE.findall(media_parts[0]):
        light[k] = v.strip()
    if len(media_parts) == 2:
        for k, v in CSS_VAR_RE.findall(media_parts[1]):
            dark_media[k] = v.strip()
    return {"light": light, "dark_media": dark_media, "dark_attr": dark_attr}


def _check_web_css_readonly(repo_root: Path, tokens: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    css_rel = WEB_DARK_ACCENT_LINK_ALLOWLIST[0]
    allow_hex = WEB_DARK_ACCENT_LINK_ALLOWLIST[1].upper()
    css_text = (repo_root / css_rel).read_text(encoding="utf-8")
    blocks = _parse_css_blocks(css_text)
    surf = tokens["semantic"]["surface"]

    light = blocks["light"]
    for css_var, json_key in (
        ("--bg-l0-top", "l0Top"),
        ("--bg-l0-bottom", "l0Bottom"),
        ("--ink", "textPrimary"),
        ("--ink-secondary", "textSecondary"),
        ("--ink-muted", "textMuted"),
        ("--accent", "accent"),
        ("--accent-link", "accentLink"),
    ):
        got = light.get(css_var, "").upper()
        exp = surf["light"][json_key].upper()
        if got != exp:
            errors.append(f"{css_rel} light {css_var}={got!r} != json {exp!r}")

    for blk_name in ("dark_media", "dark_attr"):
        blk = blocks[blk_name]
        for css_var, json_key in (
            ("--bg-l0-top", "l0Top"),
            ("--bg-l0-bottom", "l0Bottom"),
            ("--ink", "textPrimary"),
            ("--ink-secondary", "textSecondary"),
            ("--ink-muted", "textMuted"),
            ("--accent", "accent"),
        ):
            got = blk.get(css_var, "").upper()
            exp = surf["dark"][json_key].upper()
            if got != exp:
                errors.append(f"{css_rel} {blk_name} {css_var}={got!r} != json {exp!r}")
        link = blk.get("--accent-link", "").upper()
        exp_link = surf["dark"]["accentLink"].upper()
        if link == allow_hex:
            for bg in WEB_DARK_SURFACES:
                ratio = contrast_ratio_hex(link, bg)
                if ratio < 4.5:
                    errors.append(f"{css_rel} allowlisted {link} on {bg}={ratio:.2f} < 4.5")
        elif link != exp_link:
            errors.append(f"{css_rel} {blk_name} --accent-link={link!r} not in ({exp_link!r}, allowlisted {allow_hex!r})")
    return errors


def _scan_repo_banned_hexes(repo_root: Path, extra_scan_files: list[Path] | None = None) -> list[str]:
    hits: list[str] = []
    targets = ("rust/crates", "macos-app/Sources", "site/src/styles", "assets/design-tokens.json")
    exts = {".rs", ".swift", ".css", ".json"}
    for t in targets:
        p = repo_root / t
        if p.is_file():
            hits.extend(scan_banned_hexes_in_text(p.read_text(encoding="utf-8", errors="replace"), t))
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in exts:
                    rel = f.relative_to(repo_root).as_posix()
                    hits.extend(scan_banned_hexes_in_text(f.read_text(encoding="utf-8", errors="replace"), rel))
    for ef in extra_scan_files or []:
        if not ef.is_file():
            hits.append(f"Missing extra scan file: {ef}")
            continue
        hits.extend(scan_banned_hexes_in_text(ef.read_text(encoding="utf-8", errors="replace"), ef.name))
    return hits


def run_design_token_checks(
    repo_root: Path,
    extra_scan_files: list[Path] | None = None,
    contrast_checks: list[str] | None = None,
) -> dict[str, Any]:
    root = repo_root.resolve()
    tokens = json.loads((root / "assets" / "design-tokens.json").read_text(encoding="utf-8"))
    errors: list[str] = []
    errors.extend(_check_source_of_truth(root, tokens))
    errors.extend(_check_contrast_verified(tokens))
    errors.extend(_check_macos4_contrast(tokens))
    errors.extend(_check_rust_parity(root, tokens))
    errors.extend(_check_swift_parity(root, tokens))
    errors.extend(_check_web_css_readonly(root, tokens))
    errors.extend(_scan_repo_banned_hexes(root, extra_scan_files))
    for spec in contrast_checks or []:
        parts = spec.split(":")
        if len(parts) != 3:
            errors.append(f"Invalid --check-contrast spec {spec!r} (expected FG:BG:MIN)")
            continue
        fg, bg, min_s = parts
        ratio = contrast_ratio_hex(fg, bg)
        min_v = float(min_s)
        if ratio < min_v:
            errors.append(f"Contrast check failed: {fg} on {bg} = {ratio:.2f} < {min_v:.2f}")
    return {
        "passed": len(errors) == 0,
        "allowlist": WEB_DARK_ACCENT_LINK_ALLOWLIST,
        "banned_hex_count": len(BANNED_HEXES),
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Cross-platform design token parity and WCAG 2.1 checker.")
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--extra-scan-file", action="append", default=[])
    ap.add_argument("--check-contrast", action="append", default=[])
    args = ap.parse_args()
    res = run_design_token_checks(
        Path(args.repo_root),
        extra_scan_files=[Path(p) for p in args.extra_scan_file],
        contrast_checks=list(args.check_contrast),
    )
    if res["passed"]:
        print(
            f"DESIGN_TOKENS PASS banned_hexes={res['banned_hex_count']} "
            f"wcag_threshold=0.04045 allowlist={res['allowlist'][0]}:{res['allowlist'][1]}"
        )
        return 0
    print(f"DESIGN_TOKENS FAIL ({len(res['errors'])} error(s)):")
    for err in res["errors"]:
        print(f"  - {err}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
