[CmdletBinding()]
param([string]$VerifyArchive)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath.TrimEnd('\')
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$archivePrefix = 'DualTopoFill/'
$auditPrefix = 'research_audit/'
$files = [Collections.Generic.SortedDictionary[string,object]]::new([StringComparer]::Ordinal)
$gaps = [Collections.Generic.List[object]]::new()

function Get-ByteHash([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Get-FileDigest([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $inputStream = [IO.File]::OpenRead($Path)
    try {
        [BitConverter]::ToString($sha.ComputeHash($inputStream)).Replace('-', '').ToLowerInvariant()
    } finally {
        $inputStream.Dispose()
        $sha.Dispose()
    }
}

function Get-RelativePath([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    if (!$full.StartsWith($projectRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Path is outside the project'
    }
    $full.Substring($projectRoot.Length + 1).Replace('\', '/')
}

function Test-SafeName([string]$Name) {
    $Name -and $Name -notmatch '(^/|\\|:|[\x00-\x1f]|(^|/)\.\.?(/|$)|//|/$)'
}

function Get-LocalItem([string]$Relative) {
    if (!(Test-SafeName $Relative)) { throw "Unsafe project-relative path $Relative" }
    $path = $projectRoot
    foreach ($part in $Relative.Split('/')) {
        $path = Join-Path $path $part
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if (!$item -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return }
    }
    $item
}

function Read-Text([byte[]]$Bytes) {
    $stream = [IO.MemoryStream]::new($Bytes, $false)
    $reader = [IO.StreamReader]::new($stream, $utf8, $true)
    try { $reader.ReadToEnd() } finally { $reader.Dispose() }
}

function ConvertTo-JsonBytes($Object) {
    ,$utf8.GetBytes((ConvertTo-Json -InputObject $Object -Depth 100) + "`n")
}

function Add-Gap([string]$Area, [string]$Detail, [bool]$Required = $false) {
    $safe = Protect-Text $Detail -MachineMetadata
    if (Test-SensitiveText $safe) { $safe = 'Diagnostic detail withheld after credential screening' }
    $gaps.Add([ordered]@{area = $Area; detail = $safe; required = $Required})
}

function Test-SensitiveText([string]$Text) {
    $Text -match ('(?im)-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|' +
        '\b(?:gh[pousr]_[a-z0-9]{30,}|github_pat_[a-z0-9_]{30,}|sk-(?:proj-|live-)?[a-z0-9_-]{24,}|xox[baprs]-[a-z0-9-]{20,}|AKIA[A-Z0-9]{16})\b|' +
        '\bAuthorization\s*[:=]\s*Bearer\s+[a-z0-9._-]{16,}|https?://[^/\s@:]+:[^/\s@]+@|' +
        '(?:^|[\s"{,;])(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret)["'']?\s*[:=]\s*["'']?[a-z0-9+/_-]{12,}')
}

function Protect-Text([string]$Text, [switch]$MachineMetadata) {
    if ($MachineMetadata) {
        foreach ($root in @($projectRoot.Replace('\', '\\'), $projectRoot, $projectRoot.Replace('\', '/'))) {
            $Text = [regex]::Replace($Text, [regex]::Escape($root), '<PROJECT_ROOT>', 'IgnoreCase')
        }
    }
    $Text -replace '(?i)(?:[a-z]:[\\/]+Users[\\/]+|/(?:home|Users)/)[^\\/\r\n"''<>]+', '<USER_PROFILE>'
}

function Add-Payload([string]$Relative, [byte[]]$Bytes, [string]$Category, [string]$SourceHash = '') {
    if (!(Test-SafeName $Relative)) { throw "Invalid archive path $Relative" }
    $hash = Get-ByteHash $Bytes
    $files.Add($Relative, [pscustomobject]@{
        Bytes = $Bytes
        Record = [ordered]@{path = $Relative; category = $Category; bytes = $Bytes.LongLength; sha256 = $hash}
    })
    if ($SourceHash -and $SourceHash -ne $hash) {
        $files[$Relative].Record['original_sha256'] = $SourceHash
    }
}

function Add-Json([string]$Relative, $Value, [string]$Category) {
    $json = Protect-Text (ConvertTo-Json -InputObject $Value -Depth 100) -MachineMetadata
    if (Test-SensitiveText $json) {
        Add-Gap $Category "Generated metadata was withheld after credential screening for $Relative" $true
        return
    }
    Add-Payload $Relative ($utf8.GetBytes($json + "`n")) $Category
}

$blockedNames = @(
    '.git', '.svn', '.vs', '.venv', '__pycache__', '.pytest_cache', '.mypy_cache', 'node_modules',
    '.codex', '.agents', '.aws', '.ssh', 'temp', 'tmp', 'build', 'results', 'evidence', 'CMakeFiles',
    'benchmark_data', 'doc/refs', 'real_data/reports', 'benchmark.local.toml',
    'CMakeCache.txt', 'CMakeUserPresets.json', 'compile_commands.json',
    'cmake_install.cmake', 'CTestTestfile.cmake'
)

function Test-Excluded([string]$Relative) {
    foreach ($part in $Relative.Split('/')) {
        if ($part -in $blockedNames -or $part -match
            '^(?:\.env(?:\..*)?|(?:secrets?|credentials?)(?:\..*)?|id_(?:rsa|dsa|ecdsa|ed25519)(?:\..*)?|.*\.(?:local\.(?:toml|json|yaml|yml)|pfx|pem|key|kdbx|tmp|partial))$') {
            return $true
        }
    }
    $Relative -match '^(?:doc/refs|real_data/reports)(?:/|$)'
}

function Get-ProjectFiles([IO.DirectoryInfo]$Directory, [string]$ProfilePrefix = '') {
    foreach ($item in Get-ChildItem -LiteralPath $Directory.FullName -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $relative = Get-RelativePath $item.FullName
        $screened = if ($ProfilePrefix) { $relative.Substring($ProfilePrefix.Length + 1) } else { $relative }
        if (Test-Excluded $screened) { continue }
        if ($item.PSIsContainer) { Get-ProjectFiles $item $ProfilePrefix } else { $item }
    }
}

function Add-ProjectFile([IO.FileInfo]$File, [string]$Category, [switch]$Binary) {
    $relative = Get-RelativePath $File.FullName
    $bytes = [IO.File]::ReadAllBytes($File.FullName)
    $hash = Get-ByteHash $bytes
    if (!$Binary) {
        try { $text = Read-Text $bytes } catch [Text.DecoderFallbackException] {
            Add-Gap $Category "Text encoding could not be screened for $relative" $true
            return
        }
        if (Test-SensitiveText $text) {
            Add-Gap $Category "Credential screening withheld $relative" $true
            return
        }
        $safe = Protect-Text $text
        if ($safe -cne $text) { $bytes = $utf8.GetBytes($safe) }
    }
    Add-Payload $relative $bytes $Category $hash
}

function Test-OptimizationArchive([string]$Path) {
    $archive = [IO.Compression.ZipFile]::Open($Path, [IO.Compression.ZipArchiveMode]::Read, [Text.Encoding]::UTF8)
    try {
        $entries = [Collections.Generic.Dictionary[string,object]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($entry in $archive.Entries) {
            if (!$entry.FullName.StartsWith($archivePrefix, [StringComparison]::Ordinal) -or
                !(Test-SafeName $entry.FullName)) { throw "Unsafe ZIP entry $($entry.FullName)" }
            $entries.Add($entry.FullName.Substring($archivePrefix.Length), $entry)
        }
        $manifestPath = $auditPrefix + 'package_manifest.json'
        $checksumPath = $auditPrefix + 'SHA256SUMS.txt'
        if (!$entries.ContainsKey($manifestPath) -or !$entries.ContainsKey($checksumPath)) {
            throw 'Package manifest or checksums are missing'
        }
        $checksums = @{}
        $reader = [IO.StreamReader]::new($entries[$checksumPath].Open(), $utf8)
        try {
            while ($null -ne ($line = $reader.ReadLine())) {
                if ($line -notmatch '^([0-9a-f]{64})  (.+)$' -or !(Test-SafeName $Matches[2])) {
                    throw 'Malformed SHA-256 index'
                }
                if ($checksums.ContainsKey($Matches[2])) { throw 'Duplicate checksum path' }
                $checksums[$Matches[2]] = $Matches[1]
            }
        } finally { $reader.Dispose() }
        if ($entries.Count -ne ($checksums.Count + 1) -or $checksums.ContainsKey($checksumPath)) {
            throw 'ZIP entries and checksum index differ'
        }
        $reader = [IO.StreamReader]::new($entries[$manifestPath].Open(), $utf8)
        try { $manifest = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        if ($manifest.schema_version -ne 1 -or @($manifest.files).Count -ne ($checksums.Count - 1)) {
            throw 'Package manifest inventory differs from ZIP'
        }
        $known = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($item in $manifest.files) {
            if (!$known.Add($item.path) -or $item.path -in @($manifestPath, $checksumPath) -or
                !$entries.ContainsKey($item.path) -or $entries[$item.path].Length -ne $item.bytes -or
                $checksums[$item.path] -cne $item.sha256) {
                throw "Invalid manifest entry $($item.path)"
            }
        }
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            foreach ($relative in $checksums.Keys) {
                if (!$entries.ContainsKey($relative)) { throw "ZIP entry missing $relative" }
                $stream = $entries[$relative].Open()
                try {
                    $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
                    if ($digest -cne $checksums[$relative]) { throw "SHA-256 mismatch in ZIP $relative" }
                } finally { $stream.Dispose() }
            }
        } finally { $sha.Dispose() }
        [pscustomobject]@{entries = $entries.Count; status = $manifest.status}
    } finally { $archive.Dispose() }
}

if ($VerifyArchive) {
    $path = (Resolve-Path -LiteralPath $VerifyArchive).ProviderPath
    $check = Test-OptimizationArchive $path
    Write-Host "Verified $($check.entries) ZIP entries. Package status $($check.status)."
    Write-Host "SHA-256 $(Get-FileDigest $path)"
    return
}

. (Join-Path $PSScriptRoot 'pack_research.ps1')

$timestamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmss_fffffffZ', [Globalization.CultureInfo]::InvariantCulture)
$sourceExtensions = @('.c', '.h', '.cpp', '.hpp', '.cs', '.py', '.ps1', '.bat', '.cmd', '.sh',
    '.md', '.json', '.csv', '.txt', '.cmake', '.toml', '.yaml', '.yml', '.tex', '.bib', '.sty', '.cls', '.svg')
foreach ($name in @('CMakeLists.txt', 'run.py', 'README.md', 'AGENTS.md', 'requirements.txt', '.gitignore', '.gitattributes',
                   'CMakePresets.json', 'pyproject.toml', 'LICENSE', 'LICENSE.txt', 'CHANGELOG.md')) {
    $item = Get-LocalItem $name
    if ($item -and !$item.PSIsContainer) {
        Add-ProjectFile $item 'project'
    } elseif ($name -in @('CMakeLists.txt', 'run.py', 'README.md', 'AGENTS.md', 'requirements.txt')) {
        Add-Gap 'project' "Required file missing $name" $true
    }
}
foreach ($name in @('src', 'include', 'compare', 'real_data', 'tools', 'config', 'tests', 'doc', 'paper', 'standards')) {
    $directory = Get-LocalItem $name
    if (!$directory -or !$directory.PSIsContainer) {
        if ($name -notin @('tests', 'standards')) { Add-Gap 'project' "Project directory missing $name" $true }
        continue
    }
    $category = if ($name -in @('doc', 'paper', 'standards')) { 'research_document' } else { 'project' }
    foreach ($file in Get-ProjectFiles $directory) {
        $relative = Get-RelativePath $file.FullName
        if ($file.Extension -in $sourceExtensions -or $file.Name -eq 'CMakeLists.txt') {
            Add-ProjectFile $file $category
        } elseif ($name -eq 'paper' -and $relative -match '/figures/[^/]+\.pdf$') {
            Add-ProjectFile $file $category -Binary
        }
    }
}

Add-FrozenSynthetic
$evaluation = Add-LatestEvaluation
Add-Json ($auditPrefix + 'hardware.json') (Get-HardwareReport) 'hardware'
Add-Json ($auditPrefix + 'toolchain.json') (Get-ToolchainReport $evaluation) 'toolchain'
Add-Json ($auditPrefix + 'git.json') (Get-WorktreeReport) 'git'
$profiling = Add-ProfilingExports $evaluation

$manifest = [ordered]@{
    schema_version = 1
    created_utc = $timestamp
    status = if (@($gaps | Where-Object required).Count) { 'PARTIAL' } else { 'COMPLETE' }
    evaluation = if ($evaluation) { $evaluation.Index } else { $null }
    profiling = $profiling
    gaps = @($gaps.ToArray())
    exclusions = @('raw real datasets', 'local settings and credential files', 'build caches and binaries',
        'temp and previous ZIPs', 'older result directories', 'TeX build outputs and external reference PDFs',
        'opaque profiler traces')
    files = @($files.Values | ForEach-Object Record)
}
Add-Payload ($auditPrefix + 'package_manifest.json') (ConvertTo-JsonBytes $manifest) 'package_index'
$checksum = ($files.Values | ForEach-Object { "$($_.Record.sha256)  $($_.Record.path)" }) -join "`n"
Add-Payload ($auditPrefix + 'SHA256SUMS.txt') ($utf8.GetBytes($checksum + "`n")) 'package_index'

$archiveDirectory = Join-Path $projectRoot 'temp'
[void][IO.Directory]::CreateDirectory($archiveDirectory)
$directory = Get-LocalItem 'temp'
if (!$directory -or !$directory.PSIsContainer) { throw 'The output temp directory must be a real project directory' }
$archivePath = Join-Path $archiveDirectory "DualTopoFill_Optimization_$timestamp.zip"
$temporaryPath = Join-Path $archiveDirectory "$([Guid]::NewGuid().ToString('N')).partial"
$stream = [IO.File]::Open($temporaryPath, [IO.FileMode]::CreateNew)
try {
    try {
        $archive = [IO.Compression.ZipArchive]::new($stream, [IO.Compression.ZipArchiveMode]::Create, $true)
        try {
            foreach ($relative in $files.Keys) {
                $item = $files[$relative]
                $entry = $archive.CreateEntry($archivePrefix + $relative, [IO.Compression.CompressionLevel]::Optimal)
                $output = $entry.Open()
                try { $output.Write($item.Bytes, 0, $item.Bytes.Length) } finally { $output.Dispose() }
            }
        } finally { $archive.Dispose() }
    } finally { $stream.Dispose() }
    $check = Test-OptimizationArchive $temporaryPath
    [IO.File]::Move($temporaryPath, $archivePath)
} finally {
    if ([IO.File]::Exists($temporaryPath)) { Remove-Item -LiteralPath $temporaryPath -Force }
}

Write-Host "Verified $($check.entries) ZIP entries. Package status $($check.status)."
Write-Host $archivePath
Write-Host "SHA-256 $(Get-FileDigest $archivePath)"
foreach ($gap in $gaps) { Write-Warning "$($gap.area): $($gap.detail)" }
if ($check.status -ne 'COMPLETE') { exit 2 }
