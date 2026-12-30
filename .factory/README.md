# How this repo is built

1. **Ticket:** an issue with a "Done when" list. The label `build` starts it.
2. **Build:** Claude writes the tests and the change on its own branch and opens a pull request.
3. **Check:** `.github/workflows/checks.yml` runs the tests, the browser tests and the reviews listed in `profile.json`.
4. **Owner:** `.github/workflows/owner-gate.yml` holds risky changes until the owner approves.
5. **Merge:** GitHub merges once the "Factory gate" and "Owner gate" checks pass. `.github/rulesets/main.json` is a copy
   of that rule, ready to import in the repo's settings.

While `ownerApproval.everyChange` in `profile.json` is `true`, every change waits for the owner.
