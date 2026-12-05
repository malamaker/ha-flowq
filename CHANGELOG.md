# Changelog

All notable changes to this integration. The top entry's version must match
`version` in `custom_components/flowq/manifest.json`; `make check` fails when
they differ.

## [Unreleased]

### Changed
- Time left is shown in whole minutes instead of seconds with two decimals
  ("209 min", not "12,537.00 s"). Existing installs move once, when the entry
  is first loaded by this version; a unit you chose yourself is kept.
  Templates and automations that read the state as a number now get minutes.

### Added
- README: a copy-paste dashboard card that shows one printer, with its Ready
  button, on one card.

## [0.1.0] - 2026-12-03

### Added
- Integration skeleton installable through HACS as a custom repository.
- Brand icon: original artwork drawn by `tools/make-icon.py`, a house holding a
  short queue of print jobs with the next one highlighted.
- Development checks: ruff, pytest against Home Assistant, a leak guard over the
  tree and history, and hassfest in CI. HACS validation is wired in CI and
  runs once the repository is public.
- Setup with a FlowQ API key, checked against the API before anything is saved,
  then a choice of printers. Re-authentication replaces a key in place and
  refuses a key from another account.
- Options: printer selection, automatic adding of new printers, update interval.
- Per-printer status, time-left and current-file sensors, and an account
  connectivity sensor. Printers are remembered across restarts.
- Deleting the device of a printer FlowQ no longer lists.
- Diagnostics with no key, ids, printer names or file names.
- A Ready button per printer, on by default. One press sends one request,
  never retried; every failure raises an error saying whether FlowQ refused,
  answered with an error, or did not answer.
