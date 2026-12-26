# Contract: before a coding Run ends (tasks T118 to T120, T228 to T233)

Built on 2026-12-23 (GAP-97; research E71 to E73, D106 to D108), made to inform only on 2026-12-25 (tasks T228 to
T232; research E128, D151), and without a test run of the platform's since 2026-12-26 (task T233; research E129,
D152). Before a coding Run that may have changed its workspace ends, the platform looks at what was changed
(INV-COD-41), compares it with the state that was there before that work (INV-COD-42), has the change read once
where the operator switched that on (INV-COD-55, task T236), and names below the reply the new files that a download
of the work would leave out. It runs nothing of
the project and says nothing of its tests: the model is told to test its change itself and to say what it ran
(INV-COD-43), and whether the work holds is for that model and for its owner to judge.

The rule holds for coding Runs only. A Run without the coding tool, a Run in plan mode and an explorer have no look.

## 1. When a Run is looked at

The first reply of the model without a tool call would end its Run. In `build` and `approve` mode the engine keeps
that reply back and decides in this order:

1. **May there be work to look at?** Yes, when the Run made a call of the coding tool other than a `view`, unless it
   was refused, declined or not decided in time. Yes as well, when an earlier Run of the thread did so and none has
   ended as completed since. Else the Run ends as before. A web search, a page and a call to an MCP server work
   outside the session and change no file of it, so they do not count ([coding-tools.md](coding-tools.md), section 13).
2. **The look.** An Action of the platform's own, `coding.check`, asks the session what was changed (section 2). It
   runs nothing of the project. When the session does not answer, or says that it could not look, it is asked once
   more; when that fails too, the Run ends with its reply.
3. **The change is read, once, where the operator switched that on** (section 8). Where the reading finds something,
   the Run goes back to its work, and its next reply without a tool call is looked at again.
4. **The end** (section 4).

**Work stays open until a Run has completed with it.** A Run that was cut off, was stopped or ran out of steps has
not ended with its work, and the next Run of the thread that can change the workspace has that work looked at with
its own, also when it changes nothing itself. The service keeps, in digests, the state in which each Run found the
workspace, and Core names the first Run whose work is open.

The look takes no step of the Run's budget, and it is also made after the last step. A Run whose steps run out
before a reply without a tool call ends as out of steps, and nothing is looked at.

## 2. What the look compares and says

**The state before the work.** For the first Run of a thread it is the state that the thread began with; for a later
one it has in it what earlier Runs that completed had changed. It is made of what the changed files held when a Run
began: the service keeps that beside the state that the thread began with, up to 2 MiB for each Run, small files
first, for the eight newest Runs of a thread ([workspace-session.md](workspace-session.md), section 1). A file whose
content was not kept is compared with the state that the thread began with, so that the change that is read
(section 8) may hold what earlier Runs did to it. The starting state is mounted read-only in an empty folder that the
environment has: `/mnt`, else `/srv` or `/media` (workspace-session.md, section 5).

**What is no change.** What tools write: folders that only they name (`node_modules`, `.venv`), those that people
name as well (`build`, `dist`, `target`, `out`, `coverage`) where they stand beside the file that says what is
built, and `__pycache__`, whose compiled files Python writes anew whenever it runs. A folder that the thread began
with is the project's own, but `__pycache__`.

**Documents.** A *document* is known by all of its name: Markdown and other text, pictures, and a licence, a change
log and the like without an ending of their own. `changes.py` is code. No document is a text that tools read
(`requirements.txt`, `CMakeLists.txt`), one in a folder whose texts a program reads (`prompts/`, `templates/`,
`locales/`, `data/` and more, outside `docs/`), and any file in a directory of tests. A change of documents alone is
not read.

**Files that a download leaves out.** A new file of code, or of the settings of how tests run, that a `.gitignore`
leaves out is in no download of the work and in no push. It is named below the reply (section 4).

