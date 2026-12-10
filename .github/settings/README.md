# Repository settings as files

What a repository administrator has to set, written down so it can be reviewed and applied the
same way twice. **Nothing here has been applied**, and none of it was tested against the live
API (the environment this was built in could not write repository settings).

```bash
python tools/github/apply_settings.py --repo project-david-ai/projectdavid-monorepo            # dry run: prints every call
python tools/github/apply_settings.py --repo project-david-ai/projectdavid-monorepo --apply \
    --release-app-id <id of the release App> --reviewer <login> --reviewer <login>
```

It needs the GitHub CLI signed in as a repository administrator. It is idempotent: rulesets are
matched by name and updated, the repository settings are sent again, environments are created or
updated.

| File | Sets |
|---|---|
| `rulesets/main.json` | `main`: pull request with one approval, stale approvals dismissed, conversations resolved, merge commits only, `ci-gate` required, no force push, no deletion |
| `rulesets/dev.json` | `dev`: no force push, no deletion, and nothing else. Direct pushes stay possible because day-to-day work happens there (a required pull request or status check would refuse them). The release App is still added as a bypass actor |
| `rulesets/release-tags.json` | tags `*-v<digit>*` cannot be created, moved or deleted except by the release App and repository admins |
| `repository.json` | `main` as the default branch, merge commits as the only merge method, branches of merged pull requests deleted |
| `environments.json` | the deployment environments the workflows name, limited to `main`, with reviewers on the ones that publish |

## Only `main` and `dev`

`repository.json` is what keeps the branch list to two entries: the default branch is `main`, and
"Automatically delete head branches" removes the short-lived branches of merged pull requests
(release pull requests, the platform pin, your own). "Promote dev to main" has `dev` as its head
branch, so the script applies the rulesets first: the `Dev` and `Main` rulesets forbid deleting those
branches and name no administrator as a bypass actor, and GitHub documents that such rules can prevent
automatic deletion. After the first promotion check that `dev` is still there; if GitHub removed it, use
"Restore branch" on the merged pull request and turn the setting off.

## What it deliberately does not do

- It does not set `RELEASES_ENABLED` or `PUBLISH_ENABLED`. Those stay unset until you decide
  (see RELEASING.md).
- It does not create Apps, variables or secrets, and it does not set up PyPI trusted publishers.
- It does not delete branches. A repository that started with other branches has to have them
  removed by hand (nothing in this repository needs any of them).

`ci-gate` is pinned to the GitHub Actions app (integration id 15368) so another app cannot report a
check of that name.
