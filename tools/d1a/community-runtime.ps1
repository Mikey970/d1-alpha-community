#Requires -Version 7.0
param(
    [ValidateSet('Check','Smoke','Start','Stop')][string]$Action = 'Check',
    [string]$CandidateRoot = (Join-Path $PSScriptRoot '../../runtime/candidate-community-r576-20260921'),
    [string]$RunName = ('r576-community-' + (Get-Date -Format yyyyMMdd-HHmmss)),
    [string]$RunRoot,
    # 0 = no time limit; the guard still stops the servers when the game closes.
    [ValidateRange(0,1440)][int]$BoundedMinutes = 0,
    [ValidateSet('hunter-arc','hunter-ghost','warlock-nova','warlock-radiance','titan-arc','e3-18','e3-19','e3-20','e3-21','e3-22','e3-23','e3-24','e3-25')][string]$Character = 'hunter-arc',
    [switch]$SandboxAllowance,
    [string]$Loadout = '{}',
    [ValidatePattern('^00000002[0-9a-f]{8}$')][string]$LoadoutCharacter = '0000000200000002'
)
$ErrorActionPreference = 'Stop'
# The launcher decodes this script's output as UTF-8; a hidden console would otherwise use the OEM code page.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $PSScriptRoot 'community-process.ps1')
. (Join-Path $PSScriptRoot 'community-config.ps1')

# Failures end with one JSON line on stderr: {"code": ..., "error": ...}.
# The launcher maps the code to an action; the message stays readable on its own.
$script:FailureCode = 'error'
function Fail([string]$Code, [string]$Message) {
    $script:FailureCode = $Code
    throw $Message
}

