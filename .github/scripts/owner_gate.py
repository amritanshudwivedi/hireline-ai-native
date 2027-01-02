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
# Hidden files and folders hold settings for tools, such as .claude/ and .gitattributes, in any folder.
FACTORY = re.compile(r"(^|/)\.|^mvnw|(^|/)(CLAUDE|AGENTS)(\.local)?\.md$", re.I)
LIBRARIES = re.compile(r"(^|/)pom\.xml$")
TESTS = re.compile(r"^src/test/")
MIGRATIONS = re.compile(r"^src/main/resources/db/migration/")
SECURITY = re.compile(r"(security|login|logout|auth|csrf|password|credential|secret)", re.I)
TEST_MARK = re.compile(r"@(Test|ParameterizedTest|RepeatedTest|TestFactory)\b")
SKIP_MARK = re.compile(r"@[\w.]*(Disabled|Enabled|Ignore)|assum(e(True|False|That)|ingThat)\s*\(|\babort\s*\(|TestAborted"
                       r"|ExecutionCondition|InvocationInterceptor|jupiter\.api\.extension\.(?!ExtendWith\b)|junit\.platform"
                       # Another @Test than JUnit's own, or a file that puts itself in someone else's package.
                       r"|\b(class|interface|enum|record)\s+(Test|ParameterizedTest|RepeatedTest|TestFactory|ArchTest)\b"
                       r"|^\s*import\s+(?!org\.junit\.jupiter\.|com\.tngtech\.archunit\.)[\w.]*\.(Test|ParameterizedTest|RepeatedTest|TestFactory|ArchTest)\s*;"
                       r"|^\s*package\s+(?!com\.hireline\b)")
# Java's strings and comments, so the code around them can be read without them.
QUIET = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])\'|//[^\n]*|/\*[\s\S]*?\*/')
MODIFIERS = r"((?:\b(?:public|protected|private|static|abstract|final)\s+)*)"
METHOD = re.compile(MODIFIERS + r"\bvoid\s+(\w+)\s*\(")
TEST_METHOD = re.compile(TEST_MARK.pattern + r"[^;]*?" + METHOD.pattern)
TYPE = re.compile(MODIFIERS + r"\b((?:class|interface|enum|record)\s+\w+[^{;]*)")
JUNIT_IMPORT = re.compile(r"\bimport\s+(?:static\s+)?org\.junit[\w.*]*")
# The annotations and imports that can come and go in a test file without the owner. Any other one waits.
USUAL_MARKS = re.compile(r"Test|ParameterizedTest|RepeatedTest|(Value|Csv|Enum|Method|Null|Empty|NullAndEmpty)Source|Nested"
                         r"|DisplayName|BeforeEach|AfterEach|TempDir|Autowired|Override|SuppressWarnings")
USUAL_IMPORT = re.compile(r"import\s+(static\s+)?org\.junit\.jupiter\.(params\.|api\.(io\.TempDir|Assertions|Test|Nested"
                          r"|RepeatedTest|DisplayName|BeforeEach|AfterEach)\b).*")
DESTRUCTIVE = re.compile(r"\b(drop|truncate|delete|update|rename|alter\s+column|do\s+\$)", re.I)


def outline(code):
    """What decides which tests run in a piece of Java: its tests, methods and types, and how deep each one sits."""
    code = QUIET.sub(lambda m: '""' if m[0][0] in "\"'" else " ", code)
    found = set()
    for kind in (TEST_METHOD, METHOD, TYPE):
        for m in kind.finditer(code):
            modifiers, name = m.groups()[-2:]
            above = code[:m.start(m.lastindex - 1)]
            found.add((kind, above.count("{") - above.count("}"), *modifiers.split(), *name.split()))
    # An open brace, comment or string changes what the code after this piece means.
    balance = (code.count("{") - code.count("}"), code.count("/*"), code.count("*/"), code.count('"""'))
    marks = len(TEST_MARK.findall(code))
    checks = len(re.findall(r"\bassert\w*\s*\(", code))
    exits = len(re.findall(r"\breturn\s*;", code))
    unusual = sorted(m for m in re.findall(r"@\s*([\w.]+)", code) if not USUAL_MARKS.fullmatch(m))
    junit = JUNIT_IMPORT.findall(code)
    unusual += sorted(i for i in junit if not USUAL_IMPORT.fullmatch(i))
    return found | set(junit), (balance, unusual), marks, checks, exits


def may_stop_a_test(patch):
    """Compares a test file before and after, one piece of the patch at a time. A harmless edit may also answer yes."""
    checks = 0
    for hunk in re.split(r"^@@.*$", patch, flags=re.M):
        lines = [l for l in hunk.split("\n") if not l.startswith("\\")]
        before = outline("\n".join(l[1:] for l in lines if not l.startswith("+")))
        after = outline("\n".join(l[1:] for l in lines if not l.startswith("-")))
        if before[0] - after[0] or before[1] != after[1] or after[2] < before[2] or after[4] > before[4]:
            return True
        checks += after[3] - before[3]
    return checks < 0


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
            if f["status"] != "added" and may_stop_a_test(patch or ""):
                found.append(f"it may remove or switch off a test: {name}")
            marks += sum(len(TEST_MARK.findall(l)) for l in added) - sum(len(TEST_MARK.findall(l)) for l in removed)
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
