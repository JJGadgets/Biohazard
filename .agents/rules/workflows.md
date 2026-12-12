---
paths:
  - ".github/workflows/**"
  - ".github/actions/**"
---

# Pull request workflows

Trace PR-controlled values, including rendered diffs and artifact contents, through each step. Keep data out of shell source. Check that untrusted jobs have minimal permissions and no access to publication credentials.

Check that every matrix result reaches the intended consumer without overwriting another job's output. Verify which checks are required, which identity publishes them and what happens on forks, failures, empty diffs and skipped jobs. A comment is not proof that validation succeeded.
