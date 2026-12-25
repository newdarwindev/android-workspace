[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ArtifactDirectory,

    [string]$Sha256SumsPath,
    [string]$BuildMetadataPath,
    [string]$ReportPath,

    [switch]$InstallPerUser,
    [switch]$ExportScreenshots,
    [string]$ScreenshotExportDirectory,

    [ValidateRange(10, 900)]
    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = 'Stop'
$script:FailureCode = 'verification_failed'
$script:Report = [ordered]@{
    schema_version = 1
    status = 'running'
    generated_utc = [DateTime]::UtcNow.ToString('o')
    version = $null
    revision = $null
    platform = 'windows'
    architecture = 'x86_64'
    build_metadata_sha256 = $null
    packages = [ordered]@{
        windows_installer_filename = $null
        windows_portable_filename = $null
        windows_installer_sha256 = $null
        windows_portable_sha256 = $null
    }
    checks = [ordered]@{
        portable_archive = 'not_run'
        version = 'not_run'
        self_test = 'not_run'
        synthetic_capture_1366x768 = 'not_run'
        synthetic_capture_1920x1080 = 'not_run'
        synthetic_capture_1920x1080_125 = 'not_requested'
        synthetic_capture_1920x1080_150 = 'not_requested'
        screenshot_export = 'not_requested'
        per_user_install = 'not_requested'
    }
    screenshots = [ordered]@{
        '1366x768' = $null
        '1920x1080' = $null
        '1920x1080-125' = $null
        '1920x1080-150' = $null
    }
    live_device_test = 'not_run'
    network_test = 'not_run'
    failure_code = $null
}

function Stop-Verification {
    param([string]$Code)
    if ($Code -match '^[a-z0-9_]+$') {
        $script:FailureCode = $Code
    }
    throw 'verification failed'
}

function Get-FullPath {
    param([string]$Path)
    return [System.IO.Path]::GetFullPath($Path)
}

function Assert-LocalPath {
    param([string]$Path, [string]$Code)
    $full = Get-FullPath $Path
    if ($full.StartsWith('\\') -or $full.StartsWith('//')) {
        Stop-Verification $Code
    }
    return $full
}

function Assert-NoReparseAncestors {
    param([string]$Path, [string]$Code)
    $current = Get-FullPath $Path
    while (-not [string]::IsNullOrWhiteSpace($current)) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force -ErrorAction Stop
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                Stop-Verification $Code
            }
        }
        $parent = [System.IO.Directory]::GetParent($current)
        if ($null -eq $parent -or $parent.FullName -eq $current) { break }
        $current = $parent.FullName
    }
}

function Assert-NoReparseTree {
    param([string]$Root, [string]$Code)
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($Root)
    while ($pending.Count -gt 0) {
        $directory = $pending.Pop()
        foreach ($item in Get-ChildItem -LiteralPath $directory -Force) {
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                Stop-Verification $Code
            }
            if ($item.PSIsContainer) { $pending.Push($item.FullName) }
        }
    }
}

function Assert-NotReparsePoint {
    param([string]$Path, [string]$Code)
    if (-not (Test-Path -LiteralPath $Path)) { Stop-Verification $Code }
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        Stop-Verification $Code
    }
    return $item
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-ArtifactName {
    param($Value)
    if ($Value -is [string]) {
        return $Value
    }
    if ($null -ne $Value.filename) {
        return [string]$Value.filename
    }
    if ($null -ne $Value.file) {
        return [string]$Value.file
    }
    Stop-Verification 'build_metadata_invalid'
}

function Resolve-ManifestFile {
    param([string]$Root, [string]$Name, [string]$Code)
    if ([string]::IsNullOrWhiteSpace($Name) -or
        [System.IO.Path]::IsPathRooted($Name) -or
        $Name -match '[/\\:]' -or
        $Name -in @('.', '..') -or
        $Name -match '[\x00-\x1f]') {
        Stop-Verification $Code
    }
    $candidate = Get-FullPath (Join-Path $Root $Name)
    $prefix = $Root.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $candidate.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Verification $Code
    }
    $item = Assert-NotReparsePoint $candidate $Code
    if (-not $item.PSIsContainer) {
        return $candidate
    }
    Stop-Verification $Code
}

