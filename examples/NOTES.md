# Notes on the example report

Saved in `python-upgrade/`. Sources: the official "What's New" pages for Python 3.9 and 3.10.

- **This is the third run.** The first put two 3.9 changes under 3.10. The second let the false `bdist_wininst` claim through
  because of a mistake in the fix. The code was corrected after each, so this is a tuned example, not a test of accuracy.
  The earlier runs are kept in `python-upgrade-run-1/` and `python-upgrade-run-2/`.
- **Of the 6 rejected claims, 1 was false** (`bdist_wininst` in 3.9). The other 5 look correct and were rejected because the
  quote did not repeat the version number.
- **The removed sentence was partly right.** Only the `parser` module was wrong, but the whole sentence was removed.
- **One wording mistake remains:** the report calls `sys.callstats()`, `sys.getcheckinterval()` and
  `sys.setcheckinterval()` "C API functions". They are Python functions.
- **It was made before the second try was added.** New reports can rescue some claims that this one rejects.
- **It is not complete.** Some claims passed but were not used in the answer. They are listed under Evidence.

## Second example: a web page

Saved in `web-page-pep-594/`. Source: https://peps.python.org/pep-0594/, added in the app by its link. This was the first run on
this page, with no changes to the code afterwards.

- Of 14 claims, the code rejected 4 at first. Three passed on a second try, and the answer relies on them.
- The Skeptic stopped the second try of a claim that modules were scheduled for removal in 3.11. The page lists 3.11 as the
  version where many were deprecated.
- It is one example, not a measurement.
