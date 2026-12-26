"""Version surfaces must agree with the shipped version.

tiny-router's llms.txt advertised 0.5.0 while the package shipped 0.9.7 -
four minor releases of drift in the one file an agent is most likely to read
before deciding whether to use the router. Nothing failed, because the only
version test in this repo compared pyproject.toml to the module's
__version__ - a check that can never fail once both are bumped together.

These assertions are on *contracts* (llms.txt names the current version; the
badge names the current version) rather than on literal version strings, so
they keep working across future bumps instead of breaking on every release.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent
PYPROJECT = REPO / "pyproject.toml"


def _pyproject_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    assert match, "pyproject.toml has no version field"
    return match.group(1)


class TestLlmsTxtVersion(unittest.TestCase):
    """llms.txt is what an agent reads instead of the CHANGELOG."""

    def test_llms_txt_advertises_the_shipped_version(self) -> None:
        version = _pyproject_version()
        text = (REPO / "llms.txt").read_text(encoding="utf-8")
        match = re.search(
            r"^-\s*\*\*Latest version:\*\*\s*([0-9]+\.[0-9]+\.[0-9]+)", text, re.M
        )
        self.assertIsNotNone(match, "llms.txt has no '**Latest version:**' line")
        self.assertEqual(
            match.group(1),
            version,
            "llms.txt says %s but the package ships %s" % (match.group(1), version),
        )


class TestReadmeVersionBadge(unittest.TestCase):
    def test_readme_badge_matches_shipped_version(self) -> None:
        version = _pyproject_version()
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        badges = re.findall(r"badge/version-([0-9]+\.[0-9]+\.[0-9]+)", readme)
        self.assertTrue(badges, "README.md has no shields.io version badge")
        self.assertIn(
            version,
            badges,
            "README badge says %s but the package ships %s"
            % (", ".join(sorted(set(badges))), version),
        )


class TestPackageJsonVersion(unittest.TestCase):
    """package.json is tracked but nothing reads it."""

    def test_package_json_matches_pyproject(self) -> None:
        version = _pyproject_version()
        data = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(
            data["version"],
            version,
            "package.json version does not match pyproject.toml",
        )


class TestChangelogVersion(unittest.TestCase):
    def test_changelog_documents_the_shipped_version(self) -> None:
        version = _pyproject_version()
        changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(
            changelog,
            r"(?m)^## \[%s\]" % re.escape(version),
            "CHANGELOG.md has no ## [%s] entry" % version,
        )


if __name__ == "__main__":
    unittest.main()
