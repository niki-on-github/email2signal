import re
import unittest
from pathlib import Path

from email2signal.filters import ConfigError, Filters


def matches(rule, sender="bot@git.test", subject="", body=""):
    return Filters.parse(f"filters: [{rule}]").match(sender, subject, body) is not None


class FiltersTest(unittest.TestCase):
    def test_sender(self):
        for pattern, expected in {
            "bot@git.test": True,
            "BOT@Git.Test": True,
            "*@git.test": True,
            "bot@*": True,
            "*git*": True,
            "b*@*.test": True,
            "git.test": False,
            "*@git": False,
            "ot@*": False,
            "bot@git?test": False,
            "bot@gitxtest": False,
        }.items():
            with self.subTest(pattern):
                self.assertEqual(matches(f'{{from: "{pattern}"}}'), expected)

    def test_all_senders(self):
        for rule in ('{from: "*", subject: x}', "{subject: x}"):
            self.assertTrue(matches(rule, subject="x"))
            self.assertTrue(matches(rule, sender="", subject="x"))
            self.assertFalse(matches(rule, subject="y"))

    def test_whole_words(self):
        for subject, expected in {
            "PR Merged!": True,
            "[merged]": True,
            "unmerged": False,
            "merged_at": False,
        }.items():
            with self.subTest(subject):
                self.assertEqual(matches("{subject: merged}", subject=subject), expected)
        self.assertTrue(matches("{subject: '[repo] (x)'}", subject="a [repo] (x) b"))
        self.assertTrue(matches("{body: 'two  words'}", body="has two\r\nwords"))

    def test_regex(self):
        rule = r"{subject: '/^\[.*\] pushed/'}"
        self.assertTrue(matches(rule, subject="[repo] Pushed x"))
        self.assertFalse(matches(rule, subject="metrics [a] pushed"))

    def test_all_keys_have_to_match(self):
        rule = '{from: ["a@*", "bot@*"], subject: [x, y], body: z}'
        self.assertTrue(matches(rule, subject="y", body="z"))
        self.assertFalse(matches(rule, subject="y"))
        self.assertFalse(matches(rule, subject="z", body="y"))
        self.assertFalse(matches(rule, sender="c@d", subject="y", body="z"))

    def test_first_matching_rule(self):
        filters = Filters.parse('{"filters": [{"name": "a", "subject": "x"}, {"subject": "y"}]}')
        self.assertEqual(filters.match("", "x y", "").name, "a")
        self.assertEqual(filters.match("", "y", "").name, "filter 2")

    def test_empty(self):
        for text in ("", "filters:", "filters: []"):
            self.assertIsNone(Filters.parse(text).match("a@b", "x", "y"))

    def test_invalid(self):
        for text in (
            "filters: [",
            "filter: []",
            "[]",
            "filters: {subject: x}",
            "filters: [x]",
            "filters: [{}]",
            "filters: [{name: x}]",
            'filters: [{from: "*"}]',
            "filters: [{from: a@b, subjects: x}]",
            "filters: [{from: a@b, subject: []}]",
            "filters: [{from: a@b, subject: ''}]",
            "filters: [{subject: [1]}]",
            "filters: [{subject: '/(/'}]",
        ):
            with self.subTest(text), self.assertRaises(ConfigError):
                Filters.parse(text)

    @unittest.skipUnless(Path("README.md").exists() and Path("README.md").stat().st_size, "no README")
    def test_readme_example(self):
        example = re.search(r"```yaml\n(filters:.*?)```", Path("README.md").read_text(encoding="utf-8"), re.S)[1]
        filters = Filters.parse(example)
        self.assertEqual(filters.match("gitea@x", "[a/b] pushed 1 commit", "").name, "git noise")
        self.assertIsNone(filters.match("gitea@x", "alert: metrics pushed", ""))


if __name__ == "__main__":
    unittest.main()
