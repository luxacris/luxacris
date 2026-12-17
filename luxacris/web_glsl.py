# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The player's GLSL passes as WGSL, for the plugins' browser scripts (luxacris.web_restore,
luxacris.web_double, luxacris.web_sharpen, luxacris.web_rescale).

The player's generators emit a small, regular GLSL subset: `#define`s (object-like, and
function-like ones expanded at their calls), `#if`/`#elif`/`#else`/`#endif` on whether a macro equals a
number, helper functions, shared arrays (sized by constant expressions), declarations, vector and
matrix constructors (a vector of one scalar per component converts each to its type, as GLSL's
does), the ?: operator, fp16 packing, bit casts, barriers, `for`/`if`/`else` (with a block or one
statement; a `for` or `else` whose body is a `for` with a block), `mix` choosing by a
vector relation (`select`), and a number given to `clamp`, `min` or `max` for a vector the call's
value is (a declared vector's initialiser, a value assigned to it, a function's return value: WGSL
takes the vector). `translate()` maps that subset statement by statement and raises `Untranslatable`
when it meets:
- a preprocessor line other than these, a condition other than `NAME == number` (or `!=`), a block
  comment, a block other than a function, `for`, `if`/`else` or a bare one (`while`, `do`, `switch`,
  `struct`), a function parameter with a qualifier or an array type, an assignment to a swizzle of
  several components;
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


_NUMBER = re.compile(r'[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[uU]?')
_RELATION = re.compile(r'(?:' + '|'.join(RELATIONS) + r')\(')


def _mix(name, a):
    """GLSL's mix choosing by a vector relation, as WGSL's select (WGSL's mix takes no booleans)."""
    if len(a) == 3 and _RELATION.match(a[2]):
        return f'select({a[0]}, {a[1]}, {a[2]})'
    return 'mix@(' + ', '.join(a) + ')'


_SCALARS = {'': 'float', 'i': 'int', 'u': 'uint', 'b': 'bool'}
_COMPONENTS = tuple(f'{k}vec{n}' for k in _SCALARS for n in (2, 3, 4))


# The numbers WGSL takes as each scalar as they are (its abstract numbers).
_TAKES = {'float': re.compile(r'[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?'), 'int': re.compile(r'[+-]?\d+'),
          'uint': re.compile(r'\d+[uU]?'), 'bool': re.compile(r'true|false')}


def _components(name, a):
    """A vector built of one scalar per component: each scalar converted to the vector's own, unless
    it is a number WGSL takes as one (a GLSL constructor converts its arguments, WGSL's takes them of
    its type)."""
    t = _SCALARS[name[:-4]]
    if len(a) == int(name[-1]):
        a = [x if _TAKES[t].fullmatch(x.strip()) else f'{t}({x})' for x in a]
    return name + '@(' + ', '.join(a) + ')'


def expr(e):
    """One GLSL expression in WGSL."""
    e = _ternary(e.strip())
    e = _calls(e, ('mix',), _mix).replace('mix@(', 'mix(')
    e = re.sub(r'\b(' + '|'.join(_COMPONENTS) + r')@\(', r'\1(', _calls(e, _COMPONENTS, _components))
    e = _calls(e, RELATIONS, lambda name, a: f'({a[0]} {RELATIONS[name]} {a[1]})')
    e = re.sub(r'\b(' + _TYPE + r')\[(\d+)\]\(', lambda m: f'array<{TYPES[m.group(1)]}, {m.group(2)}>(', e)
    e = re.sub(r'\b(' + _TYPE + r')\(', lambda m: f'{TYPES[m.group(1)]}(', e)
    e = re.sub(r'\b(' + '|'.join(RENAMED) + r')\(', lambda m: f'{RENAMED[m.group(1)]}(', e)
    e = re.sub(r'\b(' + '|'.join(BUILTIN_IDS) + r')\b', lambda m: BUILTIN_IDS[m.group(1)], e)
    return e


_VECTORS = {t for t in TYPES if t[0] in 'biu' and t[1:4] == 'vec' or t.startswith('vec')}


