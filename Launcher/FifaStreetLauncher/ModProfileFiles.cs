using System.Security.Cryptography;
using System.Text;

namespace FifaStreetLauncher;

public sealed record ThunderstoreModProfile(string Author, string Name, string GamePath)
{
    internal string Id => "thunderstore:" + Author + "/" + Name;
    public string? Version { get; init; }
}

internal static class ModProfileFiles
{
    internal static bool HasModGameFiles(string path) =>
        !string.IsNullOrWhiteSpace(path) && File.Exists(Path.Combine(path, "default.xex")) &&
        File.Exists(Path.Combine(path, "data0.big"));

    internal static string ThunderstoreProfileHash(string id) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(id.ToLowerInvariant())));

    internal static string ThunderstoreProfileKey(string id) => ThunderstoreProfileHash(id)[..16];

    internal static string? ManualModUrl(string id, bool download) => (id, download) switch
    {
        ("street2026", true) => "https://drive.google.com/file/d/1XKbAZtVdSmj5AMh3z9BkJjzxTupsrrLO/view",
        ("street2026", false) => "https://x.com/Jespindola15_/status/2114423014209024459",
        ("classic", true) => "https://sharemods.com/8i7py52glnt4/FIFAStreetClassic.zip.html",
        ("classic", false) => "https://www.patreon.com/biavva/posts/patch-fifa-beta-173393762",
        _ => null
    };
}
