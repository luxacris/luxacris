# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Writing a generated shader file that another process may be writing at the same moment, the
plain form of a generated shader's text (no comments, neutral names), and the hook-interface header
every generated shader carries (docs/plugins/hook-interface.md)."""
import os
from pathlib import Path
import re
import threading
import time

from . import atomic_file

# The licence lines of the generated shaders (REUSE.toml and NOTICE say which paths have which licence).
# The SPDX tag is built, so that no source file holds one outside its own header: REUSE reads every
# tag line as a licence of the file it is in.
SPDX_TAG = 'SPDX-' + 'License-Identifier:'
COPYRIGHT = 'Copyright 2026 The Lux Acris authors'
APACHE = 'Apache-2.0'          # Restore, Double, Sharpen, Dither and the helpers they share
GPL = 'GPL-3.0-or-later'       # the player
GPL_ONLY = 'GPL-3.0-only'      # Deband, Denoise, Downscale, Upscale, Motion and Chroma, and the forms after a
                               # Dolby Vision enhancement layer (shader_forms.after_layer)


def licence_line(spdx, comment='//'):
    """The SPDX licence line for `spdx` (a licence expression) after `comment`."""
    return f'{comment} {SPDX_TAG} {spdx}'

# What libplacebo derives from a texture's name in the shader body (NAME_raw, NAME_size ...).
_TEXTURE_SUFFIXES = ('raw', 'pos', 'size', 'pt', 'map', 'mul', 'rot', 'off', 'tex')
_BLOCK_COMMENT = re.compile(r'/\*.*?\*/', re.S)
# A comment of either kind, the first to start winning: a '/*' inside a line comment ('// docs/*.md') opens
# nothing, and a '//' inside a block comment ends nothing.
_COMMENT = re.compile(r'//[^\n]*|/\*.*?\*/', re.S)
_LINE_GONE = '\0'                  # where plain() took a line comment out


def plain(text, names=None):
    """`text` without comments: the mpv/libplacebo directives (lines starting with //!) stay, a
    line that held only a comment goes, blank lines stay. names: {old name: new name} for the
    shader's own textures and buffers, replaced as whole names and in the names libplacebo
    derives from them (OLD_raw, OLD_size ...)."""
    def drop(m):
        if m[0].startswith('/*'):
            return ''
        if m[0].startswith('//!') and (m.start() == 0 or text[m.start() - 1] == '\n'):
            return _BLOCK_COMMENT.sub('', m[0])         # a directive
        return _LINE_GONE
    out = []
    for line in _COMMENT.sub(drop, text).split('\n'):
        if line.startswith('//!'):
            out.append(line)
            continue
        kept = line.replace(_LINE_GONE, '').rstrip()
        if kept or not line.strip():
            out.append(kept)
    text = '\n'.join(out)
    suffixes = '|'.join(_TEXTURE_SUFFIXES)
    for old, new in (names or {}).items():
        text = re.sub(rf'\b{re.escape(old)}(?=\b|_(?:{suffixes})\b)', new, text)
    return text


# The names a shader may keep under neutral_names: GLSL's keywords, types, built-in functions and
# preprocessor words, and what libplacebo provides (hook textures and the names it derives from
# them, the output image, the entry point).
GLSL_WORDS = frozenset('''
    attribute const uniform varying buffer shared coherent volatile restrict readonly writeonly
    layout centroid flat smooth noperspective patch sample break continue do for while switch case
    default if else subroutine in out inout true false invariant precise discard return struct
    void bool int uint float double vec2 vec3 vec4 dvec2 dvec3 dvec4 bvec2 bvec3 bvec4 ivec2 ivec3
    ivec4 uvec2 uvec3 uvec4 mat2 mat3 mat4 mat2x2 mat2x3 mat2x4 mat3x2 mat3x3 mat3x4 mat4x2 mat4x3
    mat4x4 lowp mediump highp precision sampler2D sampler3D image2D uimage2D iimage2D
    define undef if ifdef ifndef elif endif error pragma extension version line defined
    radians degrees sin cos tan asin acos atan sinh cosh tanh asinh acosh atanh pow exp log exp2
    log2 sqrt inversesqrt abs sign floor trunc round roundEven ceil fract mod modf min max clamp
    mix step smoothstep isnan isinf floatBitsToInt floatBitsToUint intBitsToFloat uintBitsToFloat
    fma frexp ldexp packHalf2x16 unpackHalf2x16 packUnorm2x16 unpackUnorm2x16 packUnorm4x8
    unpackUnorm4x8 length distance dot cross normalize faceforward reflect refract
    matrixCompMult outerProduct transpose determinant inverse lessThan lessThanEqual greaterThan
    greaterThanEqual equal notEqual any all not bitfieldExtract bitfieldInsert bitfieldReverse
    bitCount findLSB findMSB textureSize texture textureLod textureOffset texelFetch
    texelFetchOffset textureGather textureGatherOffset textureGrad imageSize imageLoad imageStore
    barrier memoryBarrier memoryBarrierShared groupMemoryBarrier atomicAdd atomicMin atomicMax
    atomicAnd atomicOr atomicXor atomicExchange atomicCompSwap dFdx dFdy fwidth
    hook main out_image frame random input_size target_size tex_offset
'''.split())
_PROVIDED = re.compile(r'(?:HOOKED|LUMA|CHROMA|MAIN|OUTPUT|NATIVE|RGB|LINEAR|SIGMOID|PREKERNEL|POSTKERNEL'
                       r'|SCALED|ALPHA|XYZ|LUXACRIS_[A-Z0-9_]+?|LUXACRIS_X\d+)(?:_(?:' + '|'.join(_TEXTURE_SUFFIXES) + r'))?'
                       r'|gl_\w+')
_SWIZZLE = re.compile(r'[xyzw]{1,4}|[rgba]{1,4}|[stpq]{1,4}')
# A number first (so 1e-9 and 0x1000u stay whole), else a name, with the '.' of a member access.
_TOKEN = re.compile(r'(?P<num>0[xX][0-9A-Fa-f]+[uU]?|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[uUfF]?)'
                    r'|(?P<dot>\.\s*)?(?P<name>[A-Za-z_]\w*)')
_STRUCT = re.compile(r'\bstruct\s+\w+\s*\{([^}]*)\}')
_VAR = re.compile(r'^(//!VAR\s+\w+\s+)(\w+)(.*)$')
_PARAM = re.compile(r'//!PARAM\s+(\w+)')


def _param_names(lines):
    """The names of a shader text's //!PARAM blocks, from its lines (mpv's glsl-shader-opts sets a parameter by
    its name)."""
    return {m[1] for m in map(_PARAM.match, lines) if m}


def kept_name(name):
    """Whether neutral_names keeps `name` (GLSL_WORDS, libplacebo's names, the shader's own textures)."""
    return name in GLSL_WORDS or bool(_PROVIDED.fullmatch(name))


def _code_lines(lines):
    """(line, is code) for each line: comments and directives are not code, nor a //!TEXTURE or
    //!BUFFER block's data (the lines after its directives, up to a blank line)."""
    data = False
    for line in lines:
        if line.startswith('//!'):
            data = line.startswith(('//!TEXTURE', '//!BUFFER')) or (data and not line.startswith('//!HOOK'))
            yield line, False
        elif line.startswith('//') or (data and line.strip()):
            yield line, False
        else:
            data = False
            yield line, True


