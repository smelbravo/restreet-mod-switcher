using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace FifaStreetLauncher.Linux;

// First run (no ReStreet folder yet): installs ReStreet from the player's ISO without a terminal. It downloads the
// pinned base setup (or verifies a copy beside the launcher), runs its headless ISO install through Proton, copies this launcher
// into <ReStreet>/Linux and adds the menu entries. The setup's own window needs WebView2, which Proton lacks.
internal sealed partial class Setup : IPageHost
{

    // Regions the online patch offers (keep in sync with GlassUi.cs).
    private static readonly (string Name, string Address)[] Regions =
    {
        ("Europe", "57.129.180.15"), ("South America", "216.238.113.7"),
    };

    [GeneratedRegex(@"^[A-Za-z0-9][A-Za-z0-9 _-]{1,13}[A-Za-z0-9_-]\z")]
    private static partial Regex OnlineName();

    [GeneratedRegex(@"^\[(\d+)%\]\s*(.*)$")]
    private static partial Regex ProgressLine();

    private readonly object sync = new();
    private readonly List<string> protons = Proton.Installed();
    private string iso = FindIso() ?? "";
    private string target = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Games", "ReStreet Mod Switcher");
    private string name = "";
    private int region;
    private string stage = "";
    private int percent = -1;
    private string error = "";
    private bool busy, done;
    private readonly List<string> log = new();

    public bool Busy { get { lock (sync) return busy; } }
    public PageServer? Page { get; set; }
    public Func<string, string, Task<string?>>? PickFile { get; set; }    // (title, start folder) -> path
    public Func<string, string, Task<string?>>? PickFolder { get; set; }
    public Action? CloseWindow { get; set; }

    private static string Home => Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

    // A FIFA Street ISO in the usual download folders, so most players only type a name.
    private static string? FindIso()
    {
        var folders = new[] { "Downloads", "Transferências", "Descargas", "Téléchargements", "Desktop", "Games", "" }
            .Select(f => Path.Combine(Home, f)).Where(Directory.Exists);
        foreach (string dir in folders)
        {
            try
            {
                var isos = Directory.GetFiles(dir, "*.iso").Concat(Directory.GetFiles(dir, "*.ISO")).ToList();
                string? fifa = isos.FirstOrDefault(f => Path.GetFileName(f).Contains("fifa", StringComparison.OrdinalIgnoreCase));
                if (fifa != null) return fifa;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Debug.WriteLine(ex.Message); }
        }
        return null;
    }

