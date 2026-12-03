#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
# The MSYS2 UCRT64 packages build-mpv.sh builds with (INSTALLER.md, "The player's mpv build"). Run once in a fresh
# MSYS2 (msys2-base-x86_64-20260927 extracted to .tools/msys64), after `pacman -Syuu` (twice: the first updates
# MSYS2's core and ends the shell). pacman takes the packages' current versions from repo.msys2.org; the
# versions a build used are in its msys2-packages.txt.
set -euo pipefail
P=mingw-w64-ucrt-x86_64
# The libraries of shinchiro's build that MSYS2 packages (INSTALLER.md lists the ones it does not): DVDs
# (libdvdnav, and libdvdread, which it needs: build-mpv.sh ships its own, without libdvdcss; MSYS2's libdvdread
# still brings libdvdcss into the toolchain, and nothing ships it), NVIDIA (ffnvcodec-headers; clang compiles
# FFmpeg's CUDA filters), Intel (libvpl), VA-API, the audio filters and outputs, srt:// and sftp://, tracker modules, teletext
# and ARIB captions, mpv's JavaScript and gamepad input; libxml2 and FreeType for libbluray, which
# build-mpv.sh builds. zstd unpacks the source packages (licence texts).
pacman -S --noconfirm --needed git patch make diffutils \
  $P-gcc $P-meson $P-ninja $P-pkgconf $P-cmake $P-nasm $P-python $P-ntldd \
  $P-libass $P-freetype $P-harfbuzz $P-fribidi $P-fontconfig $P-luajit $P-shaderc $P-spirv-cross \
  $P-vulkan-devel $P-lcms2 $P-uchardet $P-libarchive $P-zimg $P-dav1d $P-libjpeg-turbo \
  $P-libvpx $P-aom $P-svt-av1 $P-libwebp $P-libjxl $P-libxml2 $P-zlib $P-bzip2 $P-xz $P-libiconv \
  $P-libdovi $P-xxhash $P-glslang $P-python-jinja $P-python-glad $P-amf-headers \
  $P-x264 $P-x265 $P-opus $P-libvorbis $P-lame \
  $P-libdvdnav $P-libdvdread $P-ffnvcodec-headers $P-clang $P-libvpl $P-libva \
  $P-speex $P-rubberband $P-libbs2b $P-libmysofa $P-vapoursynth $P-openal $P-srt $P-libssh \
  $P-libopenmpt $P-libmodplug $P-zvbi $P-libaribcaption $P-libsoxr $P-mujs $P-SDL2 $P-curl $P-openssl \
  zstd
# MSYS2's own FFmpeg and libplacebo come in as dependencies (of x264's and ffms2's programs, not of their
# libraries), and an MSYS2 set up by an earlier version of this script may hold its libbluray (1.5.0,
# which crashes mpv on a clip without an EP map): the build uses its own revisions, and the linker would take these from /ucrt64/lib first.
for package in $P-ffmpeg $P-ffms2 $P-libplacebo $P-libbluray; do
    if pacman -Q "$package" >/dev/null 2>&1; then pacman -Rdd --noconfirm "$package"; fi
done
