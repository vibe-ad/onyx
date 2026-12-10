# Fork patches

This branch is an upstream Onyx release tag plus a short stack of patches, one commit each.
It is rebased onto each new upstream release, never merged with it. Every patch is written so it
could be proposed upstream as is, and is dropped once an upstream release contains an equivalent.

Rules for this stack: no changes under any `ee/` directory, and no database migrations.

Base: `v5.2.3`. Release tags: `v<upstream version>-vibe.<n>`.

| Patch | What it fixes | Upstream | Drop when |
|---|---|---|---|
| `fix(connectors): stop re-embedding every GitHub repo file after any push` | Cherry-pick: a push to any branch re-embedded every indexed file of the repository. | onyx-dot-app/onyx#18254 (merged, v6) | Rebased onto v6.0 or later. |
| `fix(github-connector): fail the run when the repository listing has an error` | Cherry-pick: a transient error listing one repository dropped it silently, so a later prune deleted its documents. | onyx-dot-app/onyx#19225 (open) | Upstream merges #19225 or an equivalent. |
| `fix(github-connector): keep a pull request GitHub won't detail instead of failing the run` | One intermittent 422 ("too many files changed") or exhausted 5xx on a single pull request or issue ended the whole run. Details are now fetched per item after the time-window check, and such an item falls back to its listing data. | onyx-dot-app/onyx#17976 (open, narrower) | Upstream fetches details per item and tolerates per-item 422/5xx. |
| `fix(indexing): resume a failed full re-index from its checkpoint` | A pending full re-index (or prune-after-reindex) request made every retry start from scratch. A retry of the same request with an unchanged config now resumes the failed attempt's checkpoint. | none | Upstream resumes retried full re-index attempts. |
| `feat(github-connector): authenticate as a GitHub App installation` | The connector only accepted personal access tokens. It now accepts `github_app_id`, `github_app_installation_id` and `github_app_private_key`, with auto-refreshed installation tokens. | onyx-dot-app/onyx#11013 (issue, open) | Upstream ships GitHub App authentication. |
| `feat(credentials): resolve secret references from environment variables or mounted files` | Credentials and LLM provider keys can hold `secretref:env:ONYX_SECRET_REF_*` or `secretref:file:<path under SECRET_REF_FILE_DIR>` instead of the secret. Admin-only, off unless `ENABLE_SECRET_REFS=true`, never written back. | none | Upstream ships secret references or an external secret store for credentials and LLM keys. |
| `fix(pruning): cancel stale prune requests and expose pending prunes` | A cancelled or replaced prune-after-reindex request could still be promoted to a prune; a config or credential edit without a prune step now clears inherited prune requests. Pending prunes show in the edit plan and the cc-pair info, and can be cancelled. | none | Upstream guards the promotion and clears or shows pending prunes on edits. |
| `fix(pruning): stop an in-flight prune when the connector is paused or the prune is cancelled` | Pausing a connector didn't stop a prune that had started deleting. | none | Upstream stops prune deletions on pause, queued cleanup tasks included. |
| `feat(pruning): hold a prune that would delete a large share of the index for admin confirmation` | Opt-in `PRUNE_MAX_DELETE_COUNT`, `PRUNE_MAX_DELETE_RATIO` and `PRUNE_HOLD_MIN_COUNT` hold an over-limit prune until an admin confirms or dismisses it. | onyx-dot-app/onyx#16245 (declined upstream) | Upstream ships an equivalent mass-delete guard. |
| `fix(slack-connector): stop a lock left by a dead worker from hanging every Slack call` | A killed worker left the per-credential Slack lock for 30 minutes, blocking every Slack call. Short configurable TTL, renewed while held, and an enforced total wait. | onyx-dot-app/onyx#13845 (issue, open) | Upstream bounds and renews the Slack delay lock. |
| `feat(slack-bot): accept secret references for the Slack bot tokens` | The Slack bot's bot, app and user tokens can hold `secretref:` references like credentials do. Admin-only, checked with Slack using the resolved secrets, and an unreadable reference drops that bot instead of failing the listener pass. | none | Upstream ships secret references or an external secret store for Slack bot tokens. |
| `feat(slack-bot): make the sources list at the end of answers optional` | Every answer ended with a long "Sources" list repeating the citation links already in the text. `ONYX_BOT_SHOW_SOURCES=false` drops it and keeps the inline links. | none | Upstream makes the sources list optional. |
