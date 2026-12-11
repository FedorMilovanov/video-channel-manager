Describe 'Series 04 backup clock' {
    BeforeAll {
        $clock = Join-Path (Join-Path $PSScriptRoot '../..') 'scripts/Invoke-LordchristQuizBackupClock.ps1'
        . $clock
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
    It 'forbids forged time in dispatch before contacting GitHub' {
        { & $clock -Mode Dispatch -ProbeAt '2026-12-13T13:15:00+03:00' } | Should -Throw '*Simulated clock*'
    }
}
