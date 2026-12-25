"""Contract checks for the opt-in, offline Windows verification harness."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
VERIFY = (ROOT / "packaging" / "windows" / "verify.ps1").read_text(encoding="utf-8")
INSTALLER = (ROOT / "packaging" / "windows" / "installer.nsi").read_text(encoding="utf-8")
README = (ROOT / "packaging" / "windows" / "README.md").read_text(encoding="utf-8")


class WindowsVerificationContractTests(unittest.TestCase):
    def test_build_contract_checks_revision_and_only_windows_artifact_mappings(self):
        self.assertIn("SHA256SUMS", VERIFY)
        self.assertIn("build.json", VERIFY)
        self.assertIn("$build.revision", VERIFY)
        self.assertIn("$build.artifacts.'windows-installer'", VERIFY)
        self.assertIn("$build.artifacts.'windows-portable'", VERIFY)
        self.assertIn("windows_installer_sha256", VERIFY)
        self.assertIn("windows_portable_sha256", VERIFY)
        self.assertIn("windows_installer_filename", VERIFY)
        self.assertIn("windows_portable_filename", VERIFY)
        self.assertIn("build_metadata_sha256", VERIFY)
        self.assertNotIn("$build.platform", VERIFY)
        self.assertNotIn("$build.architecture", VERIFY)

    def test_preview_version_is_accepted_in_build_package_and_export_names(self):
        version_re = re.compile(
            r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-preview\.(0|[1-9][0-9]*))?$"
        )
        for value in ("1.0.0", "1.0.0-preview.1"):
            self.assertRegex(value, version_re)
        self.assertIn("'android-workspace-' + $build.version + '-windows-x86_64-setup.exe'", VERIFY)
        self.assertIn("'android-workspace-' + $build.version + '-windows-x86_64.zip'", VERIFY)
        self.assertIn("'synthetic-screenshots-' + $build.version + '-'", VERIFY)
        for value in ("1.0.0-preview", "1.0.0-preview.x", "01.0.0-preview.1"):
            self.assertNotRegex(value, version_re)
        self.assertIn("(?:-preview\\.(0|[1-9][0-9]*))?$", VERIFY)
        self.assertIn("@('--version')", VERIFY)

    def test_portable_archive_is_validated_before_safe_extraction(self):
        validate = VERIFY.index("function Read-And-ValidatePortableArchive")
        expand = VERIFY.index("function Expand-PortableSafely")
        main_extract = VERIFY.index("$archive = Read-And-ValidatePortableArchive")
        main_expand = VERIFY.index("Expand-PortableSafely $archive")
        self.assertLess(validate, expand)
        self.assertLess(main_extract, main_expand)
        for marker in (
            "portable_path_unsafe",
            "portable_symlink_rejected",
            "portable_duplicate_path",
            "portable_payload_hash_mismatch",
            "portable_metadata_mismatch",
        ):
            self.assertIn(marker, VERIFY)
        self.assertIn("CreateNew", VERIFY)

    def test_app_contract_and_synthetic_gallery_are_exact(self):
        for option in ("--version", "--self-test", "--capture-synthetic", "--size"):
            self.assertIn(option, VERIFY)
        self.assertIn("AndroidWorkspace.exe", VERIFY)
        names = ("grid", "mixed", "zoom", "paused", "panes", "idle", "wireless", "single")
        for size in ("1366x768", "1920x1080"):
            self.assertIn("'" + size + "'", VERIFY)
        for name in names:
            self.assertIn("'" + name + ".png'", VERIFY)
        self.assertIn("synthetic_capture_1366x768", VERIFY)
        self.assertIn("synthetic_capture_1920x1080", VERIFY)
        self.assertIn("attempt -le 2", VERIFY)
        self.assertIn("attempt-' + $attempt", VERIFY)
        self.assertIn("Get-Sha256 $path", VERIFY)
        self.assertIn("size_bytes = [long]$item.Length", VERIFY)
        self.assertIn("[switch]$ExportScreenshots", VERIFY)
        self.assertIn("[string]$ScreenshotExportDirectory", VERIFY)
        self.assertIn("'1920x1080-125'", VERIFY)
        self.assertIn("'1920x1080-150'", VERIFY)
        self.assertIn("'--scale', [string]$Scale", VERIFY)
        self.assertIn("Resolve-ScreenshotExportTarget", VERIFY)
        self.assertIn("Copy-Item -LiteralPath $file.source", VERIFY)
        self.assertIn("$name -cnotin $actual", VERIFY)
        self.assertIn("synthetic_capture_failed", VERIFY)
        self.assertIn("live_device_test = 'not_run'", VERIFY)
        self.assertIn("network_test = 'not_run'", VERIFY)
        self.assertIn("windows_installer_filename", VERIFY)
        self.assertIn("windows_portable_filename", VERIFY)

    def test_processes_get_isolated_user_data_and_no_live_tests_are_claimed(self):
        for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "ANDROID_WORKSPACE_OFFLINE", "ANDROID_WORKSPACE_SYNTHETIC"):
            self.assertIn("['" + name + "']", VERIFY)
        self.assertIn("live_device_test = 'not_run'", VERIFY)
        self.assertIn("network_test = 'not_run'", VERIFY)
        self.assertNotRegex(VERIFY, re.compile(r"Invoke-WebRequest|Start-BitsTransfer|DownloadFile|net\s+use|Start-Service", re.I))

    def test_default_is_portable_only_and_install_is_explicit_fresh_per_user(self):
        self.assertIn("[switch]$InstallPerUser", VERIFY)
        self.assertIn("if ($InstallPerUser)", VERIFY)
        self.assertIn("Assert-NoExistingInstall", VERIFY)
        self.assertIn("fresh-per-user-install", VERIFY)
        self.assertIn("/VERIFY-FRESH", VERIFY)
        self.assertIn("/D=' + $installDirectory", VERIFY)
        self.assertNotIn('/D="', VERIFY)
        self.assertIn("-RawArguments", VERIFY)
        self.assertIn("ConvertTo-QuotedArgument", VERIFY)
        self.assertIn('Var VerifyFresh', INSTALLER)
        self.assertIn('"/VERIFY-FRESH"', INSTALLER)
        self.assertIn('IfFileExists "$INSTDIR\\." 0 verify_fresh_dir_empty', INSTALLER)
        self.assertIn("The requested verification directory already exists", INSTALLER)
        self.assertIn("An Android Workspace installation already exists for this user", INSTALLER)
        self.assertIn("An all-users Android Workspace installation already exists", INSTALLER)
        self.assertIn("Invoke-PerUserInstallerCheck", VERIFY)
        self.assertIn("Invoke-ProcessCheck $uninstaller @('/S') $TestRoot $SandboxDirectory -RawArguments", VERIFY)
        self.assertNotIn("Invoke-ProcessCheck $uninstaller @('/S') $installDirectory", VERIFY)
        self.assertIn("uninstall_left_registry_entry", VERIFY)
        self.assertIn("Remove-Item -LiteralPath $testRoot -Recurse -Force", VERIFY)
        self.assertIn("if ($success -and $null -ne $testRoot", VERIFY)
        self.assertIn("Assert-NoReparseTree", VERIFY)

    def test_status_report_is_sanitized_and_readme_describes_operator_contract(self):
        self.assertIn("failure_code = $null", VERIFY)
        self.assertIn("Write-StatusReport", VERIFY)
        self.assertIn("generated_utc = [DateTime]::UtcNow.ToString('o')", VERIFY)
        self.assertIn("$script:Report.generated_utc = [DateTime]::UtcNow.ToString('o')", VERIFY)
        self.assertIn("if ($InstallPerUser)", VERIFY)
        self.assertIn("$script:Report.checks.per_user_install = 'passed'", VERIFY)
        self.assertIn("contains no local paths", README.lower())
        self.assertIn("portable-only", README.lower())
        self.assertIn("-InstallPerUser", README)
        self.assertIn("-ExportScreenshots", README)
        self.assertIn("synthetic-screenshots-<version>-<revision>", README)
        self.assertIn("--scale 125", README)
        self.assertIn("--scale 150", README)
        self.assertIn("retries once", README.lower())
        self.assertIn("byte length, and SHA-256", README)
        self.assertIn("PowerShell 5.1", README)
        self.assertIn("only shortcuts recorded as", README)
        self.assertIn("payload paths it owns", README)
        self.assertIn("SHA256SUMS", README)
        self.assertIn("build.json", README)
        self.assertIn("revision", README.lower())
        self.assertIn("live\ndevice and network checks as `not_run`", README.lower())


if __name__ == "__main__":
    unittest.main()
