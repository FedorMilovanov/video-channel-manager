# Backup clock for two authorized Series 04 v1 slots; no Telegram client.
[CmdletBinding()]
param(
    [ValidateSet('Plan','Install','Verify','Probe','Dispatch')]
    [string]$Mode = 'Plan',
    [string]$ProbeAt,
    [string]$ExpectedPreviousScriptSha256
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$source = $PSCommandPath
$repo = 'FedorMilovanov/video-channel-manager'
$workflow = 'lordchrist-quiz-series-04-poster.yml'
$series = 'lordchrist-quiz-series-04'
$prefix = 'Lordchrist-Quiz-S04-'
$slots = [ordered]@{
    '2026-12-13' = 'lordchrist-quiz-s04-faith-and-works'
    '2026-12-15' = 'lordchrist-quiz-s04-adam-christ'
}
$gh = 'C:\Program Files\GitHub CLI\gh.exe'
$pwsh = 'C:\Program Files\PowerShell\7\pwsh.exe'
$ledgerPath = "content/telegram/lordchrist/quiz/$series-ledger.json"
$v2RuntimePath = "content/telegram/lordchrist/quiz/$series-v2-runtime.json"
$v2RuntimeBlob = 'fcc0f4804afc73362ef098414fcf58d2d5f2dff8'
$v2CandidateDigest = 'sha256:f25853100ca803a6c67aad12653a3e50bb3d29be615abd79dab47fcac2c28a78'
# Deliberately unset until a separate exact owner release decision is recorded.
$v2AuthorizedDigest = $null

function Get-QuizSlot([DateTimeOffset]$Instant) {
    $local = $Instant.ToOffset([TimeSpan]::FromHours(3))
    $day = $local.ToString('yyyy-MM-dd',[Globalization.CultureInfo]::InvariantCulture)
    if (-not $slots.Contains($day) -or $local.Hour -lt 13 -or $local.Hour -ge 18) { return }
    [pscustomobject]@{ Day = $day; Id = $slots[$day]; Due = [DateTimeOffset]::Parse($day + 'T13:00:00+03:00') }
}

function Get-InstallDays([DateTimeOffset]$Instant) {
    $local = $Instant.ToOffset([TimeSpan]::FromHours(3))
    $today = $local.ToString('yyyy-MM-dd',[Globalization.CultureInfo]::InvariantCulture)
    return @($slots.Keys | Where-Object { $_ -gt $today -or ($_ -eq $today -and $local.Hour -lt 18) })
}

function Test-Pristine($Entry,[string]$Id,[string]$Hash) {
    if ($Entry.publication_id -cne $Id -or $Entry.provider_payload_sha256 -cne $Hash -or
        $Entry.state -cne 'pending' -or $Entry.provider_effect -cne 'impossible') { return $false }
    $fields = @('intent_id','dispatch_mode','workflow_run_id','workflow_run_attempt','github_sha',
        'github_workflow_sha','attempted_at_utc','published_at_utc','message_id','message_url',
        'actual_chat_id','actual_chat_username','bot_id','bot_username','last_error')
    foreach ($name in $fields) {
        $p = $Entry.PSObject.Properties[$name]
        if ($null -eq $p -or $null -ne $p.Value) { return $false }
    }
    foreach ($p in $Entry.PSObject.Properties) {
        if ($p.Name -notin @('publication_id','provider_payload_sha256','state','provider_effect') -and $null -ne $p.Value) { return $false }
    }
    return $true
}

function Invoke-CheckedGh([string[]]$Arguments) {
    if (-not (Test-Path -LiteralPath $gh -PathType Leaf)) { throw 'Approved GitHub CLI missing' }
    $result = & $gh @Arguments 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'GitHub CLI unsuccessful; outcome not established' }
    return ($result -join [Environment]::NewLine)
}

function Get-GitHubFile([string]$Path,[string]$Ref) {
    $api = 'repos/{0}/contents/{1}?ref={2}' -f $repo,$Path,$Ref
    $r = Invoke-CheckedGh @('api',$api) | ConvertFrom-Json
    if ($r.encoding -cne 'base64' -or -not $r.content -or $r.sha -cnotmatch '^[0-9a-f]{40}$') { throw 'Invalid GitHub content response' }
    [pscustomobject]@{ Blob = [string]$r.sha; Text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($r.content -replace '\s',''))) }
}