def _members(code):
    names = set()
    for body in _STRUCT.findall(code):
        for decl in body.split(';'):
            parts = decl.replace(',', ' , ').split()
            if len(parts) > 1:
                names |= {re.sub(r'\[.*', '', p) for p in parts[1:] if p != ','}
    return names


def neutral_names(text, prefix='n'):
    """`text` with the shader's own names (functions, variables, macros, structs and their members,
    storage buffer members) replaced by prefix + a number, in order of first appearance; comment
    lines, //! directives other than //!VAR, numbers, swizzles, kept_name names and the names of its
    //!PARAM blocks stay. The result compiles to the same programs. A parameter named like the new names
    (prefix + a number) is refused: one of the shader's own names would get its name."""
    lines = list(_code_lines(text.split('\n')))
    params = _param_names(line for line, _ in lines)
    code = '\n'.join(line for line, is_code in lines if is_code)
    members = _members(code)
    clash = {m for m in members if _SWIZZLE.fullmatch(m)}
    if clash:
        raise ValueError(f'struct members named like swizzles cannot be renamed safely: {sorted(clash)}')
    taken = sorted(p for p in params if re.fullmatch(re.escape(prefix) + r'\d+', p))
    if taken:
        raise ValueError(f'parameters named like the neutral names cannot keep their names: {taken}')
    table = {}

    def new(name):
        if name not in table:
            table[name] = f'{prefix}{len(table)}'
        return table[name]

    def token(m):
        name = m['name']
        if name is None or kept_name(name) or name in params or (m['dot'] is not None and name not in members):
            return m[0]
        return (m['dot'] or '') + new(name)

    out = []
    for line, is_code in lines:
        var = _VAR.match(line)
        if var:
            line = var[1] + (var[2] if kept_name(var[2]) else new(var[2])) + var[3]
        elif is_code:
            line = _TOKEN.sub(token, line)
        out.append(line)
    return '\n'.join(out)


