using System;
using System.Collections.Concurrent;

namespace ALTTLModKit;

/// <summary>
/// The boundary between a network client's threads and Unity's.
///
/// A client raises its callbacks on a socket thread. Touching a Unity object
/// from there is undefined behaviour that usually looks like a crash somewhere
/// unrelated, so nothing does: callbacks push a plain delegate onto this queue
/// and the main thread drains it. The client never learns what Unity is, which
/// is also what makes the connection logic testable without a game.
///
/// A plain static class rather than state on an IL2CPP-injected type: the
/// queue lives here, and the MonoBehaviour that drains it (the plugin's
/// Ticker) keeps only its once-per-step error set.
/// </summary>
public static class Hub
{
    private static readonly ConcurrentQueue<Action> Pending = new();

    /// <summary>
    /// Where to report an action that threw.
    ///
    /// A delegate, so the kit does not need to know whose logger it is.
    /// </summary>
    public static Action<string>? OnError { get; set; }

    /// <summary>Queue work to run on the next Unity frame.</summary>
    public static void OnMainThread(Action action)
    {
        if (action != null) Pending.Enqueue(action);
    }

    /// <summary>
    /// Drain the queue. Called once per frame.
    ///
    /// Each item is isolated: one throwing action must not eat the rest of the
    /// queue, because the ones behind it may matter more.
    /// The count is snapshotted so an action that queues more work cannot spin
    /// this loop forever within a single frame.
    /// </summary>
    public static void Tick()
    {
        int budget = Pending.Count;
        while (budget-- > 0 && Pending.TryDequeue(out var action))
        {
            try
            {
                action();
            }
            catch (Exception e)
            {
                OnError?.Invoke($"queued action threw: {e}");
            }
        }
    }

}
