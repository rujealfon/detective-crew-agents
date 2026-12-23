# Maintaining this repository

- Edit the policy and agent sources here, not the installed copies under
  `~/.codex`, `~/.claude`, `~/.config/opencode`, or `~/.grok`. Then reinstall
  with `python3 install-agents.py --update`.
- When an installed source changes, record the previously released file's
  sha256 in `previous-install-hashes.json`. When an agent in
  `opencode/opencode.jsonc` changes, also record its released settings in
  `previous-opencode-agents.json`. Do not bump `package.json`.
  semantic-release chooses the next version from the squash-merge title after
  the change lands on `main`. `tests/test_release_hashes.py` enforces both.
- Keep the delegation policies project-agnostic: they ship to npm users, so
  name no repo-specific commands or paths.
