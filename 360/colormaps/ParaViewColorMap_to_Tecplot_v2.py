"""Convert ParaView JSON or XML presets to Tecplot 360 .map files.

Usage: python ParaViewColorMap_to_Tecplot_v2.py "_all_paraview_new.json" output
       python ParaViewColorMap_to_Tecplot_v2.py "presets/*.xml" output

Each input produces <input filename>.map, including the original extension.
Step presets use flat bands. Other presets retain the original conversion.
"""

import argparse
import glob
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET


MAX_CONTROL_POINTS = 50


def step_control_points(points, name):
    """Convert (position, r, g, b) samples into (fraction, lead, trail)."""
    low, high = points[0][0], points[-1][0]
    if high <= low:
        raise ValueError(f"{name}: Step positions must span a nonzero range")

    # ParaView assigns each interval the color at its right endpoint.
    # The first sample establishes the lower bound, not an extra band.
    edges = [0.0]
    bands = []
    for x, r, g, b in points[1:]:
        fraction = (x - low) / (high - low)
        if fraction < edges[-1]:
            raise ValueError(f"{name}: Step positions must be in ascending order")
        if fraction == edges[-1]:
            continue  # A zero-width interval has no visible color.
        rgb = tuple(int(channel * 255 + 0.5) for channel in (r, g, b))
        if bands and bands[-1] == rgb:
            edges[-1] = fraction  # Adjacent identical bands need only one interval.
        else:
            bands.append(rgb)
            edges.append(fraction)

    if len(edges) > MAX_CONTROL_POINTS:
        raise ValueError(
            f"{name}: {len(bands)} bands require {len(edges)} control points. "
            f"This converter supports at most {MAX_CONTROL_POINTS} control points."
        )

    # LEADRGB faces right and TRAILRGB faces left. Match them across
    # each interval and repeat the outermost colors at the two endpoints.
    leads = bands + [bands[-1]]
    trails = [bands[0]] + bands
    return list(zip(edges, leads, trails))


def continuous_control_points(points):
    """Keep the original sampling, channel truncation and close-point handling."""
    count = min(MAX_CONTROL_POINTS, len(points))
    low, high = points[0][0], points[-1][0]
    result = []
    previous = None
    for i in range(count):
        x, r, g, b = points[int((i / count) * len(points))]
        fraction = (x - low) / (high - low)
        rgb = tuple(int(channel * 255) for channel in (r, g, b))
        if previous and math.isclose(fraction, previous[0], abs_tol=0.0001):
            result[-1] = (previous[0], rgb, previous[1])
        else:
            result.append((fraction, rgb, rgb))
        previous = (fraction, rgb)
    # Match the original writer's second sampling pass for continuous maps.
    # Floating-point truncation can repeat an index, which the writer skips.
    size = len(result)
    indices = dict.fromkeys(int((i / size) * size) for i in range(size))
    return [result[i] for i in indices]


def read_presets(path):
    """Yield the name, color space and samples for each preset in a file."""
    if path.suffix.lower() == ".json":
        presets = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(presets, dict):
            presets = [presets]
        for preset in presets:
            values = preset["RGBPoints"]
            if len(values) % 4:
                raise ValueError(f"{preset['Name']}: expected groups of x, r, g, b")
            points = [values[i:i + 4] for i in range(0, len(values), 4)]
            yield preset["Name"], preset.get("ColorSpace"), points
    else:
        for preset in ET.parse(path).iter("ColorMap"):
            points = [
                tuple(float(point.attrib[key]) for key in ("x", "r", "g", "b"))
                for point in preset.iter("Point")
            ]
            yield preset.attrib["name"], preset.get("space"), points


def format_rgb(rgb):
    return "{R=%d G=%d B=%d}" % rgb


def colormap_command(name, space, points):
    if len(points) < 2:
        raise ValueError(f"{name}: at least two RGB points are required")
    # Explicit metadata takes priority over the preset name.
    space = (space or "").strip().casefold()
    is_step = space == "step" if space else name.strip().casefold().endswith(" step")
    controls = step_control_points(points, name) if is_step else continuous_control_points(points)

    lines = [
        "$!CREATECOLORMAP",
        f"  NAME = 'paraview - {name}'",
        f"  NUMCONTROLPOINTS = {len(controls)}",
    ]
    for i, (fraction, lead, trail) in enumerate(controls, start=1):
        position = f"{fraction:.6f}"
        if is_step and float(position) != fraction:
            position = str(fraction)  # Keep narrow bands at their original positions.
        lines.append(
            f"  CONTROLPOINT {i} {{COLORMAPFRACTION = {position} "
            f"LEADRGB {format_rgb(lead)} TRAILRGB {format_rgb(trail)}}}"
        )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", help="JSON or XML filename, or a quoted wildcard pattern")
    parser.add_argument("outdir", type=Path, help="Directory for the converted .map files")
    args = parser.parse_args()
    paths = [
        Path(file) for file in glob.glob(args.input)
        if Path(file).suffix.lower() in (".json", ".xml") and Path(file).is_file()
    ]
    if not paths:
        parser.error(f"No JSON or XML files matched {args.input!r}")
    args.outdir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        try:
            commands = [colormap_command(*preset) for preset in read_presets(path)]
            if not commands:
                raise ValueError("No colormaps found")
            outfile = args.outdir / (path.name + ".map")
            outfile.write_text("#!MC 1410\n" + "".join(commands), encoding="utf-8")
            print("Writing to:", outfile)
        except (KeyError, ValueError, ET.ParseError) as exc:
            parser.error(f"{path}: {exc}")


if __name__ == "__main__":
    main()
