# Evidence and environment collection for pack_project.ps1.

function Add-FrozenSynthetic {
    $dataRoot = 'datasets/synthetic'
    foreach ($name in @('README.md', 'manifest.json')) {
        $item = Get-LocalItem "$dataRoot/$name"
        if ($item) { Add-ProjectFile $item 'frozen_synthetic' }
        else { Add-Gap 'frozen_synthetic' "Missing $dataRoot/$name" $true }
    }
    if (!$files.ContainsKey("$dataRoot/manifest.json")) { return }
    $manifest = Read-Text $files["$dataRoot/manifest.json"].Bytes | ConvertFrom-Json
    if (@($manifest.files.PSObject.Properties).Count -ne 12) {
        Add-Gap 'frozen_synthetic' 'Unexpected TRSB file inventory' $true
        return
    }
    foreach ($entry in $manifest.files.PSObject.Properties) {
        if ($entry.Name -notmatch '^S0[1-6]_[a-z]+/(?:cases|expected)\.jsonl\.gz$') {
            Add-Gap 'frozen_synthetic' 'Unexpected TRSB file name' $true
            continue
        }
        $relative = "$dataRoot/$($entry.Name)"
        $file = Get-LocalItem $relative
        if (!$file -or $file.PSIsContainer) {
            Add-Gap 'frozen_synthetic' "Missing $relative" $true
            continue
        }
        $bytes = [IO.File]::ReadAllBytes($file.FullName)
        if ((Get-ByteHash $bytes) -cne $entry.Value) {
            Add-Gap 'frozen_synthetic' "SHA-256 mismatch in $relative" $true
            continue
        }
        Add-Payload $relative $bytes 'frozen_synthetic'
    }
}

function Confirm-EvaluationScope($Manifest) {
    if ($Manifest.regenerated_from) { throw 'Regenerated report' }
    if ($Manifest.schema_version -notin @(1, 2) -or $Manifest.status -ne 'PASS' -or @($Manifest.errors).Count -or
        $Manifest.protocol.mode -ne 'performance' -or $Manifest.protocol.repeats -lt 1 -or
        $Manifest.finished_utc -notmatch '^\d{8}T\d{6}_\d+Z$') { throw 'Not a completed successful performance evaluation' }
    if (($Manifest.algorithms -join ',') -cne 'SequentialPolygonFill,DualTopoFill') { throw 'Unexpected algorithms' }
    $scope = [ordered]@{polytopobench = 4796; tiger = 928; synthetic = 20516}
    foreach ($dataset in $scope.Keys) {
        $source = $Manifest.datasets.$dataset
        if ($source.status -ne 'PASS' -or $source.expected_cases -ne $scope[$dataset]) {
            throw "Incomplete full dataset $dataset"
        }
    }
    $polyTasks = @('deventer/road', 'deventer/unvegetated', 'deventer/vegetation', 'inria/building')
    $actualTasks = @($Manifest.config.effective.datasets.polytopobench.tasks | Sort-Object)
    if (($actualTasks -join ',') -cne ($polyTasks -join ',') -or
        @($Manifest.datasets.tiger.selected_counties | Sort-Object -Unique).Count -ne 58 -or
        (@($Manifest.datasets.tiger.resolutions | Sort-Object) -join ',') -ne '512,1024,2048,4096' -or
        $Manifest.datasets.tiger.composite_count -ne 232 -or $Manifest.datasets.synthetic.kind -ne 'TRSB') {
        throw 'Expected all four PolyTopoBench tasks, 58 TIGER counties with Composite, and frozen TRSB'
    }
    $profiles = @($Manifest.progress.PSObject.Properties)
    if (!$profiles.Count) { throw 'No completed compiler profile' }
    foreach ($profile in $profiles) {
        $name = $profile.Name
        $build = $Manifest.builds.$name
        if ($build.configuration -cne 'Release' -or !@($build.compiler_commands).Count -or
            $build.native_regression -ne 'PASS' -or $build.exact_and_public_api_regression -ne 'PASS') {
            throw "Release build evidence is incomplete for $name"
        }
        foreach ($dataset in $scope.Keys) {
            $result = $profile.Value.datasets.$dataset
            $timed = if ($dataset -eq 'synthetic') { 516 } else { $result.accepted }
            if ($result.status -ne 'PASS' -or $result.cases -ne $scope[$dataset] -or
                ($result.accepted + $result.rejected) -ne $result.cases -or $result.failed_jobs -ne 0 -or
                $result.timed_cases -ne $timed -or $timed -lt 1) {
                throw "Incorrectness or incomplete measurements for $dataset on $name"
            }
        }
        $composite = @($profile.Value.composite)
        if ($composite.Count -ne 232 -or @($composite.case_id | Sort-Object -Unique).Count -ne 232 -or
            @($composite | Where-Object { $_.status -ne 'PASS' -or $_.raster_sha256 -notmatch '^[0-9a-f]{64}$' }).Count) {
            throw "Incomplete Composite correctness for $name"
        }
    }
}

