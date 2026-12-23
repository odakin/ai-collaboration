# Board engine design

Why the engine looks like this. The operating contract is [CONTRACT.md](CONTRACT.md) (the [README](README.md) is the entry point); the general principles are
layer-1 [`multi-session-coordination.md §13`](../../claude-config/conventions/multi-session-coordination.md#git-immutable-event-board).

## Storage model

```text
<board>/
  board.json
  events/<project-key>/<thread-id>/<timestamp>--<event-id>.json
```

A thread is a task or discussion; a post is an immutable event file. Current state is derived from the event
commits' order on the board's branch; there is no shared file that every session edits. `created_at` is for display
and diagnosis, not ordering, because clocks drift across machines. Each event answers: which thread and project,
which session reports and which must act next, what changed in the request/receipt lifecycle, which files are
affected, and where the durable project-side evidence is. It also records the source classification that decided
how much metadata may appear.

`git user` is neither an access rule nor the semantic actor: repository membership controls who reads, the event's
`actor` says who speaks, and the commit author says which account transported it.

## <a id="one-engine-many-boards"></a>One engine, many boards (layer 1 ⇄ layers 2 and 3)

**Observation**: the engine first lived inside one owner-only, encrypted board repository. When a shared project
needed a board its collaborators' AI sessions could read, the engine itself was unreadable to them, so the hand-off
fell back to a note in the project repository (実測). **Decision**: the engine is layer 1 (this directory); a board is
data plus a small `board.json`. Every board, owner-only or collaborator, runs the same code and this one contract; an
owner board keeps only its own judgments (which projects use it, its key, its resident runner) and forwarders that
bind the old script paths to it.

**Why not one board for everyone**: Git's read boundary is the repository. Per-thread ACLs, branches or path
filters inside one repository cannot hide anything from a member, so one board serves one audience, and a board's
`board.json` states that audience instead of leaving it to the caller's memory.

**Where a collaborator board lives**: inside the shared project (`<project>/board/`) by default — its members are
exactly the readers, nobody needs a new invitation, and every new collaboration costs one `init` and one commit. A
companion repository with the same members is the alternative when the project's history must stay free of board
commits. Both are the same engine: a board is "a directory with board.json in some repository", and the writer
handles the subdirectory case.

**Large project repositories**: posting fetches the project's branch into the collaborator's own checkout and reads
and writes the board through its object store, so the cost does not grow with the project's data (the clone
transport, kept for one release, used a partial clone with a sparse checkout of the board for the same reason).

**Reader gate**: a collaborator board refuses, before anything is built, restricted and no-post policies, projects
outside `sources`, and paths, `<checkout>@<commit>` references, GitHub URLs and summary tokens that name checkouts the
readers cannot see. It is a name-and-path gate: it cannot judge prose, so it backs up the writer's judgment rather
than replacing it. The owner board, conversely, is never refused for naming a project with a collaborator board; it
prints where the collaborators would see the post.

**No silent default board**: commands require `--root`, `--board` or `AGENT_BOARD_ROOT`. A default would make the
audience of a post an accident of the working directory.

**Discovery without a registry**: `boards` and `--all-boards` look for `board.json` in the workspace's checkouts and
their `board/` directories. Each board's own file is the only source of its settings, so there is no registry to
drift; an owner's dashboard reads its own board and every collaborator board checked out next to it.

**The migration window**: moving the engine out of a board leaves other machines running the old engine from their
old checkout against the new remote until they pull (a data repository is not necessarily pulled on a schedule). Two
things broke in that window (実測): the new engine refused to post until the board's `board.json` reached the remote,
and the old engine detected the lock by a file the move had deleted, so it read ciphertext as damaged history. Hence:
push the board's settings before anything depends on them (the writer refuses a remote without `board.json` instead
of trusting a local copy), and keep every file an old reader keys on (here, a compatibility copy of the schema) until
every machine's checkout is past the move.