def own_names(text):
    """The names in a shader's code that neutral_names would rename (none in a neutral shader
    beyond prefix + number)."""
    params = _param_names(text.split('\n'))
    code = '\n'.join(line[len('//!VAR'):] if line.startswith('//!VAR') else line
                     for line, is_code in _code_lines(text.split('\n')) if is_code or line.startswith('//!VAR'))
    found = set()
    for m in _TOKEN.finditer(code):
        if (m['name'] and not kept_name(m['name']) and m['name'] not in params
                and not (m['dot'] is not None and _SWIZZLE.fullmatch(m['name']))):
            found.add(m['name'])
    return found


def write_once(path, text):
    """Write `text` to `path` through a temporary file of this writer's own (pid and a random part): two
    players, or two test workers, writing the same shader at once never share a temporary file. Losing
    the final replace to the other writer is fine when its file is there (the content is the same: the
    names carry a content hash). A write that fails leaves no temporary file behind."""
    path = Path(path)
    try:
        atomic_file.write_text(path, text, newline='\n')
    except OSError:
        if not path.is_file():
            raise


# The shader folder's bound (prune): the generated shaders are named per source size, model, threshold and
# build, so the folder only grows. Above CACHE_LIMIT bytes the least recently used go first; each is made
# again (the same text) when a player needs it. A file used or written in the last KEEP_S stays.
CACHE_LIMIT = 1 << 30
KEEP_S = 24 * 3600


_MARK = {}                      # 'queue', 'thread': the one thread that sets the times mark_used asks for
_MARK_LOCK = threading.Lock()   # its start, and the marks still waiting (_PENDING)
_PENDING = {}                   # a marked path (_key) -> its marks not set yet: prune leaves the file alone
EXIT_WAIT_S = 5.0               # at exit, the marks still waiting get this long


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _marker_queue():
    """The marker's queue, its thread started (again, if it ended): with _MARK_LOCK held."""
    if not _MARK:
        import atexit
        import queue
        _MARK['queue'] = queue.SimpleQueue()
        atexit.register(marks_set, EXIT_WAIT_S)
    thread = _MARK.get('thread')
    if thread is None or not thread.is_alive():
        thread = _MARK['thread'] = threading.Thread(target=_marker, args=(_MARK['queue'],),
                                                    name='luxacris-shader-mark', daemon=True)
        thread.start()
    return _MARK['queue'], thread


def mark_used(path):
    """`path` is loaded now: the newest for prune (its last write time, set to the time of this call). The
    time is set on a thread of its own, in the order asked: it is a write to the disk, which held the GUI
    thread 20-90 ms at a file change. Until it is set, prune does not remove the file; marks still waiting
    when the player quits are set before it exits (EXIT_WAIT_S)."""
    now = time.time()
    key = _key(path)
    with _MARK_LOCK:
        _PENDING[key] = _PENDING.get(key, 0) + 1
        marks, _ = _marker_queue()
        marks.put((path, now))


