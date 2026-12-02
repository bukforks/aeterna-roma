<#
Gives the later steps of a GitHub Actions job vcvars64.bat's environment (cl, link, lib, and the CMake and Ninja of the
Visual Studio install), as ilammy/msvc-dev-cmd did; that action is built for Node.js 20 only. vswhere finds the newest
install with the x64 C++ tools; each variable vcvars64.bat adds or changes is appended to -EnvFile (default: the
job's GITHUB_ENV), PATH whole.

    ./scripts/ci_msvc_env.ps1                     in a workflow step
    ./scripts/ci_msvc_env.ps1 -EnvFile env.txt    anywhere else: the NAME=value lines a step would get
#>
param([string]$EnvFile = $env:GITHUB_ENV)
$ErrorActionPreference = 'Stop'
if (-not $EnvFile) { throw 'no -EnvFile given and no GITHUB_ENV' }
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'vswhere found no Visual Studio with the x64 C++ tools' }
$vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
$env:PATH = "$env:PATH;$(Split-Path $vswhere)"  # vcvars64.bat calls vswhere by name too (this process only)
$lines = cmd /d /s /c "`"$vcvars`" >nul && set"
if ($LASTEXITCODE -ne 0) { throw "$vcvars failed with exit code $LASTEXITCODE" }
$changed = @(foreach ($line in $lines) {
    if ($line -match '^([^=]+)=(.*)$' -and [Environment]::GetEnvironmentVariable($Matches[1]) -cne $Matches[2]) {
        if ($Matches[1] -ieq 'PATH') { "PATH=$($Matches[2])" } else { $line }
    }
})
if (-not ($changed -match '^VCINSTALLDIR=')) { throw "$vcvars did not set up a compiler environment" }
$changed | Add-Content -Path $EnvFile -Encoding utf8
Write-Output "$($changed.Count) variables from $vcvars"
