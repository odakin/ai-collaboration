# ai-collaboration

Conventions, mechanical gates, and tooling for doing research **with** AI agents — what to hand to the machine, what a human must still check, and how the cycle keeps running across sessions and vendors (Claude Code, Codex, or any other pass).

## Why this exists

Verification-first collaboration: every claim an AI produces is either machine-anchored, seen by an independent second eye, or explicitly marked unverified — and the human keeps the judgement calls (meaning, publication, promotion into shared sources of truth). This repository holds the vendor-neutral kernel of that practice, split out of [`claude-config`](https://github.com/odakin/claude-config) (which remains the Claude Code harness) on 2026-09-06.

## The loop

1. **Read to use** a paper → itemise claims → derive each from definitions → machine check with a *foil* (a deliberately broken input that the check must reject) → three-state ledger (verified / refuted / unverified).
2. **Second eye** in a sealed sandbox: blind re-derivation first, then attack the original proof.
3. **Receipt** by the requester: contamination grep, independent re-implementation, efficacy proxy, carry-over of unanchored claims.
4. **Retro** whose every proposal gets a fate: gate (mechanised), rule (with a review date), or rejected.
5. Derived state and findings are surfaced to the next session automatically; an unattended tick can run queued campaigns behind a kill switch, never crossing the human gates.

## What's where

- `conventions/physics-verification-cycle.md` — what to check (kernels, campaign tooling A–K)
- `conventions/verification-cycle-ops.md` — how it keeps running (principles, state machine, ledgers, autonomous layer)
- `conventions/cold-eyes-isolation.md` — how to keep a second eye actually blind
- `conventions/value-defense.md` — what to do when an AI says the work has no value: separate errors from value judgements, the AI itself starts a fresh session (or a subagent without the conversation) to argue for the work before proposing to change its subject, and the author decides; includes the text to place in a shared repository's entry file
- [`docs/value-defense-quickstart.md`](docs/value-defense-quickstart.md) — the same thing on one page **for people** (Japanese): when to use the advocate, the steps, and the request text to paste into a fresh session. Send this link to a coauthor; nothing has to be installed
- [`docs/desks-quickstart.md`](docs/desks-quickstart.md) — **for people who work with Claude in the desktop app** (Japanese, one page): paste one sentence, and the session splits the job into separate windows for discussing, writing and checking, listed under it as a tree; how to keep it small on a smaller plan, and how to stop. The procedure the AI follows is `conventions/desk-windows.md`; nothing has to be installed
- `conventions/edit-intent-record.md` — how an AI pass that implements author decisions records *which hunk implements which decision* (one sidecar per pass, discretion listed apart, deletions verbatim, quantity instructions respected, a check before commit)
- `conventions/delegated-work-packages.md` — how to hand months of analysis to a *collaborator's* AI: judgement (definitions, methods, thresholds) stays with the requester in a spec, execution goes out as one-session work packages whose acceptance criteria are numbers the requester already produced with an independent implementation
- [Session coordination and board receipt](https://github.com/odakin/claude-config/blob/main/conventions/multi-session-coordination.md#git-immutable-event-board) — session identities, submission versus acceptance, explicit handover and one receipt carrier. The authoritative convention remains in `claude-config` pending the Phase 2 trigger in `DESIGN.md`.
- [Binary state discrimination](docs/state-discrimination.md) — derivations, equality and cone certificates, coordinate scope and biased qubits; code in `scripts/state_discrimination.py`.
- [`scripts/README.md`](scripts/README.md) — generated inventory of every script and its docstring-owned purpose. CI rejects a stale inventory, and every script has `--selftest`.

## Quick start

Start your own (private) verification repo from the shipped skeleton, then read the worked example:

```bash
python3 scripts/init-verification-repo.py ~/my-verification   # template/ → git init → pre-commit gate → selftests
```

- [`template/`](template/) — the runnable skeleton (CLAUDE.md, spec/retro templates, queue + fate ledger schema, hooks, shims, unattended-tick procedure)
- [`examples/verification-repo/`](examples/verification-repo/) — one complete tiny campaign: spec → ledger → check + foil → results with the generated stats block → retro with hoist record


```bash
set -e
for s in scripts/*.py; do python3 "$s" --selftest; done
```

Then read `CLAUDE.md` for the minimal setup of your own verification repo.

## Sending a local change back

If you improve this repository in your own clone and cannot push to it, do not leave the change there: the clone stops updating, and nobody else gets the fix. `claude-config` carries it to a pull request from a fork (`python3 ../claude-config/scripts/upstream-pr.py status` shows what is waiting). The tool scans everything the pull request would publish before anything is pushed, and an assistant asks you once, with all pull requests of that turn in one list, before it sends them. The flow is described in [`claude-config/conventions/upstream-pr.md`](https://github.com/odakin/claude-config/blob/main/conventions/upstream-pr.md) (Japanese).

## Credits

The four-station framing (investigate → machine check → another AI doubts → a human judges), the name *verify-to-learn*, and the "stop when there are no grounds" motto come from Yoshimasa Hidaka's public talk *AI による理論物理研究の自動化* (PPP2026, 2026-08). The practice here converged on it independently; the boundary is recorded at the top of `conventions/physics-verification-cycle.md`.

## License

MIT (see `LICENSE`).
