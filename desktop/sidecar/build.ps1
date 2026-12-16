<#
.SYNOPSIS
  Build the Python reference sidecar for parity/dev use.

.DESCRIPTION
  Produces a single-file PyInstaller executable named
  autotest-core-<host-target-triple>[.exe] under desktop/src-tauri/binaries/.

  The desktop app does not bundle or launch this sidecar; the Rust host is the
  production runtime. Treat this output as a reference artifact only.

  The sidecar itself is stdlib-only; --paths ../../engine/src is kept so a
  future method that imports the engine package still works after packaging.

.EXAMPLE
  cd desktop\sidecar
  .\build.ps1

.EXAMPLE
  .\build.ps1 -Python C:\Python313\python.exe -OutDir ..\src-tauri\binaries
#>
param(
    [string]$Python = "",
    [string]$OutDir = "",
    [string]$Name = "autotest-core"
)

$ErrorActionPreference = "Stop"

$SidecarDir = $PSScriptRoot
$RepoRoot = (Resolve-Path (Join-Path $SidecarDir "..\..")).Path
$EngineSrc = Join-Path $RepoRoot "engine\src"
$BuildDir = Join-Path $SidecarDir "build"
$DistDir = Join-Path $BuildDir "dist"
$WorkDir = Join-Path $BuildDir "work"
$SpecDir = Join-Path $BuildDir "spec"

if (-not $OutDir) {
    $OutDir = Join-Path $RepoRoot "desktop\src-tauri\binaries"
}

if (-not $Python) {
    $Venv = Join-Path $RepoRoot "engine\.venv\Scripts\python.exe"
    $Python = if (Test-Path $Venv) { $Venv } else { "python" }
}
if (-not (Test-Path $Python) -and $Python -ne "python" -and $Python -ne "python3") {
    throw "Python not found: $Python"
}

& $Python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed: $Python -m pip install pyinstaller"
}

$Rustc = Get-Command rustc -ErrorAction SilentlyContinue
if (-not $Rustc) {
    throw "rustc not found; the reference binary name needs a target triple"
}
$TripleLine = (& rustc -vV | Select-String -Pattern '^host:\s*(.+)$')
if (-not $TripleLine) {
    throw "Could not parse host triple from rustc -vV"
}
$Triple = $TripleLine.Matches[0].Groups[1].Value.Trim()
if (-not $Triple) {
    throw "Could not parse host triple from rustc -vV"
}

New-Item -ItemType Directory -Force -Path $BuildDir, $DistDir, $WorkDir, $SpecDir, $OutDir | Out-Null

Write-Host "python  = $Python"
Write-Host "engine  = $EngineSrc"
Write-Host "triple  = $Triple"

Push-Location $SidecarDir
try {
    & $Python -m PyInstaller `
        --noconfirm --clean --onefile `
        --name $Name `
        --paths "$SidecarDir" `
        --paths "$EngineSrc" `
        --distpath "$DistDir" `
        --workpath "$WorkDir" `
        --specpath "$SpecDir" `
        autotest_core\__main__.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed (exit $LASTEXITCODE)"
    }
}
finally {
    Pop-Location
}

$Suffix = if ($Triple -match "windows") { ".exe" } else { "" }
$Built = Join-Path $DistDir ("{0}{1}" -f $Name, $Suffix)
if (-not (Test-Path $Built)) {
    throw "PyInstaller output not found: $Built"
}

$Target = Join-Path $OutDir ("{0}-{1}{2}" -f $Name, $Triple, $Suffix)
Copy-Item -Force $Built $Target
Write-Host ""
Write-Host "sidecar -> $Target"
Write-Host "Reference only: the desktop app does not bundle or launch a Python sidecar."
