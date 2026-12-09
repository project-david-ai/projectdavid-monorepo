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
matched by name and updated, environments are created or updated.

| File | Sets |
|---|---|
| `rulesets/main.json` | `main`: pull request with one approval, stale approvals dismissed, conversations resolved, merge commits only, `ci-gate` required, no force push, no deletion |
| `rulesets/dev.json` | the same for `dev` (the release App is added as a bypass actor so it can merge `main` back) |
| `rulesets/release-tags.json` | tags `*-v<digit>*` cannot be created, moved or deleted except by the release App and repository admins |
| `environments.json` | the deployment environments the workflows name, limited to `main`, with reviewers on the ones that publish |

## What it deliberately does not do

- It does not set `RELEASES_ENABLED` or `PUBLISH_ENABLED`. Those stay unset until you decide
  (see RELEASING.md).
- It does not create Apps, variables or secrets, and it does not set up PyPI trusted publishers.
- It does not touch the default branch. Set it to `main` in the repository settings.

`ci-gate` is pinned to the GitHub Actions app (integration id 15368) so another app cannot report a
check of that name.
