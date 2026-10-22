namespace ALTTLArchipelago.Core;

/// <summary>
/// The names Archipelago items arrive under.
///
/// These are matched as literal strings against what the server sends, so a
/// typo does not fail - it silently does nothing: packs arrive, the log says
/// so, and not one puzzle unlocks.
///
/// They are exported to names.json and pinned by a test on the Python side, so
/// the two languages cannot drift apart.
/// </summary>
public static class ItemNames
{
    /// <summary>Reveals the next block of puzzles. Progressive: the Nth is the Nth.</summary>
    public const string Pack = "Progressive Puzzle Pack";

    /// <summary>Puts the credits card on the track.</summary>
    public const string Credits = "Credits";

    /// <summary>One use of the game's skip.</summary>
    public const string Skip = "Skip";

    /// <summary>Scatters the puzzle in progress.</summary>
    public const string CatTrap = "Cat Trap";

    /// <summary>Uncovers one page of one puzzle's hint notepad.</summary>
    public const string HintPage = "Hint Page";

    /// <summary>
    /// Recolours every backdrop - puzzle, pause screen and level select. A
    /// trap because the puzzle backdrop can land close to the pieces and
    /// swallow them.
    /// </summary>
    public const string BackgroundTrap = "Background Change Trap";

    /// <summary>
    /// Spent from the pause menu to put every backdrop back to the game's own
    /// colour: the deliberate undo for Background Change Traps, never applied
    /// automatically.
    /// </summary>
    public const string BackgroundReset = "Background Reset Token";

    /// <summary>
    /// Granted by an event location for beating a puzzle, so the server never
    /// delivers it; named here so a stray one is never counted as an ability.
    /// </summary>
    public const string BeatenToken = "Level Beaten";
}