function Get-MainSha {
    $sha = (Invoke-CheckedGh @('api',"repos/$repo/commits/main",'--jq','.sha')).Trim()
    if ($sha -cnotmatch '^[0-9a-f]{40}$') { throw 'Invalid main SHA' }
    return $sha
}

function Assert-Owner {
    if ((Invoke-CheckedGh @('api','user','--jq','.login')).Trim() -cne 'FedorMilovanov') { throw 'Wrong GitHub actor' }
}

function Normalize-Text([string]$Text) {
    return $Text.TrimStart([char]0xFEFF).Replace(([string][char]13 + [char]10),[string][char]10).Replace([string][char]13,[string][char]10)
}

function Assert-Source([string]$Main) {
    $remote = Get-GitHubFile 'scripts/Invoke-LordchristQuizBackupClock.ps1' $Main
    if ((Normalize-Text ([IO.File]::ReadAllText($source))) -cne (Normalize-Text $remote.Text)) { throw 'Backup script differs from current main' }
}

function Resolve-ReleaseBinding([string]$ReleaseId,[string]$V2ReleaseDigest = $v2AuthorizedDigest) {
    if ($ReleaseId -ceq "$series-v1") {
        return [pscustomobject]@{
            RuntimePath = "content/telegram/lordchrist/quiz/$series-runtime.json"
            RuntimeBlob = 'c736f8dc5dca5d7a5370f62c1774f8bf8eac7266'
            ReleaseDigest = 'sha256:e60afbf28e470f22090ac3f065cd0e98b99a5d6d56339b52ccdc66081e1bc0df'
            CandidateDigest = $null
        }
    }
    if ($ReleaseId -ceq "$series-v2") {
        if ($V2ReleaseDigest -cnotmatch '^sha256:[0-9a-f]{64}    $slot = Get-QuizSlot $Instant
    if ($null -eq $slot) { Write-Output 'NO_DUE'; return }
    Assert-Owner
    $main = Get-MainSha
    if ($Execute) { Assert-Source $main }
    $wf = Get-GitHubFile ".github/workflows/$workflow" $main
    if ($wf.Blob -cne 'be071b4a79a3ab58d71a7b33d6bfd2e7d5f3b3e0') {
        throw 'Reviewed workflow changed; re-certify clock'
    }
    $snapshot = Get-GitHubFile $ledgerPath 'state/lordchrist-telegram'
    $ledger = $snapshot.Text | ConvertFrom-Json
    $binding = Resolve-ReleaseBinding ([string]$ledger.release_id)
    $release = Get-GitHubFile $binding.RuntimePath $main
    if ($release.Blob -cne $binding.RuntimeBlob) { throw 'Reviewed runtime blob changed; re-certify clock' }
    $runtime = $release.Text | ConvertFrom-Json
    if ($runtime.release_authorized -ne $true -or $runtime.release_id -cne $ledger.release_id -or
        $runtime.channel_username -cne '@lordchrist' -or $runtime.chat_id -ne -1001295216957 -or
        $runtime.bot_id -ne 8716602202) { throw 'Runtime target or authority mismatch' }
    if ($binding.CandidateDigest -and
        ($runtime.reviewed_candidate_sha256 -cne $binding.CandidateDigest -or
         -not $runtime.reviewed_by -or -not $runtime.reviewed_at)) {
        throw 'V2 exact candidate review binding mismatch'
    }
    $items = @($runtime.items | Where-Object { $_.publication_id -ceq $slot.Id })
    if ($items.Count -ne 1 -or [DateTimeOffset]$items[0].scheduled_at -ne $slot.Due) { throw 'Exact due slot mismatch' }
    if ($ledger.release_digest -cne $binding.ReleaseDigest -or
        $ledger.channel_username -cne $runtime.channel_username -or
        $ledger.project_key -cne $runtime.project_key -or $ledger.profile_sha256 -cne $runtime.profile_sha256) { throw 'Protected release mismatch' }
    $entry = $ledger.entries.PSObject.Properties[$slot.Id]
    if ($null -eq $entry -or $null -eq $entry.Value) { throw 'Missing exact ledger entry' }
    if (-not (Test-Pristine $entry.Value $slot.Id $items[0].payload.provider_payload_sha256)) { Write-Output 'NO_DISPATCH'; return }
    if (-not $Execute) { Write-Output "WOULD_DISPATCH $($slot.Id)"; return }
    $runs = Invoke-CheckedGh @('run','list','--repo',$repo,'--workflow',$workflow,'--limit','50','--json','status,createdAt') | ConvertFrom-Json
    if (@($runs | Where-Object { $_.status -cne 'completed' -and [DateTimeOffset]$_.createdAt -ge $slot.Due }).Count -gt 0) {
        Write-Output 'ACTIVE_DUE_RUN'; return
    }
    $fresh = Get-QuizSlot ([DateTimeOffset]::UtcNow)
    if ($null -eq $fresh -or $fresh.Id -cne $slot.Id -or (Get-MainSha) -cne $main -or
        (Get-GitHubFile $ledgerPath 'state/lordchrist-telegram').Blob -cne $snapshot.Blob) { throw 'Due slot, main or ledger advanced' }
    $confirm = 'PUBLISH-SLOT:@lordchrist:{0}:{1}' -f $series,$slot.Id
    Invoke-CheckedGh @('workflow','run',$workflow,'--repo',$repo,'--ref','main',
        '-f','operation=publish-exact-slot','-f',"publication_id=$($slot.Id)",'-f',"confirm=$confirm") | Out-Null
    Write-Output "DISPATCH_REQUESTED $($slot.Id); delivery NOT verified"
}

function Test-TaskStartBoundary([string]$Actual,[string]$Day) {
    try {
        $actualInstant = [DateTimeOffset]::Parse($Actual).ToUniversalTime()
        $expectedInstant = [DateTimeOffset]::Parse($Day + 'T13:15:00+03:00').ToUniversalTime()
        return $actualInstant -eq $expectedInstant
    }
    catch {
        return $false
    }
}

function Confirm-Task([string]$Day,[string]$Target,[string]$Owner) {
    $task = Get-ScheduledTask -TaskName "$prefix$Day" -ErrorAction Stop
    $argsExpected = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode Dispatch' -f $Target
    if ($task.State -eq 'Disabled' -or $task.State -eq 'Running' -or @($task.Actions).Count -ne 1 -or $task.Actions[0].Execute -cne $pwsh -or
        $task.Actions[0].Arguments -cne $argsExpected -or ($task.Principal.UserId -ine $Owner -and $task.Principal.UserId -ine $env:USERNAME) -or
        $task.Principal.LogonType -ne 'Interactive' -or $task.Settings.WakeToRun -ne $true -or @($task.Triggers).Count -ne 1 -or
        -not (Test-TaskStartBoundary $task.Triggers[0].StartBoundary $Day) -or
        $task.Triggers[0].Repetition.Interval -cne 'PT45M' -or $task.Triggers[0].Repetition.Duration -cne 'PT4H35M') {
        throw "Task readback failed: $Day"
    }
    Write-Output "VERIFIED $prefix$Day; trigger only"
}

function Invoke-Clock {
    if ($ProbeAt -and $Mode -cne 'Probe') { throw 'Simulated clock allowed only in Probe mode' }
    if ($Mode -eq 'Dispatch') { Invoke-Slot ([DateTimeOffset]::UtcNow) -Execute; return }
    if ($Mode -eq 'Probe') {
        if (-not $ProbeAt -or $ProbeAt -cnotmatch '^2026-12-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+03:00$') { throw 'Explicit Moscow timestamp required' }
        Invoke-Slot ([DateTimeOffset]::Parse($ProbeAt)); return
    }
    $days = @(Get-InstallDays ([DateTimeOffset]::UtcNow))
    if ($Mode -eq 'Plan') {
        foreach ($day in $days) { Write-Output "PLAN $prefix$day 13:15 through 17:45 Moscow every 45 minutes" }
        return
    }
    if ($days.Count -eq 0 -or (Get-TimeZone).Id -cne 'Russian Standard Time' -or -not (Test-Path -LiteralPath $pwsh -PathType Leaf)) { throw 'Future dates and Moscow Windows PowerShell 7 required' }
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    if ($owner -notmatch '(?i)\\fedor$') { throw 'Approved local owner required' }
    Assert-Owner
    $main = Get-MainSha
    Assert-Source $main
    $dir = Join-Path $env:LOCALAPPDATA 'LordchristQuizBackupClock'
    $target = Join-Path $dir 'Invoke-LordchristQuizBackupClock.ps1'
    $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    if ($Mode -eq 'Verify') {
        if (-not (Test-Path -LiteralPath $target -PathType Leaf) -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $hash) { throw 'Installed script hash mismatch' }
        foreach ($day in $days) { Confirm-Task $day $target $owner }
        return
    }
    foreach ($day in $days) {
        $existing = Get-ScheduledTask -TaskName "$prefix$day" -ErrorAction SilentlyContinue
        if ($existing) {
            if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw "Existing task $day has no installed source; reconcile manually" }
            Confirm-Task $day $target $owner
            continue
        }
        if ((Invoke-Slot ([DateTimeOffset]::Parse($day + 'T13:15:00+03:00'))) -cne "WOULD_DISPATCH $($slots[$day])") { throw "Future probe failed: $day" }
    }
    if ((Get-MainSha) -cne $main) { throw 'Main advanced during installation preflight' }
    if (-not (Test-Path -LiteralPath $target)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $target
    }
    else {
        $installedHash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        if ($installedHash -cne $hash) {
            if ($ExpectedPreviousScriptSha256 -cnotmatch '^[0-9a-f]{64}$' -or
                $installedHash -cne $ExpectedPreviousScriptSha256) {
                throw 'Installed script differs; supply its exact previous SHA256 to update'
            }
            $temporaryTarget = "$target.$([guid]::NewGuid().ToString('N')).tmp"
            try {
                Copy-Item -LiteralPath $source -Destination $temporaryTarget
                if ((Get-FileHash -LiteralPath $temporaryTarget -Algorithm SHA256).Hash -cne $hash) {
                    throw 'Temporary installed script hash mismatch'
                }
                Move-Item -LiteralPath $temporaryTarget -Destination $target -Force
            }
            finally {
                if (Test-Path -LiteralPath $temporaryTarget) {
                    Remove-Item -LiteralPath $temporaryTarget -Force
                }
            }
        }
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $hash) { throw 'Installed script differs; reconcile' }
    $arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode Dispatch' -f $target
    $action = New-ScheduledTaskAction -Execute $pwsh -Argument $arguments -WorkingDirectory $dir
    $principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    foreach ($day in $days) {
        $existing = Get-ScheduledTask -TaskName "$prefix$day" -ErrorAction SilentlyContinue
        if ($existing) {
            Confirm-Task $day $target $owner
            continue
        }
        $at = [datetime]::ParseExact($day + 'T13:15:00','yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture)
        $trigger = New-ScheduledTaskTrigger -Once -At $at -RepetitionInterval (New-TimeSpan -Minutes 45) -RepetitionDuration (New-TimeSpan -Minutes 275)
        Register-ScheduledTask -TaskName "$prefix$day" -Action $action -Principal $principal -Settings $settings -Trigger $trigger -Description 'Exact authorized Series 04 v1 slot; canonical GitHub writer' -ErrorAction Stop | Out-Null
        Confirm-Task $day $target $owner
    }
}
if ($MyInvocation.InvocationName -ne '.') { Invoke-Clock }
) {
            throw 'Series 04 V2 remains blocked until separately pinned owner authorization'
        }
        return [pscustomobject]@{
            RuntimePath = $v2RuntimePath
            RuntimeBlob = $v2RuntimeBlob
            ReleaseDigest = $V2ReleaseDigest
            CandidateDigest = $v2CandidateDigest
        }
    }
    throw "Unrecognized protected Series 04 release identity: $ReleaseId"
}

