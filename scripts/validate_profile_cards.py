"""Promote complete SVG results from staging to the published assets."""

import argparse
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET


SVG = "{http://www.w3.org/2000/svg}"
STATS = ("stats.svg", "top-langs.svg")
TROPHIES = ("trophies.svg",)


def validate(path):
    data = path.read_bytes()
    if len(data) > 500_000 or b"<!DOCTYPE" in data.upper():
        raise ValueError(f"Unexpected SVG size or structure in {path.name}")
    svg = ET.fromstring(data)
    if svg.tag != SVG + "svg" or not re.fullmatch(r"0 0 [1-9]\d* [1-9]\d*", svg.get("viewBox", "")):
        raise ValueError(f"Invalid SVG dimensions in {path.name}")
    if any(node.tag in {SVG + "script", SVG + "foreignObject", SVG + "image"} for node in svg.iter()):
        raise ValueError(f"Unexpected active or external content in {path.name}")
    text = " ".join(" ".join(svg.itertext()).split())
    if path.name == "stats.svg":
        labels = ("Rank:", "Total Stars Earned:", "Total Commits", "Total PRs:", "Total Issues:", "Contributed to")
        valid = all(label in text for label in labels)
    elif path.name == "top-langs.svg":
        valid = "Most Used Languages" in text and re.search(r"\d+(?:\.\d+)?%", text)
    else:
        labels = ("Stars", "Commits", "PullRequest", "Issues", "Followers", "Repositories")
        valid = all(label in text for label in labels) and "NaN" not in text
    if not valid:
        raise ValueError(f"Missing data in {path.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("stats", "trophies"))
    parser.add_argument("staging", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    files = STATS if args.group == "stats" else TROPHIES
    for name in files:
        validate(args.staging / name)
    for name in files:
        shutil.copyfile(args.staging / name, args.destination / name)
