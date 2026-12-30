param(
    [string]$Python = "python",
    [string]$Output = (Join-Path $PSScriptRoot "dist"),
    [string]$Work = (Join-Path $PSScriptRoot "build"),
    [switch]$Installer,
    [string]$MakeNSIS = 'makensis.exe'
)
$ErrorActionPreference = "Stop"
Push-Location -LiteralPath $PSScriptRoot
try {
    $web = Join-Path $PSScriptRoot "web"
    & $Python -m PyInstaller --clean --noconfirm --onefile --windowed --name BenchView `
        --distpath $Output --workpath $Work --specpath $Work `
        --icon "$web\bench.ico" --add-data "$web;web" --collect-all pillow_heif `
        --hidden-import webview.platforms.edgechromium --log-level WARN `
        (Join-Path $PSScriptRoot "bench.py")
    if ($LASTEXITCODE -ne 0) {throw "BenchView build failed"}
    $program = Join-Path $Output "BenchView.exe"
    $sum = (Get-FileHash -Algorithm SHA256 -LiteralPath $program).Hash.ToLowerInvariant()
    Set-Content -LiteralPath "$program.sha256" -Value "$sum  BenchView.exe" -Encoding ascii
    Get-Item -LiteralPath $program
    if ($Installer) {
        $version = & $Python -c 'from updates import VERSION; print(VERSION)'
        if ($LASTEXITCODE -ne 0) { throw 'Cannot read the version.' }
        & ./installer/build.ps1 -Version $version -Output $Output -MakeNSIS $MakeNSIS
    }
} finally {
    Pop-Location
}
