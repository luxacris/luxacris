// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 The Lux Acris authors
//
// The add-on module ReShade loads (luxacris-deband.addon64): exports AddonInit and AddonUninit and
// hands them to the core assembly next to it (luxacris-deband.dll, games/reshade/addon.cs), loaded
// by path because a game's folder is not the add-on's.
//
// When the core cannot be loaded, this module registers Deband by itself: ReShade's log gets the
// error, and Deband's entry in the Add-ons tab says it is off and why (DebandOff below).

.assembly extern mscorlib
{
  .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
  .ver 4:0:0:0
}
.assembly luxacris_deband_entry
{
  .ver 0:0:0:0
}
.module 'luxacris-deband.addon64'
.imagebase 0x180000000
.file alignment 0x00000200
.stackreserve 0x00100000
.subsystem 0x0003
.corflags 0x00000000

.vtfixup [1] int64 fromunmanaged at VT_INIT
.vtfixup [1] int64 fromunmanaged at VT_UNINIT
.vtfixup [1] int64 fromunmanaged at VT_OFF
.data VT_INIT = int64(0)
.data VT_UNINIT = int64(0)
.data VT_OFF = int64(0)

.class public abstract auto ansi sealed beforefieldinit Entry extends [mscorlib]System.Object
{
  // Set while Deband is registered by this module alone (the core did not load).
  .field private static bool alone
  // ReShade's Dear ImGui table, the overlay callback, and the off text with its "%s" arguments.
  .field private static native int imgui
  .field private static native int overlay
  .field private static native int format
  .field private static native int args

  .method private hidebysig static pinvokeimpl("kernel32.dll" winapi)
          native int GetProcAddress(native int module, string marshal(lpstr) name) cil managed preservesig
  {
  }

  .method private hidebysig static pinvokeimpl("kernel32.dll" winapi)
          void OutputDebugStringW(string marshal(lpwstr) text) cil managed preservesig
  {
  }

  // The core's Init or Uninit. UnsafeLoadFrom, not LoadFrom: a package downloaded and extracted with
  // Explorer carries the Internet-zone mark on both files, and .NET Framework 4 refuses LoadFrom on
  // such a file (FileLoadException 0x80131515) in a process without loadFromRemoteSources, which a
  // game's process does not have (measured with a marked core: LoadFrom refused, UnsafeLoadFrom
  // loaded it). ReShade has already loaded this module from the same folder; only the core beside
  // it is loaded this way, nothing else in the process changes.
  .method private hidebysig static class [mscorlib]System.Reflection.MethodInfo Core(string name) cil managed
  {
    .maxstack 3
    call class [mscorlib]System.Reflection.Assembly [mscorlib]System.Reflection.Assembly::GetExecutingAssembly()
    callvirt instance string [mscorlib]System.Reflection.Assembly::get_Location()
    call string [mscorlib]System.IO.Path::GetDirectoryName(string)
    ldstr "luxacris-deband.dll"
    call string [mscorlib]System.IO.Path::Combine(string, string)
    call class [mscorlib]System.Reflection.Assembly [mscorlib]System.Reflection.Assembly::UnsafeLoadFrom(string)
    ldstr "LuxAcris.GameDeband.Addon"
    ldc.i4.1
    callvirt instance class [mscorlib]System.Type [mscorlib]System.Reflection.Assembly::GetType(string, bool)
    ldarg.0
    callvirt instance class [mscorlib]System.Reflection.MethodInfo [mscorlib]System.Type::GetMethod(string)
    dup
    brtrue.s found
    pop
    ldstr "LuxAcris.GameDeband.Addon"
    ldarg.0
    newobj instance void [mscorlib]System.MissingMethodException::.ctor(string, string)
    throw
  found:
    ret
  }

  .method private hidebysig static object Invoke(class [mscorlib]System.Reflection.MethodInfo m,
                                                 native int a, native int b) cil managed
  {
    .maxstack 4
    .locals init (object[] args)
    ldc.i4.2
    newarr [mscorlib]System.Object
    stloc.0
    ldloc.0
    ldc.i4.0
    ldarg.1
    box [mscorlib]System.IntPtr
    stelem.ref
    ldloc.0
    ldc.i4.1
    ldarg.2
    box [mscorlib]System.IntPtr
    stelem.ref
    ldarg.0
    ldnull
    ldloc.0
    callvirt instance object [mscorlib]System.Reflection.MethodBase::Invoke(object, object[])
    ret
  }

  // An error line in ReShade's log (ReShadeLogMessage, level 1), and in the debugger output.
  .method private hidebysig static void Log(native int addon, native int reshade, string message) cil managed
  {
    .maxstack 4
    .locals init (native int fn, native int text)
    ldstr "Deband: "
    ldarg.2
    call string [mscorlib]System.String::Concat(string, string)
    call void Entry::OutputDebugStringW(string)
    ldarg.1
    ldstr "ReShadeLogMessage"
    call native int Entry::GetProcAddress(native int, string)
    stloc.0
    ldloc.0
    brfalse.s done
    ldarg.2
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::StringToHGlobalAnsi(string)
    stloc.1
    ldarg.0
    ldc.i4.1
    ldloc.1
    ldloc.0
    calli unmanaged cdecl void(native int, int32, native int)
    ldloc.1
    call void [mscorlib]System.Runtime.InteropServices.Marshal::FreeHGlobal(native int)
  done:
    ret
  }

  // An exception's type and message (a load error's message names the file and the reason).
  .method private hidebysig static string Describe(object problem) cil managed
  {
    .maxstack 3
    ldarg.0
    isinst [mscorlib]System.Exception
    brfalse.s other
    ldarg.0
    callvirt instance class [mscorlib]System.Type [mscorlib]System.Object::GetType()
    callvirt instance string [mscorlib]System.Reflection.MemberInfo::get_Name()
    ldstr ": "
    ldarg.0
    castclass [mscorlib]System.Exception
    callvirt instance string [mscorlib]System.Exception::get_Message()
    call string [mscorlib]System.String::Concat(string, string, string)
    ret
  other:
    ldarg.0
    callvirt instance string [mscorlib]System.Object::ToString()
    ret
  }

  // The core did not load: register Deband from this module, log the error, and give it an overlay
  // that says it is off. Returns whether ReShade keeps the add-on.
  .method private hidebysig static bool Alone(native int addon, native int reshade, object problem) cil managed
  {
    .maxstack 5
    .locals init (native int fn, native int table)
    ldarg.1
    ldstr "ReShadeRegisterAddon"
    call native int Entry::GetProcAddress(native int, string)
    stloc.0
    ldloc.0
    brfalse fail
    ldarg.0
    ldc.i4.s 20
    ldloc.0
    calli unmanaged cdecl uint8(native int, uint32)
    brfalse fail
    ldc.i4.1
    stsfld bool Entry::alone
    ldarg.0
    ldarg.1
    ldstr "Could not load luxacris-deband.dll, which goes in the same folder as luxacris-deband.addon64: "
    ldarg.2
    call string Entry::Describe(object)
    call string [mscorlib]System.String::Concat(string, string)
    call void Entry::Log(native int, native int, string)
    ldarg.1
    ldstr "ReShadeGetImGuiFunctionTable"
    call native int Entry::GetProcAddress(native int, string)
    stloc.0
    ldloc.0
    brfalse done
    ldc.i4 19250
    ldloc.0
    calli unmanaged cdecl native int(uint32)
    stloc.1
    ldloc.1
    brfalse done
    ldarg.1
    ldstr "ReShadeRegisterOverlayForAddon"
    call native int Entry::GetProcAddress(native int, string)
    stloc.0
    ldloc.0
    brfalse done
    ldarg.0
    ldstr "DebandOff"
    call native int Entry::GetProcAddress(native int, string)
    stsfld native int Entry::overlay
    ldsfld native int Entry::overlay
    brfalse done
    ldloc.1
    stsfld native int Entry::imgui
    ldstr "%s"
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::StringToHGlobalAnsi(string)
    stsfld native int Entry::format
    ldc.i4.8
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::AllocHGlobal(int32)
    stsfld native int Entry::args
    ldsfld native int Entry::args
    ldc.i4.0
    conv.i
    call void [mscorlib]System.Runtime.InteropServices.Marshal::WriteIntPtr(native int, native int)
    ldsfld native int Entry::args
    ldstr "Off: Deband could not load luxacris-deband.dll, which goes in the same folder as luxacris-deband.addon64 (see ReShade's log)."
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::StringToHGlobalAnsi(string)
    call void [mscorlib]System.Runtime.InteropServices.Marshal::WriteIntPtr(native int, native int)
    ldarg.0
    ldc.i4.0
    conv.i
    ldsfld native int Entry::overlay
    ldloc.0
    calli unmanaged cdecl void(native int, native int, native int)
  done:
    ldc.i4.1
    ret
  fail:
    ldarg.0
    ldarg.1
    ldstr "Could not load luxacris-deband.dll: "
    ldarg.2
    call string Entry::Describe(object)
    call string [mscorlib]System.String::Concat(string, string)
    call void Entry::Log(native int, native int, string)
    ldc.i4.0
    ret
  }

  // The off text and its arguments, once the overlay is unregistered.
  .method private hidebysig static void Free() cil managed
  {
    .maxstack 2
    ldsfld native int Entry::args
    brfalse.s formats
    ldsfld native int Entry::args
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::ReadIntPtr(native int)
    call void [mscorlib]System.Runtime.InteropServices.Marshal::FreeHGlobal(native int)
    ldsfld native int Entry::args
    call void [mscorlib]System.Runtime.InteropServices.Marshal::FreeHGlobal(native int)
    ldc.i4.0
    conv.i
    stsfld native int Entry::args
  formats:
    ldsfld native int Entry::format
    call void [mscorlib]System.Runtime.InteropServices.Marshal::FreeHGlobal(native int)
    ldc.i4.0
    conv.i
    stsfld native int Entry::format
    ret
  }

  .method public static int32 AddonInit(native int addon, native int reshade) cil managed
  {
    .vtentry 1 : 1
    .export [1] as AddonInit
    .maxstack 4
    .locals init (int32 ok, class [mscorlib]System.Reflection.MethodInfo start, object problem)
    .try
    {
      .try
      {
        ldstr "Init"
        call class [mscorlib]System.Reflection.MethodInfo Entry::Core(string)
        stloc.1
        leave.s loaded
      }
      catch [mscorlib]System.Object
      {
        stloc.2
        ldarg.0
        ldarg.1
        ldloc.2
        call bool Entry::Alone(native int, native int, object)
        stloc.0
        leave.s done
      }
    loaded:
      ldloc.1
      ldarg.0
      ldarg.1
      call object Entry::Invoke(class [mscorlib]System.Reflection.MethodInfo, native int, native int)
      unbox.any [mscorlib]System.Boolean
      stloc.0
      leave.s done
    }
    catch [mscorlib]System.Object
    {
      stloc.2
      ldarg.0
      ldarg.1
      ldstr "Deband could not start: "
      ldloc.2
      callvirt instance string [mscorlib]System.Object::ToString()
      call string [mscorlib]System.String::Concat(string, string)
      call void Entry::Log(native int, native int, string)
      ldc.i4.0
      stloc.0
      leave.s done
    }
  done:
    ldloc.0
    ret
  }

  .method public static void AddonUninit(native int addon, native int reshade) cil managed
  {
    .vtentry 2 : 1
    .export [2] as AddonUninit
    .maxstack 4
    .locals init (native int fn)
    .try
    {
      ldsfld bool Entry::alone
      brtrue.s alone
      ldstr "Uninit"
      call class [mscorlib]System.Reflection.MethodInfo Entry::Core(string)
      ldarg.0
      ldarg.1
      call object Entry::Invoke(class [mscorlib]System.Reflection.MethodInfo, native int, native int)
      pop
      leave.s done
    alone:
      ldc.i4.0
      stsfld bool Entry::alone
      ldsfld native int Entry::imgui
      brfalse.s addon
      ldarg.1
      ldstr "ReShadeUnregisterOverlayForAddon"
      call native int Entry::GetProcAddress(native int, string)
      stloc.0
      ldloc.0
      brfalse.s addon
      ldarg.0
      ldc.i4.0
      conv.i
      ldsfld native int Entry::overlay
      ldloc.0
      calli unmanaged cdecl void(native int, native int, native int)
    addon:
      ldc.i4.0
      conv.i
      stsfld native int Entry::imgui
      call void Entry::Free()
      ldarg.1
      ldstr "ReShadeUnregisterAddon"
      call native int Entry::GetProcAddress(native int, string)
      stloc.0
      ldloc.0
      brfalse.s gone
      ldarg.0
      ldloc.0
      calli unmanaged cdecl void(native int)
    gone:
      leave.s done
    }
    catch [mscorlib]System.Object
    {
      pop
      leave.s done
    }
  done:
    ret
  }

  // The overlay while the core is not loaded: one line, the off reason (ImGui TextWrappedV, the
  // table's entry 107, as the core uses it).
  .method public static void DebandOff(native int effects) cil managed
  {
    .vtentry 3 : 1
    .export [3] as DebandOff
    .maxstack 4
    .try
    {
      ldsfld native int Entry::imgui
      brfalse.s skip
      ldsfld native int Entry::format
      ldsfld native int Entry::args
      ldsfld native int Entry::imgui
      ldc.i4 856
      conv.i
      add
      ldind.i
      calli unmanaged cdecl void(native int, native int)
    skip:
      leave.s done
    }
    catch [mscorlib]System.Object
    {
      pop
      leave.s done
    }
  done:
    ret
  }
}
