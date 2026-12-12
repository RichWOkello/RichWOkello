"""Mirror the public GitHub achievements grid into a marked README section."""

import argparse
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
import struct
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib


START = "<!-- achievements:start -->"
END = "<!-- achievements:end -->"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
TIERS = {"bronze", "silver", "gold"}


@dataclass(frozen=True)
class Badge:
    slug: str
    name: str
    image_url: str
    filename: str
    tier: str


class AchievementGrid(HTMLParser):
    def __init__(self, username):
        super().__init__()
        self.username = username.lower()
        self.badges = {}
        self.sidebar = set()
        self.card = None
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "img" and attrs.get("data-hovercard-type") == "achievement":
            path = urlsplit(attrs.get("data-hovercard-url") or "").path.lower()
            match = re.fullmatch(rf"/users/{re.escape(self.username)}/achievements/({SLUG})/detail", path)
            if not match:
                raise ValueError("Unrecognized achievement sidebar link")
            self.sidebar.add(match[1])

        if tag == "details":
            if self.card is not None:
                self.depth += 1
            elif "js-achievement-card-details" in classes or "data-achievement-slug" in attrs:
                slug = attrs.get("data-achievement-slug") or ""
                if not re.fullmatch(SLUG, slug):
                    raise ValueError("Unrecognized achievement slug")
                self.card = {"slug": slug}
                self.depth = 1

        if self.card is None:
            return
        if tag == "img" and "achievement-badge-card" in classes:
            if "image" in self.card:
                raise ValueError("Multiple images in achievement card")
            self.card["image"] = attrs.get("src") or ""
            self.card["alt"] = attrs.get("alt") or ""
        if tag == "details-dialog":
            self.card["detail"] = attrs.get("src") or ""
        for name in classes:
            if name.startswith("achievement-tier-label--"):
                self.card["tier"] = name.removeprefix("achievement-tier-label--")

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag != "details" or self.card is None:
            return
        self.depth -= 1
        if self.depth:
            return
        card, self.card = self.card, None
        slug = card["slug"]
        name = card.get("alt", "").removeprefix("Achievement: ").strip()
        if not card.get("alt", "").startswith("Achievement: ") or not name:
            raise ValueError(f"Missing achievement name for {slug}")
        if card.get("detail", "").lower() != f"/users/{self.username}/achievements/{slug}/detail":
            raise ValueError(f"Unrecognized achievement detail link for {slug}")

        image_url = card.get("image", "")
        parsed = urlsplit(image_url)
        filename = parsed.path.rsplit("/", 1)[-1]
        image = re.fullmatch(rf"{re.escape(slug)}-([a-z]+)-[a-f0-9]+\.png", filename)
        if (parsed.scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment) != (
                "https", "github.githubassets.com", f"/assets/{filename}", "", "") or not image:
            raise ValueError(f"Unrecognized GitHub image for {slug}")
        tier = card.get("tier", "default")
        if tier not in TIERS | {"default"} or tier != image[1]:
            raise ValueError(f"Inconsistent achievement tier for {slug}")
        badge = Badge(slug, name, image_url, filename, tier)
        if self.badges.setdefault(slug, badge) != badge:
            raise ValueError(f"Conflicting achievement cards for {slug}")


def parse_badges(page, username):
    parser = AchievementGrid(username)
    parser.feed(page)
    parser.close()
    if parser.card is not None or not parser.badges or not parser.sidebar <= parser.badges.keys():
        raise ValueError("Public achievement grid is empty, incomplete, or its markup changed")
    return sorted(parser.badges.values(), key=lambda item: item.slug)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def fetch(url, content_type, limit):
    opener = build_opener(NoRedirect())
    request = Request(url, headers={"User-Agent": "Public GitHub Profile Refresh", "Accept": content_type})
    for attempt in range(3):
        try:
            with opener.open(request, timeout=15) as response:
                if response.headers.get_content_type() != content_type:
                    raise ValueError(f"Unexpected response type from {urlsplit(url).hostname}")
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Response exceeded size limit")
                return data
        except HTTPError as error:
            retry = error.headers.get("Retry-After", "")
            if error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 2 or (retry.isdecimal() and int(retry) > 20):
                raise
            time.sleep(max(2 ** attempt, int(retry) if retry.isdecimal() else 0))
        except (URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def validate_png(data):
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("Achievement image is not a PNG")
    offset = len(PNG_SIGNATURE)
    has_image_data = False
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[offset + 4:end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("Achievement PNG is truncated or corrupt")
        if offset == len(PNG_SIGNATURE):
            if kind != b"IHDR" or size != 13:
                raise ValueError("Missing achievement PNG header")
            width, height = struct.unpack_from(">II", data, offset + 8)
            if not (1 <= width <= 1024 and 1 <= height <= 1024):
                raise ValueError("Unexpected achievement PNG dimensions")
        if kind == b"IDAT" and size:
            has_image_data = True
        if kind == b"IEND" and not size and has_image_data and end + 4 == len(data):
            return
        offset = end + 4
    raise ValueError("Incomplete achievement PNG")


def render_badges(badges, username):
    icons, labels = [], []
    for badge in badges:
        url = escape(f"https://github.com/{username}?{urlencode({'achievement': badge.slug, 'tab': 'achievements'})}")
        label = escape(badge.name if badge.tier == "default" else f"{badge.name} ({badge.tier.title()})")
        icons.append(f'  <a href="{url}"><img src="assets/achievements/{badge.filename}" width="52" height="52" alt="{label}" title="{label}" /></a>')
        labels.append(f'<a href="{url}">{label}</a>')
    return '\n<p align="center">\n' + "\n".join(icons) + '\n</p>\n<p align="center"><sub>' + " · ".join(labels) + "</sub></p>\n"


def refresh(root, username, fetch_url=fetch):
    readme = root / "README.md"
    current = readme.read_text(encoding="utf-8")
    if current.count(START) != 1 or current.count(END) != 1 or current.index(START) >= current.index(END):
        raise ValueError("README achievement markers are missing, duplicated, or out of order")

    page = fetch_url(f"https://github.com/{username}?tab=achievements", "text/html", 2_000_000)
    badges = parse_badges(page.decode("utf-8"), username)
    directory = root / "assets" / "achievements"
    updates = {}
    for badge in badges:
        path = directory / badge.filename
        if path.is_file():
            try:
                validate_png(path.read_bytes())
                continue
            except ValueError:
                pass
        data = fetch_url(badge.image_url, "image/png", 1_000_000)
        validate_png(data)
        updates[path] = data

    updated = current[:current.index(START) + len(START)] + render_badges(badges, username) + current[current.index(END):]
    directory.mkdir(parents=True, exist_ok=True)
    for path, data in updates.items():
        path.write_bytes(data)
    if current != updated:
        readme.write_text(updated, encoding="utf-8", newline="\n")
    expected = {badge.filename for badge in badges}
    for path in directory.glob("*.png"):
        if path.name not in expected:
            path.unlink()
    return len(badges)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("username")
    cli.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = cli.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", args.username):
        cli.error("Invalid GitHub username")
    try:
        print(f"Validated {refresh(args.root, args.username)} official GitHub achievements")
    except (ValueError, OSError) as error:
        sys.exit(f"Achievement refresh stopped: {error}")
