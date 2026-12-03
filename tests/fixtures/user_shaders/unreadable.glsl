// A test shader for the Your shaders tests: a hook mpv does not have.
//!HOOK NOWHERE
//!BIND HOOKED

vec4 hook()
{
    return HOOKED_texOff(0);
}
