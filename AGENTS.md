# Working on Airsensor

## Learning and collaboration

The user is very motivated to increase his Python and general programming skills. He does not want to rely on blindly implementing an LLM's suggestions. Ensure that the different options for application layout, code structure, language idiom choice etc are clearly laid out and explained.

For significant choices, explain the practical trade-offs and recommend one approach. Use a short example from this repository when it helps. Explain unfamiliar Python features in context. Keep explanations and documentation concise.

## Development

- Read ROADMAP.md and check the current branch and working tree before editing. After the v2 merge, use `main` for routine development and short-lived branches for substantial or experimental changes. Preserve all release tags, including `v1.0.0`.
- Prefer readable, idiomatic Python and the standard library. Prefer native Home Assistant features. Justify new dependencies.
- Keep local sensing and the display working when MQTT is unavailable. Preserve existing entity IDs, topics and user settings unless an explicit migration is agreed.
- Work locally first. Show the diff and test results. Obtain explicit approval before committing, pushing, merging, deleting, changing configuration or deploying to hardware.
- Use the commit trailer `Generated-by: OpenAI Codex` when Codex writes the implementation or `Assisted-by: OpenAI Codex` when the user writes it with Codex's help. Omit both for independent work.
- Use the GitHub integration for remote repository operations. If a web-only step is needed, give the user instructions.
- Keep credentials and live configuration out of Git, examples and logs.

## Verification

Run `python -m unittest discover -s tests -v` from the repository root. Add regression tests for changed behaviour. Report unit tests, lint and physical hardware checks separately. State what remains unverified. Update ROADMAP.md as milestones are verified.

### Windows PowerShell fallback for Codex

If `python` resolves to an inaccessible WindowsApps alias or Paho MQTT is missing, try this from the repository root before requesting elevation. Run the whole block in one shell. The `selected-framework` file points to the current bundled runtime, so the path survives Codex updates. The sibling folder `phase22-test-deps` contains the local test dependencies, including Paho MQTT.

```powershell
$runtime = Get-Content -LiteralPath "$HOME\.cache\codex-runtimes\codex-primary-runtime\selected-framework" -ErrorAction Stop
$python = Join-Path $runtime 'dependencies\python\python.exe'
$env:PYTHONPATH = (Resolve-Path -LiteralPath '..\phase22-test-deps' -ErrorAction Stop).Path
& $python -m unittest discover -s tests -v
```

The `&` operator runs the executable whose path is stored in `$python`. The `PYTHONPATH` assignment applies only to this shell and its child processes.
