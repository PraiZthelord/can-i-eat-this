"""Make eval/split.json from the rows you have checked (run after labelling).

Run from the repo root:   python scripts/make_split.py
Check the test rows later: python scripts/make_split.py --verify

Needs at least 80 checked rows. Refuses to overwrite an existing split unless --force is given.
"""

from can_i_eat_this.evalset.split import main

if __name__ == "__main__":
    raise SystemExit(main())
