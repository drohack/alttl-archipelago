using System;
using System.Collections.Generic;
using Archipelago.MultiClient.Net;
using Archipelago.MultiClient.Net.Enums;
using Archipelago.MultiClient.Net.Helpers;
using Archipelago.MultiClient.Net.MessageLog.Messages;
using Archipelago.MultiClient.Net.Packets;
using ALTTLArchipelago.Core;

namespace ALTTLArchipelago;

/// <summary>
/// Talks to the Archipelago server. Knows nothing about Unity.
///
/// Everything it wants the game to do goes through a dispatch delegate, which
/// the plugin points at Hub.OnMainThread. That keeps Unity calls off the
/// socket thread; the decisions it makes live in Core (SessionGate,
/// ConnectGuard, Refusals), where they are tested.
/// </summary>
internal sealed class Connection
{
    internal const string Game = "A Little to the Left";

    private readonly Action<Action> _dispatch;
    private ArchipelagoSession? _session;

    internal Connection(Action<Action> dispatch)
    {
        _dispatch = dispatch;
        _gate = new SessionGate<ReceivedItem>(dispatch);
    }

    /// <summary>
    /// Holds what the server sends until this login is accepted, then lets it
    /// through items-then-Ready (Core SessionGate), so a refused seed's items
    /// never reach the game and a replay is not handled before the run state.
    /// </summary>
    private readonly SessionGate<ReceivedItem> _gate;

    internal bool Connected { get; private set; }

    /// <summary>
    /// The last failure was one retrying cannot fix - a bad slot name, wrong
    /// password, wrong game, incompatible version. The caller should stop and
    /// say so rather than back off and try again.
    /// </summary>
    internal bool Terminal { get; private set; }

    /// <summary>
    /// The room's seed string, read LIVE rather than cached at login.
    ///
    /// RoomState is filled from the RoomInfo packet, which can still be empty
    /// the instant TryConnectAndLogin returns. The save would then be named
    /// save_ap_&lt;slot&gt;_seed, and EVERY multiworld played under that slot
    /// name would share one save file. Reading it when it is needed gives the
    /// packet time to land.
    /// </summary>
    internal string Seed
    {
        get
        {
            try { return _session?.RoomState?.Seed ?? ""; }
            catch { return ""; }
        }
    }

    /// <summary>Raised on the MAIN thread when the socket drops unexpectedly.</summary>
    internal event Action<string>? Dropped;

    /// <summary>Raised on the MAIN thread once slot_data has been parsed.</summary>
    internal event Action<SlotData>? Ready;

    /// <summary>One item received. The toast naming it comes from ItemMessage.</summary>
    internal readonly struct ReceivedItem
    {
        internal ReceivedItem(string name) => Name = name;

        internal string Name { get; }
    }

    /// <summary>Raised on the MAIN thread for each item, oldest first.</summary>
    internal event Action<ReceivedItem>? ItemReceived;

    /// <summary>
    /// Raised on the MAIN thread with the server's own line for an item send
    /// that involves this slot, painted the way the text client paints it.
    /// </summary>
    internal event Action<string>? ItemMessage;

    /// <summary>
    /// Raised on the MAIN thread with locations the server has marked checked
    /// for this slot since login: an admin's /send_location, a collect, or our
    /// own sends coming back.
    /// </summary>
    internal event Action<IReadOnlyList<string>>? LocationsChecked;

    /// <summary>
    /// Connect on a BACKGROUND thread, reporting the outcome on the main one.
    ///
    /// TryConnectAndLogin blocks until the server answers or the attempt times
    /// out. On the main thread that freezes the game - no rendering, no
    /// "Connecting..." - until the last retry's timeout expires against a dead
    /// server. So this method returns nothing: there is no answer yet when it
    /// returns.
    ///
    /// `onResult` is raised through the dispatcher, so callers stay on the main
    /// thread and never touch Unity from here.
    /// </summary>
    internal void ConnectAsync(string host, int port, string slotName,
                               string? password, Action<string> onResult)
    {
        System.Threading.Tasks.Task.Run(() =>
        {
            var error = Connect(host, port, slotName, password);
            _dispatch(() => onResult(error));
        });
    }