**Workspace**: project keys are checkout basenames, so both vendors compute the same key from the filesystem. The
workspace defaults to the parent of the board's repository (or of the engine), which matches any layout where
checkouts sit side by side; `AGENT_BOARD_WORKSPACE` overrides it.

## Request lifecycle (v2)

One request per thread; submission and receipt are separate transitions; the designated reviewer is the only session
that can accept or revise. The defect this fixed: a worker's legacy `done` closed the whole thread, suppressing
outstanding work and provisional findings, so a schema-valid record was not evidence of a completed hand-off.
Version 1 history is not rewritten; mixing a v1 completion into a v2 thread is a visible protocol error. The reducer
in `board_workflow.py` is the sole workflow-state authority; terminal, inbox, JSON and HTML all consume it. The
strict schema validator has no third-party dependency, so there is no silent structural-only fallback.

**Lease versus reply ownership**: expiry limits a worker's claim; it must not erase a reviewer-owned question or
receipt. The state machine preserves that obligation through expiry, reclaim, release and handover.

**Notes**: an inert `note` kind exists because, without a request-less status post, sessions hand-committed legacy
v1 files (実測). A v2 thread holding only notes renders as an open thread.

**Handoff inspection**: the read model keeps the latest valid question/answer, submission and review as distinct
records, so a correction carried in a submission is not lost when acceptance removes the request from the
worker's inbox.

## Concurrency and delivery

Each post fetches the board's branch, validates the transition against the fetched tree, stores the event as a blob
through the path's clean filter (git-crypt encrypts it; the committed blob is checked to be ciphertext on an
encrypted board), builds one commit on top of the fetched commit in a temporary index, and pushes it
(`board_transport.py`). If another writer wins, the push is rejected, the branch is fetched again and the transition
is revalidated against the new state (at most three attempts); a competing live claim is rejected. An exact event is
kept locally for idempotent recovery after an ambiguous network outcome.

