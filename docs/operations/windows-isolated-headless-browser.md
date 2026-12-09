# Windows isolated Chromium — reproducible operating runbook

## Purpose and limits

Use this runbook with [the canonical nonintrusive desktop contract](nonintrusive-desktop-and-browser-rule.md), not instead of it. API-first remains the default. Do not launch a browser for information available through an authorized API. For genuine browser-only work on Windows, use an independently verified noninteractive desktop and headless browser, never the owner's ordinary browser. Minimized, off-screen or hidden windows on the input desktop are not an equivalent substitute.

**Latest measured witness, 3 December 2026:** the Remote Desktop Commander process on the authorized Windows workstation returned child exit 0, desktop name `VCM_Probe_23b569a6e601`, input desktop `Default`, `isolated=true`, Chromium `151.0.7922.34`, `headless_requested=true`, local DOM PASS and `completed=true`. Post-run inspection found zero matching probe processes and zero `vcm-isolation-probe-*` temporary directories; the prior 2 December run took 5.92 s. This is a local provider-free smoke test, not proof of authenticated Studio access, persistent browser lifetime, media upload, or an OS security boundary. The Yandex executable failed with Playwright's persistent-context launch, and an earlier Python subprocess STARTUPINFO attempt incorrectly remained on Default. The successful variant used the native CreateProcessW lpDesktop field and Playwright's bundled Chromium channel. Do not silently fall back to either failed mechanism.

## Operating procedure

1. Check the exact selected device, current main, canonical provider/project identity, existing writer and resource admission. Use the existing repository virtual environment with its browser-read extra and bundled Playwright Chromium; do not install another engine just because a probe fails. The shared resource protocol still applies; a brief owner-authorized bounded probe does not constitute standing approval for persistent/heavy work.
2. Run the provider-free reproduction below before first use or after changes to the launcher, browser engine, Windows/session or isolation assumptions. Create a fresh private desktop, never call SwitchDesktop or SetForegroundWindow. Start the worker with native CreateProcessW, explicitly setting lpDesktop to WinSta0 plus the fresh desktop name. Independently compare GetThreadDesktop with OpenInputDesktop in the child, before launching Chromium. Refuse on mismatch or missing evidence.
3. Launch Playwright Chromium with headless=True, channel="chromium", and a fresh isolated temporary user-data directory for the smoke test. Use Playwright page operations, not global input injection. Do not attach to an ordinary browser's CDP endpoint. Keep provider-free smoke input local (set_content).
4. Treat authenticated provider operation as a separate phase. Reuse only an explicitly authorized dedicated Chromium automation profile after its own successful owner login and clean close; never copy cookies, session tokens or profile databases from Chrome/Yandex or any other user profile. The old Yandex session is not a proven Chromium session. If authentication is missing, provide one official manual step and stop before provider operations; do not open/focus a visible browser remotely. An owner may manually open a dedicated browser for login and close it; unattended execution must subsequently prove a safe noninteractive launch of that same compatible profile. Do not transfer or extract credentials. Never print raw authentication/network response bodies, cookies, headers, storage contents or session URLs. A provider challenge, access denial or missing permission is a stop, not an invitation to bypass it.
5. For read-only provider probes, use narrow exact-target pages and allowlisted evidence (counts, stable public IDs, status, nonsecret text). For any authorized provider write, use the reviewed repository-owned executor: official API/CLI when available, or isolated headless provider UI when no suitable API exists, the provider permits automation, and no stricter project-specific/API-only instruction forbids it. Require exact project/target/rights and source SHA, one writer, durable intent before dispatch, single attempt, provider-visible verification and no blind replay. A successful smoke test grants no provider-write authority. RUTUBE PartnerAPI denial means no PartnerAPI grant; it does not by itself prohibit manual, owner-driven Studio use. It does not authorize automated Studio UI, scripted HTTP, crawlers, or repository-owned executors; those remain prohibited without separate special permission under Appendix D, clause 22. Do not reverse-engineer private credentials or bypass provider challenges.
6. Close owned contexts and processes in finally; bounded watchdog cleanup must target the exact newly created process tree only. Retain the compact result before cleanup or a remote transport timeout. Never restart, kill or switch an owner's browser. For durable jobs use the shared resource controller/admission and explicit lifecycle; the smoke below is not a persistent service. If Commander loses an output, retrieve the existing PID/call result and reconcile ownership/cleanup before relaunching.

