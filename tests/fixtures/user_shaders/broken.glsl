// A test shader for the Your shaders tests: reads as an mpv shader, but its GLSL does not compile.
//!HOOK MAIN
//!BIND HOOKED
//!DESC test broken

vec4 hook()
{
    return HOOKED_texOff(0) * undefined_name_here;
}
