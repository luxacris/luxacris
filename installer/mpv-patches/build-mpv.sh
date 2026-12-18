#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
# Builds the player's own mpv: mpv at the revision of the pinned shinchiro build 20260928, with the patches of
# this folder (NNNN-*.patch mpv's, libplacebo-NNNN-*.patch libplacebo's, ffmpeg-NNNN-*.patch FFmpeg's), on the
# libplacebo and FFmpeg revisions of
# that build, libbluray's release 1.5.1 and libdvdread's 7.1.1; the other libraries are MSYS2's UCRT64 packages (msys2-packages.txt). How to run it, and what it needs: INSTALLER.md,
# "The player's mpv build".
#
# Run in an MSYS2 UCRT64 shell (MSYSTEM=UCRT64), at below-normal priority (scripts/io_guard.py), with RELEASE set;
# from the checkout's root:
#   RELEASE=YYYYMMDD bash installer/mpv-patches/build-mpv.sh
# Environment: ROOT (the build folder, default .tools/mpv-build), OUT (the result, default .tools/mpv-patched),
# RELEASE (the build's YYYYMMDD tag in luxacris-install.json), JOBS, REPACKAGE (a release: see below), ARCHIVE
# (the runtime archive's mpv-patched folder, default $LUXACRIS_RUNTIME_ARCHIVE/mpv-patched). Fetched:
# mpv's, libplacebo's, FFmpeg's and libbluray's sources (their own repositories, at exact commits), libdvdread's
# release archive (checked against its SHA-256), and for
# the licence texts and the corresponding source the MSYS2 source packages of the shipped DLLs and the
# archives of the four trees (GitHub's; VideoLAN's GitLab for libbluray and its libudfread)
# (collect-sources.py, into ROOT/sources); a tree already at its commit and a file already in ROOT/sources
# are not fetched again. Nothing is installed outside ROOT and OUT.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
# Every checkout of one clone shares the first one's .tools (its git common folder's); a tree without git (the
# Source zip) uses its own.
if [[ -e $REPO/.git ]]; then
    common=$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir) \
        || { echo "$REPO/.git is there but git cannot read it; repair the checkout, or build from the Source zip" >&2; exit 2; }
    MAIN=$(cygpath -u "$(dirname "$common")")
else
    MAIN=$REPO
fi
TOOLS=${TOOLS:-$MAIN/.tools}
ROOT=${ROOT:-$TOOLS/mpv-build}
OUT=${OUT:-$TOOLS/mpv-patched}
RELEASE=${RELEASE:?set RELEASE to the build tag, YYYYMMDD (mpv_updates.BUILD)}
JOBS=${JOBS:-$(nproc)}
# The revisions of shinchiro's mpv-winbuild-cmake 20260928 (mpv --version and the strings in its mpv.exe:
# libplacebo v7.360.0-132-gc42968d, FFmpeg N-126918-g939c2c733).
MPV_COMMIT=e470f8986e7d544c7ccf526e987b9f869f0b5904
PLACEBO_COMMIT=c42968d8616a1d1c8ad5f4f1a8d6f5a9cb396e56
FFMPEG_COMMIT=939c2c733b770fe68bfa955d05edf2834b0551f4
# libbluray 1.5.1 (its tag's commit), as shinchiro's build reports it ("libbluray version 1.5.1" in mpv's
# log). MSYS2's 1.5.0 crashed mpv on any Blu-ray clip without an EP map (clpi_access_point() read the empty
# table; 1.5.1 checks it, with other fixes of its clip-info, playlist and graphics parsing).
LIBBLURAY_COMMIT=a24f4fad4d62893de647abc8671397747b2359dd
# libdvdread 7.1.1, MSYS2's version (libdvdnav-4.dll, MSYS2's, links to it), built here without libdvdcss
# (-Dlibdvdcss=disabled): MSYS2's links libdvdcss-2.dll, so it would ship. This one loads libdvdcss-2.dll when
# it opens a DVD, only where the viewer has one (Windows' DLL search: beside mpv.exe, System32, PATH), and the
# build ships none: unencrypted DVDs play, a CSS-encrypted one needs the viewer's own libdvdcss.
LIBDVDREAD_VERSION=7.1.1
LIBDVDREAD_SHA256=01a690d1b442dfbbf66e5bbe58604ddc42d5aba4334b7c9680d9d4dbd116c74d
LIBDVDREAD_ARCHIVE=libdvdread-$LIBDVDREAD_VERSION.tar.gz
LIBDVDREAD_URL=https://code.videolan.org/videolan/libdvdread/-/archive/$LIBDVDREAD_VERSION/$LIBDVDREAD_ARCHIVE
PREFIX=$ROOT/prefix
[[ ${MSYSTEM:-} == UCRT64 ]] || { echo "run in MSYS2 UCRT64 (MSYSTEM=UCRT64)" >&2; exit 2; }
for pc in libplacebo libavcodec libbluray; do   # MSYS2's own would be linked in place of this build's (setup-msys2.sh)
    [[ ! -f /ucrt64/lib/pkgconfig/$pc.pc ]] || { echo "remove MSYS2's $pc first (setup-msys2.sh)" >&2; exit 2; }
done
mkdir -p "$ROOT/src" "$ROOT/build" "$ROOT/sources" "$PREFIX"
export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export PATH="$PREFIX/bin:$PATH"

