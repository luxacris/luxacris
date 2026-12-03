// A test shader for the Your shaders tests: a slight cool tint that runs only where the picture is shown smaller.
//!HOOK MAIN
//!BIND HOOKED
//!DESC test smaller tint
//!WHEN OUTPUT.w HOOKED.w <

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    color.rgb *= vec3(0.94, 0.97, 1.0);
    return color;
}
