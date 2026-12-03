# Security

## Reporting a vulnerability

Report privately through GitHub Security Advisories on this repository. Please
do not open a public issue for a security problem. Expect an acknowledgement
within a week; disclosure timeline is negotiable and 90 days is the default.

## What this integration handles

- **The FlowQ API key** is stored in the config entry, in Home Assistant's
  `.storage/core.config_entries`, as Home Assistant stores every integration's
  credentials: in plain text, protected by the file permissions of your
  configuration directory and by whatever protects your backups. It is sent only
  to FlowQ's API, in the `Authorization` header over HTTPS. The integration
  never logs it, never puts it in an error message, and identifies the entry by
  the key's public half (the part before the dot).
- **Printer ids and names** are stored in two places, both deleted with the
  entry: the entry's options in `.storage/core.config_entries` (the printers
  known at setup and your selection) and `.storage/flowq.<entry id>` (every
  printer seen since).
- **Diagnostics** contain counts, statuses, time-left values and timings only.
  The key, FlowQ ids, printer names and file names are left out, not masked; a
  test checks that none of them appears.

**Before attaching anything to an issue**, check it for API keys, printer
serial numbers and network addresses, and remove them.
