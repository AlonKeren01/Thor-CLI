# Milestone 1 walkthrough

The current checkpoint in `demo/app.py` prints `33` for `22 + 11` and has been verified in Thor's Docker runner. The expense calculator requests below are prepared inputs for a possible expansion; they have not yet been run against a real OpenRouter model. Keep one consistent demo as it grows through the remaining milestones.

## Generate the first program

Check your course balance and configure `OPENROUTER_API_KEY` locally as described in the README. From the repository root, start Thor and select your model:

```powershell
python -m harness chat --workspace demo --max-calls 3
```

At `thor>`, enter:

```text
Build a single-file Python expense calculator. Accept one or more nonnegative decimal amounts as positional command-line arguments. Use Decimal for accurate arithmetic and print exactly Total: followed by a space and the sum with two decimal places. Reject invalid or negative amounts with a useful error and a nonzero exit status. Use only the Python standard library and include a main entry point.
```

Type `/exit`. Record the exact selected model ID and revision. Save the terminal measurements without revealing credentials.

## Check a known input

Start Docker Desktop and prepare the runtime image once:

```powershell
docker pull python:3.12-slim
python -m harness run --workspace demo -- 10 20 30
```

Expected program output: `Total: 60.00`, with exit status zero. Also try `0.10 0.20`, expecting `Total: 0.30`, and `-5`, expecting an error and a nonzero status. These are expectations to check against the actual output.

## Request a follow-up change

Start another chat with the same model ID using `--model`, or reuse `OPENROUTER_MODEL`. Thor reads the existing `app.py` automatically:

```powershell
python -m harness chat --workspace demo --max-calls 3
```

Enter:

```text
Keep the existing expense calculator behavior and add an optional --average flag. When supplied, print a second line with Average: followed by a space and the arithmetic mean of the amounts with two decimal places. Return the entire updated source file.
```

Type `/exit`, then run:

```powershell
python -m harness run --workspace demo -- 10 20 30 --average
python -m harness run --workspace demo -- 10 20 30
```

The first run should print `Total: 60.00` and `Average: 20.00`. The second should still print only `Total: 60.00`. Both should exit successfully.

## Preserve evidence

Record actual outputs, model IDs, calls, elapsed time, tokens, and reported cost in `docs/video-notes.md`. Mark unavailable measurements explicitly. Preserve failures and correct them through Thor, rather than manually rewriting its generated source for the demonstration.

After the real generation, known-input checks, and follow-up work, commit the working milestone. The milestone is not complete until these runs have been verified.
