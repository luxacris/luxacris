// A test shader for the Your shaders tests: returns the picture as it is.
//!HOOK MAIN
//!BIND HOOKED
//!DESC test identity

vec4 hook()
{
    return HOOKED_texOff(0);
}
