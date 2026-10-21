namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// apworld/alttl/data/names.json must be what DataTools builds from the
/// committed levels.json (NamesExport). After an intentional change,
/// regenerate it with `dotnet run --project src/ALTTLArchipelago.DataTools --
/// names` - and remember that it breaks seeds already in flight.
/// </summary>
public class NamesExportTests
{
    private static string RepoDataDir()
    {
        // bin/Debug/net10.0 -> up to the repo root.
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null && !Directory.Exists(Path.Combine(dir.FullName, "apworld")))
        {
            dir = dir.Parent;
        }
        Assert.NotNull(dir);
        return Path.Combine(dir!.FullName, "apworld", "alttl", "data");
    }

    [Fact]
    public void TheExportedNamesAreCurrent()
    {
        var path = Path.Combine(RepoDataDir(), "names.json");
        var built = NamesExport.Build(
            File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "levels.json")));

        Assert.True(File.Exists(path),
            "names.json missing. Generate it with: dotnet run --project src/ALTTLArchipelago.DataTools -- names");
        Assert.Equal(built.Replace("\r\n", "\n"), File.ReadAllText(path).Replace("\r\n", "\n"));
    }
}
