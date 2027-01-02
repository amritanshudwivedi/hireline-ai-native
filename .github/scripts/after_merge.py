"""Waits until a pull request is merged, then starts the Image workflow and closes the ticket. owner-gate.yml runs it from
main once the Owner gate passes. GitHub does neither by itself for a merge made by the auto-merge job.
"""
import json
import os
import subprocess
import time

WAIT_SECONDS = 2 * 60 * 60  # the checks take up to 50 minutes, and may be run again
TICKETS = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: 20) { nodes { number state repository { nameWithOwner } } }
    }
  }
}"""


def api(*args):
    answer = subprocess.run(["gh", "api", *args], check=True, stdout=subprocess.PIPE, text=True).stdout
    return json.loads(answer) if answer.strip() else None


def wait_for_merge(repository, number):
    """True once it is merged, False when it is closed without a merge."""
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            pull = api(f"repos/{repository}/pulls/{number}")
        except subprocess.CalledProcessError:
            pull = {"state": "unknown"}  # GitHub didn't answer this time
        if pull["state"] == "closed":
            return pull["merged"]
        time.sleep(20)
    raise TimeoutError("Not merged in time. The Image workflow's schedule picks it up; close the ticket by hand.")


def start_image(repository):
    api("--method", "POST", f"repos/{repository}/actions/workflows/image.yml/dispatches", "-f", "ref=main")


def close_tickets(repository, number):
    """Closes what GitHub itself lists as closed by this pull request, such as from "Closes #12"."""
    owner, name = repository.split("/")
    answer = api("graphql", "-f", f"query={TICKETS}", "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}")
    for ticket in answer["data"]["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]:
        if ticket["state"] == "OPEN" and ticket["repository"]["nameWithOwner"] == repository:
            api("--method", "PATCH", f"repos/{repository}/issues/{ticket['number']}",
                "-f", "state=closed", "-f", "state_reason=completed")
            print(f"Closed #{ticket['number']}")


def main():
    repository, number = os.environ["GITHUB_REPOSITORY"], int(os.environ["PR"])
    if not wait_for_merge(repository, number):
        print("Closed without a merge, so there is nothing to do.")
        return
    start_image(repository)
    print("Started the Image workflow.")
    close_tickets(repository, number)


if __name__ == "__main__":
    main()
