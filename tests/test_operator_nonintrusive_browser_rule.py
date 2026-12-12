"""Permanent regression for the owner's non-disruptive browser contract.

This is a documentation/agent policy test; no browser is launched.
"""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
CANON = "docs/operations/nonintrusive-desktop-and-browser-rule.md"


class NonintrusiveDesktopRuleTest(unittest.TestCase):
    def test_both_agent_entrypoints_link_canonical_rule(self):
        for relative in ("AGENTS.md", ".github/copilot-instructions.md"):
            with self.subTest(path=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertIn(CANON, text)

    def test_policy_is_fail_closed_and_specific(self):
        rule = (ROOT / CANON).read_text(encoding="utf-8")
        for required in (
            "owner-owned, not automation infrastructure",
            "Do **not** open Chrome/Edge/Firefox windows",
            "attach DevTools/CDP",
            "focus changes",
            "No safe API is not, by itself, a blocker.",
            "Isolated headless browser tests and provider UI automation",
            "fresh, explicit, task-specific request",
            "one existing approved profile and one window",
            "Do not open it remotely",
            "never reset/clean the owner's dirty checkout",
        ):
            with self.subTest(phrase=required):
                self.assertIn(required, rule)

    def test_authorized_connection_discovery_is_not_quota_evasion(self):
        rule = (ROOT / CANON).read_text(encoding="utf-8")
        self.assertIn("account switching to evade service limits", rule)
        self.assertIn("read-only discovery of available authorized connections follows the shared protocol", rule)
        self.assertIn("Use one reachable authorized device for the task", rule)
        self.assertIn("no fixed account name or remembered device ID is mandatory", rule)
        self.assertNotIn("account enumeration or account switching", rule)

    def test_old_handoff_instructions_never_launch_explorer(self):
        for relative in (
            ".github/copilot-instructions.md",
            "docs/operations/operator-output-handoff-rule.md",
        ):
            with self.subTest(path=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertNotIn("Start-Process explorer.exe", text)
                self.assertIn('Write-Host "OPEN/SEND THIS FILE: $Result"', text)

    def test_windows_runbook_is_linked_and_fail_closed(self):
        rule = (ROOT / CANON).read_text(encoding="utf-8")
        self.assertIn("windows-isolated-headless-browser.md", rule)
        runbook = (ROOT / "docs/operations/windows-isolated-headless-browser.md").read_text(encoding="utf-8")
        for phrase in (
            "CreateProcessW",
            "OpenInputDesktop",
            "DESKTOP_MISMATCH",
            'headless=True, channel="chromium"',
            "ISOLATED_PROBE_TIMEOUT",
            "ISOLATED_PROBE_CLEANUP_UNCONFIRMED",
            "cleanup_status = k.WaitForSingleObject(pi.hProcess, 5000)",
            "if cleanup_status != 0:",
            "check=False",
            "zero-based playlist indexes 98 and 100",
            "one-based source positions as 99 and 101",
            "never copy cookies",
            "no provider-write authority",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, runbook)

    def test_api_absence_does_not_block_authorized_isolated_provider_ui(self):
        rule = (ROOT / CANON).read_text(encoding="utf-8")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        runbook = (ROOT / "docs/operations/windows-isolated-headless-browser.md").read_text(encoding="utf-8")
        identity = (ROOT / "docs/operations/project-identity-registry.md").read_text(encoding="utf-8")
        self.assertIn("Exact registered channel ID: `74579453`", identity)
        self.assertIn("Preferred YouTube source: `UC-78ys2S3cQ3lpqgXfo-SvQ`", identity)
        self.assertIn("lack of an API alone is not a blocker", agents)
        self.assertIn("stricter project-specific or API-only instruction", agents)
        self.assertIn("isolated_headless_provider_write", agents)
        self.assertNotIn("a provider lacking a safe API is a blocked dependency", agents)
        self.assertIn("isolated headless provider UI work", rule)
        self.assertIn("Any stricter project-specific or API-only owner instruction still takes precedence", rule)
        self.assertIn("Preferred route: RUTUBE's first-party YouTube transfer", runbook)
        self.assertIn("https://rutube.ru/info/youtube/", runbook)
        self.assertIn("maximum 2,000", runbook)
        self.assertIn("The owner role is required", runbook)
        self.assertIn("200 playlist entries collapse to 199 unique video IDs", runbook)
        self.assertIn("videoCount=198", runbook)
        self.assertIn("number of public videos only", runbook)
        self.assertIn("unresolved one-public-video discrepancy", runbook)
        self.assertIn("not a fully reconciled source catalog", runbook)
        self.assertIn("studio_object_created", runbook)
        self.assertIn("Never repeat the upload", runbook)
        self.assertIn("48/48 local MP4s found", runbook)
        self.assertIn("21 priority candidates (17 Shorts, 4 regular)", runbook)
        self.assertIn("h6VxRWTm0eY", runbook)
        self.assertIn("XOsEqc2ulrA", runbook)
        self.assertIn("three rights-review exceptions", runbook)
        self.assertIn("do not use FiSH, a cloud browser or the ordinary Chrome profile", runbook)
        self.assertIn("50/50 are public", runbook)
        self.assertIn("Do not choose 198, 199 or 200", runbook)
        self.assertIn("only videos that failed in the earlier transfer are retried", runbook)
        self.assertIn("A specific video cannot be selected for transfer", runbook)
        self.assertIn("whether unlisted videos qualify is not explicit", runbook)
        self.assertIn("current UI state has not been independently verified", runbook)
        self.assertIn("does not document deduplication against older manual RUTUBE uploads", runbook)
        self.assertIn("cannot be excluded from a full-archive run by ID", runbook)
        self.assertIn("only videos that failed in the earlier transfer are retried", runbook)
        self.assertIn("1fPBwddsYvQ", runbook)
        self.assertIn("Do not create a separate documentary rights dossier", runbook)
        self.assertIn("Presence on YouTube is not a blanket copyright licence", runbook)
        self.assertIn("Appendix D, clause 22", runbook)
        self.assertIn("Do not use Playwright/Headless Chromium", runbook)
        self.assertIn("does not by itself prohibit manual, owner-driven Studio use", runbook)
        self.assertIn("It does not authorize automated Studio UI, scripted HTTP, crawlers", runbook)
        self.assertIn("prohibited without separate special permission under Appendix D, clause 22", runbook)
        self.assertNotIn("does not by itself block Studio UI operations", runbook)
        self.assertIn("request for special permission under Appendix D, clause 22 was sent", runbook)
        self.assertIn("OSA-4192655", runbook)
        self.assertIn("it did not grant special browser permission", runbook)
        self.assertIn(
            "Until explicit written permission is received and retained, all custom RUTUBE automation remains prohibited",
            runbook,
        )
        self.assertNotIn("remains an unsent Gmail draft", runbook)
        self.assertIn("200 distinct observed source videos (198 public, 2 unlisted)", runbook)
        self.assertIn("V_64WsowBZc", runbook)
        self.assertNotIn("HOLD all automated RUTUBE reads", runbook)
        self.assertIn("provider-visible result", runbook)

    def test_current_state_surfaces_rutube_migration_hold(self):
        current_state = (ROOT / "docs/operations/current-state.md").read_text(encoding="utf-8")
        self.assertIn("## RUTUBE / Legendary Poet YouTube transfer", current_state)
        self.assertIn("No native bulk transfer has started", current_state)
        self.assertIn("199 unique owner-upload IDs (197 public, 2 unlisted)", current_state)
        self.assertIn("historical one-public-video playlist discrepancy", current_state)
        self.assertIn("studio_object_created", current_state)
        self.assertIn("48/48 local MP4s", current_state)
        self.assertIn("21 priority candidates (17 Shorts/4 regular)", current_state)
        self.assertIn("70 ordinary video cards + 53 Shorts cards", current_state)
        self.assertIn("69 ordinary video cards + 53 Shorts cards", current_state)
        self.assertIn("not an approved transfer batch", current_state)
        self.assertIn("Appendix D, clause 22", current_state)
        self.assertIn("no special browser permission granted", current_state)
        self.assertIn("200 distinct observed sources (198 public, 2 unlisted)", current_state)
        self.assertIn("OSA-4192655", current_state)
        self.assertNotIn("permission request remains an unsent Gmail draft", current_state)
        self.assertIn("windows-isolated-headless-browser.md#rutube-migration-route-legendary-poet", current_state)

    def test_noninteractive_ci_remains_permitted(self):
        rule = (ROOT / CANON).read_text(encoding="utf-8")
        self.assertIn("Isolated headless browser tests", rule)
        self.assertIn("genuinely separate CI runner", rule)
        self.assertIn("not by itself", rule)


if __name__ == "__main__":
    unittest.main()
