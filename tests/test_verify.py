import unittest
from intelliresearch.verify import check_claim, missing_numbers, passages, quote_in_source

SRC = "Revenue rose 12% to $48.2 million in 2025.\nThe fee is “$150,000” per annum. Net change was -5% overall."


class Quotes(unittest.TestCase):
    def test_formatting_is_ignored(self):
        self.assertTrue(quote_in_source('the FEE is "$150,000" per  annum', SRC))

    def test_changed_word_digit_sign_or_symbol_fails(self):
        for quote in ("Revenue fell 12% to $48.2 million", "Revenue rose 13% to $48.2 million",
                      "Net change was 5% overall", "Revenue rose 12 to $48.2 million"):
            self.assertFalse(quote_in_source(quote, SRC), quote)

    def test_markdown_link_reads_as_its_text(self):
        self.assertTrue(quote_in_source("Irys combines swarm coordination", "[Irys](https://irys.ai) combines swarm coordination"))

    def test_partial_word_is_not_a_match(self):
        self.assertFalse(quote_in_source("evenue rose 12% to", SRC))

    def test_ellipsis_in_order_only(self):
        self.assertTrue(quote_in_source("Revenue rose 12% ... in 2025", SRC))
        self.assertFalse(quote_in_source("in 2025 ... Revenue rose 12%", SRC))

    def test_ellipsis_cannot_join_distant_text(self):
        text = "The drug was tested " + "filler " * 200 + "and proved fatal"
        self.assertFalse(quote_in_source("The drug was tested ... and proved fatal", text))

    def test_ellipsis_retries_later_start(self):
        text = "we grew fast " + "filler " * 200 + "we grew fast in India"
        self.assertTrue(quote_in_source("we grew fast ... in India", text))


class Numbers(unittest.TestCase):
    def test_equivalent_forms(self):
        for a, b in (("$1.5 million", "1,500,000"), ("₹2 lakh", "200,000"), ("₹2,00,000", "2 lakh"),
                     ("3 markets", "three markets"), ("12 percent", "12%"), ("$10M", "10 million")):
            self.assertEqual(missing_numbers(a, b), [], (a, b))

    def test_mismatches(self):
        self.assertEqual(missing_numbers("grew 29%", "grew 28%"), ["29%"])
        self.assertEqual(missing_numbers("grew 29%", "added 29 stores"), ["29%"])
        self.assertEqual(missing_numbers("$5 million", "$5 billion"), ["5000000"])


class Claims(unittest.TestCase):
    def test_codes(self):
        cases = [("Revenue rose 12%.", "Revenue rose 12% to $48.2 million", "verified"),
                 ("Revenue rose 21%.", "Revenue rose 12% to $48.2 million", "number_mismatch"),
                 ("Cash is high.", "Cash stood at a record high", "quote_not_found"),
                 ("Revenue rose.", "Revenue rose", "quote_too_short"), ("Revenue rose.", "", "no_quote")]
        for claim, quote, code in cases:
            self.assertEqual(check_claim(claim, quote, SRC).code, code)

    def test_absence_needs_a_quote_that_says_so(self):
        src = "The benefits are projections, not measured results. We do not disclose customer names."
        benefits, names = "The benefits are projections, not measured results", "We do not disclose customer names"
        for claim in ("The firm provides no benchmarks.", "It does not provide specific metrics.", "It lacks data."):
            self.assertEqual(check_claim(claim, benefits, src).code, "absence_claim", claim)
        self.assertTrue(check_claim("The firm does not disclose customer names.", names, src).ok)
        self.assertTrue(check_claim("The benefits are not measured results.", benefits, src).ok)


class WrongRejections(unittest.TestCase):
    """Causes found by the first benchmark, and the mistakes the fixes must not let through."""
    SRC = ("= Changes\n== Git 2.55\nSome text.\n== Git 3.0\nThe default hash will change from sha1 to SHA-256. "
           + "filler " * 200 + "Users can opt in by setting the config. Sales rose 3.5 points in 2025. FY2024 was flat.")

    def test_distant_passages_each_stand_alone(self):
        q = "The default hash will change ... Users can opt in by setting the config"
        self.assertTrue(quote_in_source(q, self.SRC))
        self.assertFalse(quote_in_source("The default hash will change ... by setting the", self.SRC))
        self.assertFalse(quote_in_source("The default hash will change ... Users can never opt in", self.SRC))

    def test_names_with_digits(self):
        hash_, opt = "The default hash will change from sha1 to SHA-256", "Users can opt in by setting the config"
        self.assertTrue(check_claim("In Git 3.0 the default hash becomes sha256.", hash_, self.SRC).ok)
        self.assertTrue(check_claim("Users can opt in before Git 3.0.", opt, self.SRC).ok)
        for claim, quote in (("In Git 4.0 the hash changes.", hash_),             # no such name in the source
                             ("The hash becomes SHA-512.", hash_),
                             ("Users can opt in, up 3.5%.", opt), ("Users gained 3.5 points.", opt),
                             ("Users can opt in since 2025.", opt), ("In FY2024 users can opt in.", opt)):
            self.assertEqual(check_claim(claim, quote, self.SRC).code, "number_mismatch", claim)

    def test_quote_naming_another_version_wins(self):
        src = "Git 2.55 enables Rust by default. Git 3.0 removes the option. Use sha1 or sha256 here."
        self.assertFalse(check_claim("Git 3.0 enables Rust by default.", "Git 2.55 enables Rust by default", src).ok)

    def test_passages_carry_section_and_surroundings(self):
        found = passages("The default hash will change ... Users can opt in by setting", self.SRC)
        self.assertEqual([f["section"] for f in found], ["Changes > Git 3.0"] * 2)
        self.assertIn("from sha1 to SHA-256", found[0]["context"])
        self.assertIn("Sales rose", found[1]["context"])

    def test_version_from_the_documents_own_title(self):
        src = "Git v2.50 Release Notes\n=====\n * The maintenance command learns to expire reflog entries.\n"
        quote = "The maintenance command learns to expire reflog entries"
        check = lambda claim: check_claim(claim, quote, src, "RelNotes/2.50.0.adoc").ok
        self.assertTrue(check("In Git 2.50.0 maintenance can expire reflog entries."))
        self.assertTrue(check("Git 2.50 maintenance can expire reflog entries."))
        for wrong in ("Git 2.52 maintenance can expire reflog entries.", "Git 2.50.1 can expire reflog entries.",
                      "Python 2.50 can expire reflog entries.", "Maintenance is 2.50 times faster."):
            self.assertFalse(check(wrong), wrong)

    def test_deprecation_version_does_not_hide_the_removal_version(self):
        src = "What's New In Python 3.10\nThe foo command deprecated in Python 3.8 has been removed. Python 3.9 is older.\n"
        quote = "The foo command deprecated in Python 3.8 has been removed"
        check = lambda claim: check_claim(claim, quote, src, "whatsnew-3.10.txt").ok
        self.assertTrue(check("The foo command was removed in Python 3.10."))
        self.assertFalse(check("The foo command was removed in Python 3.9."))
        self.assertFalse(check("The foo command was removed in Python 3.11."))
        self.assertFalse(check("The foo command was deprecated in Python 3.10."))
