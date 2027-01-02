"""Tests for the files in deploy/. They need Docker: a k3s server starts in a container, runs the files and is thrown
away. python3 -m unittest discover -s .github/scripts
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

import image

ROOT = Path(__file__).resolve().parents[2]
K3S = "rancher/k3s:v1.36.8-k3s1"
APP = "ghcr.io/amritanshudwivedi/hireline-ai-native"
INTERNET = ("1.1.1.1", 443)

PROXY_LABELS = {"tailscale.com/parent-resource-type": "ingress", "tailscale.com/parent-resource": "hireline",
                "tailscale.com/parent-resource-ns": "hireline"}

# Starts the app with the demo's data, which has a job that takes applications.
WITH_DEMO_DATA = """
resources: [../deploy]
patches:
  - target: {kind: Deployment, name: hireline}
    patch: |
      - {op: add, path: /spec/template/spec/containers/0/args, value: [--seed-demo]}
      - {op: add, path: /spec/template/spec/containers/0/env/-, value: {name: SPRING_PROFILES_ACTIVE, value: demo}}
"""


def pod(namespace, name, labels, containers):
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": namespace, "labels": labels},
            "spec": {"containers": containers, "terminationGracePeriodSeconds": 0}}


class Cluster:
    """A k3s server in a container that runs deploy/, for the tests to ask."""

    @classmethod
    def start_cluster(cls, *options):
        cls.cluster = f"hireline-test-{uuid.uuid4().hex[:8]}"
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "--force", "--volumes", cls.cluster], stdout=subprocess.DEVNULL)
        image.docker("run", "--detach", "--name", cls.cluster, "--privileged", "--tmpfs", "/run", "--tmpfs", "/var/run",
                     *options, K3S, "server", "--disable=traefik,metrics-server,servicelb")

    @classmethod
    def wait_for_cluster(cls):
        image.wait_until(lambda: cls.tries("kubectl", "get", "--raw", "/readyz"), "The cluster")

    @classmethod
    def prepare(cls, version):
        """As the README says: the namespace, then the owner's secret."""
        cls.copy_files(version)
        cls.kubectl("apply", "-f", "/files/deploy/namespace.yaml")
        cls.kubectl("-n", "hireline", "create", "secret", "generic", "hireline-db",
                    f"--from-literal=password={uuid.uuid4().hex}")

    @classmethod
    def show_what_went_wrong(cls):
        for command in ["get pods -A -o wide", "-n hireline describe pods", "-n hireline logs deploy/hireline --tail=60"]:
            subprocess.run(["docker", "exec", cls.cluster, "kubectl", *command.split()])

    @classmethod
    def tries(cls, *command):
        """Whether a command works in the cluster's container."""
        return subprocess.run(["docker", "exec", cls.cluster, *command], capture_output=True).returncode == 0

    @classmethod
    def kubectl(cls, *args):
        return image.docker("exec", cls.cluster, "kubectl", *args)

    @classmethod
    def get(cls, what, namespace="hireline"):
        return json.loads(cls.kubectl("-n", namespace, "get", what, "-o", "json"))

    @classmethod
    def copy_files(cls, version):
        """Puts deploy/ in the cluster's container, with the version filled in as the README says."""
        with tempfile.TemporaryDirectory() as folder:
            files = Path(folder) / "files"
            shutil.copytree(ROOT / "deploy", files / "deploy")
            settings = files / "deploy/kustomization.yaml"
            text, changed = re.subn(r"(?m)^(    newTag: ).*$", rf"\g<1>{version}", settings.read_text())
            assert changed == 1, "deploy/kustomization.yaml must name one version"
            settings.write_text(text)
            (files / "demo").mkdir()
            (files / "demo/kustomization.yaml").write_text(WITH_DEMO_DATA)
            image.docker("cp", str(files), f"{cls.cluster}:/")

    @classmethod
    def start(cls, folder):
        cls.kubectl("apply", "-k", f"/files/{folder}")
        cls.wait_until_started()

    @classmethod
    def wait_until_started(cls):
        for what in ["statefulset/postgres", "deploy/mailpit", "deploy/hireline"]:
            cls.kubectl("-n", "hireline", "rollout", "status", what, "--timeout=300s")

    @classmethod
    def in_app(cls, script):
        return cls.kubectl("-n", "hireline", "exec", "deploy/hireline", "--", "bash", "-c", script)

    @classmethod
    def sql(cls, query):
        return cls.kubectl("-n", "hireline", "exec", "statefulset/postgres", "--", "psql", "--username", "hireline",
                           "--tuples-only", "--no-align", "--command", query)


