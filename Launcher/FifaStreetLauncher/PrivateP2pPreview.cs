using System.Drawing;
using System.Text.Json;

namespace FifaStreetLauncher;

// A portable copy of the test launcher imports paths and local settings from an existing installation.
// The original installation and its saves remain outside the preview's writable configuration.
internal static class PrivateP2pPreview
{
    internal static bool Enabled => File.Exists(Path.Combine(AppContext.BaseDirectory, ".private-p2p-preview"));
    private static string LocalSettings => Path.Combine(AppContext.BaseDirectory, "settings.json");
    private static string SourceFile => Path.Combine(AppContext.BaseDirectory, ".private-p2p-source.json");
    private sealed record Installation(string Binaries, string Game, string SettingsRoot, string? SavesRoot);
    private sealed record Source(string? SavesRoot);

    internal static string? ImportedSavesRoot
    {
        get
        {
            if (!Enabled || !File.Exists(SourceFile)) return null;
            try { return JsonSerializer.Deserialize<Source>(File.ReadAllText(SourceFile))?.SavesRoot; }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
        }
    }

    private static LauncherSettings? ReadSettings(string path)
    {
        if (!File.Exists(path)) return null;
        try { return JsonSerializer.Deserialize<LauncherSettings>(File.ReadAllText(path)); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }

    private static Installation? FindInstallation(string selected)
    {
        string root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(selected));
        string? parent = Path.GetDirectoryName(root);
        var candidates = new List<string> { root, Path.Combine(root, "base"), Path.Combine(root, "recompdata", "base") };
        if (parent != null && Path.GetFileName(root).ToLowerInvariant() is "binaries" or "game" or "gamedata" or "base" or "recompdata")
        {
            candidates.Add(parent);
            candidates.Add(Path.Combine(parent, "recompdata", "base"));
        }
        foreach (string candidate in candidates.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            string? bin = new[] { Path.Combine(candidate, "Binaries"), Path.Combine(candidate, "Game"), candidate }
                .FirstOrDefault(path => File.Exists(Path.Combine(path, "fifastreet.exe")) && File.Exists(Path.Combine(path, "rexruntime.dll")));
            string? game = new[] { Path.Combine(candidate, "Game"), Path.Combine(candidate, "GameData"), candidate }
                .FirstOrDefault(path => ModProfileFiles.HasModGameFiles(path));
            if (bin == null || game == null) continue;
            string source = candidate;
            string? managed = null;
            if (Path.GetFileName(candidate).Equals("base", StringComparison.OrdinalIgnoreCase) && Path.GetDirectoryName(candidate) is { } data)
            {
                if (Path.GetFileName(data).Equals("recompdata", StringComparison.OrdinalIgnoreCase) || File.Exists(Path.Combine(data, "settings.json")) || Directory.Exists(Path.Combine(data, "saves")))
                    managed = data;
            }
            else if (Path.GetFileName(root).Equals("recompdata", StringComparison.OrdinalIgnoreCase) &&
                File.Exists(Path.Combine(root, "settings.json"))) managed = root;
            else if (!File.Exists(Path.Combine(candidate, "settings.json")) &&
                File.Exists(Path.Combine(candidate, "recompdata", "settings.json"))) managed = Path.Combine(candidate, "recompdata");
            if (managed != null) source = managed;
            return new(bin, game, source, managed == null ? null : Path.Combine(managed, "saves"));
        }
        return null;
    }

