"""The list of sites, and a live run through it.

The live part needs the internet and takes a few minutes, so it only runs when
asked:  $env:CLIPDOCK_LIVE = 1; python -m unittest tests.test_sites
"""

from __future__ import annotations

import os
import unittest

from tools.check_sites import PLAYABLE, check_all, listed
from youtube_downloader.core.links import find_links, guess


class SiteListTests(unittest.TestCase):
    def test_every_link_is_usable(self) -> None:
        for site in listed():
            with self.subTest(site.name):
                self.assertTrue(site.links)
                self.assertEqual(find_links("\n".join(site.links)), list(site.links))

    def test_copy_protected_services_are_refused_and_no_others(self) -> None:
        for site in listed():
            with self.subTest(site.name):
                self.assertEqual(bool(guess(site.links[0]).blocked), site.kind == "copy-protected")

    def test_sites_that_do_not_work_say_why(self) -> None:
        for site in listed():
            if site.kind == "not working":
                self.assertTrue(site.because, site.name)


@unittest.skipUnless(os.environ.get("CLIPDOCK_LIVE"), "set CLIPDOCK_LIVE=1 to try real sites")
class LiveTests(unittest.TestCase):
    def test_every_site_opens_as_what_it_is(self) -> None:
        unsure = []
        for result in check_all(listed()):
            with self.subTest(result.site.name):
                if result.outcome in {"gone", "offline"}:
                    unsure.append(f"{result.site.name} ({result.outcome})")
                    continue
                if result.site.kind in PLAYABLE:
                    self.assertEqual(result.outcome, "works", result.detail)
                else:
                    self.assertIn(result.outcome, {"refused", "known"}, "it works now, so tests/sites.json should say so")
        if unsure:
            print("\nNo answer, so not judged:", ", ".join(unsure))


if __name__ == "__main__":
    unittest.main()
