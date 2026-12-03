# Quality scale

Home Assistant grades integrations against its
[quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
This integration aims for **Silver**, plus the Gold rules listed below. Rule ids
are taken from Home Assistant 2026.10.4 (`script/hassfest/quality_scale.py`).

Status is one of `done`, `planned` (with the work item that delivers it) or
`exempt` (with the reason). `tests/test_quality_scale.py` fails if a Bronze or
Silver rule is missing from this file.

## Bronze

| Rule | Status | Note |
|---|---|---|
| action-setup | exempt | The integration registers no service actions; Ready is a button entity. |
| appropriate-polling | done | One coordinator, one interval for the account (30 s default, 15 s floor); Retry-After honoured. |
| brands | done | Brand images ship inside the integration (`brand/`), supported since 2026.3. |
| common-modules | done | `coordinator.py` and `entity.py`. |
| config-flow | done | API-key setup flow with printer selection. |
| config-flow-test-coverage | done | 100% branch coverage of `config_flow.py`, enforced by `tools/coverage_gate.py`. |
| dependency-transparency | exempt | No third-party requirements; `requirements` is empty. |
| docs-actions | exempt | No service actions. |
| docs-conditions | exempt | The integration provides no conditions. |
| docs-high-level-description | done | README, first section. |
| docs-installation-instructions | done | README, Install. |
| docs-removal-instructions | done | README, Removal. |
| docs-triggers | exempt | The integration provides no triggers. |
| entity-event-setup | done | Entities subscribe through `CoordinatorEntity`; new printers through a listener removed on unload. |
| entity-unique-id | done | `<printer id>_<key>`; the account sensor uses the entry id. |
| has-entity-name | done | Set on the base entity. |
| runtime-data | done | The coordinator is `entry.runtime_data`. |
| test-before-configure | done | The flow reads the idle listing with the key before creating an entry. |
| test-before-setup | done | First refresh raises ConfigEntryNotReady or ConfigEntryAuthFailed. |
| unique-config-entry | done | Unique id is the key id; a second key aborts when it lists a printer another entry knows. |

## Silver

| Rule | Status | Note |
|---|---|---|
| action-exceptions | done | A failed Ready press raises HomeAssistantError with the reason; tested per outcome. |
| config-entry-unloading | done | Platforms unload; the remembered printers are written at unload. |
| docs-configuration-parameters | done | README, Options. |
| docs-installation-parameters | done | README, Setup. |
| entity-unavailable | done | Printers in neither listing, or after a failed update, are unavailable. |
| integration-owner | done | `codeowners` in the manifest. |
| log-when-unavailable | done | The coordinator logs loss and recovery once each; partial loss likewise. |
| parallel-updates | done | `PARALLEL_UPDATES = 0` on each platform (the coordinator does the I/O); the Ready button sets its own. |
| reauthentication-flow | done | Reauth with a wrong-account guard. |
| test-coverage | done | Every module above 95% and none missing from the report, enforced in make check and CI. |

## Gold rules taken on

| Rule | Status | Note |
|---|---|---|
| devices | done | One device per printer, linked to an account service device. |
| diagnostics | done | Counts, statuses and timings only; tested for leaks. |
| dynamic-devices | done | New printers appear without a reload when auto-add is on. |
| stale-devices | done | `async_remove_config_entry_device` for printers in neither listing; unticked printers are removed. |
| entity-category | done | The connectivity sensor is diagnostic. |
| entity-device-class | done | enum, duration, connectivity. |
| entity-translations | done | All entity names are translation keys. |
| exception-translations | done | Every raised error uses a key under `exceptions` in strings.json. |
| docs-data-update | done | README, How the data updates. |
| docs-examples | done | README, The Ready button: an automation example. |
| docs-known-limitations | done | README, Known limitations. |
| docs-supported-devices | done | README, Entities: any printer in a FlowQ account. |
| docs-supported-functions | done | README, Entities and The Ready button. |
| docs-troubleshooting | done | README, Troubleshooting. |
| docs-use-cases | done | README, The Ready button: when to press it, and when not to automate it. |
| discovery | exempt | FlowQ is a cloud account; there is nothing on the network to discover. |
| discovery-update-info | exempt | No discovery. |

Not taken on for the first release: entity-disabled-by-default,
icon-translations, reconfiguration-flow, repair-issues, and the Platinum rules.
