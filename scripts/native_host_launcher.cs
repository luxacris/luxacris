// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// GUI-subsystem native messaging launcher: preserve framed pipes, never a console.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

internal static class NativeHostLauncher {
    private static async Task Pump(Stream source, Stream destination) {
        var buffer = new byte[8192];
        int count;
        while ((count = await source.ReadAsync(buffer, 0, buffer.Length)) != 0) {
            await destination.WriteAsync(buffer, 0, count);
            // Native messaging keeps stdin open between requests. FileStream
            // buffers small writes, so every chunk must reach the peer now,
            // not only when the browser eventually disconnects.
            await destination.FlushAsync();
        }
    }

    private static void Report(string message) {
        // Edge/Chrome copy a host's stderr to their log (--enable-logging);
        // stdout is reserved for framed messages.
        try {
            byte[] line = Encoding.UTF8.GetBytes("Lux Acris native host: " + message + Environment.NewLine);
            using (var error = Console.OpenStandardError()) error.Write(line, 0, line.Length);
        } catch (Exception) {}
    }

    [STAThread]
    private static int Main(string[] args) {
        // An unhandled exception in a GUI-subsystem program opens a crash
        // dialog over the browser; report through stderr instead.
        try { return Run(args); }
        catch (Exception error) { Report(error.Message); return 1; }
    }

    private static int Run(string[] args) {
        // Edge and Chrome supply the extension's origin and optionally --parent-window;
        // Firefox the host manifest's path, then the add-on's ID. The host gets the
        // origin or the ID, and checks it is ours (native_host.caller).
        // \z, not $: $ also accepts a trailing newline.
        string caller = null;
        if (args.Length >= 1 && Regex.IsMatch(args[0], @"\Achrome-extension://[a-p]{32}/\z")) caller = args[0];
        else if (args.Length >= 2 && Regex.IsMatch(args[1], @"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}@[A-Za-z0-9.-]{1,64}\z")) caller = args[1];
        if (caller == null) return 1;
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        bool packaged = File.Exists(Path.Combine(folder, "luxacris-core.exe"));
        string root = packaged ? folder : Directory.GetParent(folder.TrimEnd(Path.DirectorySeparatorChar)).FullName;
        var start = new ProcessStartInfo {
            FileName = packaged ? Path.Combine(root, "luxacris-core.exe") : Path.Combine(root, ".venv", "Scripts", "python.exe"),
            Arguments = (packaged ? "--native-host " : "-m luxacris.native_host ") + caller,
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        // The browser may have been started from the player itself (its YouTube
        // link) and so carry the frozen app's bootloader state; start fresh,
        // as the other two frozen launch paths do.
        if (packaged) start.EnvironmentVariables["PYINSTALLER_RESET_ENVIRONMENT"] = "1";
        if (!File.Exists(start.FileName)) {
            Report("not found: " + start.FileName + (packaged ? "; reinstall Lux Acris." : "; run setup.ps1."));
            return 1;
        }
        using (var child = Process.Start(start)) {
            Stream input = Console.OpenStandardInput(), output = Console.OpenStandardOutput();
            var incoming = Task.Run(async () => {
                try { await Pump(input, child.StandardInput.BaseStream); }
                catch (IOException) {}
                finally { try { child.StandardInput.Close(); } catch (IOException) {} }
            });
            var outgoing = Pump(child.StandardOutput.BaseStream, output);
            Stream childErrors = child.StandardError.BaseStream;
            var errors = Task.Run(async () => {
                // Forward diagnostics (e.g. a Python traceback) to the browser
                // log. If that fails keep draining, or the child would block.
                bool forwarding = true;
                try { await Pump(childErrors, Console.OpenStandardError()); }
                catch (IOException) { forwarding = false; }
                if (!forwarding) await childErrors.CopyToAsync(Stream.Null);
            });
            child.WaitForExit();
            outgoing.GetAwaiter().GetResult();
            output.Flush();
            // A stderr nobody reads must not keep the browser's host alive.
            try { errors.Wait(2000); } catch (AggregateException) {}
            return child.ExitCode;
        }
    }
}
