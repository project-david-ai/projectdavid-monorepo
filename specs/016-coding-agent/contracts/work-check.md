# Contract: the check before a coding Run may end (tasks T118 to T120)

Built on 2026-12-23 (GAP-97; research E71 to E73, D106 to D108). A coding Run that may have changed its
workspace ends as completed only after the platform itself has run the project's own tests on the work
(INV-COD-41), has held them against the state that the thread began with (INV-COD-42), and has seen a test
of the work itself or a reason for having none (INV-COD-43). Work that an earlier Run of the thread left
without such a check is the next one's to prove. The model's words decide nothing: it does not
name the command, does not run the check and does not report its result. A model that does not come to an end
is told what is missing while it has steps left for it.

The rule holds for coding Runs only. A Run without the coding tool, a Run in plan mode and an explorer
have no check.

## 1. When a Run is checked

The first reply of the model without a tool call would end its Run. In `build` and `approve` mode the
engine keeps that reply back and decides in this order:

1. **May there be work that no check has passed?** Yes, when the Run did more than view files. Its Actions
   say it: a call of the coding tool other than a `view`, unless it was refused, declined or not decided in
   time. Yes as well, when an earlier Run of the thread did so and none has ended as completed since. Else
   the Run ends as before. A web search, a page and a call to an MCP server work outside the session and
   change no file of it, so they do not count ([coding-tools.md](coding-tools.md), section 13).
2. **What is there to check?** An Action of the platform's own, `coding.check`, asks the session what was
   changed and which commands run the project's tests. It runs nothing of the project. When nothing
   changed, the Run ends as before. When only documents changed, it ends as before too, with a line that says
   so. When the session does not answer, it is asked once more, and the Run then ends as not verified.

   A *document* is known by all of its name, for what counts as one is tested by nobody: Markdown and other
   text, pictures, and a licence, a change log and the like without an ending of their own. `changes.py` is
   code. No document is a text that tools read (`requirements.txt`, `CMakeLists.txt`), one in a folder whose
   texts a program reads (`prompts/`, `templates/`, `locales/`, `data/` and more, outside `docs/`), and any file
   in a directory of tests. What tools write is *no change*: folders that only they name (`node_modules`,
   `.venv`), and those that people name as well (`build`, `dist`, `target`, `out`, `coverage`) where they stand
   beside the file that says what is built. A folder that the thread began with is the project's own, but
   `__pycache__`: Python writes its compiled files anew whenever it runs, so they are no change wherever they came from.
3. **The change is read, once.** Before the tests, and once in a Run, the change that the Run made is read by a
   call of the Run's model that has seen nothing of the Run (section 8). Where that finds something, the Run goes
   back to its work and the tests run at its next reply without a tool call.
4. **The tests.** A `terminal` call of the platform runs them (section 3). It stands in the thread and in the
   client's stream like any other call, with a note that says what it is for, and its Action has the operation
   `check`.

**Work stays open until a check has passed it**, whichever Run made it. A Run that ended as completed has
passed the check of all that was there. One that was cut off, was stopped or ended as not verified has not,
and the next Run that can change the workspace answers for that work and for its own. The service keeps, in
digests, the state in which each Run found the workspace, and Core names the first Run whose work is open: what
differs from the state that this one found is to be proved. So what a check has passed is not proved again.
Where the service has no record of that state, the whole difference to the state that the thread began with is to
be proved.

**The starting state** that the tests are held against is the one before the open work. For the first Run of a
thread it is the state that the thread began with; for a later one it has in it what earlier Runs had changed and a
check has passed. It is made by giving the files of the open work what they held before it. For that the service
keeps, beside the state that the thread began with, what the changed files held when a Run began: up to 2 MiB for
each Run, small files first, and for the eight newest Runs of a thread ([workspace-session.md](workspace-session.md),
section 1).

So a file that a later Run sets back to what it was at the thread's beginning is changed work like any other, a
test that an earlier Run had made to pass and that fails again is a new failure, and a test that an earlier Run
wrote runs in the version in which that Run left it.

