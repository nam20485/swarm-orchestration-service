#!/usr/bin/env pwsh
#requires -Version 7.0
<#
.SYNOPSIS
    Pester 5 tests for scripts/freeze-acp-client.ps1.

.DESCRIPTION
    The freeze script builds the dispatch-owned opencode bundle from
    acp-client/pin.json. These tests drive it against a throwaway fixture
    (a fake "binary" and a fake client directory) so they never need the real
    275 MB binary: the pinned hash must be enforced, -Verify must catch a
    tampered bundle, and a re-run must converge an existing bundle.
#>

BeforeAll {
    $script:ScriptPath = Join-Path $PSScriptRoot '..' 'scripts' 'freeze-acp-client.ps1'
}

Describe 'freeze-acp-client.ps1' {
    BeforeAll {
        $script:FixtureRoot = Join-Path ([IO.Path]::GetTempPath()) ("freeze-acp-client-" + [guid]::NewGuid().ToString('N'))
        $script:ClientDir = Join-Path $script:FixtureRoot 'client'
        $script:BundleRoot = Join-Path $script:FixtureRoot 'bundle'
        $script:SourceBin = Join-Path $script:FixtureRoot 'fake-opencode'

        New-Item -ItemType Directory -Force -Path (Join-Path $script:ClientDir 'config' 'commands') | Out-Null
        Set-Content -LiteralPath (Join-Path $script:ClientDir 'config' 'opencode.json') -Value '{"$schema":"x","model":"p/m"}' -Encoding utf8NoBOM
        Set-Content -LiteralPath (Join-Path $script:ClientDir 'config' 'commands' 'a-command.md') -Value '---' -Encoding utf8NoBOM
        Set-Content -LiteralPath $script:SourceBin -Value 'fake binary v9.9.9' -Encoding utf8NoBOM -NoNewline

        $script:Hash = (Get-FileHash -LiteralPath $script:SourceBin -Algorithm SHA256).Hash.ToLowerInvariant()
        $script:PinPath = Join-Path $script:ClientDir 'pin.json'
        $script:PinBody = @{ opencode_version = '9.9.9'; binary_sha256 = $script:Hash } | ConvertTo-Json
        Set-Content -LiteralPath $script:PinPath -Value $script:PinBody -Encoding utf8NoBOM

        $script:Bundle = Join-Path $script:BundleRoot '9.9.9'
        $script:Common = @{ ClientDir = $script:ClientDir; DestinationRoot = $script:BundleRoot }
    }

    AfterAll {
        Remove-Item -LiteralPath $script:FixtureRoot -Recurse -Force -ErrorAction SilentlyContinue
    }

    It 'freezes a binary whose hash matches the pin under the versioned bundle directory' {
        $output = & $script:ScriptPath @Common -SourceBin $script:SourceBin 6>&1

        $bundleBin = Join-Path $script:Bundle 'bin' 'opencode'
        $bundleBin | Should -Exist
        (Get-FileHash -LiteralPath $bundleBin -Algorithm SHA256).Hash.ToLowerInvariant() | Should -Be $script:Hash
        (Join-Path $script:Bundle 'config' 'opencode.json') | Should -Exist
        (Join-Path $script:Bundle 'config' 'commands' 'a-command.md') | Should -Exist
        $manifest = Get-Content -LiteralPath (Join-Path $script:Bundle 'manifest.json') -Raw | ConvertFrom-Json -AsHashtable
        $manifest['opencode_version'] | Should -Be '9.9.9'
        $manifest['binary_sha256'] | Should -Be $script:Hash
        $manifest['source_bin'] | Should -Be $script:SourceBin
        $manifest['files']['config/opencode.json'] | Should -Be (Get-FileHash -LiteralPath (Join-Path $script:ClientDir 'config' 'opencode.json') -Algorithm SHA256).Hash.ToLowerInvariant()
        ($output | Out-String) | Should -BeLike '*9.9.9*'
    }

    It 'refuses to freeze a binary whose hash differs from the pin' {
        $other = Join-Path $script:FixtureRoot 'other-opencode'
        Set-Content -LiteralPath $other -Value 'a different build' -Encoding utf8NoBOM -NoNewline

        { & $script:ScriptPath @Common -SourceBin $other } | Should -Throw -ExpectedMessage '*does not match pin.json*'
        $other | Should -Exist
    }

    It 'refuses a pin that is not a version plus a 64-hex sha256' {
        try {
            Set-Content -LiteralPath $script:PinPath -Value '{"opencode_version":"9.9.9","binary_sha256":"not-a-hash"}' -Encoding utf8NoBOM

            { & $script:ScriptPath @Common -SourceBin $script:SourceBin } | Should -Throw -ExpectedMessage '*64-hex binary_sha256*'
        }
        finally {
            Set-Content -LiteralPath $script:PinPath -Value $script:PinBody -Encoding utf8NoBOM
        }
    }

    It '-Verify passes once the bundle matches the pin and the sources' {
        $output = & $script:ScriptPath @Common -Verify 6>&1

        ($output | Out-String) | Should -BeLike '*verified*'
    }

    It '-Verify fails when the frozen binary was modified' {
        $bundleBin = Join-Path $script:Bundle 'bin' 'opencode'
        $bytes = [IO.File]::ReadAllBytes($bundleBin)
        try {
            [IO.File]::AppendAllText($bundleBin, 'x')

            { & $script:ScriptPath @Common -Verify } | Should -Throw -ExpectedMessage '*binary sha256*'
        }
        finally {
            [IO.File]::WriteAllBytes($bundleBin, $bytes)
        }
    }

    It '-Verify fails when the bundle config drifted from the sources or carries an extra file' {
        $extra = Join-Path $script:Bundle 'config' 'commands' 'smuggled.md'
        Set-Content -LiteralPath $extra -Value 'extra' -Encoding utf8NoBOM
        try {
            { & $script:ScriptPath @Common -Verify } | Should -Throw -ExpectedMessage "*config/commands/smuggled.md is not in*"
        }
        finally {
            Remove-Item -LiteralPath $extra -Force
        }

        $inBundle = Join-Path $script:Bundle 'config' 'opencode.json'
        Set-Content -LiteralPath $inBundle -Value '{"model":"other/m"}' -Encoding utf8NoBOM
        try {
            { & $script:ScriptPath @Common -Verify } | Should -Throw -ExpectedMessage '*config/opencode.json differs from*'
        }
        finally {
            Copy-Item -LiteralPath (Join-Path $script:ClientDir 'config' 'opencode.json') -Destination $inBundle -Force
        }
    }

    It '-Verify fails when no bundle exists yet' {
        $missingRoot = Join-Path $script:FixtureRoot 'nothing-here'

        { & $script:ScriptPath @Common -DestinationRoot $missingRoot -Verify } | Should -Throw -ExpectedMessage '*not found*'
    }

    It 'converges an existing bundle onto the pin and the current sources' {
        $bundleBin = Join-Path $script:Bundle 'bin' 'opencode'
        Set-Content -LiteralPath $bundleBin -Value 'stale build' -Encoding utf8NoBOM -NoNewline
        $sourceCfg = Join-Path $script:ClientDir 'config' 'opencode.json'
        Set-Content -LiteralPath $sourceCfg -Value '{"$schema":"x","model":"p/m2"}' -Encoding utf8NoBOM

        & $script:ScriptPath @Common -SourceBin $script:SourceBin 6>&1 | Out-Null

        (Get-FileHash -LiteralPath $bundleBin -Algorithm SHA256).Hash.ToLowerInvariant() | Should -Be $script:Hash
        # the config file was refreshed from the edited source (byte-identical copy)
        (Get-FileHash -LiteralPath (Join-Path $script:Bundle 'config' 'opencode.json') -Algorithm SHA256).Hash | Should -Be (Get-FileHash -LiteralPath $sourceCfg -Algorithm SHA256).Hash
        # and the converged bundle verifies clean
        { & $script:ScriptPath @Common -Verify } | Should -Not -Throw
    }
}
