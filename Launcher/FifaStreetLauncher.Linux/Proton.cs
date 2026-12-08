using System.Diagnostics;
using System.Text.RegularExpressions;

namespace FifaStreetLauncher.Linux;

internal static class InstallFolder
{
    // The ReStreet folder holds Binaries/fifastreet.exe and Game/default.xex. The Linux launcher is published to
    // <ReStreet>/Linux, so look beside it, then one level up, then in the current folder.
    public static string? Find()
    {
        foreach (string dir in new[] { AppContext.BaseDirectory, Path.Combine(AppContext.BaseDirectory, ".."), Environment.CurrentDirectory })
        {
            string full = Path.GetFullPath(dir);
            if (IsInstall(full)) return full;
        }
        return null;
    }

    public static bool IsInstall(string dir) =>
        File.Exists(Path.Combine(dir, "Binaries", "fifastreet.exe")) &&
        (File.Exists(Path.Combine(dir, "Game", "default.xex")) || File.Exists(Path.Combine(dir, "GameData", "default.xex")));

    // Wine maps the Linux root to Z:.
    public static string WindowsPath(string linuxPath) => "Z:" + Path.GetFullPath(linuxPath).Replace('/', '\\');
}

// Windows programs (the game, the setup) run through Proton. Two ways, best first:
//  - umu-run (umu-launcher), when it is installed: any Proton build, inside the Steam Linux Runtime;
//  - the Proton that Steam already has, run directly (inside Steam's own Linux Runtime when it is there). This needs
//    nothing installed, so it is the way on SteamOS, whose system is read-only.
internal static partial class Proton
{
    // RESTREET_NO_UMU=1 skips umu-run (a broken umu install, or testing the direct way).
    public static string? UmuRun()
    {
        if (Environment.GetEnvironmentVariable("RESTREET_NO_UMU") == "1") return null;
        var path = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)
            .Where(Path.IsPathFullyQualified);
        return path.Concat(new[] { Path.Combine(Home, ".local/bin"), "/usr/local/bin", "/usr/bin" })
            .Select(dir => Path.Combine(dir, "umu-run")).FirstOrDefault(File.Exists);
    }

    private static string Home => Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

    // Steam's own folder (native install, the Deck, or the Flatpak).
    private static IEnumerable<string> SteamRoots()
    {
        string? dataHome = Environment.GetEnvironmentVariable("XDG_DATA_HOME");
        return new[]
        {
            Path.Combine(Path.IsPathFullyQualified(dataHome ?? "") ? dataHome! : Path.Combine(Home, ".local/share"), "Steam"),
            Path.Combine(Home, ".local/share/Steam"), Path.Combine(Home, ".steam/steam"), Path.Combine(Home, ".steam/root"),
            Path.Combine(Home, ".steam/debian-installation"),
            Path.Combine(Home, ".var/app/com.valvesoftware.Steam/.local/share/Steam"),
        }.Distinct().Where(Directory.Exists);
    }

    [GeneratedRegex(@"""path""\s+""((?:[^""\\]|\\.)+)""", RegexOptions.IgnoreCase)]
    private static partial Regex LibraryPath();

    // Every steamapps/common folder: the main one and the other libraries (SD card on the Deck) in libraryfolders.vdf.
    private static IEnumerable<(string Root, string Common)> SteamCommonFolders()
    {
        var seen = new HashSet<string>();
        foreach (string root in SteamRoots())
        {
            var libraries = new List<string> { root };
            foreach (string file in new[] { Path.Combine(root, "steamapps/libraryfolders.vdf"), Path.Combine(root, "config/libraryfolders.vdf") })
            {
                try
                {
                    if (File.Exists(file))
                        libraries.AddRange(LibraryPath().Matches(File.ReadAllText(file))
                            .Select(m => m.Groups[1].Value.Replace("\\\\", "\\").Replace("\\\"", "\"")));
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Debug.WriteLine(ex.Message); }
            }
            foreach (string library in libraries.Where(Path.IsPathFullyQualified))
            {
                string common = Path.GetFullPath(Path.Combine(library, "steamapps", "common"));
                if (Directory.Exists(common) && seen.Add(common)) yield return (root, common);
            }
        }
    }

    // Proton builds the player has installed, best first: CachyOS and GE builds, then Valve's own. With umu-run and
    // none installed, PROTONPATH stays unset and umu-run fetches its default (UMU-Proton).
    public static List<string> Installed()
    {
        var found = new List<string>();
        var folders = SteamRoots().Select(root => Path.Combine(root, "compatibilitytools.d"))
            .Concat(new[] { "/usr/share/steam/compatibilitytools.d" })
            .Concat(SteamCommonFolders().Select(library => library.Common));
        foreach (string dir in folders)
        {
            foreach (string tool in Directory.Exists(dir) ? Directory.GetDirectories(dir, "*", new EnumerationOptions { IgnoreInaccessible = true }) : [])
                if (IsProton(tool) && !found.Any(f => Path.GetFileName(f) == Path.GetFileName(tool)))
                    found.Add(tool);
        }
        static int Rank(string p)
        {
            string n = Path.GetFileName(p).ToLowerInvariant();
            return n.Contains("cachyos") ? 0 : n.Contains("ge-proton") || n.Contains("proton-ge") ? 1 : n.Contains("experimental") ? 2 : 3;
        }
        found = found.OrderBy(Rank).ThenByDescending(p => Path.GetFileName(p), StringComparer.OrdinalIgnoreCase).ToList();
        if (ProtonOverride is { } selected)
        {
            found.Remove(selected);
            found.Insert(0, selected);
        }
        return found;
    }

    public static bool IsProton(string path) => Path.IsPathFullyQualified(path) && File.Exists(Path.Combine(path, "proton"));

    public static string? ProtonOverride =>
        Environment.GetEnvironmentVariable("RESTREET_PROTON_PATH") is { } path && IsProton(path) ? path : null;

    // What the launcher can run Windows programs with, or why it can't (shown on the page).
    public static string? Missing(List<string> protons) =>
        UmuRun() != null || protons.Count > 0 ? null
            : "Proton was not found. Install Proton Experimental in Steam (Library → Tools), use umu-launcher, or set RESTREET_PROTON_PATH to the folder containing proton.";

    public static string Describe(List<string> protons) =>
        (protons.Count > 0 ? Path.GetFileName(protons[0]) : "UMU-Proton") + (UmuRun() != null ? " (umu)" : "");

    public static string DefaultPrefix(string root)
    {
        // A prefix beside the install (how the first CachyOS installs were made) is kept; otherwise one of our own.
        string beside = Path.GetFullPath(Path.Combine(root, "..", "prefix-restreet"));
        if (Directory.Exists(beside)) return beside;
        return Path.Combine(Home, ".local/share/restreet-mod-switcher/prefix");
    }

    // A Windows program started through Proton; the process ends with it ("waitforexitandrun").
    public static ProcessStartInfo StartInfo(string exe, string prefix, string? protonPath)
    {
        Directory.CreateDirectory(prefix);
        ProcessStartInfo info;
        string? umu = UmuRun();
        if (umu != null)
        {
            info = new ProcessStartInfo(umu);
            info.ArgumentList.Add(exe);
            info.Environment["GAMEID"] = "umu-restreet";
            info.Environment["STORE"] = "none";
            if (!string.IsNullOrEmpty(protonPath)) info.Environment["PROTONPATH"] = protonPath;
        }
        else
        {
            if (string.IsNullOrEmpty(protonPath)) throw new InvalidOperationException(Missing(new List<string>()));
            string proton = Path.Combine(protonPath, "proton");
            var libraries = SteamCommonFolders().ToArray();
            string? steamRoot = SteamRoots().FirstOrDefault(root => protonPath.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.Ordinal))
                ?? libraries.FirstOrDefault(lib => protonPath.StartsWith(lib.Common + Path.DirectorySeparatorChar, StringComparison.Ordinal)).Root;
            string? sniper = libraries.OrderByDescending(lib => lib.Root == steamRoot)
                .Select(lib => Path.Combine(lib.Common, "SteamLinuxRuntime_sniper", "_v2-entry-point")).FirstOrDefault(File.Exists);
            if (sniper != null)
            {
                info = new ProcessStartInfo(sniper);
                foreach (string a in new[] { "--verb=waitforexitandrun", "--", proton, "waitforexitandrun", exe }) info.ArgumentList.Add(a);
            }
            else
            {
                info = new ProcessStartInfo(proton);
                info.ArgumentList.Add("waitforexitandrun");
                info.ArgumentList.Add(exe);
            }
            info.Environment["STEAM_COMPAT_DATA_PATH"] = prefix;
            info.Environment["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = steamRoot ?? SteamRoots().FirstOrDefault() ?? Path.Combine(Home, ".local/share/Steam");
            info.Environment["SteamAppId"] = "0";
            info.Environment["SteamGameId"] = "0";
        }
        info.WorkingDirectory = Path.GetDirectoryName(exe)!;
        info.UseShellExecute = false;
        // Direct Proton uses <compatdata>/pfx. UMU takes the Wine prefix itself.
        // Existing installs with pfx -> . keep resolving to the original prefix.
        info.Environment["WINEPREFIX"] = Path.Combine(prefix, "pfx");
        return info;
    }
}
