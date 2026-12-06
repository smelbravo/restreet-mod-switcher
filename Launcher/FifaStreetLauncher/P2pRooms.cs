using System.Net.Http;
using System.Text;
using System.Security.Cryptography;
using System.Text.Json;

namespace FifaStreetLauncher;

public partial class LauncherForm
{
    // P2P sessions use their own identity. The official player's key never leaves the official lobby client.
    private static readonly HttpClient P2pHttp = new(new HttpClientHandler { AllowAutoRedirect = false })
    {
        Timeout = TimeSpan.FromSeconds(5),
        MaxResponseContentBufferSize = 512 * 1024,
    };
    private static readonly JsonSerializerOptions P2pJson = new(JsonSerializerDefaults.Web);
    private readonly string p2pToken = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
    private readonly SemaphoreSlim p2pRequests = new(1, 1);

    private sealed record P2pProfile(string Id, string Version, string Name);

    private P2pProfile? P2pSelectedProfile()
    {
        if (!UseMod) return new("vanilla", "base", "Vanilla");
        var mod = InstalledMods().FirstOrDefault(item => item.Id == modProfile);
        return mod?.Version is { Length: > 0 } version ? new(mod.Id, version, mod.Name.Replace('_', ' ')) : null;
    }

    private static Uri? P2pRoomsEndpoint()
    {
        string? value = Environment.GetEnvironmentVariable("RESTREET_P2P_ROOMS_URL");
        if (!Uri.TryCreate(value, UriKind.Absolute, out var address) || address.UserInfo.Length != 0 ||
            address.Fragment.Length != 0 || address.Query.Length != 0 ||
            address.Scheme != Uri.UriSchemeHttps && !(address.IsLoopback && address.Scheme == Uri.UriSchemeHttp))
            return null;
        return new Uri(address, "/v1/p2p/rooms");
    }

    private async Task P2pRoomsAsync(JsonElement request)
    {
        string Field(string name) => request.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? "" : "";
        int Number(string name) => request.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number &&
            value.TryGetInt32(out int number) ? number : 0;

        string action = Field("action");
        if (action is not ("list" or "create" or "check" or "join" or "leave" or "start")) return;
        var endpoint = P2pRoomsEndpoint();
        var profile = P2pSelectedProfile();
        string? player = LoadOnlineConfig()?.Name;

        void Reply(string? error, JsonElement? data = null) =>
            PostToPage(new { type = "p2pRooms", action, profile, available = endpoint != null &&
                profile != null && !string.IsNullOrWhiteSpace(player), error, data });

        if (endpoint == null) { Reply("The P2P room service is not configured."); return; }
        if (action == "start" && !endpoint.IsLoopback) { Reply("Local game testing is disabled on this room service."); return; }
        if (string.IsNullOrWhiteSpace(player)) { Reply("Set your player name in Online settings."); return; }
        if (profile == null) { Reply("Select Vanilla or an installed mod with a version."); return; }

        if (action == "list")
        {
            if (!p2pRequests.Wait(0)) return;
        }
        else
        {
            await p2pRequests.WaitAsync();
        }

        try
        {
            var body = new
            {
                action, token = p2pToken, player, profile,
                room = Number("room"), title = Field("title"), mode = Field("mode"),
                stadium = Number("stadium"), team = Number("team"),
                teamName = Field("teamName"), password = Field("password"),
            };
            using var content = new StringContent(JsonSerializer.Serialize(body, P2pJson), Encoding.UTF8, "application/json");
            using var response = await P2pHttp.PostAsync(endpoint, content);
            using var payload = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
            if (profile != P2pSelectedProfile() || player != LoadOnlineConfig()?.Name)
            {
                Reply("The selected game profile or player name changed.");
                return;
            }
            if (payload.RootElement.ValueKind != JsonValueKind.Object)
                Reply("The P2P room service returned an invalid response.");
            else if (payload.RootElement.TryGetProperty("error", out var error) && error.ValueKind == JsonValueKind.String)
                Reply(error.GetString());
            else if (!response.IsSuccessStatusCode)
                Reply("The P2P room service could not process the request.");
            else
                Reply(null, payload.RootElement.Clone());
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException)
        {
            Reply("P2P room service not reachable.");
        }
        finally
        {
            p2pRequests.Release();
        }
    }
}
