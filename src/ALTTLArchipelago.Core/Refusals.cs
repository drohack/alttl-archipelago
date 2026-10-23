using Archipelago.MultiClient.Net.Enums;

namespace ALTTLArchipelago.Core;

/// <summary>
/// Which login refusals are worth retrying.
///
/// The server distinguishes these, and the client must not throw the
/// distinction away: put into the same backoff as everything else (RetryPolicy
/// retries without limit), a typo in the slot name would be retried while the
/// player was told nothing - and it could never succeed.
///
/// Here rather than beside the socket because it is a pure decision over an
/// enum the protocol defines, and it is the kind of list that gets a new member
/// added carelessly.
/// </summary>
public static class Refusals
{
    /// <summary>
    /// True when retrying cannot help and the player has to change something.
    ///
    /// SlotAlreadyTaken is deliberately absent. The usual cause is an earlier
    /// socket of ours that has not timed out yet, and waiting is exactly what
    /// helps - so it is treated as transient.
    ///
    /// UnknownError is absent too, and for the opposite reason: the library
    /// returns it for a code it does not recognise, which is a reason to be
    /// cautious rather than a reason to conclude anything. Retrying an unknown
    /// refusal costs only the normal backoff (one try a minute once it
    /// settles); refusing to retry a transient one strands the player offline.
    /// </summary>
    public static bool IsTerminal(IEnumerable<ConnectionRefusedError>? codes)
    {
        if (codes == null) return false;

        foreach (var code in codes)
        {
            switch (code)
            {
                case ConnectionRefusedError.InvalidSlot:
                case ConnectionRefusedError.InvalidGame:
                case ConnectionRefusedError.InvalidPassword:
                case ConnectionRefusedError.IncompatibleVersion:
                case ConnectionRefusedError.InvalidItemsHandling:
                    return true;
            }
        }
        return false;
    }
}