def _typed(e, t):
    """GLSL expression e, whose value is of GLSL type t: where e is a call of clamp, min or max and t a
    vector, each number among its arguments as that vector (WGSL takes no scalar there), the same in
    its arguments that are such calls."""
    e = e.strip()
    m = re.match(r'(clamp|min|max)\(', e)
    if t not in _VECTORS or not m or _close(e, m.end() - 1) != len(e) - 1:
        return e
    args = [a.strip() for a in _split(e[m.end():-1], ',')]
    return m.group(1) + '(' + ', '.join(f'{t}({a})' if _NUMBER.fullmatch(a) else _typed(a, t) for a in args) + ')'


class _Scope:
    """What a statement's translation knows of the pass so far: the GLSL type of each name declared in
    the current function (its parameters too), the function's return type, and the count of the
    temporaries it wrote."""

    def __init__(self):
        self.types, self.ret, self.temps = {}, None, 0


def _declarators(rest):
    """'a = e, b[4]' -> [(name, array size or None, initialiser or None)]."""
    out = []
    for part in _split(rest, ','):
        m = re.fullmatch(r'\s*(\w+)(?:\[(\d+)\])?\s*(?:=\s*(.+?))?\s*', part, re.S)
        if not m:
            raise Untranslatable(f'declaration: {rest[:120]}')
        out.append(m.groups())
    return out


def _declaration(s, scope):
    """A GLSL declaration statement as WGSL statements, or None when s is not one."""
    m = re.fullmatch(r'(const\s+)?(' + _TYPE + r')\s+(\w.*)', s, re.S)
    if not m or re.match(r'\w+\s*\(', m.group(3)):
        return None
    const, t = bool(m.group(1)), TYPES[m.group(2)]
    out = []
    for name, size, init in _declarators(m.group(3)):
        if not size:
            scope.types[name] = m.group(2)
            init = init and _typed(init, m.group(2))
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


def _assignment(s, scope):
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
    if op == '=' and lhs in scope.types:
        rhs = _typed(rhs, scope.types[lhs])
    sw = re.fullmatch(r'(.+)\.([xyzw]{2,4}|[rgba]{2,4})', lhs)
    if sw and op != '=':
        # WGSL cannot assign to a swizzle of several components: one component at a time.
        scope.temps += 1
        t = f'sw{scope.temps}_'
        return [f'{{ let {t} = {expr(rhs)};'] + [f'{expr(sw.group(1))}.{c} {op} {t}.{"xyzw"[k]};'
                                                 for k, c in enumerate(sw.group(2))] + ['}']
    if sw:
        raise Untranslatable(f'assignment to a swizzle: {s[:120]}')
    return [f'{expr(lhs)} {op} {expr(rhs)}']


def _for(inner, scope):
    """A for header, '(init; condition; step)', in WGSL."""
    init, cond, step = (x.strip() for x in _split(inner[1:-1], ';'))
    init = (_declaration(init, scope) or [_assignment(init, scope)[0]])
    if len(init) != 1:
        raise Untranslatable(f'for with several declarations: {inner[:120]}')
    return f'for ({init[0]}; {expr(cond)}; {_assignment(step, scope)[0]})'


def _loops(s, scope):
    """The block header s, `for (...)` or `else` followed by one or more `for (...)` (each the one
    statement of the one before it, the last with the block), as WGSL headers, each to open a block of
    its own; None when s is not one."""
    heads = []
    rest = s
    if re.match(r'else\b', rest):
        heads.append('else')
        rest = rest[4:].strip()
    while rest.startswith('for'):
        inner = rest[3:].strip()
        if not inner.startswith('('):
            return None
        j = _close(inner, 0)
        heads.append(_for(inner[:j + 1], scope))
        rest = inner[j + 1:].strip()
    return heads if rest == '' and heads and heads[-1] != 'else' else None


def _body(s, scope):
    """The one statement an if, else or for has without braces, as WGSL lines; a statement that is
    itself an if, for, else or loop is refused (WGSL needs its braces, and an else would attach
    differently)."""
    m = re.match(r'(if|for|else|while|do|switch)\b', s)
    if m:
        raise Untranslatable(f'a one-statement body that is itself {m.group(1)}: {s[:120]}')
    return _statement(s, scope)


