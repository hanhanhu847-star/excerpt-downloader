# First-run setup stays in this extracted folder and never changes PATH or machine settings.
[CmdletBinding()]
param([switch]$NoLaunch, [string]$CacheDirectory, [string]$WheelDirectory)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$base=[IO.Path]::GetFullPath($PSScriptRoot)
$lock=Join-Path $base 'requirements-lock.txt'
$cache=if($CacheDirectory){[IO.Path]::GetFullPath($CacheDirectory)}else{Join-Path $base '.setup-cache'}
$pyRoot=Join-Path $base '.runtime-python'
$venv=Join-Path $base '.venv'
$tools=Join-Path $base 'tools'
$ready=Join-Path $venv '.release-ready'
$pythonUrl='https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.zip'
$pythonSha='b26ca4b4ee51e157836049934d2b8eabd55939be296f3130254251b6df96ec2f'
$ffmpegUrl='https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.0.2-essentials_build.zip'
$ffmpegSha='60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba'

function File-Sha([string]$path){
    (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
}
function Verified-Archive([string]$name,[string]$url,[string]$sha){
    [IO.Directory]::CreateDirectory($cache)|Out-Null
    $part=Join-Path $cache $name
    if(!(Test-Path -LiteralPath $part -PathType Leaf) -or (File-Sha $part) -ne $sha){
        $tmp=$part+'.'+[guid]::NewGuid().ToString('N')+'.part'
        Write-Host "Downloading $name ..."
        & "$env:SystemRoot\System32\curl.exe" --fail --location --proto '=https' --proto-redir '=https' --max-redirs 5 --connect-timeout 30 --max-time 900 --silent --show-error --output $tmp $url
        if($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $tmp -PathType Leaf)){throw "Download failed: $name"}
        if((File-Sha $tmp) -ne $sha){throw "SHA-256 verification failed for $name. Nothing from this download was used."}
        Move-Item -LiteralPath $tmp -Destination $part -Force
    }
    return $part
}

function Move-Aside([string]$dir){
    if([IO.Directory]::Exists($dir)){
        $dest=$dir+'.old-'+[guid]::NewGuid().ToString('N')
        [IO.Directory]::Move($dir,$dest)
    }
}

if($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64'){
    throw 'This preview is built and tested for Windows x64.'
}