def _marker(marks):
    while True:
        path, now = marks.get()
        if now is None:
            path.set()      # marks_set's event: every mark asked before it is set
            continue
        try:
            os.utime(path, (now, now))
        except Exception:
            pass            # gone, read-only, anything else: prune may take it, it is made again; the thread goes on
        finally:
            key = _key(path)
            with _MARK_LOCK:
                if _PENDING.get(key, 0) > 1:
                    _PENDING[key] -= 1
                else:
                    _PENDING.pop(key, None)


def marks_set(timeout=None):
    """Wait until the times mark_used asked for so far are set (at exit; tests). True when they are; False
    after `timeout` seconds. A marker thread that ended is started again, and the wait never outlives it."""
    with _MARK_LOCK:
        if not _MARK:
            return True
        marks, thread = _marker_queue()
        done = threading.Event()
        marks.put((done, None))
    end = None if timeout is None else time.monotonic() + timeout
    while not done.wait(0.1 if end is None else max(0.0, min(0.1, end - time.monotonic()))):
        if not thread.is_alive() or (end is not None and time.monotonic() >= end):
            return done.is_set()
    return True


def prune(folder, limit=CACHE_LIMIT, keep_s=KEEP_S, now=None):
    """Bound the generated shaders directly in `folder` (*.glsl; not its subfolders) to `limit` bytes,
    the least recently used (mark_used, else written) first, and remove the temporary files (*.tmp)
    a cut-short write left there; nothing used or written in the last `keep_s` seconds goes. Returns the
    paths removed; a file that cannot be removed (in use) stays."""
    folder, now = Path(folder), time.time() if now is None else now
    try:
        files = [(p, p.stat()) for p in folder.iterdir() if p.suffix in ('.glsl', '.tmp') and p.is_file()]
    except OSError:
        return []
    removed = []

    def remove(path):
        # its time read again just before: one used or written since the scan stays, and one marked used
        # whose time is not set yet (mark_used; the lock holds a new mark back until the file is gone)
        with _MARK_LOCK:
            if _PENDING.get(_key(path)):
                return False
            try:
                if now - path.stat().st_mtime < keep_s:
                    return False
                path.unlink()
            except OSError:
                return False
        removed.append(path)
        return True
    for path, stat in files:
        if path.suffix == '.tmp' and now - stat.st_mtime >= keep_s:
            remove(path)
    shaders = sorted(((p, s) for p, s in files if p.suffix == '.glsl'), key=lambda item: item[1].st_mtime)
    total = sum(s.st_size for _, s in shaders)
    for path, stat in shaders:
        if total <= limit or now - stat.st_mtime < keep_s:
            break
        if remove(path):
            total -= stat.st_size
    return removed


_PRUNED = set()


def prune_once(folder):
    """prune(folder) once per process, in a thread of its own: the GUI thread waits for the disk only when it
    marks a shader used (mark_used) while prune removes a file, for that one removal."""
    key = str(Path(folder))
    if key in _PRUNED:
        return
    _PRUNED.add(key)
    threading.Thread(target=prune, args=(folder,), name='luxacris-shader-prune', daemon=True).start()


# The hook interface (docs/plugins/hook-interface.md): a block of `// Key: value` comment lines at the
# top of every generated shader, before its first //! directive (mpv and libplacebo skip that part, so
# it never reaches a GPU program). HOOK_INTERFACE is the interface's version.
HOOK_INTERFACE = 1
# libplacebo's names for the images of the frame a user shader may hook or bind, in pipeline order
# (CONVERTED: our build's libplacebo, its patch 0017; the *_PREGRAIN planes, before the film grain: its 0018).
STAGES = ('HOOKED', 'RGB_PREGRAIN', 'LUMA_PREGRAIN', 'CHROMA_PREGRAIN', 'RGB', 'LUMA', 'CHROMA', 'ALPHA', 'XYZ',
          'CHROMA_SCALED', 'ALPHA_SCALED', 'NATIVE', 'DOVI_COMPOSED', 'MAIN', 'LINEAR', 'SIGMOID', 'PREKERNEL',
          'POSTKERNEL', 'SCALED', 'CONVERTED', 'PREOUTPUT', 'OUTPUT')
