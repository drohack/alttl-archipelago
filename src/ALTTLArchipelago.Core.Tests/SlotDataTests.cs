using System.Text.Json;
using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// Parses the REAL payload the generator produces (ExampleSeed), so a field
/// renamed in Python fails here rather than reading as null in a player's
/// game.
/// </summary>
public class SlotDataTests
{
    private static LevelTable Levels() => LevelTable.FromJson(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "levels.json")));

    private static SlotData Example() => ExampleSeed.Load();

    [Fact]
    public void TheGeneratorsPayloadParses()
    {
        var data = Example();

        Assert.NotEmpty(data.Slots);
        Assert.NotEmpty(data.Requirements);
        Assert.NotEmpty(data.Abilities);
        Assert.True(data.PackSize > 0);
        Assert.True(data.PackTotal > 0);
        Assert.True(data.LevelsToBeat > 0);
    }

    [Fact]
    public void NothingSilentlyParsedAsADefault()
    {
        // The failure this guards is a renamed JSON key: System.Text.Json does
        // not complain about an unmatched property, it just leaves the default
        // sitting there. So assert the values are ones no default could give.
        var data = Example();

        Assert.All(data.Slots, slot =>
        {
            Assert.False(string.IsNullOrWhiteSpace(slot.LevelId));
            Assert.True(slot.LevelIndex >= 0, $"{slot.LevelId} kept the -1 default");
            Assert.NotNull(Levels().ById(slot.LevelId));
            Assert.True(slot.Instance >= 1);
        });

        Assert.All(data.Requirements, entry =>
            Assert.True(entry.Value.Packs >= 0, entry.Key));
    }

    /// <summary>
    /// Which levels are generators comes from the level data, not the
    /// payload: slot_data does not say, because the mod never asks.
    /// </summary>
    [Fact]
    public void GeneratorSlotsCarryASeedAndFixedLevelsDoNot()
    {
        var levels = Levels();
        foreach (var slot in Example().Slots)
        {
            if (levels.ById(slot.LevelId)!.Source == "generator")
            {
                Assert.True(slot.Seed > 0, $"{slot.LevelId} is a generator with no seed");
            }
            else
            {
                Assert.Equal(-1, slot.Seed);
            }
        }
    }

    [Fact]
    public void TheRealPayloadHasNoProblems()
    {
        Assert.Empty(Example().Problems());
    }

    [Fact]
    public void ProblemsCatchesAPayloadThatWouldBreakTheMod()
    {
        // Each of these would otherwise fail somewhere far from the cause.
        Assert.Contains("no slots", new SlotData().Problems());

        var badPacks = new SlotData
        {
            Slots = { new SlotEntry { LevelId = "x", LevelIndex = 0 } },
            PackSize = 0,
        };
        Assert.Contains(badPacks.Problems(), p => p.Contains("pack_size"));

        var unreachable = new SlotData
        {
            Slots = { new SlotEntry { LevelId = "x", LevelIndex = 0 } },
            PackTotal = 2,
            Requirements = { ["somewhere"] = new Requirement { Packs = 5 } },
        };
        Assert.Contains(unreachable.Problems(), p => p.Contains("needs 5 packs"));

        var ghostAbility = new SlotData
        {
            Slots = { new SlotEntry { LevelId = "x", LevelIndex = 0 } },
            Requirements = { ["somewhere"] = new Requirement { Abilities = { "Nope" } } },
        };
        Assert.Contains(ghostAbility.Problems(), p => p.Contains("unknown ability"));
    }

    [Fact]
    public void AMissingFieldFallsBackToTheOptionDefault()
    {
        // A payload without a field has it missing, not wrong. The mod must
        // then behave like the yaml default rather than like zero.
        var sparse = SlotData.FromJson("""{"slots": []}""");

        Assert.Equal(5, sparse.PackSize);
        Assert.Equal(50, sparse.LevelsToBeat);
        Assert.Equal(65, sparse.StarsToCollect);
        Assert.True(sparse.AbilityLocks);
        Assert.Empty(sparse.StartingAbilities);
        // No finale named: the mod ends on the base game's.
        Assert.Equal("", sparse.Credits);
    }

    [Fact]
    public void TheFinaleIsRead()
    {
        // The generator's pick (pool.pick_finale); the example is a no-DLC seed.
        Assert.Equal("Credits", Example().Credits);
        Assert.Equal("DLC2 Credits",
            SlotData.FromJson("""{"slots": [], "credits": "DLC2 Credits"}""").Credits);
    }

    [Fact]
    public void UnknownFieldsAreIgnoredRatherThanFatal()
    {
        // A newer generator may add a field this mod predates. Refusing to
        // parse would turn a forward-compatible change into a broken install.
        var data = SlotData.FromJson(
            """{"slots": [], "pack_size": 3, "something_new": {"a": 1}}""");

        Assert.Equal(3, data.PackSize);
    }

    [Fact]
    public void EveryAbilityGatingALocationIsInTheCatalogue()
    {
        var data = Example();
        foreach (var (name, requirement) in data.Requirements)
        {
            foreach (var ability in requirement.Abilities)
            {
                Assert.True(data.Abilities.ContainsKey(ability),
                    $"{name} needs '{ability}', which the catalogue does not list");
            }
        }
    }

    [Fact]
    public void TheFingerprintIsStableForOneSeed()
    {
        // It names the save file, so it must be identical every launch or a
        // run cannot be resumed.
        Assert.Equal(Example().Fingerprint(), Example().Fingerprint());
        Assert.Equal(8, Example().Fingerprint().Length);
    }

    [Fact]
    public void DifferentDrawsGetDifferentFingerprints()
    {
        // Two multiworlds sharing a fingerprint would share a save file and
        // merge their progress.
        var a = Example();
        var b = Example();
        b.Slots[0].Seed += 1;
        Assert.NotEqual(a.Fingerprint(), b.Fingerprint());

        var c = Example();
        c.Slots[0].LevelId += "x";
        Assert.NotEqual(a.Fingerprint(), c.Fingerprint());

        var d = Example();
        d.Slots.RemoveAt(0);
        Assert.NotEqual(a.Fingerprint(), d.Fingerprint());
    }

    [Fact]
    public void AnEmptyPayloadStillFingerprints()
    {
        Assert.False(string.IsNullOrEmpty(new SlotData().Fingerprint()));
    }

    [Fact]
    public void AbilityClassesMatchTheSharedCatalogue()
    {
        // The mod dims objects by controller CLASS, so these strings have to
        // agree with Core's own catalogue or the wrong objects get locked.
        var data = Example();
        foreach (var (ability, classes) in data.Abilities)
        {
            Assert.NotEmpty(classes);
            foreach (var cls in classes)
            {
                Assert.Equal(ability, AbilityClasses.ForClass(cls));
            }
        }
    }

    [Fact]
    public void AMatchingPairIsNotAMismatch()
    {
        var slot = new SlotData { WorldVersion = "0.3.2" };

        Assert.Null(slot.VersionMismatch("0.3.2"));
    }

    [Fact]
    public void ADifferentApworldVersionIsRefused()
    {
        // The player updated one of the two files in the release and not the
        // other (why it matters: SlotData.VersionMismatch).
        var slot = new SlotData { WorldVersion = "0.3.1" };

        var why = slot.VersionMismatch("0.3.2");

        Assert.NotNull(why);
        Assert.Contains("0.3.1", why);
        Assert.Contains("0.3.2", why);
    }

    [Fact]
    public void APatchLevelDifferenceIsStillAMismatch()
    {
        // Deliberately strict (SlotData.VersionMismatch).
        var slot = new SlotData { WorldVersion = "0.3.1" };

        Assert.NotNull(slot.VersionMismatch("0.3.9"));
    }

    [Fact]
    public void ASeedThatPredatesTheCheckIsAllowed()
    {
        // An unknown is not a mismatch (SlotData.WorldVersion).
        var slot = new SlotData { WorldVersion = "" };

        Assert.Null(slot.VersionMismatch("0.3.2"));
    }

    [Fact]
    public void AnUnreadableModVersionDisablesTheCheck()
    {
        // The caller passes "" when the assembly version cannot be read
        // (ConnectGuard.Evaluate's modVersion).
        var slot = new SlotData { WorldVersion = "0.3.1" };

        Assert.Null(slot.VersionMismatch(""));
    }

    [Fact]
    public void TheVersionSurvivesARoundTripThroughJson()
    {
        var json = "{\"world_version\": \"0.3.2\", \"slots\": []}";

        var slot = SlotData.FromJson(json);

        Assert.Equal("0.3.2", slot.WorldVersion);
    }
    [Fact]
    public void NotLocationsParseAndDefaultToNone()
    {
        var data = SlotData.FromJson(
            """{"slots": [], "not_locations": {"DLC1 Kitchen Utensils Drawers": ["Drawers"]}}""");
        Assert.Equal(new[] { "Drawers" }, data.NotLocations["DLC1 Kitchen Utensils Drawers"]);

        Assert.Empty(SlotData.FromJson("""{"slots": []}""").NotLocations);
    }
}
