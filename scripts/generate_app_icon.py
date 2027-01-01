"""Regenerate E-Glass (D-64f) native Windows and macOS app icon assets from canonical SVGs."""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BRAND_DIR = PROJECT_ROOT / "assets" / "brand"
E_GLASS_DIR = BRAND_DIR / "e_glass"
MASTER_SVG = BRAND_DIR / "app_icon_master.svg"
OPTICAL_16_SVG = BRAND_DIR / "app_icon_optical_16.svg"
DEEP_MASTER_SVG = E_GLASS_DIR / "e_glass_deep_master.svg"
DEEP_OPTICAL_16_SVG = E_GLASS_DIR / "e_glass_deep_optical_16.svg"
MONO_LIGHT_16_SVG = E_GLASS_DIR / "e_glass_mono_on_light_optical_16.svg"
MONO_DARK_16_SVG = E_GLASS_DIR / "e_glass_mono_on_dark_optical_16.svg"

ICO_OUT = PROJECT_ROOT / "assets" / "app.ico"
PNG_512_OUT = PROJECT_ROOT / "assets" / "app.png"
PNG_1024_OUT = BRAND_DIR / "app_icon_1024.png"

MAC_RESOURCES_DIR = PROJECT_ROOT / "macos-app" / "Resources"
MAC_ICNS_OUT = MAC_RESOURCES_DIR / "AppIcon.icns"
MAC_ICON_COMPOSER_DIR = MAC_RESOURCES_DIR / "icon_composer"
MAC_APP_ICONS_DIRS = (
    MAC_RESOURCES_DIR / "app_icons",
    PROJECT_ROOT / "macos-app" / "Sources" / "TokenPlanMonitorApp" / "Resources" / "app_icons",
)

ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
ICO_MAX_BYTES = 65536
PNG_512_MAX_BYTES = 40960
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

FORBIDDEN_SVG_TAGS = {"radialgradient", "filter", "fedropshadow", "mask", "clippath"}
FORBIDDEN_SVG_TOKENS = (
    "fedropshadow",
    "#7e8799",
    "radialgradient",
    "specleft",
    "specright",
    "\u2192",
)
STROKE_STYLE_RE = re.compile(r"(^|;)\s*stroke\s*:", re.IGNORECASE)

ICNS_SPECS = (
    (b"icp4", "opt", 16),
    (b"ic11", "opt", 32),
    (b"icp5", "master", 32),
    (b"ic12", "master", 64),
    (b"ic07", "master", 128),
    (b"ic13", "master", 256),
    (b"ic08", "master", 256),
    (b"ic14", "master", 512),
    (b"ic09", "master", 512),
    (b"ic10", "master", 1024),
)

MAC_RUNTIME_SPECS = (
    ("app_icon_light_16.png", "opt", 16),
    ("app_icon_light_16@2x.png", "opt", 32),
    ("app_icon_light.png", "master", 64),
    ("app_icon_light@2x.png", "master", 128),
    ("app_icon_dark_16.png", "deep_opt", 16),
    ("app_icon_dark_16@2x.png", "deep_opt", 32),
    ("app_icon_dark.png", "deep_master", 64),
    ("app_icon_dark@2x.png", "deep_master", 128),
    ("menubar_template.png", "mono_light", 16),
    ("menubar_template@2x.png", "mono_light", 32),
    ("menubar_template_18.png", "mono_light", 18),
    ("menubar_template_18@2x.png", "mono_light", 36),
    ("menubar_mono_dark.png", "mono_dark", 16),
    ("menubar_mono_dark@2x.png", "mono_dark", 32),
)

