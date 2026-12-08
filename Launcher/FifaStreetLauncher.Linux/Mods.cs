using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using static FifaStreetLauncher.ModProfileFiles;

namespace FifaStreetLauncher.Linux;

internal sealed partial class Launcher
{
    private static readonly (string Id, string Name, string Folder)[] ManualMods =
    [
        ("classic", "FIFA Street Classic", "Classic"),
        ("street2026", "FIFA Street 2026", "2026"),
    ];

    private readonly Dictionary<string, string> manualProfiles = new(StringComparer.Ordinal);
    private readonly HashSet<string> removedManualProfiles = new(StringComparer.Ordinal);
    private readonly Dictionary<string, ThunderstoreModProfile> communityProfiles = new(StringComparer.OrdinalIgnoreCase);
    private string modProfile = "vanilla";
    private bool UseMod => modProfile != "vanilla";
    private bool ModsLocked => gameRunning || thunderstoreInstalling;
    private string ThunderstoreInstallRoot => Path.Combine(userRoot, "Mods", "Thunderstore");
    private string ThunderstoreVanillaPath => gameRoot;
    private string? ActiveModPath => manualProfiles.GetValueOrDefault(modProfile) ?? communityProfiles.GetValueOrDefault(modProfile)?.GamePath;

    public Func<string, string, Task<string?>>? PickModFolder { get; set; }

    private sealed record InstalledMod(string id, string name, string path, bool manual, string? author = null, string? version = null);

    private IEnumerable<InstalledMod> InstalledMods()
    {
        foreach (var (id, name, _) in ManualMods)
            if (manualProfiles.TryGetValue(id, out string? path) && IsSeparateMod(path))
                yield return new InstalledMod(id, name, path, true);
        foreach (var mod in communityProfiles.Values)
            if (IsSeparateMod(mod.GamePath))
                yield return new InstalledMod(mod.Id, mod.Name, mod.GamePath, false, mod.Author, mod.Version);
    }

    private bool IsSeparateMod(string path) => Path.IsPathFullyQualified(path) && HasModGameFiles(path) && !SameGameFolder(path, gameRoot);

    private static bool SameGameFolder(string first, string second)
    {
        static string Canonical(string path)
        {
            var dir = new DirectoryInfo(Path.TrimEndingDirectorySeparator(Path.GetFullPath(path)));
            return (dir.ResolveLinkTarget(true) ?? dir).FullName;
        }
        return string.Equals(Canonical(first), Canonical(second), StringComparison.Ordinal);
    }

    private void LoadModSettings(JsonNode? settings)
    {
        if (settings?["removedManualProfiles"] is JsonArray removed)
            foreach (var (id, _, _) in ManualMods)
                if (removed.Any(value => value is JsonValue json && json.TryGetValue<string>(out string? saved) && saved == id))
                    removedManualProfiles.Add(id);

        foreach (var (id, _, folder) in ManualMods)
        {
            if (removedManualProfiles.Contains(id)) continue;
            string path = settings?["manualProfiles"]?[id]?.GetValue<string>() ?? "";
            if (!IsSeparateMod(path)) path = Path.Combine(userRoot, "Mods", folder, "Game");
            if (IsSeparateMod(path)) manualProfiles[id] = path;
        }

        foreach (var profile in settings?["thunderstoreProfiles"]?.Deserialize<ThunderstoreModProfile[]>() ?? [])
        {
            if (profile?.Author is { } author && profile.Name is { } name && profile.GamePath is { } path &&
                PackageSegment.IsMatch(author) && PackageSegment.IsMatch(name) && IsSeparateMod(path))
                communityProfiles.TryAdd(profile.Id, profile);
        }

        string? selected = settings?["modProfile"]?.GetValue<string>();
        modProfile = InstalledMods().FirstOrDefault(mod => mod.id == selected)?.id ?? "vanilla";
    }

    private void SaveModSettings(JsonObject settings)
    {
        settings["modProfile"] = modProfile;
        settings["manualProfiles"] = JsonSerializer.SerializeToNode(manualProfiles);
        settings["removedManualProfiles"] = JsonSerializer.SerializeToNode(removedManualProfiles);
        settings["thunderstoreProfiles"] = JsonSerializer.SerializeToNode(communityProfiles.Values);
    }

    private void SelectModProfile(string? id)
    {
        lock (sync)
        {
            if (gameRunning || id == null || (id != "vanilla" && !InstalledMods().Any(mod => mod.id == id))) return;
            string previous = modProfile;
            modProfile = id;
            if (!SaveSettings()) modProfile = previous;
            UpdateEnabled();
            status = ReadyText();
        }
    }

