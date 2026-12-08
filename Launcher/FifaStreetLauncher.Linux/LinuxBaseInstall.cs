using System.Diagnostics;
using System.Text.RegularExpressions;

namespace FifaStreetLauncher.Linux;

internal static partial class LinuxBaseInstall
{
    internal static string GamePath(string prefix) => Path.Combine(prefix, "pfx", "drive_c", "ReStreet");

    [GeneratedRegex(@"^\[(\d+)%\]\s*(.*)$")]
    private static partial Regex ProgressLine();

    internal static async Task PrepareAsync(string destination, string iso, string workspace, string cache,
        Action<string, int?> download, Action<string, int?> progress)
    {
        var protons = Proton.Installed();
        if (Proton.Missing(protons) is { } missing) throw new InvalidOperationException(missing);
        Directory.CreateDirectory(cache);
        string setup = Path.Combine(cache, ReStreetBaseSetup.SetupHash + ".exe");
        if (File.Exists(setup))
        {
            try { ReStreetBaseSetup.VerifySetup(setup); }
            catch (InvalidDataException) { File.Delete(setup); }
        }
        if (!File.Exists(setup))
        {
            string pending = Path.Combine(workspace, ReStreetBaseSetup.SetupFileName);
            await ReStreetBaseSetup.DownloadAsync(pending, download);
            ReStreetBaseSetup.VerifySetup(pending);
            File.Move(pending, setup);
        }

        string prefix = Path.Combine(workspace, "prefix");
        try
        {
            string game = await RunAsync(setup, iso, prefix, "Player", protons.FirstOrDefault(), progress);
            Directory.Move(game, destination);
        }
        finally
        {
            string log = GamePath(prefix) + ".iso-install-test.log";
            if (File.Exists(log)) File.Copy(log, destination + ".iso-install-test.log", overwrite: true);
        }
    }

    // The setup's headless install (--iso-install-test ISO TARGET NAME). It writes "[NN%] step" lines to
    // <target>.iso-install-test.log and ends with OK or "ERROR: ...".
    internal static async Task<string> RunAsync(string setupExe, string iso, string prefix, string name,
        string? proton, Action<string, int?> report)
    {
        string stagedGame = GamePath(prefix);
        string logFile = stagedGame + ".iso-install-test.log";
        var info = Proton.StartInfo(setupExe, prefix, proton);
        info.WorkingDirectory = Path.GetDirectoryName(prefix)!;
        foreach (string a in new[] { "--iso-install-test", InstallFolder.WindowsPath(iso), @"C:\ReStreet", name })
            info.ArgumentList.Add(a);
        info.RedirectStandardOutput = info.RedirectStandardError = true;
        report("Starting Proton (the first time takes a minute)", 0);
        using var process = Process.Start(info) ?? throw new InvalidOperationException("Proton could not be started.");
        Task stdout = process.StandardOutput.BaseStream.CopyToAsync(Stream.Null);
        Task<string> stderr = process.StandardError.ReadToEndAsync();
        long position = 0;
        string last = "";
        bool patched = false;
        while (true)
        {
            bool exited = process.WaitForExit(1000);
            if (File.Exists(logFile))
            {
                using var stream = new FileStream(logFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
                stream.Seek(position, SeekOrigin.Begin);
                using var reader = new StreamReader(stream);
                string? line;
                while ((line = reader.ReadLine()) != null)
                {
                    last = line.Trim().Length > 0 ? line.Trim() : last;
                    patched |= last == "[100%] Online patch installed.";
                    var p = ProgressLine().Match(line.Trim());
                    if (p.Success) report(p.Groups[2].Value.TrimEnd('…', '.'), int.Parse(p.Groups[1].Value));
                }
                position = stream.Position;
            }
            if (exited) break;
        }
        string diagnostics = await stderr;
        await stdout;
        bool shortcutFailure = patched && last.StartsWith("ERROR:", StringComparison.Ordinal) &&
            last.Contains(@"\Desktop\ReStreet.lnk", StringComparison.OrdinalIgnoreCase);
        if (!shortcutFailure && last.StartsWith("ERROR:", StringComparison.Ordinal))
            throw new InvalidOperationException(last[6..].Trim());
        if (!InstallFolder.IsInstall(stagedGame) || (process.ExitCode != 0 && !shortcutFailure))
        {
            string detail = diagnostics.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).LastOrDefault() ?? last;
            throw new InvalidOperationException($"ReStreet setup stopped (exit code {process.ExitCode}). {detail}");
        }
        return stagedGame;
    }
}
