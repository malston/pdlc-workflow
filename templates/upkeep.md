Find the upkeep work most worth doing in this repo: dead code, flaky or slow tests, stale docs, outdated dependencies.

1. Find this project's profile: the folder of the file on the `pdlc: project rules from <path>` line in your context. If that line is missing, say so and stop. Follow those rules, and read `workflow.toml` beside them for `product_repo`, `state_dir` and `spec_files`.
2. Run `git fetch origin` and judge the code on `origin/main`. Leave out anything already on the task list or in an open PR. Do not propose again what an earlier `upkeep-*.md` report proposed, unless its evidence has changed; step 4 lists those.
3. Back each proposal with evidence: a file and line, a CI run, or a version number. Do not run the app or the tests, and make no paid calls.
4. Write at most five proposed tasks, most useful first, to `<product_repo>/<state_dir>/reports/upkeep-<YYYY-MM-DD>.md`. Give each one its evidence and acceptance lines. If nothing new is worth doing, say that in the report. End with "Still open": one line for each proposal in an earlier report that still holds and is not on the task list, in an open PR, or marked declined. Name the report it came from, and put security ones first.
5. Change nothing else: no code, no branches, no PRs or issues, no other sessions.