function Invoke-Slot([DateTimeOffset]$Instant,[switch]$Execute) {
    $slot = Get-QuizSlot $Instant
    if ($null -eq $slot) { Write-Output 'NO_DUE'; return }
    Assert-Owner
    $main = Get-MainSha
    if ($Execute) { Assert-Source $main }
    $wf = Get-GitHubFile ".github/workflows/$workflow" $main
    $release = Get-GitHubFile "content/telegram/lordchrist/quiz/$series-runtime.json" $main
    if ($wf.Blob -cne 'be071b4a79a3ab58d71a7b33d6bfd2e7d5f3b3e0' -or $release.Blob -cne 'c736f8dc5dca5d7a5370f62c1774f8bf8eac7266') {
        throw 'Reviewed workflow or release changed; re-certify clock'
    }
    $runtime = $release.Text | ConvertFrom-Json
    if ($runtime.release_authorized -ne $true -or $runtime.release_id -cne "$series-v1" -or
        $runtime.channel_username -cne '@lordchrist' -or $runtime.chat_id -ne -1001295216957 -or
        $runtime.bot_id -ne 8716602202) { throw 'Runtime target or authority mismatch' }
    $items = @($runtime.items | Where-Object { $_.publication_id -ceq $slot.Id })
    if ($items.Count -ne 1 -or [DateTimeOffset]$items[0].scheduled_at -ne $slot.Due) { throw 'Exact due slot mismatch' }
    $snapshot = Get-GitHubFile $ledgerPath 'state/lordchrist-telegram'
    $ledger = $snapshot.Text | ConvertFrom-Json
    if ($ledger.release_id -cne "$series-v1" -or
        $ledger.release_digest -cne 'sha256:e60afbf28e470f22090ac3f065cd0e98b99a5d6d56339b52ccdc66081e1bc0df' -or
        $ledger.channel_username -cne $runtime.channel_username -or
        $ledger.project_key -cne $runtime.project_key -or $ledger.profile_sha256 -cne $runtime.profile_sha256) { throw 'Protected release mismatch' }
    $entry = $ledger.entries.PSObject.Properties[$slot.Id]
    if ($null -eq $entry -or $null -eq $entry.Value) { throw 'Missing exact ledger entry' }
    if (-not (Test-Pristine $entry.Value $slot.Id $items[0].payload.provider_payload_sha256)) { Write-Output 'NO_DISPATCH'; return }
    if (-not $Execute) { Write-Output "WOULD_DISPATCH $($slot.Id)"; return }
    $runs = Invoke-CheckedGh @('run','list','--repo',$repo,'--workflow',$workflow,'--limit','50','--json','status,createdAt') | ConvertFrom-Json
    if (@($runs | Where-Object { $_.status -cne 'completed' -and [DateTimeOffset]$_.createdAt -ge $slot.Due }).Count -gt 0) {
        Write-Output 'ACTIVE_DUE_RUN'; return
    }
    $fresh = Get-QuizSlot ([DateTimeOffset]::UtcNow)
    if ($null -eq $fresh -or $fresh.Id -cne $slot.Id -or (Get-MainSha) -cne $main -or
        (Get-GitHubFile $ledgerPath 'state/lordchrist-telegram').Blob -cne $snapshot.Blob) { throw 'Due slot, main or ledger advanced' }
    $confirm = 'PUBLISH-SLOT:@lordchrist:{0}:{1}' -f $series,$slot.Id
    Invoke-CheckedGh @('workflow','run',$workflow,'--repo',$repo,'--ref','main',
        '-f','operation=publish-exact-slot','-f',"publication_id=$($slot.Id)",'-f',"confirm=$confirm") | Out-Null
    Write-Output "DISPATCH_REQUESTED $($slot.Id); delivery NOT verified"
}