def _statement(s, scope):
    """A simple statement (no block) as WGSL lines (each one ends with ';' or is a brace)."""
    if s == 'return' or s.startswith('return '):
        return [('return ' + expr(_typed(s[6:], scope.ret))).rstrip() + ';']
    decl = _declaration(s, scope)
    lines = decl if decl is not None else _assignment(s, scope)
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
    branches = []      # each open #if: [its lines kept now, a branch kept already, the lines around it kept, #else seen]
    for line in src.split('\n'):
        line = re.sub(r'//.*', '', line).rstrip()
        s = line.strip()
        kept = all(b[0] for b in branches)
        c = re.fullmatch(r'#(if|elif|else|endif)\b\s*(.*)', s)
        if c:
            kind, cond = c.groups()
            if kind == 'if':
                on = kept and _condition(cond, macros)
                branches.append([on, on, kept, False])
                continue
            if not branches or kind != 'endif' and branches[-1][3]:
                raise Untranslatable(f'preprocessor line: {s[:120]}')
            b = branches[-1]
            if kind == 'endif':
                branches.pop()
            elif kind == 'else':
                b[0], b[1], b[3] = b[2] and not b[1], True, True
            else:
                b[0] = b[2] and not b[1] and _condition(cond, macros)
                b[1] = b[1] or b[0]
            continue
        if not kept:
            continue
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
    if branches:
        raise Untranslatable('#if without its #endif')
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


def _condition(text, macros):
    """An #if's condition, `a == b` or `a != b`, each a number or a macro that is one."""
    m = re.fullmatch(r'(\w+)\s*(==|!=)\s*(\w+)', text.strip())
    values = [macros.get(v, v).strip() for v in (m.group(1), m.group(3))] if m else []
    if not m or not all(re.fullmatch(r'\d+', v) for v in values):
        raise Untranslatable(f'preprocessor condition: {text.strip()[:120]}')
    return (int(values[0]) == int(values[1])) == (m.group(2) == '==')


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
    out, size, depth, scope, functions = [], None, 0, _Scope(), set()
    opened = []           # the blocks each '{' opened (a for or else whose body is a for opens two)
    pending = []          # statements to open the next block with (a function's parameters)
    start, hoisted = 0, []    # where the current top-level function begins; constant tables moved out
    indent = lambda: '  ' * depth  # noqa: E731
    for s, term in items:
        if term == '}':
            if s:
                raise Untranslatable(f'a statement without ";": {s[:120]}')
            if not opened:
                raise Untranslatable('unbalanced braces')
            for _ in range(opened.pop()):
                depth -= 1
                out.append(indent() + '}')
            continue
        if term == '{':
            m = re.fullmatch(r'(' + _TYPE + r'|void)\s+(\w+)\s*\((.*)\)', s)
            loops = _loops(s, scope) if re.match(r'(for|else)\b', s) else None
            if s == '':
                head = ''
            elif s == 'void main()':
                if size is None:
                    raise Untranslatable('a pass without its workgroup size')
                start = len(out)
                out.append(f'@compute @workgroup_size({size[0]}, {size[1]})')
                head = entry
                scope.types, scope.ret = {}, None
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
                scope.types, scope.ret = {n: t for t, n in params}, m.group(1)
                functions.add(m.group(2))
                start = len(out)
            elif loops:
                for head in loops[:-1]:
                    out.append(indent() + head + ' {')
                    depth += 1
                head = loops[-1]
            elif s.startswith('for '):
                raise Untranslatable(f'for: {s[:120]}')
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
            opened.append(len(loops) if loops else 1)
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
            body = _body(m.group(2)[j + 1:].strip(), scope)
            out.append(indent() + f'{m.group(1).strip()} ({expr(m.group(2)[1:j])}) {{ ' + ' '.join(body) + ' }')
            continue
        m = re.fullmatch(r'else\s+(?!if\b)(.+)', s)
        if m:     # else statement;
            out.append(indent() + 'else { ' + ' '.join(_body(m.group(1), scope)) + ' }')
            continue
        m = re.fullmatch(r'for\s*(\(.*)', s)
        if m:     # for (...) statement;
            j = _close(m.group(1), 0)
            body = _body(m.group(1)[j + 1:].strip(), scope)
            out.append(indent() + _for(m.group(1)[:j + 1], scope) + ' { ' + ' '.join(body) + ' }')
            continue
        for x in _statement(s, scope):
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
