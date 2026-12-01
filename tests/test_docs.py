from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DOCS = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")])
ATTRIBUTION = (
    "Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated "
    "with, endorsed, or sponsored by Lime Technology, Inc."
)


def prose(path):
    """Returns the Markdown text without fenced code blocks."""
    return re.sub(r"^```.*?^```", "", path.read_text(), flags=re.MULTILINE | re.DOTALL)


def anchors(path):
    """Returns the heading anchors that GitHub creates for a Markdown file."""
    seen = {}
    result = set()
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*#*\s*$", prose(path), re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        result.add(slug if count == 0 else f"{slug}-{count}")
    return result


class DocumentationTests(unittest.TestCase):
    def test_relative_links_and_anchors_resolve(self):
        for document in PUBLIC_DOCS:
            for target in re.findall(r"\]\(([^)\s]+)\)", prose(document)):
                if re.match(r"[a-z]+:", target):
                    continue
                with self.subTest(document=document.name, link=target):
                    name, _, anchor = target.partition("#")
                    linked = (document.parent / name).resolve() if name else document
                    self.assertTrue(linked.exists(), f"{linked} does not exist")
                    if anchor:
                        self.assertEqual(linked.suffix, ".md")
                        self.assertIn(anchor, anchors(linked))

    def test_trademark_notice_follows_the_first_unraid_reference(self):
        for document in PUBLIC_DOCS:
            with self.subTest(document=document.name):
                text = document.read_text()
                first = text.index("Unraid")
                self.assertIn(ATTRIBUTION, text)
                self.assertLess(text.index(ATTRIBUTION) - first, 200)

    def test_upstream_overlays_are_shipped_or_documented(self):
        # The upstream .env.example names optional overlays. The plugin supports only the default Compose list.
        overlays = set(re.findall(r"\b([a-z0-9-]+\.compose\.yml)\b", (ROOT / ".env.example").read_text()))
        self.assertTrue(overlays)
        guide = (ROOT / "docs/manual-deployment.md").read_text()
        for overlay in sorted(overlays):
            with self.subTest(overlay=overlay):
                self.assertIn(f"`{overlay}`", guide)


if __name__ == "__main__":
    unittest.main()
