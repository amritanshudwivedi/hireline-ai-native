"""Tests for how a server fetches new versions: the setup in deploy/flux/, its two scripts, and the signed packs. They
need Docker: a k3s server and a package registry start in containers. The packs are signed with a key made for the test,
in place of GitHub's identity. python3 -m unittest discover -s .github/scripts
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

import image
import pack
import test_deploy

ROOT = test_deploy.ROOT
REPOSITORY = "amritanshudwivedi/hireline-ai-native"
ADDRESS = "https://hireline-test.example.ts.net"

# How a server ran deploy/ before it kept its own address: the address was part of the files.
EARLIER = f"""
resources: [../demo]
namespace: hireline
configMapGenerator:
  - {{name: hireline, literals: ["PUBLIC_BASE_URL={ADDRESS}"]}}
"""

# A pack with one more thing in it, for a namespace that isn't HireLine's.
STRAY = """
apiVersion: v1
kind: Service
metadata: {name: stray, namespace: %s}
spec: {ports: [{port: 80}]}
"""


def new_commit():
    return (uuid.uuid4().hex * 2)[:40]


class FluxTest(test_deploy.Cluster, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.tools = cls.enterClassContext(pack.tools())
        registry = f"hireline-test-registry-{uuid.uuid4().hex[:8]}"
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "--force", "--volumes", registry], stdout=subprocess.DEVNULL)
        image.docker("run", "--detach", "--name", registry, "--publish", "127.0.0.1::5000", "registry:3")
        network = json.loads(image.docker("inspect", registry))[0]["NetworkSettings"]
        cls.registry = f"{network['Networks']['bridge']['IPAddress']}:5000"  # as the cluster sees it
        cls.app = f"localhost:{network['Ports']['5000/tcp'][0]['HostPort']}/{REPOSITORY}"  # as this machine sees it

        # The cluster looks for ghcr.io's images in the test's registry first.
        mirror = cls.folder / "registries.yaml"
        mirror.write_text(f'mirrors: {{ghcr.io: {{endpoint: ["http://{cls.registry}"]}}}}\n')
        cls.start_cluster("--volume", f"{mirror}:/etc/rancher/k3s/registries.yaml:ro")

        versions = [new_commit(), new_commit()]
        images = [f"{cls.app}:{version}" for version in versions]
        cls.addClassCleanup(subprocess.run, ["docker", "rmi", "--force", *images], stdout=subprocess.DEVNULL)
        for name, version in zip(images, versions):
            image.build(name, "owner/hireline", version, ROOT)  # the label makes each a different image
            image.docker("push", name)
        cls.digests = [pack.digest(name) for name in images]
        assert len(set(cls.digests)) == 2

        for name in ["right", "wrong"]:
            subprocess.run([cls.tools / "cosign", "generate-key-pair", f"--output-key-prefix={cls.folder / name}"],
                           env={**os.environ, "COSIGN_PASSWORD": ""}, check=True)
        # Nothing made here goes into the public record of signatures.
        offline = subprocess.run([cls.tools / "cosign", "signing-config", "create"], check=True, stdout=subprocess.PIPE)
        (cls.folder / "offline.json").write_bytes(offline.stdout)
        try:
            cls.wait_for_cluster()
            cls.prepare(versions[0])
            cls.start("earlier")
            cls.add_a_candidate()
            cls.password = cls.get("secret/hireline-db")["data"]
            for namespace in ["other", "flux-system"]:
                cls.kubectl("create", "namespace", namespace)
            image.docker("cp", str(cls.folder / "right.pub"), f"{cls.cluster}:/right.pub")
            cls.kubectl("-n", "flux-system", "create", "secret", "generic", "test-key", "--from-file=cosign.pub=/right.pub")
            cls.keep(0)
            cls.script("setup.sh")
        except Exception:
            cls.show_what_went_wrong()
            for command in ["get ocirepository,kustomization", "logs deploy/source-controller --tail=40",
                            "logs deploy/kustomize-controller --tail=40"]:
                subprocess.run(["docker", "exec", cls.cluster, "kubectl", "-n", "flux-system", *command.split()])
            raise

    @classmethod
    def copy_files(cls, version):
        super().copy_files(version)
        with tempfile.TemporaryDirectory() as folder:
            earlier = Path(folder) / "earlier"
            earlier.mkdir()
            (earlier / "kustomization.yaml").write_text(EARLIER)
            image.docker("cp", str(earlier), f"{cls.cluster}:/files/")
            # Only where the packs are and who signs them differ from the real file.
            text = (ROOT / "deploy/flux/follow.yaml").read_text()
            text, urls = re.subn("oci://ghcr.io/", f"oci://{cls.registry}/", text)
            text, signers = re.subn(r"    matchOIDCIdentity:\n(      .*\n)+",
                                    "    secretRef: {name: test-key}\n  insecure: true\n", text)
            assert (urls, signers) == (1, 1)
            follow = Path(folder) / "follow.yaml"
            follow.write_text(text)
            image.docker("cp", str(follow), f"{cls.cluster}:/files/deploy/flux/follow.yaml")

    @classmethod
    def add_a_candidate(cls):
        job = cls.sql("SELECT min(goal_id) FROM role_profile WHERE approved_at IS NOT NULL")
        cls.kubectl("-n", "hireline", "exec", "deploy/hireline", "--", "bash", "-c",
                    "echo 'Asha Verma, 3 years of SaaS sales' | curl --silent --show-error --fail --output /dev/null"
                    " --form 'name=Asha Verma' --form email=asha.verma@example.com --form consent=true"
                    f" --form 'resume=@-;filename=asha.txt' http://localhost:8080/jobs/{job}")

    @classmethod
    def script(cls, name, *args):
        return image.docker("exec", cls.cluster, "sh", f"/files/deploy/{name}", *args)

    @classmethod
    def keep(cls, version, key="right", stray=None):
        """Makes a pack the way pack.py does and calls it "latest". Gives its commit."""
        commit, packs = new_commit(), f"{cls.app}/deploy"
        with tempfile.TemporaryDirectory() as folder:
            files = Path(folder) / "deploy"
            shutil.copytree(ROOT / "deploy", files)
            pack.fill_in(files, cls.digests[version])
            if stray:
                # Next to deploy/, because deploy/ puts everything it lists in HireLine's own namespace.
                files = Path(folder)
                (files / "stray.yaml").write_text(STRAY % stray)
                (files / "kustomization.yaml").write_text("resources: [deploy, stray.yaml]\n")
            pack.push(cls.tools / "flux", packs, commit, files, f"https://github.com/{REPOSITORY}")
        if key:
            os.environ["COSIGN_PASSWORD"] = ""
            pack.sign(cls.tools / "cosign", packs, commit, f"--key={cls.folder / key}.key",
                      f"--signing-config={cls.folder / 'offline.json'}")
        pack.make_latest(cls.tools / "flux", packs, commit)
        return commit

    def setUp(self):
        """Each test starts with the first version running and nothing held."""
        self.kubectl("-n", "flux-system", "patch", "ocirepository", "hireline", "--type=merge", "--patch",
                     '{"spec":{"ref":null}}')
        self.keep(0)
        self.assertEqual("True", self.look()["status"])
        self.wait_until_runs(0)

    def look(self):
        """Makes Flux look for a pack now, not within 5 minutes. Gives what it says about the pack it found."""
        asked = uuid.uuid4().hex
        self.kubectl("-n", "flux-system", "annotate", "--overwrite", "ocirepository/hireline",
                     f"reconcile.fluxcd.io/requestedAt={asked}")
        image.wait_until(lambda: self.get("ocirepository/hireline", "flux-system")["status"]
                         .get("lastHandledReconcileAt") == asked, "Flux")
        return self.ready("ocirepository/hireline")

    def ready(self, what):
        return next(c for c in self.get(what, "flux-system")["status"]["conditions"] if c["type"] == "Ready")

    def wait_until_runs(self, version):
        wanted = f"{test_deploy.APP}@{self.digests[version]}"
        image.wait_until(lambda: self.running()[1] == wanted, f"Version {version}")
        self.wait_until_started()

    def running(self):
        """The image the app should run now, and a number that goes up with every change to the app's settings."""
        app = self.get("deploy/hireline")
        return app["metadata"]["generation"], app["spec"]["template"]["spec"]["containers"][0]["image"]

    def assert_the_data_stayed(self):
        self.assertEqual("1", self.sql("SELECT count(*) FROM candidate WHERE email = 'asha.verma@example.com'"))
        self.assertEqual("Asha Verma, 3 years of SaaS sales", self.in_app("cat /data/uploads/*-asha.txt"))
        self.assertEqual(self.password, self.get("secret/hireline-db")["data"])

    def test_a_newer_signed_pack_is_picked_up_and_the_candidates_stay(self):
        self.keep(1)
        self.assertEqual("True", self.look()["status"])
        self.wait_until_runs(1)
        self.assert_the_data_stayed()
        # The server's own address, and nothing of how it was started by hand.
        self.assertEqual(ADDRESS, self.in_app("echo $PUBLIC_BASE_URL"))
        self.assertNotIn("args", self.get("deploy/hireline")["spec"]["template"]["spec"]["containers"][0])

    def test_an_unsigned_or_wrongly_signed_pack_is_refused_while_the_old_version_keeps_running(self):
        before = self.running()
        for key in [None, "wrong"]:
            with self.subTest(key=key):
                self.keep(1, key=key)
                answer = self.look()
                self.assertEqual(("False", "VerificationError"), (answer["status"], answer["reason"]), answer)
                self.assertEqual(before, self.running())
                self.assertIn('"status":"UP"', self.in_app("curl --silent --fail http://localhost:8080/actuator/health"))

    def test_flux_cannot_change_another_namespace(self):
        before = self.running()
        for namespace in ["other", "flux-system"]:
            with self.subTest(namespace=namespace):
                commit = self.keep(1, stray=namespace)
                self.assertEqual("True", self.look()["status"])
                image.wait_until(lambda: commit in json.dumps(self.get("kustomization/hireline", "flux-system")["status"])
                                 and self.ready("kustomization/hireline")["status"] == "False", "The refusal")
                self.assertRegex(self.ready("kustomization/hireline")["message"], f"(?s)stray.*forbidden.*\"{namespace}\"")
                self.assertNotIn("stray", self.kubectl("-n", namespace, "get", "services", "-o", "name"))
                self.assertEqual(before, self.running())

    def test_flux_has_no_rights_it_does_not_need(self):
        def can(who, verb, what, namespace):
            # It answers "no" with an error code, so the code is not looked at.
            return subprocess.run(["docker", "exec", self.cluster, "kubectl", "auth", "can-i", verb, what, "-n", namespace,
                                   f"--as=system:serviceaccount:flux-system:{who}"], stdout=subprocess.PIPE, text=True).stdout.strip()
        self.assertEqual("yes", can("hireline", "patch", "deployments", "hireline"))
        for what in [("get", "secrets"), ("delete", "persistentvolumeclaims"), ("delete", "statefulsets"), ("patch", "roles")]:
            self.assertEqual("no", can("hireline", *what, "hireline"), what)
        for who in ["hireline", "kustomize-controller", "source-controller"]:
            for namespace in ["other", "kube-system", "default"]:
                for what in [("create", "deployments"), ("patch", "services"), ("create", "configmaps"), ("get", "secrets")]:
                    self.assertEqual("no", can(who, *what, namespace), (who, what, namespace))
            self.assertEqual("no", can(who, "patch", "namespaces", "hireline"), who)
            self.assertEqual("no", can(who, "create", "clusterrolebindings", "default"), who)

    def test_an_earlier_version_is_held_until_told_to_follow_main_and_setup_runs_again_safely(self):
        earlier = self.keep(0)
        self.keep(1)
        self.look()
        self.wait_until_runs(1)
        volumes = [v["metadata"]["uid"] for v in self.get("pvc")["items"]]

        self.script("go-back.sh", earlier)
        self.assertIn(self.digests[0], self.running()[1])  # the script returns once the version is in place
        self.wait_until_runs(0)

        self.keep(1)
        self.script("setup.sh")
        self.assertEqual("True", self.look()["status"])
        self.assertIn(earlier, self.get("kustomization/hireline", "flux-system")["status"]["lastAppliedRevision"])
        self.wait_until_runs(0)

        # A commit without a pack changes nothing, and the hold stays.
        with self.assertRaises(subprocess.CalledProcessError):
            self.script("go-back.sh", new_commit())
        self.assertEqual({"tag": earlier}, self.get("ocirepository/hireline", "flux-system")["spec"]["ref"])
        self.wait_until_runs(0)

        self.script("go-back.sh", "main")
        self.assertIn(self.digests[1], self.running()[1])
        self.wait_until_runs(1)
        self.assertEqual(volumes, [v["metadata"]["uid"] for v in self.get("pvc")["items"]])
        self.assert_the_data_stayed()


