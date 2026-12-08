#!/usr/bin/env pwsh

<#
.SYNOPSIS
    Build or verify the frozen (dispatch-owned) ACP client bundle.

.DESCRIPTION
    Dispatched opencode sessions must not share the opencode installation
    with the operator's interactive setup: that binary was replaced twice in
    six weeks by updates (2.1.4 -> 2.3.2 -> 2.4.3), and the 2.3.2 replacement
    changed the subagent tool to always-background
    (docs/plans/opencode-auto-background-research.md). This script creates
    the separate copy (owner direction 2026-12-07):

        <DestinationRoot>/<version>/bin/opencode   byte copy of the pinned binary
        <DestinationRoot>/<version>/config/         mirror of acp-client/config/ — the ONLY
                                                    opencode config directory sessions read
        <DestinationRoot>/<version>/manifest.json   what was frozen, with hashes

    acp-client/pin.json (opencode_version + binary_sha256) is the single
    source of truth: the script refuses to freeze a binary whose SHA-256
    differs, and the receiver (acp_host.resolve_opencode_bin) checks the
    bundle's binary against the same pin before every dispatch. The binary's
    own update check is disabled by the receiver at spawn
    (OPENCODE_DISABLE_AUTOUPDATE=1). A re-run converges an existing bundle
    onto the pin and the current sources (desired state); -Verify checks
    without writing.

.PARAMETER SourceBin
    Path to the opencode binary to freeze. Default: the first `opencode` on
    PATH. Its SHA-256 must equal pin.json's binary_sha256.

.PARAMETER DestinationRoot
    Directory that receives <DestinationRoot>/<version>/.
    Default: ~/.local/share/swarm-orchestration-service/acp

.PARAMETER ClientDir
    Directory holding pin.json and the config/ tree to mirror.
    Default: this repo's acp-client/.

.PARAMETER Verify
    Check an existing bundle — binary hash against the pin, config/ against
    the sources, no extra files — without writing anything.

.EXAMPLE
    ./scripts/freeze-acp-client.ps1

    Freezes the opencode on PATH into
    ~/.local/share/swarm-orchestration-service/acp/<version>.

.EXAMPLE
    ./scripts/freeze-acp-client.ps1 -Verify

    Exit 0 when the bundle matches the pin and this repo's sources.

.NOTES
    Then point the receiver at the bundle: ACP_FROZEN_CLIENT_DIR=<DestinationRoot>/<version>
    in .env, and restart the unit. To upgrade opencode: update pin.json
    (opencode_version + binary_sha256), obtain that exact binary, re-run this
    script, and update ACP_FROZEN_CLIENT_DIR.
#>

[CmdletBinding()]
param(
    [Parameter(HelpMessage = 'Path to the opencode binary to freeze. Default: the first opencode on PATH.')]
    [ValidateNotNullOrEmpty()]
    [string]$SourceBin,

    [Parameter(HelpMessage = 'Directory that receives <DestinationRoot>/<version>/.')]
    [ValidateNotNullOrEmpty()]
    [string]$DestinationRoot = (Join-Path $HOME '.local' 'share' 'swarm-orchestration-service' 'acp'),

    [Parameter(HelpMessage = 'Directory holding pin.json and the config/ tree to mirror.')]
    [ValidateNotNullOrEmpty()]
    [string]$ClientDir = (Join-Path $PSScriptRoot '..' 'acp-client'),

    [Parameter(HelpMessage = 'Check the existing bundle against the pin and the sources without writing.')]
    [switch]$Verify
)

$ErrorActionPreference = 'Stop'

