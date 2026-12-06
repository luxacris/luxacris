# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Your shaders: the user's own mpv shaders in both desktop players (design 11.32; no Qt).

One parser and one model, read by every view of them (the Your shaders window, the Post-processing
row, the browser's read-only page, Playback info, the Playback log), by Shader.chroma_conflict,
picture_status.shader_hooks and user_shaders.descriptions:

* ``parse(text)``: a Shader: its passes (//!HOOK, //!BIND, //!SAVE, //!DESC, //!WHEN, //!WIDTH,
  //!HEIGHT, //!OFFSET, //!COMPONENTS, //!COMPUTE), textures (//!TEXTURE), buffers (//!BUFFER) and
  parameters (//!PARAM), read as libplacebo reads them (a block is a run of //! lines, leading blanks
  ignored; what comes before the first //! is skipped), with what it cannot read in ``problems``.
* ``sizing(shader)``: what the shader does to the picture's size, from its //!WIDTH, //!HEIGHT and
  //!WHEN expressions (mpv's RPN) evaluated at two probe sizes.
* Placements (``PLACEMENTS``): Source, Doubler · in place of Double, After scaling, Output. Each takes
  the hooks that run there (``PLACEMENT_HOOKS``) and is a stage of config.PIPELINE (``STAGES``); a
  shader whose hooks or sizes do not fit its placement is off with the reason (``placement_problem``),
  never moved. A doubler gets the Rescale gate added to every pass's //!WHEN (``gated_text``), so it
  runs exactly where Double would.
* Parameter values (``with_values``): the values the user set for a shader's //!PARAM numbers become
  the defaults of the text that runs, so a changed value is a new text, checked on this GPU before it runs.
* ``Entry`` and ``evaluate``: a listed shader and what runs: 'on' with its placement, or off with the
  reason (off by the user, the file, a parse problem, the player's own shader, a duplicate, the placement,
  another doubler, a failure in the player, the crash marker, the check on this GPU and its limits).
* The check on this GPU (user_shader_check runs it): its verdicts (``Verdict``) are kept per shader
  text, GPU and API; ``COMPILE_LIMIT_S`` and ``FRAME_LIMIT_MS`` are its limits.
* The crash marker (``trial_marker``, ``stale_trial``): written before a shader is first tried and
  cleared once it ran; found at the next start with its writer gone, the shader is off with the reason.
"""
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time

from . import app_ids

# libplacebo's names for the images a user shader may hook, in the order it runs them: shader_write.STAGES
# without HOOKED and without the stages only the player's own build has (CONVERTED, the *_PREGRAIN
# stages), which the player keeps for its own shaders.
HOOKS = ('RGB', 'LUMA', 'CHROMA', 'ALPHA', 'XYZ', 'CHROMA_SCALED', 'ALPHA_SCALED', 'NATIVE', 'MAINPRESUB',
         'MAIN', 'LINEAR', 'SIGMOID', 'PREKERNEL', 'POSTKERNEL', 'SCALED', 'PREOUTPUT', 'OUTPUT')
# Textures every pass may name besides the hooks (and the textures and buffers of the shader itself).
BUILTIN_TEXTURES = frozenset(HOOKS) | {'HOOKED', 'NATIVE_CROPPED'}
BEFORE_SCALER = frozenset(HOOKS[:HOOKS.index('PREKERNEL') + 1])

PLACEMENTS = ('source', 'doubler', 'scaled', 'output')
PLACEMENT_NAMES = {'source': 'Source', 'doubler': 'Doubler · in place of Double', 'scaled': 'After scaling',
                   'output': 'Output'}
# Short forms for Playback info and the Playback log.
PLACEMENT_SHORT = {'source': 'source', 'doubler': 'doubler', 'scaled': 'after scaling', 'output': 'output'}
# The config.PIPELINE stage of each placement: Source after the plugins that clean the source and before
# the chroma and size stages; a doubler right after Double's place (Double is then off); After scaling
# after Downscale; Output after Sharpen and before Dither, which stays last.
STAGES = {'source': 'custom', 'doubler': 'custom_double', 'scaled': 'custom_scaled', 'output': 'custom_output'}
PLACEMENT_HOOKS = {
    'source': BEFORE_SCALER,
    'doubler': BEFORE_SCALER,
    'scaled': frozenset({'POSTKERNEL', 'SCALED'}),
    'output': frozenset({'PREOUTPUT', 'OUTPUT'}),
}

# The check on this GPU (user_shader_check): one run of the shader alone, off-screen, on a generated 8-bit
# 4:2:0 SDR clip, as (clip size, output size). First 1920x1080 shown at 3840x2160, so a source shader runs at
# 1080p, a doubler doubles it, and an After scaling or Output shader runs at 2160p; a shader none of whose
# passes run there (its own //!WHEN: one for pictures shown smaller, say) is checked again at 3840x2160
# shown at 1920x1080 and judged there.
CHECK_SIZES = (((1920, 1080), (3840, 2160)), ((3840, 2160), (1920, 1080)))
# A first compile may take as long as the player's own longest first compile measured on this GPU (RX 9070 XT,
# the first-launch preparation, design 11.22: Vulkan up to 3.4 s an item, Direct3D 11 Double
# 24.7 s), so a shader of the user's never stops the picture longer than the player's own do. The time is
# from the clip's load to the first frame with every one of its passes (mpv's start not counted).
COMPILE_LIMIT_S = {'vulkan': 3.4, 'd3d11': 24.7}
DEFAULT_COMPILE_LIMIT_S = max(COMPILE_LIMIT_S.values())       # another renderer: the longer one
# A frame of film at 23.976 fps: a shader that takes longer at the check's sizes keeps no film at that
# size in real time on this GPU, whatever else runs.
FRAME_LIMIT_MS = round(1000 / 23.976, 1)
# Timer samples of its passes that make a reading (quality_tiers.MIN_SAMPLES); the check waits at most
# CHECK_TIMEOUT_S for each of its two loads of the clip (the first, compiling, and the one it judges),
# the compile limit's wait included, counted from the load (mpv's start is not counted).
CHECK_SAMPLES = 8
CHECK_TIMEOUT_S = 60

SHARED_SCOPE = app_ids.YOUR_SHADERS_SCOPE      # QSettings both desktop players share: the list, verdicts, runs
SETTINGS_KEY = 'userShaders'                # the list (JSON), shared
VERDICTS_KEY = 'userShaderChecks'           # the check's verdicts (JSON), shared
PLAYED_KEY = 'userShadersPlayed'            # texts that have run in a player's own mpv on this PC, shared
TRIAL_KEY = 'userShaderTrial'               # the crash marker (JSON), in each player's own settings
MAX_VERDICTS = 64                           # verdicts kept (a storage bound)

_RPN_OPS = {'+', '-', '*', '/', '%', '>', '<', '=', '!'}
_NUMBER = re.compile(r'^(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$')
_SIZE_WORD = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)\.(w|h|width|height)$')
_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
LF, CRLF = chr(10), chr(13) + chr(10)
BOM = chr(0xFEFF)


# ------------------------------------------------------------------------------------------ the parser

@dataclass(frozen=True)
class Pass:
    hooks: tuple
    desc: str = ''
    binds: tuple = ()
    save: str | None = None
    width: str | None = None
    height: str | None = None
    when: str | None = None
    offset: str | None = None
    components: int | None = None
    compute: tuple | None = None
    line: int = 0               # the line of its first directive (1-based)

    @property
    def sized(self):
        """The pass sets its own size (//!WIDTH or //!HEIGHT)."""
        return self.width is not None or self.height is not None

    @property
    def writes(self):
        """The image it writes: its //!SAVE, else what it hooks (each hook)."""
        return (self.save,) if self.save else self.hooks


@dataclass(frozen=True)
class Texture:
    name: str
    size: tuple = ()
    format: str = ''
    filter: str = ''
    border: str = ''
    storage: bool = False
    line: int = 0


@dataclass(frozen=True)
class Buffer:
    name: str
    vars: tuple = ()
    storage: bool = False
    line: int = 0


@dataclass(frozen=True)
class Param:
    name: str
    type: str = 'float'
    dynamic: bool = False
    desc: str = ''
    minimum: str | None = None
    maximum: str | None = None
    default: str = ''
    line: int = 0
    enum: bool = False          # //!TYPE ENUM: its body lists names, the first is chosen


@dataclass(frozen=True)
class Shader:
    passes: tuple = ()
    textures: tuple = ()
    buffers: tuple = ()
    params: tuple = ()
    problems: tuple = ()        # what libplacebo would not read, in plain words
    key: str = ''               # content_key of the text

    @property
    def hooks(self):
        """Every hook of its passes, in libplacebo's order."""
        found = {h for p in self.passes for h in p.hooks}
        return tuple(h for h in HOOKS if h in found)

    def names(self):
        """The names its passes, textures and buffers carry (//!DESC, //!SAVE, //!TEXTURE, //!BUFFER), as
        libplacebo's messages and mpv's vo-passes show them."""
        found = [p.desc for p in self.passes if p.desc]
        found += [p.save for p in self.passes if p.save and p.save not in BUILTIN_TEXTURES]
        found += [t.name for t in self.textures] + [b.name for b in self.buffers]
        return tuple(dict.fromkeys(found))

    def descriptions(self):
        """The //!DESC of its passes, in order (a pass without one is left out)."""
        return [p.desc for p in self.passes if p.desc]

    def chroma_conflict(self):
        """A pass on the CHROMA hook, or a pass on LUMA that writes the luma plane at its own size (a pass
        that saves another texture leaves the luma as it is): Chroma is then off, said
        (chroma.CUSTOM)."""
        return any('CHROMA' in p.hooks or ('LUMA' in p.hooks and p.sized and p.save in (None, 'LUMA'))
                   for p in self.passes)

    def stages(self, known):
        """The stages libplacebo runs it at, from the `known` names: each pass's hooks, the stages it binds
        and the stages its //!WIDTH, //!HEIGHT and //!WHEN read the size of (OUTPUT excepted, always
        there), and 'resizes a plane' for a plane hook (`planes`) with its own size: see
        picture_status.shader_hooks."""
        found = set()
        for p in self.passes:
            found |= set(p.hooks) & known
            found |= (set(p.binds) & known) - {'OUTPUT'}
            for expr in (p.width, p.height, p.when):
                found |= ({m[1] for m in map(_SIZE_WORD.match, (expr or '').split()) if m} & known) - {'OUTPUT'}
        return found


def content_key(text):
    """SHA-256 of a shader's text with Windows line ends read as Unix ones: the same shader saved twice."""
    return hashlib.sha256(text.removeprefix(BOM).replace('\r\n', '\n').encode('utf-8', 'surrogatepass')).hexdigest()


def _rpn_problem(expr, params):
    """Why mpv's RPN expression `expr` cannot be read ('' when it can)."""
    words = expr.split()
    if not words:
        return 'is empty'
    depth = 0
    for word in words:
        if word in _RPN_OPS:
            need = 1 if word == '!' else 2
            if depth < need:
                return f'has "{word}" without its operands'
            depth -= need - 1
        elif _NUMBER.match(word) or _SIZE_WORD.match(word) or (word in params):
            depth += 1
        else:
            return f'has "{word}", which is not a number, a size or a parameter'
    return '' if depth == 1 else 'does not come to one value'


def directive(raw):
    """(word, rest) of a '//!WORD rest' line, as libplacebo splits it: at the first run of spaces or tabs."""
    parts = raw.strip()[3:].split(None, 1)
    return (parts[0] if parts else ''), (parts[1].strip() if len(parts) > 1 else '')


def parse(text):
    """The Shader of a user shader's text (see the module's docstring). Never raises."""
    text = text.removeprefix(BOM)       # a UTF-8 byte order mark, as Windows editors save one
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    blocks, block = [], None            # [(first line, [(word, rest, line)], body lines)]
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if line.startswith('//!'):
            if block is None or block[2]:
                block = (number, [], [])
                blocks.append(block)
            word, rest = directive(line)
            block[1].append((word, rest, number))
        elif block is not None:
            block[2].append(raw)
    passes, textures, buffers, params, problems = [], [], [], [], []
    param_names = set()
    for first, header, body in blocks:
        kind = header[0][0]
        if kind == 'PARAM':
            fields = {'line': first}
            for word, rest, number in header:
                if word == 'PARAM':
                    fields['name'] = rest
                elif word == 'TYPE':
                    kinds = rest.split()
                    fields['dynamic'] = 'DYNAMIC' in kinds
                    fields['enum'] = 'ENUM' in kinds
                    fields['type'] = kinds[-1] if kinds else 'float'
                elif word in ('DESC', 'MINIMUM', 'MAXIMUM'):
                    fields[word.lower()] = rest
                else:
                    problems.append(f'line {number}: //!{word} does not belong to a parameter')
            fields['default'] = '\n'.join(body).strip()
            if not _NAME.match(fields.get('name', '')):
                problems.append(f'line {first}: a parameter without a name')
            else:
                param_names.add(fields['name'])
                params.append(Param(**fields))
            continue
        if kind == 'TEXTURE':
            fields = {'line': first}
            for word, rest, number in header:
                if word == 'TEXTURE':
                    fields['name'] = rest
                elif word == 'SIZE':
                    try:
                        fields['size'] = tuple(int(v) for v in rest.split())
                    except ValueError:
                        problems.append(f'line {number}: //!SIZE {rest} is not a size')
                elif word in ('FORMAT', 'FILTER', 'BORDER'):
                    fields[word.lower()] = rest
                elif word == 'STORAGE':
                    fields['storage'] = True
                else:
                    problems.append(f'line {number}: //!{word} does not belong to a texture')
            if not _NAME.match(fields.get('name', '')):
                problems.append(f'line {first}: a texture without a name')
                continue
            if not fields.get('size') or not 1 <= len(fields['size']) <= 3:
                problems.append(f'line {first}: texture {fields["name"]} has no //!SIZE')
            if not fields.get('format'):
                problems.append(f'line {first}: texture {fields["name"]} has no //!FORMAT')
            textures.append(Texture(**fields))
            continue
        if kind == 'BUFFER':
            fields = {'line': first, 'vars': []}
            for word, rest, number in header:
                if word == 'BUFFER':
                    fields['name'] = rest
                elif word == 'VAR':
                    fields['vars'].append(rest)
                elif word == 'STORAGE':
                    fields['storage'] = True
                else:
                    problems.append(f'line {number}: //!{word} does not belong to a buffer')
            fields['vars'] = tuple(fields['vars'])
            if not _NAME.match(fields.get('name', '')):
                problems.append(f'line {first}: a buffer without a name')
                continue
            buffers.append(Buffer(**fields))
            continue
        fields = {'line': first, 'hooks': [], 'binds': []}
        for word, rest, number in header:
            if word == 'HOOK':
                fields['hooks'].append(rest)
                if rest not in HOOKS:
                    problems.append(f'line {number}: //!HOOK {rest or "(nothing)"}: mpv has no such hook')
            elif word == 'BIND':
                fields['binds'].append(rest)
            elif word in ('SAVE', 'DESC', 'WIDTH', 'HEIGHT', 'WHEN', 'OFFSET'):
                fields[word.lower()] = rest
            elif word == 'COMPONENTS':
                try:
                    fields['components'] = int(rest)
                except ValueError:
                    fields['components'] = 0
                if not 1 <= fields['components'] <= 4:
                    problems.append(f'line {number}: //!COMPONENTS {rest} is not 1 to 4')
            elif word == 'COMPUTE':
                try:
                    fields['compute'] = tuple(int(v) for v in rest.split())
                except ValueError:
                    fields['compute'] = ()
                if len(fields['compute']) not in (2, 4):
                    problems.append(f'line {number}: //!COMPUTE {rest} is not a block size')
            else:
                problems.append(f'line {number}: //!{word} is not an mpv shader directive')
        if not fields['hooks']:
            problems.append(f'line {first}: a pass without //!HOOK')
        fields['hooks'], fields['binds'] = tuple(fields['hooks']), tuple(fields['binds'])
        passes.append((Pass(**fields), header))
    for p, header in passes:
        for sized in ('WIDTH', 'HEIGHT', 'WHEN'):
            expr = getattr(p, sized.lower())
            if expr is not None:
                why = _rpn_problem(expr, param_names)
                if why:
                    number = next(n for w, _, n in reversed(header) if w == sized)   # the one that counts: the last
                    problems.append(f'line {number}: //!{sized} {why}')
    passes = tuple(p for p, _ in passes)
    if not passes:
        problems.append('no //!HOOK pass')
    return Shader(passes, tuple(textures), tuple(buffers), tuple(params), tuple(dict.fromkeys(problems)),
                  content_key(text))


def descriptions(path):
    """The pass names of a shader file: the //!DESC of each pass (a block of //! lines with a //!HOOK;
    parameters and textures have descriptions too), read by parse(); [] for a file that cannot be read.
    For the plugins' shaders made outside the player (luxacris.plugin_shaders: the test pack's and the
    golden-frame tests')."""
    text, shader = read(path)
    return [] if text is None else shader.descriptions()


# The largest file read as a shader: far above any mpv shader (the plugins' largest is about 5 MB), so a
# video or another big file picked by mistake is refused at once, never read whole.
MAX_BYTES = 16 * 1024 * 1024


def read(path):
    """(text, Shader) of a shader file, or (None, why) when it cannot be read: missing, unreadable, larger
    than MAX_BYTES, or not text (a NUL byte)."""
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None, 'file not found'
    except OSError as error:
        return None, f'the file cannot be read ({error.strerror or error})'
    except (ValueError, MemoryError) as error:     # a NUL in the path; a file too big to hold
        return None, f'the file cannot be read ({error or type(error).__name__})'
    if len(data) > MAX_BYTES:
        return None, f'not an mpv shader: larger than {MAX_BYTES // (1024 * 1024)} MB'
    if b'\0' in data:
        return None, 'not an mpv shader: not a text file'
    # as a text-mode read gives it: without a BOM, every line end (CRLF, a lone CR) a LF
    text = data.decode('utf-8', errors='replace').removeprefix(BOM).replace(CRLF, LF).replace(CRLF[0], LF)
    return text, parse(text)


# ------------------------------------------------------------------------------------- sizes and RPN

def evaluate_rpn(expr, sizes, params=None):
    """mpv's RPN expression `expr` with `sizes` {texture: (w, h)} and `params` {name: value}; None
    where it names a texture or parameter that is not given, or cannot be evaluated (a user's file never
    makes it raise)."""
    try:
        return _evaluate_rpn(expr, sizes, params)
    except (ArithmeticError, ValueError):
        return None


def _evaluate_rpn(expr, sizes, params):
    stack = []
    params = params or {}
    for word in expr.split():
        if word in _RPN_OPS:
            if word == '!':
                if not stack:
                    return None
                stack.append(0.0 if stack.pop() else 1.0)
                continue
            if len(stack) < 2:
                return None
            b, a = stack.pop(), stack.pop()
            if word == '+':
                stack.append(a + b)
            elif word == '-':
                stack.append(a - b)
            elif word == '*':
                stack.append(a * b)
            elif word == '/':
                stack.append(a / b if b else math.inf)
            elif word == '%':
                stack.append(math.fmod(a, b) if b and math.isfinite(a) and math.isfinite(b) else math.nan)
            elif word == '>':
                stack.append(1.0 if a > b else 0.0)
            elif word == '<':
                stack.append(1.0 if a < b else 0.0)
            else:
                stack.append(1.0 if a == b else 0.0)
            continue
        if _NUMBER.match(word):
            stack.append(float(word))
            continue
        m = _SIZE_WORD.match(word)
        if m:
            size = sizes.get(m[1])
            if size is None:
                return None
            stack.append(float(size[0] if m[2] in ('w', 'width') else size[1]))
            continue
        if word in params:
            stack.append(float(params[word]))
            continue
        return None
    return stack[0] if len(stack) == 1 else None


def _param_values(shader):
    values = {}
    for p in shader.params:
        try:
            values[p.name] = float(p.default.split()[0]) if p.default else 0.0
        except ValueError:
            values[p.name] = 0.0
    return values


# ------------------------------------------------------------------------------------ parameter values

# The bounds of a parameter's number where it declares none, as libplacebo reads them (custom_mpv.c
# parse_param): a 32-bit int, a 32-bit unsigned int, a 32-bit float (FLOAT_MAX; a value nearer zero than
# FLOAT_MIN, other than 0, is not read here).
TYPE_BOUNDS = {'int': (-2 ** 31, 2 ** 31 - 1), 'uint': (0, 2 ** 32 - 1), 'float': (-math.inf, math.inf)}
FLOAT_MAX = 3.4028234663852886e38
FLOAT_MIN = 1.1754943508222875e-38
_INTEGER = re.compile(r'^[-+]?\d+$')
_DECIMAL = re.compile(r'^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$')


def param_kind(param):
    """'float', 'int' or 'uint': the number a parameter holds ('int' for //!TYPE DEFINE, as libplacebo
    reads it); None for one whose value stays its default: an enum (a list of names, the first chosen)
    or a type that is not a number."""
    if param.enum:
        return None
    kind = 'int' if param.type == 'DEFINE' else param.type
    return kind if kind in TYPE_BOUNDS else None


def _number(kind, word, written=False):
    """The number `word` is for a parameter of `kind`, as libplacebo reads one; None when it is none.
    `written`: a word of the file's own, which libplacebo reads without a leading '+' (a value set may
    have one: value_text writes it without)."""
    word = str(word).strip()
    if written and word.startswith('+'):
        return None
    if kind == 'float':
        if not _DECIMAL.match(word):
            return None
        value = float(word)
        return value if value == 0 or FLOAT_MIN <= abs(value) <= FLOAT_MAX else None
    return int(word) if _INTEGER.match(word) else None


def param_range(param):
    """(default, minimum, maximum) of a parameter the user can set, as numbers; or (None, why) when its
    value stays its default (an enum, not a number, a default or bound that cannot be read, a default
    outside its bounds)."""
    kind = param_kind(param)
    if kind is None:
        return None, ('a list of names: the first runs' if param.enum
                      else f'a {param.type or "parameter"} is not a number')
    default = _number(kind, param.default, written=True)
    if default is None:
        return None, f'its value {param.default!r} is not one {kind} number'
    low, high = TYPE_BOUNDS[kind]
    for word, bound in ((param.minimum, 'MINIMUM'), (param.maximum, 'MAXIMUM')):
        if word is None:
            continue
        value = _number(kind, word, written=True)
        if value is None:
            return None, f'its //!{bound} {word!r} is not one {kind} number'
        if bound == 'MINIMUM':
            low = max(low, value)
        else:
            high = min(high, value)
    if not low <= default <= high:
        return None, 'its value is outside its //!MINIMUM and //!MAXIMUM'
    return (default, low, high), ''


def value_text(kind, value):
    """A parameter's value as written in the text that runs."""
    return repr(float(value)) if kind == 'float' else str(int(value))


def param_value(param, value):
    """(number, '') of a value for `param`, or (None, why) when it cannot run: the parameter's value stays
    its default, the value is not one number of its kind, or it is outside its bounds."""
    found, why = param_range(param)
    if found is None:
        return None, why
    kind = param_kind(param)
    number = _number(kind, value)
    if number is None:
        return None, f'{value!r} is not one {kind} number'
    _, low, high = found
    if not low <= number <= high:
        return None, f'{value_text(kind, number)} is outside {value_text(kind, low)} to {value_text(kind, high)}'
    return number, ''


def with_values(text, shader, values):
    """(text, Shader, applied, ignored) of a shader with the user's parameter values ({name: value}) written
    as the defaults of its //!PARAM blocks, the text mpv then gets and the check measures; a value equal to
    the default changes nothing, so the file's text and key stay. `applied`: ((name, value), ...) of those
    written, in the file's order; `ignored`: ((name, why), ...) of values that cannot run (the parameter is
    gone or cannot take it), whose parameters keep their defaults."""
    if not values:
        return text, shader, (), ()
    params = {p.name: p for p in shader.params}
    ignored, wanted, applied = [], {}, []
    for name, value in values.items():
        param = params.get(name)
        if param is None:
            ignored.append((name, 'the shader has no such parameter now'))
            continue
        number, why = param_value(param, value)
        if why:
            ignored.append((name, why))
        elif number != param_range(param)[0][0]:
            wanted[param.line] = value_text(param_kind(param), number)
            applied.append((param.line, name, wanted[param.line]))
    if not wanted:
        return text, shader, (), tuple(ignored)
    lines = text.removeprefix(BOM).replace('\r\n', '\n').replace('\r', '\n').split('\n')
    first, in_body = None, False        # the block's first line (as parse numbers it), and past its //! lines
    for number, raw in enumerate(lines, 1):
        if raw.strip().startswith('//!'):
            if first is None or in_body:
                first, in_body = number, False
        elif first is not None:
            in_body = True
            if first in wanted and raw.strip():
                # the one word of its value (param_range read it so): replaced, the line's indent kept
                lines[number - 1] = raw[:len(raw) - len(raw.lstrip())] + wanted.pop(first)
    text = '\n'.join(lines)
    return text, parse(text), tuple((name, value) for _, name, value in sorted(applied)), tuple(ignored)


@dataclass(frozen=True)
class Sizing:
    """What a shader does to the picture's size before mpv's scaler, at one source and output size:
    the picture's size after its passes (None: not known), whether a size could not be read, and the
    images after scaling that it writes at another size."""
    picture: tuple | None
    unknown: bool = False
    resizes_after: bool = False


def run_sizes(shader, source, output, sub=(2, 2)):
    """Sizing of `shader` for a source x output (both (w, h)) with chroma subsampled by `sub`: its passes
    run stage by stage in libplacebo's order, each at its hook, skipped where its //!WHEN is 0."""
    w, h = source
    # its own textures' sizes (//!SIZE; a 1D texture is one high), which its expressions may name
    sizes = {t.name: (t.size[0], t.size[1] if len(t.size) > 1 else 1) for t in shader.textures if t.size}
    sizes |= {'LUMA': source, 'RGB': source, 'XYZ': source, 'ALPHA': source,
              'CHROMA': (-(-w // sub[0]), -(-h // sub[1])), 'NATIVE_CROPPED': source, 'OUTPUT': output}
    params = _param_values(shader)
    unknown, after = False, False
    for stage in HOOKS:
        if stage == 'CHROMA_SCALED':
            sizes['CHROMA_SCALED'] = sizes['ALPHA_SCALED'] = sizes['LUMA']
        elif stage == 'NATIVE':
            sizes['NATIVE'] = sizes['LUMA']
        elif stage == 'MAINPRESUB':
            sizes['MAINPRESUB'] = sizes['NATIVE']
        elif stage == 'MAIN':
            sizes['MAIN'] = sizes['MAINPRESUB']
        elif stage in ('LINEAR', 'SIGMOID', 'PREKERNEL'):
            sizes[stage] = sizes['MAIN']
        elif stage in ('POSTKERNEL', 'SCALED', 'PREOUTPUT'):
            sizes[stage] = output
        for p in shader.passes:
            if stage not in p.hooks:
                continue
            hooked = sizes.get(stage, output if stage == 'OUTPUT' else source)
            env = {**sizes, 'HOOKED': hooked}
            if p.when is not None:
                runs = evaluate_rpn(p.when, env, params)
                if runs is None or not math.isfinite(runs):
                    unknown = True
                elif not runs:
                    continue
            size = list(hooked)
            for i, expr in enumerate((p.width, p.height)):
                if expr is not None:
                    value = evaluate_rpn(expr, env, params)
                    if value is None or not math.isfinite(value):
                        unknown = True
                    else:
                        size[i] = int(round(value))
            size = tuple(size)
            for target in p.writes:
                if target == stage and size != hooked and stage not in BEFORE_SCALER:
                    after = True
                sizes[target] = size
    picture = None if unknown else sizes['PREKERNEL']
    return Sizing(picture, unknown, after)


# Two probes: a source three times smaller than the output on both axes, and one 1.5 times smaller, so a
# pass that runs only above some factor below 1.5 is seen at both, and one that doubles is told from one
# that scales to the window.
PROBES = (((1280, 720), (3840, 2160)), ((1000, 560), (1500, 840)))


def sizing(shader):
    """'none' (the picture keeps its size before mpv's scaler), 'double' (twice on both axes, wherever
    it runs), 'output' (to the window's size), 'other' (another size), or 'unknown' (a size or //!WHEN it
    cannot read: an image it does not name a size for, a parameter it changes at run time); and whether it resizes an
    image after scaling."""
    seen, after = set(), False
    for source, output in PROBES:
        try:
            result = run_sizes(shader, source, output)
        except (ArithmeticError, ValueError):
            return 'unknown', after     # a size it cannot read: never raised out of apply_picture
        after = after or result.resizes_after
        if result.unknown:
            return 'unknown', after
        pw, ph = result.picture
        if (pw, ph) == source:
            seen.add('none')
        elif (pw, ph) == (2 * source[0], 2 * source[1]):
            seen.add('double')
        elif (pw, ph) == output:
            seen.add('output')
        else:
            seen.add('other')
    if seen == {'none'}:
        return 'none', after
    if seen <= {'none', 'double'}:
        return 'double', after
    if seen <= {'none', 'output'}:
        return 'output', after
    return 'other', after


SIZE_WORDS = {'double': 'it enlarges the picture 2×', 'output': 'it scales the picture to the window',
              'other': 'it resizes the picture', 'unknown': 'its size cannot be read from its //!WIDTH, //!HEIGHT or //!WHEN'}


def placement_problem(shader, placement):
    """Why `shader` cannot run at `placement` ('' when it can). A shader is never moved to another
    placement in its place: the reason names the one it fits, where one does."""
    hooks = set(shader.hooks)
    outside = sorted(hooks - PLACEMENT_HOOKS[placement], key=HOOKS.index)
    if outside:
        fits = fit(shader, exclude=placement)
        return (f'it hooks {" and ".join(outside)}, which {"runs" if len(outside) == 1 else "run"} '
                f'{WHERE_HOOK.get(outside[0], "elsewhere")}' + (f': it fits {PLACEMENT_NAMES[fits]}' if fits else ''))
    size, after = sizing(shader)
    if placement in ('scaled', 'output'):
        if size == 'unknown' and not after:
            return SIZE_WORDS[size]
        if after or size != 'none':
            return 'it resizes the picture after scaling'
        return ''
    if placement == 'source':
        if size == 'none':
            return ''
        if size == 'double':
            return f'{SIZE_WORDS[size]}: it fits {PLACEMENT_NAMES["doubler"]}'
        if size == 'output':
            return f'{SIZE_WORDS[size]}: Upscale and Downscale do that, and no placement takes it'
        return SIZE_WORDS[size]
    # doubler
    if size == 'double':
        return ''
    if size == 'none':
        return f'it does not enlarge the picture 2×: it fits {PLACEMENT_NAMES["source"]}'
    if size == 'output':
        return f'{SIZE_WORDS[size]}, not 2×: Upscale and Downscale do that, and no placement takes it'
    return f'{SIZE_WORDS[size]}, not exactly 2×' if size == 'other' else SIZE_WORDS[size]


WHERE_HOOK = {**{h: 'before scaling' for h in BEFORE_SCALER}, 'POSTKERNEL': 'after scaling', 'SCALED': 'after scaling',
              'PREOUTPUT': 'on the output', 'OUTPUT': 'on the output'}


def fit(shader, exclude=None):
    """The placement a shader fits (the one an added shader starts at), or None: Doubler for one that
    enlarges the picture 2×, else Source, After scaling or Output."""
    for placement in ('doubler', 'source', 'scaled', 'output'):
        if placement != exclude and not shader.problems and _fits(shader, placement):
            return placement
    return None


def _fits(shader, placement):
    hooks = set(shader.hooks)
    if not hooks or hooks - PLACEMENT_HOOKS[placement]:
        return False
    size, after = sizing(shader)
    if placement == 'doubler':
        return size == 'double'
    if placement == 'source':
        return size == 'none'
    return size == 'none' and not after


def gated_text(text, when):
    """`text` with `when` (RPN) added to every pass's //!WHEN (both must hold): a doubler runs only where
    Double would. A pass without //!WHEN gets `when` as its own. libplacebo evaluates //!WHEN, it does not
    compile it, so the programs are those of the shader as written."""
    out, header = [], []

    def flush():
        if not header:
            return
        first = directive(header[0])[0]
        if first in ('TEXTURE', 'BUFFER', 'PARAM'):
            out.extend(header)
        else:
            gated = False
            for raw in header:
                word, rest = directive(raw)
                if word == 'WHEN':
                    out.append(f'//!WHEN {rest.strip()} {when} *')
                    gated = True
                else:
                    out.append(raw)
            if not gated:
                out.append(f'//!WHEN {when}')
        header.clear()

    for raw in text.removeprefix(BOM).replace(CRLF, LF).split(LF):
        if raw.strip().startswith('//!'):
            header.append(raw)
            continue
        flush()
        out.append(raw)
    flush()
    return LF.join(out)


# ---------------------------------------------------------------------------------- The player's own

def own_plugin(text):
    """The plugin of one of the player's own generated shaders (its hook-interface header: 'Restore',
    'Double', ...), else ''."""
    from .shader_write import FIELD
    plugin, interface = '', False
    for line in text.split('\n'):
        if line.startswith('//!'):
            break
        m = FIELD.match(line.rstrip('\r'))
        if m and m[1] == 'LuxAcris-Hook-Interface':
            interface = True
        elif m and m[1] == 'Plugin':
            plugin = m[2].strip()
    return (plugin or 'plugin') if interface else ''


# Where each of the player's own plugins is turned on, for one of its files added to the list (own_problem):
# Chroma is a choice of the Rescale pipeline, Double, Upscale and Downscale run under Rescale, the
# others have their row in Post-processing.
TURNED_ON = {'Chroma': "the Rescale pipeline's Chroma upscaler chooses it",
             **dict.fromkeys(('Double', 'Upscale', 'Downscale'), 'Rescale in Post-processing runs it')}


def own_problem(plugin):
    """Why one of the player's own shaders (own_plugin's name) is not run from the list."""
    return f"The player's own {plugin} shader: {TURNED_ON.get(plugin, 'its row in Post-processing turns it on')}"


def plugin_named(shader, patterns):
    """The kind ('rca', 'double', ...) whose pass or texture names one of the shader's names matches
    (`patterns`: {kind: compiled regex}, plugin_shaders.SHADER_NAMES), else ''. Such a shader's failure could not be
    told from the plugin's."""
    for name in shader.names():
        for kind, pattern in patterns.items():
            if pattern.search(name):
                return kind
    return ''


PLUGIN_NAMES = {'denoise': 'Denoise', 'rca': 'Restore', 'pmp': 'Deband', 'chroma': 'Chroma', 'double': 'Double',
                'upscale': 'Upscale', 'downscale': 'Downscale', 'motion': 'Motion', 'sharpen': 'Sharpen',
                'room': 'Room', 'levels': 'Brightness and colour', 'dither': 'Dither'}


# --------------------------------------------------------------------------------------- the model

@dataclass
class Entry:
    """A shader in the list: its file, placement and switch; `key` the content_key of the text that last ran
    (its file as last read, with the values set); `off` a reason kept for that text (a failure in the
    player, the crash marker) that keeps it off until it is turned on again or checked again;
    `off_texts` the reasons kept for its other texts ({key: reason}: other values, the file before an
    edit), each back when its text runs again (evaluate)."""
    path: str
    placement: str = 'source'
    on: bool = True
    key: str = ''
    off: str = ''
    params: dict = field(default_factory=dict)      # {parameter name: value} the user set (with_values)
    off_texts: dict = field(default_factory=dict)

    @property
    def name(self):
        return Path(self.path).name

    def to_json(self):
        return {k: v for k, v in asdict(self).items() if v not in ('', None, {}) or k in ('path', 'placement')}


def load(data):
    """Entries from the saved JSON text (or a list); what cannot be read is dropped (said by the caller
    through `problems`). Returns (entries, problems)."""
    problems = []
    if isinstance(data, (bytes, str)):
        try:
            data = json.loads(data) if data else []
        except ValueError:
            return [], ['the saved list of your shaders could not be read']
    if not isinstance(data, list):
        return [], ['the saved list of your shaders could not be read'] if data else []
    entries = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str) or not item['path']:
            problems.append('an entry without a file was left out')
            continue
        placement = item.get('placement') if item.get('placement') in PLACEMENTS else 'source'
        if item.get('placement') not in PLACEMENTS:
            problems.append(f'{Path(item["path"]).name}: placement {item.get("placement")!r} is not known: Source')
        params = item.get('params') or {}
        kept = {k: str(v) for k, v in params.items() if isinstance(k, str) and _NAME.match(k)
                and isinstance(v, (str, int, float)) and not isinstance(v, bool)} if isinstance(params, dict) else {}
        if not isinstance(params, dict) or len(kept) != len(params):
            problems.append(f'{Path(item["path"]).name}: some parameter values could not be read: their defaults run')
        held = item.get('off_texts')
        held = {k: v for k, v in held.items() if isinstance(k, str) and k and isinstance(v, str) and v} \
            if isinstance(held, dict) else {}
        entries.append(Entry(item['path'], placement, bool(item.get('on', True)), str(item.get('key') or ''),
                             str(item.get('off') or ''), kept, held))
    return entries, problems


def dump(entries):
    return json.dumps([e.to_json() for e in entries])


ENTRY_FIELDS = ('placement', 'on', 'key', 'off', 'params', 'off_texts')
OFF_TEXTS = 8           # the reasons kept for a shader's other texts: the newest (a storage bound)


def merge(base, mine, theirs):
    """The shared list after this window's own changes, made on `base` (the list as this window last read
    or wrote it) to give `mine`, are applied to `theirs` (the list as saved now, perhaps changed by the
    other player): entries matched by path; one removed on either side stays removed; each field takes
    this window's value where it changed it, else theirs; the order is this window's where it reordered
    the entries both still have, else theirs; entries added on either side follow, theirs first. Returns
    new Entry objects."""
    b, m, t = ({e.path: e for e in side} for side in (base, mine, theirs))

    def kept(path):
        if path in b:
            return path in m and path in t      # removed on either side: removed
        return True                             # added on one side (or both)

    def entry(path):
        if path in m and path in t:
            old = b.get(path)
            fields = {f: getattr(m[path] if old is None or getattr(m[path], f) != getattr(old, f) else t[path], f)
                      for f in ENTRY_FIELDS}
            return Entry(path, **fields)
        source = m.get(path) or t[path]
        return Entry(path, **{f: getattr(source, f) for f in ENTRY_FIELDS})

    common_mine = [p for p in m if p in b and p in t]
    common_base = [p for p in b if p in m and p in t]
    common_theirs = [p for p in t if p in b and p in m]
    order = common_mine if common_mine != common_base else common_theirs
    order += [p for p in t if p not in b and p not in order]
    order += [p for p in m if p not in b and p not in order]
    return [entry(p) for p in order if kept(p)]


def merge_verdicts(base, mine, theirs):
    """Verdicts merged by key: this window's new or changed ones and those it dropped (Check again) win;
    the rest are theirs."""
    out = dict(theirs)
    for key, verdict in mine.items():
        if base.get(key) != verdict:
            out[key] = verdict
    for key in base:
        if key not in mine:
            out.pop(key, None)
    return out


def same_file(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def add_problem(entries, path, text, shader):
    """Why `path` cannot be added to `entries` ('' when it can): the same file is already listed, or
    the same shader (the same text) under another name, or it is one of the player's own shaders."""
    for e in entries:
        if same_file(e.path, path):
            return 'already in the list'
    if text is not None:
        plugin = own_plugin(text)
        if plugin:
            return own_problem(plugin)
        for e in entries:
            if e.key and e.key == shader.key:
                return f'the same shader as {e.name}, already in the list'
    return ''


def size_label(size):
    """One of CHECK_SIZES, (clip size, output size), as said: '1080p → 2160p'."""
    (_, clip_h), (_, output_h) = size
    return f'{clip_h}p → {output_h}p'


@dataclass(frozen=True)
class Verdict:
    """The check on this GPU of one shader text: ok, or why not; its first frame with mpv's shader cache
    filled (s, judged), its passes' time a frame (ms) at the check's sizes, and its first frame cold, the
    compile itself (s, said only); None where not measured. `size`: the check's sizes it was judged at
    (size_label; the first by default), '' where its passes ran at none of them."""
    ok: bool
    why: str = ''
    compile_s: float | None = None
    frame_ms: float | None = None
    at: float = 0.0
    cold_s: float | None = None
    size: str = size_label(CHECK_SIZES[0])

    def to_json(self):
        return asdict(self)


def verdict_key(key, gpu, api):
    return f'{key}|{gpu}|{api}'


def load_verdicts(data):
    try:
        data = json.loads(data) if isinstance(data, (str, bytes)) and data else (data or {})
    except ValueError:
        return {}
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, dict) and isinstance(v.get('ok'), bool):
                if 'size' not in v and v['ok'] and v.get('frame_ms') is None:
                    continue        # passed unmeasured by a check that had one size only: checked again
                try:
                    # a verdict kept before the second size was judged at the first
                    size = str(v.get('size') or '') if 'size' in v else Verdict.size
                    out[k] = Verdict(v['ok'], str(v.get('why') or ''), v.get('compile_s'), v.get('frame_ms'),
                                     float(v.get('at') or 0), v.get('cold_s'), size)
                except (TypeError, ValueError):
                    continue
    return out


def dump_verdicts(verdicts):
    kept = sorted(verdicts.items(), key=lambda kv: kv[1].at)[-MAX_VERDICTS:]
    return json.dumps({k: v.to_json() for k, v in kept})


def _rounded_up(seconds):
    return math.ceil(round(seconds * 100, 6)) / 100       # round(…, 6) first: float noise is not a hundredth


def over_limit(compile_s, api):
    """Whether a first frame `compile_s` after its load is over the API's limit, judged rounded up to the
    hundredth: a time just over the limit is over it, float noise at the limit is not. The check's timeout and
    judge both ask this, so a check ended for its time is never passed."""
    return compile_s is not None and _rounded_up(compile_s) > COMPILE_LIMIT_S.get(api, DEFAULT_COMPILE_LIMIT_S)


def judge(compile_s, frame_ms, api, failure='', cold_s=None, playing=False, size=None):
    """The Verdict of a check's measurements: off over a limit, with the measured number and the limit.
    `compile_s`: the first frame of a second load, with mpv's shader cache filled by the first (the
    player's own load finds the same cache); `cold_s`: the first load's (said, not judged: it compiles
    once per GPU and renderer); `playing`: a video played meanwhile (its load is in the time a frame);
    `size`: the check's sizes it ran at (size_label; the first by default). `compile_s` as measured, judged
    rounded up to the hundredth (a time just over the limit is over it; float noise at the limit is not) and
    kept so; one within the limits kept to the nearest hundredth."""
    now = time.time()
    size = Verdict.size if size is None else size
    if failure:
        return Verdict(False, failure, compile_s, frame_ms, now, cold_s, size)
    limit = COMPILE_LIMIT_S.get(api, DEFAULT_COMPILE_LIMIT_S)
    if over_limit(compile_s, api):
        compile_s = _rounded_up(compile_s)
        shown = f'{compile_s:.1f}' if float(f'{compile_s:.1f}') > limit else f'{compile_s:.2f}'
        cold = f', {cold_s:.1f} s the first time' if cold_s is not None else ''
        return Verdict(False, f'its first frame takes {shown} s on this GPU with its programs compiled'
                              f'{cold} (limit {limit:g} s)', compile_s, frame_ms, now, cold_s, size)
    compile_s = round(compile_s, 2) if compile_s is not None else None
    if frame_ms is not None and frame_ms > FRAME_LIMIT_MS:
        during = ', measured while a video played' if playing else ''
        return Verdict(False, f'it takes {frame_ms:.1f} ms a frame on this GPU at {size} '
                              f'(limit {FRAME_LIMIT_MS:g} ms{during})', compile_s, frame_ms, now, cold_s, size)
    return Verdict(True, '', compile_s, frame_ms, now, cold_s, size)


def measured_text(verdict):
    """What a check measured, as said: 'first frame 0.2 s, 0.38 s the first time, 0.05 ms a frame'
    ('' : nothing)."""
    return ', '.join(part for part in (
        f'first frame {verdict.compile_s:g} s' if verdict.compile_s is not None else '',
        f'{verdict.cold_s:g} s the first time' if verdict.cold_s is not None else '',
        f'{verdict.frame_ms:g} ms a frame' if verdict.frame_ms is not None else '') if part)


# Why a shader does not run, as said on its line, in Playback info and the Playback log.
CHECKING = 'being checked on this GPU'
NOT_CHECKED = 'not checked on this GPU yet: it is checked when a video plays'
READING = 'its file is being read'
COMPARE = 'Compare shows the original'
NO_DOUBLE = 'Double is off in the Rescale pipeline, so nothing takes its place'


@dataclass(frozen=True)
class State:
    """What one listed shader does now: `runs` (in glsl-shaders), else `why` it does not; `waiting`:
    it will run once its check is done; `wanted`: the user has it on; `verdict`: the check's verdict that
    counts for its text (None: none yet, or none looked up)."""
    entry: Entry
    runs: bool
    why: str = ''
    waiting: bool = False
    shader: Shader | None = None
    text: str | None = None
    values: tuple = ()          # ((parameter, value), ...) the user set that run (with_values)
    verdict: Verdict | None = None

    @property
    def wanted(self):
        return self.entry.on

    def line(self):
        """'Tint · Source', 'Grain · Output · off: it hooks …', 'Tint · Source · off' (by the user)."""
        e = self.entry
        where = PLACEMENT_NAMES[e.placement] + ''.join(f' · {name} {value}' for name, value in self.values)
        if self.runs:
            return f'{e.name} · {where}'
        if not e.on:
            return f'{e.name} · {where} · off'
        return f'{e.name} · {where} · {"waiting" if self.waiting else "off"}: {self.why}'


def evaluate(entries, read_file=read, verdicts=None, gpu='', api='', patterns=None, double_chosen=True,
             bypass=False, known=True):
    """The State of every entry, in order. `verdicts`: {verdict_key: Verdict}; `api`: the renderer whose
    verdicts count ('' : none); `known`: mpv has said it renders with `api` (else `api` is the one asked
    for: a shader passed on it runs, one not checked yet waits for a video, NOT_CHECKED); `double_chosen`:
    Rescale is on with a Double band (a doubler runs only there); `bypass`: Compare."""
    verdicts = verdicts or {}
    states, keys, doubler = [], {}, None
    for e in entries:
        text, shader = read_file(e.path)
        if text is None:
            states.append(State(e, False, shader, waiting=shader == READING))   # READING: its file is being read
            continue
        text, shader, values, _ = with_values(text, shader, e.params)     # the text that runs: values as defaults
        why, waiting, verdict = '', False, None
        if e.key and e.key != shader.key:
            # another text runs (other values, an edited file): a reason kept for the old one stays with it,
            # and one kept for this one is back
            held = dict(e.off_texts)
            if e.off:
                held[e.key] = e.off
            e.off = held.pop(shader.key, '')
            e.off_texts = dict(list(held.items())[-OFF_TEXTS:])
        e.key = shader.key
        plugin = own_plugin(text)
        named = plugin_named(shader, patterns or {})
        if shader.problems:
            why = 'not an mpv shader: ' + shader.problems[0]
        elif plugin:
            why = own_problem(plugin)
        elif named:
            why = f'its passes carry the names of the player\'s {PLUGIN_NAMES.get(named, named)}, so a failure could not be told apart'
        elif shader.key in keys:
            why = f'the same shader as {keys[shader.key]}'
        else:
            why = placement_problem(shader, e.placement)
        if e.on and not why:
            # a shader that is on and fits its placement keeps its twin off (one off for its placement
            # does not: the twin may fit its own)
            keys.setdefault(shader.key, e.name)
        if not why and e.on and e.off:
            why = e.off
        if not why and e.on:
            verdict = verdicts.get(verdict_key(shader.key, gpu, api)) if api else None
            if verdict is None:
                why, waiting = (CHECKING if api and known else NOT_CHECKED), True
            elif not verdict.ok:
                why = verdict.why
        if (not why or waiting) and e.on and e.placement == 'doubler':
            # Double's place goes to the first doubler that runs or waits for its check; one kept off
            # (a failure, a crash, a failed check) leaves it to the next
            if doubler is not None:
                why, waiting = f'only one shader can take Double\'s place, and {doubler} has it', False
            else:
                doubler = e.name
        if not why and e.on and bypass:
            why = COMPARE
        if not why and e.on and e.placement == 'doubler' and not double_chosen:
            why = NO_DOUBLE
        states.append(State(e, bool(e.on and not why), why, waiting, shader, text, values, verdict))
    return states


def row_value(states):
    """The Post-processing row's value: 'None', 'Off', '2 on', '1 on · 1 off', '1 checking'."""
    if not states:
        return 'None'
    running = sum(s.runs for s in states)
    checking = sum(s.wanted and not s.runs and s.waiting and s.why == CHECKING for s in states)
    waiting = sum(s.wanted and not s.runs and s.waiting and s.why != CHECKING for s in states)
    off = sum(s.wanted and not s.runs and not s.waiting for s in states)
    parts = [f'{running} on'] if running else []
    parts += [f'{checking} checking'] if checking else []
    parts += [f'{waiting} waiting'] if waiting else []      # not checked yet: it is checked when a video plays
    parts += [f'{off} off'] if off else []
    return ' · '.join(parts) or 'Off'


def info_line(states):
    """Playback info's line ('' without shaders): the ones that run with their placement, in the order they
    run (by placement, then the list's order), then those on but off, with why."""
    runs = sorted((s for s in states if s.runs), key=lambda s: PLACEMENTS.index(s.entry.placement))
    parts = [f'{s.entry.name} ({PLACEMENT_SHORT[s.entry.placement]}'
             + ''.join(f', {name} {value}' for name, value in s.values) + ')' for s in runs]
    parts += [f'{s.entry.name} off · {s.why}' for s in states if s.wanted and not s.runs]
    return ('Your shaders: ' + ', '.join(parts)) if parts else ''


# ------------------------------------------------------------------------------------- crash marker

def trial_marker(trials, pid=None, started=None):
    """The crash marker's data: the shaders being tried, [(Entry, phase)] ('check': in the check's mpv;
    'first run': in the player's own mpv, until it has shown frames with it), and the process trying them
    (pid and start time, display_mode's owner check)."""
    import sys
    from .display_mode import process_name, process_started
    pid = os.getpid() if pid is None else pid
    return {'trials': [{'path': e.path, 'key': e.key, 'phase': phase} for e, phase in trials], 'pid': pid,
            'started': process_started(pid) if started is None else started,
            'exe': process_name(pid) or os.path.basename(sys.executable), 'written': round(time.time(), 3)}


def stale_trial(data, running=None):
    """The marker's data when its writer is gone (the player stopped while it tried a shader), else None (no
    marker, unreadable, nothing in it, or its player still runs)."""
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data) if data else None
        except ValueError:
            return None
    if not isinstance(data, dict) or not isinstance(data.get('trials'), list) or not data['trials']:
        return None
    if running is None:
        from .display_mode import owner_running as running
    return None if running(data) else data


def crash_reason(phase, written=None):
    """Why a shader stays off after a trial that did not end: the player (or its mpv) stopped meanwhile."""
    try:
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(written or time.time()))
    except (TypeError, ValueError, OverflowError, OSError):     # a marker's time that is not one
        when = time.strftime('%Y-%m-%d %H:%M')
    what = 'while it was checked on this GPU' if phase == 'check' else 'while it was first tried'
    return f'the player stopped {what} ({when}); turn it on again to try it once more'


MPV_STOPPED = "mpv stopped while it was first tried; turn it on again to try it once more"
RESETS_IN_RUN = "the GPU reset twice while it was first tried; turn it on again to try it once more"
RESETS_IN_CHECK = "the GPU reset twice while it was checked; turn it on again to try it once more"
RESET_WAIT_S = 30           # a check cut short by a GPU reset is asked again after this long


def entry_for(entries, trial):
    """The entry a trial names (the same file, and the same text where both are known), else None."""
    for e in entries:
        if same_file(e.path, trial.get('path', '')) and (not trial.get('key') or not e.key or e.key == trial['key']):
            return e
    return None
