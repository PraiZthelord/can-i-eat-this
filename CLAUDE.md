# Can I Eat This?

A user photographs the ingredients list on an English-language food label and states a diet (vegetarian, vegan, or specific allergies). The system returns `fits`, `does_not_fit` (naming the exact ingredient(s)), or `unsure` (unreadable photo or ambiguous ingredient).

**Core rule:** the LLM only reads the label. Plain, tested Python rules decide. Every verdict shows its evidence. English labels only, with no other languages in data, prompts or tests.

## Working rules (read before every task)

1. One step at a time. Do only the current step; do not start the next.
2. Tests first. Write or update tests before the implementation and show the test output.
3. Never commit. Show the diff and test results, then stop. The owner commits.
4. No network in tests. Mock all HTTP and all LLM calls.
5. No data in git: `data/raw/`, `data/images/`, `.env` and API keys stay ignored.
6. Steps marked ★ need a full plain-language explanation after the diff, then stop and wait. The owner writes the `docs/decision_log.md` entry; never write it for them.
7. Light steps need only a short summary of what changed and how to run it.
8. Never invent numbers (metrics, sample sizes, results) in code, README or docs. Results come only from `eval/results/`.
9. Ask instead of guessing when a step is ambiguous or a decision is missing.
10. `ruff check .` and `pytest` must pass at the end of every step.

## Tech

Python 3.11+, pytest, ruff, GitHub Actions, SQLite, Pydantic, FastAPI + Docker.

Models are free and run locally on the owner's RTX 3060 (12 GB) through Ollama (0.12.7 or newer, needed for Qwen3-VL): small `qwen3-vl:4b`, large `qwen3-vl:8b`. No-AI baseline: Tesseract OCR + the rules engine (check its licence when installing). Ollama is reached through `OLLAMA_HOST` (default `http://localhost:11434`).

**No paid APIs.** `budget.max_usd_per_eval_run` is 0, there is no API key, and the code must refuse any non-local endpoint. "Cost" means seconds per label and GPU memory, not money. Speed numbers must always name the hardware (RTX 3060, 12 GB) and model versions.

## Data

Open Food Facts (database ODbL, images CC BY-SA). Credit it in `ATTRIBUTION.md`. Never commit images. Gold labels are hand-checked by the owner.

## Must never claim

- That it is safe to rely on for allergies.
- Any metric not produced by `eval/run_eval.py` and saved in `eval/results/`.
- Test-split results after tuning on the test split.
- That it works on non-English labels or label types outside the eval set.
- That local models match paid API models in general; report only what was measured on this project's eval set.

## Build steps

1 setup · 2 OFF download · 3 ★ diet rules + engine · 4 ★ eval set · 5 ★ local vision-model reader (5a feasibility check first) · 6 ★ eval runner · 7 image preprocessing · 8 routing + call log · 9 FastAPI + Docker · 10 docker compose, demo, monitoring · 11 ★ final test run + README.

Full step details live in the owner's project plan; current progress: Step 1 done pending owner commit.