Where the open work changed such a file and its content was not kept, the state that the thread began with stands
in for the whole, and the result says so. On that one every test fails that an earlier Run wrote or made to pass.
So a test that the project had shows nothing there, and the Run goes back to its model for a test of the change or
a reason; a new test counts when it fails there, and a failure does not when it fails there too.

**A Run that changed nothing itself**, and finds such work, is checked like any other: its `completed` would be
read as a word about that work. But its owner may only have asked a question. So it is sent back once and not
five times, its model is told to go on with the work only if the user wants it finished, and the line below the
reply says that the work is an earlier one's. From the first change of its own on, it has all the tries.

**A result stands until something is done.** After a check whose tests did not bear the work out, nothing but a
call that can do something, a reason in the reply (section 5) or another command of the owner's can change what
they show. Without one they do not run again: the call says that the last result stands, asks nobody for
approval and counts as a try. That holds from one Run to the next too. A check that did not get to a result, or
under which files changed, is made again.

**What has passed is not tested again while it is the same.** The session gives a state of the work a name: a
digest of what is changed, of what it is compared with, of the files that the repository ignores (their sizes and
times), of which files may be run, and of the packages that are installed in the workspace, as their installers note
them down (caches and what else tools write are left out). The Action of a check that has
passed keeps that name. When a reply comes and the work still has it, no test runs again, whatever was called in
between, and the Run completes with what that check had shown. The next Run of the thread does the same: a Run
whose steps were used up after a check that passed has failed, and its work has not. Another command of the
owner's begins anew. A sandbox service of an older release gives no name, and then the tests run again. A pass of
which the result says that only a part of the tests ran stands as well: in the same time the same tests would get no
further, and what did not run is told with each reply that stands on it.

**The check comes in time.** A model that never says that it is done would have its work looked at by nobody, and
one that says so with its last step could put nothing right. So the platform checks the work of its own accord,
once, when the last quarter of a Run's steps begins: behind the results of that turn, as a call like that of any
other check. The model reads what is missing and that it should reply once that is put right, or that the check
has passed and that it may reply now. No reply has asked for this check, so it takes none of the five tries, also
where its owner says no to it or it ends with no result.
Where the Run has changed nothing itself by then, or only documents, it is made behind the next calls that show a
change of a file. It is left out where its answer would be of no use: in a Run of fewer than eight steps and in
one whose work was checked before.

A Run whose steps run out before anything showed that its work is right ends as out of steps, and below it the
platform says so: that the last check of its work did not pass, or that the finished work was never checked. The
last words of its model may claim more. Nothing is said where the Run changed nothing, or where the last check
passed and nothing was done since.

The check takes no step of the Run's budget, and it is also made after the last step. A turn whose check did
not pass ends like every turn with a call: with its checkpoint, and with the owner's messages that came
meanwhile (section 8 of [coding-tools.md](coding-tools.md)). Those that arrive during a check that passes are
told as `left`.

## 2. Which command runs the tests

The first of these that gives a command counts:

1. `test_command` of the Assistant's declaration: one line of its owner's.
2. What the project declares, read from its files in the state before the work that is to be proved (section 1),
   so what an earlier Run of the thread set up and a check has passed is the project's own:

   | In each directory, at most three levels deep | Command |
   |---|---|
   | `pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini`, `conftest.py`, or pytest's part of `pyproject.toml`, `tox.ini` or `setup.cfg` | `python -m pytest`; for a `conftest.py` in a folder of tests from beside that folder |
   | `runtests.py`, `tests/runtests.py`, `manage.py` | that program, or `manage.py test` |
   | the `test` script in `package.json` | `npm test`, or the package manager whose lock file is there |
   | `vitest`, `jest` or `mocha` among the packages, without a script | `npx --no-install` with it |
   | `go.mod`, `Cargo.toml`, `pom.xml`, `build.gradle`, `.rspec`, `phpunit.xml`, `mix.exs` | the language's own command |