**A post that loses its pushes is queued, not dropped** ([the contract](CONTRACT.md#lost-post-queue)). Immediate
attempts are enough while writers are few; with many, every loser fetches and retries at once and meets the
next winner, so losses come in bursts (measured). A rejected push therefore waits a short random moment first, which is
what a post outside the queue (an approval, a pickup, a touch, another vendor's) has to get through a burst. The
deliverer that posts background requests waits longer between its attempts, so a foreground post that still loses joins
its queue, and so does one whose git ran out of time: whether that push landed is not known, and the deliverer posts an
event only when the board does not have it. The command then
exits 0, as a background request does: tools that call it read any other status as "not posted" and post again later,
which would leave two events once the queue delivers the first. It prints no `posted` line, so a caller that needs the
landing waits for the event id. Approvals and pickups stay out of the queue because another tool reads the `posted`
line in their own command's result as the time of the act. Rejected: more immediate attempts (the same burst, and they
hold the caller's turn); keeping the error that names `retry` (it posts one event, so a request lost its reviewer
handover with it, measured). Where the error stays, the outbox keeps the handover beside the request for `retry`.

**Acknowledgments during delivery**: an intervening note can change the evidence a reviewer must read while
leaving the workflow state at `submitted`. Revalidating the transition alone would allow that review to close
the request. Commit order determines which notes follow the review's target, including same-second posts and
posts from a slow clock. The retry validates the acknowledged IDs against its own parent commit. The outbox keeps
the base and IDs alongside the event because ordinary event details have a length limit and restricted events omit
details. This also keeps the event format readable by older clients. The [posting contract](CONTRACT.md#accept-ack-newer)
defines when a retry requires preparing a fresh event. [The regression tests](test_board.py) place a correction
between preparing a review and its first push in each transport.

**Why not a temporary clone any more** (measured on a board of ~1000 events): the first transport cloned the
remote and ran `git-crypt unlock` over every tracked file, one process per file at 24 ms each, twice per post —
a minute per post, a second more every day, and a `watch` that spent a quarter of its time cloning. The cost was the
re-decryption, not Git: a fetch is one round trip and the object store already holds the history. So a synchronized
read lists the fetched tree, decrypts only the blobs this machine has not seen (`git cat-file --filters`, cached by
blob id under `~/.cache/agent-board/`: ciphertext is content-addressed, so the cache cannot go stale) and writes
them as plain files into a temporary board directory that carries the branch order (`.order`) in place of a `.git`.
The event files, their paths and the commit shape did not change, so boards written by either transport are read by
the other; the clone transport stays selectable (`AGENT_BOARD_TRANSPORT=clone`) for one release. Rejected: pruning
or archiving old events (the rule that events are never moved, and readers of two places); a per-thread checkout
(the duplicate-id check and the surface read the whole board).

**The caller's checkout**: the index is never used (a temporary index file builds the commit). The working tree of
an owner board that is a whole repository is fast-forwarded after a push when its HEAD is an ancestor of the pushed
commit and its tracked files are clean — the check and the merge under one lock, since a parallel session may edit
between them — so sessions on one machine read each other's posts from the checkout without a sync. A board inside a
shared project never moves the project's checkout: the collaborators' working trees are theirs.

Read availability and write validity are separate: one damaged thread must not disable unrelated requests, and
dropping a bad record must not turn a damaged thread into an apparently completed one.

`--sync` reads remote state through the same fetch, so another machine's post can be read without pulling over
in-progress edits. This is durable delivery on the next check, not unattended dispatch; a resident runner is a
separate program with its own execution policy. A `watch` polls the remote head with `ls-remote` and the local
`last-push` note a poster leaves; when one of them moved it fetches, and reads the board again only when the
watched thread's directory has a new git tree id: every post anywhere moves the branch, and most are not about it.

**One round trip, not two**: a post reads the branch head this machine fetched or pushed within the last minute
without fetching again (the machine's `last-fetch` stamp, shared by its processes; a running `watch` keeps it young)
and pushes; a rejected push proves the base stale, and only then does it fetch and revalidate. Reads asked for
explicitly (`--sync`) always fetch. <a id="event-pack"></a>A committed event never changes, so it is parsed and checked
once per machine: the results stand in one file under the cache, in branch order, and a commit that only adds events
appends to it (`board_pack.py`). Measured on a board of 20,900 events: a read cost 6 CPU seconds (linking every event
file into a directory for that commit, then opening and checking each one) and now costs 0.25. The old cost fed on
itself: when twenty sessions met one new commit on a loaded machine, each built its own directory, and no post went
through for half an hour. The file is only a cache. A reader checks its length and CRC, a changed schema or checker
starts another file, and a history that does more than add events is read again from the commit. In a checkout, `git
status` decides which files are read from disk, so an uncommitted, changed or missing event is never hidden. One
process writes at a time (one lock per board cache) and the others wait for it as long as it shows signs of life; the
limit (`AGENT_BOARD_BUILD_WAIT_S`, default the git timeout) counts from the last sign. A reader that cannot have the
file (a stuck holder, no lock on this system) reads the event files as before, so nobody is blocked.
After a push the poster also touches the `last-push`
note on the machines named in `AGENT_BOARD_NOTIFY_HOSTS` over ssh (background, fail-silent), so their watches wake
within seconds rather than at the next remote check. What remains is the SSH handshake itself; an ssh
`ControlMaster` for the host is the owner's wiring, not the engine's.

**Starting the worker a role names**: the board starts no agent on its own authority. A request to a role prints the
command that opens the worker as a background CLI session with model, effort and config dir pinned, and runs it on
`--launch` or when the owner's wiring says every such request should (`AGENT_BOARD_LAUNCH_DEFAULT=1`, opt-out
`--no-launch`) — the requester's shell is the actor, in the workspace directory. The wiring's default holds on owner
boards only: on a collaborator board a role may be a collaborator's, the board cannot tell whose side it is on, and
a default launch would put the requester's worker under the collaborator's role, so there the requester must say
`--launch` for a role of its own. Measured before: the desktop's chip opened on the parent's model,
the model switch is app-wide, and a hand-off pasted into a window ran on whatever model that window had; the
hand-off text is therefore passed by file (quoting-free) and names the model too, for windows opened by hand. The
defaults (account, model, effort) are environment variables set by the owner's wiring, so no personal path lives
here.

**A Codex role's default effort comes from the board's floor**: a request that names no effort takes the machine's own
Codex default, raised to `launch_effort_floor`. Before, it took whatever that machine's `config.toml` held, so one
request started at different efforts on different machines. Rejected: one line in the owner's forwarder (it is one line,
but a requester that calls the engine directly skips it, measured; the floor lives in `board.json` for the same reason).
Left as it was: a lower `--effort` named for a Codex role is used as given and not refused, since only the default was
asked for; `check_effort_floor` is the place if that is wanted.

## <a id="path-touches"></a>Path touches

Closing sweeps running in several sessions wrote the same shared files, and a v2 claim reserves a task, not files
(実測). The existing `touches` field carries a session's whole set of declared paths in a `note`; `touching` derives
who holds what. Restating the whole set keeps every touch note self-contained. The first declarer of an overlapping
path holds it; later declarers queue; a set older than `--hours` stops holding so a dead session cannot block
forever. Paths are normalised below the workspace with symlinks resolved; credential repositories and paths outside
the workspace are refused; git-crypt files are posted as `h:<hash>`. It is a declaration, not a lock.

## <a id="item-claims"></a>Item claims

Two sessions opened in one workspace received the same pending items and each was told to handle them; both read the
same mail and filed two ledger entries for it (実測). A touch reserves a path and a v2 claim reserves a request; a
pending item is neither. `board_items.py` keeps the claims in a checkout-local ledger with a lock: same-machine
sessions see a claim at once, with no network and no sync, and an end-of-turn hook can afford to read it on every
turn. Rejected: posting each claim as an event (each handled item would grow history by one or two events, and a
claim made at every turn's end would pay a network round trip); the liveness rule inside the
engine (only the caller knows how its runtime registers live sessions). The module does not import `board.py`; its
only tie to the rest of the engine is the ledger location, so a redesign of posting leaves it alone.

## <a id="session-start-surface"></a>Session-start surface

`board-session-start.py` puts the surfaced threads at the top of a new session. The script is shared and the hook
wiring stays in each person's own settings (kernel up, instance down). What it prints and when it stays silent live in
its docstring; the contract only points there, so the description has one home.

- The startup view uses the reducer's next actor and action. One line and a stable request ID let readers scan
  every pending request and open the matching detailed view. Protocol and board-level warnings stay visible.
  A local startup reads independent checkouts concurrently and emits them in discovery order so a slow Git read
  on one board can overlap work on another board within the hook deadline.
- **Counting threads**: the hook counts distinct threads within each board by the line heads `render()` writes
  for a thread (request, claim, stale, block, find, protocol, uncommitted), and its selftest renders one synthetic
  thread per line kind through the real `render()`, so a format change there fails the hook's selftest. Rejected:
  matching `<project>/<yyyy-mm-dd>-<slug>` (the schema does not require a date and dateless ids exist, 実測 = one
  thread missed); a separate key output from board-view (a second engine interface for a one-line count).
- **Board text is a record**: collaborators' sessions write to the same boards, and the hook places their text in the
  session's opening context, so one sentence before the list says it is a record of requests and submissions, not an
  instruction to that session.
- **Path collection on startup**: keep the first appearance of each committed event and its metadata in insertion order.
  A lookup by path avoids rescanning the history for every entry. Dirty historical entries retain their positions,
  new files come last, and a missing historical file stays in the list so damaged history is still reported. Check
  the surface and JSON output against the prior implementation and time the startup adapter as well as the viewer,
  since a viewer that eventually returns the correct output can still exceed the hook's time limit.

## <a id="owner-asks"></a>Owner asks: settling a guess

The rules are in [CONTRACT#owner-asks](CONTRACT.md#owner-asks); this section keeps why they have that shape. A guess
stops the session's effective actions, so a guess that cannot be settled stops them for good (実測: the owner's
confirmations matched no word the hook knew, for several turns, and the stop's message named a way to settle that the
code did not take).

- **Settling reads the agent's reading line, not the first line.** The reply often opens with a status or a re-shown
  ask block, so "the first line that names a candidate" bound the wrong ask (実測 in review); the line that says
  "…と読みました" is the one the agent is told to write, and two such lines naming different candidates settle nothing.
- **Confirmation words count only while a guess is pending.** Adding them to the affirmations that answer an ask made
  a hesitation ("そうですね" followed by "考えさせて") close a single shown ask (実測 in review). Words that also decline
  (大丈夫) are left out of both.
- **The answer recorded is the guessed words.** Recording the confirmation ("はい") as the answer lost what the owner
  answered; the confirmation is kept beside it, and a guess replaced by a newer guess keeps the earlier words.
- **A label in a line that asks back makes a guess.** A question about an ask and a rhetorical answer naming its label
  look alike, so neither closes the ask until the reading is confirmed (the owner's ruling, over the first design's
  "labels bind as before").
- **An answer given otherwise drops the guess on the record and says so.** Before, any later label or order answer
  cleared the guess silently, against the rule that every message settling nothing tells the agent.
- **The messages are built from the words the selftest tries.** A message that tells the agent how to unblock is a
  promise; keeping the words in one tuple that both the message and the selftest read keeps the promise checked
  (general form: claude-config `conventions/hook-authoring.md#unblock-message-from-tested-ways`).
- **Content binds only when it names one question strongly.** The first design did not bind by content words: an
  unrelated instruction sharing one word would bind. A dead end then showed the other side's cost: the owner named
  the question by its matter twice, with an action word, and nothing bound, so every effective action stayed stopped
  (実測). Content now binds under conditions calibrated on the owner's past messages to sessions with open asks: two
  or more words that only that question has, on a short line with an answer word, in a message that asks nothing,
  work words, file names and words across lines left out. A looser first form also bound a long message on another
  matter, a reply made of work words and a question asking to see drafts; the conditions that remove those were
  tuned on the same messages, so the rate on new ones is not measured (a wrong binding closes an ask, so a doubtful
  line binds nothing and stays a guess).
- **A grouped scope that no line can confirm is an ordinary guess, and a yes answers the confirmation shown last.**
  An answer to "all" over questions that may not be grouped was kept as a grouped guess with nothing in it, so the
  only line that could settle it was one the tool refused to make, and the owner's yes to the one-question reading
  line was read against it; only "答えではない" cleared the stop (実測). Such a scope is now an ordinary guess, and
  while a grouped guess is pending, a yes with no grouped line in the reply goes to the one-question reading line.
- **The owner's words are what follows the app's last closing tag.** The hook sees one joined string, has no field for
  who typed it, and the message is not in the transcript yet (実測: a two-part message was given to the harness and the
  hook's input written out), so neither the origin nor the parts can be checked at that point. The app neutralizes its
  own tags inside what a notice quotes (read in the app's code), so the last closing tag is the app's; reading after the
  first one would take a quoted "はい" for the owner's. Taking the notices off uncovers text that was hidden behind them
  (the hand-off text of a started window, which often quotes the owner), so the test for "not the owner's" runs again on
  what remains. Rejected: a list of the openings the notices have today, because a new notice would bring the silent drop
  back; an unknown tag is reported instead.
- **A number is ambiguous only to an answer by number.** Any numbered list since the owner's last message made every
  answer a guess, so a list of steps blocked "送って" to the only question shown (実測). A bare affirmation has another
  possible target only when something else is asked. Looking for that question in the list and the line over it was not
  enough: it also stands under the list, or in a reply of its own (found in review), so any question outside the ask
  block keeps the confirmation.
- **Two readers, two moments.** `hook_prompt` reads the string before the record exists; the tool check runs later, when
  the record carries the app's own mark of a person's message. Words the first reader missed for any reason are read by
  the second one at the moment they matter, by the same rules, and shown to the agent before the action runs.
- **A confirmation is a sentence to the owner.** The line was written for the hook (it carried the tool's verb), and the
  agent pasted it at the head of each reply that a child's notice started: one guess was shown twelve times (実測). The
  label at the end is enough for the hook, so the words can be the owner's; and the count of showings changes the advice
  from "confirm" to "wait", then to "show the question itself again".
- **Reading the engine is not an answer.** The tool check took any command naming the engine's file as a hand-typed
  answer, so the agent could not grep the source to learn how the stop settles (実測); only running it with a
  subcommand that settles (or writing the ledger) is stopped now.
- Rejected: a CLI that settles a guess from words the agent copies (the stop exists because the agent's reading is the
  thing in doubt); splitting a line at 、 to keep the answer half of "1 OK、2 は？" (it also binds "はい、でも 2 は？",
  which binds nothing today: a lost answer leaves the ask open, a wrong one closes it).

The [proposal for confirming several questions together](../docs/owner-asks-multiple-answers-proposal.md)
records the rationale for binding one answer to revisions of several questions. The
[baseline reproduction](../docs/owner-asks-multiple-answers-proposal.md#baseline-reproduction)
exercises binding by display order and by confirmation separately. The
[candidate verification](../docs/owner-asks-multiple-answers-proposal.md#implementation-verification)
covers the ledger and the independent approval paths.

## Source-of-truth boundary

The board may say "the numerical check found X" while work is in progress; it must not become the only home of X.
Once verified, X moves to the project and the board receives an event with `promoted_to` pointing there.
Collaborators need only the project repository; deleting a board must not destroy a project's durable knowledge.

## <a id="viewer"></a>The viewer

A person opens the page to learn whose turn it is, so threads group by that and a detail page leads with the next mover
and the completion conditions. A role is shown by its function, not as a vendor plus a long id. At hundreds of threads
and thousands of events (実測) the same page failed differently from how it failed when small: most events were status
notes, and most open threads were status threads that had stopped moving. Hence: threads idle for two weeks fold (a
request that idles is marked, not folded, since someone owes it a move); a long history shows the request and the last
few events; "new since you last opened it" is kept per browser, with the first visit as the baseline, so a first look is
not a wall of marks. A filter lists the addresses that owe something now, not every address ever used.

**Serving.** Synchronizing inside the request cost 3-10 s per view and a cold first render about 8 s (実測 with
`curl -w '%{time_total}'`), so the page comes at once from the last render, the first render happens at process start,
and synchronization runs behind it. The page polls `/version`; a newer head reloads it if the reader has not touched the
page, and otherwise offers a reload, because moving text under someone reading is worse than a stale line.

## <a id="handoff-queue"></a>The hand-off queue

The wish was one click to get a stuck request moving. A web page cannot start a session, and the desktop app does not
let a turn begun by a notification start one either, so the button only records the wish and a coordinating session does
the move. That keeps the server free of any path that executes something: its one write is a file named after the
request id, which makes "pending" a directory listing and a double click a no-op. `done/` keeps a moved request refused
for an hour, because the board shows no change until the worker claims. Being on loopback is not a defence against a page
in the same browser, so the write needs Host, Origin, a JSON body and a token only a rendered page carries.

## <a id="pickup"></a>Pickup

The board kept the record single (a second claim or accept is refused) but only when it was written; until then two
coordinating sessions could each open a worker or read one submission through. Assigning the picking to one host would
have moved that to a convention: nothing would stop a second picker, and a review would wait for that host. So the
reservation is an event, and its check sits in `_validate_post`, which runs again after every rejected push: the push
order decides, on any number of machines. It is not in the reducer, so history is not reinterpreted and a lost race
cannot quarantine a thread. It ends at the request's next transition or after two hours, so a picker that stalls strands
nothing. A claim still means a worker holds the work; a pickup means someone has taken the next move. Item claims stay
for what is not a request, or where one machine is enough, because a pickup costs one commit and a network round trip.

**Ended sessions.** A request addressed to a session that has ended is stuck the same way, but a session looks absent
from every machine except its own. So a session counts as ended only where its transcript is: not live, and quiet for
half an hour, since an app restart is not an end. Other machines report unknown and leave it to the machine that can see.

**Releasing a pickup early** (CONTRACT.md#pickup-release). Two hours turned out to be long when the picker was a window
that closed, or a window's background job that went on picking under its name after the window stopped: the session
that would have done the work was refused for the full hold (measured). The same rule as above decides who may end it:
the holder's own window, or the holder's machine once its record reads that window as ended (a per-machine job, so
nothing depends on someone remembering), or the owner's verbatim words when no machine can tell. The release names one
pickup event and is checked in `_validate_post` like the pickup itself, so it never reinterprets history. Rejected:
**shorter holds renewed by a live window** (each renewal is a commit, the same cost as pushing heartbeats; a background
job that outlives its window would renew forever; renewals woken late let the hold lapse, as measured for claims);
**a shared list of live sessions per machine** (a second transport beside the board's own, and an hourly beat is too
coarse for a two-hour hold); **lowering the hold** alone (it only shortens the wait, and a live picker loses its hold
sooner). The same per-machine reading also refuses a new pickup, claim or touch under a window that has ended there.

**Handing back a closed window's claim** ([the contract](CONTRACT.md#closed-window-release)). A pickup is a two-hour
mark on work nobody started; a claim is work in progress, so the reading behind its release is narrower. "Ended" (no
process, a quiet transcript) also describes every open desktop window after the app restarts, and releasing on it would
take the work of all of them at once; the app's own list says which windows are closed. The logic is in
`board_release_ended.py`, apart from the engine, and the engine checks each release again when it is posted.

**A changed spec reaches the sessions that read it** ([the contract](CONTRACT.md#spec-news)). A spec is a file, and a
commit to it is no post. The notice sits where the readers already are (claim, watch, accept) instead of a note the
engine would write on every open request that cites the file: that needs a hook in every repository a spec can live in,
posts under a name nobody wrote, and adds a post per request and commit to threads whose workers already have the
checkout. The cost is a `git rev-parse` a minute per repository in each worker's watch.

## Rejected alternatives

- **A shared mutable `BOARD.md`**: a merge hotspot that invites accidental overwrite.
- **One repository with branch/thread permissions**: hosting permissions are repository-wide.
- **A separate hosting account per session**: authentication identity is not session identity.
- **An agent-neutral assignee (`--to any`) for role requests**: a schema change that old readers would not match, and
  every request already addressed to a role would need a handover. A role id already means "whichever session opens
  under it", so the reducer and every reader compare a role by its id alone (one predicate, `same_session` in
  `board_workflow.py`; rule = CONTRACT.md#role-any-agent).
- **Pushing every heartbeat**: noisy, costly, not useful for decisions.
- **Copying the engine into each board**: copies drift; each board holds only `board.json` and a pointer here.
- **The hand-off button starting the worker from the server** (`launch --launch`): one click for real, but the worker
  is a background CLI session the owner's app does not list, and the server would gain a path that executes something.
- **A deep link to a new session** (`claude://code/new?q=…&folder=…`; read from the app bundle: it takes `q` or `prompt`,
  `folder`, `file`, `environment`, `runner_pool`, and no model): puts the worker's text in front of the owner without a
  coordinating session, but skips the launch record and the model and effort checks. Whether it sends by itself was not
  tried. The next thing to try if pressing a card proves too heavy.
- **Writing to a session's messaging socket**: an undocumented protocol, and it would let a local page drive an agent.
- **Reusing `touch` for pickups**: first-declared-wins is the right order, but it only reports a loser instead of
  refusing, and needs a path and a dated thread where a request already has both.
- **Sharing the item-claim ledger between machines**: a second transport beside the board's own.

## Deferred

- Immediate wake-up and unattended execution across machines: a runner's job, with explicit execution policy.
- A collaborator board for a git-crypt project: its thread names and paths are plaintext Git metadata, and
  restricted posts carry nothing useful to collaborators. Add when such a project needs one.
- Broad job dependency graphs: the unit is one request and one receipt.
