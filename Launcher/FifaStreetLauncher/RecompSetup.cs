using System.Globalization;
using System.Text;
using System.Text.Json;

namespace FifaStreetLauncher;

internal static class RecompSetup
{
    private const string PrepareFlag = "--prepare";
    private const string GameFlag = "--game=";
    private const string DownloadFlag = "--download-base";
    private const string BuildStamp = "prepared.json";

    internal static string? DataRoot { get; } = ResolveDataRoot();
    internal static bool Managed => DataRoot != null || Environment.GetEnvironmentVariable("RECOMPLAUNCHER") == "1";
    internal static string UserRoot => DataRoot ?? AppContext.BaseDirectory;
    internal static string BaseRoot => DataRoot is { } data ? Path.Combine(data, "base") : AppContext.BaseDirectory;
    // RecompLauncher can also register an existing installation without running Easy Setup.
    // Keep using its installed binaries, but write saves and settings under the launcher data root.
    internal static string LaunchRoot => DataRoot != null && !HasBaseFiles(BaseRoot) && HasBaseFiles(AppContext.BaseDirectory)
        ? Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory) : BaseRoot;

    private sealed record Source(string Path, long Size, long Modified);
    private sealed record Build(string SetupHash, Source Source, Guid Copy);

    private static string? ResolveDataRoot()
    {
        string? path = Environment.GetEnvironmentVariable("RECOMPLAUNCHER_DATA");
        if (!string.IsNullOrWhiteSpace(path)) return Path.GetFullPath(path);
        string fallback = Path.Combine(AppContext.BaseDirectory, "recompdata");
#if RESTREET_LINUX
        return HasBaseFiles(Path.Combine(fallback, "base")) ? fallback : null;
#else
        return File.Exists(Path.Combine(AppContext.BaseDirectory, "recomplauncher.json")) ? fallback : null;
#endif
    }

    internal static bool IsPrepare(string[] args) => args.Contains(PrepareFlag, StringComparer.Ordinal);

    internal static int Prepare(string[] args)
    {
        try
        {
            var encoding = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);
            Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), encoding) { AutoFlush = true });
            Console.SetError(new StreamWriter(Console.OpenStandardError(), encoding) { AutoFlush = true });
            string data = DataRoot ?? throw new InvalidOperationException("Run setup from the RecompLauncher build folder.");
            string? game = args.SingleOrDefault(arg => arg.StartsWith(GameFlag, StringComparison.Ordinal));
            if (args.Any(arg => arg != PrepareFlag && arg != game && arg != DownloadFlag))
                throw new ArgumentException("Unrecognised setup argument.");

            using var setupLock = LockData();
            return PrepareAsync(data, game?[GameFlag.Length..], args.Contains(DownloadFlag, StringComparer.Ordinal))
                .GetAwaiter().GetResult();
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    internal static FileStream LockData()
    {
        Directory.CreateDirectory(UserRoot);
        try
        {
            return new FileStream(Path.Combine(UserRoot, ".recomp.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        }
        catch (IOException error)
        {
            throw new IOException("Close the game or wait for the other ReStreet setup to finish, then try again.", error);
        }
    }

    private static async Task<int> PrepareAsync(string data, string? iso, bool allowDownload)
    {
        string previous = Path.Combine(data, ".previous-base");
        var staging = Path.Combine(data, ".setup");
        var cache = Path.Combine(data, "cache", "setup-source");
        if (Directory.Exists(previous) && !Directory.Exists(BaseRoot)) Directory.Move(previous, BaseRoot);
        RemoveWorkDirectory(previous);
        RemoveWorkDirectory(staging);

        Build? existing = ReadBuild();
        string cacheStamp = Path.Combine(cache, BuildStamp);
        Build? cachedBuild = existing ?? ReadBuild(cacheStamp);
        Source? selected = null;
        if (iso != null)
        {
            var file = new FileInfo(Path.GetFullPath(iso));
            if (!file.Exists || !file.Extension.Equals(".iso", StringComparison.OrdinalIgnoreCase))
                return WrongInput("Choose your FIFA Street (2012) Xbox 360 .iso.");
            selected = new Source(file.FullName, file.Length, file.LastWriteTimeUtc.Ticks);
        }

        if (existing?.SetupHash == ReStreetBaseSetup.SetupHash && HasBaseFiles(BaseRoot) &&
            (selected == null || selected == existing.Source))
        {
            CleanSourceCache(cache, existing.Copy);
            Progress(1, "Already built");
            return 0;
        }

        Guid? oldCopy = cachedBuild?.Copy;
        CleanSourceCache(cache, oldCopy);
        string? cachedIso = oldCopy is { } id ? SourceFile(cache, id) : null;
        bool reuseCopy = File.Exists(cachedIso) && (selected == null || selected == cachedBuild?.Source);
        if (!reuseCopy && selected == null)
            return WrongInput("The saved disc image is missing. Pick your original FIFA Street ISO again.");
        if (!allowDownload)
            throw new InvalidOperationException("Enable the ReStreet base download in Easy Setup to prepare the game.");

        selected ??= cachedBuild!.Source;
#if RESTREET_LINUX
        long required = 12L * 1024 * 1024 * 1024 + (reuseCopy ? 0 : selected.Size);
        if (Linux.Setup.AvailableSpace(data) < required)
            throw new IOException($"The RecompLauncher library needs about {Math.Ceiling(required / (1024d * 1024 * 1024))} GiB free to prepare the game.");
#endif
        Guid copy = reuseCopy ? oldCopy!.Value : Guid.NewGuid();
        string source = SourceFile(cache, copy);
        string next = Path.Combine(staging, "base");
        string logPath = next + ".iso-install-test.log";
        string logs = Path.Combine(data, "logs");
        Directory.CreateDirectory(staging);
        Directory.CreateDirectory(logs);
        try
        {
            if (!reuseCopy)
            {
                Directory.CreateDirectory(cache);
                await CopyIsoAsync(selected, source);
            }

            try
            {
#if RESTREET_LINUX
                await Linux.LinuxBaseInstall.PrepareAsync(next, source, staging, Path.Combine(data, "cache", "setup-download"),
                    (message, percent) => Progress(0.20 + 0.24 * (percent ?? 0) / 100, message),
                    (message, percent) => Progress(0.45 + 0.48 * (percent ?? 0) / 100, message));
#else
                await ReStreetBaseSetup.InstallAsync(next, source, staging,
                    (message, percent) => Progress(0.20 + 0.24 * (percent ?? 0) / 100, message),
                    (message, percent) => Progress(0.45 + 0.48 * (percent ?? 0) / 100, message),
                    cache: Path.Combine(data, "cache", "setup-download"));
#endif
            }
            catch (Exception ex) when ((ex is IOException or InvalidOperationException) && iso != null && IsRejectedDisc(logPath))
            {
                return WrongInput("ReStreet could not use this disc image. Choose a complete, supported Xbox 360 FIFA Street (2012) ISO.");
            }
            if (!HasBaseFiles(next)) throw new IOException("Setup did not produce the expected FIFA Street game files.");

            // The upstream setup also ships its own launcher. Keep the Switcher as the entry point.
            File.Delete(Path.Combine(next, "FifaStreetLauncher.exe"));
            File.Delete(Path.Combine(next, "Play ReStreet.cmd"));
            PreservePlayerConfig(next);
            string stamp = JsonSerializer.Serialize(new Build(ReStreetBaseSetup.SetupHash, selected, copy));
            File.WriteAllText(Path.Combine(next, BuildStamp), stamp);
            Progress(0.95, "Finishing ReStreet setup");
            if (Directory.Exists(BaseRoot)) Directory.Move(BaseRoot, previous);
            try { Directory.Move(next, BaseRoot); }
            catch
            {
                if (Directory.Exists(previous)) Directory.Move(previous, BaseRoot);
                throw;
            }
            string pendingStamp = cacheStamp + ".tmp";
            File.WriteAllText(pendingStamp, stamp);
            File.Move(pendingStamp, cacheStamp, overwrite: true);
            CleanSourceCache(cache, copy);
            RemoveWorkDirectory(previous);
            Progress(1, "Ready to play");
            return 0;
        }
        finally
        {
            if (File.Exists(logPath)) File.Copy(logPath, Path.Combine(logs, "setup.log"), overwrite: true);
            RemoveWorkDirectory(staging);
            CleanSourceCache(cache, (ReadBuild() ?? ReadBuild(cacheStamp))?.Copy);
        }
    }

    private static async Task CopyIsoAsync(Source selected, string destination)
    {
        Progress(0, "Keeping a local copy of your ISO for future updates");
        await using var input = new FileStream(selected.Path, FileMode.Open, FileAccess.Read, FileShare.Read, 1 << 20, useAsync: true);
        await using var output = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1 << 20, useAsync: true);
        var buffer = new byte[1 << 20];
        long lastPercent = -1;
        int read;
        while ((read = await input.ReadAsync(buffer)) > 0)
        {
            await output.WriteAsync(buffer.AsMemory(0, read));
            long percent = input.Position * 20 / input.Length;
            if (percent == lastPercent) continue;
            lastPercent = percent;
            Progress(percent / 100.0, "Keeping a local copy of your ISO for future updates");
        }
    }

    private static void PreservePlayerConfig(string next)
    {
        // Keep changes made through the game's own graphics menu across rebuilds.
        string relative = Path.Combine("Binaries", "fifastreet.toml");
        string old = Path.Combine(BaseRoot, relative);
        if (File.Exists(old)) File.Copy(old, Path.Combine(next, relative), overwrite: true);

        string online = Path.Combine(UserRoot, "online.json");
        string defaults = Path.Combine(next, "online.json");
        if (!File.Exists(online) && File.Exists(defaults)) File.Copy(defaults, online);
        if (File.Exists(online)) File.Copy(online, Path.Combine(next, "Binaries", "online.json"), overwrite: true);
    }

    private static bool HasBaseFiles(string root) =>
        File.Exists(Path.Combine(root, "Binaries", "fifastreet.exe")) &&
        File.Exists(Path.Combine(root, "Game", "default.xex")) &&
        File.Exists(Path.Combine(root, "Game", "data0.big"));

    private static Build? ReadBuild(string? path = null)
    {
        string stamp = path ?? Path.Combine(BaseRoot, BuildStamp);
        if (!File.Exists(stamp)) return null;
        try { return JsonSerializer.Deserialize<Build>(File.ReadAllText(stamp)); }
        catch (JsonException) { return null; }
    }

    private static string SourceFile(string cache, Guid id) => Path.Combine(cache, id.ToString("N") + ".iso");

    private static void CleanSourceCache(string cache, Guid? keep)
    {
        if (!Directory.Exists(cache)) return;
        foreach (string file in Directory.EnumerateFiles(cache, "*.iso"))
            if (Guid.TryParseExact(Path.GetFileNameWithoutExtension(file), "N", out Guid id) && id != keep)
                File.Delete(file);
    }

    private static void RemoveWorkDirectory(string path)
    {
        if (!Directory.Exists(path)) return;
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Setup cannot use a linked work folder. Remove the link and try again.");
        Directory.Delete(path, recursive: true);
    }

    private static bool IsRejectedDisc(string log) => File.Exists(log) && File.ReadLines(log).Any(line =>
        line.StartsWith("ERROR:", StringComparison.OrdinalIgnoreCase) &&
        (line.Contains("ISO version", StringComparison.OrdinalIgnoreCase) ||
         line.Contains("not FIFA Street", StringComparison.OrdinalIgnoreCase) ||
         line.Contains("ISO could not be extracted", StringComparison.OrdinalIgnoreCase) ||
         line.Contains("default.xex", StringComparison.OrdinalIgnoreCase)));

    private static int WrongInput(string reason)
    {
        Console.WriteLine("wrong-input game " + reason);
        return 2;
    }

    private static void Progress(double progress, string message) =>
        Console.WriteLine("progress " + progress.ToString("0.##", CultureInfo.InvariantCulture) + " " + message);
}