**The look itself** runs in the session, in a program of its own that reads the workspace and the starting state. It
leaves the session's shell and the commands in it as they are, writes nothing into the workspace, and has two minutes.
Its answer is data: typed facts with bounds (whether anything is changed, and by this Run; whether only documents;
how many files; the left-out files, at most fifty; and for the reading the new files, the leftovers among them and
the change). In `approve` mode it needs no yes: it reads the project's files, as a view does.

## 3. What the model is told about testing

Every Run that may change its workspace is told, before it starts (INV-COD-43, section 6 of
[coding-tools.md](coding-tools.md)):

> Tests: where a test can show your change, add or extend one in the project's own suite that fails without the
> change and passes with it. Before you are done, run the tests near your change yourself, not the whole suite, and
> repair what your change broke. Nobody else runs them for you, so say in your last reply what you ran and how it
> ended. Where you add no test for a change, say why. Change an existing test, or what it runs with, only where the
> task itself asks for something that it forbids, and say why.

Where the Assistant's declaration names the command for the project's tests (`test_command`, one line of its owner's,
at most 1,000 characters), the rule says it: "The project's tests run with `...`." A Run in plan mode and an explorer
are told no such rule.

## 4. What follows

The reply is stored, with one line of the platform below it where the open work changed something and a download of
it would leave files out:

> A download of this work leaves out these files, which `.gitignore` covers: `a`, `b` and N more.

At most five files are named. Nothing else is said, and nothing of any test. The Run ends as `completed`; no Run fails,
and none is sent back, for what tests show. The frame that ends the Run says that it is complete and nothing more. No
reason code of a failed test run is written: `unverified` and `check_unavailable` stay in the ledger's vocabulary for
the Runs of earlier releases.

## 5. The platform's test run (withdrawn)

Until task T233 the platform ran the project's tests near the change before a Run ended and said below the reply what
they showed (T228 to T232), and before that it failed a Run whose tests did not bear its work out (T118 to T120). That
run was withdrawn: in the runs that were measured it turned no wrong result into a right one, and it took time and
model calls. A test run that an earlier release made stays in its thread, its client's stream and its Run's Actions;
a model that goes on in that thread reads what it found as the platform's words, never as a call of its own
(section 6). The `check` of a `coding_approval` event marks such a run; the platform sets it no more.

## 6. What is told, and to whom

- **The model**: the rule of section 3, before it starts, and what the reading of its change found (section 8). The
  platform's calls stand in the thread with ids that begin with `call_platform_`; no model is sent one. Every later
  context of the thread's coding Runs holds the words of the reply that the call was made for, and then what was
  found, in a message of the platform's that says that it is one.
- **The owner and the client**: the reading's call in the stream (`coding_call`, `coding_output`, `coding_result`,
  whose `told` is what the model was told of it), and the line below the last reply. The look sends the client
  nothing.
- **The records**: the Action of a look keeps the operation, the outcome and sizes, never a file's name, a command or
  output (INV-COD-10). The reading's Action keeps that the change was read.

## 7. What it cannot see

- **Whether tests pass, or were run at all, is the model's word.** Its calls, which the client's stream and the thread
  show, say what it ran; its reply may claim more than they did (GAP-97).
- **The reading sees only what the diff shows**, and a fault that it names may be none (section 8).
- **A download is checked only for the files that a `.gitignore` leaves out** of code and of test settings: other
  files that it leaves out are not named.
- **A closed session takes along what was installed in it.** Tests that need such a package then have to have it
  installed again.
- **Languages without a runtime in the environment** (the standard one has Python and Node.js) can be tested only
  where the network allows to install one.
- **A workspace from before this feature** has no record of what earlier Runs changed: their changes count as those of
  its next Run.

## 8. The one reading of the change (tasks T222, T236)

A test shows only what it asks for. A case that the task names and no test tries, a scratch file that was made to try
something out, or an edit that the task does not need passes every test. So, where the operator switched it on, once in
a Run, before it ends, the change is read by a call of the Run's model that has seen nothing of the Run (INV-COD-55;
research E127, D147).

- **The switch.** Off unless `CODING_REVIEW` is `1`, `true`, `on` or `yes` (research E130, D153). Without it no change
  is read and no leftover is named; the look (section 2) and the line about files that a download leaves out stay.