# the frames after this one: the next frame's planes (our build's libplacebo, its patch 0013), and the frames
# ahead as the chain renders them up to the output stage (its 0016 and 0021)
NEXT_PLANES = ('NEXT_LUMA', 'NEXT_CHROMA', 'NEXT_OUTPUT', 'NEXT2_OUTPUT', 'NEXT3_OUTPUT')
FIELD = re.compile(r'^// ([A-Z][A-Za-z0-9-]*): (.*)$')
REPEATED = ('Option', 'Param')      # the only fields that may appear more than once (in order); any other once
CHROMA_LAYOUTS = {(2, 2): '4:2:0', (2, 1): '4:2:2', (1, 1): '4:4:4'}
SIGNALS = {'sdr': 'SDR', 'hdr': 'HDR', 'pq': 'PQ', 'hlg': 'HLG'}
# Searched without ^ and re.M (a literal start is about 20 times faster on a 1 MB shader); the callers
# keep the matches that begin a line.
_DIRECTIVE = re.compile(r'//!(\w+)[ \t]*([^\n]*)')
_EXTENSION = re.compile(r'#extension[ \t]+(\w+)[ \t]*:[ \t]*require\b')
_TIMES = re.compile(r'HOOKED\.[wh](?: (\d+) \*)?')


def _blocks(text):
    """Each run of consecutive //! lines as a list of (word, rest)."""
    blocks, end = [], None
    for m in _DIRECTIVE.finditer(text):
        if m.start() and text[m.start() - 1] != '\n':
            continue
        if m.start() != end:
            blocks.append([])
        blocks[-1].append((m[1], m[2].rstrip()))
        end = m.end() + 1
    return blocks


def _scale(width, height):
    """How a pass sizes what it writes: '1x' the hooked size, 'Nx' N times it on both axes, 'output'
    the output's size, 'sized' anything else."""
    sizes = [s for s in (width, height) if s]
    if any('OUTPUT.' in s for s in sizes):
        return 'output'
    times = {(m[1] or '1') if m else None for m in map(_TIMES.fullmatch, sizes)} or {'1'}
    if None in times or len(times) > 1 or (len(sizes) == 1 and times != {'1'}):
        return 'sized'
    return f'{times.pop()}x'


def hook_interface(text):
    """The interface of a shader text's passes, read from its //! directives: {'Hooks', 'Reads',
    'Writes', 'Requires': [token ...], 'Param': [line ...]} (the field values of interface_header)."""
    hooks, reads, params, words = [], set(), [], set()
    writes = {}         # target: the sizes its passes write, in order (alternatives under //!WHEN)
    for block in _blocks(text):
        kinds = [word for word, _ in block]
        words.update(kinds)
        if 'PARAM' in kinds:
            d = dict(block)
            kind = d.get('TYPE', 'float').split()
            low, high = d.get('MINIMUM'), d.get('MAXIMUM')
            span = f' {low or ""}..{high or ""}' if low or high else ''
            params.append(f'{d["PARAM"]} {kind[-1]}{span}{" dynamic" if "DYNAMIC" in kind else ""}')
        if 'HOOK' not in kinds:
            continue
        targets = [rest for word, rest in block if word == 'HOOK']
        hooks += [t for t in targets if t not in hooks]
        reads.update(rest for word, rest in block if word == 'BIND' and (rest in STAGES or rest in NEXT_PLANES))
        d = dict(block)
        save = d.get('SAVE')
        for target in ([save] if save in STAGES else targets if save is None or save in targets else ()):
            scales = writes.setdefault(target, [])
            scale = _scale(d.get('WIDTH'), d.get('HEIGHT'))
            if scale not in scales:
                scales.append(scale)
    requires = ['gpu-next'] + [w for w, word in (('compute', 'COMPUTE'), ('buffer', 'BUFFER'),
                                                 ('texture', 'TEXTURE'), ('param', 'PARAM')) if word in words]
    extensions = list(dict.fromkeys(m[1] for m in _EXTENSION.finditer(text)
                                    if not text[text.rfind('\n', 0, m.start()) + 1:m.start()].strip()))
    if 'GL_KHR_cooperative_matrix' in extensions:
        requires.append('vulkan')       # libplacebo offers cooperative matrices on Vulkan only
    order = {s: i for i, s in enumerate(STAGES)}
    order.update({s: len(STAGES) + i for i, s in enumerate(NEXT_PLANES)})      # the next frame's after this one's
    return {'Hooks': sorted(hooks, key=lambda s: order.get(s, len(order))),
            'Reads': sorted(reads, key=order.get),
            'Writes': [t if s == ['1x'] else f'{t}:{"|".join(s)}'
                       for t, s in sorted(writes.items(), key=lambda i: order.get(i[0], len(order)))],
            'Requires': requires + extensions, 'Param': params}


