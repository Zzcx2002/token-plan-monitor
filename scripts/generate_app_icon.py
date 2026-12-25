"""Regenerate Obsidian Gauge icon assets from canonical SVG sources."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MASTER_SVG = PROJECT_ROOT / "assets" / "brand" / "app_icon_master.svg"
OPTICAL_16_SVG = PROJECT_ROOT / "assets" / "brand" / "app_icon_optical_16.svg"
ICO_OUT = PROJECT_ROOT / "assets" / "app.ico"
PNG_512_OUT = PROJECT_ROOT / "assets" / "app.png"
PNG_1024_OUT = PROJECT_ROOT / "assets" / "brand" / "app_icon_1024.png"

ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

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
    ET.fromstring(text)
    return text


def _derive_svg(raw_svg: str, size: int, *, strip_shadow: bool, strip_specular: bool) -> str:
    root = ET.fromstring(raw_svg)
    root.set("width", str(size))
    root.set("height", str(size))

    for parent in list(root.iter()):
        for child in list(parent):
            local = _local_name(child.tag)
            cid = child.attrib.get("id", "")
            stroke = child.attrib.get("stroke", "")
            if strip_shadow and local == "filter" and cid == "dockShadow":
                parent.remove(child)
                continue
            if strip_specular and (
                (local == "linearGradient" and cid in {"specLeft", "specRight"})
                or (local == "line" and ("#specLeft" in stroke or "#specRight" in stroke))
            ):
                parent.remove(child)
                continue
            if strip_shadow and child.attrib.get("filter") == "url(#dockShadow)":
                del child.attrib["filter"]

    data = ET.tostring(root, encoding="unicode")
    ET.fromstring(data)
    return data


def _resolve_sharp_path() -> Path | None:
    candidates: list[Path] = []
    env_override = os.environ.get("TPM_SHARP_PATH", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    candidates.append(PROJECT_ROOT / "site" / "node_modules" / "sharp")
    candidates.append(Path(r"E:\token-plan-monitor\site\node_modules\sharp"))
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


def _build_ico_jobs(
    master_raw: str, optical_raw: str, out_dir: Path, *, palette_large: bool
) -> list[dict[str, object]]:
    jobs: list[dict[str, object]] = []
    for sz in ICO_SIZES:
        if sz <= 24:
            svg = _derive_svg(optical_raw, sz, strip_shadow=False, strip_specular=False)
        elif sz <= 48:
            svg = _derive_svg(master_raw, sz, strip_shadow=True, strip_specular=True)
        else:
            svg = _derive_svg(master_raw, sz, strip_shadow=True, strip_specular=False)
        jobs.append(
            {
                "size": sz,
                "svg": svg,
                "out": str(out_dir / f"ico_{sz}.png"),
                "palette": bool(palette_large and sz >= 64),
            }
        )
    return jobs


def main() -> None:
    if not MASTER_SVG.is_file() or not OPTICAL_16_SVG.is_file():
        print(
            f"ERROR: Missing canonical SVGs: {MASTER_SVG} / {OPTICAL_16_SVG}",
            file=sys.stderr,
        )
        sys.exit(1)

    master_raw = _load_validated_svg(MASTER_SVG)
    optical_raw = _load_validated_svg(OPTICAL_16_SVG)

    node_exe = shutil.which("node")
    sharp_path = _resolve_sharp_path()
    resvg_exe = shutil.which("resvg")

    if not (node_exe and sharp_path) and not resvg_exe:
        print(
            "ERROR: No SVG rasterizer available (requires node+sharp or resvg CLI). "
            "Refusing to fall back to legacy make_brand_icon.",
            file=sys.stderr,
        )
        sys.exit(1)

    palette_mode = "--palette-large" in sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="tpm-icon-out-") as out_tmp:
        out_dir = Path(out_tmp)
        jobs = _build_ico_jobs(master_raw, optical_raw, out_dir, palette_large=palette_mode)
        jobs.append(
            {
                "size": 512,
                "svg": _derive_svg(master_raw, 512, strip_shadow=False, strip_specular=False),
                "out": str(PNG_512_OUT),
                "palette": False,
            }
        )
        jobs.append(
            {
                "size": 1024,
                "svg": _derive_svg(master_raw, 1024, strip_shadow=False, strip_specular=False),
                "out": str(PNG_1024_OUT),
                "palette": False,
            }
        )

        PNG_512_OUT.parent.mkdir(parents=True, exist_ok=True)
        PNG_1024_OUT.parent.mkdir(parents=True, exist_ok=True)

        if node_exe and sharp_path:
            backend = f"sharp ({sharp_path})"
            _render_with_sharp(node_exe, sharp_path, jobs)
        else:
            assert resvg_exe is not None
            backend = f"resvg ({resvg_exe})"
            _render_with_resvg(resvg_exe, jobs)

        frames: list[tuple[int, bytes]] = []
        for sz in ICO_SIZES:
            data = (out_dir / f"ico_{sz}.png").read_bytes()
            frames.append((sz, data))

        ico_bytes = _pack_png_ico(frames)
        ICO_OUT.write_bytes(ico_bytes)

    print(f"backend={backend} palette_large={palette_mode}")
    for sz, data in frames:
        print(f"  ico {sz:3d}x{sz:<3d} png={len(data):6d} B")
    print(f"total {ICO_OUT} = {len(ico_bytes)} B")
    print(f"wrote {PNG_512_OUT} = {PNG_512_OUT.stat().st_size} B")
    print(f"wrote {PNG_1024_OUT} = {PNG_1024_OUT.stat().st_size} B")


if __name__ == "__main__":
    main()
