"""Decides whether a pull request waits for the owner. When in doubt, it does.

Runs from main. It reads the pull request's file list through GitHub's API and never runs its code.
"""
import json
import os
import re
import subprocess
import sys

# The floor for every product. A profile can add paths to it, never remove one. A file that passes it still waits unless
# the profile's short list, withoutOwner, names it.
FACTORY = re.compile(r"^(\.github/|\.claude/|\.factory/|\.mvn/|\.gitattributes$|\.mcp\.json$|mvnw|(.*/)?(CLAUDE|AGENTS)(\.local)?\.md$)")
LIBRARIES = re.compile(r"(^|/)pom\.xml$")
TESTS = re.compile(r"^src/test/")
MIGRATIONS = re.compile(r"^src/main/resources/db/migration/")
SECURITY = re.compile(r"(security|login|logout|auth|csrf|password|credential|secret)", re.I)
TEST_MARK = re.compile(r"@(Test|ParameterizedTest|RepeatedTest|TestFactory)\b")
TEST_NAME = re.compile(r"\bvoid\s+(\w+)\s*\(")
COMMENT = re.compile(r"\s*(//|/\*|\*)")
# The last part is a comment that stays open, which can hide the tests below it.
SKIP_MARK = re.compile(r"@[\w.]*(Disabled|Enabled|Ignore)|assum(e(True|False|That)|ingThat)\s*\(|^\s*/\*(?!\*|.*\*/)")
DESTRUCTIVE = re.compile(r"\b(drop|truncate|delete|update|rename|alter\s+column|do\s+\$)", re.I)


def reasons(files, profile, same_repo):
    """Why this change waits for the owner; empty when it doesn't."""
    found = []
    if not same_repo:
        found.append("it comes from another copy of the repo")
    if profile["ownerApproval"]["everyChange"]:
        found.append("the profile says every change waits, for now")
    extra = [re.compile(p) for p in profile["ownerApproval"].get("extraPaths", [])]
    safe = [re.compile(p) for p in profile["ownerApproval"].get("withoutOwner", [])]
    marks = 0
    for f in files:
        paths = [p for p in (f["filename"], f.get("previous_filename")) if p]
        patch = f.get("patch")
        added = [l[1:] for l in (patch or "").splitlines() if l.startswith("+")]
        removed = [l[1:] for l in (patch or "").splitlines() if l.startswith("-")]
        name = f["filename"]
        for path in paths:
            if FACTORY.search(path):
                found.append(f"it changes the factory's own rules: {path}")
            if LIBRARIES.search(path):
                found.append(f"it changes the libraries: {path}")
            if path.startswith("src/main/") and SECURITY.search(path):
                found.append(f"it touches login or security: {path}")
            if any(p.search(path) for p in extra):
                found.append(f"the profile lists this file: {path}")
            if not any(p.search(path) for p in safe):
                found.append(f"it is not on the short list of safe changes: {path}")
        if any(TESTS.search(p) for p in paths):
            if f["status"] == "removed":
                found.append(f"it removes a test file: {name}")
            elif f["status"] == "renamed":
                found.append(f"it moves a test file, which can stop its tests from running: {name}")
            elif patch is None and f["changes"]:
                found.append(f"the change to a test file is too big to read here: {name}")
            if any(SKIP_MARK.search(l) for l in added):
                found.append(f"it may skip a test: {name}")
            now, before = ("\n".join(l for l in lines if not COMMENT.match(l)) for lines in (added, removed))
            marks += len(TEST_MARK.findall(now)) - len(TEST_MARK.findall(before))
            for gone in sorted(set(TEST_NAME.findall(before)) - set(TEST_NAME.findall(now))):
                found.append(f"it may remove a test: {gone} in {name}")
        if any(MIGRATIONS.search(p) for p in paths):
            if f["status"] != "added":
                found.append(f"it changes a database change that already exists: {name}")
            elif patch is None or DESTRUCTIVE.search("\n".join(added)):
                found.append(f"a database change may drop or rewrite data: {name}")
    if marks < 0:
        found.append(f"it has {-marks} fewer tests than before")
    return list(dict.fromkeys(found))


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def main():
    repo, number = os.environ["GITHUB_REPOSITORY"], os.environ["PR"]
    # Without a required reviewer, GitHub would let the approval job run straight through.
    rules = api(f"repos/{repo}/environments/owner-approval")["protection_rules"]
    if not any(r["type"] == "required_reviewers" and r.get("reviewers") for r in rules):
        sys.exit("The owner-approval environment has no required reviewer, so nothing can be approved safely.")
    pull = api(f"repos/{repo}/pulls/{number}")
    files, page = [], 1
    while True:
        batch = api(f"repos/{repo}/pulls/{number}/files?per_page=100&page={page}")
        files += batch
        if len(batch) < 100:
            break
        page += 1
    if len(files) != pull["changed_files"]:
        sys.exit(f"GitHub listed {len(files)} of {pull['changed_files']} files, so this can't be judged.")
    head = pull["head"]["repo"]
    profile = json.load(open(".factory/profile.json"))
    why = reasons(files, profile, bool(head) and head["full_name"] == repo)
    text = "Waits for the owner because:\n" + "\n".join(f"- {w}" for w in why) if why else "Doesn't need the owner."
    print("\n".join(" " + line for line in text.splitlines()))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as page_file:
        page_file.write(text + "\n")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        out.write(f"needs_owner={'true' if why else 'false'}\n")


if __name__ == "__main__":
    main()
