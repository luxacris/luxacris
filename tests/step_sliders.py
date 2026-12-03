# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The gear menus' step sliders (step_slider) for the menu tests: found on the open page by title, read as
'title value' (as a row's accessible name reads), picked by a step's title as the slider would."""
from luxacris.step_slider import StepSlider


def sliders(menu):
    return menu.body.findChildren(StepSlider) if menu.body is not None else []


def slider_names(menu):
    """The open page's step sliders as 'title value'."""
    return [f'{s.title} {s.value}'.strip() for s in sliders(menu)]


def slider(menu, title):
    """The open page's step slider ``title``."""
    return next(s for s in sliders(menu) if s.title == title)


def pick(menu, title, step):
    """Pick step ``step`` (its title) of the open page's slider ``title``."""
    assert slider(menu, title).pick_title(step), (title, step)


def step_titles(menu, title):
    return [step['title'] for step in slider(menu, title).steps]
