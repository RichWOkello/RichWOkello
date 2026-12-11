"""Refresh the profile card from GitHub's public repository catalog."""

import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from xml.sax.saxutils import escape

USER = "RichWOkello"
OUTPUT = Path(__file__).resolve().parents[1] / "assets/github-activity.svg"


def fetch_public_originals():
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-activity-generator",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    repos = {}
    for page in range(1, 101):
        url = f"https://api.github.com/users/{USER}/repos?type=owner&per_page=100&page={page}"
        with urlopen(Request(url, headers=headers), timeout=30) as response:
            batch = json.load(response)
            has_next_page = 'rel="next"' in response.headers.get("Link", "")
        if not isinstance(batch, list):
            raise ValueError("Unexpected response from GitHub API")
        for repo in batch:
            if (
                repo["owner"]["login"].casefold() == USER.casefold()
                and repo["visibility"] == "public"
                and not repo["private"]
                and not repo["fork"]
            ):
                repos[repo["id"]] = repo
        if not has_next_page:
            return list(repos.values())
    raise RuntimeError("Pagination limit reached before all repositories were read")


def render_card(repos, date):
    metrics = [
        ("Public originals", len(repos)),
        ("Stars received", sum(repo["stargazers_count"] for repo in repos)),
        ("Forks received", sum(repo["forks_count"] for repo in repos)),
    ]
    languages = Counter(repo["language"] for repo in repos if repo.get("language"))
    ordered_languages = sorted(languages.items(), key=lambda item: (-item[1], item[0]))
    rows = ordered_languages or [("No primary languages reported", None)]
    footer_y = 178 + len(rows) * 21
    height = footer_y + 18
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 520 {height}" '
        'role="img" aria-labelledby="title desc">',
        '<title id="title">GitHub repository activity</title>',
        '<desc id="desc">Public original repositories, stars, forks and primary language counts.</desc>',
        f'<rect width="520" height="{height}" rx="16" fill="#0d1b2a"/>',
        '<g font-family="Arial,sans-serif" fill="#e9f3ff">',
        '<text x="20" y="31" font-size="20" font-weight="700">GitHub activity</text>',
    ]
    for index, (label, value) in enumerate(metrics):
        x = 20 + index * 162
        parts.extend([
            f'<rect x="{x}" y="46" width="156" height="76" rx="10" fill="#172c40"/>',
            f'<text x="{x + 12}" y="70" font-size="16">{label}</text>',
            f'<text x="{x + 12}" y="105" font-size="27" font-weight="700">{value:,}</text>',
        ])
    parts.append('<text x="20" y="150" font-size="16" font-weight="700">Primary languages</text>')
    for index, (language, count) in enumerate(rows):
        y = 173 + index * 21
        parts.append(f'<text x="20" y="{y}" font-size="15">{escape(language)}</text>')
        if count is not None:
            parts.append(f'<text x="500" y="{y}" font-size="15" text-anchor="end">{count}</text>')
    parts.append(
        f'<text x="20" y="{footer_y}" font-size="14" fill="#b8cfe5">Updated {date} UTC</text>'
        "</g></svg>"
    )
    return "\n".join(parts) + "\n"


def refresh():
    svg = render_card(fetch_public_originals(), datetime.now(timezone.utc).date())
    ElementTree.fromstring(svg)
    temp_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=OUTPUT.parent, delete=False
        ) as temp:
            temp_path = Path(temp.name)
            temp.write(svg)
        temp_path.replace(OUTPUT)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        refresh()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ElementTree.ParseError) as error:
        sys.exit(f"Activity refresh failed. Existing snapshot preserved. {error}")