    public void OnMessage(string json)
    {
        JsonElement m;
        try { using var doc = JsonDocument.Parse(json); m = doc.RootElement.Clone(); }
        catch (JsonException) { return; }
        string Str(string p) => m.TryGetProperty(p, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";
        switch (Str("cmd"))
        {
            case "pickIso": _ = Pick(true); return;
            case "pickTarget": _ = Pick(false); return;
            case "set":
                lock (sync)
                {
                    if (busy) break;
                    if (m.TryGetProperty("name", out _)) name = Str("name").Trim();
                    if (m.TryGetProperty("iso", out _)) iso = Str("iso").Trim();
                    if (m.TryGetProperty("target", out _)) target = Str("target").Trim();
                    if (m.TryGetProperty("region", out var r) && r.TryGetInt32(out int ri) && ri >= 0 && ri < Regions.Length) region = ri;
                }
                break;
            case "install": _ = Task.Run(Install); return;
            case "play": OpenLauncher(); return;
            case "close": CloseWindow?.Invoke(); return;
            case "state": break;
        }
        Push();
    }

    private async Task Pick(bool isoFile)
    {
        var picker = isoFile ? PickFile : PickFolder;
        if (picker == null) return;
        string start;
        lock (sync) start = Path.GetDirectoryName(isoFile ? iso : target) is { Length: > 0 } d && Directory.Exists(d) ? d : Home;
        string? chosen = await picker(isoFile ? "Choose your FIFA Street (Xbox 360) ISO" : "Choose where to install ReStreet", start);
        if (string.IsNullOrEmpty(chosen)) return;
        lock (sync)
        {
            if (busy) return;
            if (isoFile) iso = chosen;
            else target = Directory.Exists(chosen) && Directory.EnumerateFileSystemEntries(chosen).Any()
                ? Path.Combine(chosen, "ReStreet Mod Switcher") : chosen;
        }
        Push();
    }

    public void Push()
    {
        string json;
        lock (sync)
        {
            json = JsonSerializer.Serialize(new
            {
                type = "setup", iso, target, name, region, regions = Regions.Select(r => r.Name).ToArray(),
                proton = Proton.Missing(protons) ?? Proton.Describe(protons),
                protonOk = Proton.Missing(protons) == null,
                stage, percent, error, busy, done, log = log.TakeLast(8).ToArray(),
                version = "V" + typeof(Setup).Assembly.GetName().Version!.ToString(3),
            });
        }
        Page?.Send(json);
    }

    private void Step(string text, int pct = -1)
    {
        lock (sync)
        {
            stage = text;
            if (pct >= 0) percent = pct;
            log.Add(text);
        }
        Push();
    }

    private string? Check()
    {
        if (Proton.Missing(protons) is { } missing) return missing;
        if (!File.Exists(iso)) return "Choose your FIFA Street (Xbox 360) ISO file.";
        if (!OnlineName().IsMatch(name)) return "Choose an online name with 3 to 15 letters, numbers, spaces, _ or -.";
        if (!Path.IsPathFullyQualified(target)) return "Choose the folder to install ReStreet Mod Switcher to.";
        target = Path.TrimEndingDirectorySeparator(Path.GetFullPath(target));
        string fromLauncher = Path.GetRelativePath(AppContext.BaseDirectory, target);
        if (fromLauncher == "." || (fromLauncher != ".." && !fromLauncher.StartsWith("../", StringComparison.Ordinal)))
            return "Choose an install folder outside the extracted launcher folder.";
        if (File.Exists(target) || (Directory.Exists(target) && Directory.EnumerateFileSystemEntries(target).Any()))
            return "Choose a new or empty install folder.";
        string probe = target;
        while (!Directory.Exists(probe))
            probe = Path.GetDirectoryName(probe) ?? throw new IOException("The install folder is not accessible.");
        return AvailableSpace(probe) < 12L * 1024 * 1024 * 1024
            ? "The selected filesystem needs about 12 GiB free." : null;
    }

    internal static long? AvailableSpace(string existingDirectory)
    {
        try { return new DriveInfo(existingDirectory).AvailableFreeSpace; }
        catch (Exception ex) when (ex is IOException or ArgumentException or UnauthorizedAccessException)
        {
            Debug.WriteLine(ex.Message);
            return null;
        }
    }

    private async Task Install()
    {
        string? workspace = null;
        bool started = false;
        try
        {
            lock (sync)
            {
                if (busy || done) return;
                error = Check() ?? "";
                if (error.Length > 0) return;
                busy = started = true;
                percent = 0;
                log.Clear();
            }
            Push();

            // Put Wine's C: on the selected filesystem. Z: can report the space on / instead.
            Directory.CreateDirectory(target);
            workspace = Path.Combine(target, ".restreet-setup-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(workspace);
            string setupExe = await GetSetup(workspace);
            string prefix = Path.Combine(workspace, "prefix");
            string stagedGame = Path.Combine(prefix, "pfx", "drive_c", "ReStreet");
            await RunSetup(setupExe, prefix, stagedGame);
            Step("Copying the Linux launcher", 99);
            CopyLauncher(Path.Combine(stagedGame, "Linux"));
            SetRegion(stagedGame);
            File.Delete(Path.Combine(stagedGame, "FifaStreetLauncher.exe"));
            File.Delete(Path.Combine(stagedGame, "Play ReStreet.cmd"));
            PublishInstall(stagedGame, target);
            try { DesktopEntries.Create(Path.Combine(target, "Linux", "restreet-mod-switcher"), target); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                Step("Could not create the desktop entries. Open Linux/restreet-mod-switcher from the install folder.");
            }
            Step("ReStreet Mod Switcher is installed. Press PLAY to open it.", 100);
            lock (sync) done = true;
        }
        catch (Exception ex) when (ex is InvalidOperationException or IOException or UnauthorizedAccessException or HttpRequestException
                                       or TaskCanceledException or System.ComponentModel.Win32Exception or JsonException or ArgumentException)
        {
            lock (sync) error = ex.Message;
        }
        finally
        {
            if (workspace != null)
            {
                try { Directory.Delete(workspace, recursive: true); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Debug.WriteLine(ex.Message); }
            }
            if (started) lock (sync) busy = false;
            Push();
        }
    }

    private async Task<string> GetSetup(string workspace)
    {
        foreach (string dir in new[] { AppContext.BaseDirectory, Path.Combine(AppContext.BaseDirectory, ".."),
                                      Path.Combine(Home, "Downloads"), Path.Combine(Home, "Transferências") })
        {
            string candidate = Path.Combine(dir, ReStreetBaseSetup.SetupFileName);
            if (!File.Exists(candidate)) continue;
            try
            {
                await Task.Run(() => ReStreetBaseSetup.VerifySetup(candidate));
                return candidate;
            }
            catch (InvalidDataException ex) { Debug.WriteLine(ex.Message); }
        }
        string setup = Path.Combine(workspace, ReStreetBaseSetup.SetupFileName);
        await ReStreetBaseSetup.DownloadAsync(setup, (message, percent) => Step(message, 1 + (percent ?? 0) * 14 / 100));
        await Task.Run(() => ReStreetBaseSetup.VerifySetup(setup));
        return setup;
    }

    // The setup's headless install (--iso-install-test ISO TARGET NAME). It writes "[NN%] step" lines to
    // <target>.iso-install-test.log and ends with OK or "ERROR: ...".
    private async Task RunSetup(string setupExe, string prefix, string stagedGame)
    {
        string logFile = stagedGame + ".iso-install-test.log";
        var info = Proton.StartInfo(setupExe, prefix, protons.FirstOrDefault());
        info.WorkingDirectory = Path.GetDirectoryName(prefix)!;
        foreach (string a in new[] { "--iso-install-test", InstallFolder.WindowsPath(iso), @"C:\ReStreet", name })
            info.ArgumentList.Add(a);
        info.RedirectStandardOutput = info.RedirectStandardError = true;
        Step("Starting Proton (the first time takes a minute)", 16);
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
                    // The setup's 0-100 maps to 16-98 here (download before, launcher copy after).
                    if (p.Success) Step(p.Groups[2].Value.TrimEnd('…', '.'), 16 + int.Parse(p.Groups[1].Value) * 82 / 100);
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
    }

    private static void PublishInstall(string from, string destination)
    {
        var moved = new List<(string Source, string Destination, bool Directory)>();
        static void Move(string source, string destination, bool isDirectory)
        {
            if (isDirectory) Directory.Move(source, destination);
            else File.Move(source, destination);
        }
        try
        {
            foreach (string source in Directory.GetFileSystemEntries(from))
            {
                string to = Path.Combine(destination, Path.GetFileName(source));
                bool directory = Directory.Exists(source);
                Move(source, to, directory);
                moved.Add((source, to, directory));
            }
        }
        catch
        {
            foreach (var item in moved.AsEnumerable().Reverse())
                Move(item.Destination, item.Source, item.Directory);
            throw;
        }
    }

    private static void CopyLauncher(string to)
    {
        string from = AppContext.BaseDirectory;
        Directory.CreateDirectory(to);
        foreach (string file in Directory.GetFiles(from))
        {
            string name = Path.GetFileName(file);
            if (name is "restreet-mod-switcher" or "createdump" or "restreet.jpg" ||
                Path.GetExtension(name) is ".dll" or ".so" or ".json")
                CopyFile(file, Path.Combine(to, name));
        }
        string ui = Path.Combine(from, "ui");
        foreach (string file in Directory.GetFiles(ui, "*", SearchOption.AllDirectories))
        {
            string dest = Path.Combine(to, "ui", Path.GetRelativePath(ui, file));
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            CopyFile(file, dest);
        }
    }

    private static void CopyFile(string from, string to)
    {
        File.Copy(from, to);
        if (OperatingSystem.IsLinux()) File.SetUnixFileMode(to, File.GetUnixFileMode(from));
    }

    // The setup always picks the first region: the chosen one goes into both online.json copies.
    private void SetRegion(string install)
    {
        string address = Regions[region].Address;
        foreach (string path in new[] { Path.Combine(install, "online.json"), Path.Combine(install, "Binaries", "online.json") })
        {
            if (!File.Exists(path)) continue;
            var node = JsonNode.Parse(File.ReadAllText(path))!;
            node["server"] = address;
            File.WriteAllText(path, node.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
        }
    }

    private void OpenLauncher()
    {
        string launcher = Path.Combine(target, "Linux", "restreet-mod-switcher");
        if (!done || !File.Exists(launcher)) return;
        Process.Start(new ProcessStartInfo(launcher) { WorkingDirectory = Path.GetDirectoryName(launcher)!, UseShellExecute = false });
        CloseWindow?.Invoke();
    }
}

// The applications menu entries (and a desktop icon): the launcher, and "direct play" with the saved settings.
internal static class DesktopEntries
{
    public static void Create(string launcher, string root)
    {
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string apps = Path.Combine(home, ".local/share/applications");
        Directory.CreateDirectory(apps);
        string dir = Path.GetDirectoryName(launcher)!;
        string icon = Path.Combine(dir, "restreet.jpg");
        string Entry(string name, string args) =>
            $"[Desktop Entry]\nType=Application\nName={name}\nExec=\"{launcher}\" --root \"{root}\"{args}\nPath={dir}\n" +
            $"Icon={icon}\nTerminal=false\nCategories=Game;\nComment=FIFA Street (2012) recompiled\n";
        File.WriteAllText(Path.Combine(apps, "restreet-mod-switcher.desktop"), Entry("ReStreet Mod Switcher", ""));
        File.WriteAllText(Path.Combine(apps, "restreet-mod-switcher-play.desktop"), Entry("ReStreet Mod Switcher (direct play)", " --play"));
        // The desktop icon, where the desktop shows the Desktop folder (KDE on the Deck's desktop mode, COSMIC...).
        try
        {
            string desktop = Path.Combine(home, "Desktop");
            using (var xdg = Process.Start(new ProcessStartInfo("xdg-user-dir", "DESKTOP") { RedirectStandardOutput = true, UseShellExecute = false }))
                if (xdg != null) { string d = xdg.StandardOutput.ReadToEnd().Trim(); xdg.WaitForExit(2000); if (d.Length > 0) desktop = d; }
            if (Directory.Exists(desktop))
            {
                string path = Path.Combine(desktop, "ReStreet Mod Switcher.desktop");
                File.WriteAllText(path, Entry("ReStreet Mod Switcher", ""));
                if (OperatingSystem.IsLinux()) File.SetUnixFileMode(path, File.GetUnixFileMode(path) | UnixFileMode.UserExecute);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception) { Debug.WriteLine(ex.Message); }
    }
}
