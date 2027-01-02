"""Packs deploy/ with the exact image of the commit that is checked out, signs the pack, and keeps it in this repo's
package registry, where servers look for it. image.yml runs it on main, after image.py. It needs Docker and a login to
ghcr.io, and GitHub's identity for the signature.
"""
import contextlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from image import docker

# Each tool's image, and where the tool is in it. The same Flux version as deploy/flux/install.yaml.
TOOLS = {"fluxcd/flux-cli:v2.10.2@sha256:93ea80c999baa0638323fda24a74780ec74ae28c2866f8a1c8dfb39d0466122f": "/usr/local/bin/flux",
         "gcr.io/projectsigstore/cosign:v3.1.7@sha256:14c59b6bf8c81a92558aef3628978860e0ca4997797cff8d1bb363d61266134d": "/ko-app/cosign"}


@contextlib.contextmanager
def tools():
    """A folder with flux and cosign in it, which run outside Docker so that they can use its login."""
    with tempfile.TemporaryDirectory() as folder:
        for image, path in TOOLS.items():
            container = docker("create", image)
            try:
                docker("cp", f"{container}:{path}", folder)
            finally:
                docker("rm", container)
        yield Path(folder)


def digest(image):
    """The exact id of what a name in the registry stands for, or nothing when it isn't there."""
    answer = subprocess.run(["docker", "buildx", "imagetools", "inspect", image, "--format", "{{.Manifest.Digest}}"],
                            stdout=subprocess.PIPE, text=True)
    return answer.stdout.strip() if answer.returncode == 0 else None


def fill_in(folder, image_digest):
    """Names the exact image in a copy of deploy/, in place of the commit."""
    settings = Path(folder) / "kustomization.yaml"
    text, changed = re.subn(r"(?m)^(    )newTag: .*$", rf"\g<1>digest: {image_digest}", settings.read_text())
    if changed != 1:
        raise RuntimeError("deploy/kustomization.yaml must name one version")
    settings.write_text(text)


def push(flux, pack, commit, files, source):
    subprocess.run([flux, "push", "artifact", f"oci://{pack}:{commit}", f"--path={files}", f"--source={source}",
                    f"--revision=main@sha1:{commit}"], check=True)


def sign(cosign, pack, commit, *options):
    """Signs exactly what was pushed. Without a key, GitHub vouches that this workflow did it."""
    subprocess.run([cosign, "sign", "--yes", *options, f"{pack}@{digest(f'{pack}:{commit}')}"], check=True)


def make_latest(flux, pack, commit):
    """Servers follow "latest"."""
    subprocess.run([flux, "tag", "artifact", f"oci://{pack}:{commit}", "--tag=latest"], check=True)


def publish(repository, commit):
    image = f"ghcr.io/{repository.lower()}"
    pack = f"{image}/deploy"
    kept = digest(f"{pack}:{commit}")
    # "latest" moves last, so a run that stopped halfway is done again.
    if kept and kept == digest(f"{pack}:latest"):
        print(f"Nothing to do: {pack}:{commit} is already there.")
        return
    image_digest = digest(f"{image}:{commit}")
    if not image_digest:
        raise RuntimeError(f"{image}:{commit} is not in the registry")
    with tools() as bin, tempfile.TemporaryDirectory() as folder:
        files = shutil.copytree("deploy", f"{folder}/deploy")
        fill_in(files, image_digest)
        push(bin / "flux", pack, commit, files, f"https://github.com/{repository}")
        sign(bin / "cosign", pack, commit)
        make_latest(bin / "flux", pack, commit)
    print(f"Kept {pack}:{commit}")


if __name__ == "__main__":
    publish(os.environ["GITHUB_REPOSITORY"],
            subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
