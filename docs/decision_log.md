# Decision log

Draft entries written by Claude at the owner's request (one-off exception to working rule 6).
The owner should review and edit them.

## Step 2: Open Food Facts download (2026-12-21)

**Decision: two-step download.** The v2 search endpoint only returns the `front` image in
`selected_images`, so ingredients photos cannot be found from search results. The downloader
searches for UK candidates with English ingredients text, then calls
`/api/v2/product/<barcode>?fields=code,selected_images` for each candidate to get the
ingredients photo URL.

**Tried and rejected:**
- `states_tags=en:ingredients-photo-selected` filter: returned the same products as the
  unfiltered search, so it had no effect.
- `sort_by=unique_scans_n`: 91 of the first 100 products still had no ingredients image. Reverted.

**Request delay:** raised from 1.0 s to 2.0 s after OFF returned HTTP 429 on the product
endpoint (two requests per product at 1.0 s).

**Outcome:** the sample is 97 products, below the 150 target. OFF kept answering 503 on search
requests, so the owner chose to keep the 97 and move on. `MANIFEST.json` describes only the last
run (which kept nothing), while `records_total` (97) is the file's current size.

**Open point:** a product-endpoint failure other than 503/429 is counted as
`skipped_no_ingredients_image`, not as a separate reason.

## Step 3: vegetarian rules engine (2026-12-21)

**Scope:** vegetarian only. Vegan and allergens come in later steps.

**Rules file:** `data/rules/vegetarian.yaml` is the owner's content. After the first version the
owner added: `sausage`, `salami`, `pepperoni`, `chorizo`, `prosciutto` to meat; the unsure rule
`rennet of unstated type`; the safe phrases `lamb's lettuce` and `lambs lettuce`; and
`cleared_by` lists on the two rennet-related unsure rules. The `source` field is still `TODO`
(E-numbers not yet checked against a cited source).

**Matching logic:** normalise (lowercase, unify dashes, unify curly apostrophes to `'`, collapse
spaces, write E-numbers as `e441`), remove safe phrases, then match terms as whole words or
phrases with an optional trailing `s` or `es`, and E-numbers exactly. `does_not_fit` beats
`unsure`; no match means `fits`; an empty list is `unsure`. Every non-`fits` verdict lists its
triggers (ingredient text, rule name, the text that matched).

**Decisions:**
- *`cleared_by` instead of a special case.* A rule may list `cleared_by` phrases; if one appears
  in the same ingredient, that rule is skipped for it. The check runs before safe phrases are
  removed, and it works for any rule. This replaced a first version that hard-coded the cheese
  rule's name in the engine. A test checks the engine source has no cheese or rennet names.
- *Plurals.* Every term (not E-numbers, not safe phrases) also matches with a trailing `s` or
  `es`. Known side effect: `cod` + `es` matches "codes", and `ham` + `es` matches "hames".
- *Curly apostrophes* (and similar characters) are normalised to `'` so the safe phrase
  `lamb's lettuce` also matches `lamb’s lettuce`.
- *Animal rennet.* It has its own `does_not_fit` rule. Because `rennet of unstated type` does not
  list it in `cleared_by`, "animal rennet" also shows an extra `unsure` trigger. The verdict is
  still `does_not_fit`.
- *Empty ingredient list* returns `unsure` with a placeholder trigger (`(none)` /
  `no ingredients`) so every non-`fits` verdict has a trigger.
- *One trigger per distinct matched text per rule*, not one per rule.
- *"May contain" is accepted but never read*, following `decisions.may_contain_statements: ignore`.
- *The `fits` reason* says it is a diet check, not a safety or allergy guarantee.

**Known gap in the rules file (not changed):** `mince` is not listed.

**Tests:** written before the engine and each later change; `tests/test_rules_vegetarian.py` has
127 tests. The full suite (174 tests) and `ruff check .` pass.