function Get-Sha256 {
    param([Parameter(Mandatory)][string]$Path)
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-RelativeFiles {
    param([Parameter(Mandatory)][string]$Root)
    @(Get-ChildItem -LiteralPath $Root -Recurse -File | ForEach-Object {
        [IO.Path]::GetRelativePath($Root, $_.FullName)
    })
}

Write-Host '=== freeze-acp-client ===' -ForegroundColor Cyan

$pinPath = Join-Path $ClientDir 'pin.json'
if (-not (Test-Path -LiteralPath $pinPath -PathType Leaf)) {
    throw "pin file not found: $pinPath"
}
$pin = Get-Content -LiteralPath $pinPath -Raw | ConvertFrom-Json -AsHashtable
$version = [string]$pin['opencode_version']
$expected = ([string]$pin['binary_sha256']).ToLowerInvariant()
if ($version -notmatch '^\d+\.\d+\.\d+' -or $expected -notmatch '^[0-9a-f]{64}$') {
    throw "pin.json must carry opencode_version (x.y.z) and a 64-hex binary_sha256: $pinPath"
}

$sourceConfig = Join-Path $ClientDir 'config'
if (-not (Test-Path -LiteralPath $sourceConfig -PathType Container)) {
    throw "config directory not found: $sourceConfig"
}
$bundle = Join-Path $DestinationRoot $version
$bundleBin = Join-Path $bundle 'bin' 'opencode'
$bundleConfig = Join-Path $bundle 'config'

if ($Verify) {
    if (-not (Test-Path -LiteralPath $bundleBin -PathType Leaf)) {
        throw "frozen client $version not found at $bundleBin — run ./scripts/freeze-acp-client.ps1 to build it"
    }
}
else {
    if (-not $SourceBin) {
        $SourceBin = (Get-Command opencode -ErrorAction Stop).Source
    }
    $actual = Get-Sha256 $SourceBin
    if ($actual -ne $expected) {
        throw "refusing to freeze ${SourceBin}: sha256 $actual does not match pin.json (opencode $version, sha256 $expected)"
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $bundle 'bin') | Out-Null
    # Stage then move: a session still running the previous bundle binary keeps
    # its inode, and a failed copy never leaves a half-written binary in place.
    $staged = Join-Path $bundle 'bin' 'opencode.new'
    Copy-Item -LiteralPath $SourceBin -Destination $staged -Force
    Move-Item -LiteralPath $staged -Destination $bundleBin -Force
    if (Test-Path -LiteralPath $bundleConfig) {
        Remove-Item -LiteralPath $bundleConfig -Recurse -Force
    }
    Copy-Item -LiteralPath $sourceConfig -Destination $bundleConfig -Recurse
}

# The bundle is verified after every run (build or -Verify): it must equal the
# pin plus exactly the committed sources — nothing more.
$sourceFiles = Get-RelativeFiles $sourceConfig
$problems = @()
$bundleHash = Get-Sha256 $bundleBin
if ($bundleHash -ne $expected) {
    $problems += "binary sha256 $bundleHash != pin $expected"
}
foreach ($relative in (Get-RelativeFiles $bundleConfig)) {
    if ($relative -notin $sourceFiles) {
        $problems += "config/$relative is not in $sourceConfig"
    }
}
foreach ($relative in $sourceFiles) {
    $frozen = Join-Path $bundleConfig $relative
    if (-not (Test-Path -LiteralPath $frozen -PathType Leaf)) {
        $problems += "config/$relative missing from the bundle"
    }
    elseif ((Get-Sha256 $frozen) -ne (Get-Sha256 (Join-Path $sourceConfig $relative))) {
        $problems += "config/$relative differs from $sourceConfig"
    }
}
if ($problems.Count -gt 0) {
    $detail = $problems -join ([Environment]::NewLine + '  - ')
    throw "frozen client $version at $bundle does not match the pin/sources:`n  - $detail"
}

if ($Verify) {
    Write-Host " frozen opencode $version verified at $bundle (binary + $($sourceFiles.Count) config file(s))" -ForegroundColor Green
    return
}

$manifest = [ordered]@{
    opencode_version = $version
    binary_sha256    = $expected
    source_bin       = $SourceBin
    frozen_at        = (Get-Date).ToUniversalTime().ToString('o')
    files            = [ordered]@{}
}
foreach ($relative in $sourceFiles) {
    $manifest.files["config/$relative"] = Get-Sha256 (Join-Path $bundleConfig $relative)
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $bundle 'manifest.json') -Encoding utf8NoBOM
Write-Host " frozen opencode $version at $bundle (binary sha256 $($expected.Substring(0, 12))…, $($sourceFiles.Count) config file(s))" -ForegroundColor Green
