# Run from the unpacked Windows distribution. Does not change machine settings.
[CmdletBinding()]
param([string]$Root = $PSScriptRoot)
$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path -LiteralPath (Join-Path $Root 'DreamerStudioPro.exe')).Path
$work = Join-Path ([IO.Path]::GetTempPath()) ('Dreamer-RC-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = $exe
$start.WorkingDirectory = $work
$start.Arguments = '--rc-test'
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
$proc = [Diagnostics.Process]::Start($start)
if (-not $proc.WaitForExit(300000)) {
    throw "RC check timed out. Inspect PID $($proc.Id) and $work."
}
$path = Join-Path $work 'dreamer-rc-check.json'
if (-not (Test-Path -LiteralPath $path)) {
    throw "RC check returned $($proc.ExitCode) before writing a report. See $work."
}
$result = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
Write-Output "Report $path"
foreach($name in 'modules','remotion','fonts','ffmpeg','workspace','image_default','upgrade','exclusive','recovery','portable','encode_decode','remotion_still','personal_key','trim_preview') {
    if($result.$name -ne $true) { throw "Failed $name. See $path." }
}
if($result.version -ne '4.0.0-rc.6' -or $proc.ExitCode -ne 0) { throw 'Unexpected version or exit status' }
Write-Output "PASS $($result.version) 14 checks"
