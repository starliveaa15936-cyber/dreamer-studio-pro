# Opt-in network test. Downloads the public small model into a fresh temporary folder.
[CmdletBinding()]
param([string]$Root = $PSScriptRoot)
$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path -LiteralPath (Join-Path $Root 'DreamerStudioPro.exe')).Path
$work = Join-Path ([IO.Path]::GetTempPath()) ('Dreamer-Model-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = $exe
$start.WorkingDirectory = $work

$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
$child = $start.EnvironmentVariables
$child.Clear()
foreach($name in 'SystemRoot','WINDIR','ComSpec','PATHEXT','SystemDrive','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','ProgramData','ProgramFiles','ProgramFiles(x86)','CommonProgramFiles','OS','PUBLIC','USERNAME','COMPUTERNAME') {
    $value = [Environment]::GetEnvironmentVariable($name)
    if($value) { $child[$name] = $value }
}
$child['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
foreach ($name in 'HOME','USERPROFILE','LOCALAPPDATA','APPDATA','TEMP','TMP','HF_HOME','CLOUDSDK_CONFIG','DREAMER_CONFIG_DIR','DREAMER_LOG_DIR') {
    $child[$name] = $work
}
$child['HF_HUB_OFFLINE'] = '1'
$child['npm_config_offline'] = 'true'
$child['QT_QPA_PLATFORM'] = 'offscreen'

$child['DREAMER_MODEL_CHECK_DIR'] = $work
Write-Output "Reports $work"
foreach ($mode in 'download','offline') {
    $start.Arguments = "--rc-model-$mode"
    $proc = [Diagnostics.Process]::Start($start)
    if (-not $proc.WaitForExit(900000)) {
        $proc.Kill()
        throw "Model $mode timeout"
    }
    $file = Join-Path $work "$mode.json"
    if (-not (Test-Path -LiteralPath $file)) { throw "Missing $mode report, exit $($proc.ExitCode)" }
    $result = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($proc.ExitCode -ne 0 -or $result.model -ne 'small' -or $result.inference -ne $true -or
        $result.cached_before -ne ($mode -eq 'offline') -or $result.cached_after -ne $true -or $result.network_attempt) {
        throw "Model $mode failed. See $file"
    }
    Write-Output "PASS small $mode and CPU inference"
}
