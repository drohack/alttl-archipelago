namespace ALTTLArchipelago.Core;

/// <summary>
/// What a list of received item names adds up to.
///
/// Items are applied by COUNTING, not by reacting. Archipelago replays the
/// whole item list on every connect, so "a pack arrived, open four more
/// puzzles" would double the track the second time you log in. Counting from
/// scratch makes a replay a no-op instead of a corruption.
///
/// The counting is here rather than in the plugin because it is pure: a list of
/// strings and an ability catalogue in, counts out, so a test can state it.
/// </summary>
public sealed class InventoryCounts
{
    public int Packs { get; }
    public int Skips { get; }
    public int Traps { get; }

    /// <summary>
    /// Hint Pages received. One opens one page of one puzzle's notepad, and a
    /// level can hold up to five pages, so this is a running total the gate
    /// spends against - not a per-level flag.
    /// </summary>
    public int HintPages { get; }

    /// <summary>
    /// Background Change Traps received, counted rather than reacted to.
    ///
    /// The count IS the state: the colour shown is a function of how many
    /// have arrived since the last Background Reset Token was spent
    /// (Backgrounds.ColourFor over BackgroundResets.EffectiveTraps). That is
    /// what makes a reconnect harmless - the server
    /// replays the whole list, and a handler that stepped the palette forward
    /// on each arrival would walk it forward again on every login, landing the
    /// player on a different colour every time they started the game.
    /// </summary>
    public int BackgroundTraps { get; }

    /// <summary>Background Reset Tokens received. What is spent lives in the run file.</summary>
    public int BackgroundResets { get; }

    public bool HasCredits { get; }

    /// <summary>
    /// Ability items received, in arrival order. NOT the seed's starting
    /// abilities - those are held separately, because the server never resends
    /// them and folding them in here would lose them on the next recount.
    /// </summary>
    public IReadOnlyList<string> Abilities { get; }

    private InventoryCounts(
        int packs, int skips, int traps, int hintPages,
        int backgrounds, int resets,
        bool credits, IReadOnlyList<string> abilities)
    {
        BackgroundTraps = backgrounds;
        BackgroundResets = resets;
        Packs = packs;
        Skips = skips;
        Traps = traps;
        HintPages = hintPages;
        HasCredits = credits;
        Abilities = abilities;
    }

    /// <summary>
    /// Count a received-item list.
    ///
    /// <paramref name="isAbility"/> is asked rather than a second name table
    /// being kept here, so there is nothing to fall out of step with the
    /// generator. Anything matching neither a known item nor an ability is
    /// unrecognised and changes nothing.
    /// </summary>
    public static InventoryCounts From(
        IEnumerable<string> received, Func<string, bool>? isAbility = null)
    {
        int packs = 0, skips = 0, traps = 0, hintPages = 0;
        int backgrounds = 0, resets = 0;
        var credits = false;
        var abilities = new List<string>();

        foreach (var name in received)
        {
            if (string.IsNullOrEmpty(name)) continue;

            // Exact matches against ItemNames, which is pinned against the
            // generator's own table. Not prefix matching, under which a wrong
            // name like "Puzzle Pack" can look plausible and never match.
            if (name == ItemNames.Pack) packs++;
            else if (name == ItemNames.Credits) credits = true;
            else if (name == ItemNames.Skip) skips++;
            else if (name == ItemNames.CatTrap) traps++;
            // Recognised so it never reaches the ability check. Nothing
            // counts it: the credits gate counts the collected Beaten events
            // (CheckRouter.BeatenCount).
            else if (name == ItemNames.BeatenToken) continue;
            else if (name == ItemNames.HintPage) hintPages++;
            else if (name == ItemNames.BackgroundTrap) backgrounds++;
            else if (name == ItemNames.BackgroundReset) resets++;
            else if (isAbility != null && isAbility(name)) abilities.Add(name);
        }

        return new InventoryCounts(
            packs, skips, traps, hintPages,
            backgrounds, resets, credits, abilities);
    }
}