$ports = @(36000,1020,1021,1011,32000,32001,32004,32005,32008,32009,32556,37000,37001)
function Get-ListeningPorts {
    # Snapshot without per-port CIM queries; ownership is confirmed once after startup.
    [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
}

function Assert-PortsFree {
    $busy = @(Get-ListeningPorts | Where-Object { $_ -in $ports } | Sort-Object -Unique)
    if (!$busy.Count) { return }
    $owners = foreach ($row in @(Get-NetTCPConnection -State Listen -LocalPort $busy -ErrorAction SilentlyContinue)) {
        $name = (Get-Process -Id $row.OwningProcess -ErrorAction SilentlyContinue).ProcessName
        "$($row.LocalPort) ($name PID $($row.OwningProcess))"
    }
    if (!$owners) { $owners = $busy }
    Fail 'ports-busy' ('Required ports already in use: ' + ((@($owners) | Sort-Object -Unique) -join ', '))
}

function Find-ReservedPorts([string[]]$Lines) {
    # Rows of `netsh interface ipv4 show excludedportrange` are "start end" with an optional "*".
    foreach ($line in $Lines) {
        if ($line -match '^\s*(\d+)\s+(\d+)\s*\*?\s*$') {
            $start = [int]$Matches[1]; $end = [int]$Matches[2]
            $ports | Where-Object { $_ -ge $start -and $_ -le $end }
        }
    }
}

function Assert-PortsNotReserved {
    # Hyper-V, WSL and Docker reserve TCP port ranges at boot. A reserved port looks free but refuses to bind.
    try { $lines = & (Join-Path $env:SystemRoot 'System32\netsh.exe') interface ipv4 show excludedportrange protocol=tcp 2>$null }
    catch { return }
    if ($LASTEXITCODE) { return }
    $reserved = @(Find-ReservedPorts $lines | Sort-Object -Unique)
    if ($reserved.Count) {
        Fail 'ports-reserved' ("Windows has reserved ports the game needs ($($reserved -join ', ')). Restart the PC and try again; " +
            'if it keeps happening, run "net stop winnat" then "net start winnat" in an administrator terminal.')
    }
}

function Assert-NotCancelled {
    # The launcher asks a Start to stop early by writing cancel.json into its run folder.
    if ($script:RunRoot -and (Test-Path -LiteralPath (Join-Path $script:RunRoot 'cancel.json'))) { Fail 'cancelled' 'Start was cancelled' }
}

function Assert-NoXenia {
    $running = @(Get-Process -Name 'xenia*' -ErrorAction SilentlyContinue)
    if ($running.Count) {
        Fail 'xenia-running' ('Another Xenia window is open: ' + (($running | ForEach-Object { "$($_.ProcessName) PID $($_.Id)" }) -join ', '))
    }
}

function Invoke-Runtime {
    if ($Action -eq 'Stop') {
        if (!$RunRoot) { Fail 'usage' 'Stop requires an exact RunRoot' }
        try { Stop-CommunityRun (Resolve-Path -LiteralPath $RunRoot).Path }
        catch { Fail 'stop-failed' $_.Exception.Message }
        return
    }
    # Clean the parent too: profile preparation invokes Node before the servers start.
    foreach ($key in @([Environment]::GetEnvironmentVariables().Keys)) {
        if ($key -match '^(D1A_|D1_|SIGNON_|DATAMINE_|DEMONWARE_|BAP_|ACTIVITY_HOST_PROXY_)' -or
            $key -in @('NODE_OPTIONS','NODE_PATH','NODE_ENV','BNET_DATABASE','HOSTNAME')) {
            [Environment]::SetEnvironmentVariable($key, $null, 'Process')
        }
    }
    $candidate = (Resolve-Path -LiteralPath $CandidateRoot).Path
    $bundledNode = Join-Path $PSScriptRoot '../../runtimes/node/node.exe'
    $node = if (Test-Path -LiteralPath $bundledNode) { (Resolve-Path -LiteralPath $bundledNode).Path } else { (Get-Command node -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source }
    $shell = (Get-Process -Id $PID).Path
    $required = @('api/destiny_server.js','server-dist/main.js','game/default.xex',
        'xenia.r576-input-audit.exe','storage/patches/41560907-destiny-36735.patch.toml',
        'name-overrides/manifest.json','xenia-canary-netplay.config.toml')
    foreach ($file in $required) {
        if (!(Test-Path -LiteralPath (Join-Path $candidate $file) -PathType Leaf)) { Fail 'missing-file' "Missing runtime file: $file" }
    }
    $exe = Join-Path $candidate 'xenia.r576-input-audit.exe'
    $patch = Join-Path $candidate 'storage/patches/41560907-destiny-36735.patch.toml'
    if ((Get-FileHash -LiteralPath $exe).Hash -ne 'EA17E45E74321DC2BF4BB8402B1595F497363BDEA1F95000DCF9F9AC65469BE3') { Fail 'provenance' 'Xenia executable provenance mismatch' }
    if ((Get-FileHash -LiteralPath $patch).Hash -ne '0D666906344F27DE364364CF54D4BDC09295FC41960EF8A2E43FFE73CB32923C') { Fail 'provenance' 'Native destination patch provenance mismatch' }
    $names = Get-Content -LiteralPath (Join-Path $candidate 'name-overrides/manifest.json') -Raw | ConvertFrom-Json
    if ((Get-FileHash -LiteralPath (Join-Path $candidate "game/packages/$($names.package)")).Hash -ne $names.packageSha256) { Fail 'provenance' 'Native package provenance mismatch' }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($candidate))
    if ($drive.AvailableFreeSpace -lt 20GB) {
        Fail 'disk-space' ("At least 20 GB free is required on drive $($drive.Name); $([math]::Round($drive.AvailableFreeSpace/1GB,1)) GB is free")
    }
    Assert-NoXenia
    Assert-PortsFree
    Assert-PortsNotReserved
    if ($Action -eq 'Check') {
        @{readyForLaunch=$true;candidate=$candidate;node=$node;freeGiB=[math]::Round($drive.AvailableFreeSpace/1GB,2)} | ConvertTo-Json
        return
    }
    if ($RunName -notmatch '^r[0-9]+-[a-z0-9-]+$') { Fail 'usage' 'Use a simple revision-prefixed run name' }
    $script:RunRoot = Join-Path $candidate "runs/$RunName"
    if (Test-Path -LiteralPath $script:RunRoot) { Fail 'usage' 'Run name already exists' }
    New-Item -ItemType Directory -Path $script:RunRoot | Out-Null
    $script:receipt = @{schema=1;owner='d1a-community';status='starting';startUtc=[DateTime]::UtcNow;
        boundedMinutes=$BoundedMinutes;character=$Character;loadoutCharacter=$LoadoutCharacter;activityRouting='native';
        sandboxAllowance=[bool]$SandboxAllowance;processIdentities=@()}
    $script:receiptPath = Join-Path $script:RunRoot 'launch.json'
    Write-CommunityReceipt $script:receiptPath $script:receipt
    $runRoot = $script:RunRoot

    if ($Action -eq 'Start') {
        Repair-CommunityConfig (Join-Path $candidate 'xenia-canary-netplay.config.toml')
        & (Join-Path $PSScriptRoot 'prepare-director-profile.ps1') -CandidateRoot $candidate -Character $Character
        $loadoutOutput = & $node (Join-Path $PSScriptRoot 'community-loadout.cjs') $candidate $Character apply $Loadout $LoadoutCharacter 2>&1
        if ($LASTEXITCODE -ne 0) {
            $detail = ($loadoutOutput | Where-Object { $_ -match 'Error:' } | Select-Object -Last 1)
            Fail 'loadout' ("The selected loadout was rejected; the save is unchanged. $detail").Trim()
        }
        $profile = Join-Path $candidate "profile/director/$Character"
    } else {
        $profile = Join-Path $runRoot 'smoke-profile'
        New-Item -ItemType Directory -Path $profile | Out-Null
    }
    $envs = @{D1A_ISOLATED_RUNTIME='1';D1A_ACTIVITY_ROUTING='native';D1A_NATIVE_CHARACTERS='1';D1A_INVENTORY_PROBE_ITEM='1';D1A_TALENT_PROBE='1';D1A_ARMOR_TALENT_PROBE='1';
        D1A_DIRECTOR_CHARACTER=$Character;D1A_EQUIPMENT_PROFILE=(Join-Path $profile 'equipment.json');
        D1A_TALENT_STATE_PATH=(Join-Path $profile 'talent.json');D1A_VENDOR_ECONOMY='1';
        D1A_VENDOR_ECONOMY_PROFILE=(Join-Path $profile 'equipment.json.vendor.json');
        D1A_CHARACTER_LEVEL15='1';D1A_INVENTORY_CAPTURE_PATH=(Join-Path $runRoot 'inventory-requests.jsonl');
        D1A_VENDOR_CAPTURE_PATH=(Join-Path $runRoot 'vendor-requests.jsonl')}
    if ($Character.StartsWith('hunter-')) { $envs.D1A_HUNTER_ARC='1' }
    if ($Character.StartsWith('e3-')) { $envs.D1A_E3_ABILITY_PRESET=$Character.Substring(3) }
    if ($SandboxAllowance) { $envs.D1A_VENDOR_TEST_ALLOWANCE='1' }
    # Node's runner routes diagnostics to this run without shell quoting or pipes.
    $runner = Join-Path $PSScriptRoot 'community-node-runner.cjs'
    $api = Start-Owned 'api' $node @($runner,(Join-Path $candidate 'api/destiny_server.js'),(Join-Path $runRoot 'api')) @{D1_SERVER_HOST='127.0.0.1'} $candidate
    $envs.HOSTNAME='127.0.0.1'
    $envs.DEMONWARE_BIND_HOST='127.0.0.1'
    $envs.DEMONWARE_LOBBY_PORT='1011'
    $envs.BAP_SIGNON_IP='127.0.0.1'
    $envs.BAP_SIGNON_PORT='37000'
    $envs.ACTIVITY_HOST_PROXY_IP='127.0.0.1'
    $envs.ACTIVITY_HOST_PROXY_PORT='37001'
    $apiPorts = @(36000,1020,1021)
    $backendPorts = @(1011,32000,32001,32004,32005,32008,32009,32556,37000,37001)
    Wait-Ports $api $apiPorts
    $backend = Start-Owned 'backend' $node @($runner,(Join-Path $candidate 'server-dist/main.js'),(Join-Path $runRoot 'server')) $envs $candidate
    Wait-Ports $backend $backendPorts
    Assert-PortOwners @{$api.Id=$apiPorts; $backend.Id=$backendPorts}
    $script:receipt.backendReadyUtc = [DateTime]::UtcNow
    if ($Action -eq 'Smoke') {
        $script:receipt.status='backend-smoke-passed'; Write-CommunityReceipt $script:receiptPath $script:receipt
        Stop-CommunityRun $runRoot 'backend startup check complete' | Out-Null
        @{backendStartup=$true;runtimeVerified=$false;runRoot=$runRoot} | ConvertTo-Json
        return
    }
    $game = Start-Owned 'game' $exe @((Join-Path $candidate 'game/default.xex'),
        "--storage_root=$(Join-Path $candidate 'storage')","--content_root=$(Join-Path $candidate 'content')",
        "--config=$(Join-Path $candidate 'xenia-canary-netplay.config.toml')",
        # Disable lab hooks even if an older config still names their files.
        '--host_input_state_file=','--host_screenshot_request_file=',
        "--log_file=$(Join-Path $runRoot 'xenia.log')") @{} $candidate
    $script:receipt.status='running'; $script:receipt.pid=$game.Id; $script:receipt.serverPid=$backend.Id
    Write-CommunityReceipt $script:receiptPath $script:receipt
    $guardInfo = [Diagnostics.ProcessStartInfo]::new()
    $guardInfo.FileName=$shell; $guardInfo.UseShellExecute=$false; $guardInfo.CreateNoWindow=$true
    $guardInfo.WindowStyle=[Diagnostics.ProcessWindowStyle]::Hidden
    foreach ($argument in @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $PSScriptRoot 'community-guard.ps1'),'-RunRoot',$runRoot)) { $guardInfo.ArgumentList.Add($argument) }
    $guard = [Diagnostics.Process]::Start($guardInfo)
    # The guard writes guard.json once it holds the game handle; do not report a running session before that.
    $watching = Join-Path $runRoot 'guard.json'
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (!(Test-Path -LiteralPath $watching)) {
        Assert-NotCancelled
        if ($guard.WaitForExit(50)) { Fail 'guard' "The session guard exited during startup (exit code $($guard.ExitCode))" }
        if ($clock.Elapsed.TotalSeconds -ge 15) { Fail 'guard' 'The session guard did not start within 15 seconds' }
    }
    $script:receipt.guardPid = $guard.Id
    Write-CommunityReceipt $script:receiptPath $script:receipt
    $script:receipt | ConvertTo-Json -Depth 8
}