3. When no directory declares one: the first known test command that stands in `AGENTS.md`, `CLAUDE.md`,
   `tox.ini`, a CI file, `CONTRIBUTING` or the `README`, then a `test` or `check` target of a `Makefile`.
   These are texts of the repository and therefore not trusted: a line counts only when the whole of it is a
   known test command without any other syntax of the shell.
4. Test files that pytest or Node's own runner finds by itself.
5. The same search in the present state of the workspace. A command that only the Run itself declared is
   told as such.

A command whose tests the work took away, with or without their folder, is not run as the work leaves it: there
is nothing left that it could run. Tests that the work names otherwise, by the naming rule that it gives the
command, are not taken away. jest, vitest, mocha and ava name their tests by settings that are not read: their
command is run as long as it has its folder, and says itself whether it has tests. A removal is a change of the
tests (section 3), which needs the reason. Their earlier version still runs on the new code, and the check is
one in part. Where no command that runs shows a test that ran, the check does not pass, whatever the reply says:
nothing has looked at the work.

A project may have several commands. All that hold a file that the Run changed run, up to fifty; of the others as
many as make twelve in all, and the reply says how many did not run. First run those of the languages that the
Run changed. Where pytest is not installed, Python's own runner takes its place. It runs only tests of
`unittest.TestCase`, in files that its search finds, so what it left out is told: every test file from before
the work, and every one of the Run's own, of which it did not run every test is named, and the check is one in
part. A file is one of these when no test of it was seen to run on the work, also not by name, although all tests
ran, or when it holds a test that only pytest takes, a function of the module or a class that stands on no other.
Nor can a file show the change of which nothing ran on the work: one that Python's own runner cannot load with the
starting code is for that no test that fails without the change. For this the runner is asked to name each test
that it runs (`-v`). Where nothing ran of a project that had no test before the work, the model is told that its
tests run here as `unittest.TestCase` classes. Where it ran none of the
test files that were there before the work, the command has shown none of the project's tests, and where that is
all that keeps the Run from completing, the Run ends at once: installing pytest is for the project's owner,
and further tries of the model would be paid for nothing (GAP-141).

**Which files hold tests** is a matter of the runner. The usual names count for all of them (`test_*.py`,
`*.test.js`, `*_test.go` and so on), and beside them those that a project's runner takes: every script below
`test/` for mocha, ava, Node's own runner and one that names its files in its settings, `test-*.js` for Node's
own, `test*.py` for Python's own, and what `python_files` says for pytest. What usually stands beside tests there
(`fixtures/`, `helpers/`, `support/`, `setup.js`) holds none. A pattern as wide as `*.py` or `test*.py` takes code
by its name as well: a file that only such a pattern takes is one of tests when it declares one, a test function or
class, or a doctest, as it is or as it was. A new test that no command of the project runs is told to the model as
such, with the names.

A new file of code, or of the tests' settings, that a `.gitignore` leaves out runs with the tests and is in no
download and no push. Such files are named to the owner, right after the reasons of the reply.

## 3. What runs

Every stage runs inside the session's sandbox, with the rights of the model's own commands, with the variables
that its shell has set up, and in a view of the workspace of its own: an overlay in namespaces of its own.
What the tests write is gone with the stage. The starting state is mounted read-only in an empty folder that
the environment has: `/mnt`, else `/srv` or `/media` (workspace-session.md, section 5).

| Stage | What it settles |
|---|---|
| the tests that the Run wrote or changed, first and by themselves | they pass on the work |
| the tests near the change: those whose name or imports point at a changed file | new failures are found early, and the whole suite then waits |
| the Run's own tests on the code of the starting state | one that shows the change was seen to pass on the work and fails there |
| the earlier version of tests that the Run changed or removed, on the new code, with what they ran with | what they guarded still holds |
| all tests as they were before the work, on the new code, where the Run changed more of them than the stage before this one can ask for | what they guarded still holds |
| **all tests of every command** | nothing that did not fail before fails now |
| tests that failed, on the starting state: these and no others, where the runner is pytest | what failed there too does not count |
| new failures by themselves, up to two times | what then passes comes and goes: it is told and does not count |
| what still fails, by itself on the starting state, up to two times | one that fails there as well, now and then or always, is not the change's |
| when the Run wrote no test: the project's tests near the change, on the starting state | one that fails there each time and passes now shows the change |

