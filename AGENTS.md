# Working on Airsensor

## Learning and collaboration

The user is very motivated to increase his Python and general programming skills. He does not want to rely on blindly implementing an LLM's suggestions. Ensure that the different options for application layout, code structure, language idiom choice etc are clearly laid out and explained.

For significant choices, explain the practical trade-offs and recommend one approach. Use a short example from this repository when it helps. Explain unfamiliar Python features in context. Keep explanations and documentation concise.

## Development

- Read ROADMAP.md and check the current branch and working tree before editing. Work on `v2`. Keep `main` and the `v1.0.0` baseline intact.
- Prefer readable, idiomatic Python and the standard library. Prefer native Home Assistant features. Justify new dependencies.
- Keep local sensing and the display working when MQTT is unavailable. Preserve existing entity IDs, topics and user settings unless an explicit migration is agreed.
- Work locally first. Show the diff and test results. Obtain explicit approval before committing, pushing, merging, deleting, changing configuration or deploying to hardware.
- Use the commit trailer `Generated-by: OpenAI Codex` when Codex writes the implementation or `Assisted-by: OpenAI Codex` when the user writes it with Codex's help. Omit both for independent work.
- Use the GitHub integration for remote repository operations. If a web-only step is needed, give the user instructions.
- Keep credentials and live configuration out of Git, examples and logs.

## Verification

Run `python -m unittest discover -s tests -v` from the repository root. Add regression tests for changed behaviour. Report unit tests, lint and physical hardware checks separately. State what remains unverified. Update ROADMAP.md as milestones are verified.
