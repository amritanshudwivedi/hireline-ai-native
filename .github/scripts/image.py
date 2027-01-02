"""Builds HireLine's image from the commit that is checked out, checks that it starts, and only then keeps it in this
repo's package registry. image.yml runs it on main. It needs Docker, and a login to ghcr.io to keep the image.
"""
import contextlib
import json
import os
import subprocess
import time
import urllib.request
import uuid

START_SECONDS = 120


def docker(*args):
    """Runs docker and returns what it printed. Stops the script when docker fails."""
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def exists(image):
    # Any failure counts as "no": the worst that follows is one more build of the same commit.
    return subprocess.run(["docker", "manifest", "inspect", image], stdout=subprocess.DEVNULL).returncode == 0


def build(image, repository, commit, folder="."):
    subprocess.run(["docker", "build", "--tag", image,
                    "--label", f"org.opencontainers.image.source=https://github.com/{repository}",
                    "--label", f"org.opencontainers.image.revision={commit}", folder], check=True)


def wait_until(ready, what):
    deadline = time.monotonic() + START_SECONDS
    while not ready():
        if time.monotonic() > deadline:
            raise RuntimeError(f"{what} did not answer within {START_SECONDS} seconds")
        time.sleep(1)


@contextlib.contextmanager
def empty_postgres():
    """A new Postgres on a network of its own. Gives the network's name; the database answers there as "db"."""
    name = f"hireline-check-{uuid.uuid4().hex[:8]}"
    docker("network", "create", name)
    try:
        # The same throwaway login the app falls back to (application.yml).
        docker("run", "--detach", "--name", name, "--network", name, "--network-alias", "db",
               "--env", "POSTGRES_DB=hireline", "--env", "POSTGRES_USER=hireline", "--env", "POSTGRES_PASSWORD=hireline",
               "postgres:16")
        # Over TCP, because the image first runs a temporary server that listens only on a local socket.
        wait_until(lambda: subprocess.run(["docker", "exec", name, "pg_isready", "--quiet", "--host", "127.0.0.1"])
                   .returncode == 0, "Postgres")
        yield name
    finally:
        subprocess.run(["docker", "rm", "--force", "--volumes", name], stdout=subprocess.DEVNULL)
        subprocess.run(["docker", "network", "rm", name], stdout=subprocess.DEVNULL)


def healthy(url):
    try:
        with urllib.request.urlopen(f"{url}/actuator/health", timeout=5) as answer:
            return json.load(answer)["status"] == "UP"
    except (OSError, ValueError, KeyError):
        return False


@contextlib.contextmanager
def app(image, network, options=(), arguments=()):
    """The image running with the fake AI. Gives the container's name and its address once its health page says UP."""
    name = f"hireline-check-app-{uuid.uuid4().hex[:8]}"
    try:
        docker("run", "--detach", "--name", name, "--network", network, "--publish", "127.0.0.1::8080",
               "--env", "DB_URL=jdbc:postgresql://db:5432/hireline", "--env", "LLM_PROVIDER=fake",
               *options, image, *arguments)

        def address():
            # Both in one look: a container that has stopped has no port to ask for.
            state = json.loads(docker("inspect", name))[0]
            if not state["State"]["Running"]:
                raise RuntimeError("HireLine stopped while starting")
            return "http://127.0.0.1:" + state["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostPort"]
        try:
            wait_until(lambda: healthy(address()), "/actuator/health")
            url = address()
        except RuntimeError:
            subprocess.run(["docker", "logs", "--tail", "100", name])
            raise
        yield name, url
    finally:
        subprocess.run(["docker", "rm", "--force", "--volumes", name], stdout=subprocess.DEVNULL)


def check(image):
    """Fails unless the image starts with an empty Postgres and the fake AI and its health page answers."""
    with empty_postgres() as network, app(image, network):
        print("The image starts and /actuator/health answers.", flush=True)


def publish(repository, commit):
    image = f"ghcr.io/{repository.lower()}:{commit}"
    if exists(image):
        print(f"Nothing to do: {image} is already there.")
        return
    build(image, repository, commit)
    check(image)
    docker("push", image)
    print(f"Kept {image}")


if __name__ == "__main__":
    publish(os.environ["GITHUB_REPOSITORY"],
            subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
