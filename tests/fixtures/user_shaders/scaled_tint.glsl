// A test shader for the Your shaders tests: a slight green tint after scaling.
//!HOOK SCALED
//!BIND HOOKED
//!DESC test scaled tint

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    color.rgb *= vec3(0.98, 1.0, 0.98);
    return color;
}
