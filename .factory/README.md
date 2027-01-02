# How this repo is built

1. **Ticket:** an issue with a "Done when" list. The label `build` starts it.
2. **Build:** Claude writes the tests and the change on its own branch and opens a pull request.
3. **Check:** `.github/workflows/checks.yml` runs the tests, the browser tests and the reviews listed in `profile.json`.
4. **Owner:** `.github/workflows/owner-gate.yml` holds every change until the owner approves, except the
   short list below.
5. **Merge:** GitHub merges once the "Factory gate" and "Owner gate" checks pass. `.github/rulesets/main.json` is a copy
   of that rule, ready to import in the repo's settings.
6. **After the merge:** the last job in `owner-gate.yml` starts the Image workflow and closes the ticket, which GitHub
   doesn't do by itself after such a merge.

## What merges without the owner

`ownerApproval.everyChange` in `profile.json` is `false`, so a pull request merges without the owner when every file in
it is on this short list:

- page designs: HTML files in `src/main/resources/templates/`, and CSS files and images in
  `src/main/resources/static/`. Scripts (`.js`) wait, and so do SVG files, because they can hold scripts.
- documents: Markdown files and images in `docs/`, and the main `README.md`
- new Java test files in `src/test/`, named `...Test.java`. A change to a test file that already exists waits.
- the forecast and scoring maths: the Java files directly in `app/pipeline/`, `core/pipeline/` and `core/scoring/`

One file outside the list makes the whole change wait, and so does a new folder that nobody has listed. The list is
`withoutOwner` and `withoutOwnerWhenNew` in `profile.json`. It goes by file path and by whether the file is new; the
code review is the check for what the code does. The risky paths in `owner_gate.py` and in `extraPaths` wait even inside
a listed folder, such as `docs/CLAUDE.md` or a `.claude/` folder anywhere.

To make every change wait again, set `everyChange` to `true` and update this section and `RealProfileTest` in
`.github/scripts/test_gates.py`.

## GitHub settings it depends on

These live in the repo's settings, not in its files, so a new copy of the repo needs them set up again.

- **Merge rule:** import `.github/rulesets/main.json` under Settings > Rules. To change it later, change it on GitHub
  first and then in the file, because the checks fail while the two differ.
- **Auto-merge:** tick "Allow auto-merge" under Settings > General.
- **Claude's token:** a repository secret named `CLAUDE_CODE_OAUTH_TOKEN`. The reviews fail without it.
- **Owner's approval:** an environment named `owner-approval` with the owner as its required reviewer.
- **Actions policy:** GitHub blocks `pull_request_target` on public repos. The policy `factory-gates` allows it for
  `owner-gate.yml` and `auto-merge.yml` only. Name each file, because a pattern would let other workflows use it too.
