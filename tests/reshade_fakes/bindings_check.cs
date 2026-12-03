// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
//
// The add-on's Direct3D 11 save and restore (D3D11Bindings in games/reshade/addon.cs) on a WARP
// device (Windows' software rasteriser: no GPU, no window). A game's compute bindings are set in
// Deband's slots and above them, saved, Deband's own are bound as its commands leave them, and the
// game's are restored. Prints "B <binding> kept|lost".

using System;
using System.Runtime.InteropServices;
using LuxAcris.GameDeband;

static unsafe class BindingsCheck
{
    [DllImport("d3d11.dll")]
    static extern int D3D11CreateDevice(IntPtr adapter, int driver, IntPtr software, uint flags, uint* levels,
                                        uint count, uint sdk, out IntPtr device, out uint level, out IntPtr context);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Create3(IntPtr self, void* desc, void* init, out IntPtr obj);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int CreateView(IntPtr self, IntPtr res, void* desc, out IntPtr view);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int CreateShader(IntPtr self, byte* code, UIntPtr size, IntPtr linkage, out IntPtr shader);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void Views(IntPtr self, uint start, uint count, IntPtr* views);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void SetUav(IntPtr self, uint start, uint count, IntPtr* views, uint* counts);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void SetShader(IntPtr self, IntPtr shader, IntPtr inst, uint count);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void GetShader(IntPtr self, IntPtr* shader, IntPtr* inst, uint* count);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate uint Release(IntPtr self);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int CreateLinkage(IntPtr self, out IntPtr linkage);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int GetInstance(IntPtr self,
        [MarshalAs(UnmanagedType.LPStr)] string name, uint index, out IntPtr instance);