    private static void Import(Installation installation)
    {
        var settings = ReadSettings(Path.Combine(installation.SettingsRoot, "settings.json")) ?? new LauncherSettings();
        settings.ExePath = Path.Combine(installation.Binaries, "fifastreet.exe");
        settings.GamePath = installation.Game;
        settings.OnlineMode = false;
        settings.ModProfile = "vanilla";
        settings.ClassicSelected = false;
        settings.ManualModSetup = false;
        settings.ThunderstoreProfiles = (settings.ThunderstoreProfiles ?? [])
            .Where(item => !string.IsNullOrWhiteSpace(item.GamePath))
            .Select(item => item with { GamePath = Path.GetFullPath(item.GamePath, installation.SettingsRoot) })
            .Where(item => ModProfileFiles.HasModGameFiles(item.GamePath) &&
                !string.Equals(item.GamePath, installation.Game, StringComparison.OrdinalIgnoreCase))
            .ToArray();
        File.WriteAllText(SourceFile, JsonSerializer.Serialize(new Source(installation.SavesRoot)));
        File.WriteAllText(LocalSettings, JsonSerializer.Serialize(settings, new JsonSerializerOptions { WriteIndented = true }));
    }

    internal static bool Configure()
    {
        if (!Enabled) return true;
        Environment.SetEnvironmentVariable("RESTREET_NO_UPDATE", "1");
        Environment.SetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER", Path.Combine(AppContext.BaseDirectory, "cache", "WebView2"));
        var previous = ReadSettings(LocalSettings);
        if (previous?.ExePath is { } exe && File.Exists(exe) &&
            previous.GamePath is { } game && ModProfileFiles.HasModGameFiles(game)) return true;
        using var form = new Form
        {
            Text = "ReStreet Mod Switcher · P2P Test",
            StartPosition = FormStartPosition.CenterScreen, FormBorderStyle = FormBorderStyle.FixedDialog,
            MaximizeBox = false, MinimizeBox = false, AutoScaleMode = AutoScaleMode.Dpi,
            ClientSize = new Size(660, 218), BackColor = Color.FromArgb(15, 23, 28), ForeColor = Color.White,
            Font = new Font("Segoe UI", 10F),
        };
        var title = new Label { Text = "Choose your existing game installation", Location = new Point(20, 18), Size = new Size(620, 27), Font = new Font("Segoe UI", 13F, FontStyle.Bold) };
        var detail = new Label { Text = "Select ReStreet, Mod Switcher or the RecompLauncher recompdata folder.", Location = new Point(20, 53), Size = new Size(620, 25), ForeColor = Color.FromArgb(177, 196, 209) };
        var path = new TextBox { Location = new Point(20, 89), Size = new Size(505, 30) };
        var browse = new Button { Text = "Browse…", Location = new Point(535, 86), Size = new Size(105, 34) };
        var status = new Label { Location = new Point(20, 127), Size = new Size(620, 42), ForeColor = Color.FromArgb(255, 142, 142) };
        var cancel = new Button { Text = "Cancel", Location = new Point(418, 174), Size = new Size(105, 34), DialogResult = DialogResult.Cancel };
        var confirm = new Button { Text = "Continue", Location = new Point(535, 174), Size = new Size(105, 34), BackColor = Color.FromArgb(255, 207, 46), ForeColor = Color.Black, FlatStyle = FlatStyle.Flat };
        form.Controls.AddRange([title, detail, path, browse, status, cancel, confirm]);
        form.AcceptButton = confirm; form.CancelButton = cancel;
        browse.Click += (_, _) =>
        {
            using var picker = new FolderBrowserDialog { Description = "Choose your game installation folder", UseDescriptionForTitle = true, ShowNewFolderButton = false };
            if (Directory.Exists(path.Text)) picker.SelectedPath = path.Text;
            if (picker.ShowDialog(form) == DialogResult.OK) path.Text = picker.SelectedPath;
        };
        confirm.Click += (_, _) =>
        {
            try
            {
                string selected = path.Text.Trim().Trim('"');
                var installation = Directory.Exists(selected) ? FindInstallation(selected) : null;
                if (installation == null)
                {
                    status.Text = "Select a folder containing a working ReStreet installation.";
                    return;
                }
                Import(installation);
                form.DialogResult = DialogResult.OK;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or JsonException)
            {
                status.Text = ex.Message;
            }
        };
        return form.ShowDialog() == DialogResult.OK;
    }
}