class DeployTest(Cluster, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        name = f"hireline-test-{uuid.uuid4().hex[:8]}"
        cls.versions = [f"{name}-one", f"{name}-two"]
        images = [f"{APP}:{version}" for version in cls.versions]
        cls.addClassCleanup(subprocess.run, ["docker", "rmi", "--force", *images], stdout=subprocess.DEVNULL)
        cls.start_cluster()
        image.build(images[0], "owner/hireline", "abc123", ROOT)
        image.docker("tag", *images)
        with tempfile.TemporaryDirectory() as folder:
            image.docker("save", "--output", f"{folder}/images.tar", *images)
            image.docker("cp", f"{folder}/images.tar", f"{cls.cluster}:/images.tar")
        try:
            cls.wait_for_cluster()
            image.wait_until(lambda: cls.tries("ctr", "images", "import", "/images.tar"), "The cluster's image store")
            cls.prepare(cls.versions[0])
            cls.kubectl("-n", "hireline", "create", "configmap", "hireline",
                        "--from-literal=PUBLIC_BASE_URL=https://hireline-test.example.ts.net")
            cls.start("deploy")
            cls.add_the_neighbours()
        except Exception:
            cls.show_what_went_wrong()
            raise

    @classmethod
    def add_the_neighbours(cls):
        """Another app, a pod that looks like the Tailscale proxy, and one that only lives next to the proxy."""
        shell = {"name": "shell", "image": f"{APP}:{cls.versions[0]}", "command": ["sleep", "infinity"]}
        web = {"name": "web", "image": "axllent/mailpit:v1.35.2"}
        items = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": n}} for n in ["tailscale", "other"]]
        items += [pod("other", "app", {}, [shell, web]), pod("tailscale", "proxy", PROXY_LABELS, [shell]),
                  pod("tailscale", "stranger", {}, [shell])]
        text = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
        # A new namespace refuses pods for a moment, until the cluster has made its service account.
        image.wait_until(lambda: subprocess.run(["docker", "exec", "-i", cls.cluster, "kubectl", "apply", "-f", "-"],
                                                input=text, text=True, capture_output=True).returncode == 0, "The neighbours")
        for namespace in ["tailscale", "other"]:
            cls.kubectl("-n", namespace, "wait", "--for=condition=Ready", "pod", "--all", "--timeout=120s")
        cls.other_app = (cls.get("pod/app", "other")["status"]["podIP"], 8025)

    def reaches(self, namespace, who, address):
        """Whether a pod can open a connection. Fails when the pod can't be asked, so that never looks like a "no"."""
        container = ["-c", "shell"] if namespace != "hireline" else []
        host, port = address
        answer = self.kubectl("-n", namespace, "exec", who, *container, "--", "bash", "-c",
                              f"timeout 5 bash -c '</dev/tcp/{host}/{port}' 2>/dev/null && echo yes || echo no")
        self.assertIn(answer, ["yes", "no"])
        return answer == "yes"

    def assert_blocked(self, namespace, who, address):
        # The cluster applies its rules a moment after a pod starts.
        image.wait_until(lambda: not self.reaches(namespace, who, address), f"A block between {who} and {address}")

    def test_the_health_page_answers_the_tailscale_proxy(self):
        health = self.kubectl("-n", "tailscale", "exec", "proxy", "--", "curl", "--silent", "--fail",
                              "http://hireline.hireline:8080/actuator/health")
        self.assertEqual("UP", json.loads(health)["status"])

    def test_only_the_tailscale_proxy_can_reach_the_app(self):
        app = ("hireline.hireline", 8080)
        self.assertTrue(self.reaches("tailscale", "proxy", app))
        self.assert_blocked("tailscale", "stranger", app)
        self.assert_blocked("other", "app", app)

    def test_the_app_reaches_only_its_database_mailpit_and_the_name_lookup(self):
        for address in [("postgres", 5432), ("mailpit", 1025)]:  # by name, so the lookup works too
            self.assertTrue(self.reaches("hireline", "deploy/hireline", address), address)
        for address in [INTERNET, self.other_app]:
            self.assertTrue(self.reaches("other", "app", address), f"{address} must be there to be blocked")
            self.assert_blocked("hireline", "deploy/hireline", address)
        self.assert_blocked("hireline", "deploy/hireline", ("kubernetes.default", 443))

    def test_nothing_else_reaches_the_database_or_mailpit_and_they_reach_nothing(self):
        for address in [("postgres.hireline", 5432), ("mailpit.hireline", 1025), ("mailpit.hireline", 8025)]:
            self.assert_blocked("other", "app", address)
            self.assert_blocked("tailscale", "proxy", address)
        self.assert_blocked("hireline", "statefulset/postgres", INTERNET)
        # Mailpit's image has no bash, so it is asked in another way, and so is the same image without rules.
        ask = ["--", "sh", "-c", "nc -z -w 5 1.1.1.1 443 && echo open || echo blocked"]
        self.assertEqual("open", self.kubectl("-n", "other", "exec", "app", "-c", "web", *ask))
        self.assertEqual("blocked", self.kubectl("-n", "hireline", "exec", "deploy/mailpit", *ask))

    def test_the_app_is_a_normal_user_that_cannot_become_root(self):
        self.assertEqual("10001", self.in_app("id -u"))
        status = dict(line.split(":\t", 1) for line in self.in_app("cat /proc/1/status").splitlines() if ":\t" in line)
        self.assertEqual("1", status["NoNewPrivs"])
        self.assertEqual({0}, {int(status[name], 16) for name in ["CapPrm", "CapEff", "CapBnd"]})

    def test_the_app_writes_only_to_its_uploads_and_a_temporary_folder(self):
        writable = self.in_app("for f in / /app /data /data/uploads /etc /home /tmp /var/tmp; do"
                               " touch $f/check 2>/dev/null && rm $f/check && echo $f; done; true")
        self.assertEqual(["/data/uploads", "/tmp"], writable.split())
        # Every mount that can be written to, apart from the ones the cluster adds to each pod.
        mounts = [line.split() for line in self.in_app("cat /proc/mounts").splitlines()]
        kept = {m[1] for m in mounts if "rw" in m[3].split(",") and not re.match(r"/(proc|sys|dev)(/|$)", m[1])}
        self.assertEqual({"/data/uploads", "/tmp"}, kept - {"/etc/hosts", "/etc/hostname", "/etc/resolv.conf"})

    def test_the_app_has_no_login_to_the_cluster_and_has_limits(self):
        self.assertEqual("none", self.in_app("ls /var/run/secrets/kubernetes.io 2>/dev/null || echo none"))
        containers = self.get("deploy/hireline")["spec"]["template"]["spec"]["containers"]
        self.assertEqual([{"cpu", "memory"}], [set(c["resources"]["limits"]) for c in containers])

    def test_the_password_comes_from_the_owners_secret(self):
        made = self.kubectl("kustomize", "/files/deploy")
        self.assertNotRegex(made, r"(?m)^kind: Secret")
        from_secret = {"secretKeyRef": {"name": "hireline-db", "key": "password"}}
        for what, name in [("deploy/hireline", "DB_PASSWORD"), ("statefulset/postgres", "POSTGRES_PASSWORD")]:
            env = self.get(what)["spec"]["template"]["spec"]["containers"][0]["env"]
            self.assertEqual([{"name": name, "valueFrom": from_secret}], [e for e in env if "PASSWORD" in e["name"]])

    def test_its_address_is_private_and_comes_from_tailscale(self):
        [address] = self.get("ingress")["items"]
        self.assertEqual("tailscale", address["spec"]["ingressClassName"])
        self.assertEqual("false", address["metadata"]["annotations"]["tailscale.com/funnel"])
        self.assertEqual({"ClusterIP"}, {s["spec"]["type"] for s in self.get("services")["items"]})
        for p in self.get("pods")["items"]:
            self.assertNotIn("hostNetwork", p["spec"])
            self.assertEqual([], [port for c in p["spec"]["containers"] for port in c["ports"] if "hostPort" in port])

    def test_an_application_outlives_a_restart_and_a_new_version_and_its_email_is_caught(self):
        self.start("demo")
        job = self.sql("SELECT min(goal_id) FROM role_profile WHERE approved_at IS NOT NULL")
        self.kubectl("-n", "tailscale", "exec", "proxy", "--", "bash", "-c",
                     "echo 'Asha Verma, 3 years of SaaS sales' | curl --silent --show-error --fail --output /dev/null"
                     " --form 'name=Asha Verma' --form email=asha.verma@example.com --form consent=true"
                     f" --form 'resume=@-;filename=asha.txt' http://hireline.hireline:8080/jobs/{job}")
        image.wait_until(lambda: "asha.verma@example.com" in self.kubectl(
            "-n", "hireline", "exec", "deploy/mailpit", "--", "wget", "-qO-", "http://127.0.0.1:8025/api/v1/messages"),
            "The thank-you email")

        self.copy_files(self.versions[1])
        self.start("deploy")
        self.kubectl("-n", "hireline", "rollout", "restart", "statefulset/postgres", "deploy/hireline")
        self.wait_until_started()

        running = self.get("deploy/hireline")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(f"{APP}:{self.versions[1]}", running["image"])
        self.assertNotIn("args", running)
        self.assertEqual("1", self.sql("SELECT count(*) FROM candidate WHERE email = 'asha.verma@example.com'"))
        self.assertEqual("Asha Verma, 3 years of SaaS sales", self.in_app("cat /data/uploads/*-asha.txt"))


class ReadmeTest(unittest.TestCase):
    def test_it_says_how_to_use_the_files(self):
        section = (ROOT / "README.md").read_text().split("## Run it on a k3s server\n")[1].split("\n## ")[0]
        for part in ["kubectl apply -f deploy/namespace.yaml", "create secret generic hireline-db", "--from-literal=password=",
                     "kubectl apply -k deploy", "newTag", "create configmap hireline", "PUBLIC_BASE_URL",
                     "port-forward svc/mailpit", "Funnel"]:
            self.assertIn(part, section)


if __name__ == "__main__":
    unittest.main()
