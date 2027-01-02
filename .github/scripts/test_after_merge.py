"""Tests for what happens after a merge. GitHub is replaced, so nothing is started or closed.
python3 -m unittest discover -s .github/scripts
"""
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import after_merge

ROOT = Path(__file__).resolve().parents[2]
REPO = "owner/hireline"
START = ("--method", "POST", f"repos/{REPO}/actions/workflows/image.yml/dispatches", "-f", "ref=main")
OPEN, MERGED, CLOSED = ({"state": "open", "merged": False}, {"state": "closed", "merged": True},
                        {"state": "closed", "merged": False})


def close(number):
    return ("--method", "PATCH", f"repos/{REPO}/issues/{number}", "-f", "state=closed", "-f", "state_reason=completed")


def ticket(number, state="OPEN", repository=REPO):
    return {"number": number, "state": state, "repository": {"nameWithOwner": repository}}


class AfterMergeTest(unittest.TestCase):

    def changes(self, pulls, tickets=()):
        """Everything it changed on GitHub, in order, when the pull request looks like this each time it is asked."""
        pulls, made = iter(pulls), []

        def api(*args):
            if args[0] == f"repos/{REPO}/pulls/7":
                answer = next(pulls)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            if args[0] == "graphql":
                return {"data": {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": list(tickets)}}}}}
            made.append(args)
        with mock.patch.object(after_merge, "api", api), mock.patch.object(after_merge.time, "sleep"), \
                mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": REPO, "PR": "7"}):
            after_merge.main()
        return made

    def test_it_waits_for_the_merge_then_starts_image_and_closes_the_ticket(self):
        self.assertEqual([START, close(13)], self.changes([OPEN, OPEN, MERGED], [ticket(13)]))

    def test_a_pull_request_closed_without_a_merge_changes_nothing(self):
        self.assertEqual([], self.changes([OPEN, CLOSED], [ticket(13)]))

    def test_it_closes_only_open_tickets_of_this_repo(self):
        tickets = [ticket(1, "CLOSED"), ticket(2, repository="someone/else"), ticket(3), ticket(4)]
        self.assertEqual([START, close(3), close(4)], self.changes([MERGED], tickets))

    def test_github_not_answering_once_does_not_stop_it(self):
        self.assertEqual([START], self.changes([subprocess.CalledProcessError(1, "gh"), MERGED]))

    def test_it_does_not_wait_forever(self):
        with mock.patch.object(after_merge.time, "monotonic", side_effect=[0, 1, after_merge.WAIT_SECONDS + 1]), \
                self.assertRaises(TimeoutError):
            self.changes([OPEN, OPEN])


class WorkflowTest(unittest.TestCase):
    WORKFLOW = (ROOT / ".github/workflows/owner-gate.yml").read_text()
    JOB = WORKFLOW.split("\n  after-merge:\n")[1]

    def test_it_is_the_last_job_and_runs_once_the_gate_passes(self):
        self.assertNotRegex(self.JOB, r"(?m)^  \S")
        self.assertIn("    needs: gate\n", self.JOB)
        # Not only "needs": GitHub would skip it whenever the owner's approval was not needed.
        self.assertIn("    if: ${{ !cancelled() && needs.gate.result == 'success' }}\n", self.JOB)

    def test_only_this_job_can_change_anything_and_only_what_it_needs(self):
        self.assertEqual(["actions: write", "issues: write"], re.findall(r"\S+: write\b", self.WORKFLOW))
        self.assertEqual(2, self.JOB.count(": write"))

    def test_it_runs_mains_copy_and_outlasts_the_wait(self):
        self.assertNotIn("ref:", self.JOB)
        minutes = int(re.search(r"timeout-minutes: (\d+)", self.JOB).group(1))
        self.assertGreater(minutes * 60, after_merge.WAIT_SECONDS)


if __name__ == "__main__":
    unittest.main()
