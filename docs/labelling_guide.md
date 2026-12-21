# Labelling guide (vegetarian eval set)

Rules for hand-labelling each product in `eval/labels.jsonl`.

## Ingredients

- Copy the English ingredients list **as printed on the PHOTO**, not from the Open Food Facts text.
- One ingredient per item. Keep sub-ingredients in brackets as part of the item, e.g.
  `chocolate (sugar, cocoa butter, milk powder)`.
- Copy spelling as printed, including E-numbers.
- Unreadable part: write `[unreadable]` in its place.

## may_contain

- "May contain ..." and "Made in a factory that ..." statements go in `may_contain`, not in
  `ingredients`.

## photo_quality

- `clear`: all text readable.
- `partial`: some text cut off, glare or curved.
- `blurry`: most text hard to read.
- `not_ingredients`: the photo is not an ingredients list. The row is excluded.

## gold_vegetarian

- The owner's own judgement from the photo, using the policies in `data/rules/vegetarian.yaml`.
- One of `fits`, `does_not_fit`, `unsure`.
- If any part is `[unreadable]` and could change the verdict, the answer is `unsure`.

## off_text_wrong

- `true` if the Open Food Facts text differs from the photo in any way that changes an
  ingredient.
