# Exercise 1 implementation and video notes

This file tracks the implementation of the coding harness and the evidence needed for the final demonstration video. Update it after each meaningful implementation step or experiment so the script can use actual commands, results, and explanations.

The working project name is Thor CLI, based on the repository name. The demo program and personal feature are still to be chosen. Implementation has not started as of December 1, 2026.

Source: `Assignment 2 Advanced Systems Development Using AI 2026-2027.pdf`, Exercise 1 on pages 2-4, general instructions on page 1, and submission requirements on pages 10-11.

## How to record progress

For each completed step, add an entry to the implementation log using the template below. Record exact commands and observed results. Keep failed experiments when they help explain a decision or are required for a comparison. Mark missing measurements as unavailable.

Keep API keys and private account details out of this file, terminal captures, traces, and recordings. Record only safe configuration names and references to evidence.

### Implementation log entry template

- Date and milestone:
- Change implemented and reason:
- Commit or revision:
- Starting demo revision and input or developer request:
- Command to reproduce:
- Expected behavior:
- Observed result and verification:
- Model ID, call limit, calls used, and stop reason when applicable:
- Elapsed time, tokens, and reported cost when applicable:
- Evidence location, such as a saved result, trace, or clip:
- Point to explain in the video:
- Remaining work:

## Milestones and evidence to capture

All seven milestones are pending. Commit a working version at each milestone and record its revision here. Keep the same demo program as it grows, with the harness and demo in separate folders.

### Milestone 1 Generate and revise one file

- Choose the demo program, CLI commands, and initial model. Restrict model tools to the demo workspace.
- Start in an empty demo folder, generate one runnable source file, and run it on an input with a known answer.
- Make a follow-up request using a whole-file response.
- Save the requests, launch command, known input and output, model ID, and working commit. Preserve this early version for filming.

### Milestone 2 Apply and compare diffs

- Preview a unified diff and apply it only when the file still matches the version read and the entire patch passes validation.
- Demonstrate a rejected bad patch and verify that the files remain unchanged. Also check rejection of an edit based on a stale file.
- Compare whole-file and diff responses from identical starting files with the same model and requested change.
- Save each test result, total output tokens, elapsed time including retries, and cost if reported. Count a patch that never applies as a failed edit.

### Milestone 3 Add tool calls and tracing

- Implement native OpenRouter calls for reading a file and applying a diff, including argument checks and matching tool call IDs.
- Record the patch approval behavior, configured call limit, calls made, and stop reason.
- Capture a Respan trace connecting a model call to its tool call. The harness calls OpenRouter directly and uses a separate key for Respan.
- Preserve an example that stops at a low model-call limit.

### Milestone 4 Run tests and repair a bug

- Add a test tool and run the full suite after edits before reporting success.
- Run generated code and tests in a disposable environment without network access or secrets. Set and display a timeout.
- Choose a visible unit test, introduce a bug, and ask the harness to run tests before fixing it.
- Capture the command, failing test name and error, output and exit status sent to the model, proposed patch, and final pass/fail counts. Keep the tests unchanged during repair.
- Check that no tests, a launch failure, and a timeout leave an edit unverified with a reason.

### Milestone 5 Discover and edit multiple files

- Grow the demo into several source files. Add file listing, line-range reads, and text search with paths, line numbers, and matching lines.
- Exclude secrets, Git data, dependencies, and generated files from searches.
- Write a behavior request requiring changes to at least two source files. Start with that request alone, without filenames or a repository dump.
- Save the starting revision, exact request, Respan search result used by the model, changes to both files, and a run demonstrating the requested behavior.

### Milestone 6 Compare text and semantic search

- Index functions or short blocks with a local embedding model. Return paths and line ranges, cache the index, and refresh it after additions, edits, and deletions.
- Prepare four lookup questions: two using exact code names and two in plain English. Mark the correct functions or blocks before searching.
- Save the grep terms, embedding query, and first three distinct functions or blocks returned for each question.
- Report each method's hit count out of four and lookup time after indexing.
- Edit code, refresh the index, and repeat one search to show that the returned lines are current.

### Milestone 7 Compare models and add a personal feature

- Before either run, write an acceptance test using a new input covered by the milestone 5 request. Keep it outside the demo workspace, prompts, and index until both runs finish.
- Compare two tool-capable OpenRouter models from different families, starting from clean copies of the same revision with the same request, tools, visible tests, and call limit.
- After both runs stop, run the acceptance test on each saved result in the same isolated environment.
- Save one row per model with its ID, visible test result, acceptance result, calls, elapsed time, and tokens or cost when available. Preserve failures, including programs that cannot run.
- Explain which result is usable and why. If both fail, retain both rows and capture a separate successful run for the required two-file demonstration.
- Implement the chosen personal feature and demonstrate it on a real task. Record why it is useful.

## Draft video sequence

Aim for 5-8 minutes. These timings are provisional; write the spoken script after the evidence is available. Clips may come from different commits, and one run may cover search, editing, and test repair.

| Approximate time | Screen evidence | Explanation to prepare |
| --- | --- | --- |
| 0:00-0:45 | Named launch, model choice, early one-file generation, known input and output | What Thor CLI does and what the demo program does |
| 0:45-1:45 | Follow-up diff, whole-file versus diff measurements, rejected bad patch | What changed in output size and elapsed time; why the rejected patch left files intact |
| 1:45-3:15 | Unit test, initial failure, command and error sent to the model, patch, passing rerun | What the test checks and how the harness verifies the repair |
| 3:15-4:30 | Multi-file request, Respan trace and search hit, edits in both files, changed program running | How the model found the relevant code and delivered the behavior |
| 4:30-5:30 | Text and embedding results, hit counts, lookup times, refreshed search | Which search result helped and whether the updated index points to current code |
| 5:30-6:45 | Acceptance test, both model rows, low-call-limit stop | What the unseen input checks, which result is usable, and why the limited run stopped |
| 6:45-7:30 | Personal feature used on a real task | Why the feature was chosen and how it helps |

## Implementation log

### December 1 2026 Preparation

- Read the Exercise 1 requirements, video checklist, and relevant general and submission instructions.
- Created this file to capture implementation decisions and reproducible evidence as work proceeds.
- Next step: choose the demo program and define the first runnable milestone.

### December 1 2026 Repository initialization

- Added `README.md` with the project purpose, current status, seven milestones, and a link to these notes.
- Added `.gitignore` for Python caches, virtual environments, build output, coverage reports, local secrets, editor files, generated artifacts, and the local assignment PDF.
- Included these video notes in the initial project commit so the evidence log is versioned from the start.
- Runtime tests do not apply to this documentation step. Check the commit contents with `git show --stat HEAD`.
- Video point: use the README to introduce the project and its milestone progression.

## Before recording and submission

- Replace the draft sequence with a script grounded in the recorded results. Explain failures accurately and identify footage or output recorded earlier.
- Verify a fresh checkout can install dependencies and launch the CLI using documented help or the submission PDF. Include example settings with empty keys.
- Include the harness, demo, inputs, visible tests, test runner, and separate acceptance test in the repository and ZIP.
- Confirm the private repository grants `dk8827` access or has an active invitation.
- Keep terminal text readable and hide keys and private account details. Upload the video to Google Drive with Anyone with the link and Viewer access, and check playback while signed out.
- Include the clickable repository and video links in `assignment2.pdf`. Use the exact final heading `What was not done:` and list unfinished or broken requirements, or write `None` only when all required work is complete and works.
