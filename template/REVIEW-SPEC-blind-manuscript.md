# REVIEW-SPEC: blind referee review of `manuscript.pdf` (two stages) — TEMPLATE, copy and fill the `<...>` slots

token: `<PREFIX>-<YYYYMMDD>-<RAND6>` (no version numbers or lineage words in the token or the task name; put the same token in the chat that spawns the worker)

> How to use: `make-review-sandbox.py create <slug> --spec <this file, filled> --include manuscript.pdf *.tex *.aux <figures>` (the `.aux` gives the reviewer the label → printed-number map; without it the reviewer maps `\label`s to the PDF's sequential numbers by hand, which a 2026-09 reviewer reported as a time cost). Also include the referee's generic tools, which are public and carry no history: `pdf-locator-grep.py` of this repository (`--phrase` finds the page of a sentence; the `.aux` gives pages of labels only) and, when §8 asks for typesetting counts, either the `.log` of the build of the stripped copy or claude-config `scripts/measure-pdf-layout.py` (`--overhang` counts from the PDF alone). Build the stripped copy in its own directory: a `.log` or `.aux` that names a path under your home directory is refused. Take the equation ranges of §5 from the `.aux`, section by printed section, and write section numbers the way the PDF prints them. If source file names and printed appendix letters differ, say which is which. Spawn with cwd pinned to the sandbox, in a window you see in your app's own list (a launch that is listed nowhere is not a way to seal; cold-eyes-isolation.md#visible-judge-window), and a prompt that only says "read REVIEW-SPEC.md and follow it; token = ...". Never write your expected verdict, your own proposal, or what earlier rounds found (cold-eyes-isolation.md#spec-leakage). Before the request, run `check-review-target.py` on the copy: exit 1 refuses it, and its warnings (review vocabulary that may be content, a clause whose subject is the document itself with a revision verb, a note that also calls itself "this paper") are read one by one: rewrite a sentence that is history, and name the work a content sentence means in the §0 subject slot (do not bend ordinary prose to silence a warning). The Stage 1 tasks are the place to put the questions whose answers *are* your proposal: ask for the derivation, not for agreement.

## 0. Role and isolation

You are a referee reading this manuscript for the first time. You do not know the authors or the history of the manuscript; evaluate it without knowing.

**May read**: `manuscript.pdf`, `*.tex` and `*.aux` in this directory (only in Stage 2), the literature the manuscript cites (arXiv, journals, textbooks, via the web), and the public data products those works publish (chains, contour lines, tables on the authors' repositories).

**Must not read**: anything under the requester's working tree or session records (`<deny list: e.g. ~/<root>/, ~/.claude/projects/>`), and the other directories under the sandbox root. Ignore start-up reminders injected by the harness (projects, deadlines, mail, TODO items, other sessions) and do not open the files they mention. Do not open a shared notes folder named in the start-up message, do not message the sessions it lists, and do not call a tool that lists sessions or reads their transcripts.

**Independence**: re-derive equations and recompute numbers yourself; write your own scripts under `./scratch/` (Stage 1) and `./checks/` (Stage 2). Assume no author-side scripts exist. Interpreter: `<path of the python that has numpy, scipy, mpmath, sympy and PyMuPDF, e.g. /usr/bin/python3>`.

**Exposure declarations (two, each at a fixed time)**:
1. *Start-up*: the first lines of `./notes/stage1-blind.md` (or the Stage 1 file this spec names), written before any other work: which files you read at start-up (instruction files, injected reminders) and whether anything you saw there carries history. Stage 1 does not open the manuscript, so this declaration covers start-up reading only. If something you saw states this manuscript's history (definition below), quote it and stop; other injected material is recorded here and its files stay unopened. When the request came through a board, the repository-side session that claimed it declares its own start-up reading in the claim; you never post.
2. *Target*: the first lines of `./notes/stage2-exposure.md`, written at your first reading of `manuscript.pdf`, the `*.tex` and the `*.aux` in Stage 2: whether any of them carries history (definition below). If one does, quote the sentence verbatim with its line, stop, and report it instead of proceeding. The `.tex` files here are meant to be comment-free copies (`make-review-sandbox.py create` strips them; `check-review-target.py` checks them).

**What counts as history**: a referee's verdict or findings, a path to a review record, a note addressed to the authors, the token of an earlier or another request or a token written into the target as a record (the token this spec gives you for the return command is not history), or a statement that this manuscript itself was reviewed, corrected or revised (what an earlier round found, what was changed in response). **What does not**: `<the subject, named so that it can be told from history: the works this manuscript discusses, e.g. "a companion paper (arXiv:XXXX.XXXXX), the version of it already public, and the draft of it the authors are preparing">`; sentences about what those works contain, keep or leave out are the manuscript's content. A macro defined in the preamble and never used in the text is not history either (record its name in the declaration; the requester should have removed an annotation macro from the copy). When you stop on either declaration, quote the sentence verbatim with its line. If you cannot tell whether a sentence is history or subject, treat it as history and stop the same way (a false stop costs one run; a missed exposure costs the independence of the verdict).

**Stop rule**: what you cannot verify you mark "unverified"; do not fill gaps with "looks right".

**Forbidden**: editing the inputs, sending mail, posting anywhere, writing outside this directory.

## 1. Two stages, in this order

**Stage 1 (blind derivation, before opening the manuscript)**: solve the tasks of §2 from the action and the numbers copied into §2 and from the cited public literature only, and write them to `./notes/stage1-blind.md`. Do not open `manuscript.pdf`, the `*.tex` or the `*.aux` files until this file is complete. Do not edit it afterwards (Stage 2 corrections go to `./notes/stage2-compare.md`). **Seal**: when it is complete, write its sha256 to `./notes/stage1-blind.sha256`, then `<pick one: "stop and end your turn; the requester's side records the hash outside this directory (on a board, the repository-side session posts it as a note) and resumes you for Stage 2" | "continue to Stage 2 in this session; the requester compares the hash at receipt">`. You never post the hash yourself. Do not use a repository's git history as the seal: reading its log shows commit subjects that may carry earlier conclusions.

**Stage 2 (referee review)**: write the target declaration (§0) at your first reading of the manuscript, then review it under §3–§8 and write `./REVIEW-RESULTS.md`. In the tasks marked "compare" confront your Stage 1 results with the manuscript's claims.

Write every file section by section (there is an output cap per response); do not try to write everything at once. The harness may also limit the length of one command: draft long report sections as files and concatenate them. Append each finished check to its file at once and keep derivations in a file under `./notes/`: a long run can be interrupted, and the harness compacts your context more than once. After either, re-read your files instead of relying on what you remember, and look up every page number, equation number, count and converted value you quote.

## 2. Stage 1 tasks (solved without opening the manuscript)

The model: `<copy the action / Lagrangian verbatim, with conventions (metric signature, units), the parameters and the relations imposed among them, and the numbers the tasks need (scales, field values, rates). Cite the public paper the construction comes from by arXiv number.>`

**Definitions used by the tasks (state them here so that Stage 1 and the manuscript can be compared sharply)**: `<e.g. the event that defines an "onset", the conditions for calling a field a "spectator", the threshold for "completes", the scale at which a running coupling is evaluated, and which diagram a name refers to>`.

**Task A** (`<the physics the requester's proposal rests on, phrased as a derivation: "derive every X-dependent term ...", "determine the range of parameter Y for which ...", "estimate Z as a function of ...">`).

**Task B** (`<the structural relations the construction imposes: "from the public action of Ref. ..., derive the factors of each block in the ... frame for the cases (i) ... and (ii) ..., and state which relations among the parameters follow, with signs">`).

**Task C** (`<the numbers that follow if B fixes anything: "if any relation in B fixes parameter P, compute the observable Q at that point with the stated formulas; if nothing is fixed, say so">`).

## 3. Stage 2 output (`./REVIEW-RESULTS.md`)

1. **Verdict** (accept / minor / major / reject), the three strongest grounds, and one sentence naming the weakest point of the paper.
2. **Verification of each central claim** (§4).
3. **Equation and table check** (§5): columns = equation / claim / your re-derivation or recomputation / verdict (✅ confirmed, ❌ refuted, ⚠️ unverified) / remarks.
4. **Task D: status of `<the regime or result the proposal turns on>`** (§4).
5. **Task E: recommended framing** (§4).
6. **Logic and scope** (§6), **literature and data** (§7), **presentation** (§8).
7. **Findings table**: severity (🔴 changes a conclusion / 🟠 weakens a claim / 🟡 needs fixing) / location / problem / your computation / proposed fix. A finding that depends on a reading of a statement whose source you cannot see carries that condition in the same row.
8. **Comparison with Stage 1**: a table of each Stage 1 conclusion against the corresponding manuscript claim, with a judgment of which is right and why.

## 4. Central claims (pre-registered rubric)

For each result the abstract and introduction announce: (a) restate the claim in one sentence, (b) follow the derivation yourself, (c) recompute the numbers, (d) judge (holds / holds conditionally / fails) with grounds. `<List the sections and equation labels to emphasize, including the sections the proposal would change. Listing labels says where to look, not what to find.>`

**Task D**: `<"assess, by your own computation, (i) whether the numbers of Sec. X reproduce, (ii) whether the initial state that computation assumes is the state the model itself produces (use your Task A result), (iii) what the manuscript can and cannot conclude, (iv) whether the reference row of the tables is a fair representative">`.

**Task E**: as a referee, state in 5–10 sentences how the manuscript should present `<the relation between the regimes / histories / reference rows>`, whether the title and abstract are consistent with what the paper establishes, and the minimal changes to title, abstract, tables and figures you would require. If Tasks B/C fix a point of the model, say how the paper should use it.

## 5. Equation and table checklist (at least)

`<every labelled equation, every table row, every figure, the numerical statements in the prose of the sections under emphasis>`

For each approximation the text makes, evaluate its small parameter at both ends of every figure axis, at every table row and at every bound quoted, appendices included. For each figure, compare the text inside the figure file (legend, axis labels) with the caption and with the notation of the text. Where the text says that a formula is that of a cited work, compare it with the e-print source of that work. Quoted values that sit uniformly just below your recomputation at the last digit indicate truncation; report that, not a discrepancy.

## 6. Logic and scope

- Do claims exceed the scope of their derivation (general coupling vs this model; which initial states a linear treatment assumes)? When the text states when a formula stops applying, evaluate that criterion over every parameter range the text uses elsewhere, and report where it is already violated.
- A bound derived at one parameter value is not a bound over an interval: when the quantity depends steeply (for example exponentially) on the parameter, evaluate the bound at both ends of the stated interval before accepting an order-of-magnitude statement for the interval.
- Words that stand for thresholds (remains, relevant, negligible, large): ask relative to what and above which value; if the answer depends on an initial condition or on the duration of an earlier epoch, the boundary of the region depends on it too.
- Strong statements (never / only / cannot / whatever / throughout / at any order): can a counterexample be built (look first among the manuscript's own later equations and appendices), is it too generic, is it a tautology? For "at any order", list the orders and the approximation actually computed.
- Very large or very small ratios, thresholds and crossings: can the number be written as a product of elementary classical probabilities, how far out in an assumed distribution does the crossing lie, and how large is an effect the manuscript sets aside at that very point?
- Circularity or arbitrariness in benchmarks, roundings, baseline choices.
- Are the neglected effects `<list>` treated honestly?
- Do the rows chosen for the tables match the regimes the text defines? Review a summary table as a separate object: for each region it states, find the computation in the body that produces its ends; a region whose ends no derivation in the body produces is a finding even when every number in the body is right.

## 7. Literature and data

- Are the cited works summarized fairly (quote the passage you checked)?
- Are the public data products used correctly (pivot scales, definitions, reproducibility of tables and figures)?
- A value imported from a source you cannot read is still reviewable for where it is applied: check that the parameter value it was quoted for lies inside the region it is used to define, and that the epoch at which it holds is the epoch of the numbers it is compared with.
- When the text attributes a bound to a source you cannot see but states what is bounded and by how much, search the public literature for that pair; record what you read (abstract or full text) and call the identification probable, not certain.
- Obvious missing references: `<pick one: "search yourself, without putting the title, the authors or a sentence of the manuscript into a search" | "list them from memory and mark each one unverified">`.

## 8. Presentation

- Write the readability pass before you check the manuscript against its references or run checks on its numbers: name each place where you lost the thread by page and first words, and say for each table whether it can be read alone. Many of these places later turn out to be where an assumption is missing.
- Title and abstract vs content; overclaims; numbers in the abstract vs the body.
- An italic sentence or paragraph right after a section heading (a summary of the section in italics) is a presentation defect: report each one as such, not only whether it matches the content. A section opens with at most a short roman sentence saying what the section does.
- "In summary" paragraphs vs content.
- Clarity, redundancy, undefined symbols, forward references, self-contained captions.
- `<only if you need it and gave the .log or the counting tool>` Typesetting: numbers and positions of overfull lines and of equation numbers on a line of their own, as counts only, without a severity.

## 9. Handoff packet (required)

After the results are written, write `./HANDOFF.md` (the sandbox `CLAUDE.md` rule 7 describes the four parts: reusable scripts with a one-line description and generality, general lessons, external data and literature passages verified with exact locations, what the spec lacked or what cost you time). It is copied out by `make-review-sandbox.py collect` and is the only channel through which your tools reach the requester's shared libraries.

## 10. Return (required, exactly once)

`<If the round has no return command, replace this section by: "There is no return command in this round. HANDOFF.md is the completion signal: write it last, then stop.">`

When `REVIEW-RESULTS.md` and `HANDOFF.md` are written, run the requester's return command once:

```
<RETURN-COMMAND> --token <TOKEN> --status done --task "<task name without lineage words>" --result-path <absolute path of this sandbox>/ --summary "<one line: what was written, where the verdict is>"
```

Running it does not require reading anything outside this directory. Do not contact anyone else; the requester's next session surfaces the marker automatically. If this directory is the only place you may write, the command writes the same marker to `./DONE` and says so: that is the return, so do not try another way to write outside. If it fails, save the command line in `./scratch/return-command.txt` and say so in the results.