## Reproduce the provider-free smoke

Use the repository Python environment, from the authorized remote shell (not the owner's visible desktop). Save the following reference probe to an ignored operator-output location and run it using the repository .venv interpreter. It is a standalone smoke reference, not a provider executor or automatic startup script. The probe creates its own temporary directory, outputs only nonsecret desktop/DOM evidence and closes it. Run once with a 35-second child deadline. The reference reproduces the tested native launch mechanism; any new execution still needs its own PASS receipt.

~~~python
import ctypes as c
import ctypes.wintypes as w
import json
import subprocess as s
import sys
import tempfile
import uuid
from pathlib import Path

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32", use_last_error=True)
u.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, w.DWORD, c.c_void_p]
u.CreateDesktopW.restype = w.HANDLE
u.CloseDesktop.argtypes = [w.HANDLE]
u.CloseDesktop.restype = w.BOOL


class SI(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("lpReserved", w.LPWSTR),
        ("lpDesktop", w.LPWSTR),
        ("lpTitle", w.LPWSTR),
        ("dwX", w.DWORD),
        ("dwY", w.DWORD),
        ("dwXSize", w.DWORD),
        ("dwYSize", w.DWORD),
        ("dwXCountChars", w.DWORD),
        ("dwYCountChars", w.DWORD),
        ("dwFillAttribute", w.DWORD),
        ("dwFlags", w.DWORD),
        ("wShowWindow", w.WORD),
        ("cbReserved2", w.WORD),
        ("lpReserved2", c.c_void_p),
        ("hStdInput", w.HANDLE),
        ("hStdOutput", w.HANDLE),
        ("hStdError", w.HANDLE),
    ]


class PI(c.Structure):
    _fields_ = [
        ("hProcess", w.HANDLE),
        ("hThread", w.HANDLE),
        ("dwProcessId", w.DWORD),
        ("dwThreadId", w.DWORD),
    ]


k.CreateProcessW.argtypes = [
    w.LPCWSTR,
    w.LPWSTR,
    c.c_void_p,
    c.c_void_p,
    w.BOOL,
    w.DWORD,
    c.c_void_p,
    w.LPCWSTR,
    c.POINTER(SI),
    c.POINTER(PI),
]
k.CreateProcessW.restype = w.BOOL
k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k.WaitForSingleObject.restype = w.DWORD
k.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
k.GetExitCodeProcess.restype = w.BOOL
k.CloseHandle.argtypes = [w.HANDLE]
k.CloseHandle.restype = w.BOOL

