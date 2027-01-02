"""Tests for the owner gate and the review verdict: python3 -m unittest discover -s .github/scripts"""
import json
import re
import unittest
from pathlib import Path

from live_rule import differences
from owner_gate import reasons
from review_verdict import verdict

ROOT = Path(__file__).resolve().parents[2]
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


class RealProfileTest(unittest.TestCase):
    """The product's own profile, judged without the every-change switch, which would hide a missing path."""

    def setUp(self):
        self.profile = json.loads((ROOT / ".factory/profile.json").read_text())

    def waits(self, file):
        rules = {**self.profile["ownerApproval"], "everyChange": False}
        return bool(reasons([file], {"ownerApproval": rules}, True))

    def test_each_risky_change_in_claude_md_waits(self):
        java, resources = "src/main/java/com/hireline/", "src/main/resources/"
        for name in [
            ".github/workflows/checks.yml", ".claude/settings.json", ".factory/profile.json", "CLAUDE.md", "pom.xml",
            java + "adapter/web/LoginController.java", java + "adapter/web/SecurityConfig.java",
            # Email: what sends it, what queues it, and its words.
            java + "app/email/SendDueEmails.java", java + "core/port/EmailSender.java",
            java + "adapter/db/JdbcEmailOutbox.java", java + "app/candidate/StageEmails.java",
            resources + "email/offer.txt",
            # Money: the AI calls, the cache that saves them, which provider is paid, the prompts and the settings.
            java + "adapter/llm/OpenAiCompatibleLlmClient.java", java + "app/llm/StructuredLlmCall.java",
            java + "core/port/LlmClient.java", java + "adapter/db/JdbcLlmCache.java",
            java + "adapter/db/JdbcProviderChoiceStore.java", resources + "prompts/intake-turn.v2.md",
            resources + "application.yml", resources + "application-demo.yml", "docker-compose.yml", ".env.example",
            # The limits on paid AI calls.
            java + "core/agent/AgentCall.java", java + "core/manager/ManagerCall.java",
            java + "core/candidate/CandidateQuestion.java", java + "core/goal/Intake.java",
            # A new use case waits until someone decides it is harmless.
            java + "app/somethingnew/DoIt.java",
        ]:
            self.assertTrue(self.waits(change(name)), name)
        self.assertTrue(self.waits(change(TEST, "removed", "-x")))
        self.assertTrue(self.waits(change(MIGRATION, "added", "+DROP TABLE a;")))

    def test_all_code_that_calls_the_ai_sends_email_or_checks_a_private_link_waits(self):
        """Reads the source, so a new caller in a place the profile doesn't cover fails here."""
        risky = re.compile(
            r"import com\.hireline\.(app\.(llm|email)\.|core\.port\.(LlmClient|FallbackLlm|EmailOutbox|EmailSender);)"
            r"|InBackground\(|@PathVariable[^,)]*token|\btoken = :", re.I)
        found = [p.relative_to(ROOT).as_posix() for p in (ROOT / "src/main/java").rglob("*.java")
                 if risky.search(p.read_text())]
        self.assertGreater(len(found), 40)
        self.assertEqual([], [name for name in found if not self.waits(change(name))])

    def test_ordinary_changes_do_not_wait(self):
        for name in [CODE, "src/main/java/com/hireline/core/candidate/StageRules.java",
                     "src/main/java/com/hireline/adapter/db/JdbcStageEventRepository.java",
                     "src/main/resources/templates/goals/view.html", "docs/product-rules.md", "README.md"]:
            self.assertFalse(self.waits(change(name)), name)

    def test_the_readme_says_what_the_switch_is_set_to(self):
        value = json.dumps(self.profile["ownerApproval"]["everyChange"])
        readme = (ROOT / ".factory/README.md").read_text()
        self.assertIn(f"`ownerApproval.everyChange` in `profile.json` is `{value}`", readme)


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
