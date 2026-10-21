using ALTTLArchipelago.DataTools;

// Developer build tool: writes the data files generated from the level table.
// Never packaged into a release.
//
//     dotnet run --project src/ALTTLArchipelago.DataTools -- names
//
// names   apworld/alttl/data/names.json from apworld/alttl/data/levels.json

if (args.Length != 1 || args[0] != "names")
{
    Console.Error.WriteLine("usage: dotnet run --project src/ALTTLArchipelago.DataTools -- names");
    return 2;
}

var data = DataDir();
var levels = Path.Combine(data, "levels.json");
var names = Path.Combine(data, "names.json");

var built = NamesExport.Build(File.ReadAllText(levels));
var before = File.Exists(names) ? File.ReadAllText(names) : null;
File.WriteAllText(names, built);

Console.WriteLine(before == built
    ? $"Done: {names} unchanged"
    : $"Done: wrote {names}");
return 0;

// apworld/alttl/data, found by walking up from the working directory.
static string DataDir()
{
    for (var dir = new DirectoryInfo(Directory.GetCurrentDirectory()); dir != null; dir = dir.Parent)
    {
        var candidate = Path.Combine(dir.FullName, "apworld", "alttl", "data");
        if (Directory.Exists(candidate)) return candidate;
    }
    throw new DirectoryNotFoundException(
        "apworld/alttl/data not found above " + Directory.GetCurrentDirectory()
        + "; run this from inside the repository");
}
