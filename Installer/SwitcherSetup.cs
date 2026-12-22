using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class SwitcherSetup
{
    internal const string LauncherName = "FifaStreetLauncher.exe";

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            string destination = null;
            int? launcherPid = null;
            if (args.Length != 0)
            {
                int pid;
                if (args.Length != 3 || args[0] != "--auto-update" || !int.TryParse(args[2], out pid) || pid <= 0)
                    throw new ArgumentException("Invalid update arguments.");

                destination = Path.GetFullPath(args[1]);
                RequireInstallation(destination);
                launcherPid = pid;
            }

            using (var window = new SwitcherSetupForm(destination, launcherPid))
            {
                Application.Run(window);
                return window.Result;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "ReStreet Mod Switcher Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    internal static string ResolveDestination(string input, string iso, out bool updating)
    {
        if (string.IsNullOrWhiteSpace(input))
            throw new ArgumentException("Choose the installation folder.");
        var destination = Path.GetFullPath(input.Trim());
        EnsureOrdinaryPath(destination);
        if (!Directory.Exists(destination))
            throw new DirectoryNotFoundException("Choose an existing folder. Create an empty folder for a fresh installation.");
        updating = Directory.EnumerateFileSystemEntries(destination).Any();
        if (updating) RequireInstallation(destination);
        else if (!File.Exists(iso) || !string.Equals(Path.GetExtension(iso), ".iso", StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Choose your FIFA Street (2012) Xbox 360 ISO.");
        return destination;
    }

    internal static async Task ApplyAsync(string destination, string iso, int? launcherPid, Action<string, int?> report)
    {
        if (iso == null)
        {
            report("Updating the Mod Switcher launcher…", null);
            await Task.Run(() => UpdateLauncher(destination, launcherPid));
            return;
        }
        await InstallFreshAsync(destination, iso, report);
    }

    internal static void OpenLauncher(string destination)
    {
        using (Process.Start(new ProcessStartInfo(Path.Combine(destination, LauncherName)) { WorkingDirectory = destination })) { }
    }

    private static async Task InstallFreshAsync(string destination, string iso, Action<string, int?> report)
    {
        var workspace = Path.Combine(Path.GetTempPath(), "ReStreetSwitcher-" + Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(workspace);
            await ReStreetBaseSetup.InstallAsync(destination, iso, workspace, report);
            report("Installing the Mod Switcher launcher…", null);
            await Task.Run(() => ExtractLauncher(destination));
        }
        finally
        {
            TryRemoveWorkspace(workspace);
        }
    }

    private static void RequireInstallation(string destination)
    {
        if (Environment.GetEnvironmentVariable("RECOMPLAUNCHER") == "1" ||
            File.Exists(Path.Combine(destination, "recomplauncher.json")))
            throw new IOException("RecompLauncher keeps this installation up to date.");
        var launcher = Path.Combine(destination, LauncherName);
        var page = Path.Combine(destination, "ui", "launcher.html");
        EnsureOrdinaryPath(launcher);
        EnsureOrdinaryPath(page);
        if (!File.Exists(launcher) || !File.Exists(page) ||
            !File.Exists(Path.Combine(destination, "Binaries", "fifastreet.exe")) ||
            !File.Exists(Path.Combine(destination, "Game", "default.xex")) ||
            !File.Exists(Path.Combine(destination, "Game", "data0.big")) ||
            !File.ReadAllText(page).Contains("selectModProfile"))
            throw new IOException("Select an existing ReStreet Mod Switcher installation or an empty folder.");
    }

    private static void WaitForLauncher(string destination, int? launcherPid)
    {
        var path = Path.Combine(destination, LauncherName);
        foreach (var process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(LauncherName)))
        {
            using (process)
            {
                if (!IsRunningFrom(process, path)) continue;
                if (process.Id != launcherPid || !process.WaitForExit(30000))
                    throw new IOException("Close ReStreet Mod Switcher and run the update again.");
            }
        }
    }

    private static void RequireGameClosed(string destination)
    {
        var path = Path.Combine(destination, "Binaries", "fifastreet.exe");
        foreach (var process in Process.GetProcessesByName("fifastreet"))
        {
            using (process)
            {
                if (IsRunningFrom(process, path))
                    throw new IOException("Close FIFA Street and run the update again.");
            }
        }
    }

    private static bool IsRunningFrom(Process process, string path)
    {
        try
        {
            var module = process.MainModule;
            return module != null && string.Equals(module.FileName, path, StringComparison.OrdinalIgnoreCase);
        }
        catch (InvalidOperationException) { return false; }
        catch (Win32Exception) { return false; }
    }

    private static void UpdateLauncher(string destination, int? launcherPid)
    {
        RequireInstallation(destination);
        WaitForLauncher(destination, launcherPid);
        RequireGameClosed(destination);
        string updateRoot = Path.Combine(destination, ".switcher-updates");
        string lockPath = Path.Combine(updateRoot, "update.lock");
        EnsureOrdinaryPath(lockPath);
        Directory.CreateDirectory(updateRoot);
        using (var updateLock = new FileStream(lockPath, FileMode.OpenOrCreate, FileAccess.Write, FileShare.None))
        {
            // Saves live outside the launcher payload. Keep the existing game, mods and settings byte-for-byte.
            string transaction = Path.Combine(updateRoot, DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + "-" + Guid.NewGuid().ToString("N"));
            string staging = Path.Combine(transaction, "incoming");
            string backup = Path.Combine(transaction, "previous");
            try
            {
                var files = ExtractLauncher(staging);
                ReplaceLauncherFiles(destination, staging, backup, files);
            }
            finally
            {
                TryRemoveWorkspace(staging);
            }
        }
    }

    private static void ReplaceLauncherFiles(string destination, string staging, string backup, IEnumerable<string> files)
    {
        // Apply UI and resources first, then commit the new launcher executable.
        var ordered = files.OrderBy(file => file.Equals(LauncherName, StringComparison.OrdinalIgnoreCase)).ToArray();
        foreach (var file in ordered)
        {
            var target = Path.Combine(destination, file);
            EnsureOrdinaryPath(target);
            if (File.Exists(target))
                using (new FileStream(target, FileMode.Open, FileAccess.Read, FileShare.None)) { }
        }

        var replaced = new List<string>();
        try
        {
            foreach (var file in ordered)
            {
                string target = Path.Combine(destination, file);
                string source = Path.Combine(staging, file);
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                if (File.Exists(target))
                {
                    string previous = Path.Combine(backup, file);
                    Directory.CreateDirectory(Path.GetDirectoryName(previous));
                    File.Replace(source, target, previous, true);
                }
                else File.Move(source, target);
                replaced.Add(file);
            }
        }
        catch (Exception error)
        {
            var failures = new List<Exception>();
            replaced.Reverse();
            foreach (var file in replaced)
            {
                string target = Path.Combine(destination, file);
                string previous = Path.Combine(backup, file);
                try
                {
                    if (File.Exists(previous)) File.Replace(previous, target, null, true);
                    else File.Delete(target);
                }
                catch (Exception rollbackError) { failures.Add(rollbackError); }
            }
            if (failures.Count > 0)
            {
                failures.Insert(0, error);
                throw new IOException("The update could not restore all launcher files. Keep the backup at " + backup + ".", new AggregateException(failures));
            }
            throw;
        }
    }

    private static void EnsureOrdinaryPath(string path)
    {
        for (; path != null; path = Path.GetDirectoryName(path))
        {
            try
            {
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("Setup cannot follow linked files or folders: " + path);
            }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
        }
    }

    private static void TryRemoveWorkspace(string workspace)
    {
        try { if (Directory.Exists(workspace)) Directory.Delete(workspace, true); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static List<string> ExtractLauncher(string destination)
    {
        var files = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        using (var payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("Launcher.zip"))
        using (var archive = new ZipArchive(payload, ZipArchiveMode.Read))
        {
            foreach (var entry in archive.Entries)
            {
                if (entry.Name.Length == 0) continue;
                string name = entry.FullName.Replace('\\', '/');
                if (name.Split('/').Any(segment => segment.Length == 0 || segment.EndsWith(".") ||
                    segment.EndsWith(" ") || segment.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) ||
                    (!name.StartsWith("ui/", StringComparison.OrdinalIgnoreCase) &&
                     !name.StartsWith("P2P/", StringComparison.OrdinalIgnoreCase) &&
                     (name.Contains("/") || (!name.StartsWith("FifaStreetLauncher.", StringComparison.OrdinalIgnoreCase) &&
                      !name.StartsWith("Microsoft.Web.WebView2.", StringComparison.OrdinalIgnoreCase)))) ||
                    !seen.Add(name))
                    throw new InvalidDataException("Invalid launcher archive entry: " + name);

                var output = Path.Combine(destination, name);
                EnsureOrdinaryPath(output);
                Directory.CreateDirectory(Path.GetDirectoryName(output));
                entry.ExtractToFile(output, true);
                files.Add(name);
            }
        }
        if (!seen.Contains(LauncherName) || !seen.Contains("ui/launcher.html") || !seen.Contains("P2P/restreet-session.exe"))
            throw new InvalidDataException("The launcher archive is incomplete.");
        return files;
    }
}