class FilesTest(unittest.TestCase):
    """What can be checked without a cluster."""

    FOLLOW = (ROOT / "deploy/flux/follow.yaml").read_text()

    def test_only_the_image_workflow_on_main_can_sign(self):
        [issuer] = re.findall(r"issuer: (.*)", self.FOLLOW)
        [subject] = re.findall(r"subject: (.*)", self.FOLLOW)
        self.assertRegex("https://token.actions.githubusercontent.com", issuer)
        workflow = f"https://github.com/{REPOSITORY}/.github/workflows/"
        self.assertTrue((ROOT / ".github/workflows/image.yml").exists())
        self.assertRegex(f"{workflow}image.yml@refs/heads/main", subject)
        for other in [f"{workflow}checks.yml@refs/heads/main", f"{workflow}image.yml@refs/heads/main2",
                      f"{workflow}image.yml@refs/pull/1/merge", f"x{workflow}image.yml@refs/heads/main",
                      "https://github.com/someone/hireline-ai-native/.github/workflows/image.yml@refs/heads/main"]:
            self.assertNotRegex(other, subject)

    def test_flux_looks_every_5_minutes_where_the_packs_are(self):
        self.assertEqual(["5m", "5m"], re.findall(r"^  interval: (.*)", self.FOLLOW, re.M))
        self.assertIn(f"  url: oci://ghcr.io/{REPOSITORY}/deploy\n", self.FOLLOW)
        self.assertNotRegex(self.FOLLOW, r"(?m)^  ref:")

    def test_install_yaml_is_what_flux_makes(self):
        with pack.tools() as tools:
            made = subprocess.run([tools / "flux", "install", "--components=source-controller,kustomize-controller",
                                   "--watch-all-namespaces=false", "--export"], check=True, stdout=subprocess.PIPE, text=True)
        self.assertEqual(made.stdout, (ROOT / "deploy/flux/install.yaml").read_text())

    def test_no_file_names_a_real_server(self):
        for file in [ROOT / "README.md", *(f for f in (ROOT / "deploy").rglob("*") if f.is_file())]:
            self.assertEqual([], re.findall(r"[\w-]+\.ts\.net", file.read_text()), file)

    def test_go_back_wants_a_full_commit_id_or_main(self):
        for args in [[], [""], ["d44347c"], ["latest"], ["D" * 40], ['a","semver":"*' + "0" * 30]]:
            answer = subprocess.run(["sh", ROOT / "deploy/go-back.sh", *args], capture_output=True, text=True)
            self.assertEqual((1, "Usage"), (answer.returncode, answer.stderr[:5]), args)


class ReadmeTest(unittest.TestCase):
    README = (ROOT / "README.md").read_text()

    def test_it_says_how_to_use_both_scripts(self):
        section = self.README.split("## Let the server fetch new versions\n")[1].split("\n## ")[0]
        for part in ["sh deploy/setup.sh", "sh deploy/go-back.sh <commit>", "sh deploy/go-back.sh main", "5 minutes"]:
            self.assertIn(part, section)

    def test_it_no_longer_says_the_package_is_private(self):
        self.assertNotRegex(self.README, "(?i)package (is )?private|docker login")


if __name__ == "__main__":
    unittest.main()