NODE_SCRIPT = r"""
const fs = require("fs");
const sharp = require(process.argv[2]);
const jobs = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));

(async () => {
  for (const job of jobs) {
    const svgBuf = Buffer.from(job.svg, "utf8");
    const opts = {
      compressionLevel: 9,
      effort: 10,
      adaptiveFiltering: false,
      palette: Boolean(job.palette),
    };
    if (job.palette) {
      opts.colours = 256;
      opts.quality = 100;
    }
    const out = await sharp(svgBuf, { density: 96 })
      .resize(job.size, job.size, { fit: "fill" })
      .ensureAlpha()
      .png(opts)
      .toBuffer();
    fs.writeFileSync(job.out, out);
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _load_validated_svg(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    lowered = text.lower()
    for token in FORBIDDEN_SVG_TOKENS:
        if token in lowered:
            raise ValueError(f"{path} contains forbidden D-64f token: {token!r}")
    for elem in root.iter():
        tag = _local_name(elem.tag).lower()
        if tag in FORBIDDEN_SVG_TAGS:
            raise ValueError(f"{path} contains forbidden SVG element: <{tag}>")
        for attr_name, attr_val in elem.attrib.items():
            attr_local = _local_name(attr_name).lower()
            if attr_local == "stroke" or attr_local.startswith("stroke-"):
                raise ValueError(f"{path} contains forbidden attribute {attr_local}=")
            if attr_local == "style" and STROKE_STYLE_RE.search(attr_val):
                raise ValueError(f"{path} contains forbidden stroke: style rule")
        if tag == "lineargradient":
            stops = [c for c in elem if _local_name(c.tag).lower() == "stop"]
            if len(stops) != 2:
                raise ValueError(
                    f"{path} <linearGradient id={elem.get('id')!r}> has {len(stops)} stops (expected 2)"
                )
    return text


def _validate_all_svg_sets() -> int:
    paths: list[Path] = [MASTER_SVG, OPTICAL_16_SVG]
    e_glass_svgs = sorted(E_GLASS_DIR.glob("e_glass_*.svg"))
    composer_svgs = sorted(MAC_ICON_COMPOSER_DIR.glob("*.svg"))
    if len(e_glass_svgs) != 15:
        raise ValueError(f"Expected 15 SVGs in {E_GLASS_DIR}, found {len(e_glass_svgs)}")
    if len(composer_svgs) != 7:
        raise ValueError(f"Expected 7 SVGs in {MAC_ICON_COMPOSER_DIR}, found {len(composer_svgs)}")
    paths.extend(e_glass_svgs)
    paths.extend(composer_svgs)
    for svg_path in paths:
        _load_validated_svg(svg_path)
    return len(paths)


def _derive_svg(raw_svg: str, size: int) -> str:
    root = ET.fromstring(raw_svg)
    root.set("width", str(size))
    root.set("height", str(size))
    data = ET.tostring(root, encoding="unicode")
    ET.fromstring(data)
    return data


def _git_common_root_sharp() -> Path | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return None
        raw = res.stdout.strip()
        if not raw:
            return None
        common_dir = Path(raw)
        if not common_dir.is_absolute():
            common_dir = (PROJECT_ROOT / common_dir).resolve()
        else:
            common_dir = common_dir.resolve()
        if common_dir.name == ".git":
            return common_dir.parent / "site" / "node_modules" / "sharp"
    except OSError:
        return None
    return None


def _resolve_sharp_path() -> Path | None:
    candidates: list[Path] = []
    env_override = os.environ.get("TPM_SHARP_PATH", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    candidates.append(PROJECT_ROOT / "site" / "node_modules" / "sharp")
    common_sharp = _git_common_root_sharp()
    if common_sharp is not None:
        candidates.append(common_sharp)
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def _render_with_sharp(node_exe: str, sharp_path: Path, jobs: list[dict[str, object]]) -> None:
    with tempfile.TemporaryDirectory(prefix="tpm-icon-gen-") as tmp_dir:
        tmp = Path(tmp_dir)
        jobs_path = tmp / "jobs.json"
        script_path = tmp / "render.js"
        jobs_path.write_text(json.dumps(jobs), encoding="utf-8")
        script_path.write_text(NODE_SCRIPT, encoding="utf-8")
        res = subprocess.run(
            [node_exe, str(script_path), str(sharp_path), str(jobs_path)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"sharp rasterization failed (exit {res.returncode}): {res.stderr.strip()}"
            )


def _render_with_resvg(resvg_exe: str, jobs: list[dict[str, object]]) -> None:
    with tempfile.TemporaryDirectory(prefix="tpm-icon-resvg-") as tmp_dir:
        tmp = Path(tmp_dir)
        for idx, job in enumerate(jobs):
            svg_path = tmp / f"job_{idx}.svg"
            svg_path.write_text(str(job["svg"]), encoding="utf-8")
            size = int(job["size"])
            res = subprocess.run(
                [resvg_exe, "-w", str(size), "-h", str(size), str(svg_path), str(job["out"])],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                raise RuntimeError(
                    f"resvg failed on {size}px (exit {res.returncode}): {res.stderr.strip()}"
                )


def _pack_png_ico(frames: list[tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = bytearray()
    payload = bytearray()
    for sz, png_bytes in frames:
        if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Frame {sz}px is not a PNG stream")
        bw = 0 if sz >= 256 else sz
        bh = 0 if sz >= 256 else sz
        entries.extend(
            struct.pack("<BBBBHHII", bw, bh, 0, 0, 1, 32, len(png_bytes), offset)
        )
        payload.extend(png_bytes)
        offset += len(png_bytes)
    return header + bytes(entries) + bytes(payload)


def _pack_icns(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = bytearray()
    for fourcc, png_bytes in chunks:
        if len(fourcc) != 4:
            raise ValueError(f"Invalid ICNS type: {fourcc!r}")
        if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"ICNS chunk {fourcc!r} is not a PNG stream")
        body.extend(fourcc)
        body.extend(struct.pack(">I", 8 + len(png_bytes)))
        body.extend(png_bytes)
    total = 8 + len(body)
    return b"icns" + struct.pack(">I", total) + bytes(body)


def _enqueue_unique(
    jobs: list[dict[str, object]],
    cache: dict[tuple[str, int, bool], Path],
    sources: dict[str, str],
    out_dir: Path,
    key: str,
    size: int,
    palette: bool = False,
) -> Path:
    cache_key = (key, size, palette)
    existing = cache.get(cache_key)
    if existing is not None:
        return existing
    out_path = out_dir / f"{key}_{size}{'_p' if palette else ''}.png"
    jobs.append(
        {
            "size": size,
            "svg": _derive_svg(sources[key], size),
            "out": str(out_path),
            "palette": palette,
        }
    )
    cache[cache_key] = out_path
    return out_path


def main() -> None:
    validated_count = _validate_all_svg_sets()
    sources = {
        "master": _load_validated_svg(MASTER_SVG),
        "opt": _load_validated_svg(OPTICAL_16_SVG),
        "deep_master": _load_validated_svg(DEEP_MASTER_SVG),
        "deep_opt": _load_validated_svg(DEEP_OPTICAL_16_SVG),
        "mono_light": _load_validated_svg(MONO_LIGHT_16_SVG),
        "mono_dark": _load_validated_svg(MONO_DARK_16_SVG),
    }

    node_exe = shutil.which("node")
    sharp_path = _resolve_sharp_path()
    resvg_exe = shutil.which("resvg")
    if not (node_exe and sharp_path) and not resvg_exe:
        print(
            "ERROR: No SVG rasterizer available (requires node+sharp or resvg CLI).",
            file=sys.stderr,
        )
        sys.exit(1)

    palette_mode = "--palette-large" in sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="tpm-icon-out-") as out_tmp:
        out_dir = Path(out_tmp)
        jobs: list[dict[str, object]] = []
        cache: dict[tuple[str, int, bool], Path] = {}

        ico_paths: list[tuple[int, Path]] = []
        for sz in ICO_SIZES:
            src_key = "opt" if sz <= 24 else "master"
            pal = bool(palette_mode and sz >= 64)
            ico_paths.append((sz, _enqueue_unique(jobs, cache, sources, out_dir, src_key, sz, pal)))

        png_512_path = _enqueue_unique(jobs, cache, sources, out_dir, "master", 512)
        png_1024_path = _enqueue_unique(jobs, cache, sources, out_dir, "master", 1024)

        icns_paths = [
            (fourcc, _enqueue_unique(jobs, cache, sources, out_dir, src_key, sz))
            for fourcc, src_key, sz in ICNS_SPECS
        ]
        runtime_paths = [
            (filename, _enqueue_unique(jobs, cache, sources, out_dir, src_key, sz))
            for filename, src_key, sz in MAC_RUNTIME_SPECS
        ]

        if node_exe and sharp_path:
            backend = f"sharp ({sharp_path})"
            _render_with_sharp(node_exe, sharp_path, jobs)
        else:
            assert resvg_exe is not None
            backend = f"resvg ({resvg_exe})"
            _render_with_resvg(resvg_exe, jobs)

        frames = [(sz, path.read_bytes()) for sz, path in ico_paths]
        ico_bytes = _pack_png_ico(frames)
        png_512_bytes = png_512_path.read_bytes()
        png_1024_bytes = png_1024_path.read_bytes()
        icns_bytes = _pack_icns([(fourcc, path.read_bytes()) for fourcc, path in icns_paths])

        if len(ico_bytes) > ICO_MAX_BYTES:
            raise RuntimeError(f"assets/app.ico size {len(ico_bytes)} B > {ICO_MAX_BYTES} B")
        if len(png_512_bytes) > PNG_512_MAX_BYTES:
            raise RuntimeError(
                f"assets/app.png size {len(png_512_bytes)} B > {PNG_512_MAX_BYTES} B"
            )

        PNG_512_OUT.parent.mkdir(parents=True, exist_ok=True)
        PNG_1024_OUT.parent.mkdir(parents=True, exist_ok=True)
        MAC_ICNS_OUT.parent.mkdir(parents=True, exist_ok=True)
        ICO_OUT.write_bytes(ico_bytes)
        PNG_512_OUT.write_bytes(png_512_bytes)
        PNG_1024_OUT.write_bytes(png_1024_bytes)
        MAC_ICNS_OUT.write_bytes(icns_bytes)

        for dst_dir in MAC_APP_ICONS_DIRS:
            dst_dir.mkdir(parents=True, exist_ok=True)
            for filename, src_path in runtime_paths:
                (dst_dir / filename).write_bytes(src_path.read_bytes())

    print(f"validated_svgs={validated_count}")
    print(f"backend={backend} palette_large={palette_mode}")
    for sz, data in frames:
        print(f"  ico {sz:3d}x{sz:<3d} png={len(data):6d} B")
    print(f"total {ICO_OUT} = {len(ico_bytes)} B")
    print(f"wrote {PNG_512_OUT} = {len(png_512_bytes)} B")
    print(f"wrote {PNG_1024_OUT} = {len(png_1024_bytes)} B")
    print(f"wrote {MAC_ICNS_OUT} = {len(icns_bytes)} B")
    print(f"wrote mac_runtime_pngs={len(MAC_RUNTIME_SPECS)} x {len(MAC_APP_ICONS_DIRS)} dirs")


if __name__ == "__main__":
    main()
