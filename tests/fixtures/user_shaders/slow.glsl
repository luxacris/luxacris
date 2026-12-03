// A test shader for the Your shaders tests: deliberately slow (a long loop per pixel on the
// output), to be over the check's time limit a frame. The result is the picture as it is.
//!HOOK OUTPUT
//!BIND HOOKED
//!DESC test slow loop

#define LOOPS 20000

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    float x = color.g + 0.5;
    for (int i = 0; i < LOOPS; i++)
        x = fract(sin(x * 12.9898 + float(i)) * 43758.5453);
    color.rgb += vec3(x * 1e-9);
    return color;
}
