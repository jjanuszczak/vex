# Resume the live Gmail and Calendar pilot

## Prompt for the next agent

> Resume my live Vex intake test from `docs/live-intake-handoff.md`. Use the existing local pilot vault and its private queue. Walk me through one meaningful, evidence-backed CRM proposal from the captured Gmail and Calendar items. Show me the exact records and fields before applying anything. After I approve the selected effects, verify the files, receipt, and cited search. Show me what a teammate would receive before we decide whether to share the vault on GitHub.

## Starting point

On December 21, 2026, the default Google setup created the local pilot vault at
`~/Vex/live-pilot-2026-12-21`. Both connectors used the owner's existing
`gwscli` session. Gmail queued six messages and primary Calendar queued six
events. Both saved checkpoints. All six Gmail bodies reopened from encrypted
local storage. Vault validation passed.

As of December 26, 2026 the pilot has progressed past that point:

- The connected model route was qualified for live evidence (see
  [pilot data flows](connectors/pilot-data-flows.md#model-decision)).
- One Gmail referral proposal (Boardy/Suren Pillai) was approved: Organization,
  Contact, Lead, and Task landed in one L01 batch with a durable receipt, and
  cited search verified the records. The Source Artifact published metadata
  only.
- Three untitled Calendar standup occurrences were dismissed `not_actionable`
  without publication. Calendar intake now captures event titles (`summary`);
  the remaining queue holds the other Gmail candidates and the titled Calendar
  standup occurrences, which are routine internal meetings.
- The vault was shared on 2026-12-26 as the separate **private** GitHub
  repository `jjanuszczak/vex-live-pilot-vault`; a fresh clone validated and
  cited search verified. **G02 was accepted by the operator on 2026-12-26.**
  The pilot's open follow-up: re-review the deferred term-sheet item
  (candidate_1) after Drive integration (C03) supplies the document; both
  connections remain authorized with checkpoints for that purpose.

Use the same Mac, OS user, Keychain, and Vex state locations. Check
`git status --short` in the code checkout and preserve that work. Check the
live queue before relying on the counts above.

```sh
vault="$HOME/Vex/live-pilot-2026-12-21"
uv run --locked vex --vault "$vault" intake status
uv run --locked vex --vault "$vault" --json intake review
```

Queue JSON includes private references. Use it in the local review session
and report safe counts and outcomes. On this Mac, the sandbox may require
approval for intake commands because opening the SQLite state can write to
the local state directory.

## Complete the operator review

1. **Start with the queued items.** Use [vex-triage](../.agents/skills/vex-triage/SKILL.md).
   Check retention and evidence availability. If the original evidence has
   expired, tell the operator and agree on a fresh bounded poll. If more
   items are needed, use [vex-setup](../.agents/skills/vex-setup/SKILL.md)
   to resume the existing checkpoints. Each connector requires an explicit
   read grant. Additional grants on the same session are allowed.
2. **Confirm the model data flow before opening evidence.** The connected
   agent model is the default. The run qualified local capture. Connected-model
   processing of live Google evidence still requires qualification for the
   specific processor, allowed fields or excerpts, and prompt and tool logs.
   Keep items queued until there is a permitted path. See
   [the pilot data flows](connectors/pilot-data-flows.md#model-decision).
3. **Stage one useful proposal.** Look for a concrete referral, meeting
   follow-up, or commitment. Consider related Organization, Contact, Lead,
   Activity, and Task effects as supported. Search for existing records and
   reuse them. If Gmail and Calendar support the same interaction, show how
   both sources contribute without duplicating records. Use the skill's
   private effects and review commands. Present the exact source metadata,
   CRM fields, uncertainties, and dependencies the operator would approve.
4. **Apply only what the operator selects.** Use the current review revision,
   selected effect IDs, and one operation ID for that decision. Verify the
   receipt, run `vex validate`, and find the resulting records with
   `vex search`. Check that readable Markdown paths, relationship links,
   and citations agree. Record sanitized results in the
   [G02 gate](../planning/work-packages/g02-personal-intake-pilot-gate.md).

## Optional sharing

Show `git status --short` in the **vault**, then inspect the exact contents
proposed for the first commit. The shareable set is the vault marker,
`.gitignore`, approved CRM Markdown, approved Source Artifact metadata, and
`.vex-audit/` receipts. Keep provider credentials, raw evidence, pending
proposals, queue and checkpoints, and the local search index outside Git.
Review source metadata as carefully as record bodies because both can appear
in Git history.

Use a separate private GitHub repository for the vault if the operator
chooses to share. Confirm the destination, audience, and exact files before
committing or pushing. Verify a fresh teammate clone with `vex validate`
and cited search. See the [Git sync guide](git-sync.md).
