[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)][string]$Recording,
    [string]$At,
    [int]$AudioTrack,
    [switch]$FramesOnly,
    [string]$OutputParent
)
$ErrorActionPreference = 'Stop'
$mediaFile = Get-Item -LiteralPath $Recording -ErrorAction Stop
$commandArgs = @('run', '--offline', '--no-project', '--python', '3.12', '--with', 'faster-whisper', '--with', 'pillow',
                 'python', '-I', '-B', (Join-Path $PSScriptRoot 'meeting_video.py'), $mediaFile.FullName)
if ($At) {
    $timeList = $At.Split(',')
    foreach ($value in $timeList) {
        if ($value.Trim() -notmatch '^\d+(\.\d+)?$') { throw 'Specify non-negative seconds separated by commas.' }
    }
    $commandArgs += '--at'
    $commandArgs += $timeList
}
if ($PSBoundParameters.ContainsKey('AudioTrack')) { $commandArgs += @('--audio-track', "$AudioTrack") }
if ($FramesOnly) { $commandArgs += '--frames-only' }
if ($OutputParent) {
    $outputDir = Get-Item -LiteralPath $OutputParent -ErrorAction Stop
    if (-not $outputDir.PSIsContainer) { throw 'OutputParent must be a directory.' }
    $commandArgs += @('--output-parent', $outputDir.FullName)
}
$knownPythonDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'uv\python'
if (-not $env:UV_PYTHON_INSTALL_DIR -and (Test-Path -LiteralPath $knownPythonDir)) {
    $env:UV_PYTHON_INSTALL_DIR = $knownPythonDir
}
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONIOENCODING = 'utf-8'
$uvPath = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
if (-not (Test-Path -LiteralPath $uvPath)) { $uvPath = (Get-Command uv -CommandType Application).Source }
& $uvPath @commandArgs
exit $LASTEXITCODE