    /// <summary>
    /// Is anything listening at all? Returns null when it is, or a plain
    /// reason when it is not.
    ///
    /// Worth doing before the client's own connect because the OS already
    /// knows the answer immediately: a port with nothing behind it fails with
    /// "connection refused" in milliseconds, and an unknown host fails almost
    /// as fast. Left to the Archipelago client, both of those instead sit
    /// through its login timeout and then report "Connection timed out",
    /// which is both slow and the wrong reason.
    /// </summary>
    private static string? Unreachable(string host, int port)
    {
        try
        {
            using var probe = new System.Net.Sockets.TcpClient();
            var connecting = probe.ConnectAsync(host, port);

            // Short: this only has to catch "nothing there", not measure a
            // slow server. A real one answers a TCP handshake promptly even
            // when it is busy.
            if (!connecting.Wait(TimeSpan.FromSeconds(4)))
            {
                return $"No response from {host}:{port}";
            }
            if (connecting.IsFaulted) throw connecting.Exception!.GetBaseException();
            return null;
        }
        catch (System.Net.Sockets.SocketException e)
        {
            return e.SocketErrorCode switch
            {
                System.Net.Sockets.SocketError.ConnectionRefused
                    => $"Nothing is listening on {host}:{port}",
                System.Net.Sockets.SocketError.HostNotFound
                    => $"Cannot find host {host}",
                System.Net.Sockets.SocketError.TimedOut
                    => $"No response from {host}:{port}",
                _ => $"{host}:{port} unreachable ({e.SocketErrorCode})",
            };
        }
        catch (Exception e)
        {
            return $"{host}:{port} unreachable ({e.GetType().Name})";
        }
    }

    private string Connect(string host, int port, string slotName, string? password)
    {
        var unreachable = Unreachable(host, port);
        if (unreachable != null)
        {
            return unreachable;
        }

        try
        {
            _session = ArchipelagoSessionFactory.CreateSession(host, port);
            WireEvents(_session);

            var result = _session.TryConnectAndLogin(
                Game, slotName, ItemsHandlingFlags.AllItems,
                password: string.IsNullOrEmpty(password) ? null : password);

            if (result is LoginFailure failure)
            {
                var why = string.Join("; ", failure.Errors);
                if (why.Length == 0) why = "login refused";

                // A wrong slot name is not a flaky network: a refusal that
                // retrying can never fix is told to the player at once instead
                // of going through the reconnect backoff.
                Terminal = Refusals.IsTerminal(failure.ErrorCodes);

                Plugin.Logger.LogWarning(
                    $"login refused{(Terminal ? " (will not retry)" : "")}: {why}");

                // The server keeps the socket open after a refusal, expecting
                // another Connect on it. We dial a fresh one per attempt
                // instead, so this one has to be closed or it lingers with its
                // handlers still wired to the live Inventory.
                Abandon();
                return why;
            }

            var success = (LoginSuccessful)result;

            // Parse on this thread, hand the RESULT to the main thread. Doing
            // the work here keeps a parse failure out of the frame loop.
            var slot = ParseSlotData(success.SlotData);

            // THE CHECKS A LOGIN STILL HAS TO PASS, all of them in Core
            // (ConnectGuard), where they are tested without a live session.
            var verdict = ConnectGuard.Evaluate(slot, ModVersionOrEmpty(),
                                                InstalledDlcOrNull());
            if (!verdict.Accepted)
            {
                Plugin.Logger.LogError($"refusing the seed: {verdict.Refusal}");
                Abandon();
                return verdict.Refusal!;
            }
            if (verdict.Warning != null)
            {
                Plugin.Logger.LogWarning(verdict.Warning);
            }

            _goalKey = GoalReport.Key(success.Team, success.Slot);
            Connected = true;

            _gate.Open(item => ItemReceived?.Invoke(item),
                       () => Ready?.Invoke(slot),
                       line => ItemMessage?.Invoke(line));

            return "";
        }
        catch (Exception e)
        {
            Plugin.Logger.LogError($"connect failed: {e}");
            Abandon();
            return e.Message;
        }
    }

    /// <summary>
    /// The mod's version, or "" if it cannot be read.
    ///
    /// Empty disables the check rather than failing the connection: an
    /// unreadable assembly version is a packaging oddity, and refusing every
    /// seed over it would be a far worse failure than the one being guarded.
    /// </summary>
    private static string ModVersionOrEmpty()
    {
        try { return Plugin.ModVersion; }
        catch { return ""; }
    }