function Read-ExpectedHashes {
    param([string]$Path)
    $result = @{}
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -notmatch '^\s*([0-9a-fA-F]{64})\s+\*?([^\s].*?)\s*$') {
            Stop-Verification 'sha256sums_invalid'
        }
        $name = $Matches[2]
        if ($name -match '[/\\:]' -or $name -in @('.', '..')) {
            Stop-Verification 'sha256sums_invalid'
        }
        $key = $name.ToLowerInvariant()
        if ($result.ContainsKey($key)) {
            Stop-Verification 'sha256sums_duplicate'
        }
        $result[$key] = $Matches[1].ToLowerInvariant()
    }
    return $result
}

function Test-PrivatePayloadName {
    param([string]$Name)
    $segments = $Name.Replace('\', '/').Split('/')
    foreach ($segment in $segments) {
        $lower = $segment.ToLowerInvariant()
        if ($lower -in @('.android', '.ssh', 'pairing', 'pairings', 'credentials')) {
            return $true
        }
        if ($lower -in @('adbkey', 'adbkey.pub', 'known_hosts', 'devices.json', 'wireless.json', 'id_rsa', 'id_ed25519')) {
            return $true
        }
        if ($lower.StartsWith('sound-before-') -or $lower.EndsWith('.pem') -or
            $lower.EndsWith('.p12') -or $lower.EndsWith('.pfx') -or $lower.EndsWith('.key')) {
            return $true
        }
    }
    return $false
}

function Get-ZipEntryHash {
    param($Entry)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = $Entry.Open()
    try {
        $hash = $sha.ComputeHash($stream)
        return ([System.BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant())
    }
    finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Read-And-ValidatePortableArchive {
    param([string]$ZipPath, [string]$ExpectedVersion)
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $seen = @{}
        $entryMap = @{}
        [long]$totalLength = 0
        foreach ($entry in $archive.Entries) {
            $name = $entry.FullName
            $trimmedName = $name.TrimEnd('/')
            $segments = @($trimmedName.Split('/'))
            if ($name.Contains('\') -or $name.StartsWith('/') -or $name.Contains(':') -or
                $name -match '[\x00-\x1f]' -or
                ($segments | Where-Object { $_ -in @('', '.', '..') }).Count -gt 0 -or
                (Test-PrivatePayloadName $name)) {
                Stop-Verification 'portable_path_unsafe'
            }
            $unixMode = ($entry.ExternalAttributes -shr 16) -band 0xF000
            if ($unixMode -notin @(0, 0x8000, 0x4000)) {
                Stop-Verification 'portable_symlink_rejected'
            }
            $key = $name.ToLowerInvariant()
            if ($seen.ContainsKey($key)) {
                Stop-Verification 'portable_duplicate_path'
            }
            $seen[$key] = $true
            if ($entry.Length -gt 536870912) {
                Stop-Verification 'portable_entry_too_large'
            }
            $totalLength += $entry.Length
            if ($totalLength -gt 2147483648) {
                Stop-Verification 'portable_archive_too_large'
            }
            if (-not $name.EndsWith('/')) {
                $entryMap[$key] = $entry
            }
        }
        $manifestEntry = $archive.GetEntry('android-workspace-package.json')
        if ($null -eq $manifestEntry) {
            Stop-Verification 'portable_metadata_missing'
        }
        $reader = [System.IO.StreamReader]::new($manifestEntry.Open())
        try { $metadata = $reader.ReadToEnd() | ConvertFrom-Json }
        finally { $reader.Dispose() }
        if ($metadata.schema_version -ne 1 -or $metadata.product -ne 'Android Workspace' -or
            $metadata.version -ne $ExpectedVersion -or $metadata.platform -ne 'windows' -or
            $metadata.architecture -ne 'x86_64' -or $metadata.launch_executable -ne 'AndroidWorkspace.exe') {
            Stop-Verification 'portable_metadata_mismatch'
        }
        $manifestNames = @{}
        foreach ($file in $metadata.files) {
            $name = [string]$file.path
            $segments = @($name.Split('/'))
            if ([string]::IsNullOrWhiteSpace($name) -or $name.Contains('\') -or
                $name.StartsWith('/') -or $name.Contains(':') -or
                ($segments | Where-Object { $_ -in @('', '.', '..') }).Count -gt 0 -or
                (Test-PrivatePayloadName $name)) {
                Stop-Verification 'portable_metadata_path_unsafe'
            }
            $key = $name.ToLowerInvariant()
            if ($manifestNames.ContainsKey($key) -or -not $entryMap.ContainsKey($key)) {
                Stop-Verification 'portable_metadata_mismatch'
            }
            $manifestNames[$key] = $true
            $entry = $entryMap[$key]
            if ($entry.Length -ne [long]$file.size -or
                (Get-ZipEntryHash $entry) -ne ([string]$file.sha256).ToLowerInvariant()) {
                Stop-Verification 'portable_payload_hash_mismatch'
            }
        }
        if ($manifestNames.Count -ne ($entryMap.Count - 1) -or
            -not $manifestNames.ContainsKey('androidworkspace.exe')) {
            Stop-Verification 'portable_payload_inventory_mismatch'
        }
        return $archive
    }
    catch {
        $archive.Dispose()
        throw
    }
}

function New-PrivateDirectory {
    param([string]$Path)
    [void][System.IO.Directory]::CreateDirectory($Path)
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
    $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
        $sid,
        [System.Security.AccessControl.FileSystemRights]::FullControl,
        [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit,
        [System.Security.AccessControl.PropagationFlags]::None,
        [System.Security.AccessControl.AccessControlType]::Allow
    )
    [void]$acl.AddAccessRule($rule)
    [System.IO.Directory]::SetAccessControl($Path, $acl)
    [void](Assert-NotReparsePoint $Path 'temporary_directory_invalid')
}

function Expand-PortableSafely {
    param($Archive, [string]$Destination)
    New-PrivateDirectory $Destination
    $rootPrefix = (Get-FullPath $Destination).TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    foreach ($entry in $Archive.Entries) {
        if ($entry.FullName.EndsWith('/')) { continue }
        $target = Get-FullPath (Join-Path $Destination ($entry.FullName.Replace('/', [System.IO.Path]::DirectorySeparatorChar)))
        if (-not $target.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            Stop-Verification 'portable_path_unsafe'
        }
        $parent = [System.IO.Path]::GetDirectoryName($target)
        if (-not [System.IO.Directory]::Exists($parent)) {
            [void][System.IO.Directory]::CreateDirectory($parent)
        }
        $source = $entry.Open()
        try {
            $destinationStream = [System.IO.FileStream]::new(
                $target,
                [System.IO.FileMode]::CreateNew,
                [System.IO.FileAccess]::Write,
                [System.IO.FileShare]::None
            )
            try { $source.CopyTo($destinationStream) }
            finally { $destinationStream.Dispose() }
        }
        finally { $source.Dispose() }
    }
}

function ConvertTo-QuotedArgument {
    param([string]$Value)
    if ($Value.Contains('"')) { Stop-Verification 'argument_invalid' }
    return '"' + $Value + '"'
}

function Invoke-ProcessCheck {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [string]$SandboxDirectory,
        [switch]$RawArguments
    )
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $Executable
    if ($RawArguments) {
        if (($Arguments -join ' ').Contains('"')) { Stop-Verification 'argument_invalid' }
        $start.Arguments = $Arguments -join ' '
    }
    else {
        $start.Arguments = (($Arguments | ForEach-Object { ConvertTo-QuotedArgument ([string]$_) }) -join ' ')
    }
    $start.WorkingDirectory = $WorkingDirectory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.EnvironmentVariables['LOCALAPPDATA'] = Join-Path $SandboxDirectory 'local-app-data'
    $start.EnvironmentVariables['APPDATA'] = Join-Path $SandboxDirectory 'roaming-app-data'
    $start.EnvironmentVariables['USERPROFILE'] = Join-Path $SandboxDirectory 'profile'
    $start.EnvironmentVariables['HOME'] = Join-Path $SandboxDirectory 'profile'
    $start.EnvironmentVariables['TEMP'] = Join-Path $SandboxDirectory 'temp'
    $start.EnvironmentVariables['TMP'] = Join-Path $SandboxDirectory 'temp'
    $start.EnvironmentVariables['ANDROID_HOME'] = Join-Path $SandboxDirectory 'android-home'
    $start.EnvironmentVariables['ANDROID_USER_HOME'] = Join-Path $SandboxDirectory 'android-user-home'
    $start.EnvironmentVariables['ADB_VENDOR_KEYS'] = Join-Path $SandboxDirectory 'adb-vendor-keys'
    $start.EnvironmentVariables['ANDROID_WORKSPACE_OFFLINE'] = '1'
    $start.EnvironmentVariables['ANDROID_WORKSPACE_SYNTHETIC'] = '1'
    $start.EnvironmentVariables['ANDROID_SERIAL'] = ''
    $start.EnvironmentVariables['ADB_SERVER_SOCKET'] = ''
    foreach ($directory in @('local-app-data', 'roaming-app-data', 'profile', 'temp', 'android-home', 'android-user-home', 'adb-vendor-keys')) {
        [void][System.IO.Directory]::CreateDirectory((Join-Path $SandboxDirectory $directory))
    }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    if (-not $process.Start()) {
        Stop-Verification 'process_start_failed'
    }
    try {
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { $process.Kill() } catch { }
            Stop-Verification 'process_timeout'
        }
        return [int]$process.ExitCode
    }
    finally {
        $process.Dispose()
    }
}

function Test-Png {
    param([string]$Path, [int]$ExpectedWidth, [int]$ExpectedHeight)
    $item = Assert-NotReparsePoint $Path 'screenshot_invalid'
    if ($item.PSIsContainer -or $item.Length -lt 24 -or $item.Length -gt 52428800) {
        Stop-Verification 'screenshot_invalid'
    }
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $signature = @(137, 80, 78, 71, 13, 10, 26, 10)
    for ($i = 0; $i -lt 8; $i++) {
        if ($bytes[$i] -ne $signature[$i]) { Stop-Verification 'screenshot_invalid' }
    }
    $width = ([long]$bytes[16] * 16777216) + ([long]$bytes[17] * 65536) + ([long]$bytes[18] * 256) + [long]$bytes[19]
    $height = ([long]$bytes[20] * 16777216) + ([long]$bytes[21] * 65536) + ([long]$bytes[22] * 256) + [long]$bytes[23]
    if ($width -ne $ExpectedWidth -or $height -ne $ExpectedHeight) {
        Stop-Verification 'screenshot_dimensions_mismatch'
    }
}

function Invoke-SyntheticCapture {
    param(
        [string]$Executable,
        [string]$WorkingDirectory,
        [string]$SandboxDirectory,
        [string]$Size,
        [int]$Scale = 100,
        [string]$Folder
    )
    $parts = $Size.Split('x')
    $width = [int]$parts[0]
    $height = [int]$parts[1]
    $expected = @('grid.png', 'mixed.png', 'zoom.png', 'paused.png', 'panes.png', 'idle.png', 'wireless.png', 'single.png')
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        $out = Join-Path $SandboxDirectory ('capture-' + $Folder + '-attempt-' + $attempt)
        try {
            [void][System.IO.Directory]::CreateDirectory($out)
            $arguments = @('--capture-synthetic', $out, '--size', $Size)
            if ($Scale -ne 100) {
                $arguments += @('--scale', [string]$Scale)
            }
            if ((Invoke-ProcessCheck $Executable $arguments $WorkingDirectory $SandboxDirectory) -ne 0) {
                continue
            }
            $children = @(Get-ChildItem -LiteralPath $out -Force)
            if ($children.Count -ne $expected.Count -or ($children | Where-Object { $_.PSIsContainer }).Count -gt 0) { continue }
            $actual = @($children | ForEach-Object { $_.Name })
            $internalFiles = @()
            $reportFiles = @()
            $valid = $true
            foreach ($name in $expected) {
                if ($name -cnotin $actual) { $valid = $false; break }
                $path = Join-Path $out $name
                try {
                    Test-Png $path $width $height
                    $item = Get-Item -LiteralPath $path -Force
                    $digest = Get-Sha256 $path
                }
                catch {
                    $valid = $false
                    break
                }
                $relativeName = $Folder + '/' + $name
                $internalFiles += [ordered]@{
                    source = $path
                    filename = $relativeName
                    sha256 = $digest
                    size_bytes = [long]$item.Length
                }
                $reportFiles += [ordered]@{
                    filename = $relativeName
                    sha256 = $digest
                    size_bytes = [long]$item.Length
                }
            }
            if (-not $valid) { continue }
            return [ordered]@{ attempts = $attempt; internal_files = $internalFiles; report_files = $reportFiles }
        }
        catch {
            # The second attempt always uses a new, empty output directory.
        }
    }
    $script:FailureCode = 'synthetic_capture_failed'
    throw 'verification failed'
}

function Invoke-AppSuite {
    param([string]$Executable, [string]$WorkingDirectory, [string]$SandboxDirectory, [switch]$IncludeScaled)
    if ((Invoke-ProcessCheck $Executable @('--version') $WorkingDirectory $SandboxDirectory) -ne 0) {
        Stop-Verification 'version_check_failed'
    }
    if ((Invoke-ProcessCheck $Executable @('--self-test') $WorkingDirectory $SandboxDirectory) -ne 0) {
        Stop-Verification 'self_test_failed'
    }
    $script:Report.checks.version = 'passed'
    $script:Report.checks.self_test = 'passed'
    $sets = @(
        @{ size = '1366x768'; scale = 100; folder = '1366x768'; check = 'synthetic_capture_1366x768' },
        @{ size = '1920x1080'; scale = 100; folder = '1920x1080'; check = 'synthetic_capture_1920x1080' }
    )
    if ($IncludeScaled) {
        $sets += @(
            @{ size = '1920x1080'; scale = 125; folder = '1920x1080-125'; check = 'synthetic_capture_1920x1080_125' },
            @{ size = '1920x1080'; scale = 150; folder = '1920x1080-150'; check = 'synthetic_capture_1920x1080_150' }
        )
    }
    $script:CapturedSets = @()
    foreach ($set in $sets) {
        $capture = Invoke-SyntheticCapture $Executable $WorkingDirectory $SandboxDirectory $set.size $set.scale $set.folder
        $script:Report.screenshots[$set.folder] = [ordered]@{
            attempts = $capture.attempts
            files = $capture.report_files
        }
        $script:Report.checks[$set.check] = 'passed'
        $script:CapturedSets += [ordered]@{ folder = $set.folder; files = $capture.internal_files }
    }
}

function Export-CapturedScreenshots {
    param([string]$Destination)
    if ([string]::IsNullOrWhiteSpace($Destination)) {
        Stop-Verification 'screenshot_export_directory_missing'
    }
    $target = Resolve-ScreenshotExportTarget $Destination
    [void][System.IO.Directory]::CreateDirectory($target)
    foreach ($set in $script:CapturedSets) {
        $folder = Join-Path $target $set.folder
        [void][System.IO.Directory]::CreateDirectory($folder)
        foreach ($file in $set.files) {
            $name = [System.IO.Path]::GetFileName([string]$file.filename)
            $destination = Join-Path $folder $name
            if ([System.IO.File]::Exists($destination)) {
                Stop-Verification 'screenshot_export_collision'
            }
            Copy-Item -LiteralPath $file.source -Destination $destination
            if ((Get-Sha256 $destination) -ne $file.sha256) {
                Stop-Verification 'screenshot_export_hash_mismatch'
            }
        }
    }
}

function Resolve-ScreenshotExportTarget {
    param([string]$Destination)
    if ([string]::IsNullOrWhiteSpace($Destination) -or $Destination -match '(^|[\\/])\.\.([\\/]|$)') {
        Stop-Verification 'screenshot_export_path_unsafe'
    }
    $target = Assert-LocalPath $Destination 'screenshot_export_path_unsafe'
    $parent = [System.IO.Path]::GetDirectoryName($target)
    $rootPrefix = $artifactRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if ($parent -ine $artifactRoot -or
        -not $target.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        [System.IO.Directory]::Exists($target) -or [System.IO.File]::Exists($target)) {
        Stop-Verification 'screenshot_export_path_unsafe'
    }
    Assert-NoReparseAncestors $parent 'screenshot_export_path_unsafe'
    return $target
}

function Assert-NoExistingInstall {
    $key = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace'
    foreach ($hive in @('HKCU:', 'HKLM:')) {
        $path = Join-Path $hive $key
        if (Test-Path -LiteralPath $path) {
            Stop-Verification 'existing_installation_refused'
        }
    }
}

function Invoke-PerUserInstallerCheck {
    param([string]$InstallerPath, [string]$SandboxDirectory, [string]$TestRoot)
    Assert-NoExistingInstall
    $installDirectory = Join-Path $TestRoot 'fresh-per-user-install'
    if (Test-Path -LiteralPath $installDirectory) {
        Stop-Verification 'install_directory_not_fresh'
    }
    if ($installDirectory.Contains('"')) { Stop-Verification 'install_directory_invalid' }
    # NSIS requires an unquoted /D= value at the end, including paths with spaces.
    $raw = '/S /VERIFY-FRESH /D=' + $installDirectory
    if ((Invoke-ProcessCheck $InstallerPath @($raw) $TestRoot $SandboxDirectory -RawArguments) -ne 0) {
        Stop-Verification 'installer_exit_failed'
    }
    $installedExe = Join-Path $installDirectory 'AndroidWorkspace.exe'
    if (-not (Test-Path -LiteralPath $installedExe -PathType Leaf)) {
        Stop-Verification 'installer_payload_missing'
    }
    [void](Assert-NotReparsePoint $installedExe 'installer_payload_invalid')
    if ((Invoke-ProcessCheck $installedExe @('--version') $installDirectory $SandboxDirectory) -ne 0 -or
        (Invoke-ProcessCheck $installedExe @('--self-test') $installDirectory $SandboxDirectory) -ne 0) {
        Stop-Verification 'installed_app_check_failed'
    }
    $uninstaller = Join-Path $installDirectory 'uninstall.exe'
    if (-not (Test-Path -LiteralPath $uninstaller -PathType Leaf)) {
        Stop-Verification 'uninstaller_missing'
    }
    # NSIS parses /S as a raw switch. Keep the working directory outside
    # the installation so Windows can remove it while the test is running.
    if ((Invoke-ProcessCheck $uninstaller @('/S') $TestRoot $SandboxDirectory -RawArguments) -ne 0) {
        Stop-Verification 'uninstall_exit_failed'
    }
    # The NSIS bootstrap process can exit while its temporary child finishes.
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ((Test-Path -LiteralPath $installDirectory) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 200
    }
    if (Test-Path -LiteralPath $installDirectory) {
        Stop-Verification 'uninstall_left_install_directory'
    }
    foreach ($hive in @('HKCU:', 'HKLM:')) {
        if (Test-Path -LiteralPath (Join-Path $hive 'Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace')) {
            Stop-Verification 'uninstall_left_registry_entry'
        }
    }
    $script:Report.checks.per_user_install = 'passed'
}

function Write-StatusReport {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    $script:Report.generated_utc = [DateTime]::UtcNow.ToString('o')
    $json = $script:Report | ConvertTo-Json -Depth 8
    [System.IO.File]::WriteAllText($Path, $json + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
}

$artifactRoot = $null
$reportFile = $null
$testRoot = $null
$archive = $null
$success = $false
try {
    if (-not [System.Environment]::Is64BitProcess) {
        Stop-Verification 'powershell_x64_required'
    }
    $artifactRoot = Assert-LocalPath $ArtifactDirectory 'artifact_directory_invalid'
    Assert-NoReparseAncestors $artifactRoot 'artifact_directory_invalid'
    $rootItem = Assert-NotReparsePoint $artifactRoot 'artifact_directory_invalid'
    if (-not $rootItem.PSIsContainer) { Stop-Verification 'artifact_directory_invalid' }
    $volumeRoot = [System.IO.Path]::GetPathRoot($artifactRoot).TrimEnd([System.IO.Path]::DirectorySeparatorChar)
    if ($artifactRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) -eq $volumeRoot) {
        Stop-Verification 'artifact_directory_unsafe'
    }
    if ([string]::IsNullOrWhiteSpace($ReportPath)) { $ReportPath = Join-Path $artifactRoot 'verification-status.json' }
    $candidateReport = Assert-LocalPath $ReportPath 'report_path_unsafe'
    $reportParent = [System.IO.Path]::GetDirectoryName($candidateReport)
    $artifactPrefix = $artifactRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $candidateReport.StartsWith($artifactPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Verification 'report_path_unsafe'
    }
    Assert-NoReparseAncestors $reportParent 'report_directory_invalid'
    if (-not [System.IO.Directory]::Exists($reportParent)) { Stop-Verification 'report_directory_missing' }
    [void](Assert-NotReparsePoint $reportParent 'report_directory_invalid')
    if ([System.IO.File]::Exists($candidateReport) -or [System.IO.Directory]::Exists($candidateReport)) {
        Stop-Verification 'report_already_exists'
    }
    $reportFile = $candidateReport

    if ([string]::IsNullOrWhiteSpace($Sha256SumsPath)) { $Sha256SumsPath = Join-Path $artifactRoot 'SHA256SUMS' }
    if ([string]::IsNullOrWhiteSpace($BuildMetadataPath)) { $BuildMetadataPath = Join-Path $artifactRoot 'build.json' }
    $sumsPath = Assert-LocalPath $Sha256SumsPath 'sha256sums_invalid'
    $buildPath = Assert-LocalPath $BuildMetadataPath 'build_metadata_invalid'
    Assert-NoReparseAncestors $sumsPath 'sha256sums_invalid'
    Assert-NoReparseAncestors $buildPath 'build_metadata_invalid'
    [void](Assert-NotReparsePoint $sumsPath 'sha256sums_missing')
    [void](Assert-NotReparsePoint $buildPath 'build_metadata_missing')

    $build = [System.IO.File]::ReadAllText($buildPath) | ConvertFrom-Json
    if ($build.version -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-preview\.(0|[1-9][0-9]*))?$' -or
        $build.revision -notmatch '^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$') {
        Stop-Verification 'build_metadata_invalid'
    }
    $script:Report.version = [string]$build.version
    $script:Report.revision = ([string]$build.revision).ToLowerInvariant()
    $script:Report.build_metadata_sha256 = Get-Sha256 $buildPath
    $expectedInstaller = 'android-workspace-' + $build.version + '-windows-x86_64-setup.exe'
    $expectedPortable = 'android-workspace-' + $build.version + '-windows-x86_64.zip'
    $installerName = Get-ArtifactName $build.artifacts.'windows-installer'
    $portableName = Get-ArtifactName $build.artifacts.'windows-portable'
    if ($installerName -cne $expectedInstaller -or $portableName -cne $expectedPortable) {
        Stop-Verification 'build_artifact_mapping_invalid'
    }
    $sums = Read-ExpectedHashes $sumsPath
    if (-not $sums.ContainsKey($installerName.ToLowerInvariant()) -or
        -not $sums.ContainsKey($portableName.ToLowerInvariant())) {
        Stop-Verification 'package_hash_missing'
    }
    $installerPath = Resolve-ManifestFile $artifactRoot $installerName 'installer_missing'
    $portablePath = Resolve-ManifestFile $artifactRoot $portableName 'portable_missing'
    $installerHash = Get-Sha256 $installerPath
    $portableHash = Get-Sha256 $portablePath
    if ($installerHash -ne $sums[$installerName.ToLowerInvariant()] -or
        $portableHash -ne $sums[$portableName.ToLowerInvariant()]) {
        Stop-Verification 'package_hash_mismatch'
    }
    $script:Report.packages.windows_installer_sha256 = $installerHash
    $script:Report.packages.windows_portable_sha256 = $portableHash
    $script:Report.packages.windows_installer_filename = $installerName
    $script:Report.packages.windows_portable_filename = $portableName

    if ($ExportScreenshots -and [string]::IsNullOrWhiteSpace($ScreenshotExportDirectory)) {
        $ScreenshotExportDirectory = Join-Path $artifactRoot ('synthetic-screenshots-' + $build.version + '-' + $script:Report.revision)
    }
    if (-not $ExportScreenshots -and -not [string]::IsNullOrWhiteSpace($ScreenshotExportDirectory)) {
        Stop-Verification 'screenshot_export_requires_opt_in'
    }
    if ($ExportScreenshots) {
        $ScreenshotExportDirectory = Resolve-ScreenshotExportTarget $ScreenshotExportDirectory
    }

    $tempBase = [System.IO.Path]::GetTempPath()
    Assert-LocalPath $tempBase 'temporary_directory_invalid' | Out-Null
    Assert-NoReparseAncestors $tempBase 'temporary_directory_invalid'
    $testRoot = Join-Path $tempBase ('android-workspace-verify-' + [Guid]::NewGuid().ToString('N'))
    if (Test-Path -LiteralPath $testRoot) { Stop-Verification 'temporary_directory_collision' }
    New-PrivateDirectory $testRoot
    [System.IO.File]::WriteAllText((Join-Path $testRoot '.android-workspace-verification-root'), [Guid]::NewGuid().ToString('N'), [System.Text.UTF8Encoding]::new($false))
    $sandbox = Join-Path $testRoot 'sandbox'
    New-PrivateDirectory $sandbox
    $archive = Read-And-ValidatePortableArchive $portablePath ([string]$build.version)
    $unpacked = Join-Path $testRoot 'portable'
    Expand-PortableSafely $archive $unpacked
    $archive.Dispose()
    $archive = $null
    $portableExe = Join-Path $unpacked 'AndroidWorkspace.exe'
    if (-not (Test-Path -LiteralPath $portableExe -PathType Leaf)) {
        Stop-Verification 'portable_executable_missing'
    }
    Invoke-AppSuite $portableExe $unpacked $sandbox -IncludeScaled:$ExportScreenshots
    $script:Report.checks.portable_archive = 'passed'
    if ($InstallPerUser) {
        Invoke-PerUserInstallerCheck $installerPath $sandbox $testRoot
    }
    if ($ExportScreenshots) {
        Export-CapturedScreenshots $ScreenshotExportDirectory
        $script:Report.checks.screenshot_export = 'passed'
    }
    $success = $true
    $script:Report.status = 'passed'
    $script:Report.failure_code = $null
}
catch {
    $script:Report.status = 'failed'
    $script:Report.failure_code = $script:FailureCode
}
finally {
    if ($null -ne $archive) { $archive.Dispose() }
    if ($success -and $null -ne $testRoot -and [System.IO.Directory]::Exists($testRoot)) {
        try {
            [void](Assert-NotReparsePoint $testRoot 'cleanup_root_invalid')
            if (-not [System.IO.File]::Exists((Join-Path $testRoot '.android-workspace-verification-root'))) {
                Stop-Verification 'cleanup_marker_missing'
            }
            Assert-NoReparseTree $testRoot 'cleanup_reparse_point_detected'
            Remove-Item -LiteralPath $testRoot -Recurse -Force
        }
        catch {
            $script:Report.status = 'failed'
            $script:Report.failure_code = 'cleanup_failed'
        }
    }
    if ($null -ne $reportFile) {
        try { Write-StatusReport $reportFile }
        catch {
            $script:Report.status = 'failed'
            $script:Report.failure_code = 'report_write_failed'
        }
    }
}

if ($script:Report.status -eq 'passed') {
    Write-Output 'Windows package verification passed.'
    exit 0
}
Write-Output 'Windows package verification failed; the report contains a sanitized failure code.'
exit 1
