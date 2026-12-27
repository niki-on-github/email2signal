"""Rules from the config file that decide which mails are not sent to Signal."""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

RULE_KEYS = {"name", "from", "subject", "body"}


class ConfigError(Exception):
    pass


def normalize(text: str) -> str:
    return " ".join(text.split())


def compile_sender(pattern: str) -> re.Pattern:
    """Match the whole address, "*" stands for any text."""
    return re.compile(".*".join(re.escape(part) for part in pattern.split("*")), re.IGNORECASE)


def compile_text(pattern: str) -> re.Pattern:
    """Match whole words, or a regular expression if the pattern is written as /.../."""
    if len(pattern) > 2 and pattern.startswith("/") and pattern.endswith("/"):
        return re.compile(pattern[1:-1], re.IGNORECASE)
    return re.compile(rf"(?<!\w){re.escape(normalize(pattern))}(?!\w)", re.IGNORECASE)


@dataclass
class Rule:
    name: str
    senders: list[re.Pattern]
    subject: list[re.Pattern]
    body: list[re.Pattern]

    def matches(self, sender: str, subject: str, body: str) -> bool:
        """All given conditions have to match, for each of them one entry is enough."""
        return (
            (not self.senders or any(p.fullmatch(sender) for p in self.senders))
            and (not self.subject or any(p.search(subject) for p in self.subject))
            and (not self.body or any(p.search(body) for p in self.body))
        )


def parse_patterns(rule: dict, key: str, where: str) -> list[str]:
    if key not in rule:
        return []
    values = rule[key] if isinstance(rule[key], list) else [rule[key]]
    if not values or not all(isinstance(v, str) and v.strip() for v in values):
        raise ConfigError(f"{where}: '{key}' must be a non-empty text or a list of them")
    return [v.strip() for v in values]


def parse_rule(rule, number: int) -> Rule:
    where = f"filter {number}"
    if not isinstance(rule, dict):
        raise ConfigError(f"{where}: must be a mapping")
    if unknown := set(rule) - RULE_KEYS:
        raise ConfigError(f"{where}: unknown keys: {', '.join(sorted(map(str, unknown)))}")
    name = rule.get("name", where)
    if not isinstance(name, str):
        raise ConfigError(f"{where}: 'name' must be a text")

    senders, subject, body = (parse_patterns(rule, key, where) for key in ("from", "subject", "body"))
    if not subject and not body and all(not s.strip("*") for s in senders):
        raise ConfigError(f"{where}: would match every mail, add 'subject', 'body' or a specific 'from'")
    try:
        return Rule(
            name,
            [compile_sender(s) for s in senders],
            [compile_text(s) for s in subject],
            [compile_text(s) for s in body],
        )
    except re.error as e:
        raise ConfigError(f"{where}: invalid regular expression: {e}") from e


class Filters:
    def __init__(self, rules: list[Rule]):
        self.rules = rules

    @classmethod
    def parse(cls, text: str) -> "Filters":
        try:
            config = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise ConfigError(f"invalid YAML: {e}") from e
        if config is None:
            return cls([])
        if not isinstance(config, dict) or set(config) - {"filters"}:
            raise ConfigError("only the key 'filters' is allowed at the top level")
        rules = config.get("filters")
        if rules is None:
            return cls([])
        if not isinstance(rules, list):
            raise ConfigError("'filters' must be a list")
        return cls([parse_rule(rule, i) for i, rule in enumerate(rules, 1)])

    @classmethod
    def load(cls, path: str) -> "Filters":
        try:
            return cls.parse(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            raise ConfigError(f"cannot read the file: {e}") from e

    def match(self, sender: str, subject: str, body: str) -> Rule | None:
        """Return the first matching rule."""
        subject, body = normalize(subject), normalize(body)
        return next((r for r in self.rules if r.matches(sender, subject, body)), None)