# No folder of this machine in what ships. The compiler writes the build folder as /mpv-build and MSYS2's as
# /msys64 (__FILE__ of the headers compiled in, such as libplacebo's in FFmpeg's libavfilter), each by the
# path it is reached through and by its real one (.tools may be a link). FFmpeg's configure line and data
# folder name them the same way (neutral); mpv's configure line names none (no --prefix: mpv is not
# installed). The build stops on a shipped file that still holds one ("no folder of this machine").
real() {   # the real path of a folder, Windows form with forward slashes
    python -c 'import os, sys; print(os.path.realpath(sys.argv[1]).replace(chr(92), "/"))' "$(cygpath -w "$1")"
}
FOLDERS=()   # "<folder>=<what the binaries say>"; the build folder in MSYS2's form too, as configure writes it
for form in "$(cygpath -m "$ROOT")" "$(real "$ROOT")"; do
    FOLDERS+=("$form=/mpv-build" "$(cygpath -u "$form")=/mpv-build")
done
for form in "$(cygpath -m /)" "$(real /)"; do FOLDERS+=("${form%/}=/msys64"); done
MAPS=
for pair in "${FOLDERS[@]}"; do
    [[ $pair != *[[:space:]]* ]] || { echo "a build folder with a space in its path: $pair" >&2; exit 2; }
    [[ $pair == /* ]] || MAPS+=" -ffile-prefix-map=$pair"      # the compiler sees Windows paths only
done
export CFLAGS="${CFLAGS:+$CFLAGS }${MAPS# }" CXXFLAGS="${CXXFLAGS:+$CXXFLAGS }${MAPS# }"
neutral() {   # neutral <file>: each folder of FOLDERS in it written as the prefix maps write it
    local text pair
    text=$(<"$1")
    for pair in "${FOLDERS[@]}"; do text=${text//"${pair%=*}"/"${pair##*=}"}; done
    printf '%s\n' "$text" > "$1"
}

step() { echo "=== $* ($(date +%T))"; }

commit_patches() {   # commit_patches <name> <patch>...: the tree's upstream commit as refs/luxacris/upstream, then
    # each patch as a commit of its own, made the same way on every build (fixed author and date), so the
    # version git describe gives reads <tag>-<n>-g<commit> with no -dirty, and names the patched tree
    local dir=$ROOT/src/$1 patch
    shift
    git -C "$dir" update-ref refs/luxacris/upstream HEAD
    for patch in "$@"; do
        git -C "$dir" apply --index --verbose "$patch"
        GIT_AUTHOR_NAME='Lux Acris build' GIT_AUTHOR_EMAIL=build@localhost GIT_AUTHOR_DATE=2026-10-18T00:00:00Z \
        GIT_COMMITTER_NAME='Lux Acris build' GIT_COMMITTER_EMAIL=build@localhost GIT_COMMITTER_DATE=2026-10-18T00:00:00Z \
            git -C "$dir" -c commit.gpgsign=false commit -q --no-verify -m "$(basename "$patch" .patch)"
    done
    [[ -z $(git -C "$dir" status --porcelain) ]] || { echo "$dir is not clean" >&2; exit 1; }
}

fetch() {   # fetch <name> <url> <commit>: a clean tree at exactly that commit, with the history and tags
    # (without their files) that name its version: mpv's, libplacebo's and FFmpeg's builds call git describe
    # A treeless partial clone: every commit and tag, the trees and files only of the commit checked out.
    # (Unshallowing a shallow clone with a filter fetches one object at a time: an hour for libplacebo.)
    local dir=$ROOT/src/$1
    if [[ ! -d $dir/.git || $(git -C "$dir" rev-parse --is-shallow-repository) == true ||
          -z $(git -C "$dir" config --get remote.origin.promisor) ]]; then
        rm -rf "$dir"
        git clone -q --filter=tree:0 --no-checkout "$2" "$dir"
    fi
    # Fetched only when the clone lacks the commit (a clone has every commit and tag it had then)
    git -C "$dir" cat-file -e "$3^{commit}" 2>/dev/null || git -C "$dir" fetch -q --tags origin "$3"
    git -C "$dir" checkout -q --force "$3"
    git -C "$dir" clean -qfdx
    [[ $(git -C "$dir" rev-parse HEAD) == "$3" ]]
}

# The patches' SHA-256, as luxacris-install.json records them
patches=$(cd "$HERE" && sha256sum -- *.patch | awk '{printf "%s\"%s\": \"%s\"", (NR>1?", ":""), $2, $1}' | tr -d '*')
# Each tree's patches: mpv's are NNNN-*.patch, libplacebo's libplacebo-NNNN-*.patch, FFmpeg's ffmpeg-NNNN-*.patch;
# no other name
MPV_PATCHES=("$HERE"/[0-9][0-9][0-9][0-9]-*.patch)
PLACEBO_PATCHES=("$HERE"/libplacebo-[0-9][0-9][0-9][0-9]-*.patch)
FFMPEG_PATCHES=("$HERE"/ffmpeg-[0-9][0-9][0-9][0-9]-*.patch)
[[ -f ${MPV_PATCHES[0]} && -f ${PLACEBO_PATCHES[0]} && -f ${FFMPEG_PATCHES[0]} ]] \
    || { echo "no mpv, no libplacebo or no FFmpeg patch in $HERE" >&2; exit 2; }
[[ $(ls "$HERE"/*.patch | wc -l) == $(( ${#MPV_PATCHES[@]} + ${#PLACEBO_PATCHES[@]} + ${#FFMPEG_PATCHES[@]} )) ]] \
    || { echo "a patch in $HERE is not mpv's (NNNN-*.patch), libplacebo's (libplacebo-NNNN-*.patch) or FFmpeg's" \
              "(ffmpeg-NNNN-*.patch)" >&2; exit 2; }

# REPACKAGE=<release> runs only the steps from "package" on, with the binaries the last full build left in
# ROOT/build and ROOT/prefix, for a change to the packaging, the licence texts or the source record alone (a new
# RELEASE all the same). They must be that release's, the full build's copy in the runtime archive
# (ARCHIVE): the source trees at the pinned commits, mpv with exactly this folder's patches (as that build
# recorded them), and after strip every binary equal to the archived one but for its PE time stamp and
# checksum (same-binaries.py). Any difference stops the build. luxacris-install.json records the release
# whose binaries it carries ("binaries").
BINARIES=$RELEASE
if [[ -n ${REPACKAGE:-} ]]; then
    [[ $REPACKAGE =~ ^[0-9]{8}$ && $REPACKAGE != "$RELEASE" ]] \
        || { echo "REPACKAGE names the full build's release (YYYYMMDD), not this one's" >&2; exit 2; }
    BINARIES=$REPACKAGE
    if [[ -z ${ARCHIVE:-} ]]; then
        [[ -n ${LUXACRIS_RUNTIME_ARCHIVE:-} ]] \
            || { echo "set ARCHIVE (the archive's mpv-patched folder) or LUXACRIS_RUNTIME_ARCHIVE" >&2; exit 2; }
        ARCHIVE=$(cygpath -u "$LUXACRIS_RUNTIME_ARCHIVE")/mpv-patched
    fi
    ARCHIVED=$ARCHIVE/$REPACKAGE/installed
    recorded=$ARCHIVED/luxacris-install.json
    [[ -f $recorded ]] || { echo "no archived build $REPACKAGE ($recorded)" >&2; exit 2; }
    for field in "\"mpv\": \"$MPV_COMMIT\"" "\"libplacebo\": \"$PLACEBO_COMMIT\"" \
                 "\"ffmpeg\": \"$FFMPEG_COMMIT\"" "\"libbluray\": \"$LIBBLURAY_COMMIT\"" \
                 "\"libdvdread\": \"$LIBDVDREAD_VERSION\"" "\"patches\": {$patches}"; do
        grep -qF -- "$field" "$recorded" || { echo "the archived build $REPACKAGE has no $field" >&2; exit 1; }
    done
    for name in mpv libplacebo ffmpeg; do
        git -C "$ROOT/src/$name" rev-parse -q --verify refs/luxacris/upstream >/dev/null || {
            echo "$ROOT/src/$name has no refs/luxacris/upstream: run a full build first" >&2; exit 2; }
    done
    for tree in mpv:$MPV_COMMIT libplacebo:$PLACEBO_COMMIT ffmpeg:$FFMPEG_COMMIT libbluray:$LIBBLURAY_COMMIT; do
        dir=$ROOT/src/${tree%%:*}
        base=$([[ ${tree%%:*} == libbluray ]] && echo HEAD || echo refs/luxacris/upstream)
        [[ $(git -C "$dir" rev-parse "$base") == "${tree#*:}" ]] \
            || { echo "$dir is not at ${tree#*:}" >&2; exit 1; }
        [[ -z $(git -C "$dir" status --porcelain --untracked-files=no) ]] || { echo "$dir has changes" >&2; exit 1; }
    done
    [[ -f $ROOT/src/libdvdread/COPYING ]] || { echo "$ROOT/src/libdvdread is not there: run a full build first" >&2; exit 2; }
    [[ $(git -C "$ROOT/src/mpv" rev-list --count refs/luxacris/upstream..HEAD) == "${#MPV_PATCHES[@]}" ]] \
        || { echo "mpv's tree does not carry exactly the ${#MPV_PATCHES[@]} patches" >&2; exit 1; }
    [[ $(git -C "$ROOT/src/libplacebo" rev-list --count refs/luxacris/upstream..HEAD) == "${#PLACEBO_PATCHES[@]}" ]] \
        || { echo "libplacebo's tree does not carry exactly the ${#PLACEBO_PATCHES[@]} patches" >&2; exit 1; }
    [[ $(git -C "$ROOT/src/ffmpeg" rev-list --count refs/luxacris/upstream..HEAD) == "${#FFMPEG_PATCHES[@]}" ]] \
        || { echo "FFmpeg's tree does not carry exactly the ${#FFMPEG_PATCHES[@]} patches" >&2; exit 1; }
fi
if [[ -z ${REPACKAGE:-} ]]; then

step libbluray
# First: FFmpeg's libavformat and mpv both link it. As MSYS2's package is configured (its PKGBUILD): no BD-J
# (no Java), libxml2 (metadata) and FreeType (BD-J fonts) on, libudfread (disc images) compiled in from the
# submodule; no tools or examples.
fetch libbluray https://code.videolan.org/videolan/libbluray.git $LIBBLURAY_COMMIT
git -C "$ROOT/src/libbluray" submodule update -q --init --depth=1
rm -rf "$ROOT/build/libbluray"
meson setup "$ROOT/build/libbluray" "$ROOT/src/libbluray" --prefix="$PREFIX" --libdir="$PREFIX/lib" \
    --default-library=shared -Ddebug=false -Doptimization=2 \
    -Dbdj_jar=disabled -Dlibxml2=enabled -Dfreetype=enabled -Dfontconfig=disabled -Dembed_udfread=true \
    -Denable_tools=false -Denable_examples=false -Denable_docs=false
ninja -C "$ROOT/build/libbluray" -j"$JOBS" install

step libdvdread
# Before FFmpeg and mpv, which link it (through PKG_CONFIG_PATH, this prefix first). From its release archive, as
# MSYS2 builds it, but without libdvdcss linked in.
archive=$ROOT/sources/$LIBDVDREAD_ARCHIVE
if [[ ! -f $archive ]]; then
    curl -fsSL --retry 3 -o "$archive.part" "$LIBDVDREAD_URL" && mv "$archive.part" "$archive"
fi
[[ $(sha256sum "$archive" | awk '{print $1}') == "$LIBDVDREAD_SHA256" ]] \
    || { echo "$archive is not libdvdread $LIBDVDREAD_VERSION's archive (SHA-256)" >&2; exit 1; }
rm -rf "$ROOT/src/libdvdread" "$ROOT/build/libdvdread" && mkdir -p "$ROOT/src/libdvdread"
tar -xzf "$archive" -C "$ROOT/src/libdvdread" --strip-components=1
meson setup "$ROOT/build/libdvdread" "$ROOT/src/libdvdread" --prefix="$PREFIX" --libdir="$PREFIX/lib" \
    --default-library=shared -Ddebug=false -Doptimization=2 -Dlibdvdcss=disabled -Denable_docs=false
ninja -C "$ROOT/build/libdvdread" -j"$JOBS" install

step libplacebo
fetch libplacebo https://github.com/haasn/libplacebo.git $PLACEBO_COMMIT
git -C "$ROOT/src/libplacebo" submodule update -q --init --depth=1
# libplacebo-NNNN-*.patch (0001: the HDR frame average weighted by the non-black pixels of each work group; 0002: no
# black point compensation from a PQ source to a PQ target whose black is at or below the source's; 0003: a user
# shader's pass gets the linearize/delinearize helpers only when it names them; 0004: a Direct3D 11 timer reading
# that ends before it starts is skipped; 0005: Dolby Vision enhancement-layer codes read on the NLQ metadata's
# full-range scale, a residual within float rounding of zero taken as zero; 0006: a PQ source's MaxCLL below its
# mastering peak is the tone curve's static peak; 0007: hook outputs with the hook's declared components, opt-in;
# 0008: the output stages in 32-bit float, opt-in; 0009: the frame's signature for user shaders; 0010: HDR peak
# detection's results kept on the GPU, opt-in; 0011: a Direct3D 11 buffer poll; 0012: a user shader pass's own
# output for the frame before, `//!PERSIST`; 0013: the next frame's planes for user shaders, `NEXT_<plane>`;
# 0014: overlays on a PQ output blended as on an SDR one, an option; 0015: the second and third frames after the
# image for user shaders; 0016: the next three frames at the output stage; 0017: a hook stage after the
# conversion to RGB; 0018: plane hook stages before the film grain; 0019: a hook stage after a Dolby Vision full
# enhancement layer is added; 0020: the Vulkan swapchain's images can be copied; 0021: the output stage's frames
# ahead rendered through the hooks before it; 0022: a `//!PERSIST` pass keeps its outputs for those frames too;
# 0023: a GPU that records work and issues it later, in shares; 0024: the next frame's once-per-frame stages
# rendered in the refreshes before it is shown, an option; 0025: Dolby Vision's offsets and trims, options;
# 0026: Dolby Vision's scene black, source gamut, static light levels and L8 trims, options; 0027: the trim's
# pass names the trims it comes from; 0028: the surround correction (Room) in the image's colour mapping, an
# option; 0029: brightness, contrast and saturation in the image's conversion to the target, options; 0030: a
# render that needs no peak detection, such as a screenshot, leaves the detected peak as it is, a render parameter;
# 0031: the dither's matrix read at the fragment coordinate the dispatch defines over the dispatched rectangle)
commit_patches libplacebo "${PLACEBO_PATCHES[@]}"
rm -rf "$ROOT/build/libplacebo"
meson setup "$ROOT/build/libplacebo" "$ROOT/src/libplacebo" --prefix="$PREFIX" --libdir="$PREFIX/lib" \
    --default-library=shared -Ddebug=true -Db_ndebug=true -Doptimization=3 \
    -Dd3d11=enabled -Dvulkan=enabled -Dshaderc=enabled -Dlcms=enabled -Dlibdovi=enabled \
    -Dvulkan-registry=/ucrt64/share/vulkan/registry/vk.xml -Ddemos=false -Dtests=false
ninja -C "$ROOT/build/libplacebo" -j"$JOBS" install

step FFmpeg
fetch ffmpeg https://github.com/FFmpeg/FFmpeg.git $FFMPEG_COMMIT
# ffmpeg-NNNN-*.patch, so FFmpeg's version reads N-<n>-g<commit> and names the patched tree (0001: on a flush, H.264's
# Direct3D 11 hwaccels make a new video decoder and its Vulkan hwaccel resets its video session, so the hardware
# decoder keeps nothing of the pictures before a seek; a hwaccel that is not thread-safe gets the flush under frame
# threading too; 0002: the PGS decoder converts its palettes with the colour matrix mpv's 0009 gives it, the
# video's: BT.2020 over a UHD Blu-ray's HDR video)
commit_patches ffmpeg "${FFMPEG_PATCHES[@]}"
rm -rf "$ROOT/build/ffmpeg" && mkdir -p "$ROOT/build/ffmpeg" && cd "$ROOT/build/ffmpeg"
# FFmpeg without a SPIR-V compiler, as shinchiro's cross build: MSYS2's glslc (shaderc) or glslang would turn
# on FFmpeg's Vulkan compute-shader decoders, filters and encoders (FFV1, ProRes, DPX, APV, bwdif_vulkan,
# scale_vulkan, ...). With hwdec vulkan the FFV1 decoder reset the display driver on an RDNA 4 GPU, and
# mpv inserts bwdif_vulkan by itself for interlaced Vulkan Video frames, where the stock build has none.
# Its configure looks for glslc, glslang and glslangValidator on PATH: here each answers
# that it is not one. libplacebo and mpv compile their shaders through libshaderc, which this leaves alone.
NO_SPIRV=$ROOT/no-spirv-compiler
mkdir -p "$NO_SPIRV"
for tool in glslc glslang glslangValidator; do printf '#!/bin/sh\nexit 1\n' > "$NO_SPIRV/$tool"; chmod +x "$NO_SPIRV/$tool"; done
# Of FFmpeg's programs only ffmpeg, which runs on this build's DLLs: it says what the build's encoders take
# (tests/test_file_copy_mpv.py).
# GPL version 3, with the libraries of shinchiro's recipe (packages/ffmpeg.cmake at 20260928) that MSYS2
# packages (the ones it does not: INSTALLER.md); the TLS of network streams through OpenSSL as there.
PATH="$NO_SPIRV:$PATH" "$ROOT/src/ffmpeg/configure" --prefix="$PREFIX" --enable-shared --disable-static \
    --enable-gpl --enable-version3 --enable-runtime-cpudetect --disable-doc --disable-ffplay --disable-ffprobe \
    --enable-libass --enable-libbluray --enable-libdvdnav --enable-libdvdread --enable-libfreetype \
    --enable-libfribidi --enable-libfontconfig --enable-libharfbuzz --enable-lcms2 --enable-libmodplug \
    --enable-libopenmpt --enable-libmp3lame --enable-libopus --enable-libsoxr --enable-libspeex \
    --enable-libvorbis --enable-libbs2b --enable-librubberband --enable-libvpx --enable-libwebp \
    --enable-libx264 --enable-libx265 --enable-libaom --enable-libsvtav1 --enable-libdav1d --enable-libzimg \
    --enable-openssl --enable-libxml2 --enable-libmysofa --enable-libssh --enable-libsrt --enable-libvpl \
    --enable-libjxl --enable-libplacebo --enable-libzvbi --enable-libaribcaption --enable-vapoursynth \
    --enable-cuda-llvm --enable-cuvid --enable-nvdec --enable-nvenc --enable-amf --enable-openal --enable-opengl \
    --enable-d3d11va --enable-dxva2 --enable-vulkan --enable-vaapi \
    --disable-decoder=libaom_av1 --disable-vdpau
# Of FFmpeg's Vulkan parts only those shinchiro's build has: Vulkan Video decoding and encoding.
extra=$(grep -E '^#define CONFIG_[A-Z0-9_]+_VULKAN_(FILTER|HWACCEL|ENCODER|DECODER) 1' config_components.h \
    | awk '{print $2}' \
    | grep -vxE 'CONFIG_(AV1|H264|HEVC|VP9)_VULKAN_HWACCEL|CONFIG_(AV1|H264|HEVC)_VULKAN_ENCODER' || true)
[[ -z $extra ]] || { echo "FFmpeg: Vulkan compute-shader parts on: $extra" >&2; exit 1; }
# The configure line the libraries report (avutil_configuration() and the others, in mpv -v), the data folder
neutral config.h
make -j"$JOBS"
make install

step mpv
fetch mpv https://github.com/mpv-player/mpv.git $MPV_COMMIT
# NNNN-*.patch, so mpv's version reads v0.41.0-<n>-g<commit> with no -dirty, and names the patched tree
commit_patches mpv "${MPV_PATCHES[@]}"
rm -rf "$ROOT/build/mpv"
# shinchiro's mpv options (packages/mpv.cmake at 20260928) where MSYS2 has the library; off where it has
# not (sixel, subrandr, ANGLE: INSTALLER.md) and caca, which that build has not.
meson setup "$ROOT/build/mpv" "$ROOT/src/mpv" \
    -Ddebug=true -Db_ndebug=true -Doptimization=3 -Dlibmpv=false -Dgpl=true \
    -Dlua=luajit -Djavascript=enabled -Dlibarchive=enabled -Dlibbluray=enabled -Ddvdnav=enabled \
    -Duchardet=enabled -Drubberband=enabled -Dlcms2=enabled -Dopenal=enabled -Dvapoursynth=enabled \
    -Dsdl2-gamepad=enabled -Dlibcurl=enabled -Dspirv-cross=enabled -Dshaderc=enabled -Dvulkan=enabled \
    -Dd3d11=enabled -Dd3d-hwaccel=enabled -Dd3d9-hwaccel=enabled -Damf=enabled -Dcuda-hwaccel=enabled \
    -Dcuda-interop=enabled -Dvaapi=enabled -Dvaapi-win32=enabled -Dzimg=enabled -Djpeg=enabled -Diconv=enabled \
    -Dcaca=disabled -Dsixel=disabled -Dsubrandr=disabled -Degl-angle=disabled -Dcdda=disabled \
    -Dsdl2-audio=disabled -Dsdl2-video=disabled \
    -Dpdf-build=disabled -Dmanpage-build=disabled -Dhtml-build=disabled -Dbuild-date=false
ninja -C "$ROOT/build/mpv" -j"$JOBS"

fi   # REPACKAGE

step package
rm -rf "$OUT" && mkdir -p "$OUT"
cp "$ROOT/build/mpv/mpv.exe" "$ROOT/build/mpv/mpv.com" "$PREFIX/bin/ffmpeg.exe" "$OUT/"
# No d3dcompiler_43.dll (shinchiro's build has one): mpv and libplacebo load Windows' d3dcompiler_47.dll, which
# Windows 10 and later have in System32, before any other
# Every DLL mpv.exe and ffmpeg.exe load that is not Windows' own: this build's prefix, else MSYS2's UCRT64.
prefix_bin=$(cygpath -m "$PREFIX/bin" | sed 's/[][\.*^$()+?{}|]/\\&/g')     # this build's prefix, wherever ROOT is
for exe in mpv.exe ffmpeg.exe; do ntldd -R "$OUT/$exe"; done | awk '{print $3}' | tr '\\' '/' | grep -iE "^$prefix_bin/|/ucrt64/bin/" \
    | sort -u | while read -r dll; do cp "$(cygpath -u "$dll")" "$OUT/"; done
# ntldd looks for a DLL's imports beside that DLL first, so for MSYS2's libdvdnav it names MSYS2's libdvdread (and
# its libdvdcss); Windows loads the one beside mpv.exe. So this build's DLLs replace MSYS2's of the same name, and
# a DLL that nothing in the folder loads any more (from mpv.exe or ffmpeg.exe, through the folder's own files) goes: only the
# ones named here (DROPPED), which ntldd reached through MSYS2's copies alone. Any other stops the build, as a DLL
# that is loaded only at run time would otherwise leave the package without a word.
DROPPED=" libdvdcss-2.dll "
for f in "$PREFIX"/bin/*.dll; do
    if [[ -f $OUT/$(basename "$f") ]]; then cp "$f" "$OUT/"; fi
done
loaded=" mpv.exe ffmpeg.exe "
queue=(mpv.exe ffmpeg.exe)
while ((${#queue[@]})); do
    file=${queue[0]}
    queue=("${queue[@]:1}")
    for dep in $(ntldd "$OUT/$file" | awk '{print tolower($1)}'); do
        if [[ -f $OUT/$dep && $loaded != *" $dep "* ]]; then loaded+="$dep "; queue+=("$dep"); fi
    done
done
for f in "$OUT"/*.dll; do
    name=$(basename "$f")
    if [[ $loaded != *" ${name,,} "* ]]; then
        [[ $DROPPED == *" ${name,,} "* ]] \
            || { echo "not loaded by mpv.exe or ffmpeg.exe, and not one to drop (DROPPED): $name" >&2; exit 1; }
        echo "not loaded by mpv.exe or ffmpeg.exe: $name"; rm "$f"
    fi
done
# Without their debug information, as shinchiro's build strips its mpv.exe (MSYS2's DLLs are stripped)
strip --strip-all "$OUT/mpv.exe" "$OUT/mpv.com" "$OUT/ffmpeg.exe"
for f in "$PREFIX"/bin/*.dll; do
    if [[ -f $OUT/$(basename "$f") ]]; then strip --strip-all "$OUT/$(basename "$f")"; fi
done
# The Vulkan loader not beside mpv.exe, where Windows would load it before its own: in vulkan-loader\, which the
# player puts on mpv's PATH only where Windows has no vulkan-1.dll in System32 (luxacris/vulkan_loader.py).
# mpv.exe and libplacebo import it, so without any loader mpv would not start at all.
[[ -f $OUT/vulkan-1.dll ]] || { echo "mpv.exe loads no vulkan-1.dll of MSYS2's" >&2; exit 1; }
mkdir -p "$OUT/vulkan-loader" && mv "$OUT/vulkan-1.dll" "$OUT/vulkan-loader/"
# No libdvdcss: this build's libdvdread does not import it (it loads one only where the viewer has one)
[[ ! -e $OUT/libdvdcss-2.dll ]] || { echo "libdvdcss-2.dll is in $OUT" >&2; exit 1; }
if ntldd "$OUT/libdvdread-8.dll" | grep -qi libdvdcss; then
    echo "libdvdread-8.dll imports libdvdcss" >&2; exit 1
fi
if [[ -n ${REPACKAGE:-} ]]; then
    python "$(cygpath -w "$HERE/same-binaries.py")" "$(cygpath -w "$OUT")" "$(cygpath -w "$ARCHIVED")"
fi
# Where each DLL comes from: this build, or an MSYS2 package (name, version, its package file's SHA-256)
lock=$OUT/msys2-packages.txt
: > "$lock.tmp"
for f in "$OUT"/*.dll "$OUT"/vulkan-loader/*.dll; do
    name=$(basename "$f")
    if [[ -f /ucrt64/bin/$name ]] && cmp -s "$f" "/ucrt64/bin/$name"; then
        owner=$(pacman -Qqo "/ucrt64/bin/$name")
        version=$(pacman -Q "$owner" | awk '{print $2}')
        package=$(ls /var/cache/pacman/pkg/"$owner-$version"-any.pkg.tar.zst 2>/dev/null || true)
        sum=$([[ -n $package ]] && sha256sum "$package" | awk '{print $1}' || echo unknown)
        echo "$name $owner $version $sum" >> "$lock.tmp"
    elif [[ -f $PREFIX/bin/$name ]]; then
        echo "$name built-here - -" >> "$lock.tmp"
    else
        echo "$name copied - $(sha256sum "$f" | awk '{print $1}')" >> "$lock.tmp"
    fi
done
# The packages whose code is in the build without a DLL of their own, each once as "static", so that their
# licences and sources go with the DLLs' (collect-sources.py): the static archives on FFmpeg's, libplacebo's
# and mpv's link lines (an -l without an import library, or an archive named directly), the MinGW-w64
# runtime's start-up code every program carries, and the headers the build compiles code from (the NVIDIA
# and AMD loaders, Vulkan, SPIR-V for swscale, VapourSynth's, whose library mpv and FFmpeg load at run time).
{
    grep -E '^EXTRALIBS(-(avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale))?=' \
        "$ROOT/build/ffmpeg/ffbuild/config.mak" | sed 's/^[^=]*=//' | tr ' ' '\n' | sed -n 's/^-l//p' \
        | while read -r lib; do [[ -f /ucrt64/lib/lib$lib.dll.a ]] || echo "/ucrt64/lib/lib$lib.a"; done
    cat "$ROOT/build/mpv/build.ninja" "$ROOT/build/libplacebo/build.ninja" \
        | grep -oE '/ucrt64/lib/lib[^ /"]+\.a' | grep -v '\.dll\.a$' || true
    echo /ucrt64/lib/libmingw32.a
    echo /ucrt64/include/ffnvcodec/dynlink_loader.h
    echo /ucrt64/include/AMF/core/Factory.h
    echo /ucrt64/include/vulkan/vulkan_core.h
    echo /ucrt64/include/spirv/unified1/spirv.h
    echo /ucrt64/include/vapoursynth/VSScript4.h
} | sort -u | while read -r file; do
    if [[ -f $file ]]; then pacman -Qqo "$file"; fi
done | sort -u | while read -r owner; do
    version=$(pacman -Q "$owner" | awk '{print $2}')
    package=$(ls /var/cache/pacman/pkg/"$owner-$version"-any.pkg.tar.zst 2>/dev/null || true)
    sum=$([[ -n $package ]] && sha256sum "$package" | awk '{print $1}' || echo unknown)
    echo "static $owner $version $sum" >> "$lock.tmp"
done
sort "$lock.tmp" > "$lock" && rm "$lock.tmp"
grep -q '^static mingw-w64-ucrt-x86_64-crt ' "$lock" || { echo "no MinGW-w64 runtime in $lock" >&2; exit 1; }
# libplacebo, FFmpeg, libbluray and libdvdread must be this build's, nothing else
if grep -E '^(libplacebo|avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale|libbluray|libdvdread)-' "$lock" \
        | grep -v ' built-here '; then
    echo "a libplacebo, FFmpeg, libbluray or libdvdread DLL that is not this build's" >&2; exit 1
fi
grep -q '^libbluray-4\.dll built-here ' "$lock" || { echo "no libbluray-4.dll of this build in $lock" >&2; exit 1; }
grep -q '^libdvdread-8\.dll built-here ' "$lock" || { echo "no libdvdread-8.dll of this build in $lock" >&2; exit 1; }
grep -q '^vulkan-1\.dll mingw-w64-ucrt-x86_64-vulkan-loader ' "$lock" || { echo "no Vulkan loader in $lock" >&2; exit 1; }

step "what the build can do"
# From the build's own configuration (mpv is not run here): the build stops on a lost feature. The harness
# tests ask the built mpv itself (tests/test_installer_build.py, LUXACRIS_MPV for a build not yet pinned);
# INSTALLER.md lists the differences from shinchiro's build. FFmpeg's Vulkan parts: checked after configure.
configured() {   # configured <header> <macro>...: each one defined as 1 in the header
    local header=$1 macro
    shift
    for macro in "$@"; do
        grep -qxF "#define $macro 1" "$header" || { echo "the build has no $macro ($header)" >&2; exit 1; }
    done
}
# Discs (dvd://, dvdnav://, bd://, bluray://) and the hardware decoders D3D11VA, DXVA2, Vulkan, NVDEC, VAAPI
configured "$ROOT/build/mpv/config.h" HAVE_LIBBLURAY HAVE_DVDNAV HAVE_D3D_HWACCEL HAVE_VULKAN HAVE_VAAPI_WIN32 \
    HAVE_FFNVCODEC
# FFmpeg's side of those decoders, and QSV
configured "$ROOT/build/ffmpeg/config.h" CONFIG_D3D11VA CONFIG_DXVA2 CONFIG_VULKAN CONFIG_NVDEC CONFIG_VAAPI \
    CONFIG_LIBVPL
# A processed copy: FFmpeg's program, the HEVC encoders of the three GPU makers and x265, encoders of sound
# and of subtitle text, and Matroska
configured "$ROOT/build/ffmpeg/config.h" CONFIG_FFMPEG CONFIG_LIBOPUS
configured "$ROOT/build/ffmpeg/config_components.h" CONFIG_HEVC_AMF_ENCODER CONFIG_HEVC_NVENC_ENCODER \
    CONFIG_HEVC_QSV_ENCODER CONFIG_LIBX265_ENCODER CONFIG_FLAC_ENCODER CONFIG_AC3_ENCODER CONFIG_EAC3_ENCODER \
    CONFIG_AAC_ENCODER CONFIG_SUBRIP_ENCODER CONFIG_MATROSKA_MUXER
# srt://, sftp://, https://
configured "$ROOT/build/ffmpeg/config_components.h" CONFIG_LIBSRT_PROTOCOL CONFIG_LIBSSH_PROTOCOL \
    CONFIG_HTTPS_PROTOCOL
# mpv's version is its tree's (as mpv's own build asks git), never -dirty
described=$(git -C "$ROOT/src/mpv" describe --abbrev=9 --tags --dirty --match 'v0.*')
[[ $described != *-dirty ]] || { echo "mpv's tree is -dirty: $described" >&2; exit 1; }
grep -qxF "#define VERSION \"$described\"" "$ROOT/build/mpv/common/version.h" \
    || { echo "mpv was built from another tree than $described ($ROOT/build/mpv/common/version.h)" >&2; exit 1; }
# libplacebo's version is its patched tree's too (src/version.py: git describe --dirty)
placebo_described=$(git -C "$ROOT/src/libplacebo" describe --dirty)
[[ $placebo_described != *-dirty ]] || { echo "libplacebo's tree is -dirty: $placebo_described" >&2; exit 1; }
grep -qF "($placebo_described)" "$ROOT/build/libplacebo/src/version.h" \
    || { echo "libplacebo was built from another tree than $placebo_described" >&2; exit 1; }
# FFmpeg's version is its patched tree's too (ffbuild/version.sh: git describe, N-<n>-g<commit>)
ffmpeg_version=$(sed -n 's/^#define FFMPEG_VERSION "\(.*\)"$/\1/p' "$ROOT/build/ffmpeg/libavutil/ffversion.h")
ffmpeg_head=$(git -C "$ROOT/src/ffmpeg" rev-parse HEAD)
[[ $ffmpeg_version =~ -g([0-9a-f]+)$ && $ffmpeg_head == "${BASH_REMATCH[1]}"* ]] \
    || { echo "FFmpeg was built from another tree than $ffmpeg_head ($ffmpeg_version)" >&2; exit 1; }
# every patch's mark in mpv.exe and the libplacebo DLL (luxacris/mpv_build.py MARKS, the list the mpv updater and
# the players check too); a build without them is a stock mpv
(cd "$REPO" && python -m luxacris.mpv_build marks "$(cygpath -w "$OUT")") || { echo "a patch's mark is missing (above)" >&2; exit 1; }

step "licence texts and corresponding source"
python "$(cygpath -w "$HERE/collect-sources.py")" --out "$(cygpath -w "$OUT")" \
    --sources "$(cygpath -w "$ROOT/sources")" --pacman-db "$(cygpath -w /var/lib/pacman/local)" \
    --licenses "$(cygpath -w /ucrt64/share/licenses)" --src "$(cygpath -w "$ROOT/src")" \
    --release libdvdread "$LIBDVDREAD_ARCHIVE" "$LIBDVDREAD_URL"

step "no folder of this machine"
# Every file of the result, for the build folder, the checkout, its .tools, MSYS2's folder and the user's
# profile folder: each by the path it is reached through and by its real one, and in MSYS2's form;
# machine-folders.py looks for each in any letter case, with either slash or doubled backslashes, in UTF-8
# and UTF-16 LE
profile=$(cygpath -F 40 2>/dev/null || true)        # CSIDL_PROFILE
[[ -n $profile ]] || profile=${USERPROFILE:+$(cygpath -u "$USERPROFILE")}
[[ -n $profile ]] || { echo "neither cygpath -F 40 nor USERPROFILE names the user's profile folder" >&2; exit 2; }
patterns=$ROOT/machine-folders.txt
for dir in "$ROOT" "$REPO" "$MAIN" "$TOOLS" / "$profile"; do
    for form in "$(cygpath -m "$dir")" "$(real "$dir")"; do
        form=${form%/}
        echo "$form"
        [[ $dir == / ]] || cygpath -u "$form"
    done
done | sort -u > "$patterns"
python "$(cygpath -w "$HERE/machine-folders.py")" "$(cygpath -w "$patterns")" "$(cygpath -w "$OUT")" \
    || { echo "files that name a folder of this machine (above; the folders: $patterns)" >&2; exit 1; }

step pin
(cd "$OUT" && find . -type f ! -name SHA256SUMS ! -name luxacris-install.json | sed 's#^\./##' | LC_ALL=C sort \
    | while read -r file; do sha256sum -- "$file"; done | sed 's/ \*/  /' > "$ROOT/SHA256SUMS")
mv "$ROOT/SHA256SUMS" "$OUT/SHA256SUMS"
digest=$(sha256sum "$OUT/SHA256SUMS" | awk '{print $1}')
cat > "$OUT/luxacris-install.json" <<JSON
{
  "repository": "The player's mpv build (installer/mpv-patches)",
  "release": "$RELEASE",
  "binaries": "$BINARIES",
  "digest": "sha256:$digest",
  "mpv": "$MPV_COMMIT",
  "libplacebo": "$PLACEBO_COMMIT",
  "ffmpeg": "$FFMPEG_COMMIT",
  "libbluray": "$LIBBLURAY_COMMIT",
  "libdvdread": "$LIBDVDREAD_VERSION",
  "patches": {$patches},
  "libraries": "msys2-packages.txt",
  "source": "corresponding-source.txt"
}
JSON
# the layout the mpv updater takes (luxacris/mpv_build.py own_build): SHA256SUMS and luxacris-install.json agree
(cd "$REPO" && python -m luxacris.mpv_build build "$(cygpath -w "$OUT")" "$RELEASE") || exit 1
echo "$(find "$OUT" -type f | wc -l) files in $OUT, digest sha256:$digest"
step done
