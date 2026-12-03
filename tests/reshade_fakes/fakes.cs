// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
//
// The add-on's routine self-test (tests/test_reshade_addon.py) reaches the stand-in for ReShade
// (fake_reshade.il, built as fake-reshade.dll) through this: load it and get its Dear ImGui table.

using System;
using System.Runtime.InteropServices;

namespace Fakes
{
    static class Reshade
    {
        [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr LoadLibraryW(string path);
        [DllImport("kernel32", CharSet = CharSet.Ansi, ExactSpelling = true)]
        static extern IntPtr GetProcAddress(IntPtr module, string name);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate IntPtr TableFn(uint version);

        public static IntPtr Load(string path)
        {
            IntPtr m = LoadLibraryW(path);
            if (m == IntPtr.Zero)
                throw new Exception("could not load " + path + " (" + Marshal.GetLastWin32Error() + ")");
            return m;
        }

        public static IntPtr Export(IntPtr module, string name)
        {
            IntPtr p = GetProcAddress(module, name);
            if (p == IntPtr.Zero)
                throw new Exception("no export " + name);
            return p;
        }

        public static IntPtr Table(IntPtr fake)
        {
            TableFn f = (TableFn)Marshal.GetDelegateForFunctionPointer(Export(fake, "ReShadeGetImGuiFunctionTable"), typeof(TableFn));
            return f(19250);
        }
    }
}
