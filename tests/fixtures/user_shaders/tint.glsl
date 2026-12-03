// A test shader for the Your shaders tests: a slight warm tint on the picture before scaling.
//!HOOK MAIN
//!BIND HOOKED
//!DESC test tint

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    color.rgb *= vec3(1.0, 0.97, 0.94);
    return color;
}
