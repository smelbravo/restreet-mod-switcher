using System.Diagnostics;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;

namespace FifaStreetLauncher;

public partial class LauncherForm
{
    private Process? p2pDirectProcess;
    private bool p2pDirectClosing;
    private bool p2pDirectStopping;
    private string p2pDirectStatus = "";
    private string p2pDirectInvite = "";
    private string p2pDirectLogs = "";
    private string p2pDirectRole = "";
    private bool p2pDirectError;

    private string P2pHelperPath => Path.Combine(AppContext.BaseDirectory, "P2P", "restreet-session.exe");
    private bool P2pDirectActive => p2pDirectProcess != null;

    private static object[] P2pDirectInterfaces() => NetworkInterface.GetAllNetworkInterfaces()
        .Where(n => n.OperationalStatus == OperationalStatus.Up && n.NetworkInterfaceType != NetworkInterfaceType.Loopback)
        .OrderByDescending(n => n.Name.Contains("Radmin", StringComparison.OrdinalIgnoreCase))
        .SelectMany(n => n.GetIPProperties().UnicastAddresses
            .Where(a => a.Address.AddressFamily == AddressFamily.InterNetwork && !IPAddress.IsLoopback(a.Address) &&
                !a.Address.Equals(IPAddress.Any) && !a.Address.ToString().StartsWith("169.254."))
            .Select(a => (object)new { name = n.Name, ip = a.Address.ToString() }))
        .ToArray();

    private void PushP2pDirect(bool includeInterfaces = false) => PostToPage(new
    {
        type = "p2pDirect", active = P2pDirectActive, stopping = p2pDirectStopping,
        available = File.Exists(P2pHelperPath), status = p2pDirectStatus, error = p2pDirectError,
        invite = p2pDirectInvite, logs = p2pDirectLogs, role = p2pDirectRole,
        interfaces = includeInterfaces ? P2pDirectInterfaces() : null,
        hasTestLog = p2pDirectLogs.Length != 0 && File.Exists(Path.Combine(p2pDirectLogs, "teste.log")),
        hasGameLog = p2pDirectLogs.Length != 0 && File.Exists(Path.Combine(p2pDirectLogs, p2pDirectRole == "host" ? "A" : "B", "game.log")),
    });

    private async Task SendP2pClubCrestAsync(JsonElement request)
    {
        if (!UseMod || !request.TryGetProperty("team", out var value) || !value.TryGetInt32(out int id) || id <= 0) return;
        string profile = modProfile, data = ModGamePath;
        try
        {
            byte[]? png = await Task.Run(() =>
            {
                var team = ModTeams.ReadTeams(data).FirstOrDefault(team => team.Id == id);
                return team == null ? null : ModCrests.ReadModCrest(data, team.AssetId);
            });
            if (!IsDisposed && profile == modProfile && data == ModGamePath)
                PostToPage(new { type = "p2pClubCrest", profile, id, png = png is null ? "" : Convert.ToBase64String(png) });
        }
        catch (Exception ex) when (ex is not OutOfMemoryException) { Debug.WriteLine(ex); }
    }

    private void StopP2pDirect()
    {
        if (p2pDirectProcess == null || p2pDirectStopping) return;
        p2pDirectStopping = true;
        p2pDirectStatus = "Ending session…";
        try { p2pDirectProcess.StandardInput.Close(); }
        catch (InvalidOperationException) { }
        catch (IOException) { }
        PushP2pDirect();
    }