The whole suites come last and only when nothing is left that the model has to do first.

**What the tests run with is a part of them.** A test can be kept from failing without a word in its file: by
settings that leave it out, by the value in the file that it compares with, by the line of a `Makefile` that starts
it. So the Run is held to the earlier version of all this, until its reply says why it had to change:

- the settings of the runner: `pytest.toml`, `pytest.ini`, `conftest.py`, the part for the tests in `pyproject.toml`, `setup.cfg`,
  `tox.ini`, `package.json` (its scripts with `test` in front, its fields for `jest`, `mocha`, `vitest` and `ava`)
  and `vite.config`, the files of `jest`, `vitest`, `mocha`, `karma` and `playwright`, `phpunit.xml`, `.rspec`, the
  rules for `test` and `check` in a `Makefile` that runs the tests, with the rules that they need and make, the
  scripts that a test script of a `package.json` starts, and a script that the command starts and whose
  name says that it is for tests. New ones count like changed ones, also those that the repository ignores:
  before the work the project had none;
- what stands beside the tests: their data, helpers and snapshots, in a folder with a name for tests that holds
  some, and in `testdata`, `__snapshots__`, `__fixtures__` and `__mocks__`. A folder of such a name that holds no
  test is the product's own code;
- the tests of a command that runs no single files.

A test that failed before the work and that the change of it, or of what it runs with, lets pass or keeps from
running needs the reason too: it would else be the one change of a test that costs nothing. Its earlier version
is asked once more before it counts, for a test can fail by chance, also where the change is one of its setup.
Only a test that is then seen to pass is let go, and this second look has the time of the whole suites.

Where the Run changed or removed any of these, all tests of the command run twice on the new code: as they were before
the work, without the Run's own, and then as the work leaves them. The first says that nothing is broken which the
project's tests guarded. The second says that they all still run in what the Run made of them: a new `conftest.py`
can break tests that nobody touched. With the reason in the reply the first is left out. A test of the Run's own is
tried on the starting state with the settings that the Run gave it, so that it fails there because of the code; where
the settings are all that changed, they are what it is to show.

All tests run. What a command says to stop at a failure is not taken: pytest's `-x`, `--maxfail` and `--stepwise`,
`-f` of unittest and of Django's runners and `-failfast` of Go's, also where `make` or a script starts pytest; cargo
is given `--no-fail-fast`. A failure that was there before would otherwise keep a new one behind it from being seen.
A pytest that the command starts itself gets the platform's plugin for that. A command that sets `PYTHONPATH` in
its own words has the plugin on it too; one that sets it inside a `Makefile` or a script cannot import the plugin,
and then runs without it: what a settings file says about stopping is still not taken. Where
such a run stops at a failure all the same, the check does not pass: what stands behind that failure did not run.
Where the run on the starting state stopped so, that state is run once more, with its tests as they were and run as
the work has them run, and a test that is seen to pass there is no old failure; nothing else is taken from that look.
A stop in the tests as they were before the work is none of the work's: the check then says that it saw only part.
Without the plugin too, one module that cannot be loaded keeps no other from running.

