// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
//
// A stand-in for ReShade in the add-on's routine tests (tests/test_reshade_addon.py): its exports
// for add-ons and the Dear ImGui entries the add-on uses, each printing one line on stdout, and an
// effect runtime's get_hwnd (FakeHwnd). No graphics, no hooks, nothing drawn. The entries are
// exports, so the add-on gets native function pointers, as from ReShade. FakeOverlay returns the
// overlay callback last registered.

.assembly extern mscorlib
{
  .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
  .ver 4:0:0:0
}
.assembly fake_reshade
{
  .ver 0:0:0:0
}
.module 'fake-reshade.dll'
.imagebase 0x180000000
.file alignment 0x00000200
.stackreserve 0x00100000
.subsystem 0x0003
.corflags 0x00000000

.vtfixup [1] int64 fromunmanaged at V1
.vtfixup [1] int64 fromunmanaged at V2
.vtfixup [1] int64 fromunmanaged at V3
.vtfixup [1] int64 fromunmanaged at V4
.vtfixup [1] int64 fromunmanaged at V5
.vtfixup [1] int64 fromunmanaged at V6
.vtfixup [1] int64 fromunmanaged at V7
.vtfixup [1] int64 fromunmanaged at V8
.vtfixup [1] int64 fromunmanaged at V9
.vtfixup [1] int64 fromunmanaged at V10
.vtfixup [1] int64 fromunmanaged at V11
.vtfixup [1] int64 fromunmanaged at V12
.vtfixup [1] int64 fromunmanaged at V13
.vtfixup [1] int64 fromunmanaged at V14
.vtfixup [1] int64 fromunmanaged at V15
.vtfixup [1] int64 fromunmanaged at V16
.vtfixup [1] int64 fromunmanaged at V17
.data V1 = int64(0)
.data V2 = int64(0)
.data V3 = int64(0)
.data V4 = int64(0)
.data V5 = int64(0)
.data V6 = int64(0)
.data V7 = int64(0)
.data V8 = int64(0)
.data V9 = int64(0)
.data V10 = int64(0)
.data V11 = int64(0)
.data V12 = int64(0)
.data V13 = int64(0)
.data V14 = int64(0)
.data V15 = int64(0)
.data V16 = int64(0)
.data V17 = int64(0)