    private async Task P2pDirectAsync(JsonElement request)
    {
        string Field(string name) => request.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? "" : "";
        string action = Field("action");
        if (action == "info") { PushP2pDirect(true); return; }
        if (action == "stop") { StopP2pDirect(); return; }
        if (action == "copy")
        {
            if (p2pDirectInvite.Length != 0) Clipboard.SetText(p2pDirectInvite);
            return;
        }
        if (action == "logFolder")
        {
            if (Directory.Exists(p2pDirectLogs)) Process.Start(new ProcessStartInfo(p2pDirectLogs) { UseShellExecute = true });
            return;
        }
        if (action is "testLog" or "gameLog")
        {
            if (p2pDirectLogs.Length == 0) return;
            string path = action == "testLog" ? Path.Combine(p2pDirectLogs, "teste.log") :
                Path.Combine(p2pDirectLogs, p2pDirectRole == "host" ? "A" : "B", "game.log");
            if (File.Exists(path)) Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
            return;
        }
        if (action is not ("host" or "guest") || P2pDirectActive) return;
        FileStream? playLock = null;
        Process? process = null;
        try
        {
            if (gameRunning || launchingGame || OtherGameFromHere() is not null)
                throw new InvalidOperationException("Close ReStreet before starting a P2P match.");
            if (!File.Exists(P2pHelperPath)) throw new InvalidOperationException("The private match helper is missing.");
            var profile = P2pSelectedProfile() ?? throw new InvalidOperationException("Select Vanilla or an installed mod.");
            string id = profile.Id == "vanilla" ? "vanilla" : profile.Id.Replace("thunderstore:", "", StringComparison.OrdinalIgnoreCase).ToLowerInvariant();
            string version = id == "vanilla" ? "" : profile.Version;
            string exe = Path.GetFullPath(exePathBox.Text.Trim());
            string vanilla = Path.GetFullPath(gamePathBox.Text.Trim());
            string binaries = Path.GetDirectoryName(exe)!;
            string data = UseMod ? Path.GetFullPath(ModGamePath) : vanilla;
            if (!File.Exists(exe) || !File.Exists(Path.Combine(vanilla, "default.xex")) || !File.Exists(Path.Combine(data, "default.xex")))
                throw new InvalidOperationException("Configure the game folders before starting P2P.");
            if (id != "vanilla" && (id, version) is not (("inibagteam/mod_fifa_street_2026", "1.0.2") or ("restreetmodswitcher/fifa_street_classic", "0.1.0")))
                throw new InvalidOperationException("This test supports Vanilla, FIFA Street 2026 1.0.2 and Classic 0.1.0.");
            if (RecompSetup.DataRoot != null) playLock = RecompSetup.LockData();
            SaveSettings();
            string scratch = Directory.Exists(@"E:\Temp") ? @"E:\Temp\ReStreet-1v1-partida" : Path.Combine(RecompSetup.UserRoot, "P2P-Testes");
            string temp = Path.Combine(scratch, "Temp");
            Directory.CreateDirectory(temp);
            bool worldTour = request.TryGetProperty("worldTour", out var wt) && wt.ValueKind == JsonValueKind.True;
            int team = worldTour ? 0 : request.TryGetProperty("team", out var t) && t.TryGetInt32(out int selectedTeam) ? selectedTeam : -1;
            int[] allowedTeams = worldTour ? [0] : ModTeams.ReadTeams(data, "en", vanilla).Select(item => item.Id).ToArray();
            if (!allowedTeams.Contains(team)) throw new InvalidOperationException("Select a team in the active profile.");
            string mode = Field("mode");
            int stadium = request.TryGetProperty("stadium", out var stadiumValue) && stadiumValue.TryGetInt32(out int selectedStadium) ? selectedStadium : 1047;
            int port = request.TryGetProperty("port", out var p) && p.TryGetInt32(out int parsed) ? parsed : 29817;
            string? savesRoot = RecompSetup.DataRoot is { } managed ? Path.Combine(managed, "saves") : PrivateP2pPreview.ImportedSavesRoot;
            var settings = new { role = action, root = RecompSetup.UserRoot, binaries, vanilla, data, savesRoot,
                profileId = id, version, worldTour, team, allowedTeams, mode, stadium, scratch, playerName = LoadOnlineConfig()?.Name ?? "", bind = Field("bind"), advertise = Field("advertise"),
                port, invite = Field("invite").Trim() };
            var start = new ProcessStartInfo(P2pHelperPath)
            {
                WorkingDirectory = Path.GetDirectoryName(P2pHelperPath)!, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            };
            start.Environment["TEMP"] = temp;
            start.Environment["TMP"] = temp;
            process = Process.Start(start) ?? throw new InvalidOperationException("Unable to start private match helper.");
            p2pDirectProcess = process;
            p2pDirectRole = action;
            p2pDirectStatus = "Preparing private match…";
            p2pDirectError = false; p2pDirectInvite = ""; p2pDirectLogs = "";
            PushP2pDirect();
            var stderr = process.StandardError.ReadToEndAsync();
            await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(settings));
            await process.StandardInput.FlushAsync();
            while (await process.StandardOutput.ReadLineAsync() is { } line)
            {
                using var message = JsonDocument.Parse(line);
                string kind = message.RootElement.GetProperty("kind").GetString() ?? "";
                string text = message.RootElement.GetProperty("message").GetString() ?? "";
                if (kind == "logs") p2pDirectLogs = text;
                else if (!p2pDirectStopping && kind == "error") { p2pDirectStatus = text; p2pDirectError = true; }
                else if (!p2pDirectStopping && kind == "invite") { p2pDirectInvite = text; p2pDirectStatus = "Invite ready. Waiting for the other player."; }
                else if (!p2pDirectStopping && kind == "status") p2pDirectStatus = text;
                PushP2pDirect();
            }
            await process.WaitForExitAsync();
            string error = await stderr;
            if (!string.IsNullOrWhiteSpace(error) && p2pDirectLogs.Length != 0)
                File.AppendAllText(Path.Combine(p2pDirectLogs, "teste.log"), Environment.NewLine + error + Environment.NewLine);
            if (process.ExitCode != 0 && !p2pDirectError && !p2pDirectStopping)
                throw new InvalidOperationException("Private match failed. Check the session logs.");
            if (!p2pDirectError) p2pDirectStatus = "Session ended.";
        }
        catch (Exception error)
        {
            p2pDirectStatus = error.Message;
            p2pDirectError = true;
        }
        finally
        {
            if (process != null)
            {
                try { process.StandardInput.Close(); } catch (IOException) { } catch (InvalidOperationException) { }
                try { await process.WaitForExitAsync(); } catch (InvalidOperationException) { }
                process.Dispose();
            }
            playLock?.Dispose();
            p2pDirectProcess = null; p2pDirectInvite = ""; p2pDirectStopping = false;
            PushP2pDirect();
            if (p2pDirectClosing && !IsDisposed) Close();
        }
    }
}