function Add-LatestEvaluation {
    $root = Get-LocalItem 'results'
    $skipped = [Collections.Generic.List[object]]::new()
    $candidates = @(
        if ($root -and $root.PSIsContainer) {
            foreach ($folder in Get-ChildItem -LiteralPath $root.FullName -Directory -Filter 'evaluation_*') {
                if ($folder.Name -notmatch '^evaluation_\d{8}T\d{6}_\d+Z$') { continue }
                $relative = 'results/' + $folder.Name
                try {
                    $file = Get-LocalItem "$relative/audit/manifest.json"
                    if (!$file -or $file.PSIsContainer) { throw 'Missing audit manifest' }
                    $raw = [IO.File]::ReadAllBytes($file.FullName)
                    try { $manifest = Read-Text $raw | ConvertFrom-Json }
                    catch { throw 'Audit manifest could not be parsed' }
                    Confirm-EvaluationScope $manifest
                    [pscustomobject]@{Directory = $relative; Manifest = $manifest; Hash = (Get-ByteHash $raw)}
                } catch {
                    $skipped.Add([ordered]@{directory = $relative; reason = $_.Exception.Message})
                }
            }
        }
    )

    $artifacts = @('report.md', 'comparison.csv', 'audit/rejected.csv', 'audit/execution.log') + @(
        foreach ($algorithm in @('SequentialPolygonFill', 'DualTopoFill')) {
            foreach ($dataset in @('polytopobench', 'tiger', 'synthetic')) { "$algorithm/$dataset.csv" }
        }
    )
    foreach ($candidate in $candidates | Sort-Object { $_.Manifest.finished_utc } -Descending) {
        try {
            $candidateArtifacts = @($artifacts)
            if ($candidate.Manifest.schema_version -eq 2) { $candidateArtifacts += 'audit/scan_counters.csv' }
            $payloads = @{}
            foreach ($relative in $candidateArtifacts) {
                $file = Get-LocalItem "$($candidate.Directory)/$relative"
                if (!$file -or $file.PSIsContainer) { throw "Missing $relative" }
                $bytes = [IO.File]::ReadAllBytes($file.FullName)
                $originalHash = Get-ByteHash $bytes
                if ($originalHash -cne $candidate.Manifest.artifacts_sha256.$relative) {
                    throw "SHA-256 mismatch in $relative"
                }
                $text = Read-Text $bytes
                if (Test-SensitiveText $text) { throw "Credential screening withheld $relative" }
                $safe = Protect-Text $text -MachineMetadata
                if ($safe -cne $text) {
                    if ($relative.EndsWith('.csv')) { throw "Sensitive path found in unmodified measurement data $relative" }
                    $bytes = $utf8.GetBytes($safe)
                }
                $payloads[$relative] = [pscustomobject]@{Bytes = $bytes; OriginalHash = $originalHash}
            }
            foreach ($relative in $candidateArtifacts) {
                $candidate.Manifest.artifacts_sha256.$relative = Get-ByteHash $payloads[$relative].Bytes
            }
            $safeManifest = Protect-Text (ConvertTo-Json -InputObject $candidate.Manifest -Depth 100) -MachineMetadata
            if (Test-SensitiveText $safeManifest) { throw 'Credential screening withheld the evaluation manifest' }

            foreach ($relative in $candidateArtifacts) {
                $payload = $payloads[$relative]
                Add-Payload "$($candidate.Directory)/$relative" $payload.Bytes 'evaluation' $payload.OriginalHash
            }
            Add-Payload "$($candidate.Directory)/audit/manifest.json" ($utf8.GetBytes($safeManifest + "`n")) 'evaluation' $candidate.Hash
            Write-Host "Evaluation $($candidate.Directory) passed the completeness and SHA-256 checks."
            return [pscustomobject]@{
                Directory = $candidate.Directory
                Manifest = $candidate.Manifest
                Index = [ordered]@{
                    path = $candidate.Directory
                    finished_utc = $candidate.Manifest.finished_utc
                    original_manifest_sha256 = $candidate.Hash
                    result_schema_version = $candidate.Manifest.schema_version
                    repeats = $candidate.Manifest.protocol.repeats
                    warmup = $candidate.Manifest.protocol.warmup
                    warmup_by_dataset = $candidate.Manifest.protocol.warmup_by_dataset
                    workers = $candidate.Manifest.protocol.workers
                    skipped = @($skipped.ToArray())
                }
            }
        } catch {
            $skipped.Add([ordered]@{directory = $candidate.Directory; reason = $_.Exception.Message})
        }
    }
    Add-Gap 'evaluation' 'No intact original full performance evaluation was found' $true
    foreach ($skip in $skipped) { Add-Gap 'evaluation' "$($skip.directory) $($skip.reason)" }
}