# Synchronize two first-run windows; don't touch the live install's own mutex.
$pathSha=[Security.Cryptography.SHA256]::Create()
try{
    $pathKey=[BitConverter]::ToString($pathSha.ComputeHash([Text.Encoding]::Unicode.GetBytes($base.ToUpperInvariant()))).Replace('-','').Substring(0,16)
} finally {$pathSha.Dispose()}
$stableName='Local\ExcerptSetup-'+$pathKey
$mx=New-Object System.Threading.Mutex($false,$stableName)
$locked=$false
try {
    try {$locked=$mx.WaitOne(0)} catch [System.Threading.AbandonedMutexException] {$locked=$true}
    if(!$locked){throw 'An Excerpt Downloader setup is already running. Wait for it to finish.'}
    $ffPaths=@((Join-Path $tools 'ffmpeg.exe'),(Join-Path $tools 'ffprobe.exe'))
    $py=(Join-Path $pyRoot 'python.exe')
    $envPy=(Join-Path $venv 'Scripts\python.exe')
    $envPyW=(Join-Path $venv 'Scripts\pythonw.exe')
    $stamp="$base|$(File-Sha $lock)|$pythonSha|$ffmpegSha"
    $complete=(Test-Path -LiteralPath $ready -PathType Leaf) -and [IO.File]::ReadAllText($ready) -eq $stamp
    foreach($f in @($py,$envPy,$envPyW)+$ffPaths){if(!(Test-Path -LiteralPath $f -PathType Leaf)){$complete=$false}}
    if(!$complete){
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        if(!(Test-Path -LiteralPath (Join-Path $pyRoot '.verified') -PathType Leaf) -or
          [IO.File]::ReadAllText((Join-Path $pyRoot '.verified')) -ne $pythonSha -or
          !(Test-Path -LiteralPath $py -PathType Leaf)){
            $archive=Verified-Archive 'python.zip' $pythonUrl $pythonSha
            $temp=$pyRoot+'.new-'+[guid]::NewGuid().ToString('N')
            [IO.Compression.ZipFile]::ExtractToDirectory($archive,$temp)
            if(!(Test-Path -LiteralPath (Join-Path $temp 'python.exe') -PathType Leaf)){throw 'Unexpected Python archive layout.'}
            & (Join-Path $temp 'python.exe') -I -c 'import platform, tkinter, venv; assert platform.machine().upper()==''AMD64'''
            if($LASTEXITCODE){throw 'Python/Tcl-Tk verification failed.'}
            [IO.File]::WriteAllText((Join-Path $temp '.verified'),$pythonSha)
            Move-Aside $pyRoot
            [IO.Directory]::Move($temp,$pyRoot)
        }
        $ffSeal=Join-Path $tools '.verified'
        $ffOkay=(Test-Path -LiteralPath $ffSeal -PathType Leaf) -and [IO.File]::ReadAllText($ffSeal) -eq $ffmpegSha
        foreach($f in $ffPaths){if(!(Test-Path -LiteralPath $f -PathType Leaf)){$ffOkay=$false}}
        if(!$ffOkay){
            $archive=Verified-Archive 'ffmpeg.zip' $ffmpegUrl $ffmpegSha
            [IO.Directory]::CreateDirectory($tools)|Out-Null
            $z=[IO.Compression.ZipFile]::OpenRead($archive)
            try{
                foreach($f in $ffPaths){
                    $leaf=[IO.Path]::GetFileName($f)
                    $matches=@($z.Entries | Where-Object {$_.FullName -ceq "ffmpeg-9.0.2-essentials_build/bin/$leaf"})
                    if($matches.Count -ne 1){throw "Missing exact FFmpeg archive member: $leaf"}
                    $tmp=$f+'.'+[guid]::NewGuid().ToString('N')+'.part'
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($matches[0],$tmp,$false)
                    Move-Item -LiteralPath $tmp -Destination $f -Force
                }
                $license=@($z.Entries | Where-Object {$_.FullName -ceq 'ffmpeg-9.0.2-essentials_build/LICENSE'})
                if($license.Count -eq 1){[IO.Compression.ZipFileExtensions]::ExtractToFile($license[0],(Join-Path $tools 'FFmpeg-LICENSE.txt'),$true)}
            } finally {$z.Dispose()}
            [IO.File]::WriteAllText($ffSeal,$ffmpegSha)
        }
        Write-Host 'Preparing isolated Python packages ...'
        Move-Aside $venv
        & $py -I -m venv $venv
        if($LASTEXITCODE){throw 'Could not create the private Python environment.'}
        $pipArgs=@('-I','-m','pip','--isolated','--disable-pip-version-check','--no-cache-dir','install','--require-hashes','--only-binary=:all:','--requirement',$lock)
        if($WheelDirectory){$pipArgs+=@('--no-index','--find-links',[IO.Path]::GetFullPath($WheelDirectory))}
        else{$pipArgs+=@('--index-url','https://pypi.org/simple')}
        & $envPy @pipArgs
        if($LASTEXITCODE){throw 'Python package installation failed. Reopen Start.cmd to retry.'}
        & $envPy -I -m pip --isolated check
        if($LASTEXITCODE){throw 'Python package consistency check failed.'}
        foreach($bin in $ffPaths){& $bin -version | Out-Null; if($LASTEXITCODE){throw "Media tool could not run: $bin"}}
        [IO.File]::WriteAllText($ready,$stamp)
    }
    if(!$NoLaunch){
        Write-Host 'Opening Excerpt Downloader ...'
        & "$env:SystemRoot\System32\wscript.exe" (Join-Path $base 'Start.vbs')
        if($LASTEXITCODE){throw 'Could not launch the window.'}
    } else { Write-Host 'Windows preview setup verified.' }
} finally {
    if($locked){$mx.ReleaseMutex()}
    $mx.Dispose()
}