// A test shader for the Your shaders tests: a slight cool tint on the displayed picture.
//!HOOK OUTPUT
//!BIND HOOKED
//!DESC test output tint

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    color.rgb *= vec3(0.96, 0.98, 1.0);
    return color;
}
