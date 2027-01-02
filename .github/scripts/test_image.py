"""Tests for the image, its check and its workflow. They need Docker, and build the image once.
python3 -m unittest discover -s .github/scripts
"""
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

import image

ROOT = Path(__file__).resolve().parents[2]


class PublishTest(unittest.TestCase):
    """What is kept, and when. Docker is replaced, so nothing is built or sent."""

    KEPT = "ghcr.io/owner/hireline:abc123"

    def publish(self, exists=False, check_fails=False):
        """The steps that ran, in order."""
        steps = mock.Mock()
        steps.exists.return_value = exists
        steps.check.side_effect = RuntimeError("did not answer") if check_fails else None
        with mock.patch.multiple(image, exists=steps.exists, build=steps.build, check=steps.check, docker=steps.docker):
            try:
                image.publish("Owner/HireLine", "abc123")
            except RuntimeError:
                self.assertTrue(check_fails)
            else:
                self.assertFalse(check_fails)
        return steps.mock_calls

    def test_a_new_commit_is_built_then_checked_then_kept(self):
        self.assertEqual([mock.call.exists(self.KEPT), mock.call.build(self.KEPT, "Owner/HireLine", "abc123"),
                          mock.call.check(self.KEPT), mock.call.docker("push", self.KEPT)], self.publish())

    def test_a_commit_that_has_an_image_is_left_alone(self):
        self.assertEqual([mock.call.exists(self.KEPT)], self.publish(exists=True))

    def test_an_image_that_fails_its_check_is_not_kept(self):
        self.assertEqual(["exists", "build", "check"], [call[0] for call in self.publish(check_fails=True)])


class WorkflowTest(unittest.TestCase):
    WORKFLOW = (ROOT / ".github/workflows/image.yml").read_text()

    def test_it_runs_only_on_a_schedule_or_by_hand(self):
        triggers = re.search(r"^on:\n((?:[ ].*\n)+)", self.WORKFLOW, re.M).group(1)
        self.assertEqual(["schedule", "workflow_dispatch"], re.findall(r"^  (\w+):", triggers, re.M))

    def test_it_can_write_only_to_the_package_registry(self):
        self.assertIn("\npermissions: {}\n", self.WORKFLOW)
        # "id-token" changes nothing on GitHub: it lets the workflow prove who it is when it signs the pack.
        self.assertEqual(["contents: read", "packages: write", "id-token: write"],
                         re.findall(r"^      ([\w-]+: (?:read|write))\b", self.WORKFLOW, re.M))
        self.assertEqual(2, self.WORKFLOW.count(": write"))
        self.assertNotIn("write-all", self.WORKFLOW)
        self.assertNotIn("secrets.", self.WORKFLOW)

    def test_it_packs_only_after_the_image_is_kept(self):
        self.assertEqual(["image.py", "pack.py"], re.findall(r"run: python3 \.github/scripts/(\w+\.py)", self.WORKFLOW))

    def test_it_builds_main_whatever_branch_it_was_started_from(self):
        self.assertIn("    if: github.ref == 'refs/heads/main'\n", self.WORKFLOW)
        self.assertIn("          ref: main\n", self.WORKFLOW)


class ReadmeTest(unittest.TestCase):
    def test_it_says_how_to_run_the_image(self):
        section = (ROOT / "README.md").read_text().split("## Run the image\n")[1].split("\n## ")[0]
        for part in ["docker run", "ghcr.io/amritanshudwivedi/hireline-ai-native:", ":/data/uploads", "DB_URL"]:
            self.assertIn(part, section)