Times: the whole suites have `CODING_CHECK_SECONDS` together (600 as a default), the other stages 300 seconds
together, and up to 240 more for the failures of a whole suite, whose comparison with the starting state may also
take what the suites have left of their time. Where the tests that the Run wrote or changed, or those near the
change, have run, one run of a whole suite gets 120 seconds at most: a long suite is not waited for to its end. A
command whose tests cannot be chosen by file runs only as a whole and keeps all the time. A suite that runs out of
its time is judged by what ran, and the result says so. Where pytest runs them, the whole suites print no details
of what fails, and neither does a run on the starting state: with thousands of old failures these take longer than
the tests. A failure that is new is looked at again by itself, and that run prints them. Everything ends before the
service gives the check up. The session's own limits (memory, processor time, lifetime) hold as for any command.
When the tests bring the session to its limit of memory or of disk, the next check leaves the whole suites out and
says so. A session that ended for another reason, or an answer of the sandbox that never came, says nothing of the
tests: the next check asks for all of them.

**What was not seen is no evidence**, neither for the work nor against it:

- A new test shows the change only when it was seen to pass on the work and to fail on the starting state. One
  that could not run, or that fails with and without the change, shows nothing, and the Run goes back to its
  model. Only the time is an excuse: a new test that did not get to its end on the starting state is told as
  one of which nobody knows.
- Some runners name a failed test by its title alone, which two tests can share. Where more fail than on the
  starting state and every name of them failed there, the one more is new.
- A test module that could not be loaded ran none of its tests, also where it could not be before the work. It is
  named, and the check is one in part.
- A failure is new when the same test was seen not to fail on the starting state, or when the Run wrote it. One
  of which nobody saw that is told and held against nobody.
- What fails is excused by a second run only when it was seen to pass there.
- A test runner can break off as a whole because of one file: for a database that is not there, for a
  `conftest.py` that does not load. The files of a stage then run in parts, so that the others are seen, and a
  file for which it breaks off alone counts as a test that fails. When it does so without the change too, that is
  told. A whole suite whose runner dies on its way is told as one of which the rest did not run, and it is a new
  failure when it came to its end on the starting state.
- An exit code of 0 is no test. The known runners always say how many tests ran, and so does a command of any
  other kind whose text names one of them. One that ends well without that number was stopped before it could: it
  has shown nothing, and where it did so only with the change, that is a new failure. pytest is asked for more: a
  part of the program in it says that it came to its end by itself, and was not told to stop. Only a command of
  which nobody knows the runner, or for whose runner the project has named a reporter without totals or sends
  what it prints into a file, is taken at
  its word, when the project had it before the Run or its owner named it, and the result says that it did not say
  how many tests ran. When the Run changed what the command does, the one before it has to have ended well too.

**One and the same choice of tests.** What a test shows can hang on chance, and on the tests that run before it:
some fail whenever they are the first to run. So a failure is the change's only when one choice of tests fails with
the change and passes without it, and each side is asked again before it counts. A test that passes by itself on the
work, or that fails by itself on the starting state only now and then, is told as one that comes and goes. Where it
always fails there by itself, only the choice in which it had passed can tell: that choice runs once more with the
change, and the test counts when it fails there too. A look that took longer than 30 seconds is not repeated. Where
the runner names a file, a class or a folder that failed as a whole, all tests that it holds are asked for.

A command that runs no single files (a `Makefile`, a script) is judged by the names and the numbers that the runner
behind it prints, those of pytest too. Its new tests run with it on the starting state, also beside old failures:
one that shows the change is named there and not on the work, or, where no test is named, there are more failures.

**The session's memory.** The service ends a session that holds more memory than it may, and what was installed in it
is gone. The program therefore counts what the session holds while the tests run, and stops them when they have taken
three quarters of what was free. Then they run in parts: by files, or by folders for the runners that name modules.
Each part has at most half as many as the one that was too much. A file that needs too much alone counts as a test that
fails, and is held against the starting state like any other. A command that cannot run single files is judged by what
it showed until then, and the result says why the rest did not run. A runner that starts one worker for each processor
gets as many as the session has.

Commands that the model left running, in the terminal or in the background (section 3 of
[coding-tools.md](coding-tools.md)), run on beside the tests. One that still runs in the terminal goes on in the
background, as it does for the model's next command. They may serve the tests, as a database does, and they
share the session's limits with them. Their end is told with the model's next call, as always. One that writes
into the workspace meanwhile makes the result worthless: the model is told to stop it or to wait for it.

