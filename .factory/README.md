# How this repo is built

1. **Ticket:** an issue with a "Done when" list. The label `build` starts it.
2. **Build:** Claude writes the tests and the change on its own branch and opens a pull request.
3. **Check:** `.github/workflows/checks.yml` runs the tests, the browser tests and the reviews listed in `profile.json`.
4. **Owner:** `.github/workflows/owner-gate.yml` holds risky changes until the owner approves.
5. **Merge:** GitHub merges once the "Factory gate" and "Owner gate" checks pass. `.github/rulesets/main.json` is a copy
   of that rule, ready to import in the repo's settings.

`ownerApproval.everyChange` in `profile.json` is `false`, so only risky changes wait for the owner: the ones listed
under "Limits" in `CLAUDE.md`. `owner_gate.py` and `ownerApproval.extraPaths` in `profile.json` find them by file path
and content. Everything in `src/main` waits except the folders `extraPaths` names as ordinary, so a new folder waits too.
Set `everyChange` to `true` to make every change wait.

## GitHub settings it depends on

These live in the repo's settings, not in its files, so a new copy of the repo needs them set up again.

- **Merge rule:** import `.github/rulesets/main.json` under Settings > Rules. To change it later, change it on GitHub
  first and then in the file, because the checks fail while the two differ.
- **Auto-merge:** tick "Allow auto-merge" under Settings > General.
- **Claude's token:** a repository secret named `CLAUDE_CODE_OAUTH_TOKEN`. The reviews fail without it.
- **Owner's approval:** an environment named `owner-approval` with the owner as its required reviewer.
- **Actions policy:** GitHub blocks `pull_request_target` on public repos. The policy `factory-gates` allows it for
  `owner-gate.yml` and `auto-merge.yml` only. Name each file, because a pattern would let other workflows use it too.
