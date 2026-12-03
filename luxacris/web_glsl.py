# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The player's GLSL compute passes as WGSL, for the plugins' browser scripts (luxacris.web_restore,
luxacris.web_double).

The player's generators emit a small, regular GLSL subset: `#define`s (object-like, and
function-like ones expanded at their calls), helper functions, shared arrays (sized by constant
expressions), declarations, vector and matrix constructors, the ?: operator, fp16 packing, bit
casts, barriers, `for`/`if`/`else` (with a block or one statement). `translate()` maps that subset
statement by statement and raises `Untranslatable` when it meets:
- a preprocessor line other than a `#define`, a block comment, a block other than a
  function, `for`, `if`/`else` or a bare one (`while`, `do`, `switch`, `struct`), a function
  parameter with a qualifier or an array type, an assignment to a swizzle of several components;
- GLSL left over after the mapping (a GLSL type or keyword, `gl_*` other than the invocation,
  workgroup and global IDs, a texture or image access, `discard`, `?`);
- a call to a function that is not in BUILTINS (WGSL builtins with the GLSL name and meaning, or
  renamed in RENAMED), a type constructor, a function of the pass, or one of the caller's names;
- a name that is declared nowhere: not by the pass, not a builtin, not the caller's (so a new
  macro or function of the player's glue stops the translation);
- a name the translation or the caller's prelude reserves (`lid`, `wid`, `lix`, `sw<n>_`,
  `<parameter>_`, the caller's `names` and `reserved`), and a constant table it would move to the
  module scope whose name is declared again in the pass.