function Get-HardwareReport {
    $report = [ordered]@{
        collected_utc = [DateTime]::UtcNow.ToString('o')
        os = [ordered]@{
            platform = [Runtime.InteropServices.RuntimeInformation]::OSDescription
            architecture = [Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
        }
        cpu = [ordered]@{identifier = $env:PROCESSOR_IDENTIFIER; logical_processors = [Environment]::ProcessorCount}
        instruction_sets = [ordered]@{}
        memory = [ordered]@{}
    }
    $cpuKey = 'HKEY_LOCAL_MACHINE\HARDWARE\DESCRIPTION\System\CentralProcessor\0'
    $osKey = 'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    foreach ($entry in @(@('model', 'ProcessorNameString'), @('vendor', 'VendorIdentifier'),
                         @('reported_mhz', '~MHz'))) {
        try { $report.cpu[$entry[0]] = [Microsoft.Win32.Registry]::GetValue($cpuKey, $entry[1], $null) }
        catch { Add-Gap 'hardware.cpu' "CPU registry value $($entry[1]) was unavailable" }
    }
    if (!$report.cpu.model) { Add-Gap 'hardware.cpu' 'The CPU brand string was unavailable' }
    foreach ($entry in @(@('edition', 'EditionID'), @('display_version', 'DisplayVersion'),
                         @('build', 'CurrentBuildNumber'), @('update_revision', 'UBR'))) {
        try { $report.os[$entry[0]] = [Microsoft.Win32.Registry]::GetValue($osKey, $entry[1], $null) }
        catch { Add-Gap 'hardware.os' "Windows registry value $($entry[1]) was unavailable" }
    }
    try { Add-Type -Path (Join-Path $PSScriptRoot 'pack_hardware.cs') } catch {
        Add-Gap 'hardware' 'Could not load the native Windows hardware probes' $true
        return $report
    }
    try {
        $topology = [PackHardware]::ReadTopology()
        $report.cpu['packages'] = $topology.Packages
        $report.cpu['physical_cores'] = $topology.Cores
        $report.cpu['logical_processors'] = $topology.LogicalProcessors
        $report.cpu['topology_source'] = 'GetLogicalProcessorInformationEx'
        $report.cpu['core_configurations'] = @(
            foreach ($group in $topology.CoreTypes | Group-Object EfficiencyClass,Threads) {
                $core = $group.Group[0]
                [ordered]@{efficiency_class = $core.EfficiencyClass; threads_per_core = $core.Threads; count = $group.Count}
            }
        )
        $report.cpu['caches'] = @(
            foreach ($group in $topology.Caches | Group-Object Level,Kind,Bytes,LineBytes,Associativity,SharingLogicalProcessors) {
                $cache = $group.Group[0]
                [ordered]@{level = $cache.Level; kind = $cache.Kind; capacity_bytes = $cache.Bytes
                    line_bytes = $cache.LineBytes; ways = $cache.Associativity
                    shared_logical_processors = $cache.SharingLogicalProcessors; instances = $group.Count}
            }
        )
        if (!$report.cpu.caches.Count -or !$topology.Cores) { Add-Gap 'hardware.cpu' 'Native CPU topology was incomplete' $true }
    } catch { Add-Gap 'hardware.cpu' 'Native CPU topology and cache information were unavailable' $true }

    $features = [ordered]@{
        MMX = 3; SSE = 6; SSE2 = 10; SSE3 = 13; XSAVE = 17; RDRAND = 28; RDTSCP = 32
        SSSE3 = 36; SSE4_1 = 37; SSE4_2 = 38; AVX = 39; AVX2 = 40; AVX512F = 41; ERMS = 42
        ARM_NEON = 19; ARMV8 = 29; ARMV8_CRYPTO = 30; ARMV8_CRC32 = 31
    }
    $report.instruction_sets['source'] = 'IsProcessorFeaturePresent'
    foreach ($entry in $features.GetEnumerator()) {
        $report.instruction_sets[$entry.Key] = [PackHardware]::IsProcessorFeaturePresent([uint32]$entry.Value)
    }

    try {
        $memory = [PackHardware]::ReadMemory()
        $report.memory['installed_bytes'] = $memory.InstalledBytes
        $report.memory['os_visible_bytes'] = $memory.TotalVisibleBytes
        $report.memory['available_bytes_at_collection'] = $memory.AvailableBytesAtCollection
        $report.memory['source'] = 'GetPhysicallyInstalledSystemMemory and GlobalMemoryStatusEx'
        if (!$memory.InstalledBytes) { Add-Gap 'hardware.memory' 'Firmware-installed memory capacity was unavailable' }
    } catch { Add-Gap 'hardware.memory' 'Native physical memory information was unavailable' $true }
    try {
        $report.memory['modules'] = @(Get-CimInstance Win32_PhysicalMemory -Property Capacity,Speed,ConfiguredClockSpeed,SMBIOSMemoryType |
            ForEach-Object { [ordered]@{capacity_bytes = $_.Capacity; rated_speed = $_.Speed
                configured_speed = $_.ConfiguredClockSpeed; smbios_memory_type = $_.SMBIOSMemoryType} })
        if (!$report.memory.modules.Count) { Add-Gap 'hardware.memory' 'Windows did not report memory modules' }
    } catch { Add-Gap 'hardware.memory' 'CIM memory module type and speed were unavailable' }
    $report
}

