// A test shader for the Your shaders tests: the luma at twice its size, sampled bilinearly.
//!HOOK LUMA
//!BIND HOOKED
//!WIDTH HOOKED.w 2 *
//!HEIGHT HOOKED.h 2 *
//!DESC test doubler

vec4 hook()
{
    return HOOKED_tex(HOOKED_pos);
}