    static T V<T>(IntPtr obj, int slot) where T : class
    {
        return (T)(object)Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj), slot * IntPtr.Size), typeof(T));
    }

    const int CsSetSrv = 67, CsGetSrv = 105, CsSetUav = 68, CsSetShader = 69, CsSetCb = 71, CsGetUav = 106, CsGetShader = 107, CsGetCb = 109;

    static IntPtr Texture(IntPtr dev, uint bind)
    {
        uint* d = stackalloc uint[11];
        d[0] = 4; d[1] = 4; d[2] = 1; d[3] = 1; d[4] = 28; d[5] = 1; d[6] = 0; d[7] = 0; d[8] = bind; d[9] = 0; d[10] = 0;
        IntPtr t;
        Check(V<Create3>(dev, 5)(dev, d, null, out t), "texture");
        return t;
    }

    static void Check(int hr, string what)
    {
        if (hr < 0)
            throw new Exception(what + " failed: 0x" + hr.ToString("x8"));
    }

    static void Bind(IntPtr ctx, uint slot, IntPtr view)
    {
        IntPtr* v = stackalloc IntPtr[1];
        v[0] = view;
        V<Views>(ctx, CsSetSrv)(ctx, slot, 1, v);
    }

    static void Uav(IntPtr ctx, uint slot, IntPtr view)
    {
        IntPtr* v = stackalloc IntPtr[1];
        uint* n = stackalloc uint[1];
        v[0] = view; n[0] = 0xFFFFFFFF;
        V<SetUav>(ctx, CsSetUav)(ctx, slot, 1, v, n);
    }

    static void Expect(string name, IntPtr got, IntPtr want)
    {
        Console.WriteLine("B " + name + " " + (got == want ? "kept" : "lost"));
        if (got != IntPtr.Zero)
            V<Release>(got, 2)(got);
    }

    public static void Run(string shaderPath, string linkedPath)
    {
        uint* levels = stackalloc uint[1];
        levels[0] = 0xb000;
        IntPtr dev, ctx;
        uint level;
        Check(D3D11CreateDevice(IntPtr.Zero, 5, IntPtr.Zero, 0, levels, 1, 7, out dev, out level, out ctx), "WARP device");
        IntPtr ta = Texture(dev, 0x8), tb = Texture(dev, 0x80), tc = Texture(dev, 0x8), td = Texture(dev, 0x80),
            te = Texture(dev, 0x80);
        IntPtr srvA, uavB, srvC, uavD, uavE, cb, cs;
        Check(V<CreateView>(dev, 7)(dev, ta, null, out srvA), "srv");
        Check(V<CreateView>(dev, 8)(dev, tb, null, out uavB), "uav");
        Check(V<CreateView>(dev, 7)(dev, tc, null, out srvC), "srv");
        Check(V<CreateView>(dev, 8)(dev, td, null, out uavD), "uav");
        Check(V<CreateView>(dev, 8)(dev, te, null, out uavE), "uav");
        uint* bd = stackalloc uint[6];
        bd[0] = 16; bd[1] = 0; bd[2] = 0x4; bd[3] = 0; bd[4] = 0; bd[5] = 0;
        Check(V<Create3>(dev, 3)(dev, bd, null, out cb), "constant buffer");
        byte[] code = System.IO.File.ReadAllBytes(shaderPath);
        fixed (byte* p = code)
            Check(V<CreateShader>(dev, 18)(dev, p, new UIntPtr((uint)code.Length), IntPtr.Zero, out cs), "compute shader");

        // The game's compute bindings, in Deband's slots and above them.
        Bind(ctx, 0, srvA);
        Bind(ctx, 5, srvA);
        Uav(ctx, 2, uavB);
        Uav(ctx, 5, uavE);
        IntPtr* one = stackalloc IntPtr[1];
        one[0] = cb;
        V<Views>(ctx, CsSetCb)(ctx, 0, 1, one);
        V<SetShader>(ctx, CsSetShader)(ctx, cs, IntPtr.Zero, 0);

        D3D11Bindings saved = new D3D11Bindings();
        saved.Save(ctx);

        // What Deband's commands leave: its views in slots 0-2, constant buffer 0 and the shader changed.
        IntPtr* three = stackalloc IntPtr[3];
        uint* counts = stackalloc uint[3];
        for (int i = 0; i < 3; i++) { three[i] = srvC; counts[i] = 0xFFFFFFFF; }
        V<Views>(ctx, CsSetSrv)(ctx, 0, 3, three);
        three[0] = uavD; three[1] = three[2] = IntPtr.Zero;
        V<SetUav>(ctx, CsSetUav)(ctx, 0, 3, three, counts);
        three[0] = IntPtr.Zero;
        V<Views>(ctx, CsSetCb)(ctx, 0, 1, three);
        V<SetShader>(ctx, CsSetShader)(ctx, IntPtr.Zero, IntPtr.Zero, 0);

        saved.Restore(ctx);

        IntPtr* got = stackalloc IntPtr[1];
        foreach (uint s in new uint[] { 0, 1, 2, 5 })
        {
            V<Views>(ctx, CsGetSrv)(ctx, s, 1, got);
            Expect("CS view " + s, got[0], s == 0 || s == 5 ? srvA : IntPtr.Zero);
        }
        foreach (uint s in new uint[] { 0, 1, 2, 5 })
        {
            V<Views>(ctx, CsGetUav)(ctx, s, 1, got);
            Expect("CS UAV " + s, got[0], s == 2 ? uavB : s == 5 ? uavE : IntPtr.Zero);
        }
        V<Views>(ctx, CsGetCb)(ctx, 0, 1, got);
        Expect("CS constant buffer 0", got[0], cb);
        uint n = 0;
        V<GetShader>(ctx, CsGetShader)(ctx, got, null, &n);
        Expect("CS shader", got[0], cs);

        // A compute shader with a class instance (dynamic linkage): both come back.
        IntPtr link, lcs, inst;
        Check(V<CreateLinkage>(dev, 19)(dev, out link), "class linkage");
        code = System.IO.File.ReadAllBytes(linkedPath);
        fixed (byte* p = code)
            Check(V<CreateShader>(dev, 18)(dev, p, new UIntPtr((uint)code.Length), link, out lcs), "linked shader");
        Check(V<GetInstance>(link, 7)(link, "a", 0, out inst), "class instance");
        IntPtr* insts = stackalloc IntPtr[256];
        insts[0] = inst;
        V<SetShader>(ctx, CsSetShader)(ctx, lcs, (IntPtr)insts, 1);
        saved.Save(ctx);
        V<SetShader>(ctx, CsSetShader)(ctx, IntPtr.Zero, IntPtr.Zero, 0);
        saved.Restore(ctx);
        insts[0] = IntPtr.Zero;
        n = 256;
        V<GetShader>(ctx, CsGetShader)(ctx, got, insts, &n);
        Expect("CS linked shader", got[0], lcs);
        Expect("CS class instance", n == 1 ? insts[0] : IntPtr.Zero, inst);
    }
}
