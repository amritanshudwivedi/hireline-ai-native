"""Fails when the merge rule on GitHub and its copy in .github/rulesets/main.json say different things.

To change the rule, change it on GitHub first, then this copy.
"""
import json
import os
import subprocess
import sys


def differences(copy, live):
    """What differs between the copied rules and the live ones; empty when nothing does."""
    wanted = {r["type"]: r.get("parameters", {}) for r in copy}
    actual = {r["type"]: r.get("parameters", {}) for r in live}
    found = []
    for kind in sorted(wanted.keys() | actual.keys()):
        if kind not in actual:
            found.append(f"{kind}: in the copy, but not on GitHub")
        elif kind not in wanted:
            found.append(f"{kind}: on GitHub, but not in the copy")
        else:
            for key in sorted(wanted[kind].keys() | actual[kind].keys()):
                a, b = wanted[kind].get(key, "missing"), actual[kind].get(key, "missing")
                if a != b:
                    found.append(f"{kind}, {key}: the copy says {json.dumps(a)}, GitHub says {json.dumps(b)}")
    return found


def main():
    with open(".github/rulesets/main.json") as f:
        copy = json.load(f)["rules"]
    live = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/rules/branches/main"]))
    found = differences(copy, live)
    if found:
        sys.exit("The merge rule and its copy differ:\n" + "\n".join(f"- {line}" for line in found))
    print("The merge rule on GitHub matches its copy.")


if __name__ == "__main__":
    main()
