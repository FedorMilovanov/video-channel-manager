Describe 'Series 04 backup clock' {
    BeforeAll {
        $clock = Join-Path (Join-Path $PSScriptRoot '../..') 'scripts/Invoke-LordchristQuizBackupClock.ps1'
        . $clock

        if (-not ('VcmTestScheduledTaskState' -as [type])) {
            Add-Type -TypeDefinition @'
public enum VcmTestScheduledTaskState
{
    Unknown = 0,
    Disabled = 1,
    Queued = 2,
    Ready = 3,
    Running = 4
}
'@
        }

        $script:taskFixture = $null
        $script:capturedTaskName = $null
        function Get-ScheduledTask {
            [CmdletBinding()]
            param([string]$TaskName)
            $script:capturedTaskName = $TaskName
            return $script:taskFixture
        }

        function New-TestScheduledTask([string]$Target) {
            $expectedArguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode Dispatch' -f $Target
            [pscustomobject]@{
                State = [VcmTestScheduledTaskState]::Ready
                Actions = @([pscustomobject]@{ Execute = $pwsh; Arguments = $expectedArguments })
                Principal = [pscustomobject]@{ UserId = 'Fedor'; LogonType = 'Interactive' }
                Settings = [pscustomobject]@{ WakeToRun = $true }
                Triggers = @(
                    [pscustomobject]@{
                        StartBoundary = '2026-12-13T10:15:00Z'
                        Repetition = [pscustomobject]@{ Interval = 'PT45M'; Duration = 'PT4H35M' }
                    }
                )
            }
        }
    }
    It 'rejects expired, unapproved, early and late slots' {
        Get-QuizSlot ([DateTimeOffset]'2026-12-11T13:15:00+03:00') | Should -BeNullOrEmpty
        Get-QuizSlot ([DateTimeOffset]'2026-12-14T13:15:00+03:00') | Should -BeNullOrEmpty
        Get-QuizSlot ([DateTimeOffset]'2026-12-13T12:59:59+03:00') | Should -BeNullOrEmpty
        Get-QuizSlot ([DateTimeOffset]'2026-12-13T18:00:00+03:00') | Should -BeNullOrEmpty
    }
    It 'includes today only before the final dispatch window closes and remains resumable' {
        (Get-InstallDays ([DateTimeOffset]'2026-12-13T12:59:00+03:00')) | Should -Be @('2026-12-13','2026-12-15')
        (Get-InstallDays ([DateTimeOffset]'2026-12-13T18:00:00+03:00')) | Should -Be @('2026-12-15')
        (Get-InstallDays ([DateTimeOffset]'2026-12-14T13:15:00+03:00')) | Should -Be @('2026-12-15')
    }
    It 'compares task scheduler UTC and explicit Moscow offsets as the same instant' {
        Test-TaskStartBoundary '2026-12-13T10:15:00Z' '2026-12-13' | Should -BeTrue
        Test-TaskStartBoundary '2026-12-13T13:15:00+03:00' '2026-12-13' | Should -BeTrue
        Test-TaskStartBoundary '2026-12-13T13:15:00+02:00' '2026-12-13' | Should -BeFalse
        Test-TaskStartBoundary 'not-a-time' '2026-12-13' | Should -BeFalse
    }
    It 'binds each reviewed future slot and normalizes UTC' {
        (Get-QuizSlot ([DateTimeOffset]'2026-12-13T10:15:00Z')).Id | Should -BeExactly 'lordchrist-quiz-s04-faith-and-works'
        (Get-QuizSlot ([DateTimeOffset]'2026-12-15T17:45:00+03:00')).Id | Should -BeExactly 'lordchrist-quiz-s04-adam-christ'
    }
    It 'requires pristine state and rejects dispatch evidence' {
        $record = [ordered]@{publication_id='quiz';provider_payload_sha256='sha256:fixture';state='pending';provider_effect='impossible'}
        foreach ($name in @('intent_id','dispatch_mode','workflow_run_id','workflow_run_attempt','github_sha',
            'github_workflow_sha','attempted_at_utc','published_at_utc','message_id','message_url',
            'actual_chat_id','actual_chat_username','bot_id','bot_username','last_error')) { $record[$name] = $null }
        $entry = [pscustomobject]$record
        Test-Pristine $entry 'quiz' 'sha256:fixture' | Should -BeTrue
        Test-Pristine $entry 'quiz' 'sha256:other' | Should -BeFalse
        $entry.intent_id = 'unresolved'
        Test-Pristine $entry 'quiz' 'sha256:fixture' | Should -BeFalse
        $entry.intent_id = $null
        $entry.state = 'skipped'
        Test-Pristine $entry 'quiz' 'sha256:fixture' | Should -BeFalse
        $entry.state = 'pending'
        $entry.PSObject.Properties.Remove('message_id')
        Test-Pristine $entry 'quiz' 'sha256:fixture' | Should -BeFalse
    }
    It 'keeps v1 exact and blocks V2 until a separate owner digest is pinned' {
        $v1 = Resolve-ReleaseBinding 'lordchrist-quiz-series-04-v1'
        $v1.RuntimeBlob | Should -BeExactly 'c736f8dc5dca5d7a5370f62c1774f8bf8eac7266'
        $v1.ReleaseDigest | Should -BeExactly 'sha256:e60afbf28e470f22090ac3f065cd0e98b99a5d6d56339b52ccdc66081e1bc0df'
        { Resolve-ReleaseBinding 'lordchrist-quiz-series-04-v2' } | Should -Throw '*separately pinned owner authorization*'
        $digest = 'sha256:' + ('a' * 64)
        $v2 = Resolve-ReleaseBinding 'lordchrist-quiz-series-04-v2' $digest
        $v2.RuntimeBlob | Should -BeExactly '0bbd6a2cbe0ef770849f8e82eae68c3e1725d0e7'
        $v2.ReleaseDigest | Should -BeExactly $digest
        $v2.CandidateDigest | Should -BeExactly 'sha256:294352fae2d7e263ed36a2c15d533780fad6c2ae421fecb9083e4f7f261714e5'
        { Resolve-ReleaseBinding 'unknown-release' } | Should -Throw '*Unrecognized protected Series 04 release identity*'
    }
    It 'replaces only the exact prior script and uses canonical SHA256 comparisons' {
        $old = Join-Path $TestDrive 'installed-clock.ps1'
        $new = Join-Path $TestDrive 'candidate-clock.ps1'
        [IO.File]::WriteAllText($old, 'original')
        [IO.File]::WriteAllText($new, 'replacement')
        $previousHash = Get-ClockFileSha256 $old
        $candidateHash = Get-ClockFileSha256 $new
        $previousHash | Should -MatchExactly '^[0-9a-f]{64}$'
        { Update-InstalledClockScript $new $old ('0' * 64) } | Should -Throw '*exact previous SHA256*'
        (Get-ClockFileSha256 $old) | Should -BeExactly $previousHash
        Update-InstalledClockScript $new $old $previousHash
        (Get-ClockFileSha256 $old) | Should -BeExactly $candidateHash
        Update-InstalledClockScript $new $old $previousHash
        (Get-ClockFileSha256 $old) | Should -BeExactly $candidateHash
        @(Get-ChildItem -LiteralPath $TestDrive -Filter '*.tmp').Count | Should -Be 0
        @(Get-ChildItem -LiteralPath $TestDrive -Filter '*.previous').Count | Should -Be 0
    }
    It 'forbids forged time in dispatch before contacting GitHub' {
        { & $clock -Mode Dispatch -ProbeAt '2026-12-13T13:15:00+03:00' } | Should -Throw '*Simulated clock*'
    }
    It 'accepts only a Ready Task Scheduler state and reads the exact task name' {
        $target = Join-Path $TestDrive 'installed clock.ps1'
        $script:taskFixture = New-TestScheduledTask $target
        $script:capturedTaskName = $null

        Confirm-Task '2026-12-13' $target 'Fedor' | Should -BeExactly 'VERIFIED Lordchrist-Quiz-S04-2026-12-13; trigger only'
        $script:capturedTaskName | Should -BeExactly 'Lordchrist-Quiz-S04-2026-12-13'
    }
    It 'rejects Disabled, Queued, Running and Unknown scheduler states' {
        $target = Join-Path $TestDrive 'installed clock.ps1'
        foreach ($stateName in @('Disabled', 'Queued', 'Running', 'Unknown')) {
            $script:taskFixture = New-TestScheduledTask $target
            $script:taskFixture.State = [Enum]::Parse([VcmTestScheduledTaskState], $stateName)
            { Confirm-Task '2026-12-13' $target 'Fedor' } | Should -Throw '*Task readback failed: 2026-12-13*'
        }
    }
    It 'rejects drift in every scheduler action, principal, setting and trigger field' {
        $target = Join-Path $TestDrive 'installed clock.ps1'
        $mutations = @(
            { $script:taskFixture.Actions[0].Execute = 'C:\wrong\pwsh.exe' },
            { $script:taskFixture.Actions[0].Arguments = '-NoProfile -File wrong.ps1' },
            { $script:taskFixture.Actions = @($script:taskFixture.Actions[0], $script:taskFixture.Actions[0]) },
            { $script:taskFixture.Principal.UserId = 'AnotherUser' },
            { $script:taskFixture.Principal.LogonType = 'Password' },
            { $script:taskFixture.Settings.WakeToRun = $false },
            { $script:taskFixture.Triggers = @($script:taskFixture.Triggers[0], $script:taskFixture.Triggers[0]) },
            { $script:taskFixture.Triggers[0].StartBoundary = '2026-12-13T10:16:00Z' },
            { $script:taskFixture.Triggers[0].Repetition.Interval = 'PT30M' },
            { $script:taskFixture.Triggers[0].Repetition.Duration = 'PT4H00M' }
        )
        foreach ($mutation in $mutations) {
            $script:taskFixture = New-TestScheduledTask $target
            & $mutation
            { Confirm-Task '2026-12-13' $target 'Fedor' } | Should -Throw '*Task readback failed: 2026-12-13*'
        }
    }
}
