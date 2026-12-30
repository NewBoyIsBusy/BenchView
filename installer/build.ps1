param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+$')][string]$Version,
    [Parameter(Mandatory)][string]$Output,
    [string]$MakeNSIS = 'makensis.exe'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$bin = (Resolve-Path -LiteralPath $Output).Path
$file = "BenchView-Setup-$Version.exe"
$setup = Join-Path $bin $file
$program = Join-Path $bin 'BenchView.exe'
if (-not (Test-Path -LiteralPath $program -PathType Leaf)) { throw 'Build BenchView.exe first.' }
$compiler = (Get-Command -Name $MakeNSIS -CommandType Application -ErrorAction Stop).Source
& $compiler /V2 /INPUTCHARSET UTF8 "/DAPP_VERSION=$Version" "/DPROJECT_DIR=$root" "/DBIN_DIR=$bin" "/DSETUP_OUT=$setup" (Join-Path $PSScriptRoot 'BenchView.nsi')
if ($LASTEXITCODE -ne 0) { throw 'NSIS installer build failed' }
$sum = (Get-FileHash -Algorithm SHA256 -LiteralPath $setup).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$setup.sha256" -Value "$sum  $file" -Encoding ascii
Get-Item -LiteralPath $setup
