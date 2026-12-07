# Reviewed text delivery to Codex in a shared conversation

This candidate uses the existing independently reviewed export for a single Codex ChatGPT connection in the owner's first conversation. An addressed message stays local until a scoped reporter has reviewed it and its owner approves the exact exported text. Membership, generation, project policy, expiry, consent, quota and standalone database durability are checked before dispatch. Grok continues to accept only its existing public pilot.

## Operator controls

Unit 0059 (`foundation/reviewed-codex-pair.sql`) replaces an existing dispatch trigger and requires the normal fenced upgrade from a release announcing 0059. An older 0058 without that announcement must first update to the announced 0058. A normal installation of the predecessor has no setting and cannot use this feature. The unit initializes the switch to off; running it again preserves the administrator's choice.

Once the unit is registered and applied, a local administrator can enable the ordinary Codex transport by setting `reviewed_codex_pair_setting.enabled=1` for `singleton=1`. Set it back to zero to disable new deliveries. The Codex pair switch and the existing AI message switch must also be on. These switches do not establish an export policy, create a reporter or grant project access.

Each candidate uses the original message and its saved connection binding. Messages saved before the binding or project mandate existed remain local. Turning the switch on never backfills a binding. Attachments are excluded. There is no ordinary Grok candidate. For each eligible Codex export the owner opens the preview and separately confirms it. The model receives the reporter-approved representation. No migration task is created. A committed effect with no confirmed answer remains uncertain on retry.

## Private verification

Run `bash tools/test-manager-bootstrap.sh reviewed-pair` on an isolated Ubuntu host with `K1_CODEX_BINARY` pointing to the pinned official executable. The fixture uses loopback only, synthetic issuer identities and the existing packaged schema plus the pending unit. It checks the original text stays private, an old unbound message stays local, a missing review is refused, competing content cannot reuse the approval, and replay cannot create another native request. It also checks a provider failure and retains both historical receipts after the switches turn off.

Migration 0057 identifies owner-authored text only for the selected Claude terminal connection. A Codex subscription requires its own current project-scoped review for the exact connection. The owner can approve the original wording only when the independent reviewer returned those exact bytes. A new installation supplies no reviewer or account binding.
