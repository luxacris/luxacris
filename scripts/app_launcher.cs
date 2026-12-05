// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// GUI entry point. The console-capable core also serves native messaging pipes.
// Built twice: LuxAcris-Browser.exe (YouTube player) and, with /define:LOCAL_PLAYER,
// LuxAcris.exe, which starts the same core in its local-files mode.
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.ComponentModel;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

internal static class AppLauncher {
#if LOCAL_PLAYER
    private const string Mode = "--local";
    private const string Title = "Lux Acris";
    private const string LogName = "startup-error-local.txt";
#else
    private const string Mode = null;
    private const string Title = "Lux Acris for the browser";
    private const string LogName = "startup-error.txt";
#endif
    // The IDs the bundle shares with luxacris.app_ids (tests/test_launcher_scripts.py holds them equal):
    // the data folder under LOCALAPPDATA, the core's and the two launchers' process names.
    private const string Organization = "LuxAcris";
    private const string Core = "luxacris-core";
    private static readonly string[] Launchers = { "LuxAcris-Browser", "LuxAcris" };
    private delegate bool EnumWindow(IntPtr hwnd, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumWindow callback, IntPtr data);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint process);
    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr hwnd, uint message, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int ChangeDisplaySettingsExW(string device, IntPtr mode, IntPtr hwnd, uint flags, IntPtr param);

    private static List<Process> Owned(string name, string root) {
        var result = new List<Process>();
        foreach (var process in Process.GetProcessesByName(name)) {
            try {
                if (String.Equals(process.MainModule.FileName, Path.Combine(root, name + ".exe"), StringComparison.OrdinalIgnoreCase)) {
                    result.Add(process);
                    continue;
                }
            } catch (Exception) {}
            process.Dispose();
        }
        return result;
    }

    internal static async Task<string> Tail(Stream source, int limit, string marker) {
        // Latin-1 maps each byte to one character. Match the per-launch ASCII delimiter even
        // across reads and keep the original encoding for the final error report.
        var bytes = Encoding.GetEncoding(28591);
        var kept = new StringBuilder();
        var buffer = new byte[8192];
        string pending = "";
        bool hidden = false;
        int count;
        while ((count = await source.ReadAsync(buffer, 0, buffer.Length)) != 0) {
            pending += bytes.GetString(buffer, 0, count);
            int at;
            while (marker != null && (at = pending.IndexOf(marker, StringComparison.Ordinal)) >= 0) {
                if (!hidden) kept.Append(pending, 0, at).Append("Playback details <hidden>\r\n");
                hidden = !hidden;
                pending = pending.Substring(at + marker.Length);
            }
            int ready = marker == null ? pending.Length : Math.Max(0, pending.Length - marker.Length + 1);
            if (!hidden) kept.Append(pending, 0, ready);
            pending = pending.Substring(ready);
            if (kept.Length > 2 * limit) kept.Remove(0, kept.Length - limit);
        }
        if (!hidden) kept.Append(pending);
        int start = Math.Max(0, kept.Length - limit);
        return Encoding.Default.GetString(bytes.GetBytes(kept.ToString(start, kept.Length - start)));
    }

    private static int Shutdown(string root) {
        // Disconnect only this installation's browser hosts. Closing their pipe
        // handles gives the console core EOF, so it shuts down normally.
        foreach (var host in Owned("native-host", root)) {
            // Win32Exception: access denied while the host is already exiting.
            try { host.Kill(); host.WaitForExit(3000); } catch (InvalidOperationException) {} catch (Win32Exception) {}
            host.Dispose();
        }
        var cores = Owned(Core, root);
        var ids = new HashSet<uint>();
        foreach (var core in cores) ids.Add((uint)core.Id);
        EnumWindows(delegate(IntPtr hwnd, IntPtr data) {
            uint process;
            GetWindowThreadProcessId(hwnd, out process);
            if (ids.Contains(process)) PostMessage(hwnd, 0x10, IntPtr.Zero, IntPtr.Zero);
            return true;
        }, IntPtr.Zero);
        foreach (var core in cores) {
            // A browser-host core only sees EOF after its current request, which
            // can spend up to 8 s starting the player (native_host.dispatch).
            try { if (!core.WaitForExit(12000)) return 1; } catch (InvalidOperationException) {}
            core.Dispose();
        }
        // Both apps' launchers wait on their core; either may run --shutdown.
        int self = Process.GetCurrentProcess().Id;
        foreach (string name in Launchers) {
            foreach (var launcher in Owned(name, root)) {
                if (launcher.Id == self) { launcher.Dispose(); continue; }
                try { if (!launcher.WaitForExit(3000)) return 1; } catch (InvalidOperationException) {}
                launcher.Dispose();
            }
        }
        return 0;
    }

    // Where a local-player feature keeps its marker: `variable` moves it (tests;
    // the Python side reads the same variable), else LOCALAPPDATA\LuxAcris\Local.
    private static string MarkerPath(string variable, string name) {
        string marker = Environment.GetEnvironmentVariable(variable);
        if (String.IsNullOrEmpty(marker))
            marker = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                  Organization, "Local", name);
        return marker;
    }

    [DllImport("kernel32.dll")] private static extern ulong GetTickCount64();
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool GetTokenInformation(IntPtr token, int infoClass, byte[] info, int length,
                                                   out int returned);
    [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);

    // This logon session (TokenStatistics.AuthenticationId), as luxacris/display_hdr.py
    // logon_session writes it into the HDR marker; -1 when it cannot be read. Fast
    // startup keeps the tick count across a shutdown, never the logon session.
    private static long LogonSession() {
        IntPtr token;
        if (!OpenProcessToken(Process.GetCurrentProcess().Handle, 0x0008, out token)) return -1;
        try {
            byte[] statistics = new byte[56];
            int returned;
            if (!GetTokenInformation(token, 10, statistics, statistics.Length, out returned)) return -1;
            // Both halves unsigned, as display_hdr.logon_session reads them.
            return ((long)BitConverter.ToUInt32(statistics, 12) << 32) | BitConverter.ToUInt32(statistics, 8);
        } finally {
            CloseHandle(token);
        }
    }

    // The marker a local-player feature writes before it changes a display
    // setting: its device when the player that wrote it is gone (crashed,
    // killed), else null. A marker of another player that still runs (same pid
    // and start time) is left to its owner. `thisBoot`: only a marker written
    // since Windows started, in this logon session, counts (an older one is the
    // next start's to drop: Windows HDR is kept across restarts and may have been
    // turned on by hand).
    private static string StaleMarker(string marker, int core, bool thisBoot) {
        if (!File.Exists(marker)) return null;
        string text = File.ReadAllText(marker);
        Match device = Regex.Match(text, @"""device""\s*:\s*""((?:[^""\\]|\\.)*)""");
        Match pid = Regex.Match(text, @"""pid""\s*:\s*(\d+)");
        Match started = Regex.Match(text, @"""started""\s*:\s*(\d+)");
        Match exe = Regex.Match(text, @"""exe""\s*:\s*""([^""\\]*)""");
        Match written = Regex.Match(text, @"""written""\s*:\s*(\d+(?:\.\d+)?)");
        Match session = Regex.Match(text, @"""session""\s*:\s*(\d+)");
        if (!device.Success) return null;
        if (thisBoot) {
            if (!written.Success) return null;
            long mine = LogonSession();
            // Not readable now: not this session (HDR stays; the next start says so).
            if (mine < 0 || !session.Success || long.Parse(session.Groups[1].Value) != mine) return null;
            double now = (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
            double boot = now - GetTickCount64() / 1000.0;
            if (double.Parse(written.Groups[1].Value, CultureInfo.InvariantCulture) < boot - 5) return null;
        }
        if (pid.Success && int.Parse(pid.Groups[1].Value) != core) {
            try {
                using (var owner = Process.GetProcessById(int.Parse(pid.Groups[1].Value))) {
                    // Same pid and start time; without a start time, the same program
                    // (else the pid was reused and the switch is stale).
                    if (!owner.HasExited && (started.Success
                            ? owner.StartTime.ToFileTimeUtc() == long.Parse(started.Groups[1].Value)
                            : !exe.Success || String.Equals(owner.ProcessName + ".exe", exe.Groups[1].Value,
                                                            StringComparison.OrdinalIgnoreCase))) return null;
                }
            } catch (ArgumentException) {
                // Not running: its switch is stale.
            } catch (Exception) {
                return null;    // cannot tell (access denied): the next start restores it
            }
        }
        return Regex.Unescape(device.Groups[1].Value);
    }

    // Refresh-rate matching (luxacris/local_refresh.py) writes display-restore.json
    // before it switches the display mode. A core that crashed or was killed
    // never undid its switch: once it has exited, put the desktop mode back. The
    // player only makes CDS_FULLSCREEN switches, which are never saved, so
    // resetting to the registry mode (NULL DEVMODE) restores the desktop.
    private static void RestoreDisplayMode(int core) {
        try {
            string marker = MarkerPath("LUXACRIS_DISPLAY_MARKER", "display-restore.json");
            string device = StaleMarker(marker, core, false);
            if (device != null && ChangeDisplaySettingsExW(device, IntPtr.Zero, IntPtr.Zero, 0, IntPtr.Zero) == 0)
                File.Delete(marker);
        } catch (Exception) {}
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Luid { public uint Low; public int High; }

    [StructLayout(LayoutKind.Sequential)]
    private struct PathInfo {
        public Luid SourceAdapter; public uint SourceId, SourceMode, SourceStatus;
        public Luid TargetAdapter; public uint TargetId, TargetMode, Technology, Rotation, Scaling,
            RefreshNumerator, RefreshDenominator, ScanLineOrdering;
        public int TargetAvailable; public uint TargetStatus, Flags;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ModeInfo {
        public uint InfoType, Id; public Luid Adapter;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 48)] public byte[] Data;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct InfoHeader { public uint Type, Size; public Luid Adapter; public uint Id; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct SourceName {
        public InfoHeader Header;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string GdiName;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SetState { public InfoHeader Header; public uint Value; }

    [DllImport("user32.dll")]
    private static extern int GetDisplayConfigBufferSizes(uint flags, out uint paths, out uint modes);
    [DllImport("user32.dll")]
    private static extern int QueryDisplayConfig(uint flags, ref uint paths, [Out] PathInfo[] pathArray,
                                                 ref uint modes, [Out] ModeInfo[] modeArray, IntPtr topology);
    [DllImport("user32.dll", EntryPoint = "DisplayConfigGetDeviceInfo")]
    private static extern int GetSourceName(ref SourceName request);
    [DllImport("user32.dll", EntryPoint = "DisplayConfigSetDeviceInfo")]
    private static extern int SetDeviceState(ref SetState request);

    // The Windows HDR switch (luxacris/local_hdr.py) writes one marker per display
    // (hdr-restore-DISPLAY1.json beside hdr-restore.json) before it turns Windows
    // HDR on for an HDR video. It only ever turns HDR on, so a dead core's marker
    // from this boot means: turn it off again on that display (SET_HDR_STATE on
    // Windows 11 24H2, else SET_ADVANCED_COLOR_STATE).
    private static void RestoreHdr(int core) {
        try {
            string basePath = MarkerPath("LUXACRIS_HDR_MARKER", "hdr-restore.json");
            string folder = Path.GetDirectoryName(basePath);
            if (!Directory.Exists(folder)) return;
            string pattern = Path.GetFileNameWithoutExtension(basePath) + "-*" + Path.GetExtension(basePath);
            foreach (string marker in Directory.GetFiles(folder, pattern)) {
                try {
                    string device = StaleMarker(marker, core, true);
                    if (device != null) HdrOff(device, marker);
                } catch (Exception) {}
            }
        } catch (Exception) {}
    }

    private static void HdrOff(string device, string marker) {
        try {
            uint count, modes;
            if (GetDisplayConfigBufferSizes(2, out count, out modes) != 0) return;   // QDC_ONLY_ACTIVE_PATHS
            var paths = new PathInfo[count];
            var modeArray = new ModeInfo[modes];
            if (QueryDisplayConfig(2, ref count, paths, ref modes, modeArray, IntPtr.Zero) != 0) return;
            for (int i = 0; i < count; i++) {
                var name = new SourceName();
                name.Header = new InfoHeader { Type = 1, Size = (uint)Marshal.SizeOf(typeof(SourceName)),
                                               Adapter = paths[i].SourceAdapter, Id = paths[i].SourceId };
                if (GetSourceName(ref name) != 0
                        || !String.Equals(name.GdiName, device, StringComparison.OrdinalIgnoreCase))
                    continue;
                foreach (uint kind in new uint[] { 16, 10 }) {
                    var request = new SetState { Value = 0 };
                    request.Header = new InfoHeader { Type = kind, Size = (uint)Marshal.SizeOf(typeof(SetState)),
                                                      Adapter = paths[i].TargetAdapter, Id = paths[i].TargetId };
                    if (SetDeviceState(ref request) == 0) { File.Delete(marker); return; }
                }
                return;
            }
        } catch (Exception) {}
    }

    private static string Quote(string arg) {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in arg) {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { result.Append('\\', slashes * 2 + 1); result.Append(c); }
            else { result.Append('\\', slashes); result.Append(c); }
            slashes = 0;
        }
        result.Append('\\', slashes * 2);
        return result.Append('"').ToString();
    }

    // The error report names no one, as Save diagnostics' file does (luxacris/diagnostics.py, scrub
    // and hide_paths: tests/test_launcher_scripts.py holds the two equal). No address (<url>), no
    // secret header's value, the profile and temporary folders as %USERPROFILE% and <temp>, and then
    // no path or file name: <file .mkv> by its type, or <path>. The app's own folder stays readable as
    // <app> with what follows it, and so does a Python module's name in a traceback (luxacris\app.py).
    internal static readonly string[] KnownTypes = {
        "mkv", "mk3d", "mp4", "m4v", "avi", "mov", "webm", "wmv", "asf", "flv", "rmvb", "ts", "m2t",
        "m2ts", "mts", "mpg", "mpeg", "vob", "iso", "ogv", "3gp", "y4m", "mpls",
        "mka", "mp3", "mp2", "flac", "aac", "ac3", "eac3", "dts", "thd", "m4a", "m4b", "ogg", "opus", "wav",
        "wv", "wma", "aiff", "ape", "dsf", "tta",
        "srt", "ass", "ssa", "sub", "idx", "sup", "vtt", "smi", "mks", "ttml", "lrc", "pgs", "scc", "rt",
        "dfxp", "usf", "jss", "utf", "utf8", "ttf", "otf",
        "m3u", "m3u8", "pls", "cue", "xspf", "edl",
        "glsl", "hook", "png", "jpg", "jpeg", "bmp", "webp", "gif", "lua", "js", "conf", "ini", "txt",
        "log", "json", "nfo" };
    internal static readonly HashSet<string> MpvNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "osc.lua", "stats.lua", "console.lua", "ytdl_hook.lua", "auto_profiles.lua",
        "select.lua", "positioning.lua", "commands.lua", "main.hook" };
    private const RegexOptions Plain = RegexOptions.CultureInvariant;
    private const RegexOptions AnyCase = RegexOptions.CultureInvariant | RegexOptions.IgnoreCase;
    private const string End = @"(?=$|[\s'"",;:)\]}>|]|\.(?:\s|$))";
    private static readonly Regex Secret = new Regex(
        @"\b((?:set-)?cookie|authorization|proxy-authorization)(\s*[:=]\s*)[^\r\n]+", AnyCase);
    private static readonly Regex UrlRest = new Regex(@"\G[^\s'""<>]+", Plain);
    private static readonly Regex Search = new Regex(@"search(?:date)?(?:[1-9][0-9]*|all)?:", Plain);
    private const string SearchScheme = "ytdl://";
    private static readonly Regex SearchExtractor = new Regex(@"\[[A-Za-z0-9:_.-]*(?i:search)[A-Za-z0-9:_.-]*\] +", Plain);
    private const string ExtractingUrl = "Extracting URL: ";
    private static readonly Regex FileUrl = new Regex(@"\bfile:(?:///?([A-Za-z]:[\\/])|//(?=[^/\s]))", AnyCase);
    private static readonly Regex PathStart = new Regex(
        @"(?<![\w.])[A-Za-z]:[\\/]|\\\\[?.]\\|\\\\|(?<![\w:/])//(?=[^/\s])|(?<![\w~])~~?[\\/]" +
        @"|%\w+%[\\/]|<(?:temp|file)>[\\/]", Plain);
    private static readonly Regex Drive = new Regex(@"(?<![\w.])[A-Za-z]:[\\/]", Plain);
    private static readonly Regex Stop = new Regex(@"[\r\n""<>|*?]|(?<![A-Za-z]):|:(?![\\/])", Plain);
    private static readonly Regex ClosingDouble = new Regex(@"""(?!\w)", Plain);
    private static readonly Regex ClosingSingle = new Regex(@"'(?!\w)", Plain);
    private static readonly Regex TypeAt = new Regex(@"\.(?=[0-9]*[A-Za-z])([A-Za-z0-9]{1,6})" + End, Plain);
    private static readonly Regex TailAt = new Regex(@" \((?:error \d|code \d|0x[0-9a-f]+\))", AnyCase);
    private static readonly Regex ExtractorAt = new Regex(@"(?:(?<=\[ytdl_hook\] )|(?<=:) ?)\[[A-Za-z][A-Za-z0-9:_.-]*\] +" +
        @"|^\s*\[(?:[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9:_.-]*" +
        @"|(?i:youtube|generic|instagram|tiktok|vimeo|bilibili|twitter|twitch|dailymotion" +
        @"|facebook|reddit|soundcloud|info))\] +", Plain);
    private static readonly Regex ElevenId = new Regex(@"^\s*\[[A-Za-z][A-Za-z0-9:_.-]*\] [A-Za-z0-9_-]{11}: ", Plain);
    private static readonly Regex MpvPrefix = new Regex(@"\G\s*\[(?=[a-z0-9_/.-]*[a-z])[a-z0-9_/.-]+\] ", Plain);
    private static readonly Regex Word = new Regex(@"[^\s'""<>|*?:=,;(\[{}\]]+", Plain);
    private static readonly Regex WordType = new Regex(@"\.(?=[0-9]*[A-Za-z])([A-Za-z0-9]{1,6})\.?$", Plain);
    private static readonly Regex BackslashPath = new Regex(@"[^\\\s]\\(?![nrtu""\\])[^\\\s]", Plain);
    private static readonly Regex SlashPath = new Regex(@"[^\W\d]/[^\W\d]", Plain);
    private static readonly Regex Known = new Regex(@"\.(" + String.Join("|", KnownTypes) + ")" + End, AnyCase);
    private static readonly Regex Quoted = new Regex(@"""([^""\r\n<>]+)""|(?<!\w)'([^'\r\n<>]+)'(?!\w)", Plain);
    private const string NameDelimiters = "'\"=,;|:<>\t\u00b7";
    private const string Opening = "([{", ClosingBrackets = ")]}";
    private const string App = "<app>";
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern uint GetShortPathNameW(string path, StringBuilder buffer, uint size);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern uint GetLongPathNameW(string path, StringBuilder buffer, uint size);

    internal static string Scrub(string text, string root) {
        text = ReplaceFolder(text, root, App);
        text = ReplaceFolder(text, Path.GetTempPath(), "<temp>");
        text = FileUrl.Replace(text, m => m.Groups[1].Success ? m.Groups[1].Value : "//");
        text = Secret.Replace(text, m => m.Groups[1].Value + m.Groups[2].Value + "<hidden>");
        text = Addresses(IdsToColon(Searches(text), SearchExtractor, "<search>"));
        string home = Environment.GetEnvironmentVariable("USERPROFILE");
        if (String.IsNullOrEmpty(home)) home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        if (home != null && home.Length > 3) text = ReplaceFolder(text, home, "%USERPROFILE%");
        string[] lines = text.Split('\n');
        for (int i = 0; i < lines.Length; i++) {
            string line = Absolute(ElevenId.Replace(IdsToColon(lines[i], ExtractorAt, "<id>"), NoVideoId));
            string current = line;
            line = Word.Replace(line, m => Relative(current, m));
            line = Quoted.Replace(line, QuotedName);
            lines[i] = Bare(line);
        }
        return String.Join("\n", lines);
    }

    // The ID after each match of `at` as `token`, to the first ": " after it on its line; each
    // ": " and line end looked up once (player_log.ids_to_colon).
    private static string IdsToColon(string text, Regex at, string token) {
        var result = new StringBuilder();
        int atEnd = 0, colon = -1, lineEnd = -1;
        foreach (Match match in at.Matches(text)) {
            int start = match.Index + match.Length, bracket = match.Index + match.Value.IndexOf('[');
            if (bracket < atEnd || start >= text.Length || Char.IsWhiteSpace(text[start]) || text[start] == ':') continue;
            if (colon < start) {
                colon = text.IndexOf(": ", start, StringComparison.Ordinal);
                if (colon < 0) break;
            }
            if (lineEnd < start) {
                lineEnd = text.IndexOf('\n', start);
                if (lineEnd < 0) lineEnd = text.Length;
            }
            if (colon > lineEnd || String.CompareOrdinal(text, start, ExtractingUrl, 0, ExtractingUrl.Length) == 0) continue;
            int begin = Math.Max(atEnd, match.Index);
            string head = text.Substring(begin, start - begin);
            result.Append(text, atEnd, begin - atEnd)
                .Append(head, 0, head.IndexOf("] ", StringComparison.Ordinal) + 2).Append(token).Append(": ");
            atEnd = colon + 2;
        }
        return result.Append(text, atEnd, text.Length - atEnd).ToString();
    }

    // A yt-dlp line keeps its extractor and message, not the video's ID (diagnostics._ELEVEN_ID).
    private static string NoVideoId(Match match) {
        string text = match.Value;
        return text.Substring(0, text.IndexOf("] ", StringComparison.Ordinal) + 2) + "<id>: ";
    }

    private static bool SchemeChar(char c) {
        return (c < 128 && Char.IsLetterOrDigit(c)) || c == '+' || c == '.' || c == '-';
    }

    // A yt-dlp search becomes <search>, its query with it (player_log._searches).
    private static string Searches(string text) {
        var result = new StringBuilder();
        int at = 0;
        foreach (Match match in Search.Matches(text)) {
            if (match.Index < at) continue;
            int begin = match.Index;
            while (begin > at && text[begin - 1] >= 'a' && text[begin - 1] <= 'z') begin--;
            if (begin == match.Index) continue;
            int scheme = begin - SearchScheme.Length;
            if (scheme >= at && String.CompareOrdinal(text, scheme, SearchScheme, 0, SearchScheme.Length) == 0) begin = scheme;
            char before = begin > 0 ? text[begin - 1] : '\0';
            if (before < 128 && (Char.IsLetterOrDigit(before) || "_.+-".IndexOf(before) >= 0)) continue;
            int after = match.Index + match.Length, end = text.Length;
            foreach (char stop in "\r\n") {
                int found = text.IndexOf(stop, after);
                if (found >= 0 && found < end) end = found;
            }
            if (before == '"' || before == '\'') {
                int quote = end > after ? text.LastIndexOf(before, end - 1, end - after) : -1;
                if (quote >= 0) end = quote;
            }
            result.Append(text, at, begin - at).Append("<search>");
            at = end;
        }
        return result.Append(text, at, text.Length - at).ToString();
    }

    private static string Addresses(string text) {
        var result = new StringBuilder();
        int at = 0, find = text.IndexOf("://", StringComparison.Ordinal);
        while (find >= 0) {
            int begin = find;
            while (begin > at && SchemeChar(text[begin - 1])) begin--;
            while (begin < find && !(text[begin] < 128 && Char.IsLetter(text[begin]))) begin++;
            Match rest = UrlRest.Match(text, find + 3);
            if (begin < find && rest.Success) {
                result.Append(text, at, begin - at).Append("<url>");
                at = rest.Index + rest.Length;
            }
            int next = Math.Max(at, find + 3);
            find = next < text.Length ? text.IndexOf("://", next, StringComparison.Ordinal) : -1;
        }
        return result.Append(text, at, text.Length - at).ToString();
    }

    private static List<string> PathForms(string folder) {
        var forms = new HashSet<string>(StringComparer.Ordinal) { folder };
        foreach (bool shortForm in new[] { true, false }) {
            var buffer = new StringBuilder(1024);
            uint length = shortForm ? GetShortPathNameW(folder, buffer, 1024) : GetLongPathNameW(folder, buffer, 1024);
            if (length > 0 && length < 1024) forms.Add(buffer.ToString());
        }
        var result = new List<string>();
        foreach (string form in forms) {
            string trimmed = form.TrimEnd('\\', '/');
            if (trimmed.Length > 3 && !result.Contains(trimmed)) result.Add(trimmed);
        }
        result.Sort((a, b) => b.Length.CompareTo(a.Length));
        return result;
    }

    private static string ReplaceFolder(string text, string folder, string token) {
        if (String.IsNullOrEmpty(folder)) return text;
        foreach (string form in PathForms(folder)) {
            var parts = new List<string>();
            foreach (string part in Regex.Split(form, @"[\\/]+")) parts.Add(Regex.Escape(part));
            var pattern = new Regex(String.Join(@"[\\/]+", parts) + @"(?=[\\/]|\b|$)", AnyCase);
            text = pattern.Replace(text, m => token);
        }
        return text;
    }

    private static string FileToken(string kind) {
        return "<file ." + kind.ToLowerInvariant() + ">";
    }

    private static string TrimTail(string text, string trim) {
        return text.TrimEnd(trim.ToCharArray());
    }

    // The first of the sorted `positions` at or after `at`, or -1 (diagnostics._first).
    private static int First(List<int> positions, int at) {
        int low = 0, high = positions.Count;
        while (low < high) {
            int middle = (low + high) / 2;
            if (positions[middle] < at) low = middle + 1; else high = middle;
        }
        return low < positions.Count ? positions[low] : -1;
    }

    private static List<int> Starts(Regex pattern, string line) {
        var result = new List<int>();
        foreach (Match m in pattern.Matches(line)) result.Add(m.Index);
        return result;
    }

    // Where, in one line, paths stop, quotes close and drives start (diagnostics._Marks): found once
    // per line, so each path's end is a lookup.
    private sealed class Marks {
        internal readonly List<int> Stops, Doubled, Single, Drives;
        internal Marks(string line) {
            Stops = Starts(Stop, line);
            Doubled = Starts(ClosingDouble, line);
            Single = Starts(ClosingSingle, line);
            Drives = Starts(Drive, line);
        }
    }

    // Where the path at `start` ends in `line` (diagnostics._path_end), and its token.
    private static int PathEnd(string line, Match start, string quote, Marks marks, out string token) {
        int from = start.Index + start.Length;
        int stop = First(marks.Stops, from);
        int end = stop < 0 ? line.Length : stop;
        if (quote.Length > 0) {
            int closing = First(quote == "\"" ? marks.Doubled : marks.Single, from);
            end = Math.Min(end, closing < 0 ? line.Length : closing);
        }
        int following = First(marks.Drives, from + 1);
        if (following >= 0 && following + 3 <= end) end = following;
        string body = Unclosed(line.Substring(start.Index, end - start.Index), start.Length);
        int separator = Math.Max(body.LastIndexOf('\\'), body.LastIndexOf('/'));
        int last = Math.Max(separator, start.Length - 1);
        string segment = body.Substring(last + 1);
        Match kind = null;
        foreach (Match m in Known.Matches(segment)) kind = m;
        if (kind == null) {
            Match other = null;
            foreach (Match m in TypeAt.Matches(segment)) other = m;
            if (other != null && TrimTail(segment.Substring(other.Index + other.Length), " .,;)").Length == 0) kind = other;
        }
        if (kind != null) {
            token = FileToken(kind.Groups[1].Value);
            return start.Index + last + 1 + kind.Index + kind.Length;
        }
        Match tail = TailAt.Match(body, Math.Max(start.Length, separator + 1));
        if (tail.Success) body = body.Substring(0, tail.Index);
        body = TrimTail(body, " .,;");
        token = "<path>";
        return start.Index + Math.Max(body.Length, start.Length);
    }

    // `body` up to the first bracket after `start` that it does not open (diagnostics._unclosed).
    private static string Unclosed(string body, int start) {
        int depth = 0;
        for (int index = start; index < body.Length; index++) {
            if (Opening.IndexOf(body[index]) >= 0) depth++;
            else if (ClosingBrackets.IndexOf(body[index]) >= 0 && --depth < 0) return body.Substring(0, index);
        }
        return body;
    }

    private static string Absolute(string line) {
        var result = new StringBuilder();
        int at = 0;
        Marks marks = null;
        while (true) {
            Match start = at <= line.Length ? PathStart.Match(line, at) : Match.Empty;
            if (!start.Success) return result.Append(line, at, line.Length - at).ToString();
            if (marks == null) marks = new Marks(line);
            char before = start.Index > 0 ? line[start.Index - 1] : '\0';
            string token;
            int end = PathEnd(line, start, before == '\'' || before == '"' ? before.ToString() : "", marks, out token);
            result.Append(line, at, start.Index - at).Append(token);
            at = end;
        }
    }

    private static bool AfterApp(string line, int index) {
        return index >= App.Length && String.CompareOrdinal(line, index - App.Length, App, 0, App.Length) == 0;
    }

    private static string Relative(string line, Match match) {
        string word = match.Value;
        if (word.IndexOf('/') < 0 && word.IndexOf('\\') < 0) return word;
        if (AfterApp(line, match.Index)) return word;
        Match kind = WordType.Match(word);
        if (kind.Success) {
            if (kind.Groups[1].Value.Equals("py", StringComparison.OrdinalIgnoreCase)) return word;
            return FileToken(kind.Groups[1].Value) + (word.EndsWith(".") ? "." : "");
        }
        return BackslashPath.IsMatch(word) ? "<path>" : word;
    }

    private static string QuotedName(Match match) {
        bool doubled = match.Groups[1].Success;
        string quote = doubled ? "\"" : "'";
        string content = doubled ? match.Groups[1].Value : match.Groups[2].Value;
        Match kind = Known.Match(content);
        if (kind.Success && kind.Index + kind.Length == content.TrimEnd('.').Length && !MpvNames.Contains(content.TrimStart('@')))
            return quote + FileToken(kind.Groups[1].Value) + quote;
        if ((SlashPath.IsMatch(content) || BackslashPath.IsMatch(content)) && content.Trim().IndexOf(' ') >= 0)
            return quote + "<path>" + quote;
        return match.Value;
    }

    // An apostrophe inside a word (Lucy's, 1990's): no delimiter (diagnostics._in_word).
    private static bool InWord(string line, int i) {
        return i > 0 && i < line.Length - 1 && (Char.IsLetter(line[i - 1]) || Char.IsDigit(line[i - 1]))
            && Char.IsLetter(line[i + 1]);
    }

    private static string Bare(string line) {
        var result = new StringBuilder();
        int at = 0;
        // A sweep along the line to each type: the openings not closed since the last delimiter.
        Match prefix = MpvPrefix.Match(line, 0);
        int position = prefix.Success ? prefix.Length : 0, after = position - 1;
        var opened = new List<int>();
        foreach (Match match in Known.Matches(line)) {
            if (match.Index < at || match.Index == 0 || " <>".IndexOf(line[match.Index - 1]) >= 0) continue;
            for (; position < match.Index; position++) {
                char c = line[position];
                if (Opening.IndexOf(c) >= 0) opened.Add(position);
                else if (ClosingBrackets.IndexOf(c) >= 0) { if (opened.Count > 0) opened.RemoveAt(opened.Count - 1); }
                else if (NameDelimiters.IndexOf(c) >= 0 && !(c == '\'' && InWord(line, position))) {
                    opened.Clear();
                    after = position;
                }
            }
            int begin = Math.Max(at, (opened.Count > 0 ? opened[opened.Count - 1] : after) + 1);
            while (begin < match.Index && line[begin] == ' ') begin++;
            if (begin >= match.Index || AfterApp(line, begin)) continue;
            int word = match.Index + match.Length;
            while (word > begin && !Char.IsWhiteSpace(line[word - 1])) word--;
            if (MpvNames.Contains(line.Substring(word, match.Index + match.Length - word).TrimStart('@'))) continue;
            result.Append(line, at, begin - at).Append(FileToken(match.Groups[1].Value));
            at = match.Index + match.Length;
        }
        return result.Append(line, at, line.Length - at).ToString();
    }

    // A report that cannot be scrubbed is not kept: never the raw text instead.
    private static string Private(string detail, string root) {
        try { return Scrub(detail, root); }
        catch (Exception) { return "The details could not be made private, so they were not kept.\r\n"; }
    }

    // The folder of the error report: LUXACRIS_LOG_DIR when set (as the player's own logs,
    // luxacris/player_log.py; tests and the installer check point it at their own folder),
    // else %LOCALAPPDATA%\LuxAcris\Logs (the known folder).
    private static string LogFolder() {
        string folder = Environment.GetEnvironmentVariable("LUXACRIS_LOG_DIR");
        if (!String.IsNullOrEmpty(folder)) return folder;
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), Organization, "Logs");
    }

    // The error report's location for the message box. A log that cannot be
    // written (full disk, locked file, redirected folder) must not change the
    // outcome or send the user to reinstall.
    private static string SaveLog(string detail) {
        try {
            string folder = LogFolder();
            Directory.CreateDirectory(folder);
            string log = Path.Combine(folder, LogName);
            File.WriteAllText(log, detail);
            return "\n\nDetails were saved to:\n" + log;
        } catch (Exception error) {
            return "\n\nDetails could not be saved: " + error.Message;
        }
    }

    // The installed-copy checks (check_installer: --package-check, --self-check) run unattended: a failure
    // goes to stderr and the exit status, never a message box on the desktop, and the user's error log
    // is left alone. A user's start keeps the box.
    private static bool Unattended(string[] args) {
        return args.Length > 0 && (args[0] == "--package-check" || args[0] == "--self-check");
    }

    [STAThread]
    private static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        bool unattended = Unattended(args);
        // The installer runs --shutdown hidden: an unhandled exception would
        // open a crash dialog instead of reporting failure through the exit code.
        if (args.Length == 1 && args[0] == "--shutdown") {
            try { return Shutdown(root); } catch (Exception) { return 1; }
        }
        var arguments = new StringBuilder();
        if (Mode != null) arguments.Append(Quote(Mode)).Append(' ');
        foreach (string arg in args) arguments.Append(Quote(arg)).Append(' ');
        try {
            var start = new ProcessStartInfo {
                FileName = Path.Combine(root, Core + ".exe"), Arguments = arguments.ToString(),
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardError = true, RedirectStandardOutput = true
            };
            start.EnvironmentVariables["PYINSTALLER_RESET_ENVIRONMENT"] = "1";
            // The core runs in the app folder; relative paths on the command
            // line refer to the caller's folder (resolved by the local player).
            start.EnvironmentVariables["LUXACRIS_LAUNCH_CWD"] = Environment.CurrentDirectory;
            string marker = null;
#if !LOCAL_PLAYER
            marker = Guid.NewGuid().ToString("N");
            start.EnvironmentVariables["LUXACRIS_CRASH_LOG_MARKER"] = marker;
#endif
            var started = Stopwatch.StartNew();
            using (var child = Process.Start(start)) {
                int core = child.Id;
                var errors = Tail(child.StandardError.BaseStream, 256 * 1024, marker);
                var output = child.StandardOutput.BaseStream.CopyToAsync(Stream.Null);
                child.WaitForExit();
                RestoreDisplayMode(core);
#if LOCAL_PLAYER
                RestoreHdr(core);
#endif
                string detail = errors.GetAwaiter().GetResult();
                output.GetAwaiter().GetResult();
                if (child.ExitCode != 0) {
                    // A failure after a working session is a crash, not a
                    // broken installation: do not send the user to reinstall.
                    string problem = started.Elapsed.TotalSeconds < 30
                        ? Title + " could not start. Reinstall the app, then try again."
                        : Title + " closed unexpectedly. Open it again to continue.";
                    if (unattended)
                        Console.Error.Write(problem + " Exit status " + child.ExitCode + ".\r\n" + detail);
                    else
                        MessageBox.Show(problem + SaveLog(Private(detail, root)),
                                        Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                return child.ExitCode;
            }
        } catch (Exception error) {
            if (unattended)
                Console.Error.WriteLine(Title + " could not start: " + error.Message);
            else
                MessageBox.Show(Title + " could not start. Please reinstall the app.\n\n" + error.Message,
                                Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
