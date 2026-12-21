"""The rules engine: decides fits / does_not_fit / unsure from ingredient text.

No LLM and no network. A rules file (data/rules/<diet>.yaml) lists the terms and E-numbers that
make an ingredient list not fit a diet, or leave it unsure. Every verdict that is not `fits`
carries the triggers (ingredient text + rule name + the exact text that matched) as evidence.

Matching, in order:
  1. Normalise: lowercase, unify dashes, collapse spaces, write E-numbers as e441.
  2. Remove safe phrases (e.g. "beef tomato") so they can never trigger a rule.
  3. Match every rule term as a whole word or phrase, with an optional trailing "s" or "es",
     and every E-number exactly. A rule with `cleared_by` phrases is skipped for any ingredient
     that contains one of them (checked before safe phrases are removed).
  4. does_not_fit beats unsure; no match at all means fits.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_RULES_DIR = Path(__file__).resolve().parents[3] / "data" / "rules"

NO_INGREDIENTS_RULE = "no ingredients"

_DASHES = re.compile("[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")
_APOSTROPHES = re.compile("[\u2018\u2019\u02bc\u00b4`]")  # curly quotes, modifier letter, accents
_SPACES = re.compile(r"\s+")
# E441, e441, E 441, E-441 (optionally with a letter suffix such as E160a) -> e441
_E_NUMBER = re.compile(r"(?<![a-z0-9])e[\s-]?(\d{3,4}[a-z]?)(?![a-z0-9])")
_DIET_NAME = re.compile(r"^[a-z][a-z_]*$")


class RulesError(Exception):
    """A rules file is missing, unreadable or invalid, or the diet is unknown."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rule(_Model):
    name: str = Field(min_length=1)
    terms: list[str] = Field(default_factory=list)
    e_numbers: list[str] = Field(default_factory=list)
    # If any of these phrases is in the same ingredient, this rule is skipped for it.
    cleared_by: list[str] = Field(default_factory=list)

    @field_validator("terms", "cleared_by")
    @classmethod
    def _not_blank(cls, values: list[str]) -> list[str]:
        if any(not v.strip() for v in values):
            raise ValueError("entries must not be blank")
        return values

    @field_validator("e_numbers")
    @classmethod
    def _e_numbers_look_like_e_numbers(cls, values: list[str]) -> list[str]:
        for value in values:
            if not re.fullmatch(r"[Ee]\d{3,4}[a-z]?", value):
                raise ValueError(f"{value!r} is not an E-number such as E441")
        return values

    @model_validator(mode="after")
    def _needs_something_to_match(self) -> Rule:
        if not self.terms and not self.e_numbers:
            raise ValueError(f"rule {self.name!r} has no terms and no e_numbers")
        return self


class RuleSet(_Model):
    diet: str = Field(min_length=1)
    definition: str
    source: str
    decisions: dict[str, str]
    safe_phrases: list[str]
    does_not_fit: list[Rule]
    unsure: list[Rule]

    @field_validator("decisions")
    @classmethod
    def _may_contain_must_be_ignored(cls, decisions: dict[str, str]) -> dict[str, str]:
        if decisions.get("may_contain_statements") != "ignore":
            raise ValueError("decisions.may_contain_statements must be 'ignore'")
        return decisions

    @field_validator("safe_phrases")
    @classmethod
    def _safe_phrases_not_blank(cls, phrases: list[str]) -> list[str]:
        if any(not p.strip() for p in phrases):
            raise ValueError("safe_phrases must not contain blank entries")
        return phrases


class Trigger(BaseModel):
    ingredient: str  # the ingredient text exactly as given
    rule: str  # the rule name from the rules file
    matched: str  # the text that matched, as normalised (so a plural shows as "crabs")


class Verdict(BaseModel):
    status: Literal["fits", "does_not_fit", "unsure"]
    triggers: list[Trigger]
    reason: str


def normalise(text: str) -> str:
    text = _APOSTROPHES.sub("'", _DASHES.sub("-", text.lower()))
    text = _SPACES.sub(" ", text).strip()
    return _E_NUMBER.sub(lambda m: f"e{m.group(1)}", text)


def _word_pattern(term: str, plural: bool = False) -> re.Pattern[str]:
    suffix = "(?:es|s)?" if plural else ""
    return re.compile(rf"(?<![a-z0-9]){re.escape(normalise(term))}{suffix}(?![a-z0-9])")


