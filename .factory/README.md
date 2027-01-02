# How this repo is built

1. **Ticket:** an issue with a "Done when" list. The label `build` starts it.
2. **Build:** Claude writes the tests and the change on its own branch and opens a pull request.
3. **Check:** `.github/workflows/checks.yml` runs the tests, the browser tests and the reviews listed in `profile.json`.
4. **Owner:** `.github/workflows/owner-gate.yml` holds every change until the owner approves, except
   the short list below.
5. **Merge:** GitHub merges once the "Factory gate" and "Owner gate" checks pass. `.github/rulesets/main.json` is a copy
   of that rule, ready to import in the repo's settings.

## What merges without the owner

`ownerApproval.everyChange` in `profile.json` is `false`, so a pull request merges without the owner when every file in
it is on this short list:

- page designs: `src/main/resources/templates/` and `src/main/resources/static/`
- documents: `docs/` and the main `README.md`
- new or changed Java tests in `src/test/`, as long as no test is removed, renamed, moved or switched off
- the forecast and scoring maths: the Java files directly in `app/pipeline/`, `core/pipeline/` and `core/scoring/`

After the tests, `tests_ran.py` compares the source with Maven's reports, and the check fails if a test did not run. So a
test that is switched off in a way the owner gate can't see still stops the merge.

One file outside the list is enough to make the whole change wait, and so is a new folder that nobody has listed. The
list is `ownerApproval.withoutOwner` in `profile.json`. `owner_gate.py` and `ownerApproval.extraPaths` still hold risky
files inside a folder on the list: `docs/CLAUDE.md`, and `static/reject-feedback.js`, which starts paid AI drafts and
fills in the text of the rejection email. Set `everyChange` to `true` to make every change wait.

## GitHub settings it depends on

These live in the repo's settings, not in its files, so a new copy of the repo needs them set up again.

- **Merge rule:** import `.github/rulesets/main.json` under Settings > Rules. To change it later, change it on GitHub
  first and then in the file, because the checks fail while the two differ.
- **Auto-merge:** tick "Allow auto-merge" under Settings > General.
- **Claude's token:** a repository secret named `CLAUDE_CODE_OAUTH_TOKEN`. The reviews fail without it.
- **Owner's approval:** an environment named `owner-approval` with the owner as its required reviewer.
- **Actions policy:** GitHub blocks `pull_request_target` on public repos. The policy `factory-gates` allows it for
  `owner-gate.yml` and `auto-merge.yml` only. Name each file, because a pattern would let other workflows use it too.