    /// <summary>
    /// The DLC keys the player owns, or null when the game never said.
    ///
    /// Read from DlcState, not from the game, and waited for: see DlcState
    /// for why the game cannot be read from this thread and why the answer
    /// can arrive after the connect starts.
    ///
    /// Waiting is safe here precisely BECAUSE this is not the main thread:
    /// the game keeps rendering and DlcState keeps polling while this blocks.
    ///
    /// NULL, NOT EMPTY, when it never answers. Empty means "the player owns
    /// none", which would refuse every DLC seed; null tells the guard to skip
    /// the check.
    /// </summary>
    private static IReadOnlyCollection<string>? InstalledDlcOrNull()
    {
        // Generous, because the cost of waiting is a slower connect and the
        // cost of not waiting is an unchecked seed. DlcState polls once a
        // second, so this is twenty attempts.
        const int WaitMs = 20_000;
        const int StepMs = 100;

        for (var waited = 0; waited < WaitMs; waited += StepMs)
        {
            var ready = DlcState.Installed;
            if (ready != null) return ready;
            System.Threading.Thread.Sleep(StepMs);
        }

        Plugin.Logger.LogWarning(
            "the game never reported which DLC is installed, so this seed's "
            + "DLC requirement is not being checked");
        return null;
    }

    /// <summary>
    /// Close a session we are giving up on, and stop listening to it.
    ///
    /// Every attempt builds a new Connection, and a refused login does not
    /// close the socket server-side, so without this each failure would leave
    /// a live socket behind with ItemReceived still pointed at the live
    /// Inventory.
    /// </summary>
    private void Abandon()
    {
        var session = _session;
        _session = null;
        if (session == null) return;

        try
        {
            _closingDeliberately = true;
            session.Items.ItemReceived -= OnItemReceived;
            session.MessageLog.OnMessageReceived -= OnMessageReceived;
            session.Locations.CheckedLocationsUpdated -= OnCheckedLocationsUpdated;
            session.Socket.DisconnectAsync();
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not close the refused session: {e.Message}");
        }
        finally
        {
            _closingDeliberately = false;
        }
    }

    /// <summary>
    /// slot_data arrives as a loosely typed dictionary, and it is re-serialized
    /// here so Core's DTO - the one the tests pin against a real generated
    /// payload - can parse it, rather than hand-walking the tree twice.
    ///
    /// SERIALIZED WITH NEWTONSOFT, ON PURPOSE. The Archipelago client is built
    /// on Newtonsoft, so the values in this dictionary are JObject and JArray,
    /// not plain CLR objects. Handing those to System.Text.Json writes out
    /// JToken's own internals instead of the values, and the DTO then fails
    /// with "could not be converted to SlotEntry" on a payload that is
    /// perfectly good.
    ///
    /// Core stays free of Newtonsoft: it only ever sees the resulting string.
    /// </summary>
    private static SlotData ParseSlotData(Dictionary<string, object> raw)
    {
        try
        {
            return SlotData.FromJson(Newtonsoft.Json.JsonConvert.SerializeObject(raw));
        }
        catch (Exception e)
        {
            Plugin.Logger.LogError($"could not parse slot_data: {e}");
            return new SlotData();
        }
    }

    private void WireEvents(ArchipelagoSession session)
    {
        session.Items.ItemReceived += OnItemReceived;
        session.MessageLog.OnMessageReceived += OnMessageReceived;
        session.Locations.CheckedLocationsUpdated += OnCheckedLocationsUpdated;
        session.Socket.ErrorReceived += (e, message) =>
        {
            // The message and the exception TYPE, not the exception. The full
            // trace for an unreachable server runs to several screens of
            // WebSocket and HttpConnectionPool frames and adds nothing.
            var reason = e?.GetBaseException().Message ?? "";
            Plugin.Logger.LogWarning(
                $"socket error: {message}{(reason.Length > 0 ? " - " + reason : "")}");

            // A closed socket reported HERE is still a drop: when the server
            // dies mid-session this fires and SocketClosed does not. Without it
            // the client would go on believing it was connected, with no
            // retry, and every check earned after that would stay queued.
            //
            // Not every error is a drop, so this only reacts to the socket
            // actually being closed; Drop() is idempotent, so if SocketClosed
            // does also fire the second one is ignored.
            if (IsSocketClosed(e)) Drop(reason.Length > 0 ? reason : message);
        };
        session.Socket.SocketClosed += reason => Drop(reason?.ToString());
    }