def load_rules(path: Path | str) -> RuleSet:
    path = Path(path)
    if not path.is_file():
        raise RulesError(f"Rules file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulesError(f"Rules file is not valid YAML: {path}\n{exc}") from exc
    if not isinstance(raw, dict):
        raise RulesError(f"Rules file must contain a mapping at the top level: {path}")
    try:
        return RuleSet.model_validate(raw)
    except ValidationError as exc:
        lines = [f"  - {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise RulesError(f"Invalid rules in {path}:\n" + "\n".join(lines)) from exc


def load_diet_rules(diet: str, rules_dir: Path | str | None = None) -> RuleSet:
    if not _DIET_NAME.fullmatch(diet):
        raise RulesError(f"Unknown diet: {diet!r}")
    directory = Path(rules_dir) if rules_dir is not None else DEFAULT_RULES_DIR
    path = directory / f"{diet}.yaml"
    if not path.is_file():
        raise RulesError(f"No rules file for diet {diet!r} (looked for {path})")
    rules = load_rules(path)
    if rules.diet != diet:
        raise RulesError(f"{path} is for diet {rules.diet!r}, not {diet!r}")
    return rules


def _remove_safe_phrases(text: str, safe: list[re.Pattern[str]]) -> tuple[str, list[str]]:
    """Blank out safe phrases; return the remaining text and the phrases that were removed."""
    removed: list[str] = []
    for pattern in safe:
        for match in pattern.finditer(text):
            removed.append(match.group(0))
        text = pattern.sub(" ", text)
    return text, removed


def _matches(rule: Rule, text: str) -> list[str]:
    """The distinct pieces of `text` that a rule matched. Terms may be plural; E-numbers may not."""
    patterns = [_word_pattern(t, plural=True) for t in rule.terms]
    patterns += [_word_pattern(e) for e in rule.e_numbers]
    found: list[str] = []
    for pattern in patterns:
        for match in pattern.finditer(text):
            if match.group(0) not in found:
                found.append(match.group(0))
    return found


def _is_cleared(rule: Rule, text: str) -> bool:
    return any(_word_pattern(phrase).search(text) for phrase in rule.cleared_by)


def _describe(triggers: list[Trigger]) -> str:
    return "; ".join(f"'{t.matched}' in '{t.ingredient}' (rule: {t.rule})" for t in triggers)


def check_with_rules(ingredients: list[str], rules: RuleSet) -> Verdict:
    """Check ingredient strings against a loaded rule set.

    "May contain" statements are not an input here: the rules file decides they are ignored.
    """
    items = [i for i in ingredients if i.strip()]
    if not items:
        return Verdict(
            status="unsure",
            triggers=[Trigger(ingredient="(none)", rule=NO_INGREDIENTS_RULE, matched="")],
            reason="No ingredients were provided, so nothing could be checked.",
        )

    # Longest phrases first so "vegetable gelatine" is removed before anything shorter.
    safe = [_word_pattern(p) for p in sorted(rules.safe_phrases, key=len, reverse=True)]
    does_not_fit: list[Trigger] = []
    unsure: list[Trigger] = []

    for original in items:
        full_text = normalise(original)
        text, _ = _remove_safe_phrases(full_text, safe)
        for rule_list, found in ((rules.does_not_fit, does_not_fit), (rules.unsure, unsure)):
            for rule in rule_list:
                if _is_cleared(rule, full_text):
                    continue
                for matched in _matches(rule, text):
                    found.append(Trigger(ingredient=original, rule=rule.name, matched=matched))

    if does_not_fit:
        reason = f"Does not fit {rules.diet}: {_describe(does_not_fit)}."
        if unsure:
            reason += f" Also unsure: {_describe(unsure)}."
        return Verdict(status="does_not_fit", triggers=[*does_not_fit, *unsure], reason=reason)
    if unsure:
        return Verdict(
            status="unsure",
            triggers=unsure,
            reason=f"Cannot tell if this fits {rules.diet}: {_describe(unsure)}.",
        )
    return Verdict(
        status="fits",
        triggers=[],
        reason=(
            f"No ingredient matched a {rules.diet} does-not-fit or unsure rule. "
            "This is a diet check only, not a safety or allergy guarantee."
        ),
    )


def check(
    ingredients: list[str],
    may_contain: list[str],
    diet: str,
    rules_dir: Path | str | None = None,
) -> Verdict:
    """Check a label's ingredients against a diet.

    `may_contain` is accepted so callers can pass the whole label, but the rules file says
    may-contain statements are ignored for diets (they matter for allergies, not diets).
    """
    del may_contain
    return check_with_rules(ingredients, load_diet_rules(diet, rules_dir))