## 4. What follows

| Found | What the Run ends with when it is never put right (`last_error`) |
|---|---|
| a test fails now that does not on the starting state, whoever wrote it | `Not verified: tests of the project fail that did not fail before this task.` |
| no test was added or changed, or none of them was seen to fail without the change and to pass with it, no test that the project had did so either, and the reply gives no reason | `Not verified: no test shows the change, and the reply does not say why.` |
| the earlier version of a changed or removed test fails, or the work took away every test of a command, and the reply gives no reason | `Not verified: tests that this task changed fail in their earlier version, and the reply does not say why.` |
| the project declares no command, and the Run declared none | `Not verified: no way to run tests was found in this project.` |
| the command does not start, none showed a test that ran, or a run stopped at a failure with tests behind it that did not run | `Not verified: the project's tests could not be run.` |
| files changed under the tests | `Not verified: files changed while the project's tests ran.` |
| the session ended | `Not verified: the coding session ended while the project's tests ran.` |
| the owner did not approve the run of the tests (approve mode) | `Not verified: the run of the project's tests was not approved.` |
| the sandbox cannot run the check, or nobody heard what it found | `Not verified: the platform could not run the project's tests in this session.` |

- **It passes.** The reply is stored with one line of the platform below it, and the Run completes:
  what ran, how many tests passed, and everything that the owner should know (the list in section 6). Its first
  words say how much the check saw, and so does `checked` in the frame that ends the Run; the check's record keeps
  it too where it is not `all`:

  | First words | `checked` | When |
  |---|---|---|
  | `Checked by the platform:` | `all` | every command that had tests to run ran all of them and counted them |
  | `Checked in part by the platform:` | `part` | the time or the memory ran out, only the tests near the change ran, a command was left out, the work took away the tests of a command, a test module could not be loaded, the tests as they were before the work did not run to their end, a failure could not be judged, Python's own runner in pytest's place did not run every test of a file, or one command counted no test beside others that did |
  | `Run by the platform:` | `uncounted` | the command ended well and said of no test that it ran (section 3) |
  | `Checked by the platform:` | `documentation` | only documentation changed, so no tests were run |
- **It does not pass.** The model reads what was found as the answer of the check: each fact with what it can
  do about it, the output of the new failures (at most 20,000 characters), and which try this was. It goes
  on, at most five times and within the Run's steps, or once when the Run changed nothing itself (section 1).
  Then the Run ends as `failed` with the text of the first
  fact; its last reply is stored with a line that begins with `Not verified by the platform:`.
- **A refusal** goes back to the model like work that does not pass. **A sandbox that cannot run the check, and an
  answer that was only lost**, are faults of the platform's: the tests are run once more, after five seconds and in
  approve mode with another yes of the owner's, and the model is not asked and no try is taken. Where that fails too
  the Run ends at once: nothing that the model could do would change it.

**The model reads it as the platform's word.** The call stands in the thread, in the client's stream and among
the Run's Actions like any other, and its id begins with `call_platform_`. No model is sent it: every later
context of the thread's coding Runs holds the words of the reply that the check was made for, and then what it
found, in a message of the platform's that says that it is one and that the model need not run all tests. A call
that stood as the model's own would be written again, and all tests would run once more instead of the Run
ending (GAP-142).

The status is `failed` because the Run model has no other for work that ended without its proof. The reason
code of the ledger's `agent_run_failed` is `unverified`, so that these Runs can be told from others, and
`check_unavailable` where the platform itself could not run the tests, which says nothing of the work.

A check that was cut short (a lost worker, a session that ended) is no result, and it counts as one try, unless
no reply had asked for it. A
worker that takes the Run over reads the tries from the Run's Actions and goes on counting.

## 5. The two reasons

A test cannot decide everything. The last reply may give a reason in a line of its own:

- `No new test: <why>` when no test can show the change, such as a pure change of structure;
- `Changed tests: <why>` when the task itself asks for something that an earlier test forbids, for a change of
  what the tests run with, or for the removal of a command's tests (section 3).

A reason needs at least eight letters or digits, in any language, beside the names of files and what stands between
backticks: a list of the changed files is none. It excuses only what it names, never a test
that fails in its present version, and it stands below the reply for the owner to judge.

## 6. What is told, and to whom

- **The model**, before it starts, in every Run that may change its workspace: the rule, the owner's command,
  and the two lines (section 2 of [coding-tools.md](coding-tools.md)). When the check had to open a session,
  because the last one had ended, its answer says that this is a new one, as a call's answer would.
- **The owner and the client**: the call with the commands in its stream (`coding_call`, `coding_output` with
  the progress, `coding_result` with exit code 0 when the check passed and 1 when it did not), and the line
  below the last reply. Where the reply gave the reason why tests had to change, those changes are told before all
  else, for the owner may not agree. The line says openly when only a part of the tests ran, and whether the time, the memory or
  the runner itself kept the others from it; when a suite ran in parts; which tests failed before or only once; which fail while the time was up before anybody saw whether they did before; that the Run itself
  declared the command; what it changed of what the tests run with, and how they did with that as it was before;
  which tests it removed; which files a download of the work leaves out; which command's tests are all gone; which earlier tests fail, for the reason in the reply, and of which the time did not show
  it; that no new test shows the change; that what earlier Runs had changed was
  not kept, so that the state of the thread's beginning stood in; and which installed packages were changed in the
  session.
- **The owner too**, since tasks T170: what the model is told of each check, in the `told` of its `coding_result`,
  without the command's output, which the stream has already. It is the text of the check's answer in the thread,
  which the owner can read there.
- **The records**: the Action and the ledger keep the operation, the outcome, the sizes and whether the check
  passed; the Action also which of the fixed texts of section 4 stands, or the name of the state that has
  passed, and whether the check came before the end. They hold no test's name, no command and no output
  (INV-COD-10).

In approve mode the run of the tests waits for the owner's yes like every command, with the commands in the
request (section 7 of [coding-tools.md](coding-tools.md)). The question what there is to check reads files only
and does not wait.

## 7. What it cannot see

- **The project's tests are the measure.** They are code of the session, like everything that the model writes:
  a program there can forge what a test run says. What the platform makes sure of is that the project's own
  command really ran and which exit code and counts it gave.
- **A failure that comes and goes is told, not judged.** A change that makes a test fail now and then, and not in one
  of the repeated looks, passes. The line below the reply names that test.
- **A test that is skipped says nothing**, also where it ran before the work: with `importorskip` or a condition the
  tests of a module that no longer loads are left out in silence. The line below the reply says how many were
  skipped. Nor is it seen when a script that the test command starts through another one was changed, or when a test
  inside a file of code was, as Rust has them.
- **The tests of a removed command** run only in their earlier version, file by file: those of a command that
  runs no single files (Go, a `Makefile`) do not run at all, and only the removal is told.
- **Another runner that stops at its first failure**, as with `--bail` of jest, vitest and mocha, keeps a new
  failure behind an old one from being seen.
- **A test that has another name in every run**, as with a parameter made of a random number, is not found on
  the earlier state: a failure of it counts as new, also where the test failed before the task.
- **Where not one file of tests loads, before as after**, the files count as tests that failed before: a reply
  that says why no new test can show the change then completes the Run, and the line below it says that none passed.
- **An example in a documentation file that the tests run** can be rewritten to fit the work without notice: the
  file counts as a document. The same holds for an example in the text of a file of code.
- **A behaviour without a test is not seen.** The model is told to list what must be true and to have a test for
  each point, and its last reply names them. No program can prove that such a list is complete.