function Test-TaskStartBoundary([string]$Actual,[string]$Day) {
    try {
        $actualInstant = [DateTimeOffset]::Parse($Actual).ToUniversalTime()
        $expectedInstant = [DateTimeOffset]::Parse($Day + 'T13:15:00+03:00').ToUniversalTime()
        return $actualInstant -eq $expectedInstant
    }
    catch {
        return $false
    }
}

function Confirm-Task([string]$Day,[string]$Target,[string]$Owner) {
    $task = Get-ScheduledTask -TaskName "$prefix$Day" -ErrorAction Stop
    $argsExpected = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode Dispatch' -f $Target
    if ($task.State -eq 'Disabled' -or @($task.Actions).Count -ne 1 -or $task.Actions[0].Execute -cne $pwsh -or
        $task.Actions[0].Arguments -cne $argsExpected -or ($task.Principal.UserId -ine $Owner -and $task.Principal.UserId -ine $env:USERNAME) -or
        $task.Principal.LogonType -ne 'Interactive' -or $task.Settings.WakeToRun -ne $true -or @($task.Triggers).Count -ne 1 -or
        -not (Test-TaskStartBoundary $task.Triggers[0].StartBoundary $Day) -or
        $task.Triggers[0].Repetition.Interval -cne 'PT45M' -or $task.Triggers[0].Repetition.Duration -cne 'PT4H35M') {
        throw "Task readback failed: $Day"
    }
    Write-Output "VERIFIED $prefix$Day; trigger only"
}

