# portlight: how it works

Mapped at 2027-01-02 from commit 35eebc8 by Atlas 1.28.0.

## What this is

13 parts, mostly Python (190 files), JavaScript (3), CSS (2), TypeScript (2), Astro (1) and shell (1). Work enters through 7 doors; the busiest is CI, which reaches 5 parts. It publishes to npm and PyPI. It deploys a site to GitHub Pages. People run portlight.

## What changed since 2027-01-02 (1569cf1)

- CI now also runs site/astro.config.mjs and site/src/.
- 1 file added and 4 changed content, across 4 parts.

## What comes in

1. **CI.** On a pull request to main; on a push to main touching 11 paths; or by hand. Runs tests/, site/astro.config.mjs and site/src/; checks fuzz/ and src/.
2. **Release.** When a tag matching `v*` is pushed; or by hand. Runs src/portlight/app/cli.py, src/portlight/balance/runner.py, src/portlight/stress/invariants.py and 81 more; checks fuzz/ and src/.
3. **Release Binaries.** By hand. Runs src/portlight/app/cli.py, src/portlight/balance/runner.py, src/portlight/stress/invariants.py and 81 more; checks fuzz/ and src/.
4. **Deploy Pages.** On a push to main touching 2 paths; or by hand. Runs site/astro.config.mjs and site/src/.
5. **OpenSSF Scorecard.** On a `branch_protection_rule` event; on a schedule (`29 18 * * 1`), Monday at 18:29 UTC; or by hand. Runs no file this map can see.
6. **portlight** (a command people run, from package.json). Runs bin/portlight.js.
7. **portlight** (a command people run, from pyproject.toml). Runs src/portlight/app/cli.py.

## What happens through CI

1. The workflow runs site/astro.config.mjs and site/src/ in the site and tests/ in tests; it checks fuzz/ in fuzz and src/ in src.
2. That reaches tools (1 file).
3. It writes to artifacts/balance/balance-report.json and artifacts/balance/balance-report.md.
4. It uploads coverage to Codecov.

## Who reads the results

- **artifacts/balance/** is read by tools/run_balance.py.

## The other doors

**Release** runs src/portlight/app/cli.py, src/portlight/balance/runner.py, src/portlight/stress/invariants.py and 81 more, checks fuzz/ and src/, reaches tools, writes to artifacts/balance/balance-report.json and artifacts/balance/balance-report.md, publishes to npm and PyPI, creates a GitHub release, and uploads release-assets/* and files named at run time to the release.

**Release Binaries** runs src/portlight/app/cli.py, src/portlight/balance/runner.py, src/portlight/stress/invariants.py and 81 more, checks fuzz/ and src/, reaches tools, writes to artifacts/balance/balance-report.json and artifacts/balance/balance-report.md, creates a GitHub release, and uploads release-assets/* and files named at run time to the release.

**Deploy Pages** runs site/astro.config.mjs and site/src/, and deploys the site.

**OpenSSF Scorecard** runs no file this map can see and uploads a SARIF report to code scanning.

**portlight** (a command people run, from package.json) runs bin/portlight.js.

**portlight** (a command people run, from pyproject.toml) runs src/portlight/app/cli.py.

## What breaks what

- **src** is imported by 2 parts (fuzz, tools), and by 1 more only from tests; it sits on the path of 4 doors.
- **fuzz** is imported only from tests, by 1 part (tests), and sits on the path of 3 doors.
- **tools** is imported only from tests, by 1 part (tests), and sits on the path of 3 doors.
- **tests** is imported by no other part and sits on the path of 3 doors.
- **the site** is imported by no other part and sits on the path of 2 doors.

## What tends to change together

- **src/portlight/app/tui/app.py** and **src/portlight/app/tui/screens/dashboard.py** changed together in 5 of 8 commits, inside the src part.
- **src/portlight/app/cli.py** and **src/portlight/app/tui/screens/encounter.py** changed together in 6 of 10 commits, inside the src part.
- **src/portlight/app/cli.py** and **src/portlight/app/session.py** changed together in 7 of 12 commits, inside the src part.
- **src/portlight/app/tui/app.py** and **src/portlight/app/tui/screens/dock.py** changed together in 4 of 7 commits, inside the src part.
- **src/portlight/app/tui/screens/dashboard.py** and **src/portlight/app/tui/screens/dock.py** changed together in 4 of 8 commits, inside the src part.

Confidence is low: fewer than 25 source files reach 10 revisions in the window.

Window: 180 days; a pair counts from 3 shared commits, since 1 source file reaches 10 revisions; the floor rises to 10 when 25 do.

## What no test touches

- **bin** is imported by no test.

test/version.test.js runs in no workflow.

verify.sh runs in no workflow.

## Written but never read

- **artifacts/balance/balance-report.json** is written by src/portlight/balance/reporting.py and read by nothing else in this repository.
- **artifacts/balance/balance-report.md** is written by src/portlight/balance/reporting.py and read by nothing else in this repository.
- **artifacts/stress/stress-report.json** is written by src/portlight/stress/reporting.py and read by nothing else in this repository.
- **artifacts/stress/stress-report.md** is written by src/portlight/stress/reporting.py and read by nothing else in this repository.

## Helpers that look duplicated

No two parts export a helper that looks alike.

## Generated, never hand-edited

- **artifacts/** is written by src/portlight/balance/reporting.py and src/portlight/stress/reporting.py when run from the repository root, and committed.

## Hand-authored

People write .github/, docs/, the repository root and site/. The data in world-map/ and world/ is written by no code this map names; 1 write with a path built at run time may land here.

## Where to start

src/portlight/app/cli.py → src/portlight/app/session.py → src/portlight/engine/encounter.py → src/portlight/content/factions.py → src/portlight/engine/models.py

Read those in order to follow one run of portlight end to end. This path follows portlight (a command people run, from pyproject.toml) from its entry, since CI runs only tests, scripts that import no code here and checks.

Beside the path, src/portlight/app/cli.py also calls src/portlight/engine/ship_stats.py and src/portlight/engine/naval.py. Beside the path, src/portlight/app/session.py also calls src/portlight/content/armor.py, src/portlight/content/melee_weapons.py, src/portlight/content/ranged_weapons.py, src/portlight/content/fighting_styles.py and 2 more files. Beside the path, src/portlight/engine/encounter.py also calls src/portlight/engine/naval.py.

## What this map cannot see

- 2 imports could not be resolved: `src/portlight/app/tui/screens/encounter.py` imports `portlight.content.weapons`, which is no module on its import path and no declared dependency, twice.
- 1 write uses a path built at run time and is not named here.
- 2 writes and 135 reads go to a path their caller passes, not to this repository.
- 4 writes go to the directory the command is run in (artifacts/) or a path their caller passes, not to this repository.
- 2 reads go to the directory the command is run in, not to this repository.
- Statistics confidence is low: fewer than 25 source files reach 10 revisions in the window.

Regenerate with `npx --yes @dogfood-lab/atlas map`.