function Get-CanonicalCompileCommands($Commands) {
    foreach ($entry in $Commands) {
        if (!$entry.directory -or !$entry.file -or (!$entry.command -and !$entry.arguments)) {
            throw 'Malformed compilation database entry'
        }
        $row = [ordered]@{}
        foreach ($field in $entry.PSObject.Properties | Sort-Object Name) {
            $row[$field.Name] = $field.Value
        }
        $row
    }
}

function Get-ToolchainReport($Evaluation) {
    $report = [ordered]@{recorded_evaluation_builds = @(); local_release_build = $null}
    if ($Evaluation) {
        $report.recorded_evaluation_builds = @(
            foreach ($profile in $Evaluation.Manifest.builds.PSObject.Properties) {
                $build = $profile.Value
                [ordered]@{profile = $profile.Name; configuration = $build.configuration; generator = $build.generator
                    compiler = $build.compiler.version; compiler_sha256 = $build.compiler.sha256; sdk = $build.compiler.sdk
                    toolset = $build.compiler.toolset; compile_command_count = @($build.compiler_commands).Count
                    compile_commands = "$($Evaluation.Directory)/audit/manifest.json builds.$($profile.Name).compiler_commands"}
            }
        )
    }
    $cache = Get-LocalItem 'build/cl/CMakeCache.txt'
    $database = Get-LocalItem 'build/cl/compile_commands.json'
    if (!$cache -or !$database) {
        Add-Gap 'toolchain' 'Current build/cl CMake cache or compilation database was unavailable' (!$Evaluation)
        return $report
    }
    $settings = [ordered]@{}
    foreach ($line in [IO.File]::ReadLines($cache.FullName)) {
        if ($line -match '^(CMAKE_(?:C_COMPILER|BUILD_TYPE|GENERATOR|MAKE_PROGRAM|(?:C|EXE_LINKER|SHARED_LINKER)_FLAGS(?:_RELEASE)?)):[^=]+=(.*)$') {
            $settings[$Matches[1]] = $Matches[2]
        }
    }
    if ($settings.CMAKE_BUILD_TYPE -cne 'Release') {
        Add-Gap 'toolchain' 'Current build/cl is not a Release build' (!$Evaluation)
        return $report
    }
    $databaseBytes = [IO.File]::ReadAllBytes($database.FullName)
    try {
        $commands = @(Get-CanonicalCompileCommands (Read-Text $databaseBytes | ConvertFrom-Json))
        if (!$commands.Count) { throw 'The compilation database is empty' }
    } catch {
        Add-Gap 'toolchain' 'The current compilation database could not be parsed' (!$Evaluation)
        return $report
    }
    $installed = $settings.CMAKE_C_COMPILER
    $identity = if ($installed -and [IO.File]::Exists($installed)) {
        [ordered]@{file_version = [Diagnostics.FileVersionInfo]::GetVersionInfo($installed).FileVersion
            sha256 = Get-FileDigest $installed}
    } else {
        Add-Gap 'toolchain' 'The configured local compiler binary was unavailable' (!$Evaluation)
        $null
    }
    $recorded = if ($Evaluation) { $Evaluation.Manifest.builds.msvc } else { $null }
    $recordedCommands = @(Get-CanonicalCompileCommands $recorded.compiler_commands)
    $matchesEvaluation = $recorded -and
        ((ConvertTo-Json -InputObject $commands -Depth 20 -Compress) -ceq
         (ConvertTo-Json -InputObject $recordedCommands -Depth 20 -Compress))
    $commandPath = if ($matchesEvaluation) { "$($Evaluation.Directory)/audit/manifest.json builds.msvc.compiler_commands" }
                   else { $auditPrefix + 'local_compile_commands.json' }
    if (!$matchesEvaluation) { Add-Json $commandPath $commands 'toolchain' }
    $report.local_release_build = [ordered]@{
        path = 'build/cl'; compiler_binary = $identity; cmake_flags = $settings
        compile_command_count = $commands.Count; original_compilation_database_sha256 = Get-ByteHash $databaseBytes
        compile_commands_match_evaluation = [bool]$matchesEvaluation; compile_commands = $commandPath
    }
    $report
}

