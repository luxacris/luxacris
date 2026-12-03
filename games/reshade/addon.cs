// SPDX-License-Identifier: GPL-3.0-only AND (BSD-3-Clause OR MIT)
// Copyright 2026 The Lux Acris authors
// SPDX-FileCopyrightText: 2021 Patrick Mours
// SPDX-FileCopyrightText: 2014-2026 Omar Cornut
//
// Deband for Direct3D 11 and 12 games: the ReShade add-on's core (C#, .NET Framework 4).
// entry.il exports AddonInit and AddonUninit and calls Init and Uninit here. The add-on uses
// ReShade's add-on API; the API's structures and virtual-function slots, and the Dear ImGui
// function table's entries and slots, are written out below from its headers (version 6.8.0,
// API version 20; "Copyright (C) 2021 Patrick Mours", and for reshade_overlay.hpp also
// "Copyright (C) 2014-2026 Omar Cornut"; BSD-3-Clause OR MIT, the BSD-3-Clause terms in
// ReShade-LICENSE.txt next to the add-on). The compute shaders are compiled bytecode, embedded
// as resources by scripts/build_reshade_addon.py.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

namespace LuxAcris.GameDeband
{
    [StructLayout(LayoutKind.Explicit, Size = 48)]
    struct ResourceDesc
    {
        [FieldOffset(0)] public uint Type;
        [FieldOffset(8)] public ulong Size;
        [FieldOffset(16)] public uint Stride;
        [FieldOffset(8)] public uint Width;
        [FieldOffset(12)] public uint Height;
        [FieldOffset(16)] public ushort Layers;
        [FieldOffset(18)] public ushort Levels;
        [FieldOffset(20)] public uint Format;
        [FieldOffset(24)] public ushort Samples;
        [FieldOffset(32)] public uint Heap;
        [FieldOffset(36)] public uint Usage;
        [FieldOffset(40)] public uint Flags;
    }

    [StructLayout(LayoutKind.Explicit, Size = 32)]
    struct ViewDesc
    {
        [FieldOffset(0)] public uint Type;
        [FieldOffset(4)] public uint Format;
        [FieldOffset(8)] public ulong Offset;
        [FieldOffset(16)] public uint Count;
        [FieldOffset(20)] public uint Stride;
        [FieldOffset(8)] public uint FirstLevel;
        [FieldOffset(12)] public uint LevelCount;
        [FieldOffset(16)] public uint FirstLayer;
        [FieldOffset(20)] public uint LayerCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct SubresourceData
    {
        public IntPtr Data;
        public uint RowPitch;
        public uint SlicePitch;
    }

