#Requires -Version 7.0
param([Parameter(Mandatory)][string]$RunRoot)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'community-process.ps1')
$launch = Get-Content -LiteralPath (Join-Path $RunRoot 'launch.json') -Raw | ConvertFrom-Json
if ($launch.schema -ne 1 -or $launch.owner -ne 'd1a-community' -or $launch.status -ne 'running') { throw 'Invalid running receipt' }
$game = @($launch.processIdentities | Where-Object role -eq 'game')
if ($game.Count -ne 1) { throw 'Expected exactly one owned game' }
# boundedMinutes 0 means no time limit: only the game closing ends the run.
$deadline = if ($launch.boundedMinutes -gt 0) { ([DateTime]$launch.startUtc).ToUniversalTime().AddMinutes($launch.boundedMinutes) } else { $null }
$failingSince = $null
$stopFile = Join-Path $RunRoot 'stop.json'
# Hold the game's handle so a reused PID can never be mistaken for it.
$process = $null
try {
    $process = Get-Process -Id $game[0].ProcessId -ErrorAction Stop
    $null = $process.SafeHandle
    if (!(Test-CommunityProcessIdentity $game[0])) { $process.Dispose(); $process = $null }
} catch { $process = $null }
Write-CommunityReceipt (Join-Path $RunRoot 'guard.json') @{utc=[DateTime]::UtcNow;pid=$PID;deadlineUtc=$deadline;watching=[bool]$process}
while (!(Test-Path -LiteralPath $stopFile)) {
    try {
        if ($deadline -and [DateTime]::UtcNow -ge $deadline) { Stop-CommunityRun $RunRoot 'session deadline' | Out-Null; break }
        if (!$process -or $process.WaitForExit(1000)) { Stop-CommunityRun $RunRoot 'game exited' | Out-Null; break }
    } catch {
        Write-Warning $_.Exception.Message
        # Give up once the receipt is gone or Stop has kept failing for 10 minutes;
        # the launcher still offers Stop for this run.
        $failingSince = $failingSince ?? [DateTime]::UtcNow
        if (!(Test-Path -LiteralPath (Join-Path $RunRoot 'launch.json')) -or [DateTime]::UtcNow -ge $failingSince.AddMinutes(10)) { break }
        Start-Sleep -Seconds 2
    }
}