function Invoke-GitRead([string]$Arguments) {
    $git = Get-Command git.exe -ErrorAction SilentlyContinue
    if (!$git) { throw 'Git is unavailable on PATH' }
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $git.Source
    $info.Arguments = '--no-optional-locks ' + $Arguments
    $info.WorkingDirectory = $projectRoot
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = $utf8
    $process = [Diagnostics.Process]::Start($info)
    try {
        $output = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        if ($process.ExitCode) { throw "Git read command failed with exit $($process.ExitCode)" }
        $output.Result
    } finally { $process.Dispose() }
}

function Get-WorktreeReport {
    try {
        $head = (Invoke-GitRead 'rev-parse HEAD').Trim()
        $branch = (Invoke-GitRead 'branch --show-current').Trim()
        $status = (Invoke-GitRead '-c core.quotePath=false status --porcelain=v1 -z --untracked-files=all').Split([char]0)
        $omitted = 0
        $entries = @(
            for ($index = 0; $index -lt $status.Length -and $status[$index]; $index++) {
                $record = $status[$index]
                $state = $record.Substring(0, 2)
                $path = $record.Substring(3)
                $oldPath = $null
                if ($state -match '[RC]') { $oldPath = $status[++$index] }
                if ((Test-Excluded $path) -or (Test-SensitiveText $path) -or
                    ($oldPath -and ((Test-Excluded $oldPath) -or (Test-SensitiveText $oldPath)))) {
                    $omitted++
                    continue
                }
                [ordered]@{status = $state; path = $path; previous_path = $oldPath}
            }
        )
        [ordered]@{head = $head; branch = $branch; dirty = [bool]($entries.Count + $omitted)
            workspace_status = $entries; excluded_status_entries = $omitted}
    } catch {
        Add-Gap 'git' $_.Exception.Message $true
        [ordered]@{status = 'UNAVAILABLE'}
    }
}

