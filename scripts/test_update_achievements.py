from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from update_achievements import END, PNG_SIGNATURE, START, parse_badges, refresh


def card(slug, name, tier="default"):
    return f'''<details data-achievement-slug="{slug}">
      <img class="achievement-badge-card" alt="Achievement: {name}"
           src="https://github.githubassets.com/assets/{slug}-{tier}-abcdef012345.png" />
      {f'<span class="achievement-tier-label--{tier}"></span>' if tier != 'default' else ''}
      <details-dialog src="/users/sample/achievements/{slug}/detail"></details-dialog>
    </details>'''


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(b"\0\xff")) + chunk(b"IEND", b""))


class AchievementTests(unittest.TestCase):
    def test_detects_new_slugs_and_all_tiers_without_duplicates(self):
        bronze = card("first", "First", "bronze")
        page = bronze + bronze + card("second", "Second", "silver") + card("third", "Third", "gold")
        self.assertEqual([badge.tier for badge in parse_badges(page, "sample")], ["bronze", "silver", "gold"])

    def test_rejects_sidebar_without_grid_card_and_external_image(self):
        sidebar = '<img data-hovercard-type="achievement" data-hovercard-url="/users/sample/achievements/missing/detail">'
        valid = card("first", "First")
        for page in (sidebar, sidebar + valid, valid.replace("github.githubassets.com", "example.com")):
            with self.subTest(page=page), self.assertRaises(ValueError):
                parse_badges(page, "sample")

    def test_keeps_previous_badges_on_failed_refresh_and_updates_on_upgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            readme = root / "README.md"
            readme.write_text(f"Introduction\n{START}\n{END}\nProjects\n", encoding="utf-8")
            badge_dir = root / "assets" / "achievements"
            page = card("first", "First", "bronze")
            image = PNG
            calls = []

            def fetch(url, *_):
                calls.append(url)
                return page.encode() if url.startswith("https://github.com/") else image

            refresh(root, "sample", fetch)
            before = readme.read_bytes()
            old_path = next(badge_dir.iterdir())
            self.assertIn(b"First (Bronze)", before)
            self.assertTrue(before.startswith(b"Introduction\n"))
            self.assertTrue(before.endswith(b"\nProjects\n"))
            calls.clear()
            refresh(root, "sample", fetch)
            self.assertEqual(len(calls), 1)
            self.assertEqual(readme.read_bytes(), before)

            page = card("first", "First", "silver")
            image = PNG[:-2]
            with self.assertRaises(ValueError):
                refresh(root, "sample", fetch)
            self.assertEqual(readme.read_bytes(), before)
            self.assertEqual(old_path.read_bytes(), PNG)

            image = PNG
            refresh(root, "sample", fetch)
            self.assertIn(b"First (Silver)", readme.read_bytes())
            self.assertEqual(len(list(badge_dir.iterdir())), 1)
            self.assertFalse(old_path.exists())
