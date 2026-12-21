"""Tests for the rules engine with the vegetarian rules file. No network, no LLM."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from can_i_eat_this.rules import engine
from can_i_eat_this.rules.engine import (
    RulesError,
    Verdict,
    check,
    check_with_rules,
    load_rules,
    normalise,
)

RULES_DIR = Path(__file__).resolve().parent.parent / "data" / "rules"


def verdict(*ingredients, may_contain=()):
    return check(list(ingredients), list(may_contain), "vegetarian", rules_dir=RULES_DIR)


def rule_names(v):
    return [t.rule for t in v.triggers]


# --- does_not_fit ---------------------------------------------------------------------------


def test_gelatine_does_not_fit():
    v = verdict("gelatine")
    assert v.status == "does_not_fit"
    assert rule_names(v) == ["gelatine"]
    assert v.triggers[0].ingredient == "gelatine"


@pytest.mark.parametrize("text", ["E441", "e441", "E 441", "E-441", "e-441", "colour (E441)"])
def test_e441_matches_in_any_form(text):
    v = verdict(text)
    assert v.status == "does_not_fit"
    assert rule_names(v) == ["gelatine"]


@pytest.mark.parametrize("text", ["carmine", "Carmine", "E120", "e 120", "cochineal"])
def test_carmine_and_e120_do_not_fit(text):
    v = verdict(text)
    assert v.status == "does_not_fit"
    assert rule_names(v) == ["carmine"]


def test_beef_does_not_fit_but_beef_tomato_fits():
    assert verdict("beef").status == "does_not_fit"
    assert verdict("beef tomato").status == "fits"
    assert verdict("Beef Tomatoes").status == "fits"


def test_beef_tomato_safe_phrase_does_not_hide_real_beef_in_same_ingredient():
    v = verdict("beef tomato and beef")
    assert v.status == "does_not_fit"


@pytest.mark.parametrize("text", ["vegetable gelatine", "gelatine-free", "Gelatin-Free"])
def test_safe_gelatine_phrases_fit(text):
    assert verdict(text).status == "fits"


def test_en_dash_is_treated_like_hyphen():
    assert verdict("gelatine\u2013free").status == "fits"
    assert verdict("E\u2013441").status == "does_not_fit"


def test_matching_is_whole_word_only():
    assert verdict("graham flour").status == "fits"  # not "ham"
    assert verdict("code").status == "fits"  # not "cod"
    assert verdict("cod").status == "does_not_fit"
    assert verdict("hamburger").status == "fits"
    assert verdict("E1200").status == "fits"  # not E120
    assert verdict("E4410").status == "fits"  # not E441


def test_multiword_terms_match_as_phrases():
    assert verdict("chicken stock").status == "does_not_fit"
    assert rule_names(verdict("fish sauce")) == ["fish and seafood", "meat or fish stock"]
    assert verdict("bone  phosphate").status == "does_not_fit"  # extra space collapsed


# --- unsure ---------------------------------------------------------------------------------


def test_cheese_is_unsure():
    v = verdict("cheese")
    assert v.status == "unsure"
    assert rule_names(v) == ["cheese with unstated rennet"]


def test_cheese_with_stated_vegetarian_rennet_fits():
    assert verdict("vegetarian cheese").status == "fits"
    assert verdict("cheese (microbial rennet)").status == "fits"
    assert verdict("Cheese (vegetable rennet)").status == "fits"


def test_cheese_with_animal_rennet_does_not_fit():
    v = verdict("cheese (animal rennet)")
    assert v.status == "does_not_fit"
    assert "animal rennet" in rule_names(v)
    assert "cheese with unstated rennet" not in rule_names(v)  # cleared: the rennet is stated


def test_cheese_with_unspecified_rennet_is_unsure_for_both_rules():
    v = verdict("cheese (rennet)")
    assert v.status == "unsure"
    assert set(rule_names(v)) == {"cheese with unstated rennet", "rennet of unstated type"}


# --- cleared_by (data-driven, not hard-coded) -----------------------------------------------


@pytest.mark.parametrize("text", ["rennet", "Rennet", "rennets"])
def test_rennet_of_unstated_type_is_unsure(text):
    v = verdict(text)
    assert v.status == "unsure"
    assert rule_names(v) == ["rennet of unstated type"]


@pytest.mark.parametrize(
    "text",
    ["microbial rennet", "vegetable rennet", "vegetarian rennet", "Cheese (Vegetarian Rennet)"],
)
def test_stated_vegetarian_rennet_fits(text):
    assert verdict(text).status == "fits"


def test_animal_rennet_triggers_its_own_does_not_fit_rule():
    v = verdict("animal rennet")
    assert v.status == "does_not_fit"
    assert "animal rennet" in rule_names(v)


def _custom_rules(tmp_path, **rule_extra):
    data = _valid()
    data["safe_phrases"] = []
    data["does_not_fit"] = [{"name": "meat", "terms": ["beef"]}]
    data["unsure"] = [{"name": "brie rule", "terms": ["brie"], **rule_extra}]
    path = _write(tmp_path, data)
    return load_rules(path)


def test_cleared_by_skips_the_rule_only_for_the_same_ingredient(tmp_path):
    rules = _custom_rules(tmp_path, cleared_by=["ripened with moss"])
    assert check_with_rules(["brie (ripened with moss)"], rules).status == "fits"
    assert check_with_rules(["brie", "cheddar (ripened with moss)"], rules).status == "unsure"
    assert check_with_rules(["brie"], rules).status == "unsure"


def test_cleared_by_works_with_any_rule_name_and_any_diet_file(tmp_path):
    rules = _custom_rules(tmp_path, cleared_by=["x"])
    rules.unsure[0].name = "something else entirely"
    assert check_with_rules(["brie x"], rules).status == "fits"


def test_cleared_by_phrase_matches_whole_words_only(tmp_path):
    rules = _custom_rules(tmp_path, cleared_by=["moss"])
    assert check_with_rules(["brie mossy"], rules).status == "unsure"
    assert check_with_rules(["brie moss"], rules).status == "fits"


def test_cleared_by_also_works_on_does_not_fit_rules(tmp_path):
    data = _valid()
    data["does_not_fit"] = [{"name": "meat", "terms": ["beef"], "cleared_by": ["plant-based"]}]
    rules = load_rules(_write(tmp_path, data))
    assert check_with_rules(["plant-based beef"], rules).status == "fits"
    assert check_with_rules(["beef"], rules).status == "does_not_fit"


def test_cleared_by_is_checked_before_safe_phrases_are_removed(tmp_path):
    data = _valid()
    data["safe_phrases"] = ["microbial rennet"]
    data["unsure"] = [{"name": "cheese", "terms": ["cheese"], "cleared_by": ["microbial rennet"]}]
    rules = load_rules(_write(tmp_path, data))
    assert check_with_rules(["cheese (microbial rennet)"], rules).status == "fits"


def test_blank_cleared_by_entry_is_rejected(tmp_path):
    data = _valid()
    data["does_not_fit"][0]["cleared_by"] = [" "]
    with pytest.raises(RulesError):
        load_rules(_write(tmp_path, data))


def test_engine_has_no_hard_coded_rule_names():
    source = (Path(engine.__file__)).read_text(encoding="utf-8").lower()
    assert "cheese" not in source
    assert "rennet" not in source


# --- plurals --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["crabs", "hams", "lambs", "anchovies", "Prawns", "sausages", "lobsters", "mussels"]
)
def test_plural_forms_match(text):
    assert verdict(text).status == "does_not_fit"


def test_es_plural_matches():
    assert verdict("fishes").status == "does_not_fit"


@pytest.mark.parametrize("text", ["hamster", "crabapple", "lambda", "salamix", "beefy", "codex"])
def test_plurals_do_not_loosen_whole_word_matching(text):
    assert verdict(text).status == "fits"


def test_plural_is_one_trigger_showing_the_text_that_matched():
    v = verdict("mussels")
    assert [(t.rule, t.matched) for t in v.triggers] == [("fish and seafood", "mussels")]


def test_e_numbers_are_not_pluralised():
    assert verdict("e441s").status == "fits"


# --- added meats ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["sausage", "salami", "pepperoni", "chorizo", "prosciutto", "Pork Sausages", "chorizos"],
)
def test_added_meats_do_not_fit(text):
    v = verdict(text)
    assert v.status == "does_not_fit"
    assert "meat" in rule_names(v)


# --- lamb's lettuce -------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["lamb's lettuce", "lambs lettuce", "Lamb's Lettuce"])
def test_lambs_lettuce_fits(text):
    assert verdict(text).status == "fits"


@pytest.mark.parametrize("apostrophe", ["\u2019", "\u2018", "\u02bc", "\u00b4", "`"])
def test_curly_apostrophes_are_normalised(apostrophe):
    assert normalise(f"Lamb{apostrophe}s Lettuce") == "lamb's lettuce"
    assert verdict(f"lamb{apostrophe}s lettuce").status == "fits"
    assert verdict(f"lamb{apostrophe}s liver").status == "does_not_fit"


def test_lambs_lettuce_safe_phrase_does_not_hide_real_lamb():
    assert verdict("lamb's lettuce and lamb").status == "does_not_fit"
    assert verdict("lamb").status == "does_not_fit"


def test_stated_rennet_in_one_ingredient_does_not_clear_another_cheese():
    v = verdict("vegetarian cheese", "cheese")
    assert v.status == "unsure"
    assert [t.ingredient for t in v.triggers] == ["cheese"]


def test_e471_is_unsure():
    v = verdict("E471")
    assert v.status == "unsure"
    assert rule_names(v) == ["mono- and diglycerides"]


@pytest.mark.parametrize(
    "text",
    [
        "Mono- and Diglycerides of Fatty Acids",
        "mono and diglycerides",
        "glycerine",
        "E422",
        "stearic acid",
        "L-Cysteine",
        "E920",
        "disodium inosinate",
        "Worcestershire sauce",
        "shellac",
        "E904",
    ],
)
def test_other_unsure_terms(text):
    assert verdict(text).status == "unsure"


def test_does_not_fit_beats_unsure():
    v = verdict("E471", "gelatine")
    assert v.status == "does_not_fit"
    assert "gelatine" in rule_names(v)


def test_verdict_lists_unsure_triggers_too_when_does_not_fit_wins():
    v = verdict("E471", "gelatine")
    assert set(rule_names(v)) == {"gelatine", "mono- and diglycerides"}


# --- fits -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["whey", "whey powder", "milk", "egg", "honey", "natural flavourings", "coconut milk"]
)
def test_allowed_ingredients_fit(text):
    v = verdict(text)
    assert v.status == "fits"
    assert v.triggers == []


def test_plain_ingredient_list_fits():
    assert verdict("water", "sugar", "wheat flour", "salt").status == "fits"


# --- may contain ----------------------------------------------------------------------------


def test_may_contain_is_ignored():
    v = verdict("water", may_contain=["fish", "gelatine", "cheese"])
    assert v.status == "fits"


def test_may_contain_only_fish_with_real_ingredients_fits():
    assert verdict("flour", may_contain=["fish"]).status == "fits"


# --- empty input ----------------------------------------------------------------------------


@pytest.mark.parametrize("ingredients", [[], [""], ["   ", "\t"]])
def test_empty_ingredient_list_is_unsure(ingredients):
    v = check(ingredients, [], "vegetarian", rules_dir=RULES_DIR)
    assert v.status == "unsure"
    assert v.triggers
    assert v.reason


def test_may_contain_alone_does_not_make_an_empty_list_fit():
    assert check([], ["fish"], "vegetarian", rules_dir=RULES_DIR).status == "unsure"


# --- evidence -------------------------------------------------------------------------------


def test_every_non_fits_verdict_has_a_trigger_and_a_reason():
    cases = [
        ["gelatine"],
        ["E120"],
        ["cheese"],
        ["E471", "gelatine"],
        ["water", "shellac"],
        [],
    ]
    for ingredients in cases:
        v = check(ingredients, [], "vegetarian", rules_dir=RULES_DIR)
        assert v.status != "fits"
        assert len(v.triggers) >= 1, ingredients
        assert v.reason, ingredients


def test_trigger_shows_original_ingredient_text_and_what_matched():
    v = verdict("Water", "Colour: Carmine (E120)")
    assert v.status == "does_not_fit"
    assert [t.ingredient for t in v.triggers] == ["Colour: Carmine (E120)"] * len(v.triggers)
    matched = {t.matched for t in v.triggers}
    assert "carmine" in matched
    assert "e120" in matched


def test_reason_names_the_trigger():
    v = verdict("water", "gelatine")
    assert "gelatine" in v.reason


def test_fits_reason_is_not_a_safety_claim():
    v = verdict("water")
    assert v.status == "fits"
    assert "allerg" not in v.reason.lower() or "not" in v.reason.lower()


def test_triggers_are_not_duplicated_for_repeated_matches():
    v = verdict("gelatine, gelatine (E441)")
    pairs = [(t.ingredient, t.rule, t.matched) for t in v.triggers]
    assert len(pairs) == len(set(pairs))


def test_verdict_is_a_pydantic_model():
    assert isinstance(verdict("water"), Verdict)
    with pytest.raises(ValidationError):
        Verdict(status="maybe", triggers=[], reason="x")


# --- normalise ------------------------------------------------------------------------------


def test_normalise_lowercases_unifies_dashes_and_collapses_spaces():
    assert normalise("  Gelatine\u2013Free \n  ") == "gelatine-free"
    assert normalise("MONO\u2014  and   Diglycerides") == "mono- and diglycerides"


@pytest.mark.parametrize("text", ["E441", "e441", "E 441", "E-441", "e-441", "e\u2013441"])
def test_normalise_unifies_e_numbers(text):
    assert normalise(text) == "e441"


# --- rules file validation ------------------------------------------------------------------


def test_load_rules_reads_the_vegetarian_file():
    rules = load_rules(RULES_DIR / "vegetarian.yaml")
    assert rules.diet == "vegetarian"
    assert "beef tomato" in rules.safe_phrases
    assert {r.name for r in rules.does_not_fit} >= {"meat", "gelatine", "carmine"}
    assert rules.decisions["may_contain_statements"] == "ignore"


def _write(tmp_path, data):
    path = tmp_path / "vegetarian.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _valid():
    return {
        "diet": "vegetarian",
        "definition": "d",
        "source": "s",
        "decisions": {"may_contain_statements": "ignore"},
        "safe_phrases": [],
        "does_not_fit": [{"name": "meat", "terms": ["beef"]}],
        "unsure": [],
    }


def test_valid_minimal_rules_file_loads(tmp_path):
    assert load_rules(_write(tmp_path, _valid())).diet == "vegetarian"


def test_missing_rules_file_raises(tmp_path):
    with pytest.raises(RulesError):
        load_rules(tmp_path / "nope.yaml")


def test_invalid_yaml_raises(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("diet: [unclosed", encoding="utf-8")
    with pytest.raises(RulesError):
        load_rules(path)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("diet"),
        lambda d: d.update(unexpected=1),
        lambda d: d["does_not_fit"].append({"name": "empty"}),  # no terms, no e-numbers
        lambda d: d["does_not_fit"].append({"name": "bad", "e_numbers": ["441"]}),
        lambda d: d["does_not_fit"].append({"name": "bad", "terms": [""]}),
        lambda d: d["decisions"].pop("may_contain_statements"),
        lambda d: d["decisions"].update(may_contain_statements="check"),
    ],
)
def test_invalid_rules_files_are_rejected(tmp_path, mutate):
    data = _valid()
    mutate(data)
    with pytest.raises(RulesError):
        load_rules(_write(tmp_path, data))


def test_unknown_diet_raises(tmp_path):
    with pytest.raises(RulesError):
        check(["water"], [], "vegan", rules_dir=tmp_path)


def test_rules_file_for_a_different_diet_is_rejected(tmp_path):
    data = _valid()
    data["diet"] = "vegan"
    _write(tmp_path, data)  # saved as vegetarian.yaml but says vegan
    with pytest.raises(RulesError):
        check(["water"], [], "vegetarian", rules_dir=tmp_path)
