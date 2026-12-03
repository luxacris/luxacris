// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// The upgrade clean-up of the previous installation's files: included in [Code] by luxacris.iss,
// and by tests/test_installer_build.py's probe, which runs it on a fake install folder.
//
// Only what an earlier install put there is removed, never a folder wholesale on the strength
// of its name: a user may have installed into a folder that already held their own Source\ or
// Licenses\ (docs/dev/names.md, "Installer safety").
// Exactly the files the earlier install's manifest lists, then their folders once empty; an
// install without one has nothing removed.

const
  // Written into the bundle by scripts/build_installer.py (write_manifest), installed with it.
  PayloadManifest = 'installed-files.txt';
  PayloadManifestHeader = '; Files Setup installed in this folder: the next upgrade removes these, and only these. Format 1';

// A manifest line names a file inside the install folder: relative, with backslashes, no
// empty, "." or ".." part, no drive or stream (":") and no wildcard. Anything else is skipped.
function IsPayloadPath(const Path: String): Boolean;
var
  Parts: String;
begin
  Parts := '\' + Path + '\';
  Result := (Path <> '') and (Pos(':', Path) = 0) and (Pos('/', Path) = 0) and
            (Pos('*', Path) = 0) and (Pos('?', Path) = 0) and (Pos('\\', Parts) = 0) and
            (Pos('\.\', Parts) = 0) and (Pos('\..\', Parts) = 0) and
            // Windows trims a trailing space or dot: 'notes.txt ' would name 'notes.txt'.
            (Pos(' \', Parts) = 0) and (Pos('.\', Parts) = 0);
end;

// The folders above a removed file, deepest first, while they are empty. Never Dir itself.
procedure RemoveEmptyPayloadFolders(const Dir, Path: String);
var
  Folder: String;
begin
  Folder := ExtractFileDir(Path);
  while Folder <> '' do
  begin
    if not RemoveDir(AddBackslash(Dir) + Folder) then
      Exit;
    Folder := ExtractFileDir(Folder);
  end;
end;

// True when Dir holds a manifest an earlier install wrote: the files it lists are removed,
// and their folders once empty. Nothing else in Dir is touched.
function RemoveListedPayload(const Dir: String): Boolean;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  Result := False;
  if not LoadStringsFromFile(AddBackslash(Dir) + PayloadManifest, Lines) then
    Exit;
  if GetArrayLength(Lines) = 0 then
    Exit;
  if Trim(Lines[0]) <> PayloadManifestHeader then
    Exit;
  Result := True;
  for I := 1 to GetArrayLength(Lines) - 1 do
    if IsPayloadPath(Lines[I]) then
    begin
      if FileExists(AddBackslash(Dir) + Lines[I]) and not DeleteFile(AddBackslash(Dir) + Lines[I]) then
        Log('Could not remove the earlier ' + Lines[I]);
      RemoveEmptyPayloadFolders(Dir, Lines[I]);
    end
    else if Lines[I] <> '' then
      Log('Skipped a manifest line outside the install folder: ' + Lines[I]);
end;

// The upgrade clean-up: by the manifest the earlier install wrote.
procedure RemovePreviousPayload(const Dir: String);
begin
  if RemoveListedPayload(Dir) then
    Log('Removed the earlier installation''s files listed in ' + PayloadManifest)
  else
    Log('No manifest from the earlier installation: no files removed');
end;

// Any file or folder in Dir (first install: the user picked a folder that is in use).
function FolderHasEntries(const Dir: String): Boolean;
var
  Rec: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Dir) + '*', Rec) then
  try
    repeat
      Result := (Rec.Name <> '.') and (Rec.Name <> '..');
    until Result or not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;