$children = [Collections.Generic.List[Diagnostics.Process]]::new()
function Start-Owned([string]$Role,[string]$Executable,[string[]]$Arguments,[hashtable]$Environment,[string]$WorkingDirectory) {
    Assert-NotCancelled
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName=$Executable; $info.WorkingDirectory=$WorkingDirectory
    $info.UseShellExecute=$false; $info.CreateNoWindow=$true
    $info.WindowStyle=if ($Role -eq 'game') { [Diagnostics.ProcessWindowStyle]::Normal } else { [Diagnostics.ProcessWindowStyle]::Hidden }
    foreach ($argument in $Arguments) { $info.ArgumentList.Add($argument) }
    foreach ($key in $Environment.Keys) { $info.Environment[$key]=[string]$Environment[$key] }
    $process = [Diagnostics.Process]::Start($info)
    $children.Add($process)
    try { $identity = Get-CommunityProcessIdentity $process } catch { Fail 'startup-exit' $_.Exception.Message }
    $identity.role=$Role
    $script:receipt.processIdentities += $identity
    Write-CommunityReceipt $script:receiptPath $script:receipt
    return $process
}

function Wait-Ports([Diagnostics.Process]$Process,[int[]]$Expected) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        Assert-NotCancelled
        if ($Process.HasExited) { Fail 'startup-exit' "A local server exited during startup (PID $($Process.Id), exit code $($Process.ExitCode)). See the run logs." }
        $listening = Get-ListeningPorts
        if (!@($Expected | Where-Object { $_ -notin $listening }).Count) { return }
        if ($clock.Elapsed.TotalSeconds -ge 30) { Fail 'startup-timeout' "A local server (PID $($Process.Id)) did not open its ports within 30 seconds" }
        Start-Sleep -Milliseconds 100
    }
}

