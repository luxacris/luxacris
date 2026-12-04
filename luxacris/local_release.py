# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""New versions in the local player: the Video page's New versions row and its page (the switch
both players share, what the last check found, Download while a newer release is out). The check
and the notice are luxacris.release_check's; nothing here uses the network, and Download only opens
the release page in the browser."""
from . import release_check
from .picture_status import Reason
from .local_features import Feature

PAGE = 'versions'


class ReleaseFeature(Feature):
    PAGES = {PAGE: release_check.TITLE}
    PARENTS = {PAGE: 'video'}

    def main_rows(self):
        return [('video', (release_check.TITLE, release_check.row_value(), 'update', PAGE))]

    def status_text(self, page):
        return release_check.status_line() if page == PAGE else None

    def fill(self, menu, page):
        if page != PAGE:
            return False
        menu.status_note = menu.note(release_check.status_line())
        reason = release_check.off_reason()
        on = not reason and release_check.enabled()
        menu.toggle_row(release_check.SWITCH, '', on,
                        menu._stay(PAGE, lambda: self.switch(not release_check.enabled()), release_check.SWITCH),
                        opens=None if on else 'network',     # on: a check due runs now
                        reason=Reason(release_check.status_line(), reason) if reason else None)
        found = None if reason else release_check.newer(release_check.read_state(), release_check.running_version())
        if found and on:
            tag, url = found
            menu.row('Download', release_check.shown(tag), callback=lambda: release_check.open_page(url), opens='browser')
        menu.note(release_check.NOTE, 'muted')
        return True

    def switch(self, on):
        """Off: the notice goes and nothing more is asked (release_check.check reads the switch
        before each request). On: a release already seen is said again on the home page, and a
        check that is due runs now. A change Windows did not save changes neither: the player says so."""
        if not release_check.set_enabled(on, self.window.settings_check):
            return
        if on:
            release_check.start(self.window, delay=0)
        else:
            release_check.withdraw(self.window)


FEATURES = (ReleaseFeature,)
