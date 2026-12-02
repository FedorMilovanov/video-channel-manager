# Windows isolated Chromium — reproducible operating runbook

## Purpose and limits

Use this runbook with [the canonical nonintrusive desktop contract](nonintrusive-desktop-and-browser-rule.md), not instead of it. API-first remains the default. Do not launch a browser for information available through an authorized API. For genuine browser-only work on Windows, use an independently verified noninteractive desktop and headless browser, never the owner's ordinary browser. Minimized, off-screen or hidden windows on the input desktop are not an equivalent substitute.

**Measured witness, 2 December 2026:** the Remote Desktop Commander process on the authorized Windows workstation returned child exit 0, desktop name VCM_Probe_36adf96fbeb3, input desktop Default, isolated=true, Chromium 151.0.7922.34, headless requested=true, local DOM PASS, completed=true, runtime 5.92 s. A follow-up process/directory check found no remaining temporary probe process or profile. This is a local provider-free smoke test, not proof of authenticated Studio access, persistent browser lifetime, media upload, or an OS security boundary. The Yandex executable failed with Playwright's persistent-context launch, and an earlier Python subprocess STARTUPINFO attempt incorrectly remained on Default. The successful variant used the native CreateProcessW lpDesktop field and Playwright's bundled Chromium channel. Do not silently fall back to either failed mechanism.

## Operating procedure

1. Check the exact selected device, current main, canonical provider/project identity, existing writer and resource admission. Use the existing repository virtual environment with its browser-read extra and bundled Playwright Chromium; do not install another engine just because a probe fails. The shared resource protocol still applies; a brief owner-authorized bounded probe does not constitute standing approval for persistent/heavy work.
2. Run the provider-free reproduction below before first use or after changes to the launcher, browser engine, Windows/session or isolation assumptions. Create a fresh private desktop, never call SwitchDesktop or SetForegroundWindow. Start the worker with native CreateProcessW, explicitly setting lpDesktop to WinSta0 plus the fresh desktop name. Independently compare GetThreadDesktop with OpenInputDesktop in the child, before launching Chromium. Refuse on mismatch or missing evidence.
3. Launch Playwright Chromium with headless=True, channel="chromium", and a fresh isolated temporary user-data directory for the smoke test. Use Playwright page operations, not global input injection. Do not attach to an ordinary browser's CDP endpoint. Keep provider-free smoke input local (set_content).
4. Treat authenticated provider operation as a separate phase. Reuse only an explicitly authorized dedicated Chromium automation profile after its own successful owner login and clean close; never copy cookies, session tokens or profile databases from Chrome/Yandex or any other user profile. The old Yandex session is not a proven Chromium session. If authentication is missing, provide one official manual step and stop before provider operations; do not open/focus a visible browser remotely. An owner may manually open a dedicated browser for login and close it; unattended execution must subsequently prove a safe noninteractive launch of that same compatible profile. Do not transfer or extract credentials. Never print raw authentication/network response bodies, cookies, headers, storage contents or session URLs. A provider challenge, access denial or missing permission is a stop, not an invitation to bypass it.
5. For read-only provider probes, use narrow exact-target pages and allowlisted evidence (counts, stable public IDs, status, nonsecret text). For any authorized provider write, use the reviewed repository-owned executor: official API/CLI when available, or isolated headless provider UI when no suitable API exists, the provider permits automation, and no stricter project-specific/API-only instruction forbids it. Require exact project/target/rights and source SHA, one writer, durable intent before dispatch, single attempt, provider-visible verification and no blind replay. A successful smoke test grants no provider-write authority. RUTUBE PartnerAPI denial means no PartnerAPI grant; it does not by itself block Studio UI operations. Do not reverse-engineer private credentials or bypass provider challenges.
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
            if status == 258:
                # The handle proves the exact child still exists.
                # Never kill a process by browser name or an unrelated PID.
                s.run(
                    ["taskkill", "/PID", str(pi.dwProcessId), "/T", "/F"],
                    creationflags=s.CREATE_NO_WINDOW,
                    capture_output=True,
                    timeout=5,
                    check=True,
                )
                k.WaitForSingleObject(pi.hProcess, 5000)
                raise RuntimeError("ISOLATED_PROBE_TIMEOUT")
            if status != 0:
                raise RuntimeError("WAIT_FAILED")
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

## RUTUBE-specific next gate (Legendary Poet)

The registered destination is channel 74579453, project `legendary-poet`. The current RUTUBE General User Agreement incorporates Appendix D; clause 22 prohibits automated scripts, programs, bots and crawlers for collecting information on or interacting with RUTUBE and its services without special permission from Administration (official text: https://rutube.ru/info/taboo_agreement/). Treat Playwright/Headless Chromium against Studio, scripted catalog reads, and scripted uploads or metadata edits as covered by this prohibition. Desktop isolation, owner account access, and lack of PartnerAPI do not create the required special permission.

The 1 December 2026 reply to support ticket #OSA-4173438 denied PartnerAPI access only; it did not address or grant special permission for Studio automation. No separate automation permission is evidenced in the correspondence reviewed here. Therefore:

- **HOLD all automated RUTUBE reads**, inventory collection, uploads, metadata/thumbnail edits and publication until explicit special permission from RUTUBE Administration is received and retained as evidence.
- Do not use headless/Playwright or scripted HTTP against RUTUBE; do not scrape public catalog pages. Do not treat an existing profile, previous test upload, or public snapshot as permission.
- Manual operator-driven use of the official Studio UI is a separate path. Agents may prepare local files, metadata, source-to-target reconciliation from already retained evidence, rights dossiers, and operator instructions without interacting with RUTUBE.

If special permission is later granted, record its exact scope (channel/account, read/write operations, permitted tools, rate limits, duration/expiry) and confirm that the specific operation is covered before implementing or using the repository-owned executor. PartnerAPI denial is not permission for another form of automation.

The 2 December source preparation and local provider-free smoke are not proof of missing target videos, authenticated Studio access, upload or publication. The `1fPBwddsYvQ` object was created in moderation and is under no-replay; never upload it again. Keep other projects, normal browser windows and existing sessions untouched.