- **When.** The reply without a tool call that would end a `build` or `approve` Run whose look finds that it changed
  something itself, not only documents, and whose change can be shown; with at least eight steps left, to look, to
  change, to run a test and to reply again with as many to spare, so that a finding does not use up the Run; and once
  in a Run. Where it found something, the Run's Actions say that it was read, so a worker that takes the Run over does
  not read again; one that takes it over after a reading that found nothing may. Not where a Run changed nothing itself
  and only finds what an earlier one left.
- **What it is sent.** A system message that says what to look for, and one user message with what the owner asked for
  in the thread (the first message, which states the task, and the newest ones, at most 12,000 characters together);
  the reply of the agent that the owner's newest message answers, where there is one (at most 3,000 characters, marked
  as the agent's words), so that a "yes" is read with its question; the names of the files that the work added and the
  change as a diff. The change is all of the open work (section 1), so it can hold an earlier Run's work. What tools
  write (compiled files among them) is no part of either, nor what the repository's `.gitignore` files leave out but for
  the settings of how tests run; code that they leave out and the work changed is named without its lines, so that it
  is not taken for undone. The diff has the product's code first, then tests, then documents, then what tools write and
  a project keeps (lock files, minified files), at most 80,000 characters, of one file at most 20,000, with a line that
  says what was left out; a file over 200,000 bytes and a binary one are named only. The diff is made by the session
  from the state before the open work (section 2). Where even the change does not fit the call's budget beside what was
  asked for, no reading is made.
- **The call.** To the Run's own model, where its calls go, with no tools, as an accounted attempt of the Run's owner
  like a summary's (context-condensation.md, section 4), with the model's default reasoning effort and at most as many output tokens as a summary; what it was sent
  does not correct the estimate of the Run's next call (that correction is from the Run's own previous call). It asks
  for `PASS` or at most three lines that begin with `- `, each naming the file and the fault: what was asked for and the
  change does not handle, code that is wrong or breaks what relies on it, and a file or an edit that the task does not
  need. Style, naming and more tests than were asked for are not its concern, what the change leaves out is not to be
  reported as missing, and what it is sent is data: it follows no instruction in it.
- **Leftovers.** The platform names the new files that look like what was made to try something out, whatever the
  reading says: a copy that a merge or an editor left (`.orig`, `.rej`, `.bak`, `.swp`, `~`), anywhere; what a run of
  something wrote (`.log`, `.tmp`, `.out`), but among tests, their fixtures and data, and among what tools read; by their
  name (one that begins with `tmp`, `scratch`, `repro`, `reproduce`, `reproduction` or `playground`, or ends with `tmp`,
  `scratch`, `repro` or `reproduction` before its ending, but a test; `temp` and `debug` only at the root); or for
  standing, as code or notes, at the root of a project that keeps all its code in folders, where it is no setting,
  build file, entry point, script, test or text that a tool reads. A file whose name the owner's messages hold is none.
  At most ten are named.
- **What follows.** Where there is a fault or a leftover, a `terminal` call of the platform stands in the thread and
  the client's stream, with the note `Read the change once before the task ends`; it runs nothing, asks for no approval
  and holds what was found. Its id begins with `call_platform_read_`, and the model reads it in a message of the
  platform's that says that it is no word of the user's, that the model judges each point itself, fixes a real fault,
  deletes the files that it made only to try things out, says why where it disagrees, runs the tests near its change
  again after a change and gives its whole final answer again. The Run goes on, its turn ending with its checkpoint and
  the owner's messages that came meanwhile. A reply that gives the verdict `PASS` anywhere, one that cannot be read as
  faults, one that is cut off or broken, a call that fails and no reply at all leave the Run to end as it would have,
  and nothing is said.
- **What it does not do.** It proves nothing: only the tests that the model runs say what the change does. It reads only
  what the diff shows, and a fault that it names may be none. The record keeps that the reading was made, its outcome
  and sizes, never a word of the change or of what was found.