    /// <summary>
    /// The socket is gone. Say so once, and ask for a reconnect.
    ///
    /// Idempotent through the Connected flag, because the library reports a
    /// drop through either SocketClosed or ErrorReceived depending on how the
    /// connection died, and both are wired.
    /// </summary>
    private void Drop(string? reason)
    {
        if (!Connected) return;                  // already handled, or never up

        Connected = false;
        var why = string.IsNullOrEmpty(reason) ? "connection closed" : reason!;
        Plugin.Logger.LogWarning($"disconnected: {why}");

        // Only an UNEXPECTED drop should trigger a reconnect. A deliberate
        // Disconnect() clears Connected first, so this stays quiet for it.
        if (_closingDeliberately) return;

        _dispatch(() => Dropped?.Invoke(why));
    }

    /// <summary>Is this error the socket having closed, rather than a hiccup?</summary>
    private static bool IsSocketClosed(Exception? e)
    {
        for (var cur = e; cur != null; cur = cur.InnerException)
        {
            if (cur is Archipelago.MultiClient.Net.Exceptions.ArchipelagoSocketClosedException)
            {
                return true;
            }

            // The library does not always wrap it. The websocket layer's own
            // "closed without completing the close handshake" arrives as a
            // plain WebSocketException.
            if (cur is System.Net.WebSockets.WebSocketException) return true;
        }
        return false;
    }

    /// <summary>
    /// Drain the helper synchronously HERE, on the socket thread, into plain
    /// strings - then hand those to the main thread.
    ///
    /// Deferring the drain instead would let the helper's queue advance before
    /// the main thread reads it, and items would be silently skipped.
    /// </summary>
    private void OnItemReceived(ReceivedItemsHelper helper)
    {
        var items = new List<ReceivedItem>();
        while (helper.Any())
        {
            var item = helper.DequeueItem();
            items.Add(new ReceivedItem(item.ItemName ?? item.ItemId.ToString()));
        }

        _gate.Items(items, item => ItemReceived?.Invoke(item));
    }