function Invoke-Clock {
    if ($ProbeAt -and $Mode -cne 'Probe') { throw 'Simulated clock allowed only in Probe mode' }
    if ($Mode -eq 'Dispatch') { Invoke-Slot ([DateTimeOffset]::UtcNow) -Execute; return }
    if ($Mode -eq 'Probe') {
        if (-not $ProbeAt -or $ProbeAt -cnotmatch '^2026-12-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+03:00$') { throw 'Explicit Moscow timestamp required' }
        Invoke-Slot ([DateTimeOffset]::Parse($ProbeAt)); return
    }
    $days = @(Get-InstallDays ([DateTimeOffset]::UtcNow))
    if ($Mode -eq 'Plan') {
        foreach ($day in $days) { Write-Output "PLAN $prefix$day 13:15 through 17:45 Moscow every 45 minutes" }
        return
    }
    if ($days.Count -eq 0 -or (Get-TimeZone).Id -cne 'Russian Standard Time' -or -not (Test-Path -LiteralPath $pwsh -PathType Leaf)) { throw 'Future dates and Moscow Windows PowerShell 7 required' }
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    if ($owner -notmatch '(?i)\\fedor$') { throw 'Approved local owner required' }
    Assert-Owner
    $main = Get-MainSha
    Assert-Source $main
    $dir = Join-Path $env:LOCALAPPDATA 'LordchristQuizBackupClock'
    $target = Join-Path $dir 'Invoke-LordchristQuizBackupClock.ps1'
    $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    if ($Mode -eq 'Verify') {
        if (-not (Test-Path -LiteralPath $target -PathType Leaf) -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $hash) { throw 'Installed script hash mismatch' }
        foreach ($day in $days) { Confirm-Task $day $target $owner }
        return
    }
    foreach ($day in $days) {
        $existing = Get-ScheduledTask -TaskName "$prefix$day" -ErrorAction SilentlyContinue
        if ($existing) {
            if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw "Existing task $day has no installed source; reconcile manually" }
            Confirm-Task $day $target $owner
            continue
        }
        if ((Invoke-Slot ([DateTimeOffset]::Parse($day + 'T13:15:00+03:00'))) -cne "WOULD_DISPATCH $($slots[$day])") { throw "Future probe failed: $day" }
    }
    if ((Get-MainSha) -cne $main) { throw 'Main advanced during installation preflight' }
    if (-not (Test-Path -LiteralPath $target)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $target
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -cne $hash) { throw 'Installed script differs; reconcile' }
    $arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode Dispatch' -f $target
    $action = New-ScheduledTaskAction -Execute $pwsh -Argument $arguments -WorkingDirectory $dir
    $principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    foreach ($day in $days) {
        $existing = Get-ScheduledTask -TaskName "$prefix$day" -ErrorAction SilentlyContinue
        if ($existing) {
            Confirm-Task $day $target $owner
            continue
        }
        $at = [datetime]::ParseExact($day + 'T13:15:00','yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture)
        $trigger = New-ScheduledTaskTrigger -Once -At $at -RepetitionInterval (New-TimeSpan -Minutes 45) -RepetitionDuration (New-TimeSpan -Minutes 275)
        Register-ScheduledTask -TaskName "$prefix$day" -Action $action -Principal $principal -Settings $settings -Trigger $trigger -Description 'Exact authorized Series 04 v1 slot; canonical GitHub writer' -ErrorAction Stop | Out-Null
        Confirm-Task $day $target $owner
    }
}
if ($MyInvocation.InvocationName -ne '.') { Invoke-Clock }
