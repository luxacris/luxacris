# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""mpv's GPU contexts and the GPU API each one is.

The shader generators read it for their per-API forms (Double's layout); `gpu_api` and
`matrix_cores` read it too and re-export these names. It is in the shader layer, so it
imports nothing of the player (docs/dev/architecture.md, Layers).
"""

__all__ = ['CONTEXTS', 'context_api', 'vulkan_context']

# mpv's GPU contexts (mpv --gpu-context=help) by API.
CONTEXTS = {'winvk': 'vulkan', 'displayvk': 'vulkan', 'waylandvk': 'vulkan', 'x11vk': 'vulkan', 'macvk': 'vulkan',
            'androidvk': 'vulkan', 'd3d11': 'd3d11', 'angle': 'opengl', 'win': 'opengl', 'dxinterop': 'opengl',
            'wayland': 'opengl', 'x11egl': 'opengl', 'x11': 'opengl', 'drm': 'opengl', 'android': 'opengl'}


def context_api(context) -> str | None:
    """The API of mpv's current-gpu-context ('winvk' -> 'vulkan'), None if unknown."""
    return CONTEXTS.get(str(context or '').strip().lower())


def vulkan_context(gpu_context):
    """mpv's current-gpu-context (or the API asked for) is a Vulkan one ('winvk', ...)."""
    ctx = str(gpu_context or '').lower()
    return ctx == 'vulkan' or ctx.endswith('vk')