def made_for(sizes=(), bits=None, sub=None, signal=None):
    """The Made-For tokens: the hooked image's sizes (luma size for LUMA and CHROMA hooks), the bit
    depth (the video's for plane hooks, the output's for OUTPUT hooks), the video's chroma layout and
    its signal (SDR, HDR, PQ, HLG or mpv's transfer name)."""
    tokens = [f'{w}x{h}' for w, h in sizes]
    if bits:
        tokens.append(f'{int(bits)}-bit')
    if sub:
        tokens.append(CHROMA_LAYOUTS[tuple(sub)])
    if signal:
        tokens.append(SIGNALS.get(str(signal).lower(), str(signal).lower()))
    return tokens


def interface_header(text, plugin, made=(), options=(), version=None):
    """The hook-interface block of shader text `text` (its passes, with or without this header), one
    string of `// Key: value` lines ending in a newline. plugin: the plugin's name; made: made_for()
    tokens; options: (name, value, every value) of each option the file was made with; version: the
    plugin's own version, if it has one."""
    lines = [f'LuxAcris-Hook-Interface: {HOOK_INTERFACE}', f'Plugin: {plugin}']
    if version is not None:
        lines.append(f'Plugin-Version: {version}')
    lines.append(f'Made-For: {" ".join(made) or "any"}')
    for name, value, values in options:
        if value not in values:
            raise ValueError(f'{plugin}: {name}={value} is not one of {values}')
        lines.append(f'Option: {name}={value} ({"|".join(values)})')
    found = hook_interface(text)
    lines += [f'{key}: {" ".join(found[key]) or "none"}' for key in ('Hooks', 'Reads', 'Writes', 'Requires')]
    lines += [f'Param: {line}' for line in found['Param']]
    block = ''.join(f'// {line}\n' for line in lines)
    if '//!' in block or '\n\n' in block:
        raise ValueError(f'{plugin}: a header field may not hold //! or a line break')
    return block


def with_header(text, plugin, made=(), options=(), version=None):
    """`text` with its interface_header after its leading comment lines (the licence and the title)."""
    i = 0
    while text.startswith('//', i) and not text.startswith('//!', i) and text.find('\n', i) >= 0:
        i = text.find('\n', i) + 1
    return text[:i] + interface_header(text, plugin, made, options, version) + text[i:]


def passes(text):
    """What mpv and libplacebo read of a shader text: from its first //! directive on (libplacebo skips
    what comes before it, so the header never reaches a GPU program)."""
    i = text.find('//!')
    return text[i:] if i >= 0 else ''


def read_header(text):
    """The header fields of a generated shader (the `// Key: value` lines before its first //!
    directive): {key: value}, the REPEATED keys as lists."""
    fields = {key: [] for key in REPEATED}
    for line in text.split('\n'):
        if line.startswith('//!'):
            break
        m = FIELD.match(line)
        if m:
            if m[1] in REPEATED:
                fields[m[1]].append(m[2])
            elif m[1] in fields:
                raise ValueError(f'{m[1]} appears twice in the header')
            else:
                fields[m[1]] = m[2]
    return fields