.class public abstract auto ansi sealed beforefieldinit Fake extends [mscorlib]System.Object
{
  .field private static native int table
  .field private static native int overlay

  .method private hidebysig static pinvokeimpl("kernel32.dll" winapi)
          native int GetProcAddress(native int module, string marshal(lpstr) name) cil managed preservesig
  {
  }

  .method private hidebysig static void Say(string text, object a) cil managed
  {
    .maxstack 3
    ldarg.0
    ldstr " "
    ldarg.1
    call string [mscorlib]System.String::Concat(object, object, object)
    call void [mscorlib]System.Console::WriteLine(string)
    call class [mscorlib]System.IO.TextWriter [mscorlib]System.Console::get_Out()
    callvirt instance void [mscorlib]System.IO.TextWriter::Flush()
    ret
  }

  .method private hidebysig static string Str(native int p) cil managed
  {
    ldarg.0
    call string [mscorlib]System.Runtime.InteropServices.Marshal::PtrToStringAnsi(native int)
    ret
  }

  // The "%s" argument of a ...V entry (x64 va_list: a pointer to the arguments).
  .method private hidebysig static string Arg(native int args) cil managed
  {
    ldarg.0
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::ReadIntPtr(native int)
    call string Fake::Str(native int)
    ret
  }

  .method private hidebysig static void Put(int32 index, string name) cil managed
  {
    .maxstack 4
    ldsfld native int Fake::table
    ldarg.0
    ldc.i4.8
    mul
    ldtoken Fake
    call class [mscorlib]System.Type [mscorlib]System.Type::GetTypeFromHandle(valuetype [mscorlib]System.RuntimeTypeHandle)
    callvirt instance class [mscorlib]System.Reflection.Module [mscorlib]System.Type::get_Module()
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::GetHINSTANCE(class [mscorlib]System.Reflection.Module)
    ldarg.1
    call native int Fake::GetProcAddress(native int, string)
    call void [mscorlib]System.Runtime.InteropServices.Marshal::WriteIntPtr(native int, int32, native int)
    ret
  }

  // ---------------------------------------------------------------- ReShade's exports

  .method public static int32 RegisterAddon(native int module, uint32 version) cil managed
  {
    .vtentry 1 : 1
    .export [1] as ReShadeRegisterAddon
    ldstr "register"
    ldarg.1
    box [mscorlib]System.UInt32
    call void Fake::Say(string, object)
    ldc.i4.1
    ret
  }

  .method public static void UnregisterAddon(native int module) cil managed
  {
    .vtentry 2 : 1
    .export [2] as ReShadeUnregisterAddon
    ldstr "unregister"
    ldstr ""
    call void Fake::Say(string, object)
    ret
  }

  .method public static void RegisterEvent(native int module, uint32 ev, native int callback) cil managed
  {
    .vtentry 3 : 1
    .export [3] as ReShadeRegisterEventForAddon
    ldstr "event"
    ldarg.1
    box [mscorlib]System.UInt32
    call void Fake::Say(string, object)
    ret
  }

  .method public static void UnregisterEvent(native int module, uint32 ev, native int callback) cil managed
  {
    .vtentry 4 : 1
    .export [4] as ReShadeUnregisterEventForAddon
    ldstr "event off"
    ldarg.1
    box [mscorlib]System.UInt32
    call void Fake::Say(string, object)
    ret
  }

  .method public static void RegisterOverlay(native int module, native int title, native int callback) cil managed
  {
    .vtentry 5 : 1
    .export [5] as ReShadeRegisterOverlayForAddon
    ldarg.2
    stsfld native int Fake::overlay
    ldstr "overlay"
    ldstr ""
    call void Fake::Say(string, object)
    ret
  }

  .method public static void UnregisterOverlay(native int module, native int title, native int callback) cil managed
  {
    .vtentry 6 : 1
    .export [6] as ReShadeUnregisterOverlayForAddon
    ldstr "overlay off, the one registered:"
    ldarg.2
    ldsfld native int Fake::overlay
    ceq
    box [mscorlib]System.Boolean
    call void Fake::Say(string, object)
    ret
  }

  .method public static void LogMessage(native int module, int32 level, native int message) cil managed
  {
    .vtentry 7 : 1
    .export [7] as ReShadeLogMessage
    ldstr "log"
    ldarg.1
    box [mscorlib]System.Int32
    ldstr " "
    ldarg.2
    call string Fake::Str(native int)
    call string [mscorlib]System.String::Concat(object, object, object)
    call void Fake::Say(string, object)
    ret
  }

  .method public static native int GetImGui(uint32 version) cil managed
  {
    .vtentry 8 : 1
    .export [8] as ReShadeGetImGuiFunctionTable
    .maxstack 4
    ldstr "imgui"
    ldarg.0
    box [mscorlib]System.UInt32
    call void Fake::Say(string, object)
    ldsfld native int Fake::table
    brtrue made
    ldc.i4 3200
    call native int [mscorlib]System.Runtime.InteropServices.Marshal::AllocHGlobal(int32)
    stsfld native int Fake::table
    ldc.i4 3200
    newarr [mscorlib]System.Byte
    ldc.i4.0
    ldsfld native int Fake::table
    ldc.i4 3200
    call void [mscorlib]System.Runtime.InteropServices.Marshal::Copy(uint8[], int32, native int, int32)
    ldc.i4 106
    ldstr "ImTextDisabledV"
    call void Fake::Put(int32, string)
    ldc.i4 107
    ldstr "ImTextWrappedV"
    call void Fake::Put(int32, string)
    ldc.i4 115
    ldstr "ImCheckbox"
    call void Fake::Put(int32, string)
    ldc.i4 118
    ldstr "ImRadioButton"
    call void Fake::Put(int32, string)
    ldc.i4 80
    ldstr "ImSeparator"
    call void Fake::Put(int32, string)
    ldc.i4 279
    ldstr "ImBeginDisabled"
    call void Fake::Put(int32, string)
    ldc.i4 280
    ldstr "ImEndDisabled"
    call void Fake::Put(int32, string)
  made:
    ldsfld native int Fake::table
    ret
  }

  .method public static native int Overlay() cil managed
  {
    .vtentry 9 : 1
    .export [9] as FakeOverlay
    ldsfld native int Fake::overlay
    ret
  }

  // An effect runtime's get_hwnd: the tests' runtime object has this in every vtable slot.
  .method public static native int Hwnd(native int self) cil managed
  {
    .vtentry 10 : 1
    .export [10] as FakeHwnd
    ldc.i4 0x1234
    conv.i
    ret
  }

  // ---------------------------------------------------------------- Dear ImGui

  .method public static void TextDisabledV(native int fmt, native int args) cil managed
  {
    .vtentry 11 : 1
    .export [11] as ImTextDisabledV
    ldstr "dim"
    ldarg.1
    call string Fake::Arg(native int)
    call void Fake::Say(string, object)
    ret
  }

  .method public static void TextWrappedV(native int fmt, native int args) cil managed
  {
    .vtentry 12 : 1
    .export [12] as ImTextWrappedV
    ldstr "text"
    ldarg.1
    call string Fake::Arg(native int)
    call void Fake::Say(string, object)
    ret
  }

  .method public static int32 Checkbox(native int label, uint8* v) cil managed
  {
    .vtentry 13 : 1
    .export [13] as ImCheckbox
    ldstr "checkbox"
    ldarg.0
    call string Fake::Str(native int)
    ldstr " "
    ldarg.1
    ldind.u1
    box [mscorlib]System.Byte
    call string [mscorlib]System.String::Concat(object, object, object)
    call void Fake::Say(string, object)
    ldc.i4.0
    ret
  }

  .method public static int32 RadioButton(native int label, uint8 active) cil managed
  {
    .vtentry 14 : 1
    .export [14] as ImRadioButton
    ldstr "radio"
    ldarg.0
    call string Fake::Str(native int)
    ldstr " "
    ldarg.1
    box [mscorlib]System.Byte
    call string [mscorlib]System.String::Concat(object, object, object)
    call void Fake::Say(string, object)
    ldc.i4.0
    ret
  }

  .method public static void Separator() cil managed
  {
    .vtentry 15 : 1
    .export [15] as ImSeparator
    ldstr "separator"
    ldstr ""
    call void Fake::Say(string, object)
    ret
  }

  .method public static void BeginDisabled(uint8 disabled) cil managed
  {
    .vtentry 16 : 1
    .export [16] as ImBeginDisabled
    ldstr "begin disabled"
    ldarg.0
    box [mscorlib]System.Byte
    call void Fake::Say(string, object)
    ret
  }

  .method public static void EndDisabled() cil managed
  {
    .vtentry 17 : 1
    .export [17] as ImEndDisabled
    ldstr "end disabled"
    ldstr ""
    call void Fake::Say(string, object)
    ret
  }
}
