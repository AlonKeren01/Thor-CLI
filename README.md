# Thor CLI

Thor CLI is a Python coding harness being built for Exercise 1 of Assignment 2 in Advanced Systems Development Using AI, 2026-2027.

The planned CLI will let a developer select an OpenRouter model, describe a change, review file edits, and run tests from the terminal. The harness and its demo program will live in separate folders, with model tools restricted to the demo workspace.

## Project status

The repository currently contains project documentation. The CLI, demo program, dependencies, and launch command will be added during implementation.

## Implementation milestones

1. Generate and revise a runnable demo program in one file.
2. Preview and safely apply unified diffs; compare them with whole-file edits.
3. Add native OpenRouter tool calls, model-call limits, and Respan tracing.
4. Run isolated tests and support test-driven repairs.
5. Discover and edit code across multiple files.
6. Add local embedding search and compare it with text search.
7. Compare two model families using a separate acceptance test and add a personal feature.

Keep a working commit at each milestone so early behavior can be reproduced for the demonstration.

## Video notes

[Implementation and video notes](docs/video-notes.md) track decisions, reproduction commands, test results, experiment measurements, and evidence for the final video script.

## Configuration

Keep API keys in environment variables and out of source control, prompts, logs, traces, and recordings. Example configuration files added during implementation must contain empty keys. Generated code and tests will run in a disposable environment without network access or secrets.
