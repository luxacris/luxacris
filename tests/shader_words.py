# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""GLSL's and mpv's vocabulary for the tests that check a generated shader's names are neutral
(docs/dev/names.md, Shader pass names): every word any user shader may use, not the ones a
plugin happens to use. A built-in function's name counts only where it is called (code_names), so
a name the shader declares is still checked when it equals one."""
from itertools import product
import re

from luxacris.shader_write import GLSL_WORDS as _GLSL

# GLSL's built-in functions: words of the vocabulary only when followed by "(".
FUNCTIONS = frozenset('''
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
'''.split())
_SWIZZLES = {''.join(p) for letters in ('xyzw', 'rgba', 'stpq') for n in range(1, 5)
             for p in product(letters, repeat=n)}
_BUILTINS = set('''
    gl_GlobalInvocationID gl_LocalInvocationID gl_LocalInvocationIndex gl_WorkGroupID gl_WorkGroupSize
    gl_NumWorkGroups gl_FragCoord
'''.split())
_FORMATS = {f'{channels}{bits}{kind}' for channels in ('r', 'rg', 'rgb', 'rgba')
            for bits, kinds in (('8', ('', 'ui', 'i')), ('16', ('', 'f', 'hf', 'ui', 'i')), ('32', ('f', 'ui', 'i')))
            for kind in kinds}
# GLSL's keywords, types, preprocessor words, built-in variables, swizzles and image formats, and
# what libplacebo provides; never a built-in function's name (FUNCTIONS, code_names).
GLSL_WORDS = frozenset((_GLSL - FUNCTIONS) | _SWIZZLES | _BUILTINS | _FORMATS)

# mpv's user-shader directives and their values, the hook names, and what mpv binds for a hook.
MPV_WORDS = frozenset('''
    HOOK BIND SAVE DESC WIDTH HEIGHT OFFSET WHEN COMPONENTS COMPUTE TEXTURE SIZE FORMAT FILTER BORDER
    BUFFER VAR STORAGE PARAM TYPE MINIMUM MAXIMUM DYNAMIC CONSTANT DEFINE ENUM LINEAR NEAREST CLAMP
    REPEAT MIRROR
    RGB LUMA CHROMA ALPHA NATIVE CHROMA_SCALED ALPHA_SCALED XYZ MAIN SIGMOID PREKERNEL POSTKERNEL SCALED
    PREOUTPUT OUTPUT
    HOOKED HOOKED_raw HOOKED_pos HOOKED_size HOOKED_pt HOOKED_mul HOOKED_rot HOOKED_off HOOKED_tex
    HOOKED_texOff hook out_image frame random input_size target_size tex_offset
'''.split()) | frozenset(
    # the player's mpv build (installer/mpv-patches, libplacebo-0012, -0013, -0015 and -0016): //!PERSIST, and
    # the frames after the picture, a plane of them at a plane's stage (NEXT_<plane>, NEXT2_, NEXT3_) and as
    # rendered up to the output stage there (NEXT_OUTPUT...), with their _valid
    ['PERSIST'] + [f'NEXT{n}_{plane}{part}' for n in ('', '2', '3')
                   for plane in ('RGB', 'LUMA', 'CHROMA', 'ALPHA', 'XYZ', 'OUTPUT')
                   for part in ('', '_raw', '_pos', '_size', '_pt', '_mul', '_rot', '_off', '_valid')])

_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_CALL = re.compile(r'\s*\(')


def code_names(code):
    """Every name in code, except a built-in function's name where it is called."""
    return {m.group() for m in _NAME.finditer(code)
            if not (m.group() in FUNCTIONS and _CALL.match(code, m.end()))}