    /// <summary>
    /// The server's own line for an item send that involves this slot - what
    /// the text client prints, "PlayerA sent Progressive Puzzle Pack to PlayerB
    /// (Fridge Inside - Draggables)" - painted part by part in the text client's
    /// colours, so a toast says who got the item.
    ///
    /// Built into a string here, on the socket thread, like the items. Hints
    /// are left out: they are not something that happened to the run.
    /// </summary>
    private void OnMessageReceived(LogMessage message)
    {
        try
        {
            if (message is not ItemSendLogMessage send || message is HintItemSendLogMessage) return;
            if (!send.IsRelatedToActivePlayer) return;

            var line = new System.Text.StringBuilder();
            foreach (var part in message.Parts)
            {
                var text = part.Text ?? "";
                if (part.PaletteColor == null)
                {
                    line.Append(ApPalette.Escape(text));
                    continue;
                }
                var c = part.Color;
                line.Append(ApPalette.Paint(text, $"{c.R:X2}{c.G:X2}{c.B:X2}"));
            }
            if (line.Length == 0) return;

            _gate.Line(line.ToString(), painted => ItemMessage?.Invoke(painted));
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"message: could not read an item send: {e.Message}");
        }
    }

    /// <summary>
    /// Locations the server marks checked while we are connected, so a check
    /// made for this slot by anyone else mid-session (an admin's
    /// /send_location, a collect) reaches the cards; the login's own list is
    /// read by Plugin.OnReady. The client library raises this for a room
    /// update, for the login's own list and for our own sends, so it may
    /// repeat names the ledger already holds; adopting them again changes
    /// nothing.
    /// </summary>
    private void OnCheckedLocationsUpdated(System.Collections.ObjectModel.ReadOnlyCollection<long> ids)
    {
        try
        {
            var session = _session;
            if (session == null || ids == null || ids.Count == 0) return;

            var names = new List<string>();
            foreach (var id in ids)
            {
                var name = session.Locations.GetLocationNameFromId(id, Game);
                if (!string.IsNullOrEmpty(name)) names.Add(name);
            }
            // Before the login is accepted this is the login's own list,
            // which OnReady reads in full; the gate drops it.
            _gate.Locations(names, list => LocationsChecked?.Invoke(list));
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"checks: could not read a room update: {e.Message}");
        }
    }

    /// <summary>
    /// Send what is owed, and report back only what the server accepted.
    ///
    /// Asynchronous on purpose, twice over. The blocking overload runs on the
    /// Unity main thread, so a slow send stalls a frame. Worse, it tells the
    /// caller nothing: if the socket dies after the Connected check but before
    /// the frame goes out, the send moves nothing and throws nothing, and a
    /// ledger clearing the names on that basis loses the check for good.
    ///
    /// Re-sending on doubt is safe: the protocol says duplicate location checks
    /// do not cause issues, so the only wrong answer here is dropping one.
    ///
    /// The callback arrives on a socket thread and is marshalled before it
    /// reaches the ledger.
    /// </summary>
    internal void SendChecksAsync(
        IReadOnlyList<string> names, Action<IReadOnlyList<string>> accepted)
    {
        if (!Connected || _session == null || names.Count == 0) return;

        try
        {
            var ids = new List<long>();
            var sending = new List<string>();
            var giveUp = new List<string>();

            foreach (var name in names)
            {
                var id = _session.Locations.GetLocationIdFromName(Game, name);
                if (id <= 0)
                {
                    // A location the datapackage does not know. Reporting it
                    // loudly beats retrying it forever on every flush.
                    Plugin.Logger.LogError($"checks: server has no location named '{name}'");
                    giveUp.Add(name);
                    continue;
                }
                ids.Add(id);
                sending.Add(name);
            }

            // Dropped rather than sent, but they must leave the queue or every
            // flush retries a send that can only ever be rejected.
            if (giveUp.Count > 0) _dispatch(() => accepted(giveUp));

            if (ids.Count == 0) return;

            // CompleteLocationChecksAsync(long[]) returns a Task and there is
            // no acknowledgement callback in the library - the task completing
            // means the send left, not that the server recorded it. A dead
            // socket still faults the task, and the names stay owed.
            //
            // The remaining gap is closed by the server's own list at the next
            // login, and by duplicates being explicitly harmless: anything it
            // did not record is simply sent again.
            _session.Locations.CompleteLocationChecksAsync(ids.ToArray())
                .ContinueWith(task =>
                {
                    if (task.IsFaulted)
                    {
                        var why = task.Exception?.GetBaseException().Message ?? "unknown";
                        Plugin.Logger.LogWarning(
                            $"checks: send of {sending.Count} failed, staying owed: {why}");
                        return;
                    }
                    if (task.IsCanceled) return;
                    _dispatch(() => accepted(sending));
                });
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"checks: send failed, staying owed: {e.Message}");
        }
    }

    /// <summary>
    /// Tell the server the run is finished.
    ///
    /// Safe to call more than once - the server takes the first and ignores the
    /// rest - which matters because the condition is evaluated on a poll rather
    /// than at a single moment.
    /// </summary>
    internal bool ReportGoal()
    {
        try
        {
            if (!Connected || _session == null) return false;
            _session.SetGoalAchieved();
            return true;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"goal: could not report it: {e.Message}");
            return false;
        }
    }

    private string _goalKey = "";

    /// <summary>
    /// The last goal count written on this connection. Null until the first,
    /// so every login writes one, even 0: checks earned offline and a write
    /// lost with the previous socket are both covered.
    /// </summary>
    private int? _goalReported;

    /// <summary>
    /// Write the goal count to the server's data storage, for Universal
    /// Tracker (Core GoalReport). Main thread only.
    ///
    /// Assigning to DataStorage only queues a packet, so this never waits.
    /// READING an element there blocks on the server, so nothing here does.
    /// </summary>
    internal void ReportProgress(int done)
    {
        if (!Connected || _session == null || _goalReported == done) return;

        try
        {
            _session.DataStorage[_goalKey] = done;
            // After the write, so one that throws is due again at the next change.
            _goalReported = done;
            Plugin.Logger.LogInfo($"goal count: reported {done} as {_goalKey}");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"goal count: could not report it: {e.Message}");
        }
    }

    /// <summary>Location names the server already has for this slot.</summary>
    internal IReadOnlyList<string> ServerChecks()
    {
        try
        {
            if (_session == null) return Array.Empty<string>();
            var names = new List<string>();
            foreach (var id in _session.Locations.AllLocationsChecked)
            {
                var name = _session.Locations.GetLocationNameFromId(id, Game);
                if (!string.IsNullOrEmpty(name)) names.Add(name);
            }
            return names;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"checks: could not read the server's list: {e.Message}");
            return Array.Empty<string>();
        }
    }

    private bool _closingDeliberately;

    internal void Disconnect()
    {
        _closingDeliberately = true;
        Connected = false;
        try
        {
            _session?.Socket.DisconnectAsync();
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"disconnect: {e.Message}");
        }
        _session = null;
    }
}
