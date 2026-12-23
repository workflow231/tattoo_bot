# Tattoo Bot offline quality checks

This pipeline checks code only. It never deploys, starts the bot or talks to Telegram or Redis. It uses synthetic test data; a passing run is not evidence that a real message was delivered or that a paid pilot is ready.

## First hosted run

- The existing push targets are `ci/tattoo-booking-offline` and `feature/tattoo-booking-reliability` in the canonical repository. The workflow runs on a disposable GitHub-hosted Ubuntu runner and accepts only pushes attributed to the approved GitHub writer. Ordinary PR triggers are deliberately disabled. Before enabling them, independently verify effective repository/fork settings and get code-owner approval for the workflow, effective token permissions, branch and tested merge SHA. Do not use `pull_request_target` or a self-hosted runner.
- The first hosted run requires a separately approved branch push. Before treating its result as evidence, match the event commit, tree and checked-out workflow bytes to the immutable reviewed candidate, out of band. Workflow YAML cannot pin its own commit; a label or green badge alone does not establish which code was tested. The job summary identifies the actual tested commit/tree and exact image/lock.
- A private or fork installation must first review these trigger and actor constraints; don't broaden them as a workaround for a rejected run.

## Boundaries and checks

Trusted workflow code materializes canonical regular Git blobs for exactly the event SHA; unsafe modes, substituted archive paths and unsupported source entries fail closed. Only the pinned official Python Linux/amd64 image and official hash-pinned PyPI wheels are acquired online. The downloading container has no source or credentials. The separate quality container has no network beyond loopback, runs non-root with no capabilities or new privileges, sees source and wheels read-only, and stores its output in a disposable runner scratch bind mount at `/work` with no separate byte quota. The separate `/tmp` tmpfs mount is capped at 128 MiB. Do not run `ci/run-offline.sh` as a normal host script: it intentionally refuses an unisolated invocation.

CPython 3.13.14 uses the production Python patch version without invoking the product Dockerfile or its entrypoint. The CI lock pins the complete wheel closure for this platform (including pytest 9.1.1 and AnyIO 4.15.1). Install is offline with `pip check`, no index fallback. Quality checks use Ruff 0.15.20 and Black 26.5.1. Ruff also lints all explicit migration versions; Black follows existing configured exclusions and separately checks the reviewed current notice migration. The existing historical booking-operation migration is not reformatted by this CI-only change.

Tests must match the independently frozen inventory of 184 node IDs and pass each setup/call/teardown phase, without skips, expected failures, deselection or another async backend. The additional SQLite probe uses an actually killed child (exit 79) after uncommitted DDL, verifies unchanged legacy data/index and no partial table, then tests normal upgrade and independent cold backup restore. No local worktrees, actual client data, backup or source artifact is published. Only a fixed-format summary is emitted; raw container stdout is intentionally not forwarded to GitHub runner commands.

## Deliberate updates

To update dependencies, resolve the same Python/platform wheels through the official index, independently compare each digest, check the exact product/tool pins, and rerun the offline checks on the reviewed new image/lock. To update tests, re-audit the exact passed node-ID inventory and update its reviewed hash/size intentionally. Don't weaken the gate by removing exclusions or enabling skips to make it green. If the run reports a generic stage failure, reproduce that stage in an isolated local container and inspect only its disposable, synthetic scratch logs. No database outside the fixture scratch is ever needed.
