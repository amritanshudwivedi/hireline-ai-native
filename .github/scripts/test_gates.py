"""Tests for the owner gate and the review verdict: python3 -m unittest discover -s .github/scripts"""
import json
import unittest

from owner_gate import reasons
from review_verdict import verdict

PROFILE = {"ownerApproval": {"everyChange": False, "extraPaths": ["^docker-compose\\.yml$"]}}
CODE = "src/main/java/com/hireline/app/pipeline/PipelineForecast.java"
TEST = "src/test/java/com/hireline/app/pipeline/PipelineForecastTest.java"
MIGRATION = "src/main/resources/db/migration/V99__x.sql"


def change(name, status="modified", patch="+int x;", **more):
    return {"filename": name, "status": status, "patch": patch, "changes": 1, **more}


class OwnerGateTest(unittest.TestCase):
    def waits(self, *files, profile=PROFILE, same_repo=True):
        return bool(reasons(list(files), profile, same_repo))

    def test_ordinary_code_and_a_new_test_go_through(self):
        self.assertFalse(self.waits(change(CODE), change(TEST, "added", "+    @Test\n+    void a() {}")))
        self.assertFalse(self.waits(change(MIGRATION, "added", "+CREATE INDEX i ON stage_event (candidate_id);")))

    def test_the_factory_rules_wait(self):
        for name in [".github/workflows/checks.yml", ".factory/profile.json", ".claude/settings.json", "CLAUDE.md",
                     "docs/CLAUDE.md", "pom.xml", ".mvn/extensions.xml", "docker-compose.yml"]:
            self.assertTrue(self.waits(change(name)), name)
        self.assertTrue(self.waits(change("docs/old.yml", "renamed", previous_filename=".github/workflows/checks.yml")))

    def test_weaker_tests_wait(self):
        self.assertTrue(self.waits(change(TEST, "removed", "-x")))
        self.assertTrue(self.waits(change(TEST, patch="-    @Test\n-    void a() {}")))
        self.assertTrue(self.waits(change(TEST, patch="+    @Disabled")))
        self.assertTrue(self.waits({"filename": TEST, "status": "modified", "changes": 9000}))
        self.assertFalse(self.waits(change(TEST, patch="-    @Test\n+    @ParameterizedTest")))

    def test_risky_database_changes_wait(self):
        self.assertTrue(self.waits(change(MIGRATION, "added", "+alter table a drop column b;")))
        self.assertTrue(self.waits(change(MIGRATION, "added", "+UPDATE a SET b = 1;")))
        self.assertTrue(self.waits(change(MIGRATION, "modified", "+-- note")))

    def test_security_forks_and_the_every_change_switch_wait(self):
        self.assertTrue(self.waits(change("src/main/java/com/hireline/adapter/web/SecurityConfig.java")))
        self.assertTrue(self.waits(change(CODE), same_repo=False))
        self.assertTrue(self.waits(change(CODE), profile={"ownerApproval": {"everyChange": True}}))


class VerdictTest(unittest.TestCase):
    def answer(self, *blocking):
        return json.dumps({"summary": "ok", "findings": [
            {"blocking": b, "place": "A.java:1", "problem": "p", "how_to_see_it": "h"} for b in blocking]})

    def test_only_a_clean_answer_passes(self):
        self.assertTrue(verdict(self.answer())[0])
        self.assertTrue(verdict(self.answer(False))[0])
        self.assertFalse(verdict(self.answer(False, True))[0])

    def test_no_answer_or_a_broken_one_fails(self):
        for raw in ["", "{}", "null", "[]", "not json", '{"summary":"s"}', self.answer("no")]:
            self.assertFalse(verdict(raw)[0], raw)


if __name__ == "__main__":
    unittest.main()