function Assert-PortOwners([hashtable]$Expected) {
    # Ports were free before startup; confirm the owned processes hold them.
    $all = @($Expected.Values | ForEach-Object { $_ })
    $rows = @(Get-NetTCPConnection -State Listen -LocalPort $all -ErrorAction SilentlyContinue)
    foreach ($processId in $Expected.Keys) {
        foreach ($port in $Expected[$processId]) {
            if (!@($rows | Where-Object { $_.LocalPort -eq $port -and $_.OwningProcess -eq $processId }).Count) {
                Fail 'ports-busy' "Port $port is not held by the owned local server (PID $processId)"
            }
        }
    }
}

try {
    Invoke-Runtime
} catch {
    $failure = $_
    if ($script:receiptPath -and (Test-Path -LiteralPath $script:receiptPath)) {
        # These Process objects retain handles opened at creation; no PID-name sweep.
        foreach ($child in $children) {
            try { if (!$child.HasExited) { $child.Kill(); $child.WaitForExit(5000) | Out-Null } }
            catch { Write-Warning "Owned process rollback requires receipt check: $($_.Exception.Message)" }
        }
        $script:receipt.status='failed'; $script:receipt.error=$failure.Exception.Message; $script:receipt.errorCode=$script:FailureCode
        Write-CommunityReceipt $script:receiptPath $script:receipt
        try { Stop-CommunityRun $script:RunRoot 'startup failed' | Out-Null } catch { Write-Warning $_.Exception.Message }
    }
    [Console]::Error.WriteLine((@{code=$script:FailureCode; error=$failure.Exception.Message} | ConvertTo-Json -Compress))
    exit 1
}