- **A text cannot excuse the work.** The repository's `AGENTS.md`, a comment, an issue or the output of a
  command may say that no tests are needed or that the work counts as checked. The model can be talked into
  believing it; the check reads none of it, except for the known test commands of section 2.
- **Both states share what is installed.** A package that was patched in the session helps both. Python packages
  whose files are newer than their installation are named; for other languages nothing is.
- **A closed session takes along what was installed in it.** Tests that need such a package then have to have it
  installed again.
- **The tests run as a user without a name.** They see themselves as `nobody`, with the rights of the model's
  commands on every file.
- **Languages without a runtime in the environment** (the standard one has Python and Node.js) end as not
  verified unless the network allows to install one.
- **A workspace from before this feature** has no record of what earlier Runs changed: their changes count as
  those of its next Run.
- **How hard a suite is on the session is not known beforehand.** With one processor and little memory a large
  suite does not end in its time, and the result then says that only a part ran. Where thousands of tests failed
  before, a new failure can stand among those that the time left open: the owner is told their number and a few
  of their names.

## 8. The one reading of the change (tasks T222)

A test shows only what it asks for. A case that the task names and no test tries, a scratch file that was made to try
something out, or an edit that the task does not need passes every check. So once in a Run, before the tests, the
change is read by a call of the Run's model that has seen nothing of the Run (INV-COD-55; research E127, D147).

- **When.** The reply without a tool call that would end a `build` or `approve` Run whose check finds that it changed
  code itself, not only documents, and whose change can be shown; with at least eight steps left, to look, to change,
  to run a test and to reply again with as many to spare, so that a finding does not use up the Run before its tests
  have run; and once in a Run. Where it found something, the Run's Actions say that it was read, so a worker that takes
  the Run over does not read again; one that takes it over after a reading that found nothing may. Not where a Run
  changed nothing itself and only finds what an earlier one left, and not in the check that the platform makes of its
  own accord when the last quarter of the steps begins (section 1). `CODING_REVIEW` set to `0`, `false`, `off` or `no`
  switches it off, the naming of leftovers included.
- **What it is sent.** A system message that says what to look for, and one user message with what the owner asked for
  in the thread (the first message, which states the task, and the newest ones, at most 12,000 characters together);
  the reply of the agent that the owner's newest message answers, where there is one (at most 3,000 characters, marked
  as the agent's words), so that a "yes" is read with its question; the names of the files that the work added and the
  change as a diff. The change is everything that the check still has to prove, so it can hold an earlier Run's work
  that no tests have proven yet. What tools write (compiled files among them) is no part of either, nor what the
  repository's `.gitignore` files leave out but for the settings of how tests run; code that they leave out and the work
  changed is named without its lines, so that it is not taken for undone. The diff has the product's code first, then
  tests, then documents, then what tools write and a project keeps (lock files, minified files), at most 80,000
  characters, of one file at most 20,000, with a line that says what was left out; a file over 200,000 bytes and a
  binary one are named only. The diff is made by the session from the state that the Run began with (section 1). Where
  even the change does not fit the call's budget beside what was asked for, no reading is made.
- **The call.** To the Run's own model, where its calls go, with no tools, as an accounted attempt of the Run's owner
  like a summary's (context-condensation.md, section 4), at most as many output tokens as a summary; what it was sent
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
  deletes the files that it made only to try things out, says why where it disagrees, and gives its whole final answer
  again, with its `No new test:` and `Changed tests:` lines if it had any, which the check reads in the reply that ends
  the Run. The Run goes on, its turn ending with its checkpoint and the owner's messages that came meanwhile. A reply
  that gives the verdict `PASS` anywhere, one that cannot be read as faults, one that is cut off or broken, a call that
  fails and no reply at all leave the Run to its tests, and nothing is said.
- **What it does not do.** It takes none of the check's tries and it proves nothing: only the tests end a Run that
  changed code as completed. It reads only what the diff shows, and a fault that it names may be none. The record
  keeps that the reading was made, its outcome and sizes, never a word of the change or of what was found.