function Add-ProfilingExports($Evaluation) {
    $roots = @('', 'results/', 'evidence/', 'build/cl/')
    if ($Evaluation) { $roots += "$($Evaluation.Directory)/" }
    $profileFiles = [Collections.Generic.Dictionary[string,IO.FileInfo]]::new([StringComparer]::OrdinalIgnoreCase)
    $included = [Collections.Generic.List[string]]::new()
    $withheld = [Collections.Generic.List[object]]::new()
    foreach ($root in $roots) {
        $base = if ($root) { Get-LocalItem $root.TrimEnd('/') } else { Get-Item -LiteralPath $projectRoot }
        if (!$base -or !$base.PSIsContainer) { continue }
        foreach ($file in Get-ChildItem -LiteralPath $base.FullName -File) {
            if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            if ($file.Name -match ('(?i)\.(?:etl|etlx|vspx?|diagsession|speedscope\.json|profraw|profdata|' +
                                   'pstats|trace|perf|folded|cpuprofile)$|^perf\.data$|' +
                                   '^(?:profiling|profiler|perf[_-](?:counters|profile|stat))[\w.-]*\.(?:json|csv|tsv|txt|log)$')) {
                $profileFiles[(Get-RelativePath $file.FullName)] = $file
            }
        }
        foreach ($name in @('profiling', 'profiles', 'profiler', 'perf', 'traces', 'diagnostics')) {
            $relative = "$root$name"
            $directory = Get-LocalItem $relative
            if (!$directory -or !$directory.PSIsContainer) { continue }
            foreach ($file in Get-ProjectFiles $directory $relative) {
                $profileFiles[(Get-RelativePath $file.FullName)] = $file
            }
        }
    }
    foreach ($origin in $profileFiles.Keys | Sort-Object) {
        $file = $profileFiles[$origin]
        if ($file.Extension -notin @('.csv', '.tsv', '.json', '.jsonl', '.md', '.txt', '.log', '.folded', '.cpuprofile')) {
            $withheld.Add([ordered]@{path = $origin; reason = 'No inspectable text export'})
            continue
        }
        try {
            $bytes = [IO.File]::ReadAllBytes($file.FullName)
            $text = Read-Text $bytes
            if (Test-SensitiveText $text) {
                $withheld.Add([ordered]@{path = $origin; reason = 'Credential screening withheld this export'})
                continue
            }
            $safe = Protect-Text $text -MachineMetadata
            $export = $auditPrefix + 'profiling/' + $origin
            $digest = Get-ByteHash $bytes
            if ($safe -cne $text) { $bytes = $utf8.GetBytes($safe) }
            Add-Payload $export $bytes 'profiling' $digest
            $included.Add($export)
        } catch {
            $withheld.Add([ordered]@{path = $origin; reason = 'The profiling export could not be read or screened'})
        }
    }
    if (!$included.Count) { Add-Gap 'profiling' 'No standalone profiling export was available for inclusion' }
    [ordered]@{
        status = if ($included.Count) { 'INCLUDED' } elseif ($withheld.Count) { 'WITHHELD' } else { 'NOT_FOUND' }
        included = @($included.ToArray()); withheld = @($withheld.ToArray())
        evaluation_diagnostics = if ($Evaluation) { "$($Evaluation.Directory)/audit/execution.log" } else { $null }
    }
}
