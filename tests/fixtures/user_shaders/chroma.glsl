// A test shader for the Your shaders tests: works on the chroma planes, leaving them as they are.
//!HOOK CHROMA
//!BIND HOOKED
//!DESC test chroma

vec4 hook()
{
    return HOOKED_texOff(0);
}
