"""Turns a reviewer's answer into a pass or a fail. An empty or broken answer fails."""
import json
import os
import sys


def verdict(raw):
    """Returns (passed, text for the log and the summary page)."""
    try:
        answer = json.loads(raw)
        findings = answer["findings"]
        lines = [str(answer["summary"]), ""]
        blocking = 0
        for f in findings:
            if not isinstance(f["blocking"], bool):
                raise ValueError("blocking is not true or false")
            blocking += f["blocking"]
            lines.append(f"- {'BLOCKING' if f['blocking'] else 'Note'}: {f['place']}: {f['problem']} "
                         f"How to see it: {f['how_to_see_it']}")
    except (ValueError, KeyError, TypeError):
        return False, "The reviewer gave no usable answer, so this check fails."
    lines += ["", f"{blocking} blocking, {len(findings) - blocking} not blocking."]
    return blocking == 0, "\n".join(lines)


if __name__ == "__main__":
    passed, text = verdict(os.environ.get("ANSWER", ""))
    # Each line starts with a space, so nothing in the answer can act as a GitHub workflow command.
    print("\n".join(" " + line for line in text.splitlines()))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as page:
            page.write(text + "\n")
    sys.exit(0 if passed else 1)