CHILD = r"""
import ctypes as c
import ctypes.wintypes as w
import json
import sys
from pathlib import Path

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32")
u.GetThreadDesktop.argtypes = [w.DWORD]
u.GetThreadDesktop.restype = w.HANDLE
u.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
u.OpenInputDesktop.restype = w.HANDLE
u.GetUserObjectInformationW.argtypes = [
    w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)
]
u.GetUserObjectInformationW.restype = w.BOOL
u.CloseDesktop.argtypes = [w.HANDLE]
u.CloseDesktop.restype = w.BOOL


def desktop_name(handle):
    buf = c.create_unicode_buffer(256)
    n = w.DWORD()
    if not handle or not u.GetUserObjectInformationW(
        handle, 2, buf, c.sizeof(buf), c.byref(n)
    ):
        raise c.WinError(c.get_last_error())
    return buf.value


out = Path(sys.argv[2])
data = {}
try:
    actual = desktop_name(u.GetThreadDesktop(k.GetCurrentThreadId()))
    ih = u.OpenInputDesktop(0, False, 1)
    try:
        active = desktop_name(ih)
    finally:
        if ih:
            u.CloseDesktop(ih)
    data.update(desktop=actual, input_desktop=active,
                isolated=actual == sys.argv[1] and actual != active)
    out.write_text(json.dumps(data), encoding="utf-8")
    if not data["isolated"]:
        raise RuntimeError("DESKTOP_MISMATCH")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            sys.argv[3], headless=True, channel="chromium", timeout=12000
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_content('<title>VCM isolated probe</title><p id="proof">PASS</p>')
            data.update(title=page.title(), dom=page.locator("#proof").inner_text(),
                        browser_version=ctx.browser.version if ctx.browser else None,
                        headless_requested=True)
        finally:
            ctx.close()
    data["completed"] = True
except Exception as exc:
    data["error_type"] = type(exc).__name__
    out.write_text(json.dumps(data), encoding="utf-8")
    raise
out.write_text(json.dumps(data), encoding="utf-8")
"""

name = "VCM_Probe_" + uuid.uuid4().hex[:12]
desktop = u.CreateDesktopW(name, None, None, 0, 0x000F01FF, None)
if not desktop:
    raise c.WinError(c.get_last_error())
