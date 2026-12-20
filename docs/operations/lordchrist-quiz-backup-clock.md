# Series 04: independent Windows backup clock

**Historical, expired on 15 December 2026.** The 17 December protected ledger has 5 verified publications, 3 skipped/impossible and no pending items. The two installed tasks have no next run. Do not execute the installation, update, probe or dispatch examples below against the expired series; they document the historical contract. The S04 recurring schedule is retired. A future backup clock requires a fresh exact release/date contract, CI assertion that its reviewed workflow and runtime blob pins match the candidate, and read-only installed hash/task verification after any relevant MAIN change. No automatic re-pinning or catch-up.

Refs #1009. GitHub scheduled runs on 11 December arrived at 06:13 and 19:32 Moscow; the 13:00–19:00 freshness window received none. The canonical writer skipped the unsent slot, not a provider failure.

This bounded backup covers only the exact authorized Series 04 slots on December 13 and 15, 2026. V1 remains the active release by default. A V2 successor is accepted only when its exact runtime blob, candidate digest and separate owner-authorized release digest are pinned in this script; the V2 authorization pin is currently unset, so V2 fails closed. It creates no provider client and no new publication authority. A local task calls the existing publish-exact-slot workflow only after owner, exact main script, workflow/runtime blob, target, protected ledger and pristine pending checks. The workflow retains its own exact-main CI, freshness, concurrency, immutable intent and postflight gates. No replay or off-date catch-up. A changed workflow or V2 cutover requires recertification of this clock; do not activate V2 before preserving the backup.

From exact certified main on the owner Windows computer:

```powershell
pwsh -NoProfile -File scripts/Invoke-LordchristQuizBackupClock.ps1
pwsh -NoProfile -File scripts/Invoke-LordchristQuizBackupClock.ps1 -Mode Probe -ProbeAt 2026-12-13T13:15:00+03:00
pwsh -NoProfile -File scripts/Invoke-LordchristQuizBackupClock.ps1 -Mode Install
pwsh -NoProfile -File scripts/Invoke-LordchristQuizBackupClock.ps1 -Mode Verify
```

Install registers only remaining authorized dates, including today's slot until 18:00 MSK, and resumes only exact already-registered tasks after readback; it never overwrites a conflicting task. If the installed script must be upgraded, supply its independently read-back previous SHA256 with `-ExpectedPreviousScriptSha256`; the script verifies every existing task is exact and its Task Scheduler state is exactly `Ready` (Disabled, Queued, Running, Unknown and any other state fail closed), stages and hashes the replacement, then replaces only that exact prior file. A mismatched prior hash fails closed. At 13:15, 14:00, 14:45, 15:30, 16:15, 17:00, 17:45 MSK, tasks probe the protected ledger and current active workflow runs before a single dispatch request. The last allowed backup evaluation is before 18:00; original deadline remains 19:00. No forged clock in dispatch. Task Scheduler may serialize a local 13:15 MSK boundary as 10:15Z; verification compares instants, not display strings. Task registration and enqueue are not delivery; require a verified remote receipt. If a partial install occurs, reconcile the exact named tasks rather than overwrite; completed or expired tasks remain inert until reviewed cleanup. Interactive logon, working PC and network are necessary; wake is not guaranteed. This is a bounded clock, not a global availability SLA.

All three skipped quizzes remain separate outstanding editorial obligations. This backup deliberately cannot revive skipped entries, and does not change their original receipts. A reviewed future successor must carry exact source identities and new dates through the same canonical writer.