What it does not check is left to the WGSL compiler (the browser GPU tests compile every module):
the types of expressions (GLSL's implicit int -> float, for one, is a WGSL error) and the operator
grammar (WGSL rejects `a & 1 == 0` and `a << 1 + 1` without brackets). It assumes the builtins it
passes through mean the same in both languages; `round` is not among them (GLSL may round halves
either way, WGSL rounds them to even).

The glue the player puts around a pass (mpv's texture reads and writes, the plane sizes, the
strength) is not part of the pass: the caller names it (`glue`: macros such as IMG -> a uniform,
or function-like ones such as `texelFetch(t, q, l)` -> a read of the caller's) and its own WGSL
prelude defines the functions and buffers the pass may use (`names`: LOADPIX, STOREPIX, FA, ...)
and the rest it may not mention (`reserved`).
"""
import re


class Untranslatable(ValueError):
    """A construct of the GLSL that the translation does not express."""


TYPES = {'vec2': 'vec2f', 'vec3': 'vec3f', 'vec4': 'vec4f', 'ivec2': 'vec2i', 'ivec3': 'vec3i', 'ivec4': 'vec4i',
         'uvec2': 'vec2u', 'uvec3': 'vec3u', 'uvec4': 'vec4u', 'bvec2': 'vec2<bool>', 'bvec3': 'vec3<bool>',
         'bvec4': 'vec4<bool>', 'mat2': 'mat2x2f', 'mat3': 'mat3x3f', 'mat4': 'mat4x4f', 'float': 'f32',
         'int': 'i32', 'uint': 'u32', 'bool': 'bool'}
_TYPE = '(?:' + '|'.join(sorted(TYPES, key=len, reverse=True)) + ')'
# GLSL functions with another WGSL name; the vector relations become operators.
RENAMED = {'unpackHalf2x16': 'unpack2x16float', 'packHalf2x16': 'pack2x16float', 'barrier': 'workgroupBarrier',
           'inversesqrt': 'inverseSqrt', 'uintBitsToFloat': 'bitcast<f32>', 'floatBitsToUint': 'bitcast<u32>',
           'intBitsToFloat': 'bitcast<f32>', 'floatBitsToInt': 'bitcast<i32>'}
RELATIONS = {'lessThan': '<', 'lessThanEqual': '<=', 'greaterThan': '>', 'greaterThanEqual': '>=', 'equal': '==',
             'notEqual': '!='}
# WGSL builtins the generators' passes may call (the same name and meaning in GLSL), and those
# the translation itself writes.
BUILTINS = set('''abs all any ceil clamp cos dot exp exp2 floor fma fract inverseSqrt length log log2 max min mix
    pow select sign sin sqrt step tanh trunc unpack2x16float pack2x16float workgroupBarrier array bitcast'''.split())
BUILTIN_IDS = {'gl_LocalInvocationIndex': 'lix', 'gl_LocalInvocationID': 'lid', 'gl_WorkGroupID': 'wid',
               'gl_GlobalInvocationID': 'gid'}
# The WGSL words the translation writes (besides types and builtins).
KEYWORDS = set('var let const fn return for if else break continue true false workgroup'.split())
# Names the translation writes itself: a pass may not use them (sw<n>_ and <parameter>_ too).
_OWN = re.compile(r'(?:' + '|'.join(BUILTIN_IDS.values()) + r'|sw\d+_)')
ENTRY = ('fn main(@builtin(workgroup_id) wid: vec3u, @builtin(local_invocation_id) lid: vec3u, '
         '@builtin(local_invocation_index) lix: u32)')
# The entry point of a pass that reads gl_GlobalInvocationID (the others keep ENTRY, unchanged).
ENTRY_GLOBAL = ENTRY[:-1] + ', @builtin(global_invocation_id) gid: vec3u)'
_LEFT = re.compile(r'#|\?|\b(?:[bdiu]?vec[234]|d?mat[234](?:x[234])?|float|double|uint|int|layout|shared|'
                   r'uniform|buffer|gl_\w+|texelFetch|texture|imageStore|imageLoad|discard)\b')


def _close(s, i):
    """Index of the bracket closing the one at s[i]."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] in '([':
            depth += 1
        elif s[j] in ')]':
            depth -= 1
            if depth == 0:
                return j
    raise Untranslatable(f'unbalanced brackets: {s[:120]}')


def _split(s, sep):
    """s split at top-level occurrences of the character sep."""
    parts, depth, start = [], 0, 0
    for j, ch in enumerate(s):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(s[start:j])
            start = j + 1
    return parts + [s[start:]]


def _top(s, chars):
    """Index of the first top-level character of s in chars, or -1."""
    depth = 0
    for j, ch in enumerate(s):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif ch in chars and depth == 0:
            return j
    return -1


def _ternary(e):
    """e with every c ? a : b as select(b, a, c)."""
    out, i = [], 0
    while i < len(e):
        if e[i] in '([':
            j = _close(e, i)
            out.append(e[i] + ', '.join(_ternary(p.strip()) for p in _split(e[i + 1:j], ',')) + e[j])
            i = j + 1
        else:
            out.append(e[i])
            i += 1
    s = ''.join(out)
    q = _top(s, '?')
    if q < 0:
        return s
    cond, rest = s[:q].strip(), s[q + 1:]
    level, depth = 0, 0
    for k, ch in enumerate(rest):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif depth == 0 and ch == '?':
            level += 1
        elif depth == 0 and ch == ':':
            if level == 0:
                break
            level -= 1
    else:
        raise Untranslatable(f'?: without its ":": {e[:120]}')
    return f'select({_ternary(rest[k + 1:].strip())}, {rest[:k].strip()}, {cond})'


def _calls(e, names, make):
    """e with every call name(args) of a name in `names` replaced by make(name, [args])."""
    pattern = re.compile(r'\b(' + '|'.join(names) + r')\(')
    while True:
        m = pattern.search(e)
        if not m:
            return e
        j = _close(e, m.end() - 1)
        args = [_calls(a.strip(), names, make) for a in _split(e[m.end():j], ',')]
        e = e[:m.start()] + make(m.group(1), args) + e[j + 1:]


def expr(e):
    """One GLSL expression in WGSL."""
    e = _ternary(e.strip())
    e = _calls(e, RELATIONS, lambda name, a: f'({a[0]} {RELATIONS[name]} {a[1]})')
    e = re.sub(r'\b(' + _TYPE + r')\[(\d+)\]\(', lambda m: f'array<{TYPES[m.group(1)]}, {m.group(2)}>(', e)
    e = re.sub(r'\b(' + _TYPE + r')\(', lambda m: f'{TYPES[m.group(1)]}(', e)
    e = re.sub(r'\b(' + '|'.join(RENAMED) + r')\(', lambda m: f'{RENAMED[m.group(1)]}(', e)
    e = re.sub(r'\b(' + '|'.join(BUILTIN_IDS) + r')\b', lambda m: BUILTIN_IDS[m.group(1)], e)
    return e


def _declarators(rest):
    """'a = e, b[4]' -> [(name, array size or None, initialiser or None)]."""
    out = []
    for part in _split(rest, ','):
        m = re.fullmatch(r'\s*(\w+)(?:\[(\d+)\])?\s*(?:=\s*(.+?))?\s*', part, re.S)
        if not m:
            raise Untranslatable(f'declaration: {rest[:120]}')
        out.append(m.groups())
    return out


def _declaration(s):
    """A GLSL declaration statement as WGSL statements, or None when s is not one."""
    m = re.fullmatch(r'(const\s+)?(' + _TYPE + r')\s+(\w.*)', s, re.S)
    if not m or re.match(r'\w+\s*\(', m.group(3)):
        return None
    const, t = bool(m.group(1)), TYPES[m.group(2)]
    out = []
    for name, size, init in _declarators(m.group(3)):
        kind = 'const' if const else 'var'
        if size and init is None:
            out.append(f'var {name}: array<{t}, {size}>')
        elif size:
            out.append(f'{kind} {name}: array<{t}, {size}> = {expr(init)}')
        elif init is None:
            out.append(f'var {name}: {t}')
        else:
            out.append(f'{kind} {name}: {t} = {expr(init)}')
    return out


_ASSIGN = re.compile(r'(?<![=!<>+\-*/%&|^])([+\-*/%&|^]?=)(?!=)')


def _assignment(s, temps):
    """An assignment or expression statement as WGSL statements."""
    m = None
    depth = 0
    for j, ch in enumerate(s):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif depth == 0:
            m = _ASSIGN.match(s, j)
            if m and (j == 0 or s[j - 1] not in '=!<>'):
                break
            m = None
    if m is None:
        return [expr(s)]
    lhs, op, rhs = s[:m.start()].strip(), m.group(1), s[m.end():].strip()
    sw = re.fullmatch(r'(.+)\.([xyzw]{2,4}|[rgba]{2,4})', lhs)
    if sw and op != '=':
        # WGSL cannot assign to a swizzle of several components: one component at a time.
        temps[0] += 1
        t = f'sw{temps[0]}_'
        return [f'{{ let {t} = {expr(rhs)};'] + [f'{expr(sw.group(1))}.{c} {op} {t}.{"xyzw"[k]};'
                                                 for k, c in enumerate(sw.group(2))] + ['}']
    if sw:
        raise Untranslatable(f'assignment to a swizzle: {s[:120]}')
    return [f'{expr(lhs)} {op} {expr(rhs)}']


def _for(inner, temps):
    """A for header, '(init; condition; step)', in WGSL."""
    init, cond, step = (x.strip() for x in _split(inner[1:-1], ';'))
    init = (_declaration(init) or [_assignment(init, temps)[0]])
    if len(init) != 1:
        raise Untranslatable(f'for with several declarations: {inner[:120]}')
    return f'for ({init[0]}; {expr(cond)}; {_assignment(step, temps)[0]})'


def _body(s, temps):
    """The one statement an if, else or for has without braces, as WGSL lines; a statement that is
    itself an if, for, else or loop is refused (WGSL needs its braces, and an else would attach
    differently)."""
    m = re.match(r'(if|for|else|while|do|switch)\b', s)
    if m:
        raise Untranslatable(f'a one-statement body that is itself {m.group(1)}: {s[:120]}')
    return _statement(s, temps)


def _statement(s, temps):
    """A simple statement (no block) as WGSL lines (each one ends with ';' or is a brace)."""
    if s == 'return' or s.startswith('return '):
        return [('return ' + expr(s[6:])).rstrip() + ';']
    decl = _declaration(s)
    lines = decl if decl is not None else _assignment(s, temps)
    return [x if x.endswith(('{', '}', ';')) else x + ';' for x in lines]


_FUNCTION_MACRO = re.compile(r'(\w+)\(\s*(\w+(?:\s*,\s*\w+)*)?\s*\)')


def _glue(glue):
    """The caller's glue as (object-like {name: text}, function-like {name: (parameters, text)});
    a function-like key is written `NAME(a, b)`."""
    plain, functions = {}, {}
    for key, value in (glue or {}).items():
        m = _FUNCTION_MACRO.fullmatch(key.strip())
        if m:
            functions[m.group(1)] = (re.findall(r'\w+', m.group(2) or ''), value)
        elif re.fullmatch(r'\w+', key):
            plain[key] = value
        else:
            raise Untranslatable(f'glue name: {key[:120]}')
    return plain, functions


def _expand(text, functions):
    """text with every call of a function-like macro replaced by its body, the arguments put in for
    its parameters (as the C preprocessor does: no brackets added)."""
    if not functions:
        return text
    pattern = re.compile(r'\b(' + '|'.join(sorted(functions, key=len, reverse=True)) + r')\(')
    for _ in range(10000):
        m = pattern.search(text)
        if not m:
            return text
        j = _close(text, m.end() - 1)
        params, body = functions[m.group(1)]
        args = [a.strip() for a in _split(text[m.end():j], ',')] if text[m.end():j].strip() else []
        if len(args) != len(params):
            raise Untranslatable(f'{m.group(1)}() with {len(args)} arguments, its macro takes {len(params)}')
        if params:
            given = dict(zip(params, args))
            body = re.sub(r'\b(' + '|'.join(params) + r')\b', lambda p: given[p.group(1)], body)
        text = text[:m.start()] + body + text[j + 1:]
    raise Untranslatable('a macro that expands without end')


def _preprocess(src, glue):
    """The pass's lines without comments and #defines, with the macros (its own and the glue's,
    object-like and function-like) expanded."""
    macros, functions = _glue(glue)
    lines = []
    for line in src.split('\n'):
        line = re.sub(r'//.*', '', line).rstrip()
        s = line.strip()
        if s.startswith('#'):
            m = re.fullmatch(r'#define\s+(\w+)\s+(.*)', s)
            f = re.fullmatch(r'#define\s+(\w+)\(\s*(\w+(?:\s*,\s*\w+)*)?\s*\)\s*(.*)', s)
            if m:
                macros[m.group(1)] = m.group(2)
            elif f:
                functions[f.group(1)] = (re.findall(r'\w+', f.group(2) or ''), f.group(3))
            else:
                raise Untranslatable(f'preprocessor line: {s[:120]}')
            continue
        lines.append(line)
    text = '\n'.join(lines)
    if '/*' in text:
        raise Untranslatable('a block comment')
    for _ in range(16):
        new = _expand(text, functions)
        if macros:
            pattern = re.compile(r'\b(' + '|'.join(sorted(macros, key=len, reverse=True)) + r')\b')
            new = pattern.sub(lambda m: macros[m.group(1)], new)
        if new == text:
            break
        text = new
    else:
        raise Untranslatable('a macro that expands without end')
    return text


def _items(text):
    """The text as [(statement or header, terminator)], terminator ';', '{' or '}'."""
    items, start, depth = [], 0, 0
    for j, ch in enumerate(text):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif depth == 0 and ch in ';{}':
            items.append((' '.join(text[start:j].split()), ch))
            start = j + 1
    if text[start:].strip():
        raise Untranslatable(f'text after the last statement: {text[start:].strip()[:120]}')
    return items


def translate(src, glue=None, names=(), reserved=()):
    """One pass of a player's GLSL (a compute shader body: helpers, shared arrays, `layout` and
    `void main()`) as a WGSL module body, its entry point `main`. glue: the player's own macros
    for the pass (name -> WGSL expression). names: what the caller's WGSL prelude defines for the
    pass (the glue's functions and buffers: LOADPIX, FA, ...); reserved: the prelude's other names,
    which the pass may not mention."""
    glue, names, reserved = dict(glue or {}), set(names), set(reserved)
    text = re.sub(r'//.*', '', src)
    plain, functions = _glue(glue)
    # The glue's uniforms and functions (rst, LOADRAW, ...), not a function-like macro's parameters.
    roots = set(re.findall(r'(?<![\w.])[A-Za-z_]\w*', ' '.join(plain.values())))
    for params, body in functions.values():
        roots |= set(re.findall(r'(?<![\w.])[A-Za-z_]\w*', body)) - set(params)
    own = set(re.findall(r'\b[A-Za-z_]\w*\b', text))
    clash = sorted(n for n in own if n in reserved or n in roots or _OWN.fullmatch(n))
    if clash:
        raise Untranslatable(f'a name the translation reserves: {clash[0]}')
    declared = re.findall(r'\b' + _TYPE + r'\s+(\w+)', text)
    clash = sorted(n for n in declared if n in names or n in plain or n in functions)
    if clash:
        raise Untranslatable(f'a declaration of {clash[0]}, a name of the glue')
    clash = sorted(n for n in declared if n in BUILTINS or n in KEYWORDS or n in set(TYPES.values()))
    if clash:
        raise Untranslatable(f'a declaration of {clash[0]}, a WGSL name')
    items = _items(_preprocess(src, glue))
    entry = ENTRY_GLOBAL if 'gl_GlobalInvocationID' in text else ENTRY
    out, size, depth, temps, functions = [], None, 0, [0], set()
    pending = []          # statements to open the next block with (a function's parameters)
    start, hoisted = 0, []    # where the current top-level function begins; constant tables moved out
    indent = lambda: '  ' * depth  # noqa: E731
    for s, term in items:
        if term == '}':
            if s:
                raise Untranslatable(f'a statement without ";": {s[:120]}')
            depth -= 1
            if depth < 0:
                raise Untranslatable('unbalanced braces')
            out.append(indent() + '}')
            continue
        if term == '{':
            m = re.fullmatch(r'(' + _TYPE + r'|void)\s+(\w+)\s*\((.*)\)', s)
            if s == '':
                head = ''
            elif s == 'void main()':
                if size is None:
                    raise Untranslatable('a pass without its workgroup size')
                start = len(out)
                out.append(f'@compute @workgroup_size({size[0]}, {size[1]})')
                head = entry
            elif m and depth == 0:
                params = [p.split() for p in _split(m.group(3), ',') if p.strip()]
                if any(len(p) != 2 or p[0] not in TYPES or not re.fullmatch(r'[A-Za-z_]\w*', p[1]) for p in params):
                    raise Untranslatable(f'function parameters: {s[:120]}')
                if m.group(2) in functions:
                    raise Untranslatable(f'a second function {m.group(2)}() (WGSL has no overloads)')
                clash = sorted(n + '_' for t, n in params if n + '_' in own)
                if clash:
                    raise Untranslatable(f'a name the translation reserves: {clash[0]}')
                ret = '' if m.group(1) == 'void' else f' -> {TYPES[m.group(1)]}'
                head = f'fn {m.group(2)}(' + ', '.join(f'{n}_: {TYPES[t]}' for t, n in params) + f'){ret}'
                pending = [f'var {n} = {n}_;' for t, n in params]
                functions.add(m.group(2))
                start = len(out)
            elif s.startswith('for '):
                inner = s[4:].strip()
                if not (inner.startswith('(') and _close(inner, 0) == len(inner) - 1):
                    raise Untranslatable(f'for: {s[:120]}')
                head = _for(inner, temps)
            elif re.fullmatch(r'(else\s+)?if\s*\(.*\)', s):
                k = s.index('(')
                if _close(s, k) != len(s) - 1:
                    raise Untranslatable(f'if: {s[:120]}')
                head = s[:k] + '(' + expr(s[k + 1:-1]) + ')'
            elif s == 'else':
                head = 'else'
            else:
                raise Untranslatable(f'block: {s[:120]}')
            out.append(indent() + (head + ' {').strip())
            depth += 1
            out += [indent() + p for p in pending]
            pending = []
            continue
        # term == ';'
        if not s:
            continue
        m = re.fullmatch(r'layout\(local_size_x = (\d+), local_size_y = (\d+)(?:, local_size_z = 1)?\) in', s)
        if m:
            size = (int(m.group(1)), int(m.group(2)))
            continue
        m = re.fullmatch(r'shared\s+(' + _TYPE + r')\s+(\w+)((?:\[[^\[\]]+\])+)', s)
        if m:     # sized by numbers or a constant expression of the pass's constants (TS * TS)
            t = TYPES[m.group(1)]
            for n in reversed(re.findall(r'\[([^\[\]]+)\]', m.group(3))):
                t = f'array<{t}, {expr(n)}>'
            out.append(f'var<workgroup> {m.group(2)}: {t};')
            continue
        m = re.fullmatch(r'((?:else\s+)?if\s*)(\(.*)', s)
        if m:     # if (c) statement;
            j = _close(m.group(2), 0)
            body = _body(m.group(2)[j + 1:].strip(), temps)
            out.append(indent() + f'{m.group(1).strip()} ({expr(m.group(2)[1:j])}) {{ ' + ' '.join(body) + ' }')
            continue
        m = re.fullmatch(r'else\s+(?!if\b)(.+)', s)
        if m:     # else statement;
            out.append(indent() + 'else { ' + ' '.join(_body(m.group(1), temps)) + ' }')
            continue
        m = re.fullmatch(r'for\s*(\(.*)', s)
        if m:     # for (...) statement;
            j = _close(m.group(1), 0)
            body = _body(m.group(1)[j + 1:].strip(), temps)
            out.append(indent() + _for(m.group(1)[:j + 1], temps) + ' { ' + ' '.join(body) + ' }')
            continue
        for x in _statement(s, temps):
            c = re.fullmatch(r'const (\w+): (.+?) = (.+);', x)
            if c and depth and _literal(c.group(3)):
                # A table of literals: a module-scope constant (the same value; the compilers keep
                # it in constant memory instead of building it in every invocation).
                hoisted.append(c.group(1))
                out.insert(start, x)
                start += 1
            else:
                out.append(indent() + x)
    if depth:
        raise Untranslatable('unbalanced braces')
    if entry + ' {' not in out:
        raise Untranslatable('no entry point')
    decls = _declarations('\n'.join(out))
    for name in hoisted:
        if decls.count(name) > 1 or name in functions:
            raise Untranslatable(f'a constant table {name} with another declaration of {name} in the pass')
    wgsl = '\n'.join(out) + '\n'
    _check(wgsl, functions, names | roots)
    return wgsl


def _declarations(wgsl):
    """The names the WGSL text declares (variables, constants, functions, parameters), once per
    declaration."""
    return [a or b for a, b in re.findall(r'\b(?:var(?:<\w+>)?|const|let|fn)\s+(\w+)|'
                                          r'\b(\w+)\s*:\s*(?:vec|mat|array|[fiu]32|bool)', wgsl)]


def _literal(e):
    """Whether WGSL expression e is made of numbers and constructors only."""
    words = set(re.findall(r'\b[A-Za-z_]\w*\b', re.sub(r'\b\d[\w.]*(?:[eE][+-]?\d+)?', '', e)))
    return words <= set(TYPES.values()) | {'array', 'vec2', 'vec3', 'vec4'}


def _check(wgsl, functions, names):
    """Raise when GLSL is left over, a function is called that is neither a WGSL builtin, a type,
    one of the pass nor one of `names` (the caller's prelude and glue), or a name is used that
    nothing declares."""
    code = re.sub(r'@builtin\([^)]*\)|@workgroup_size\([^)]*\)|@\w+', '', wgsl)
    m = _LEFT.search(code)
    if m:
        line = next(x for x in code.split('\n') if m.group(0) in x)
        raise Untranslatable(f'untranslated GLSL: {line.strip()[:120]}')
    types = set(TYPES.values()) | {'vec2', 'vec3', 'vec4'}
    for name in sorted(set(re.findall(r'\b([A-Za-z_]\w*)\s*\(', code))):
        if name in BUILTINS or name in types or name in functions or name in names or name in (
                'main', 'for', 'if', 'return'):
            continue
        raise Untranslatable(f'a call to {name}()')
    words = re.sub(r'(?<![\w.])\d[\w.]*(?:[eE][+-]?\d+)?|(?<!\w)\.\d\w*', ' ', code)   # numbers
    words = re.sub(r'\.\s*[A-Za-z_]\w*', '', words)                                       # members
    known = (KEYWORDS | types | BUILTINS | set(BUILTIN_IDS.values()) | functions | names | {'main'} |
             set(_declarations(code)))
    unknown = sorted(set(re.findall(r'\b[A-Za-z_]\w*\b', words)) - known)
    if unknown:
        raise Untranslatable(f'a name nothing declares: {unknown[0]}')
