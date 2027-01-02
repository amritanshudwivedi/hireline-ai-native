"""Tests for the owner gate and the review verdict: python3 -m unittest discover -s .github/scripts"""
import json
import unittest
from pathlib import Path

from live_rule import differences
from owner_gate import reasons
from review_verdict import verdict

ROOT = Path(__file__).resolve().parents[2]
# Calls every file safe, so these tests show that the risky changes wait even when a profile lists too much.
PROFILE = {"ownerApproval": {"everyChange": False, "withoutOwner": [".*"], "extraPaths": ["^docker-compose\\.yml$"]}}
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
                     "docs/CLAUDE.md", "docs/.claude/skills/x/SKILL.md", "pom.xml", ".mvn/extensions.xml", "docker-compose.yml"]:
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
        self.assertTrue(self.waits(change(CODE), profile={"ownerApproval": {**PROFILE["ownerApproval"], "everyChange": True}}))

    def test_a_profile_without_a_short_list_lets_nothing_through(self):
        self.assertTrue(self.waits(change("docs/a.md"), profile={"ownerApproval": {"everyChange": False}}))


class RealProfileTest(unittest.TestCase):
    """The product's own profile, exactly as it is, so these also show that everyChange is off."""
    JAVA, RESOURCES = "src/main/java/com/hireline/", "src/main/resources/"

    def setUp(self):
        self.profile = json.loads((ROOT / ".factory/profile.json").read_text())

    def waits(self, *files):
        return bool(reasons(list(files), self.profile, True))

    def test_the_short_list_does_not_wait(self):
        self.assertIs(False, self.profile["ownerApproval"]["everyChange"])
        for name in [self.RESOURCES + "templates/goals/view.html", self.RESOURCES + "templates/error.html",
                     self.RESOURCES + "static/app.css", self.RESOURCES + "static/images/logo.png",
                     "docs/product-rules.md", "docs/images/dashboard-funnel.jpg", "README.md", CODE,
                     self.JAVA + "core/pipeline/Funnel.java", self.JAVA + "core/scoring/ResumeScorer.java"]:
            self.assertFalse(self.waits(change(name)), name)
            self.assertFalse(self.waits(change(name, "added")), name)
        for name in [TEST, "src/test/e2e/java/com/hireline/e2e/NewE2ETest.java"]:
            self.assertFalse(self.waits(change(name, "added", "+    @Test\n+    void a() {}")), name)

    def test_a_test_file_that_already_exists_waits(self):
        self.assertTrue(self.waits(change(TEST, patch="+    @Test\n+    void b() {}")))
        self.assertTrue(self.waits(change(TEST, "removed", "-x")))
        for old, new in [(TEST, TEST.replace("Forecast", "New")), (TEST, "docs/a.md"), ("docs/a.md", TEST)]:
            self.assertTrue(self.waits(change(new, "renamed", None, previous_filename=old)), new)

    def test_everything_outside_the_short_list_waits(self):
        for name in [
            # A new folder, also one next to or inside a folder on the list.
            "newfolder/a.txt", "newfolder/a.md", self.JAVA + "app/newfolder/A.java",
            self.JAVA + "core/newfolder/A.java", self.JAVA + "app/pipeline/newfolder/A.java",
            self.RESOURCES + "newfolder/a.html", "src/main/java/com/other/Main.java",
            # Another kind of file in a folder on the list.
            self.RESOURCES + "static/copy.js", self.RESOURCES + "static/a.svg", self.RESOURCES + "static/a.html",
            self.RESOURCES + "templates/a.js", "docs/a.html", "docs/a.sh", self.JAVA + "core/scoring/a.txt",
            "src/test/resources/junit-platform.properties", "src/test/java/com/hireline/core/scoring/ResumeScorer.java",
            # A name that only looks like one on the list.
            "other/README.md", "README.md.sh", "README.md\n", "x/docs/a.md", self.RESOURCES + "templates.html",
            self.JAVA + "core/scoringrules/A.java", "x/" + CODE,
            # Ordinary product code.
            self.JAVA + "core/candidate/StageRules.java", self.JAVA + "adapter/db/JdbcStageEventRepository.java",
        ]:
            for status in ["added", "modified"]:
                self.assertTrue(self.waits(change(name, status)), f"{status} {name}")

    def test_one_file_outside_the_short_list_is_enough(self):
        outside = change(self.JAVA + "app/newfolder/A.java")
        self.assertTrue(self.waits(change(CODE), change("docs/a.md"), outside))
        self.assertTrue(self.waits(outside, change(CODE), change("docs/a.md")))
        self.assertTrue(self.waits(change("docs/a.md", "renamed", previous_filename=outside["filename"])))

    def test_each_risky_change_in_claude_md_waits(self):
        for name in [
            ".github/workflows/checks.yml", ".claude/settings.json", ".factory/profile.json", ".factory/README.md",
            "CLAUDE.md", "pom.xml",
            # Claude's instructions, anywhere in the repo.
            "docs/CLAUDE.md", "newfolder/CLAUDE.md", "docs/.claude/skills/x/SKILL.md", "newfolder/.claude/settings.json",
            self.RESOURCES + "templates/.claude/a.html", self.RESOURCES + "static/x/.claude/a.css",
            # Login and security, private links included.
            self.JAVA + "adapter/web/SecurityConfig.java", self.JAVA + "adapter/web/ManagerController.java",
            self.RESOURCES + "templates/login.html",
            # Email: what sends it, and its words.
            self.JAVA + "app/email/SendDueEmails.java", self.JAVA + "core/candidate/RejectionFeedback.java",
            self.RESOURCES + "email/offer.txt", self.RESOURCES + "static/reject-feedback.js",
            # Money: the AI calls, their limits, the prompts and the settings.
            self.JAVA + "adapter/llm/OpenAiCompatibleLlmClient.java", self.JAVA + "core/agent/AgentCall.java",
            self.JAVA + "core/interview/CandidateInput.java", self.RESOURCES + "prompts/intake-turn.v2.md",
            self.RESOURCES + "application.yml", self.RESOURCES + "config/application.yml", "docker-compose.yml",
            ".env.example",
        ]:
            for status in ["added", "modified"]:
                self.assertTrue(self.waits(change(name, status)), f"{status} {name}")
        self.assertTrue(self.waits(change(MIGRATION, "added", "+DROP TABLE a;")))

    def test_the_documents_describe_the_short_list(self):
        for name in [".factory/README.md", "CLAUDE.md"]:
            text = (ROOT / name).read_text()
            for part in ["src/main/resources/templates/", "src/main/resources/static/", "`docs/`", "`README.md`",
                         "new Java test files in `src/test/`", "`app/pipeline/`", "`core/pipeline/`", "`core/scoring/`"]:
                self.assertIn(part, text, name)
        self.assertIn("`ownerApproval.everyChange` in `profile.json` is `false`", (ROOT / ".factory/README.md").read_text())


class AutoMergeTest(unittest.TestCase):
    def test_it_may_close_the_ticket(self):
        workflow = (ROOT / ".github/workflows/auto-merge.yml").read_text()
        self.assertIn("\n    permissions:\n      contents: write\n      issues: write\n      pull-requests: write\n", workflow)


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


class LiveRuleTest(unittest.TestCase):
    CHECKS = {"type": "required_status_checks", "parameters": {"strict": True}}

    def test_the_same_rules_pass_in_any_order(self):
        live = [{**self.CHECKS, "ruleset_id": 1}, {"type": "deletion", "ruleset_id": 1}]
        self.assertEqual([], differences([{"type": "deletion"}, self.CHECKS], live))

    def test_any_difference_is_found(self):
        self.assertEqual(1, len(differences([self.CHECKS], [])))
        self.assertEqual(1, len(differences([], [self.CHECKS])))
        self.assertEqual(1, len(differences([self.CHECKS], [{**self.CHECKS, "parameters": {"strict": False}}])))
        self.assertEqual(1, len(differences([self.CHECKS], [{**self.CHECKS, "parameters": {"strict": True, "new": []}}])))


if __name__ == "__main__":
    unittest.main()
