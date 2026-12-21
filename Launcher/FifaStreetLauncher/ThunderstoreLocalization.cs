using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace FifaStreetLauncher;

internal static class ThunderstoreLocalization
{
    private const int MaximumArchiveSize = 32 * 1024 * 1024;
    private static readonly string[] Archives = ["locale.big", "locale_ptbr.big", "locale_ptpt.big"];
    private sealed record ArchiveEntry(int DirectoryOffset, int Offset, int Length, string Name)
    {
        internal bool IsDatabase => Name.EndsWith(".db", StringComparison.OrdinalIgnoreCase);
    }
    private sealed record TextEntry(int Hash, string Key, string? Text);
    private sealed record TextDatabase(int Table, int Records, List<TextEntry> Entries);
    private sealed record PortugalEdit(int Offset, int Length, string Replacement);
    private sealed record PortugalOverride(string Hash, PortugalEdit[] Edits);

    // The existing PT-PT adaptation is derived from the player's installed Brazilian Portuguese text.
    private static readonly Dictionary<string, string> PortugalTerms =
        ("elenco=plantel;times=equipas;time=equipa;equipes=equipas;equipe=equipa;goleiros=guarda-redes;goleiro=guarda-redes;" +
         "gols=golos;gol=golo;gramado=relvado;chutes=remates;chute=remate;telas=ecrãs;tela=ecrã;arquivos=ficheiros;arquivo=ficheiro;" +
         "usuário=utilizador;usuários=utilizadores;salvar=guardar;baixar=descarregar;controles=comandos;controle=comando;" +
         "treinamento=treino;você pode=podes;selecione=seleciona;pressione=prime;aperte=prime;uniformes=equipamentos;uniforme=equipamento;" +
         "escalação=alinhamento;atacantes=avançados;atacante=avançado;zagueiros=defesas;zagueiro=defesa;conectado=ligado;" +
         "desconectado=desligado;conexão=ligação;configurações=definições;dicas=sugestões")
        .Split(';').Select(pair => pair.Split('=')).ToDictionary(pair => pair[0], pair => pair[1], StringComparer.OrdinalIgnoreCase);
    private static readonly Regex PortugalWords = new(@"(?<![\p{L}\p{N}_])(?:" +
        string.Join("|", PortugalTerms.Keys.OrderByDescending(word => word.Length).Select(Regex.Escape)) + @")(?![\p{L}\p{N}_])",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static Dictionary<string, PortugalOverride> LoadPortugalOverrides()
    {
        using var resource = typeof(ThunderstoreLocalization).Assembly.GetManifestResourceStream("PortugalLocaleOverrides.json")
            ?? throw new InvalidDataException("The Portuguese locale adaptation is missing.");
        return JsonSerializer.Deserialize<Dictionary<string, PortugalOverride>>(resource)
            ?? throw new InvalidDataException("Invalid Portuguese locale adaptation.");
    }

    internal static void EnsurePortuguesePortugal(string game)
    {
        string folder = Path.Combine(game, "data", "loc");
        string target = Path.Combine(folder, "locale_ptpt.big");
        if (File.Exists(target)) return;
        var source = new FileInfo(Path.Combine(folder, "locale_ptbr.big"));
        if (!source.Exists) throw new IOException("Português (Portugal): locale_ptbr.big is missing for this game profile.");

        byte[] archive = ReadArchive(source);
        var entries = ReadArchiveDirectory(archive, out int firstEntry);
        var replacements = new Dictionary<ArchiveEntry, byte[]>();
        var databases = entries.Where(entry => GameLocaleStrings.LanguageOf(source.Name, entry.Name) == "pt-BR").ToArray();
        if (databases.Length == 0) throw new InvalidDataException("The Brazilian Portuguese locale has no English-slot database.");
        var overrides = LoadPortugalOverrides();
        foreach (var entry in databases)
        {
            var database = archive.AsSpan(entry.Offset, entry.Length);
            var updates = new Dictionary<string, string>();
            foreach (var row in ReadDatabase(database).Entries)
            {
                if (row.Text == null) continue;
                string translation = PortugalWords.Replace(row.Text, match =>
                {
                    string value = PortugalTerms[match.Value];
                    if (match.Value == match.Value.ToUpperInvariant()) return value.ToUpperInvariant();
                    return char.IsUpper(match.Value[0]) ? char.ToUpperInvariant(value[0]) + value[1..] : value;
                });
                // Preserve the hand-edited PT-PT text only when the source matches;
                // a mod can have different dialogue or names for the same key.
                if (overrides.TryGetValue(row.Key, out var custom) &&
                    Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(translation))) == custom.Hash)
                {
                    var edited = new StringBuilder(translation);
                    foreach (var edit in custom.Edits.Reverse())
                        edited.Remove(edit.Offset, edit.Length).Insert(edit.Offset, edit.Replacement);
                    translation = edited.ToString();
                }
                if (translation != row.Text) updates[row.Key] = translation;
            }
            if (updates.Count > 0) replacements.Add(entry, UpdateDatabase(database, updates));
        }
        string staged = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(staged, replacements.Count == 0 ? archive : UpdateArchive(archive, entries, firstEntry, replacements, CancellationToken.None));
            File.Move(staged, target, overwrite: false);
        }
        catch (IOException) when (File.Exists(target)) { /* Another launcher created the archive. */ }
        finally { if (File.Exists(staged)) File.Delete(staged); }
    }

    internal static string? PreparePortugueseLocale(string game, bool portugal)
    {
        string folder = Path.Combine(game, "data", "loc");
        string brazilian = Path.Combine(folder, "locale_ptbr.big");
        RestorePortugueseLocale(brazilian);
        if (!portugal) return null;

        EnsurePortuguesePortugal(game);
        string staged = brazilian + ".switcher-stage";
        try
        {
            File.Copy(Path.Combine(folder, "locale_ptpt.big"), staged, true);
            File.Replace(staged, brazilian, brazilian + ".switcher-original");
            return brazilian;
        }
        finally { if (File.Exists(staged)) File.Delete(staged); }
    }

    internal static void RestorePortugueseLocale(string brazilian)
    {
        string original = brazilian + ".switcher-original";
        if (File.Exists(original)) File.Move(original, brazilian, true);
    }

    internal static void Apply(Stream input, long size, string game, CancellationToken cancellation)
    {
        if (size is <= 0 or > 1024 * 1024) throw new InvalidDataException("Invalid localization package size.");
        using var document = JsonDocument.Parse(input);
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("Invalid localization package strings.");
        var localizations = new Dictionary<string, Dictionary<string, string>>(StringComparer.OrdinalIgnoreCase);
        Dictionary<string, string> common = new();
        if (root.TryGetProperty("languages", out var languages) && languages.ValueKind == JsonValueKind.Object)
        {
            if (root.TryGetProperty("strings", out var defaults)) common = ReadUpdates(defaults);
            foreach (var language in languages.EnumerateObject())
            {
                if (!GameLocaleStrings.Supports(language.Name) ||
                    !localizations.TryAdd(language.Name, ReadUpdates(language.Value)))
                    throw new InvalidDataException("Invalid localization package language.");
            }
        }
        else common = ReadUpdates(root);
        if (common.Count == 0 && localizations.Values.All(strings => strings.Count == 0))
            throw new InvalidDataException("The localization package contains no strings.");

        if (localizations.ContainsKey("pt-PT") && File.Exists(Path.Combine(game, "data", "loc", "locale_ptbr.big")))
            EnsurePortuguesePortugal(game);

        string folder = Path.Combine(game, "data", "loc");
        bool applied = false;
        foreach (string name in Archives)
        {
            cancellation.ThrowIfCancellationRequested();
            var file = new FileInfo(Path.Combine(folder, name));
            if (!file.Exists) continue;
            byte[] archive = ReadArchive(file);
            var entries = ReadArchiveDirectory(archive, out int firstEntry);
            var replacements = new Dictionary<ArchiveEntry, byte[]>();
            foreach (var entry in entries.Where(entry => entry.IsDatabase))
            {
                cancellation.ThrowIfCancellationRequested();
                string? language = GameLocaleStrings.LanguageOf(name, entry.Name);
                var updates = new Dictionary<string, string>(common);
                if (language != null && localizations.TryGetValue(language, out var translations))
                    foreach (var translation in translations) updates[translation.Key] = translation.Value;
                if (updates.Count > 0)
                    replacements.Add(entry, UpdateDatabase(archive.AsSpan(entry.Offset, entry.Length), updates));
            }
            if (replacements.Count > 0)
                File.WriteAllBytes(file.FullName, UpdateArchive(archive, entries, firstEntry, replacements, cancellation));
            applied = true;
        }
        if (!applied) throw new InvalidDataException("The base installation has no locale archives.");
    }

    private static Dictionary<string, string> ReadUpdates(JsonElement element)
    {
        var updates = element.Deserialize<Dictionary<string, string>>();
        if (updates == null || updates.Count > 8192 ||
            updates.Any(entry => Encoding.UTF8.GetByteCount(entry.Key) is < 1 or > 255 ||
                entry.Value == null || Encoding.UTF8.GetByteCount(entry.Value) > ushort.MaxValue))
            throw new InvalidDataException("Invalid localization package strings.");
        return updates;
    }

    internal static void ApplyMissingNames(string vanilla, string game, CancellationToken cancellation)
    {
        const string englishDatabase = "data/loc/eng_us.db";
        const string localeArchive = "data/loc/locale.big";
        byte[]? original = ModAssets.Read(vanilla, englishDatabase, localeArchive);
        byte[]? modded = ModAssets.Read(game, englishDatabase, localeArchive);
        if (original == null || modded == null || original.AsSpan().SequenceEqual(modded)) return;

        var baseNames = ReadNames(original);
        var changed = ReadNames(modded)
            .Where(pair => !string.IsNullOrEmpty(pair.Value) && pair.Value != baseNames.GetValueOrDefault(pair.Key))
            .ToDictionary(pair => pair.Key, pair => pair.Value!);
        if (changed.Count == 0) return;

        foreach (string name in Archives)
        {
            cancellation.ThrowIfCancellationRequested();
            var stockFile = new FileInfo(Path.Combine(vanilla, "data", "loc", name));
            var modFile = new FileInfo(Path.Combine(game, "data", "loc", name));
            if (!stockFile.Exists || !modFile.Exists) continue;
            byte[] stock = ReadArchive(stockFile);
            byte[] archive = ReadArchive(modFile);
            var stockEntries = ReadArchiveDirectory(stock, out _).ToDictionary(entry => entry.Name, StringComparer.OrdinalIgnoreCase);
            var entries = ReadArchiveDirectory(archive, out int firstEntry);
            var replacements = new Dictionary<ArchiveEntry, byte[]>();
            foreach (var entry in entries.Where(entry => entry.IsDatabase && GameLocaleStrings.LanguageOf(name, entry.Name) is not (null or "en")))
            {
                cancellation.ThrowIfCancellationRequested();
                if (!stockEntries.TryGetValue(entry.Name, out var stockEntry)) continue;
                var originalNames = ReadNames(stock.AsSpan(stockEntry.Offset, stockEntry.Length));
                var database = archive.AsSpan(entry.Offset, entry.Length);
                var currentNames = ReadNames(database);
                var missing = changed.Where(pair =>
                    currentNames.GetValueOrDefault(pair.Key) == originalNames.GetValueOrDefault(pair.Key) &&
                    currentNames.GetValueOrDefault(pair.Key) != pair.Value)
                    .ToDictionary(pair => pair.Key, pair => pair.Value);
                if (missing.Count > 0) replacements.Add(entry, UpdateDatabase(database, missing));
            }
            if (replacements.Count > 0)
                File.WriteAllBytes(modFile.FullName, UpdateArchive(archive, entries, firstEntry, replacements, cancellation));
        }
    }

    private static Dictionary<string, string?> ReadNames(ReadOnlySpan<byte> database)
    {
        var entries = ReadDatabase(database).Entries;
        var names = new Dictionary<string, string?>();
        foreach (var entry in entries)
            if (entry.Key.StartsWith("TeamName_", StringComparison.Ordinal) ||
                entry.Key.StartsWith("CT_TeamName_", StringComparison.Ordinal) ||
                entry.Key.StartsWith("LeagueName_", StringComparison.Ordinal) ||
                entry.Key.StartsWith("TrophyName_", StringComparison.Ordinal) ||
                entry.Key.StartsWith("BallName_", StringComparison.Ordinal))
                names.TryAdd(entry.Key, entry.Text);
        return names;
    }

    private static byte[] ReadArchive(FileInfo file)
    {
        if (file.Length > MaximumArchiveSize) throw new InvalidDataException("Invalid locale archive size.");
        return File.ReadAllBytes(file.FullName);
    }

    private static List<ArchiveEntry> ReadArchiveDirectory(byte[] original, out int firstEntry)
    {
        if (original.Length < 16 || !(original.AsSpan(0, 4).SequenceEqual("BIG4"u8) ||
            original.AsSpan(0, 4).SequenceEqual("BIGF"u8)))
            throw new InvalidDataException("Invalid locale archive.");

        int count = ReadInt(original, 8);
        int headerEnd = ReadInt(original, 12);
        if (count is < 1 or > 512 || headerEnd < 16 || headerEnd > original.Length)
            throw new InvalidDataException("Invalid locale archive directory.");
        var entries = new List<ArchiveEntry>();
        int position = 16;
        firstEntry = original.Length;
        for (int i = 0; i < count; i++)
        {
            if (position > headerEnd - 9) throw new InvalidDataException("Truncated locale archive directory.");
            int offset = ReadInt(original, position);
            int length = ReadInt(original, position + 4);
            int nameEnd = Array.IndexOf(original, (byte)0, position + 8, headerEnd - position - 8);
            if (nameEnd < 0 || offset < headerEnd || length < 0 || offset > original.Length - length)
                throw new InvalidDataException("Invalid locale archive entry.");
            string name = Encoding.Latin1.GetString(original, position + 8, nameEnd - position - 8).Replace('\\', '/');
            entries.Add(new ArchiveEntry(position, offset, length, name));
            firstEntry = Math.Min(firstEntry, offset);
            position = nameEnd + 1;
        }
        if (!entries.Any(entry => entry.IsDatabase)) throw new InvalidDataException("The locale archive has no text database.");
        return entries;
    }

    private static byte[] UpdateArchive(byte[] original, List<ArchiveEntry> entries, int firstEntry,
        Dictionary<ArchiveEntry, byte[]> replacements, CancellationToken cancellation)
    {
        using var output = new MemoryStream();
        output.Write(original.AsSpan(0, firstEntry));
        foreach (var entry in entries)
        {
            cancellation.ThrowIfCancellationRequested();
            while (output.Position % 64 != 0) output.WriteByte(0);
            Span<byte> data = original.AsSpan(entry.Offset, entry.Length);
            byte[]? encoded = replacements.GetValueOrDefault(entry);
            int newOffset = checked((int)output.Position);
            WriteInt(original, entry.DirectoryOffset, newOffset);
            WriteInt(original, entry.DirectoryOffset + 4, encoded?.Length ?? data.Length);
            output.Write(encoded != null ? encoded.AsSpan() : data);
        }
        byte[] archive = output.ToArray();
        original.AsSpan(0, firstEntry).CopyTo(archive);
        BinaryPrimitives.WriteInt32LittleEndian(archive.AsSpan(4), archive.Length);
        return archive;
    }

    private static TextDatabase ReadDatabase(ReadOnlySpan<byte> data)
    {
        if (data.Length < 36 || !data[..2].SequenceEqual("DB"u8) || ReadInt(data, 16) != 1)
            throw new InvalidDataException("Invalid locale database.");
        long tableOffset = 36L + ReadInt(data, 28);
        if (tableOffset < 36 || tableOffset > data.Length - 36) throw new InvalidDataException("Missing locale table.");
        int table = (int)tableOffset;
        int totalRows = BinaryPrimitives.ReadUInt16BigEndian(data[(table + 16)..]);
        int rows = BinaryPrimitives.ReadUInt16BigEndian(data[(table + 18)..]);
        int poolLength = ReadInt(data, table + 12);
        int records = table + 36 + 16 * data[table + 24];
        int poolStart = records + totalRows * 16;
        if (ReadInt(data, table + 4) != 16 || data[table + 24] != 3 || rows > totalRows ||
            poolStart > data.Length || poolLength <= 0 || poolLength > data.Length - poolStart)
            throw new InvalidDataException("Invalid locale database records.");

        var pool = data.Slice(poolStart, poolLength);
        int treeSize = poolLength;
        for (int i = 0; i < rows; i++)
        {
            int row = records + i * 16;
            int key = ReadInt(data, row);
            int text = ReadInt(data, row + 4);
            if (key >= 0) treeSize = Math.Min(treeSize, key);
            if (text >= 0) treeSize = Math.Min(treeSize, text);
        }
        if (treeSize is < 4 or > 1020 || treeSize % 4 != 0)
            throw new InvalidDataException("Invalid locale string tree.");

        var entries = new List<TextEntry>(rows);
        for (int i = 0; i < rows; i++)
        {
            int row = records + i * 16;
            string key = GameLocaleStrings.Read(pool, treeSize, ReadInt(data, row), 1, byte.MaxValue)
                ?? throw new InvalidDataException("Invalid locale key.");
            string? text = GameLocaleStrings.Read(pool, treeSize, ReadInt(data, row + 4), 2, ushort.MaxValue);
            entries.Add(new TextEntry(ReadInt(data, row + 8) ^ int.MinValue, key, text));
        }
        return new(table, records, entries);
    }

    private static byte[] UpdateDatabase(ReadOnlySpan<byte> data, Dictionary<string, string> updates)
    {
        var (table, records, entries) = ReadDatabase(data);
        var existing = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < entries.Count; i++)
        {
            var entry = entries[i];
            if (updates.TryGetValue(entry.Key, out string? replacement))
            {
                entries[i] = entry with { Text = replacement };
                existing.Add(entry.Key);
            }
        }
        foreach (var update in updates)
            if (!existing.Contains(update.Key)) entries.Add(new TextEntry(TextHash(update.Key), update.Key, update.Value));
        if (entries.Count > ushort.MaxValue) throw new InvalidDataException("Too many locale strings.");

        using var strings = new MemoryStream();
        WriteIdentityTree(strings);
        byte[] newRows = new byte[entries.Count * 16];
        var offsets = new Dictionary<(string Text, int Prefix), int>();
        int index = 0;
        foreach (var entry in entries.OrderBy(entry => entry.Hash))
        {
            WriteInt(newRows, index, StoreText(entry.Key, 1));
            WriteInt(newRows, index + 4, entry.Text == null ? -1 : StoreText(entry.Text, 2));
            WriteInt(newRows, index + 8, entry.Hash ^ int.MinValue);
            index += 16;
        }

        int stringsLength = checked((int)strings.Length);
        int padding = (8 - stringsLength % 8) % 8;
        byte[] result = new byte[records + newRows.Length + stringsLength + padding + 4];
        data[..records].CopyTo(result);
        newRows.CopyTo(result, records);
        strings.GetBuffer().AsSpan(0, stringsLength).CopyTo(result.AsSpan(records + newRows.Length));
        WriteInt(result, 8, result.Length);
        WriteInt(result, 20, unchecked((int)DatabaseChecksum(result.AsSpan(0, 20))));
        WriteInt(result, table + 12, stringsLength);
        BinaryPrimitives.WriteUInt16BigEndian(result.AsSpan(table + 16), (ushort)entries.Count);
        BinaryPrimitives.WriteUInt16BigEndian(result.AsSpan(table + 18), (ushort)entries.Count);
        WriteInt(result, table + 32, unchecked((int)DatabaseChecksum(result.AsSpan(table, 32))));
        WriteInt(result, result.Length - 4, unchecked((int)DatabaseChecksum(result.AsSpan(table + 36, result.Length - table - 40))));
        return result;

        int StoreText(string text, int lengthBytes)
        {
            if (offsets.TryGetValue((text, lengthBytes), out int offset)) return offset;
            byte[] bytes = Encoding.UTF8.GetBytes(text);
            offset = checked((int)strings.Position);
            if (lengthBytes == 2) strings.WriteByte((byte)(bytes.Length >> 8));
            strings.WriteByte((byte)bytes.Length);
            strings.Write(bytes);
            offsets.Add((text, lengthBytes), offset);
            return offset;
        }
    }

    // An eight-level tree assigns each byte its own eight-bit code, so existing and new
    // UTF-8 strings can share one tree even when a mod introduces new characters.
    private static void WriteIdentityTree(Stream output)
    {
        for (int node = 0; node < 255; node++)
        {
            for (int branch = 1; branch <= 2; branch++)
            {
                int child = node * 2 + branch;
                output.WriteByte(child < 255 ? (byte)child : (byte)0);
                output.WriteByte(child < 255 ? (byte)0 : (byte)(child - 255));
            }
        }
    }

    private static int TextHash(string key)
    {
        uint hash = 0;
        foreach (byte value in Encoding.UTF8.GetBytes(key))
        {
            hash ^= (uint)(value & 0xDF);
            for (int bit = 0; bit < 8; bit++)
                hash = (hash & 1) == 0 ? hash >> 1 : (hash >> 1) ^ 0xEDB88320;
        }
        return unchecked((int)hash) ^ int.MinValue;
    }

    private static uint DatabaseChecksum(ReadOnlySpan<byte> bytes)
    {
        uint checksum = uint.MaxValue;
        foreach (byte value in bytes)
        {
            checksum ^= (uint)value << 24;
            for (int bit = 0; bit < 8; bit++)
                checksum = (checksum & 0x80000000) == 0 ? checksum << 1 : (checksum << 1) ^ 0x04C11DB7;
        }
        return checksum;
    }

    private static int ReadInt(ReadOnlySpan<byte> data, int offset) => BinaryPrimitives.ReadInt32BigEndian(data[offset..]);
    private static void WriteInt(Span<byte> data, int offset, int value) => BinaryPrimitives.WriteInt32BigEndian(data[offset..], value);
}
