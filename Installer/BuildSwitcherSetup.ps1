param([string]$Output, [string]$PortableOutput)
$ErrorActionPreference = 'Stop'
if (!$Output -and !$PortableOutput) { throw 'Specify -Output for the installer or -PortableOutput for the ZIP.' }
if ($Output) { $Output = [IO.Path]::GetFullPath($Output) }
if ($PortableOutput) { $PortableOutput = [IO.Path]::GetFullPath($PortableOutput) }
$workspace = Join-Path ([IO.Path]::GetTempPath()) ('switcher-build-' + [guid]::NewGuid().ToString('N'))
try {
    $launcher = Join-Path $workspace 'launcher'
    $projectRoot = Split-Path $PSScriptRoot -Parent
    $project = Join-Path $PSScriptRoot '..\Launcher\FifaStreetLauncher\FifaStreetLauncher.csproj'
    dotnet publish $project -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -o $launcher
    if ($LASTEXITCODE -ne 0) { throw 'Launcher publish failed.' }
    # The private match worker must accompany both the setup and portable ZIP.
    $workerEnv = Join-Path $workspace 'worker-env'
    python -m venv $workerEnv
    if ($LASTEXITCODE -ne 0) { throw 'Unable to create the P2P build environment.' }
    $workerPython = Join-Path $workerEnv 'Scripts\python.exe'
    & $workerPython -m pip install --disable-pip-version-check --no-cache-dir websockets==15.0.1 cryptography==46.0.3 psutil==7.1.3 pyinstaller==6.16.0
    if ($LASTEXITCODE -ne 0) { throw 'P2P build dependencies failed to install.' }
    $workerDist = Join-Path $workspace 'worker-dist'
    $workerBuild = Join-Path $workspace 'worker-build'
    & $workerPython -m PyInstaller --noconfirm --onedir --console --name restreet-session --distpath $workerDist --workpath $workerBuild --specpath $workerBuild (Join-Path $projectRoot 'Tools\ReStreet1v1\launcher_session.py')
    if ($LASTEXITCODE -ne 0) { throw 'P2P worker build failed.' }
    $worker = Join-Path $launcher 'P2P'
    Move-Item -LiteralPath (Join-Path $workerDist 'restreet-session') -Destination $worker
    $workerLicenses = Join-Path $worker 'Licenses'
    New-Item -ItemType Directory -Path $workerLicenses | Out-Null
    $pythonLicense = & $workerPython -c 'import sys; from pathlib import Path; print(Path(sys.base_prefix) / "LICENSE.txt")'
    Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $workerLicenses 'Python.txt')
    $packages = Join-Path $workerEnv 'Lib\site-packages'
    foreach ($package in Get-ChildItem -LiteralPath $packages -Directory -Filter '*.dist-info') {
        $licenseFiles = Get-ChildItem -LiteralPath $package.FullName -Recurse -File | Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' }
        foreach ($license in $licenseFiles) {
            Copy-Item -LiteralPath $license.FullName -Destination (Join-Path $workerLicenses ($package.Name + '-' + $license.Name))
        }
    }
    if (!(Test-Path -LiteralPath (Join-Path $worker 'restreet-session.exe'))) { throw 'P2P worker missing from package.' }
    Get-ChildItem -LiteralPath $launcher -Filter '*.pdb' -Recurse -File | Remove-Item
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if ($Output) {
        $launcherExe = Join-Path $launcher 'FifaStreetLauncher.exe'
        $fileVersion = [Diagnostics.FileVersionInfo]::GetVersionInfo($launcherExe).FileVersion
        if ($fileVersion -notmatch '^\d+\.\d+\.\d+\.\d+$') { throw 'The launcher has no valid file version.' }
        $setupInfo = Join-Path $workspace 'SetupAssemblyInfo.cs'
        @"
using System.Reflection;

[assembly: AssemblyTitle("ReStreet Mod Switcher Setup")]
[assembly: AssemblyDescription("Windows installer for ReStreet Mod Switcher")]
[assembly: AssemblyProduct("ReStreet Mod Switcher")]
[assembly: AssemblyVersion("$fileVersion")]
[assembly: AssemblyFileVersion("$fileVersion")]
"@ | Set-Content -LiteralPath $setupInfo -Encoding ascii
        $zip = Join-Path $workspace 'Launcher.zip'
        [IO.Compression.ZipFile]::CreateFromDirectory($launcher, $zip, [IO.Compression.CompressionLevel]::Optimal, $false)
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
        New-Item -ItemType Directory -Force -Path (Split-Path $Output) | Out-Null
        $mark = Join-Path $projectRoot 'Launcher\FifaStreetLauncher\ui\switcher-mark.png'
        $icon = Join-Path $projectRoot 'Launcher\FifaStreetLauncher\switcher.ico'
        $art = Join-Path $PSScriptRoot 'switcher-setup-court.jpg'
        & $compiler /nologo /target:winexe /platform:x64 "/out:$Output" "/win32icon:$icon" "/resource:$zip,Launcher.zip" `
            "/resource:$icon,switcher.ico" "/resource:$mark,switcher-mark.png" "/resource:$art,switcher-court.jpg" `
            /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll /reference:System.Net.Http.dll `
            $setupInfo (Join-Path $PSScriptRoot 'SwitcherSetup.cs') (Join-Path $PSScriptRoot 'SwitcherSetupForm.cs') (Join-Path $PSScriptRoot 'ReStreetBaseSetup.cs')
        if ($LASTEXITCODE -ne 0) { throw 'Setup compilation failed.' }
    }

    if ($PortableOutput) {
        foreach ($file in 'recomplauncher.json', 'LICENSE', 'CREDITS.md') {
            Copy-Item -LiteralPath (Join-Path $projectRoot $file) -Destination $launcher
        }
        $portableZip = Join-Path $workspace 'ReStreet-Portable.zip'
        [IO.Compression.ZipFile]::CreateFromDirectory($launcher, $portableZip, [IO.Compression.CompressionLevel]::Optimal, $false)
        New-Item -ItemType Directory -Force -Path (Split-Path $PortableOutput) | Out-Null
        Copy-Item -LiteralPath $portableZip -Destination $PortableOutput
    }

    foreach ($asset in @($Output, $PortableOutput)) {
        if (!$asset) { continue }
        "$((Get-FileHash -LiteralPath $asset).Hash.ToLowerInvariant())  $(Split-Path $asset -Leaf)" |
            Set-Content -LiteralPath "$asset.sha256" -Encoding ascii
    }
}
finally {
    if (Test-Path -LiteralPath $workspace) {
        $resolved = (Resolve-Path -LiteralPath $workspace).Path
        if ($resolved -eq $workspace -and (Split-Path $resolved -Leaf).StartsWith('switcher-build-')) {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