    [StructLayout(LayoutKind.Explicit, Size = 40)]
    struct LayoutParam
    {
        [FieldOffset(0)] public uint Type;
        [FieldOffset(8)] public uint Binding;
        [FieldOffset(12)] public uint Register;
        [FieldOffset(16)] public uint Space;
        [FieldOffset(20)] public uint Count;
        [FieldOffset(24)] public uint Visibility;
        [FieldOffset(28)] public uint ArraySize;
        [FieldOffset(32)] public uint DescriptorType;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ShaderDesc
    {
        public IntPtr Code;
        public UIntPtr CodeSize;
        public IntPtr EntryPoint;
        public uint SpecCount;
        public IntPtr SpecIds;
        public IntPtr SpecValues;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct Subobject
    {
        public uint Type;
        public uint Count;
        public IntPtr Data;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct DescriptorUpdate
    {
        public ulong Table;
        public uint Binding;
        public uint ArrayOffset;
        public uint Count;
        public uint Type;
        public IntPtr Descriptors;
    }

    // ReShade enumerations and constants used here (reshade_api_*.hpp).
    static class R
    {
        public const uint ApiVersion = 20, ImGuiVersion = 19250;
        public const uint EvInitDevice = 0, EvDestroyDevice = 1, EvDestroySwapchain = 8, EvPresent = 74;
        public const uint D3D11 = 0xb000, D3D12 = 0xc000;
        public const uint Texture2D = 3, Buffer = 1, ViewBuffer = 1, ViewTexture2D = 4, HeapDefault = 1;
        public const uint UsShader = 0xC0, UsUav = 0x8, UsCopyDest = 0x400, UsCopySource = 0x800;
        public const uint UsPresent = 0x80000804;
        public const uint StageCompute = 0x20, PipelineCompute = 0x800, SubobjectCompute = 6;
        public const uint ParamPushConstants = 1, ParamPushDescriptors = 2, DescSrv = 2, DescUav = 3;
        public const uint QueryTimestamp = 2;
        public const uint CsUnknown = 0, CsSrgb = 1, CsScrgb = 2, CsHdr10 = 3, CsHlg = 4;
        public const uint Rgba8 = 28, Rgba8Srgb = 29, Bgra8 = 87, Bgra8Srgb = 91, Rgb10a2 = 24;
        public const uint Rgba16f = 10, Rgba16 = 11, R11g11b10f = 26, R16 = 56, Bgrx8Srgb = 93;
    }

    // Virtual-function slots (MSVC x64, declaration order; api_object has 3, device_object adds 1).
    static class S
    {
        public const int GetNative = 0, GetDevice = 3, GetHwnd = 4;   // GetHwnd: swapchain and effect runtime
        public const int DevGetApi = 3, DevCheckFormat = 5, DevCreateResource = 8, DevDestroyResource = 9,
            DevGetResourceDesc = 10, DevCreateView = 11, DevDestroyView = 12, DevCreatePipeline = 21,
            DevDestroyPipeline = 22, DevCreateLayout = 23, DevDestroyLayout = 24, DevCreateQueryHeap = 30,
            DevDestroyQueryHeap = 31, DevQueryResults = 32;
        public const int CmdBarrier = 4, CmdBindPipeline = 8, CmdPushConstants = 12, CmdPushDescriptors = 13,
            CmdDispatch = 20, CmdCopyResource = 22, CmdEndQuery = 34;
        public const int QueueImmediate = 7, QueueFrequency = 13;
        public const int ScBackBuffer = 5, ScCurrentIndex = 7, ScColorSpace = 9;
        // ID3D11DeviceContext
        public const int CsBegin = 27, CsEnd = 28, CsGetData = 29;    // Begin, End, GetData
        public const int D3D11CreateQuery = 24;                          // ID3D11Device
        public const int CsSetSrv = 67, CsSetUav = 68, CsSetShader = 69, CsSetCb = 71, CsGetSrv = 105,
            CsGetUav = 106, CsGetShader = 107, CsGetCb = 109;
    }

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate IntPtr FnPtr(IntPtr self);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate uint FnU32(IntPtr self);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate ulong FnU64(IntPtr self);
    // MSVC member functions return a class type (api::resource) through a hidden pointer after `this`.
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] unsafe delegate IntPtr FnHandleU32(IntPtr self, ulong* ret, uint i);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnVoidU64(IntPtr self, ulong h);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] unsafe delegate IntPtr FnGetDesc(IntPtr self, ResourceDesc* ret, ulong res);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    delegate bool FnCheckFormat(IntPtr self, uint format, uint usage);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnCreateResource(IntPtr self, ResourceDesc* desc, SubresourceData* init, uint state, ulong* res, IntPtr shared);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnCreateView(IntPtr self, ulong res, uint usage, ViewDesc* desc, ulong* view);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnCreatePipeline(IntPtr self, ulong layout, uint count, Subobject* sub, ulong* pipe);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnCreateLayout(IntPtr self, uint count, LayoutParam* p, ulong* layout);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnCreateQueryHeap(IntPtr self, uint type, uint count, ulong* heap);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnQueryResults(IntPtr self, ulong heap, uint type, uint first, uint count, void* results, uint stride);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] unsafe delegate void FnBarrier(IntPtr self, uint count, ulong* res, uint* before, uint* after);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnBindPipeline(IntPtr self, uint stages, ulong pipe);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] unsafe delegate void FnPushConstants(IntPtr self, uint stages, ulong layout, uint param, uint first, uint count, void* values);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] unsafe delegate void FnPushDescriptors(IntPtr self, uint stages, ulong layout, uint param, DescriptorUpdate* update);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnDispatch(IntPtr self, uint x, uint y, uint z);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnCopy(IntPtr self, ulong src, ulong dst);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnQuery(IntPtr self, ulong heap, uint type, uint index);
    // ID3D11DeviceContext (stdcall and cdecl are the same on x64)
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] unsafe delegate void FnCsViews(IntPtr self, uint start, uint count, IntPtr* views);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] unsafe delegate void FnCsSetUav(IntPtr self, uint start, uint count, IntPtr* views, uint* counts);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] unsafe delegate void FnCsGetShader(IntPtr self, IntPtr* shader, IntPtr* instances, uint* count);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void FnCsSetShader(IntPtr self, IntPtr shader, IntPtr instances, uint count);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate uint FnRelease(IntPtr self);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] unsafe delegate int FnNativeQuery(IntPtr self, uint* desc, IntPtr* query);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void FnAsync(IntPtr self, IntPtr query);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] unsafe delegate int FnGetData(IntPtr self, IntPtr query, void* data, uint size, uint flags);
    // ReShade exports
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    delegate bool FnRegisterAddon(IntPtr module, uint version);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnUnregisterAddon(IntPtr module);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnRegisterEvent(IntPtr module, uint ev, IntPtr callback);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnRegisterOverlay(IntPtr module, IntPtr title, IntPtr callback);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnLog(IntPtr module, int level, IntPtr message);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool FnGetConfig(IntPtr module, IntPtr runtime, IntPtr section, IntPtr key, byte* value, UIntPtr* size);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void FnSetConfig(IntPtr module, IntPtr runtime, IntPtr section, IntPtr key, IntPtr value);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate IntPtr FnGetImGui(uint version);
    // Callbacks
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void CbPresent(IntPtr queue, IntPtr swapchain, IntPtr src, IntPtr dst, uint n, IntPtr rects);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void CbDevice(IntPtr device);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void CbSwapchain(IntPtr swapchain, [MarshalAs(UnmanagedType.I1)] bool resize);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void CbOverlay(IntPtr runtime);
    // Dear ImGui (through ReShade's function table)
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void GuiTextV(IntPtr fmt, IntPtr args);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    unsafe delegate bool GuiCheckbox(IntPtr label, byte* value);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] [return: MarshalAs(UnmanagedType.I1)]
    delegate bool GuiRadio(IntPtr label, [MarshalAs(UnmanagedType.I1)] bool active);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void GuiVoid();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void GuiDisabled([MarshalAs(UnmanagedType.I1)] bool disabled);

    static class Vt<T> where T : class
    {
        static readonly Dictionary<IntPtr, T> cache = new Dictionary<IntPtr, T>();

        public static T At(IntPtr obj, int slot)
        {
            IntPtr f = Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj), slot * IntPtr.Size);
            T d;
            if (!cache.TryGetValue(f, out d))
            {
                d = (T)(object)Marshal.GetDelegateForFunctionPointer(f, typeof(T));
                cache[f] = d;
            }
            return d;
        }
    }

    static class Native
    {
        [DllImport("kernel32", CharSet = CharSet.Ansi, ExactSpelling = true)]
        public static extern IntPtr GetProcAddress(IntPtr module, string name);
        [DllImport("kernel32", CharSet = CharSet.Unicode)]
        public static extern IntPtr OpenFileMappingW(uint access, bool inherit, string name);
        [DllImport("kernel32")]
        public static extern IntPtr MapViewOfFile(IntPtr mapping, uint access, uint high, uint low, UIntPtr size);
    }

    // The constants and dispatch sizes for a w x h picture.
    public static class Geometry
    {
        public const int Constants = 32, Passes = 5, Noise = 128;

        static int Ceil(int a, int b) { return (a + b - 1) / b; }

        public static void Layout(int w, int h, int levels, int dither, int frame, int[] c, int[] gx, int[] gy)
        {
            int wp = Ceil(w, 256) * 256, hp = Ceil(h, 256) * 256, n = 0;
            c[0] = w; c[1] = h; c[2] = wp; c[3] = hp;
            for (int l = 3; l <= 8; l++)
            {
                c[4 + l - 3] = wp >> l;
                c[10 + l - 3] = hp >> l;
                c[16 + l - 3] = n;
                n += (wp >> l) * (hp >> l);
            }
            int xa = wp / 32, xt = wp / 256, xc = Ceil(wp >> 4, 16), xf = Ceil(wp >> 3, 8), xr = Ceil(w, 32);
            c[22] = n; c[23] = xa; c[24] = xt; c[25] = xc; c[26] = xf; c[27] = xr;
            c[28] = levels; c[29] = dither; c[30] = (frame * 37) % Noise; c[31] = (frame * 71) % Noise;
            gx[0] = xa * 3; gy[0] = hp / 32;
            gx[1] = xt * 3; gy[1] = hp / 256;
            gx[2] = xc * 3; gy[2] = Ceil(hp >> 4, 16);
            gx[3] = xf * 3; gy[3] = Ceil(hp >> 3, 8);
            gx[4] = xr; gy[4] = Ceil(h, 32);
        }

        public static void Buffers(int w, int h, out int s1, out int s2)
        {
            int wp = Ceil(w, 256) * 256, hp = Ceil(h, 256) * 256, n = 0;
            for (int l = 3; l <= 8; l++)
                n += (wp >> l) * (hp >> l);
            s1 = 9 * n;
            s2 = 3 * (n + (wp >> 3) * (hp >> 3));
        }
    }

    // What a swapchain's format and colour space call for.
    public struct Mode
    {
        public string Signal;   // "sdr" or "pq"; null when off
        public string Store;    // "unorm" or "scrgb"
        public int Levels;      // highest code of the output (255, 1023)
        public string Label;    // e.g. "8-bit SDR"
        public string Off;      // the reason when off
        public string NoDither; // why "Dither the output" has no effect on this output; null when it has

        public static Mode For(uint format, uint colorSpace, uint samples)
        {
            Mode m = new Mode();
            if (samples > 1)
            {
                m.Off = "Off: the game presents a multisampled picture.";
                return m;
            }
            switch (format)
            {
                case R.Rgba8:
                case R.Bgra8:
                    if (colorSpace == R.CsSrgb)
                    {
                        m.Signal = "sdr"; m.Store = "unorm"; m.Levels = 255; m.Label = "8-bit SDR";
                    }
                    else
                        m.Off = OffColourSpace(colorSpace);
                    break;
                case R.Rgb10a2:
                    if (colorSpace == R.CsHdr10)
                    {
                        m.Signal = "pq"; m.Store = "unorm"; m.Levels = 1023; m.Label = "10-bit HDR10";
                    }
                    else if (colorSpace == R.CsSrgb)
                    {
                        m.Signal = "sdr"; m.Store = "unorm"; m.Levels = 1023; m.Label = "10-bit SDR";
                    }
                    else
                        m.Off = OffColourSpace(colorSpace);
                    break;
                case R.Rgba16f:
                    // scRGB, or none set (ReShade then reports sRGB; Windows reads FP16 as scRGB)
                    if (colorSpace == R.CsScrgb || colorSpace == R.CsSrgb)
                    {
                        m.Signal = "pq"; m.Store = "scrgb"; m.Levels = 0; m.Label = "scRGB HDR";
                        m.NoDither = "Dithering does not apply to scRGB output.";
                    }
                    else
                        m.Off = OffColourSpace(colorSpace);
                    break;
                case R.Rgba8Srgb:
                case R.Bgra8Srgb:
                case R.Bgrx8Srgb:
                    m.Off = "Off: the game presents an sRGB-typed picture, which is not supported yet.";
                    break;
                case R.R11g11b10f:
                    m.Off = "Off: the game presents an R11G11B10 float picture, which is not supported.";
                    break;
                default:
                    m.Off = "Off: the game presents a picture format that is not supported (DXGI format " + format + ").";
                    break;
            }
            return m;
        }

        // ReShade reports DXGI's BT.2020 gamma-2.2 colour space as HLG (hdr10_hlg) and every other
        // colour space it does not name as unknown.
        static string OffColourSpace(uint colorSpace)
        {
            return colorSpace == R.CsHlg
                ? "Off: the game presents BT.2020 with a 2.2 gamma (or HLG), which is not supported."
                : "Off: the game presents a colour space that is not supported (ReShade colour space " + colorSpace + ").";
        }
    }

    sealed class DeviceState
    {
        public IntPtr Device;
        public ulong Layout;
        public ulong Noise, NoiseView;
        public readonly Dictionary<string, ulong> Pipelines = new Dictionary<string, ulong>();
        public readonly Dictionary<uint, bool> Writable = new Dictionary<uint, bool>();
        public ulong Frequency;             // the timestamp clock of the queue that presents
    }

    // Direct3D 11 keeps bindings across Present, so the game's must be the same after Deband's work.
    // Deband's commands set the compute shader (without class instances), compute views and UAVs 0-2
    // and compute constant buffer 0: these, the shader's class instances with it, are saved before
    // and restored after. ReShade 6.8.0's barrier unbinds no other binding: measured in the test
    // program with every stage's views, a compute UAV above Deband's and the constant buffer
    // (tests/test_reshade_addon_gpu.py), and without the restore only Deband's own slots differ.
    internal sealed unsafe class D3D11Bindings
    {
        public const int Views = 3;                 // the layout's views of each kind (Addon.Device)
        const int Instances = 256;                  // above D3D11_SHADER_MAX_INTERFACES
        readonly IntPtr[] srv = new IntPtr[Views], uav = new IntPtr[Views], inst = new IntPtr[Instances];
        readonly uint[] keepCounts = { 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF };
        IntPtr shader, cb;
        uint instances;

        public void Save(IntPtr ctx)
        {
            fixed (IntPtr* s = srv, u = uav, ci = inst)
            fixed (IntPtr* sh = &shader, c = &cb)
            fixed (uint* n = &instances)
            {
                instances = Instances;
                Vt<FnCsGetShader>.At(ctx, S.CsGetShader)(ctx, sh, ci, n);
                Vt<FnCsViews>.At(ctx, S.CsGetSrv)(ctx, 0, Views, s);
                Vt<FnCsViews>.At(ctx, S.CsGetUav)(ctx, 0, Views, u);
                Vt<FnCsViews>.At(ctx, S.CsGetCb)(ctx, 0, 1, c);
            }
        }

        public void Restore(IntPtr ctx)
        {
            fixed (IntPtr* s = srv, u = uav, ci = inst)
            fixed (IntPtr* c = &cb)
            fixed (uint* keep = keepCounts)
            {
                Vt<FnCsSetShader>.At(ctx, S.CsSetShader)(ctx, shader, (IntPtr)ci, instances);
                Vt<FnCsViews>.At(ctx, S.CsSetSrv)(ctx, 0, Views, s);
                Vt<FnCsSetUav>.At(ctx, S.CsSetUav)(ctx, 0, Views, u, keep);
                Vt<FnCsViews>.At(ctx, S.CsSetCb)(ctx, 0, 1, c);
            }
            Release(srv, Views);
            Release(uav, Views);
            Release(inst, (int)instances);
            shader = Release(shader);
            cb = Release(cb);
            instances = 0;
        }

        static void Release(IntPtr[] a, int n)
        {
            for (int i = 0; i < n; i++)
                a[i] = Release(a[i]);
        }

        static IntPtr Release(IntPtr p)
        {
            if (p != IntPtr.Zero)
                Vt<FnRelease>.At(p, 2)(p);
            return IntPtr.Zero;
        }
    }

    sealed class Chain
    {
        public uint Width, Height, Format;
        public Mode Mode;
        public ulong A, ASrv, B, BUav, C3, CSrv, CUav, S1, S1Uav, S2, S2Uav, Queries;
        public IntPtr[] Disjoint;           // Direct3D 11: a TIMESTAMP_DISJOINT query per ring slot
        public int Frame;
        public ulong[] Pipes = new ulong[6];
        public string Key;
    }

    public static unsafe class Addon
    {
        static IntPtr module, reshade, imgui;
        static FnLog log;
        static FnGetConfig getConfig;
        static FnSetConfig setConfig;
        static FnUnregisterAddon unregister;
        // ReShadeUnregisterAddon finds each callback's add-on by the callback's address, which for a
        // .NET delegate lies outside this module: every callback is unregistered by module first.
        static readonly List<KeyValuePair<uint, IntPtr>> events = new List<KeyValuePair<uint, IntPtr>>();
        static IntPtr overlay;
        static readonly List<Delegate> keep = new List<Delegate>();
        static readonly Dictionary<IntPtr, DeviceState> devices = new Dictionary<IntPtr, DeviceState>();
        static readonly Dictionary<IntPtr, Chain> chains = new Dictionary<IntPtr, Chain>();
        static readonly Dictionary<string, byte[]> shaders = new Dictionary<string, byte[]>();
        static readonly Dictionary<string, IntPtr> text = new Dictionary<string, IntPtr>();

        // Settings (ReShade.ini, section [DEBAND]).
        static byte enabled = 1, dither = 1;
        static int preset;
        static readonly string[] Presets = { "quality", "compressed" };
        static readonly string[] PresetLabels = { "Detail-preserving", "Compressed video" };
        // The shader keys' stems per signal and preset ("sdr-quality"), made once, not per frame.
        static readonly string[] SdrKeys = Array.ConvertAll(Presets, x => "sdr-" + x),
            PqKeys = Array.ConvertAll(Presets, x => "pq-" + x);

        // State shown in the overlay.
        internal sealed class Shown
        {
            public string Status = "Waiting for the first frame.";
            public string NoDither;         // the output's Mode.NoDither
            public double GpuMs, CpuMs;
            public long GpuFrames;
        }
        // What each swapchain's overlay shows, by its window (a swapchain and its effect runtime
        // both report it: get_hwnd); `shown` is the one presenting now.
        static readonly Dictionary<IntPtr, Shown> shownBy = new Dictionary<IntPtr, Shown>();
        static Shown shown = new Shown();
        // Per swapchain (a game may present two): the last status logged and the "On" line, so the
        // log gets a line when a swapchain's status changes, not every frame.
        static IntPtr current;
        static readonly Dictionary<IntPtr, string> logged = new Dictionary<IntPtr, string>();
        static readonly Dictionary<IntPtr, KeyValuePair<long, string>> onText = new Dictionary<IntPtr, KeyValuePair<long, string>>();
        static string prepareOff;
        // Set by an internal error: Deband stays off until ReShade loads the add-on again, and every
        // window's overlay shows this text.
        static string failure;
        internal const string Failure = "Off: an internal error stopped Deband (see ReShade's log).";

        // Measurement interface for the test program only (LUXACRIS_DEBAND_PROBE names a mapping).
        static int* probe;
        // LUXACRIS_DEBAND_TRACE=1: each step of the first frames goes to ReShade's log (diagnostics).
        static bool trace;
        static int traced;

        // A caller that builds a step's text checks Tracing first: nothing is built per frame when
        // tracing is off.
        static bool Tracing
        {
            get { return trace && traced < 4; }
        }

        static void Trace(string step)
        {
            if (Tracing)
                Log(3, "trace: " + step);
        }

        static readonly int[] consts = new int[Geometry.Constants];
        static readonly int[] gx = new int[Geometry.Passes], gy = new int[Geometry.Passes];
        static readonly D3D11Bindings bindings = new D3D11Bindings();
        const int Ring = 8;

        public static bool Init(IntPtr addonModule, IntPtr reshadeModule)
        {
            // The assembly stays loaded when ReShade unloads the add-on: a new load starts afresh.
            lock (gate)
            {
                failure = null;
                prepareOff = null;
                traced = 0;
                shownBy.Clear();
                logged.Clear();
                onText.Clear();
                shown = new Shown();
            }
            module = addonModule;
            reshade = reshadeModule;
            FnRegisterAddon register = Export<FnRegisterAddon>("ReShadeRegisterAddon");
            if (register == null || !register(module, R.ApiVersion))
                return false;
            unregister = Export<FnUnregisterAddon>("ReShadeUnregisterAddon");
            log = Export<FnLog>("ReShadeLogMessage");
            getConfig = Export<FnGetConfig>("ReShadeGetConfigValue");
            setConfig = Export<FnSetConfig>("ReShadeSetConfigValue");
            FnGetImGui getImGui = Export<FnGetImGui>("ReShadeGetImGuiFunctionTable");
            ImGuiTable = getImGui != null ? getImGui(R.ImGuiVersion) : IntPtr.Zero;

            try
            {
                LoadShaders();
                LoadSettings();
                OpenProbe();
                trace = Environment.GetEnvironmentVariable("LUXACRIS_DEBAND_TRACE") == "1";

                FnRegisterEvent ev = Export<FnRegisterEvent>("ReShadeRegisterEventForAddon");
                if (ev == null)
                    throw new InvalidOperationException("ReShade does not export ReShadeRegisterEventForAddon.");
                Listen(ev, R.EvPresent, Keep(new CbPresent(OnPresent)));
                Listen(ev, R.EvDestroySwapchain, Keep(new CbSwapchain(OnDestroySwapchain)));
                Listen(ev, R.EvDestroyDevice, Keep(new CbDevice(OnDestroyDevice)));
            }
            catch (Exception e)
            {
                lock (gate)
                    Fail(e);
            }
            FnRegisterOverlay ov = Export<FnRegisterOverlay>("ReShadeRegisterOverlayForAddon");
            if (imgui != IntPtr.Zero && ov != null)
            {
                overlay = Keep(new CbOverlay(OnOverlay));
                ov(module, IntPtr.Zero, overlay);
            }
            else
                Log(2, "No overlay: this ReShade does not offer Dear ImGui " + R.ImGuiVersion + " to add-ons. "
                       + "The settings are in ReShade.ini, section [DEBAND], and the status is in this log.");
            Log(3, "Deband " + Version + " loaded: " + (shaders.Count - (shaders.ContainsKey("noise") ? 1 : 0)) + " shaders.");
            return true;
        }

        static void Listen(FnRegisterEvent ev, uint id, IntPtr callback)
        {
            ev(module, id, callback);
            events.Add(new KeyValuePair<uint, IntPtr>(id, callback));
        }

        public static void Uninit(IntPtr addonModule, IntPtr reshadeModule)
        {
            FnRegisterEvent off = Export<FnRegisterEvent>("ReShadeUnregisterEventForAddon");
            if (off != null)
                for (int i = events.Count - 1; i >= 0; i--)
                    off(module, events[i].Key, events[i].Value);
            events.Clear();
            FnRegisterOverlay offOverlay = Export<FnRegisterOverlay>("ReShadeUnregisterOverlayForAddon");
            if (offOverlay != null && overlay != IntPtr.Zero)
                offOverlay(module, IntPtr.Zero, overlay);
            overlay = IntPtr.Zero;
            if (unregister != null)
                unregister(module);
            unregister = null;
            log = null;
        }

        public static string Version
        {
            get { return typeof(Addon).Assembly.GetName().Version.ToString(3); }
        }

        static T Export<T>(string name) where T : class
        {
            IntPtr p = Native.GetProcAddress(reshade, name);
            return p == IntPtr.Zero ? null : (T)(object)Marshal.GetDelegateForFunctionPointer(p, typeof(T));
        }

        static IntPtr Keep(Delegate d)
        {
            keep.Add(d);
            return Marshal.GetFunctionPointerForDelegate(d);
        }

        static IntPtr Text(string s)
        {
            IntPtr p;
            if (!text.TryGetValue(s, out p))
            {
                byte[] b = Encoding.UTF8.GetBytes(s + "\0");
                p = Marshal.AllocHGlobal(b.Length);
                Marshal.Copy(b, 0, p, b.Length);
                text[s] = p;
            }
            return p;
        }

        static void Log(int level, string message)
        {
            if (log == null)
                return;
            IntPtr p = Marshal.StringToHGlobalAnsi(message);
            log(module, level, p);
            Marshal.FreeHGlobal(p);
        }

        static void LoadShaders()
        {
            Assembly a = typeof(Addon).Assembly;
            foreach (string name in a.GetManifestResourceNames())
            {
                if (!name.StartsWith("s/"))
                    continue;
                using (Stream s = a.GetManifestResourceStream(name))
                {
                    byte[] b = new byte[s.Length];
                    s.Read(b, 0, b.Length);
                    shaders[name.Substring(2)] = b;
                }
            }
        }

        static string Config(string key)
        {
            if (getConfig == null)
                return null;
            byte* buf = stackalloc byte[64];
            UIntPtr size = new UIntPtr(64);
            if (!getConfig(module, IntPtr.Zero, Text("DEBAND"), Text(key), buf, &size))
                return null;
            int n = 0;
            while (n < 63 && buf[n] != 0)
                n++;
            byte[] b = new byte[n];
            Marshal.Copy((IntPtr)buf, b, 0, n);
            return Encoding.UTF8.GetString(b);
        }

        static void SetConfig(string key, string value)
        {
            if (setConfig != null)
                setConfig(module, IntPtr.Zero, Text("DEBAND"), Text(key), Text(value));
        }

        static void LoadSettings()
        {
            string v = Config("Enabled");
            if (v != null) enabled = (byte)(v == "0" ? 0 : 1);
            v = Config("Dither");
            if (v != null) dither = (byte)(v == "0" ? 0 : 1);
            v = Config("Preset");
            if (v != null) preset = Array.IndexOf(Presets, v) < 0 ? 0 : Array.IndexOf(Presets, v);
        }

        static void SaveSettings()
        {
            SetConfig("Enabled", enabled != 0 ? "1" : "0");
            SetConfig("Dither", dither != 0 ? "1" : "0");
            SetConfig("Preset", Presets[preset]);
        }

        // ------------------------------------------------------------------ probe (tests only)
        // int32 [0] on/off override (-1 settings), [1] preset override, [2] dither override,
        // [4..5] frames processed, [6] status code, [7] mode, [8..9] last GPU ns, [10..11] last CPU ns,
        // [12..13] GPU ns sum, [14..15] GPU samples, [16..17] CPU ns sum, [18..19] pipeline-creation ns,
        // [20] the last frame's number (its dither offset).

        static void OpenProbe()
        {
            string name = Environment.GetEnvironmentVariable("LUXACRIS_DEBAND_PROBE");
            if (string.IsNullOrEmpty(name))
                return;
            IntPtr h = Native.OpenFileMappingW(0x6, false, name);
            if (h == IntPtr.Zero)
                return;
            probe = (int*)Native.MapViewOfFile(h, 0x6, 0, 0, new UIntPtr(256));
        }

        static void ProbeStatus(int code, int mode)
        {
            if (probe == null)
                return;
            probe[6] = code;
            probe[7] = mode;
        }

        static void Add64(int at, long v)
        {
            if (probe != null)
                *(long*)(probe + at) += v;
        }

        static void Set64(int at, long v)
        {
            if (probe != null)
                *(long*)(probe + at) = v;
        }

        // ------------------------------------------------------------------ events

        // The callbacks share the tables above; a game may present two swapchains on two threads.
        static readonly object gate = new object();

        static void OnPresent(IntPtr queue, IntPtr swapchain, IntPtr a, IntPtr b, uint n, IntPtr c)
        {
            lock (gate)
            {
                try
                {
                    Present(queue, swapchain, Vt<FnPtr>.At(swapchain, S.GetHwnd)(swapchain), frame);
                }
                catch (Exception e)
                {
                    Fail(e);
                }
            }
        }

        internal delegate void FrameFn(IntPtr queue, IntPtr swapchain);
        static readonly FrameFn frame = Frame;

        // One present of a swapchain, whose window is `window`: its overlay state, then the frame
        // (the tests give their own `run`). Called under the gate.
        internal static void Present(IntPtr queue, IntPtr swapchain, IntPtr window, FrameFn run)
        {
            current = swapchain;
            shown = ShownFor(window, true);
            if (failure != null)
                return;
            try
            {
                run(queue, swapchain);
            }
            catch (Exception e)
            {
                Fail(e);
            }
        }

        // What a window's overlay shows; after an internal error, that error for every window, also
        // one whose swapchain was made after it (a resize, a second swapchain).
        internal static Shown ShownFor(IntPtr window, bool keep)
        {
            Shown v;
            if (!shownBy.TryGetValue(window, out v))
            {
                v = new Shown();
                if (keep)
                    shownBy[window] = v;
            }
            if (failure != null)
            {
                v.Status = failure;
                v.NoDither = null;
            }
            return v;
        }

        internal static void Fail(Exception e)
        {
            failure = Failure;
            SetStatus(Failure, 6, 0);
            Log(1, e.ToString());
        }

        // A swapchain that goes: what was kept for it and its window.
        internal static void Forget(IntPtr swapchain, IntPtr window)
        {
            logged.Remove(swapchain);
            onText.Remove(swapchain);
            shownBy.Remove(window);
        }

        static void OnDestroySwapchain(IntPtr swapchain, bool resize)
        {
            lock (gate)
            {
                try
                {
                    Forget(swapchain, Vt<FnPtr>.At(swapchain, S.GetHwnd)(swapchain));
                    Chain c;
                    if (chains.TryGetValue(swapchain, out c))
                    {
                        IntPtr dev = Vt<FnPtr>.At(swapchain, S.GetDevice)(swapchain);
                        Free(dev, c);
                        chains.Remove(swapchain);
                    }
                }
                catch (Exception e)
                {
                    Log(1, e.ToString());
                }
            }
        }

        static void OnDestroyDevice(IntPtr device)
        {
            lock (gate)
                DestroyDevice(device);
        }

        static void DestroyDevice(IntPtr device)
        {
            try
            {
                DeviceState d;
                if (!devices.TryGetValue(device, out d))
                    return;
                FnVoidU64 destroyPipe = Vt<FnVoidU64>.At(device, S.DevDestroyPipeline);
                foreach (ulong p in d.Pipelines.Values)
                    if (p != 0) destroyPipe(device, p);
                if (d.Layout != 0) Vt<FnVoidU64>.At(device, S.DevDestroyLayout)(device, d.Layout);
                if (d.NoiseView != 0) Vt<FnVoidU64>.At(device, S.DevDestroyView)(device, d.NoiseView);
                if (d.Noise != 0) Vt<FnVoidU64>.At(device, S.DevDestroyResource)(device, d.Noise);
                devices.Remove(device);
            }
            catch (Exception e)
            {
                Log(1, e.ToString());
            }
        }

        static void SetStatus(string s, int code, int mode)
        {
            shown.Status = s;
            ProbeStatus(code, mode);
            string last;
            if (!logged.TryGetValue(current, out last) || last != s)
            {
                logged[current] = s;
                Log(3, s);
            }
        }

        static bool On()
        {
            if (probe != null && probe[0] >= 0)
                return probe[0] != 0;
            return enabled != 0;
        }

        static int Preset()
        {
            if (probe != null && probe[1] >= 0)
                return probe[1] == 0 ? 0 : 1;
            return preset;
        }

        static bool Dither()
        {
            if (probe != null && probe[2] >= 0)
                return probe[2] != 0;
            return dither != 0;
        }

        // ReShade's device_api values (Direct3D 11 and 12 are R.D3D11 and R.D3D12).
        internal static string ApiName(uint api)
        {
            switch (api)
            {
                case 0x9000: return "Direct3D 9";
                case 0xa000: return "Direct3D 10";
                case 0x10000: return "OpenGL";
                case 0x20000: return "Vulkan";
                default: return "another graphics API";
            }
        }

        static void Frame(IntPtr queue, IntPtr swapchain)
        {
            long t0 = Stopwatch.GetTimestamp();
            IntPtr dev = Vt<FnPtr>.At(swapchain, S.GetDevice)(swapchain);
            uint api = Vt<FnU32>.At(dev, S.DevGetApi)(dev);
            shown.NoDither = null;
            if (!On())
            {
                SetStatus("Off.", 1, 0);
                return;
            }
            if (api != R.D3D11 && api != R.D3D12)
            {
                SetStatus("Off: Deband for ReShade works with Direct3D 11 and 12; this game uses " + ApiName(api) + ".", 2, 0);
                return;
            }
            if (Tracing)
                Trace("api " + api);
            uint index = Vt<FnU32>.At(swapchain, S.ScCurrentIndex)(swapchain);
            ulong back = 0;
            Vt<FnHandleU32>.At(swapchain, S.ScBackBuffer)(swapchain, &back, index);
            ResourceDesc desc;
            Vt<FnGetDesc>.At(dev, S.DevGetResourceDesc)(dev, &desc, back);
            uint cs = Vt<FnU32>.At(swapchain, S.ScColorSpace)(swapchain);
            if (Tracing)
                Trace("back buffer " + index + ": " + desc.Width + "x" + desc.Height + " format " + desc.Format + " colour space " + cs);
            Mode mode = Mode.For(desc.Format, cs, desc.Samples);
            shown.NoDither = mode.NoDither;
            if (mode.Off != null)
            {
                SetStatus(mode.Off, 3, 0);
                return;
            }
            if (mode.Levels == 255 && !Dither())
            {
                // Measured: written back to 8 bits without dithering, the bands stay (largest step
                // 0.85-1.0 code against 1.0), so Deband would cost time for nothing.
                SetStatus("Off: on 8-bit output Deband needs \"Dither the output\"; without it the bands stay.", 10, 0);
                return;
            }
            if (desc.Width < 64 || desc.Height < 64)
            {
                SetStatus("Off: the picture is smaller than 64 x 64.", 9, 0);
                return;
            }
            Trace("device");
            DeviceState ds = Device(dev);
            if (ds == null)
            {
                SetStatus("Off: Deband could not prepare its shaders on this GPU (see ReShade's log).", 8, 0);
                return;
            }
            bool writable;
            if (!ds.Writable.TryGetValue(desc.Format, out writable))
            {
                writable = Vt<FnCheckFormat>.At(dev, S.DevCheckFormat)(dev, desc.Format, R.UsUav);
                ds.Writable[desc.Format] = writable;
            }
            if (!writable)
            {
                SetStatus("Off: this GPU cannot write the game's picture format from a compute shader.", 5, 0);
                return;
            }
            Trace("prepare");
            int p = Preset();
            prepareOff = null;
            Chain c = Prepare(dev, ds, swapchain, desc, mode, p);
            if (c == null)
            {
                SetStatus(prepareOff ?? "Off: Deband could not create its buffers (see ReShade's log).", 8, 0);
                return;
            }

            Trace("command list");
            IntPtr cmd = Vt<FnPtr>.At(queue, S.QueueImmediate)(queue);
            if (ds.Frequency == 0)
                ds.Frequency = Vt<FnU64>.At(queue, S.QueueFrequency)(queue);
            bool d3d11 = api == R.D3D11;
            IntPtr ctx = d3d11 ? (IntPtr)(long)Vt<FnU64>.At(cmd, S.GetNative)(cmd) : IntPtr.Zero;
            if (d3d11 && c.Disjoint == null)
                c.Disjoint = DisjointQueries((IntPtr)(long)Vt<FnU64>.At(dev, S.GetNative)(dev));
            Trace("times");
            ReadTimes(dev, ds, c, ctx);
            if (d3d11)
                bindings.Save(ctx);
            try
            {
                if (Tracing)
                    Trace("record " + (long)cmd);
                Record(cmd, ds, c, back, mode, Dither(), ctx);
                Trace("recorded");
                traced++;
            }
            finally
            {
                if (d3d11)
                    bindings.Restore(ctx);
            }
            if (probe != null)
                probe[20] = c.Frame;
            c.Frame++;

            long cpu = (Stopwatch.GetTimestamp() - t0) * 1000000000L / Stopwatch.Frequency;
            shown.CpuMs = shown.CpuMs == 0 ? cpu / 1e6 : shown.CpuMs * 0.98 + cpu / 1e6 * 0.02;
            Add64(4, 1);
            Set64(10, cpu);
            Add64(16, cpu);
            long onKey = ((long)desc.Width << 40) | ((long)desc.Height << 16) | ((long)(uint)ModeCode(mode) << 1) | (long)(uint)p;
            KeyValuePair<long, string> on;
            if (!onText.TryGetValue(swapchain, out on) || on.Key != onKey)
            {
                on = new KeyValuePair<long, string>(onKey,
                    "On: " + desc.Width + " x " + desc.Height + ", " + mode.Label + ", " + PresetLabels[p] + ".");
                onText[swapchain] = on;
            }
            SetStatus(on.Value, 0, ModeCode(mode));
        }

        static int ModeCode(Mode m)
        {
            return (m.Signal == "pq" ? 2 : 1) | (m.Store == "scrgb" ? 4 : 0) | (m.Levels << 8);
        }

        static DeviceState Device(IntPtr dev)
        {
            DeviceState d;
            if (devices.TryGetValue(dev, out d))
                return d.Layout == 0 ? null : d;
            d = new DeviceState();
            d.Device = dev;
            devices[dev] = d;
            byte[] noise;
            if (!shaders.TryGetValue("noise", out noise) || noise.Length != Geometry.Noise * Geometry.Noise * 2)
            {
                Log(1, "The dither texture is missing from the add-on.");
                return null;
            }

            LayoutParam* lp = stackalloc LayoutParam[3];
            for (int i = 0; i < 3; i++)
            {
                lp[i] = new LayoutParam();
                lp[i].Visibility = R.StageCompute;
            }
            lp[0].Type = R.ParamPushConstants;
            lp[0].Count = Geometry.Constants;
            lp[1].Type = R.ParamPushDescriptors;
            lp[1].Count = D3D11Bindings.Views; lp[1].ArraySize = 1; lp[1].DescriptorType = R.DescSrv;
            lp[2].Type = R.ParamPushDescriptors;
            lp[2].Count = D3D11Bindings.Views; lp[2].ArraySize = 1; lp[2].DescriptorType = R.DescUav;
            ulong layout;
            if (!Vt<FnCreateLayout>.At(dev, S.DevCreateLayout)(dev, 3, lp, &layout))
            {
                Log(1, "Could not create the pipeline layout.");
                return null;
            }

            ResourceDesc nd = Tex(Geometry.Noise, Geometry.Noise, R.R16, R.UsShader);
            GCHandle h = GCHandle.Alloc(noise, GCHandleType.Pinned);
            SubresourceData init = new SubresourceData();
            init.Data = h.AddrOfPinnedObject();
            init.RowPitch = Geometry.Noise * 2;
            init.SlicePitch = (uint)noise.Length;
            ulong tex = 0, view = 0;
            bool ok = Vt<FnCreateResource>.At(dev, S.DevCreateResource)(dev, &nd, &init, R.UsShader, &tex, IntPtr.Zero);
            h.Free();
            if (ok)
                ok = View(dev, tex, R.UsShader, R.R16, &view);
            if (!ok)
            {
                Log(1, "Could not create the dither texture.");
                if (tex != 0)
                    Vt<FnVoidU64>.At(dev, S.DevDestroyResource)(dev, tex);
                Vt<FnVoidU64>.At(dev, S.DevDestroyLayout)(dev, layout);
                return null;
            }
            d.Layout = layout;
            d.Noise = tex;
            d.NoiseView = view;
            return d;
        }

        static ulong Pipeline(DeviceState d, string key)
        {
            ulong p;
            if (d.Pipelines.TryGetValue(key, out p))
                return p;
            byte[] code;
            if (!shaders.TryGetValue(key, out code))
                throw new InvalidOperationException("missing shader " + key);
            long t0 = Stopwatch.GetTimestamp();
            GCHandle h = GCHandle.Alloc(code, GCHandleType.Pinned);
            ShaderDesc sd = new ShaderDesc();
            sd.Code = h.AddrOfPinnedObject();
            sd.CodeSize = new UIntPtr((uint)code.Length);
            Subobject so = new Subobject();
            so.Type = R.SubobjectCompute;
            so.Count = 1;
            so.Data = (IntPtr)(&sd);
            bool ok = Vt<FnCreatePipeline>.At(d.Device, S.DevCreatePipeline)(d.Device, d.Layout, 1, &so, &p);
            h.Free();
            long ns = (Stopwatch.GetTimestamp() - t0) * 1000000000L / Stopwatch.Frequency;
            Add64(18, ns);
            if (!ok)
            {
                Log(1, "Could not create pipeline " + key + ".");
                p = 0;
            }
            d.Pipelines[key] = p;
            return p;
        }

        static ResourceDesc Tex(uint w, uint h, uint format, uint usage)
        {
            ResourceDesc r = new ResourceDesc();
            r.Type = R.Texture2D;
            r.Width = w;
            r.Height = h;
            r.Layers = 1;
            r.Levels = 1;
            r.Format = format;
            r.Samples = 1;
            r.Heap = R.HeapDefault;
            r.Usage = usage;
            return r;
        }

        static bool View(IntPtr dev, ulong res, uint usage, uint format, ulong* view)
        {
            ViewDesc v = new ViewDesc();
            v.Type = R.ViewTexture2D;
            v.Format = format;
            v.FirstLevel = 0;
            v.LevelCount = 1;
            v.FirstLayer = 0;
            v.LayerCount = 1;
            return Vt<FnCreateView>.At(dev, S.DevCreateView)(dev, res, usage, &v, view);
        }

        static ulong NewTexture(IntPtr dev, uint w, uint h, uint format, uint usage, uint state)
        {
            ResourceDesc r = Tex(w, h, format, usage);
            ulong res = 0;
            return Vt<FnCreateResource>.At(dev, S.DevCreateResource)(dev, &r, null, state, &res, IntPtr.Zero) ? res : 0;
        }

        static ulong NewView(IntPtr dev, ulong res, uint usage, uint format)
        {
            ulong v = 0;
            return View(dev, res, usage, format, &v) ? v : 0;
        }

        static bool Structured(IntPtr dev, int count, out ulong res, out ulong uav)
        {
            ResourceDesc r = new ResourceDesc();
            r.Type = R.Buffer;
            r.Size = (ulong)count * 16;
            r.Stride = 16;
            r.Heap = R.HeapDefault;
            r.Usage = R.UsUav;
            ulong b = 0, u = 0;
            res = uav = 0;
            if (!Vt<FnCreateResource>.At(dev, S.DevCreateResource)(dev, &r, null, R.UsUav, &b, IntPtr.Zero))
                return false;
            res = b;
            ViewDesc v = new ViewDesc();
            v.Type = R.ViewBuffer;
            v.Format = 0;
            v.Offset = 0;
            v.Count = (uint)count;
            v.Stride = 16;
            if (!Vt<FnCreateView>.At(dev, S.DevCreateView)(dev, b, R.UsUav, &v, &u))
                return false;
            uav = u;
            return true;
        }

        static Chain Prepare(IntPtr dev, DeviceState ds, IntPtr swapchain, ResourceDesc desc, Mode mode, int p)
        {
            Chain c;
            chains.TryGetValue(swapchain, out c);
            string key = (mode.Signal == "pq" ? PqKeys : SdrKeys)[p];
            if (c != null && (c.Width != desc.Width || c.Height != desc.Height || c.Format != desc.Format
                              || c.Mode.Store != mode.Store))
            {
                Free(dev, c);
                chains.Remove(swapchain);
                c = null;
            }
            if (c == null)
            {
                c = new Chain();
                c.Width = desc.Width;
                c.Height = desc.Height;
                c.Format = desc.Format;
                c.Mode = mode;
                chains[swapchain] = c;
                c.A = NewTexture(dev, c.Width, c.Height, c.Format, R.UsCopyDest | R.UsShader, R.UsShader);
                c.ASrv = c.A != 0 ? NewView(dev, c.A, R.UsShader, c.Format) : 0;
                c.B = c.ASrv != 0 ? NewTexture(dev, c.Width, c.Height, c.Format, R.UsUav | R.UsCopySource, R.UsUav) : 0;
                c.BUav = c.B != 0 ? NewView(dev, c.B, R.UsUav, c.Format) : 0;
                bool ok = c.BUav != 0;
                int s1, s2;
                Geometry.Buffers((int)c.Width, (int)c.Height, out s1, out s2);
                ok = ok && Structured(dev, s1, out c.S1, out c.S1Uav) && Structured(dev, s2, out c.S2, out c.S2Uav);
                if (ok && mode.Store == "scrgb")
                {
                    c.C3 = NewTexture(dev, c.Width, c.Height, R.Rgba16, R.UsShader | R.UsUav, R.UsUav);
                    c.CSrv = c.C3 != 0 ? NewView(dev, c.C3, R.UsShader, R.Rgba16) : 0;
                    c.CUav = c.CSrv != 0 ? NewView(dev, c.C3, R.UsUav, R.Rgba16) : 0;
                    ok = c.CUav != 0;
                }
                ulong q = 0;
                if (ok)
                    ok = Vt<FnCreateQueryHeap>.At(dev, S.DevCreateQueryHeap)(dev, R.QueryTimestamp, 3 * Ring, &q);
                c.Queries = q;
                if (!ok)
                {
                    Log(1, "Could not create the buffers for " + c.Width + " x " + c.Height + ".");
                    Free(dev, c);
                    chains.Remove(swapchain);
                    return null;
                }
            }
            c.Mode = mode;
            if (c.Key != key)
            {
                for (int i = 0; i < 4; i++)
                    c.Pipes[i] = Pipeline(ds, key + "-" + i);
                c.Pipes[4] = Pipeline(ds, key + "-" + mode.Store);
                c.Pipes[5] = mode.Store == "scrgb" ? Pipeline(ds, "pre") : 0;
                bool all = true;
                for (int i = 0; i < 5; i++)
                    all = all && c.Pipes[i] != 0;
                if (!all || mode.Store == "scrgb" && c.Pipes[5] == 0)
                {
                    prepareOff = "Off: Deband could not create its shader pipelines on this GPU (see ReShade's log).";
                    return null;
                }
                c.Key = key;
            }
            return c;
        }

        static void Free(IntPtr dev, Chain c)
        {
            FnVoidU64 view = Vt<FnVoidU64>.At(dev, S.DevDestroyView);
            FnVoidU64 res = Vt<FnVoidU64>.At(dev, S.DevDestroyResource);
            foreach (ulong v in new ulong[] { c.ASrv, c.BUav, c.CSrv, c.CUav, c.S1Uav, c.S2Uav })
                if (v != 0) view(dev, v);
            foreach (ulong r in new ulong[] { c.A, c.B, c.C3, c.S1, c.S2 })
                if (r != 0) res(dev, r);
            if (c.Queries != 0)
                Vt<FnVoidU64>.At(dev, S.DevDestroyQueryHeap)(dev, c.Queries);
            if (c.Disjoint != null)
                foreach (IntPtr q in c.Disjoint)
                    if (q != IntPtr.Zero)
                        Vt<FnRelease>.At(q, 2)(q);
            c.Disjoint = null;
        }

        static void Barrier(IntPtr cmd, ulong r0, uint b0, uint a0, ulong r1, uint b1, uint a1, ulong r2 = 0, uint b2 = 0, uint a2 = 0)
        {
            ulong* r = stackalloc ulong[3];
            uint* b = stackalloc uint[3];
            uint* a = stackalloc uint[3];
            r[0] = r0; b[0] = b0; a[0] = a0;
            r[1] = r1; b[1] = b1; a[1] = a1;
            r[2] = r2; b[2] = b2; a[2] = a2;
            Vt<FnBarrier>.At(cmd, S.CmdBarrier)(cmd, r2 != 0 ? 3u : (r1 != 0 ? 2u : 1u), r, b, a);
        }

        static void Bind(IntPtr cmd, ulong layout, ulong pipe, ulong t0, ulong t1, ulong t2, ulong u0, ulong u1, ulong u2, int* cb)
        {
            Vt<FnBindPipeline>.At(cmd, S.CmdBindPipeline)(cmd, R.PipelineCompute, pipe);
            Trace("pipeline");
            ulong* views = stackalloc ulong[3];
            DescriptorUpdate u = new DescriptorUpdate();
            u.Count = 3;
            u.Descriptors = (IntPtr)views;
            views[0] = t0; views[1] = t1; views[2] = t2;
            u.Type = R.DescSrv;
            Vt<FnPushDescriptors>.At(cmd, S.CmdPushDescriptors)(cmd, R.StageCompute, layout, 1, &u);
            Trace("srv");
            views[0] = u0; views[1] = u1; views[2] = u2;
            u.Type = R.DescUav;
            Vt<FnPushDescriptors>.At(cmd, S.CmdPushDescriptors)(cmd, R.StageCompute, layout, 2, &u);
            Trace("uav");
            Vt<FnPushConstants>.At(cmd, S.CmdPushConstants)(cmd, R.StageCompute, layout, 0, 0, Geometry.Constants, cb);
        }

        // Direct3D 11 timestamps are valid only inside a TIMESTAMP_DISJOINT query, which ReShade's
        // query heaps do not open. (A first timestamp before the copy in also counted the wait for
        // the back buffer: 5-10 ms per frame at 1440p in the test program, against 0.58 ms for the
        // passes run alone; measured.)
        static IntPtr[] DisjointQueries(IntPtr device)
        {
            IntPtr[] q = new IntPtr[Ring];
            uint* desc = stackalloc uint[2];
            desc[0] = 3;                    // D3D11_QUERY_TIMESTAMP_DISJOINT
            desc[1] = 0;
            for (int i = 0; i < Ring; i++)
            {
                IntPtr p = IntPtr.Zero;
                if (Vt<FnNativeQuery>.At(device, S.D3D11CreateQuery)(device, desc, &p) < 0)
                    p = IntPtr.Zero;
                q[i] = p;
            }
            return q;
        }

        static void Record(IntPtr cmd, DeviceState ds, Chain c, ulong back, Mode mode, bool dither, IntPtr ctx)
        {
            Geometry.Layout((int)c.Width, (int)c.Height, mode.Levels, dither ? 1 : 0, c.Frame, consts, gx, gy);
            FnQuery query = Vt<FnQuery>.At(cmd, S.CmdEndQuery);
            FnDispatch dispatch = Vt<FnDispatch>.At(cmd, S.CmdDispatch);
            FnCopy copy = Vt<FnCopy>.At(cmd, S.CmdCopyResource);
            // Timestamps: after the copy in (the first access to the back buffer, where a driver may
            // wait for the presentation engine), before the copy out, and at the end. The GPU time is
            // (end - first) + (end - second): the passes and the copy out, plus the copy out's time
            // again for the copy in, which moves the same picture the other way.
            uint slot = (uint)(c.Frame % Ring) * 3;
            bool scrgb = mode.Store == "scrgb";
            IntPtr disjoint = c.Disjoint != null ? c.Disjoint[slot / 3] : IntPtr.Zero;
            if (disjoint != IntPtr.Zero)
                Vt<FnAsync>.At(ctx, S.CsBegin)(ctx, disjoint);
            fixed (int* cb = consts)
            {
                Barrier(cmd, back, R.UsPresent, R.UsCopySource, c.A, R.UsShader, R.UsCopyDest);
                Trace("barrier");
                copy(cmd, back, c.A);
                Trace("copy");
                Barrier(cmd, c.A, R.UsCopyDest, R.UsShader, 0, 0, 0);
                query(cmd, c.Queries, R.QueryTimestamp, slot);
                Trace("query");
                ulong t0 = c.ASrv;
                if (scrgb)
                {
                    Bind(cmd, ds.Layout, c.Pipes[5], c.ASrv, c.ASrv, ds.NoiseView, c.CUav, c.S1Uav, c.S2Uav, cb);
                    dispatch(cmd, (c.Width + 7) / 8, (c.Height + 7) / 8, 1);
                    Barrier(cmd, c.C3, R.UsUav, R.UsShader, 0, 0, 0);
                    t0 = c.CSrv;
                }
                for (int i = 0; i < Geometry.Passes; i++)
                {
                    Bind(cmd, ds.Layout, c.Pipes[i], t0, c.ASrv, ds.NoiseView, c.BUav, c.S1Uav, c.S2Uav, cb);
                    if (Tracing)
                        Trace("bound " + i);
                    dispatch(cmd, (uint)gx[i], (uint)gy[i], 1);
                    if (Tracing)
                        Trace("dispatched " + i);
                    if (i < Geometry.Passes - 1)
                        Barrier(cmd, c.S1, R.UsUav, R.UsUav, c.S2, R.UsUav, R.UsUav);
                }
                Barrier(cmd, c.B, R.UsUav, R.UsCopySource, back, R.UsCopySource, R.UsCopyDest);
                query(cmd, c.Queries, R.QueryTimestamp, slot + 1);
                copy(cmd, c.B, back);
                if (scrgb)
                    Barrier(cmd, back, R.UsCopyDest, R.UsPresent, c.B, R.UsCopySource, R.UsUav, c.C3, R.UsShader, R.UsUav);
                else
                    Barrier(cmd, back, R.UsCopyDest, R.UsPresent, c.B, R.UsCopySource, R.UsUav);
                query(cmd, c.Queries, R.QueryTimestamp, slot + 2);
            }
            if (disjoint != IntPtr.Zero)
                Vt<FnAsync>.At(ctx, S.CsEnd)(ctx, disjoint);
        }

        static void ReadTimes(IntPtr dev, DeviceState ds, Chain c, IntPtr ctx)
        {
            if (c.Frame < Ring || ds.Frequency == 0)
                return;
            ulong* t = stackalloc ulong[3];
            uint slot = (uint)(c.Frame % Ring) * 3;      // the oldest frame in the ring
            ulong freq = ds.Frequency;
            if (c.Disjoint != null)
            {
                IntPtr q = c.Disjoint[slot / 3];
                ulong* dj = stackalloc ulong[2];         // D3D11_QUERY_DATA_TIMESTAMP_DISJOINT
                if (q == IntPtr.Zero || Vt<FnGetData>.At(ctx, S.CsGetData)(ctx, q, dj, 16, 1) != 0)
                    return;                              // not ready (DONOTFLUSH) or failed
                if ((dj[1] & 0xFFFFFFFF) != 0 || dj[0] == 0)
                    return;                              // disjoint: the clock changed
                freq = dj[0];
            }
            if (!Vt<FnQueryResults>.At(dev, S.DevQueryResults)(dev, c.Queries, R.QueryTimestamp, slot, 3, t, 8))
                return;
            if (t[1] < t[0] || t[2] < t[1] || t[2] == t[0])
                return;
            long ns = (long)(((t[2] - t[0]) + (t[2] - t[1])) * 1e9 / freq);
            double ms = ns / 1e6;
            shown.GpuMs = shown.GpuFrames == 0 ? ms : shown.GpuMs * 0.98 + ms * 0.02;
            shown.GpuFrames++;
            Set64(8, ns);
            Add64(12, ns);
            Add64(14, 1);
        }

        // ------------------------------------------------------------------ overlay

        static void OnOverlay(IntPtr runtime)
        {
            try
            {
                lock (gate)
                    Overlay(ShownFor(Vt<FnPtr>.At(runtime, S.GetHwnd)(runtime), false));
            }
            catch (Exception e)
            {
                Log(1, e.ToString());
            }
        }

        static T Gui<T>(int index) where T : class
        {
            return (T)(object)Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(imgui, index * IntPtr.Size), typeof(T));
        }

        // ReShade's table (Init), or the tests' own.
        internal static IntPtr ImGuiTable
        {
            set { imgui = value; guiLoaded = false; }
        }

        static bool guiLoaded;
        static GuiTextV guiWrapped, guiDisabledText;
        static GuiCheckbox guiCheckbox;
        static GuiRadio guiRadio;
        static GuiVoid guiSeparator, guiEndDisabled;
        static GuiDisabled guiBeginDisabled;
        static IntPtr formatS = IntPtr.Zero;

        static IntPtr scratch;

        // Text that changes (timings): one reused buffer instead of the cache of fixed strings.
        static void Wrapped(GuiTextV f, string s)
        {
            if (scratch == IntPtr.Zero)
                scratch = Marshal.AllocHGlobal(1024);
            byte[] b = Encoding.UTF8.GetBytes(s);
            int n = Math.Min(b.Length, 1023);
            Marshal.Copy(b, 0, scratch, n);
            Marshal.WriteByte(scratch, n, 0);
            IntPtr* args = stackalloc IntPtr[1];
            args[0] = scratch;
            f(formatS, (IntPtr)args);
        }

        internal static void Overlay(Shown v)
        {
            if (!guiLoaded)
            {
                guiDisabledText = Gui<GuiTextV>(106);
                guiWrapped = Gui<GuiTextV>(107);
                guiCheckbox = Gui<GuiCheckbox>(115);
                guiRadio = Gui<GuiRadio>(118);
                guiSeparator = Gui<GuiVoid>(80);
                guiBeginDisabled = Gui<GuiDisabled>(279);
                guiEndDisabled = Gui<GuiVoid>(280);
                formatS = Text("%s");
                guiLoaded = true;
            }
            bool changed = false;
            byte on = enabled;
            if (guiCheckbox(Text("Deband"), &on))
            {
                enabled = on;
                changed = true;
            }
            guiBeginDisabled(enabled == 0);
            for (int i = 0; i < PresetLabels.Length; i++)
            {
                if (guiRadio(Text(PresetLabels[i]), preset == i) && preset != i)
                {
                    preset = i;
                    changed = true;
                }
            }
            // Shown off and disabled, with the reason, where it has no effect; the setting itself
            // stays for the outputs where it has.
            bool noDither = v.NoDither != null;
            byte dt = noDither ? (byte)0 : dither;
            if (noDither)
                guiBeginDisabled(true);
            if (guiCheckbox(Text("Dither the output"), &dt) && !noDither)
            {
                dither = dt;
                changed = true;
            }
            if (noDither)
            {
                guiEndDisabled();
                Wrapped(guiDisabledText, v.NoDither);
            }
            guiEndDisabled();
            guiSeparator();
            Wrapped(guiWrapped, v.Status);
            if (enabled != 0 && v.GpuFrames > 0 && v.Status.StartsWith("On"))
                Wrapped(guiDisabledText, string.Format("GPU {0:0.00} ms per frame, CPU {1:0.000} ms.", v.GpuMs, v.CpuMs));
            Wrapped(guiDisabledText, "Version " + Version + ". Single-player games only.");
            if (changed)
                SaveSettings();
        }
    }
}