    private async Task BrowseModGame(string id, string? selected)
    {
        if (!ManualMods.Any(mod => mod.Id == id)) return;
        string initial;
        lock (sync)
        {
            if (ModsLocked) return;
            initial = manualProfiles.GetValueOrDefault(id) ?? root;
        }
        if (string.IsNullOrWhiteSpace(selected) && PickModFolder != null)
            selected = await PickModFolder("Select the mod's Game folder", initial);
        if (selected == null) return;
        lock (sync)
        {
            if (ModsLocked) return;
            string path = selected.Trim();
            if (!Path.IsPathFullyQualified(path))
            {
                PostModFolderResult("Enter the full path to the mod's Game folder.", false);
                return;
            }
            path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
            if (HasModGameFiles(Path.Combine(path, "Game"))) path = Path.Combine(path, "Game");
            if (!IsSeparateMod(path) || InstalledMods().Any(mod => mod.id != id && SameGameFolder(mod.path, path)))
            {
                PostModFolderResult("Choose a separate mod folder containing default.xex and data0.big.", false);
                return;
            }
            string? oldPath = manualProfiles.GetValueOrDefault(id);
            bool wasRemoved = removedManualProfiles.Remove(id);
            manualProfiles[id] = path;
            if (!SaveSettings())
            {
                if (oldPath != null) manualProfiles[id] = oldPath;
                else manualProfiles.Remove(id);
                if (wasRemoved) removedManualProfiles.Add(id);
                PostModFolderResult("Could not save the mod folder.", false);
            }
            else PostModFolderResult("Mod folder added. Select the profile to play it.", true);
        }
        PushState(true);
    }

    private void PostModFolderResult(string message, bool ok) =>
        Post(new { type = "modAction", error = !ok, note = message });

    private void RemoveModProfile(string id, string? path)
    {
        lock (sync)
        {
            if (ModsLocked || InstalledMods().FirstOrDefault(mod => mod.id == id && mod.path == path) is not { } found) return;
            string previous = modProfile;
            var community = communityProfiles.GetValueOrDefault(id);
            if (found.manual)
            {
                manualProfiles.Remove(id);
                removedManualProfiles.Add(id);
            }
            else communityProfiles.Remove(id);
            if (modProfile == id) modProfile = "vanilla";
            bool saved = SaveSettings();
            if (!saved)
            {
                modProfile = previous;
                if (community != null) communityProfiles[id] = community;
                else
                {
                    manualProfiles[id] = found.path;
                    removedManualProfiles.Remove(id);
                }
            }
            UpdateEnabled();
            status = ReadyText();
            Post(new { type = "modUninstall", error = !saved,
                note = saved ? "Profile removed. Game files and saves are kept." : "Could not remove the profile." });
        }
    }

    private bool SetCommunityProfile(ThunderstoreModProfile profile)
    {
        lock (sync)
        {
            var oldProfile = communityProfiles.GetValueOrDefault(profile.Id);
            string oldSelected = modProfile;
            communityProfiles[profile.Id] = profile;
            modProfile = profile.Id;
            bool saved = SaveSettings();
            if (!saved)
            {
                if (oldProfile == null) communityProfiles.Remove(profile.Id);
                else communityProfiles[profile.Id] = oldProfile;
                modProfile = oldSelected;
            }
            UpdateEnabled();
            status = ReadyText();
            return saved;
        }
    }

    private bool BeginThunderstoreInstall(string id)
    {
        lock (sync)
        {
            if (thunderstoreInstalling) return false;
            if (gameRunning)
            {
                ReportThunderstoreInstall(id, "Close the game before installing a mod.", true);
                return false;
            }
            thunderstoreInstalling = true;
        }
        PushState(true);
        return true;
    }

    private void EndThunderstoreInstall()
    {
        lock (sync) thunderstoreInstalling = false;
        PushState(true);
    }

    private bool ThunderstoreGameRunning() => gameRunning;
    private void PushGlassState(bool force) => PushState(force);
    private void PostToPage(object message) => Post(message);
    private static void OpenThunderstoreUrl(Uri url) =>
        Process.Start(new ProcessStartInfo("xdg-open") { ArgumentList = { url.AbsoluteUri }, UseShellExecute = false })?.Dispose();

    private string SavesPath() => UseMod ? Path.Combine(userRoot, "saves", "ModProfiles", modProfile switch
    {
        "classic" => "FifaStreetClassic",
        "street2026" => "FifaStreet2026",
        _ => Path.Combine("Thunderstore", ThunderstoreProfileHash(modProfile))
    }) : Path.Combine(userRoot, "saves");
}
