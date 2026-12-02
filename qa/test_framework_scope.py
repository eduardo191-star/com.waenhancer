"""QA suite: framework scope and version-rule contracts.

Validates the checked-in manifest and resources against the contracts
documented in docs/client-compatibility.md and README.md:

1. `android` (System Framework) is not part of the declared Xposed scope.
2. The manager package and the official clients are declared targets.
3. Every built-in version rule is an exact version or a branch pattern
   ending in `.xx` or `.*`.
4. The rule range quoted in docs/client-compatibility.md matches the rules
   actually packaged in arrays.xml (the resource is authoritative).

Run from the repository root:

    python3 qa/test_framework_scope.py

Standard library only; no device, framework or network access required.
"""

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "app" / "src" / "main" / "AndroidManifest.xml"
ARRAYS = REPO_ROOT / "app" / "src" / "main" / "res" / "values" / "arrays.xml"
COMPAT_DOC = REPO_ROOT / "docs" / "client-compatibility.md"

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

BRANCH_RULE = re.compile(r"^\d+\.\d+\.\d+\.(?:xx|\*)$")
EXACT_VERSION = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
DOC_RANGE = re.compile(
    r"built-in rules are `(\d+\.\d+\.\d+\.(?:xx|\*))`"
    r" through `(\d+\.\d+\.\d+\.(?:xx|\*))`"
)


def load_scope() -> list[str]:
    root = ET.parse(ARRAYS).getroot()
    for array in root.iter("string-array"):
        if array.get("name") == "xposed_scope":
            return [item.text or "" for item in array.findall("item")]
    raise AssertionError("xposed_scope array missing from arrays.xml")


def load_version_rules() -> list[str]:
    root = ET.parse(ARRAYS).getroot()
    for array in root.iter("string-array"):
        if array.get("name") == "universal_supported_versions":
            return [item.text or "" for item in array.findall("item")]
    raise AssertionError("universal_supported_versions array missing from arrays.xml")


class FrameworkScopeTest(unittest.TestCase):
    def test_system_framework_is_not_a_declared_target(self):
        """README step 4 and client-compatibility.md both state that the
        System Framework (`android`) is not part of the declared scope."""
        self.assertNotIn("android", load_scope())

    def test_scope_declares_manager_and_official_clients(self):
        scope = load_scope()
        for package in ("com.waenhancer", "com.whatsapp", "com.whatsapp.w4b"):
            self.assertIn(package, scope)

    def test_version_rules_are_exact_or_branch_patterns(self):
        """client-compatibility.md: rules may be exact strings or branch
        patterns ending in `.xx` or `.*`; they are string/prefix matches."""
        for rule in load_version_rules():
            self.assertTrue(
                BRANCH_RULE.match(rule) or EXACT_VERSION.match(rule),
                f"rule {rule!r} is neither an exact version nor a branch pattern",
            )

    def test_documented_rule_range_matches_packaged_rules(self):
        """The range quoted in docs/client-compatibility.md must match the
        rules packaged in arrays.xml, which the doc names as authoritative."""
        rules = load_version_rules()
        branch_rules = sorted(r for r in rules if BRANCH_RULE.match(r))
        self.assertTrue(branch_rules, "no branch rules packaged in arrays.xml")
        packaged_low, packaged_high = branch_rules[0], branch_rules[-1]

        match = DOC_RANGE.search(COMPAT_DOC.read_text(encoding="utf-8"))
        self.assertIsNotNone(
            match, "client-compatibility.md no longer states a built-in rule range"
        )
        documented_low, documented_high = match.group(1), match.group(2)
        self.assertEqual(
            (documented_low, documented_high),
            (packaged_low, packaged_high),
            "documented rule range drifted from arrays.xml "
            f"(doc: {documented_low}..{documented_high}, "
            f"arrays.xml: {packaged_low}..{packaged_high})",
        )


if __name__ == "__main__":
    unittest.main()
