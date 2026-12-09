$ErrorActionPreference = 'Stop'
$prepareSession = $args.Count -eq 1 -and $args[0] -ceq '-PrepareSession'
$installRuntime = $prepareSession -or ($args.Count -eq 1 -and $args[0] -ceq '-InstallRuntime')
$runtimePath = $args.Count -eq 1 -and $args[0] -ceq '-RuntimePath'
$package = if ($PSScriptRoot) { [IO.Path]::GetDirectoryName($PSScriptRoot) } else { $env:PLUGIN_ROOT }
if (!$package) { throw 'fstack: package path is missing' }

function Test-RuntimeFile([string] $Path) {
    if (![IO.File]::Exists($Path)) { return $false }
    return !([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint)
}

function Get-RuntimeHash([string] $Path) {
    $stream = [IO.File]::OpenRead($Path)
    try {
        $sha256 = [Security.Cryptography.SHA256]::Create()
        try {
            $digest = $sha256.ComputeHash($stream)
        } finally {
            $sha256.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
    return [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
}

$binary = [IO.Path]::Combine($package, 'bin', 'fstack.exe')
if (!(Test-RuntimeFile $binary)) {
    $architecture = $env:PROCESSOR_ARCHITEW6432
    if (!$architecture) { $architecture = $env:PROCESSOR_ARCHITECTURE }
    if ($architecture -ne 'AMD64') { throw 'fstack: supported Windows architecture is x64' }

    $versionFile = [IO.Path]::Combine($package, 'launchers', 'package-version')
    $version = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($versionFile))
    if ($version -cnotmatch '\A(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\n\z') { throw 'fstack: invalid package version' }
    $version = $version.TrimEnd([char]10)
    $idFile = [IO.Path]::Combine($package, 'launchers', 'runtime-id')
    $runtimeId = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($idFile))
    if ($runtimeId -cnotmatch '\A[0-9a-f]{64}\n\z') { throw 'fstack: invalid runtime identifier' }
    $runtimeId = $runtimeId.TrimEnd([char]10)
    $target = 'x86_64-pc-windows-msvc'
    $codexHome = $env:CODEX_HOME
    if (!$codexHome) { $codexHome = [IO.Path]::Combine($env:USERPROFILE, '.codex') }
    $directory = [IO.Path]::GetFullPath([IO.Path]::Combine($codexHome, "fstack\runtime\$version\$runtimeId\$target"))
    $binary = [IO.Path]::Combine($directory, 'fstack.exe')
    if ($InstallRuntime -and !(Test-RuntimeFile $binary)) {
        $asset = "fstack-$version-$runtimeId-$target.exe"
        $url = "https://github.com/WhyFaust/fstack/releases/download/v$version/$asset"
        $curl = [IO.Path]::Combine($env:SystemRoot, 'System32', 'curl.exe')
        $staging = [IO.Path]::Combine($directory, '.download-' + [Guid]::NewGuid().ToString('N'))
        [void][IO.Directory]::CreateDirectory($staging)
        try {
            $download = [IO.Path]::Combine($staging, $asset)
            $checksumPath = "$download.sha256"
            $checksumTimeout = if ($prepareSession) { 3 } else { 10 }
            $binaryTimeout = if ($prepareSession) { 10 } else { 45 }
            $transfer = @('--proto', '=https', '--proto-redir', '=https', '--fail', '--silent', '--show-error', '--location', '--connect-timeout', '10')
            $curlVersion = @(& $curl -q --version)
            $supportsParallel = $curlVersion -and $curlVersion[0] -match '^curl (\d+\.\d+\.\d+)\b' -and [version]$Matches[1] -ge [version]'7.66.0'
            if ($supportsParallel) {
                & $curl -q --parallel --fail-early @transfer --max-time $checksumTimeout "$url.sha256" --output $checksumPath --next @transfer --max-time $binaryTimeout $url --output $download
            } else {
                & $curl -q @transfer --max-time $checksumTimeout "$url.sha256" --output $checksumPath
                if ($LASTEXITCODE -ne 0) { throw "fstack: download failed ($LASTEXITCODE)" }
                & $curl -q @transfer --max-time $binaryTimeout $url --output $download
            }
            if ($LASTEXITCODE -ne 0) { throw "fstack: download failed ($LASTEXITCODE)" }
            $digest = Get-RuntimeHash $download
            $checksum = [IO.File]::ReadAllText($checksumPath).TrimEnd("`r", "`n")
            if ($checksum -cne "$digest  $asset" -or ([IO.FileInfo]::new($download)).Length -eq 0) {
                throw 'fstack: runtime checksum mismatch'
            }
            try {
                [IO.File]::Move($download, $binary)
            } catch [IO.IOException] {
                if (!(Test-RuntimeFile $binary) -or (Get-RuntimeHash $binary) -cne $digest) { throw }
            }
        } finally {
            [IO.Directory]::Delete($staging, $true)
        }
    }
}

if (!(Test-RuntimeFile $binary)) {
    if ($RuntimePath) { return }
    throw 'fstack: open a chat with the trusted hook or invoke this script with -InstallRuntime'
}
if ($InstallRuntime -or $RuntimePath) {
    $binary
    return
}
& $binary --package $package @args
exit $LASTEXITCODE
