"""Tests for the owner gate and the review verdict: python3 -m unittest discover -s .github/scripts"""
import json
import re
import unittest
from pathlib import Path

from live_rule import differences
from owner_gate import reasons
from review_verdict import verdict

ROOT = Path(__file__).resolve().parents[2]
# Calls every file safe, so these tests show what waits even when a profile lists too much.
PROFILE = {"ownerApproval": {"everyChange": False, "withoutOwner": ["."], "extraPaths": ["^docker-compose\\.yml$"]}}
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

    def test_a_test_that_stops_running_waits(self):
        moved = change("docs/PipelineForecastTest.java", "renamed", None, previous_filename=TEST)
        self.assertTrue(self.waits({**moved, "changes": 0}))
        for why, patch in {
            "another test in its place": "-    @Test\n-    void a() {}\n+    @Test\n+    void b() {}",
            "commented out by line": "-    @Test\n-    void a() {}\n+    // @Test\n+    // void a() {}",
            "commented out": "+    /*\n     @Test\n     void a() {}\n+    */",
            "commented out as Javadoc": "+    /**\n     @Test\n     void a() {}\n+    */",
            "a comment opened after code": "-    }\n+    } /*\n     @Test\n     void a() {}\n+    */",
            "a comment that ends in another hunk": "@@ -1 +1 @@\n+    /*\n     int x;\n@@ -90 +91 @@\n     int y;\n+    */",
            "inside a string": '+    String s = """\n     @Test\n     void a() {}\n+    """;',
            "an abstract class": "-class ATest {\n+abstract class ATest {",
            "abstract on its own line": "+abstract\n class ATest {",
            "an inner class": "+    class Inner {\n     @Test\n     void a() {}\n+    }",
            "an inner class over two hunks": "@@ -1 +1 @@\n+    class Inner {\n@@ -90 +91 @@\n+    }",
            "private": "-    void a() {\n+    private void a() {",
            "static on its own line": "     @Test\n+    static\n     void a() {",
            "its mark moved to another method": "-    @Test\n     void a() {\n     }\n+    @Test\n     void b() {\n     }",
            "its mark taken by a new method": "     @Test\n+    void b() {\n+    }\n+\n     void a() {",
            "aborted": "+        Assumptions.abort();",
            "aborted with a static import": "+        abort(\"later\");",
            "left early": "     void a() {\n+        if (x) return;",
            "its checks removed": "     void a() {\n-        assertEquals(1, x);\n     }",
            "a condition": "+    @EnabledOnOs(OS.MAC)",
        }.items():
            self.assertTrue(self.waits(change(TEST, patch=patch)), why)

    def test_ordinary_edits_to_a_test_file_go_through(self):
        for why, patch in {
            "a new test": "     }\n \n+    /**\n+     * Why { this matters.\n+     */\n+    @Test\n+    void b() {\n+        assertEquals(1, x);\n+    }\n }",
            "a new test, as git often shows it": "     void a() {\n         x();\n+    }\n+\n+    @Test\n+    void b() {\n+        y();\n     }\n }",
            "a new test above another": "     @Test\n+    void b() {\n+    }\n+\n+    @Test\n     void a() {",
            "a changed check": "     @Test\n     void a() {\n-        assertEquals(\"{\", x);\n+        assertEquals(\"http://a\", x);\n     }",
            "a changed signature": "-    void a() {\n+    void a() throws Exception {",
            "a helper type": "+    record Pair(int a, int b) {\n+    }",
        }.items():
            self.assertFalse(self.waits(change(TEST, patch=patch)), why)

    def test_a_profile_without_a_short_list_lets_nothing_through(self):
        self.assertTrue(self.waits(change("docs/a.md"), profile={"ownerApproval": {"everyChange": False}}))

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
    JAVA, RESOURCES = "src/main/java/com/hireline/", "src/main/resources/"

    def setUp(self):
        self.profile = json.loads((ROOT / ".factory/profile.json").read_text())

    def waits(self, *files):
        rules = {**self.profile["ownerApproval"], "everyChange": False}
        return bool(reasons(list(files), {"ownerApproval": rules}, True))

    def test_the_short_list_does_not_wait(self):
        for name in [self.RESOURCES + "templates/goals/view.html", self.RESOURCES + "static/app.css",
                     "docs/product-rules.md", "docs/images/dashboard-funnel.jpg", "README.md", CODE,
                     self.JAVA + "core/pipeline/Funnel.java", self.JAVA + "core/scoring/ResumeScorer.java"]:
            self.assertFalse(self.waits(change(name)), name)
        for name in [TEST, "src/test/e2e/java/com/hireline/e2e/NewE2ETest.java"]:
            self.assertFalse(self.waits(change(name, "added", "+    @Test\n+    void a() {}")), name)
            self.assertFalse(self.waits(change(name, patch="+        assertEquals(1, x);")), name)

    def test_everything_outside_the_short_list_waits(self):
        for name in [
            # A new folder, also one inside a folder of the short list.
            "newfolder/a.txt", self.JAVA + "app/newfolder/A.java", self.JAVA + "core/newfolder/A.java",
            self.JAVA + "app/pipeline/newfolder/A.java", "src/main/java/com/other/Main.java",
            self.RESOURCES + "newfolder/a.txt", "src/test/resources/junit-platform.properties",
            # A name that only looks like one on the list.
            "other/README.md", "README.md.sh", "x/docs/a.md", self.RESOURCES + "templates.yml",
            self.JAVA + "core/scoringrules/A.java",
            # Ordinary product code.
            self.JAVA + "core/candidate/StageRules.java", self.JAVA + "adapter/db/JdbcStageEventRepository.java",
        ]:
            self.assertTrue(self.waits(change(name)), name)

    def test_one_file_outside_the_short_list_is_enough(self):
        outside = change(self.JAVA + "app/newfolder/A.java")
        self.assertTrue(self.waits(change(CODE), change("docs/a.md"), outside))
        self.assertTrue(self.waits(outside, change(CODE), change("docs/a.md")))
        self.assertTrue(self.waits(change("docs/a.md", "renamed", previous_filename=outside["filename"])))

    def test_each_risky_change_in_claude_md_waits(self):
        for name in [
            ".github/workflows/checks.yml", ".claude/settings.json", ".factory/profile.json", "CLAUDE.md",
            "docs/CLAUDE.md", "pom.xml",
            # Login and security, private links included.
            self.JAVA + "adapter/web/SecurityConfig.java", self.JAVA + "adapter/web/ManagerController.java",
            self.RESOURCES + "templates/login.html",
            # Email: what sends it, and its words.
            self.JAVA + "app/email/SendDueEmails.java", self.JAVA + "core/candidate/RejectionFeedback.java",
            self.RESOURCES + "email/offer.txt", self.RESOURCES + "static/reject-feedback.js",
            # Money: the AI calls, their limits, the prompts and the settings.
            self.JAVA + "adapter/llm/OpenAiCompatibleLlmClient.java", self.JAVA + "core/agent/AgentCall.java",
            self.JAVA + "core/interview/CandidateInput.java", self.RESOURCES + "prompts/intake-turn.v2.md",
            self.RESOURCES + "application.yml", self.RESOURCES + "application-demo.properties",
            self.RESOURCES + "config/application.yml", "docker-compose.yml", ".env.example",
        ]:
            self.assertTrue(self.waits(change(name)), name)
        self.assertTrue(self.waits(change(TEST, "removed", "-x")))
        self.assertTrue(self.waits(change(MIGRATION, "added", "+DROP TABLE a;")))

    def test_the_safe_maths_uses_only_saved_data(self):
        """If the forecast or scoring starts to use the AI, email or private links, this fails. Changing it waits."""
        allowed = re.compile(
            r"java\.(util|time|math)\.[\w.]+|org\.springframework\.(stereotype\.Service|boot\.context\.properties\.\w+)"
            r"|com\.hireline\.(app\.(pipeline(\.\w+)*|goal\.RoundPlans|interview\.InterviewSpecs)"
            r"|core\.(candidate|goal|interview|pipeline|profile|resume|scoring)(\.\w+)*"
            r"|core\.port\.(Candidate|Goal|Interview|ResumeFact|RoleProfile|RoundFeedback|StageEvent)Repository)")
        files = [p for p in (ROOT / "src/main/java").rglob("*.java")
                 if not self.waits(change(p.relative_to(ROOT).as_posix()))]
        self.assertTrue(files)
        found = [(p.name, used) for p in files
                 for used in re.findall(r"\b(?:com|org|net|io|javax?|jakarta)\.\w[\w.]*", p.read_text())
                 if not allowed.fullmatch(used)]
        self.assertEqual([], found)

    def test_the_documents_describe_the_switch_and_the_short_list(self):
        readme, claude = (ROOT / ".factory/README.md").read_text(), (ROOT / "CLAUDE.md").read_text()
        value = json.dumps(self.profile["ownerApproval"]["everyChange"])
        self.assertIn(f"`ownerApproval.everyChange` in `profile.json` is `{value}`", readme)
        for part in ["src/main/resources/templates/", "src/main/resources/static/", "docs/", "README.md",
                     "app/pipeline/", "core/pipeline/", "core/scoring/", "tests"]:
            self.assertIn(part, readme)
            self.assertIn(part, claude)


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
