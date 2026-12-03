// A test shader for the Your shaders tests: a warm tint on the picture before scaling, as strong as its
// parameter says; the second parameter is a list of names, which keeps its first.
//!PARAM strength
//!DESC Tint strength
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.5

//!PARAM tone
//!TYPE ENUM DEFINE
WARM
COOL

//!HOOK MAIN
//!BIND HOOKED
//!DESC test strength tint

vec4 hook()
{
    vec4 color = HOOKED_texOff(0);
    vec3 tint = tone == WARM ? vec3(1.0, 0.94, 0.88) : vec3(0.88, 0.94, 1.0);
    color.rgb *= mix(vec3(1.0), tint, strength);
    return color;
}