try:
    with tempfile.TemporaryDirectory(prefix="vcm-isolation-probe-") as tmp:
        root = Path(tmp)
        script = root / "probe.py"
        receipt = root / "receipt.json"
        script.write_text(CHILD, encoding="utf-8")
        si, pi = SI(), PI()
        si.cb = c.sizeof(SI)
        si.lpDesktop = "WinSta0\\" + name
        cmd = c.create_unicode_buffer(
            s.list2cmdline([sys.executable, str(script), name, str(receipt), str(root / "profile")])
        )
        if not k.CreateProcessW(
            sys.executable, cmd, None, None, False, 0x08000000, None, None, c.byref(si), c.byref(pi)
        ):
            raise c.WinError(c.get_last_error())
        try:
            status = k.WaitForSingleObject(pi.hProcess, 35000)
            if status != 0:
                # The PID belongs to this exact CreateProcessW child. Never kill
                # by browser name or an unrelated process identifier.
                reason = "ISOLATED_PROBE_TIMEOUT" if status == 258 else "WAIT_FAILED"
                try:
                    s.run(
                        ["taskkill", "/PID", str(pi.dwProcessId), "/T", "/F"],
                        creationflags=s.CREATE_NO_WINDOW,
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                except (s.TimeoutExpired, OSError):
                    pass
                cleanup_status = k.WaitForSingleObject(pi.hProcess, 5000)
                if cleanup_status != 0:
                    raise RuntimeError("ISOLATED_PROBE_CLEANUP_UNCONFIRMED")
                raise RuntimeError(reason)
            code = w.DWORD()
            if not k.GetExitCodeProcess(pi.hProcess, c.byref(code)):
                raise c.WinError(c.get_last_error())
            data = json.loads(receipt.read_text(encoding="utf-8"))
            print(json.dumps({"child_exit": code.value, **data}), flush=True)
            if code.value != 0 or not data.get("isolated") or not data.get("completed") or data.get("dom") != "PASS":
                raise RuntimeError("ISOLATED_PROBE_FAILED")
        finally:
            k.CloseHandle(pi.hThread)
            k.CloseHandle(pi.hProcess)
finally:
    u.CloseDesktop(desktop)
~~~

Expected evidence: distinct actual/input desktop names, isolated=true, headless_requested=true, DOM PASS, completed=true and child_exit=0. Record the actual browser version and verify that no owned probe process/profile remains. The child desktop check demonstrates desktop separation, not a privilege/security sandbox or proof about every browser child. A failed launch, timeout, lost receipt or cleanup uncertainty is not PASS. Do not rerun repeatedly or change to a visible fallback.

## RUTUBE migration route (Legendary Poet)

The registered destination is RUTUBE channel `74579453`, project `legendary-poet`; the source is YouTube channel `UC-78ys2S3cQ3lpqgXfo-SvQ`.

### Preferred route: RUTUBE's first-party YouTube transfer

Use the owner-operated transfer feature in the official RUTUBE Studio. This is the platform's own supported workflow, not a custom bot or scripted Studio integration, and does not require the separate clause-22 permission needed for user-built automation.

Official instructions: https://rutube.ru/info/youtube/

1. The **owner** first checks manually whether the feature is currently operational in RUTUBE Studio → Channel settings → Content → **Transfer from YouTube** (the “Перенести” control). A user-reported Studio message on 1 December 2026 said the transfer was temporarily not working; the current UI state has not been independently verified. The public FAQ still documents the workflow but does not guarantee current service availability.
2. If the feature is available, copy the verification code shown by RUTUBE and place it in the description of the source YouTube channel.
3. Enter the exact YouTube channel ID, choose the number of the latest videos to transfer (maximum 2,000), category and access settings, then start the transfer only after the batch-size and duplicate gates below are resolved.
4. Monitor progress in RUTUBE Studio, including the transfer status in channel settings and the Videos area.
5. After the first transfer finishes, reconcile its result. The official FAQ says a later attempt can be started again, but only videos that failed in the earlier transfer are retried. It does **not** say that increasing the latest-N count later adds older videos omitted from the first run. Do not assume it does; ask RUTUBE before choosing a partial first batch.

The first-party feature transfers only videos published on the owner's own YouTube channel, not playlists or videos merely collected from other authors. It transfers one YouTube channel to one RUTUBE channel; it is not continuous synchronization. The FAQ says videos must be no larger than 25 GB and must not be private or have other YouTube restrictions; whether unlisted videos qualify is not explicit and must be confirmed. It says title, description, thumbnail and publication date are retained; transfer quality follows the YouTube-published quality (up to 1080p). Transfer order is random. One category is selected for the whole transfer, not separately per video; RUTUBE may adjust it during moderation if it does not fit the content. A specific video cannot be selected for transfer except the most recently published one. The owner role is required. More than 2,000 videos requires contacting RUTUBE support. The FAQ says technical service failures can also cause transfer errors; if the channel ID and verification code are correct, contact help@rutube.ru.

### Scope and duplicate protection

The prior Windows handoff records two incompatible Studio snapshots: immediately after the test upload, 70 ordinary video cards + 53 Shorts cards; a later retained snapshot records 69 ordinary video cards + 53 Shorts cards (newest visible dates 22 July 2026 and 21 July 2026 respectively). The discrepancy is unresolved; do not infer that the test object was deleted or that any source is absent. Neither snapshot establishes a complete, exact-owner catalog; treat both as historical evidence only.

The 3 December owner-authorized YouTube AuditPackage captured two pagination validation passes for the uploads playlist: 200 playlist entries collapse to 199 unique video IDs because `M5hNecL_MsQ` appears twice (zero-based playlist indexes 98 and 100; the tracker CSV records the corresponding one-based source positions as 99 and 101), and all 199 returned IDs have metadata. However, the same audit's channel statistics report `videoCount=198`. The official [YouTube Data API channel resource](https://developers.google.com/youtube/data/reference/rest/v3/channels#statistics.videoCount) defines this field as the number of public videos only, while per-ID status classification in the AuditPackage finds 197 public and 2 unlisted. This is an unresolved one-public-video discrepancy; pagination integrity and complete metadata for the returned playlist IDs do not prove that the playlist set reconciles to the channel's public-video count. The subsequent exact-ID lookup recorded in PR #1189 identified public owner video `V_64WsowBZc` outside that playlist: the retained 3 December evidence therefore totals 200 distinct observed source videos (198 public, 2 unlisted). This reconciles the historical numerical difference, not playlist completeness or a fresh transfer-ready catalog. Treat 199 as the historical uploads-playlist observation, not a fully reconciled source catalog; require a fresh exact-owner read of `channels.list`, the uploads playlist and per-ID statuses before choosing any transfer count.

The older 195-record local filename reconciliation was incomplete: it omitted five current owner-upload IDs (`5wzMidunrGA`, `LwJSzH9CBBE`, `Zaa4v9uCFZo`, `bgfJ6eChwac`, `foWkABg0Suc`) and included one ID (`V_64WsowBZc`) not present in the observed owner uploads playlist, subsequently confirmed as a public owner video by the retained exact-ID lookup. Use the 3 December AuditPackage and local file `operator-output/legendary-poet-rutube-199-source-audit-tracker-20261203.csv` as the current uploads-playlist observation baseline, but not as a fully reconciled channel catalog until a fresh complete source census confirms the playlist and the exact-ID exception; the 195-row file is historical only.

A bounded latest-50 slice of the observed uploads playlist is especially clean: 50/50 are public, dated 15 September–2 December 2026; it excludes the no-replay canary `1fPBwddsYvQ` (source position 69; published 1 August 2026), both unlisted items (positions 92 and 129), and the known rights/identity-review exclusions `lrF2S-HB0ac` (70), `cMuGYGlaof8` (125), `9nD37a7hKQ8` (127), and `d50lIlqZed4` (150). It remains a candidate only within the observed playlist, not a verified channel-wide latest-50 selection until a fresh complete source census confirms the channel-wide ordering, and is not an approved transfer batch; it also does not prove target absence because the Studio inventory is not exact-owner verified/complete.

A prior Windows Studio test upload of `1fPBwddsYvQ` did create a RUTUBE object (`studio_object_created`). The latest retained card showed the title as the YouTube ID only, access `Только по ссылке`, and 0 views; public publication was not confirmed. This was a separate manual-file test, not the native bulk transfer. Never repeat the upload or claim it was publicly published without a fresh provider-visible readback. The prior post-test snapshot showed 70 ordinary videos + 53 Shorts, while the later retained snapshot shows 69 + 53; do not infer deletion or absence from this difference.

The prior Windows handoff reports 48/48 local MP4s found (about 1 GB), 45/48 title-and-duration matches, and 21 priority candidates (17 Shorts, 4 regular). Title/duration matches are candidate matches, not content-identity proof. Three likely misses were not established because the RUTUBE target catalog is incomplete. The row-level candidate and rights review is in local `operator-output/legendary-poet-rutube-48-manual-review-20261203.csv`, not committed to this repository; do not treat the 21 candidates as an upload-ready queue.

The same handoff reports three unresolved source/target identity pairs: YouTube `h6VxRWTm0eY` (171 s) ↔ RUTUBE `94a025ae30ca3518f6fe1380be9c47e3` (310 s); `cMuGYGlaof8` (174 s) ↔ `d894c0070bee57926711a405f8e34075` (454 s); and `9nD37a7hKQ8` (177 s) ↔ `95a129e70d4d448123aa2b28550c1ea1` (279 s). The retained descriptions did not contain the corresponding source IDs; the third referenced another YouTube ID, `XOsEqc2ulrA`. These objects are neither proven exact duplicates nor proven missing. Do not re-upload them or count them as exact matches without content-level identity evidence.

The latest handoff reports three rights-review exceptions in the 21-candidate manifest: `9nD37a7hKQ8`, `lrF2S-HB0ac`, and `d50lIlqZed4`. Keep that rights classification separate from the three identity ambiguities above. The older 5 November 165-video audit flagged `9nD37a7hKQ8` and `lrF2S-HB0ac` for rights review but did not flag `d50lIlqZed4`; because that is an older snapshot and the current manual-review CSV is local-only, re-read the exact 3 December CSV before deciding the latter's rights status. Do not infer that `cMuGYGlaof8` is a rights exception merely because its target identity is ambiguous.

The local media-compatibility report for the three unmatched files is reported as `operator-output/legendary-poet-rutube-3-unmatched-media-compatibility-20261203.json` (handoff SHA-256 `2d20b996b1dcd5d1bb46305d6ee0b32e29640df335f52ad49e920f36f3c33b10`). The handoff reports vertical 1080×1920, 30 fps, under three minutes, but AV1/VP9 at 0.24–1.38 Mbps and Opus 48 kHz. Do not upload these files as-is or artificially inflate bitrate; re-read the exact report and apply the current official RUTUBE media requirements before any owner-authorized manual preparation.

The FAQ's retry wording is narrower than a general incremental import: after a completed attempt, only previously failed videos are retried. It does not say whether a later larger latest-N selection imports videos omitted from the earlier selection. It also does not document deduplication against older manual RUTUBE uploads, how unlisted videos are handled, or whether the count uses unique uploads or raw playlist entries. The FAQ says a specific video cannot be selected except the most recently published one, so the existing canary at source position 69 cannot be excluded from a full-archive run by ID. The migration-semantics inquiry covering manual-upload deduplication, incremental latest-N behavior, unlisted videos, count semantics, canary exclusion and service availability was sent on 4 December 2026 (local time); these migration questions remain unresolved. Do not choose 198, 199 or 200 as the transfer count until RUTUBE clarifies these points and the owner checks the current Studio target.

### Content policy: keep the gate proportionate

Do not create a separate documentary rights dossier for every clearly original channel-created work. Use the channel owner's normal first-party migration path for original works. Keep only a narrow exception review for known third-party compositions, covers, samples, borrowed recordings or other material whose rights are not controlled by the channel owner. Presence on YouTube is not a blanket copyright licence for third-party material. RUTUBE moderation still applies to every transferred item.

Do not reject an ordinary vertical video merely because its source resolution is 480x854; that is a quality consideration, not a prohibition on native transfer. RUTUBE Shorts are vertical videos from 2 seconds to 3 minutes; longer videos and horizontal videos can transfer as regular videos. Official upload FAQ: https://rutube.ru/info/upload/ and Shorts FAQ: https://rutube.ru/info/shorts/.

### Automation boundary

Appendix D, clause 22 of the RUTUBE General User Agreement prohibits user-built automated scripts, programs, bots and crawlers for collecting information on or interacting with RUTUBE and its services without special permission from Administration (official text: https://rutube.ru/info/taboo_agreement/). Do not use Playwright/Headless Chromium, scripted HTTP, crawlers or repository-owned executors against RUTUBE Studio or its catalog unless the exact special permission has been received and retained. The official owner-operated YouTube transfer feature above is the preferred alternative. Project-specific execution constraint: use the owner's Windows via Desktop Commander only; do not use FiSH, a cloud browser or the ordinary Chrome profile. This preference does not override clause 22 or grant permission for custom RUTUBE automation. The prior test upload is historical evidence, not authority to repeat it.

The 1 December 2026 reply to support ticket #OSA-4173438 denied PartnerAPI access only. The separate request for special permission under Appendix D, clause 22 was sent on 4 December 2026 (local time), as was the migration-semantics inquiry. The 4 December reply in case OSA-4192655 denied API access and reported native YouTube transfer temporarily disabled; it did not grant special browser permission. Current Studio availability remains unverified. Until explicit written permission is received and retained, all custom RUTUBE automation remains prohibited. Do not send duplicate inquiries or infer permission from a support reply.

Agents may continue provider-inert work: local archive inventory, source metadata preparation, technical validation, known-exception classification and reconciliation of already-retained evidence. Do not claim a transfer, upload, processing or publication until the owner-triggered Studio workflow returns a provider-visible result. Keep other projects, normal browser windows and existing sessions untouched.