class ImageTest(unittest.TestCase):
    """The real image, built from a copy of the repo with made-up secrets lying around in it."""

    SECRETS = [".env", "src/main/resources/.env", "src/main/resources/.env.local", "src/main/resources/server.key",
               "src/main/resources/server.pem"]

    @classmethod
    def setUpClass(cls):
        cls.image = f"hireline-test:{uuid.uuid4().hex[:8]}"
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder)
            for name in ["Dockerfile", ".dockerignore", "pom.xml"]:
                shutil.copy(ROOT / name, copy / name)
            shutil.copytree(ROOT / "src/main", copy / "src/main")
            for name in cls.SECRETS:
                (copy / name).write_text("MADE_UP=secret\n")
            image.build(cls.image, "owner/hireline", "abc123", folder)
        cls.addClassCleanup(subprocess.run, ["docker", "rmi", "--force", cls.image], stdout=subprocess.DEVNULL)

    def in_image(self, *command):
        return image.docker("run", "--rm", "--entrypoint", command[0], self.image, *command[1:])

    def test_it_starts_with_an_empty_postgres_and_the_fake_ai(self):
        image.check(self.image)

    def test_an_image_that_does_not_start_fails_the_check(self):
        with self.assertRaisesRegex(RuntimeError, "stopped while starting"):
            image.check("postgres:16")  # stops at once: it is given no password

    def test_an_image_that_stops_before_it_is_looked_at_fails_the_check(self):
        docker = image.docker

        def slow_docker(*args):
            printed = docker(*args)
            if "--publish" in args:  # the app, not its database
                docker("wait", args[args.index("--name") + 1])
            return printed
        with mock.patch.object(image, "docker", slow_docker):
            self.test_an_image_that_does_not_start_fails_the_check()

    def test_it_has_java_21_and_a_normal_user(self):
        self.assertIn('JAVA_VERSION="21', self.in_image("sh", "-c", 'cat "$JAVA_HOME/release"'))
        self.assertEqual("10001", self.in_image("id", "-u"))

    def test_it_is_labelled_with_the_commit(self):
        labels = json.loads(image.docker("inspect", "--format", "{{json .Config.Labels}}", self.image))
        self.assertEqual("abc123", labels["org.opencontainers.image.revision"])

    def test_no_secret_goes_into_it(self):
        jar = subprocess.run(["docker", "run", "--rm", "--entrypoint", "cat", self.image, "hireline.jar"],
                             check=True, stdout=subprocess.PIPE).stdout
        names = zipfile.ZipFile(io.BytesIO(jar)).namelist()
        self.assertIn("BOOT-INF/classes/application.yml", names)
        self.assertEqual([], [n for n in names if re.search(r"(^|/)\.env|\.(key|pem)$", n)])
        self.assertEqual("hireline.jar", self.in_image("ls", "-A", "/app"))
        settings = json.loads(image.docker("inspect", "--format", "{{json .Config.Env}}", self.image))
        self.assertEqual([], [s for s in settings if re.search("password|secret|token|key", s.split("=")[0], re.I)])

    def test_an_uploaded_resume_outlives_the_container(self):
        volume = f"hireline-test-{uuid.uuid4().hex[:8]}"
        self.addCleanup(subprocess.run, ["docker", "volume", "rm", "--force", volume], stdout=subprocess.DEVNULL)
        keep_uploads = ["--volume", f"{volume}:/data/uploads"]
        with image.empty_postgres() as network:
            # The demo data has a job that takes applications, so a resume can be sent in the way a candidate does it.
            with image.app(self.image, network, [*keep_uploads, "--env", "SPRING_PROFILES_ACTIVE=demo"], ["--seed-demo"]) as (_, url):
                job = image.docker("exec", network, "psql", "--username", "hireline", "--tuples-only", "--no-align", "--command",
                                   "SELECT min(goal_id) FROM role_profile WHERE approved_at IS NOT NULL")
                subprocess.run(["curl", "--silent", "--show-error", "--fail", "--output", "/dev/null",
                                "--form", "name=Asha Verma", "--form", "email=asha.verma@example.com", "--form", "consent=true",
                                "--form", "resume=@-;filename=asha.txt", f"{url}/jobs/{job}"],
                               input=b"Asha Verma, 3 years of SaaS sales", check=True)
            with image.app(self.image, network, keep_uploads) as (name, _):
                stored = image.docker("exec", name, "sh", "-c", "cat /data/uploads/*-asha.txt")
        self.assertEqual("Asha Verma, 3 years of SaaS sales", stored)


if __name__ == "__main__":
    unittest.main()
