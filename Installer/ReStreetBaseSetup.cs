using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Threading.Tasks;

internal static class ReStreetBaseSetup
{
    internal const string SetupFileName = "ReStreet-2.1.5-Setup.exe";
    private const string SetupUrl = "https://github.com/samuelit0davila/fifa-street-pc-port/releases/download/v2.1.5-online-beta/" + SetupFileName;
    internal const string SetupHash = "51A69D52DCDFB4207B15292A67DB8E155D8BA4EA5A35AC0BEDD157CB2EE37DEE";

#if NET8_0_OR_GREATER
#pragma warning disable 8625 // Shared with the .NET Framework setup compiler.
#endif
    internal static async Task InstallAsync(string destination, string iso, string workspace, Action<string, int?> report,
        Action<string, int?> installProgress = null, string cache = null)
#if NET8_0_OR_GREATER
#pragma warning restore 8625
#endif
    {
        var setup = Path.Combine(workspace, "ReStreet-Setup.exe");
        var cachedSetup = cache == null ? null : Path.Combine(cache, SetupHash + ".exe");
        int? downloadFinished = installProgress == null ? (int?)null : 100;
        if (cachedSetup != null && File.Exists(cachedSetup))
        {
            report("Verifying the cached ReStreet download…", null);
            try
            {
                await Task.Run(() => VerifySetup(cachedSetup));
                setup = cachedSetup;
            }
            catch (InvalidDataException) { File.Delete(cachedSetup); }
        }
        if (setup != cachedSetup)
        {
            await DownloadAsync(setup, report);
            report("Verifying the download…", downloadFinished);
            await Task.Run(() => VerifySetup(setup));
            if (cachedSetup != null)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(cachedSetup) ?? workspace);
                File.Move(setup, cachedSetup);
                setup = cachedSetup;
            }
        }
        report("Extracting FIFA Street from your ISO. This may take several minutes.", downloadFinished);
        await Task.Run(() => InstallBase(setup, iso, destination, installProgress, workspace));
    }

    internal static async Task DownloadAsync(string setup, Action<string, int?> report)
    {
#if !NET8_0_OR_GREATER
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
#endif
        using (var client = new HttpClient())
        {
            client.DefaultRequestHeaders.UserAgent.ParseAdd("ReStreet-Mod-Switcher-Setup");
            report("Downloading the ReStreet base installer…", null);
            using (var response = await client.GetAsync(SetupUrl, HttpCompletionOption.ResponseHeadersRead))
            {
                response.EnsureSuccessStatusCode();
                long total = response.Content.Headers.ContentLength ?? 0;
                long received = 0;
                int lastPercent = -1;
                using (var input = await response.Content.ReadAsStreamAsync())
                using (var output = File.Create(setup))
                {
                    var buffer = new byte[1 << 20];
                    int read;
                    while ((read = await input.ReadAsync(buffer, 0, buffer.Length)) > 0)
                    {
                        await output.WriteAsync(buffer, 0, read);
                        received += read;
                        if (total <= 0) continue;
                        int percent = (int)Math.Min(100, received * 100 / total);
                        if (percent == lastPercent) continue;
                        lastPercent = percent;
                        report("Downloading the ReStreet base installer… " + percent + "%", percent);
                    }
                }
            }
        }
    }

    internal static void VerifySetup(string setup)
    {
        using (var file = File.OpenRead(setup))
        using (var sha = SHA256.Create())
            if (!string.Equals(BitConverter.ToString(sha.ComputeHash(file)).Replace("-", ""), SetupHash, StringComparison.Ordinal))
                throw new InvalidDataException("The downloaded ReStreet installer failed SHA-256 verification.");
    }

    private static void InstallBase(string setup, string iso, string destination, Action<string, int?> installProgress, string workspace)
    {
        var target = destination.TrimEnd(Path.DirectorySeparatorChar);
        var logPath = target + ".iso-install-test.log";
        var args = "--iso-install-test \"" + iso + "\" \"" + target + "\" Player";
        var startInfo = new ProcessStartInfo(setup, args)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardError = true
        };
        if (installProgress != null) startInfo.WorkingDirectory = workspace;
        using (var shortcut = installProgress == null ? null : ProtectDesktopShortcut())
        using (var process = Process.Start(startInfo))
        {
            if (process == null) throw new IOException("The ReStreet base setup could not start.");
            var standardError = process.StandardError.ReadToEndAsync();
            long logOffset = 0;
            if (installProgress != null)
            {
                while (!process.WaitForExit(1000)) ReportInstallProgress(logPath, ref logOffset, installProgress);
                ReportInstallProgress(logPath, ref logOffset, installProgress);
            }
            process.WaitForExit();
            if (process.ExitCode != 0)
            {
                if (installProgress == null || process.ExitCode != 100 || !FinishedWithoutShortcut(logPath))
                    throw new IOException(DescribeBaseFailure(process.ExitCode, standardError.GetAwaiter().GetResult(), logPath));
                installProgress("Desktop shortcut skipped.", 100);
            }

            if (!File.Exists(Path.Combine(destination, "Binaries", "fifastreet.exe")) ||
                !File.Exists(Path.Combine(destination, "Game", "default.xex")))
                throw new IOException("ReStreet setup did not create the expected game files.\n\nInstallation log: " + logPath);
        }
    }

    private static bool FinishedWithoutShortcut(string logPath)
    {
        if (!File.Exists(logPath)) return false;
        // The pinned installer attempts the optional shortcut after it finishes applying the game.
        // A blocked shortcut is the only post-install failure that counts as success here.
        string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        string shortcut = "\"" + Path.Combine(desktop, "ReStreet.lnk") + "\"";
        bool patched = false;
        string last = "";
        foreach (string line in File.ReadLines(logPath))
        {
            string text = line.Trim('\0', ' ', '\t');
            if (text == "[100%] Online patch installed.") patched = true;
            if (text.Length != 0) last = text;
        }
        return patched && last.StartsWith("ERROR:", StringComparison.Ordinal) &&
            last.IndexOf(shortcut, StringComparison.OrdinalIgnoreCase) >= 0;
    }

    private static IDisposable ProtectDesktopShortcut()
    {
        // The pinned headless setup always tries to write this shortcut. An open handle keeps
        // it from modifying an existing link. A placeholder is removed by Windows even on cancel.
        string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (Directory.Exists(desktop))
        {
            string path = Path.Combine(desktop, "ReStreet.lnk");
            try
            {
                try { return File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read); }
                catch (FileNotFoundException)
                {
                    return new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.Read, 1, FileOptions.DeleteOnClose);
                }
            }
            catch (UnauthorizedAccessException) { } // An unwritable Desktop needs no guard.
            catch (DirectoryNotFoundException) { }
        }
        return Stream.Null;
    }

    private static void ReportInstallProgress(string logPath, ref long offset, Action<string, int?> report)
    {
        try
        {
            using (var file = new FileStream(logPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (var reader = new StreamReader(file))
            {
                file.Position = offset;
                while (true)
                {
                    var line = reader.ReadLine();
                    if (line == null) break;
                    if (!line.StartsWith("[", StringComparison.Ordinal)) continue;
                    int end = line.IndexOf("%]", StringComparison.Ordinal);
                    int percent;
                    if (end > 1 && int.TryParse(line.Substring(1, end - 1), out percent))
                        report(line.Substring(end + 2).Trim(), percent);
                }
                offset = file.Position;
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static string DescribeBaseFailure(int exitCode, string standardError, string logPath)
    {
        var message = "ReStreet setup failed (exit code " + exitCode + ").";
        if (!string.IsNullOrWhiteSpace(standardError))
        {
            using (var reader = new StringReader(standardError.Trim()))
                message += "\n\n" + reader.ReadLine();

            if (standardError.IndexOf(logPath, StringComparison.OrdinalIgnoreCase) >= 0)
                return message + "\n\nChoose a new empty installation folder inside a folder you can write to.";
        }

        if (File.Exists(logPath))
        {
            string error = "";
            try
            {
                foreach (var line in File.ReadLines(logPath))
                    if (line.StartsWith("ERROR:", StringComparison.Ordinal)) error = line;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }

            if (error.Length != 0) message += "\n\n" + error;
            message += "\n\nInstallation log: " + logPath;
        }
        return message;
    }

}
