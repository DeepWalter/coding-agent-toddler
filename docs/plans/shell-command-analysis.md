# Shell Command Analysis with tree-sitter-bash

## Context

`toddler/tools/builtin/shell.py` currently uses `shlex.shlex` to split a
command into segments and scan its operands.  `_scan_command` returns
unresolved paths, and `Shell.get_scope_paths` always prepends `cwd`:

```python
return [cwd, *paths]
```

That conservative fallback is useful when analysis is incomplete, but
currently it applies even when the command's complete target set is known.
It also makes every mutating shell call reserve its whole cwd subtree in
the mutation lock table, so `rm a.txt` and `rm b.txt` in the same directory
cannot overlap.  For a complete parse, permission must be determined solely
by resolved touched paths: `rm /path/to/project/file` with
`working_dir=/tmp` touches only `/path/to/project/file` (`WORKSPACE`), not
`/tmp`.  Cwd is added only as a fallback guard when the parse is
incomplete.

The desired model is:

1. Parse the whole command structurally instead of with `shlex`.
2. Resolve every known path against the command's working directory.
3. If the analysis can prove those are the **only** files the command
   touches, return only those canonical paths.
4. If the analysis cannot prove completeness, include the resolved cwd in
   the conservative path set.

`shlex` cannot provide the syntax needed for this: it loses quoting and
expansion information, has no command/redirect AST, and cannot structure
pipelines, substitutions, heredocs, subshells, or compound commands.  Use
`tree-sitter` + `tree-sitter-bash` for the parse; command semantics still
come from a small, explicit analyzer table.

## Goals

- Replace `shlex` parsing in `shell.py` with a tree-sitter-bash AST.
- Produce a single `ShellAnalysis` used by permission, reach, and lock
  analysis so they cannot disagree.
- Resolve known paths once against the command's cwd (including symlink and
  `..` canonicalization).
- Distinguish complete, bounded analysis from incomplete/opaque analysis.
- Apply one completeness rule to permission and lock paths:
  - complete analysis → permission and locks use only canonical resolved
    paths of what the command touches;
  - incomplete analysis → add resolved cwd as a fallback guard (and keep
    unresolved/glob evidence for permission classification).
  - `working_dir=/tmp` alone does not force `EXTERNAL` when a complete
    command touches only workspace paths; commands that implicitly touch
    cwd (for example `ls` with no operands) include cwd as a resolved path
    and still classify `EXTERNAL`.
- Restricted paths inside or outside cwd are still detected.
- Dynamic expansions still ask rather than assuming workspace.
- Preserve the public `classify_command` / `Shell` behavior unless a
  deliberate, tested improvement changes it.

## Non-goals

- Executing or evaluating shell code to discover writes.
- Proving arbitrary shell scripts/interpreters (`python x.py`, `make`,
  `sh -c`, etc.) bounded.
- Resolving globs, variables, command substitutions, or brace expansions
  before execution; those remain incomplete/conservative.
- Cross-process locking or sandboxing.
- Parsing shell syntax differently from `/bin/sh` execution; a grammar
  mismatch must fall back to incomplete, not assume the parser validates
  the command.

## Design

### 1. Parser and package dependencies

Add to `pyproject.toml` dependencies:

- `tree-sitter`
- `tree-sitter-bash`

Pin a compatible pair (verified in the venv with tree-sitter 0.25.2 and
tree-sitter-bash 0.25.1; use a narrow range matching the pair we lock in
the project).  Confirm wheels install for Python 3.11/3.12 on the target
platforms.  Import the grammar as `tree_sitter_bash`, construct a
`Language` once at module import, and parse command bytes with a
`Parser`:

```python
from tree_sitter import Language, Parser
import tree_sitter_bash

_LANGUAGE = Language(tree_sitter_bash.language())
```

Create the parser per analysis or share a single parser (tree-sitter
parsers are synchronous; keep the module-level object simple unless test
parallelism shows a need to isolate it).

Put parser/analysis code in a new internal module inside the shell
package (`toddler/tools/builtin/shell/analysis.py`), with the tool adapter
in `toddler/tools/builtin/shell/tool.py` and public re-exports in
`toddler/tools/builtin/shell/__init__.py`.  Keep `tool.py` focused on the
tool adapter and command semantics.

### 2. `ShellAnalysis` result

Have one analysis function accept the command and resolved working
directory and return an immutable result, for example:

```python
@dataclass(frozen=True)
class ShellAnalysis:
    permission: Permission
    mutating: bool
    complete: bool
    paths: tuple[Path, ...]       # canonical resolved concrete paths
    unresolved: tuple[str, ...]   # expansions/globs seen, if any
    reason: str | None = None     # why incomplete, for tests/debugging
```

`paths` contains canonical absolute paths: every literal path operand is
resolved against the resolved `working_dir` with `expanduser().resolve()`,
deduplicated and sorted.  `unresolved` preserves dynamic words so the
permission policy can still treat them as external/asking; lock analysis
never treats them as concrete targets.

Parse with `tree-sitter-bash` and treat any of the following as
incomplete (`complete = False`):

- `root.has_error`, `ERROR`, or `MISSING` nodes;
- unsupported grammar nodes (functions, loops, conditionals, subshells,
  background commands, heredocs with unparsed body effects, process
  substitutions, etc. — decide the explicit supported subset in Phase 2);
- a command not in the semantic command table;
- an unknown/ambiguous option that could change operands;
- assignments before a command (`FOO=bar cmd`) until handled explicitly;
- `cd`, `pushd`, `popd`, `eval`, `source`, wrappers (`sudo`, `env`,
  `command`, `xargs`, `find -exec`), interpreters/scripts, and other
  opaque execution;
- any unquoted glob (`*`, `?`, `[`) in a path position, variable/command
  substitution, arithmetic expansion, brace expansion, or process
  substitution;
- nested command substitution unless recursively analyzed in a later
  phase.

Quoted globs/expansions are literal words where the grammar carries the
quote/expansion distinction; do not confuse `"$HOME"` with expandable
`$HOME`.

### 3. Resolving paths with cwd

Path resolution belongs in one helper:

- resolve `working_dir` once (`display_path` / `expanduser` / `resolve`
  consistent with execution);
- relative literal words are resolved against that cwd;
- `..` and symlinks are collapsed by `.resolve()`;
- a non-existent target is still resolved lexically (for example
  `touch newfile` with cwd `/tmp` → `/tmp/newfile`);
- keep the original spelling only for human-facing messages if needed;
  the analysis result carries canonical paths;
- commands that implicitly operate on cwd (`ls`, `find`, etc. with no
  operand) must report the resolved cwd as a concrete path in a complete
  analysis; do not rely on a blanket insertion.

Globs for permission classification may still use the existing capped
`_glob_matches` expansion to detect `.env*` restricted matches, but that
expansion is never `complete = True`: the shell expands globs again at
execution time.  Expansions remain represented by a marker token for the
permission policy's `EXTERNAL` decision, while mutation locks treat them
as incomplete.

### 4. Command semantics table

Parsing gives syntax; a command-specific table decides what is touched:

- **Redirections** are handled independently of the command:
  - `>`, `>>`, `>|`, `&>`, `&>>` destinations are write paths;
  - `<` is a read path;
  - heredocs/here-strings/file-descriptor duplicates are not paths;
  - process substitution is dynamic/incomplete.
- **Bounded mutating commands** start with a deliberately small allowlist
  and explicit option parsers, for example:
  - `touch`, `mkdir`, `rmdir`, `rm`, `truncate`, `tee`;
  - `cp`/`mv` (destination and source paths as applicable);
  - `ln`;
  - `git` mutating subcommands, scoped to the resolved repository/worktree
    (`-C`, `--git-dir`, `--work-tree`, mutating subcommands such as
    `checkout`, `commit`, `reset`, `merge`, `rebase`, `stash`, `add`,
    `rm`, `mv`, `push`, `tag`).
  - Any command whose program language can write arbitrary files (`awk`,
    `sed` scripts, `find -exec`, `tar` extraction, build tools, etc.) is
    opaque unless its complete option/script semantics are implemented.
- **Bounded read-only commands** can report literal operands for permission
  reach, with flags that consume values parsed so patterns are not
  mistaken for paths.  Commands with no file operands (`echo hi`, etc.)
  are analyzed as touching no files; cwd is inserted only when the
  analysis is incomplete or when the command defaults to cwd as an
  operand.
- **Unknown commands/options/constructs** make the whole analysis
  incomplete and add any paths that could still be extracted.

For a multi-segment command (`a && b`, `a | b`, `a; b`), combine every
segment:

- all segments known and bounded → union of resolved paths, complete;
- any segment unknown/dynamic → incomplete; still return known paths for
  permission diagnostics.

For a pipeline, every segment's operands/redirections are analyzed; a
writer on either side makes the command mutating.

### 5. Scope paths for permission and locks

Both consumers follow the same completeness rule, with unresolved
evidence retained for permission classification:

- **Permission reach (`Shell.get_scope_paths`)**:
  - `complete` → canonical resolved `paths` only; no implicit cwd;
  - incomplete → `[resolved_cwd, *resolved_paths, *unresolved]`, where
    unresolved glob matches/expansion markers keep `EXTERNAL`/`RESTRICTED`
    classification conservative.
- **Mutation lock targets (`Shell.get_lock_paths`)**:
  - not mutating → no lock;
  - `complete` → canonical mutation/touched paths only (no cwd);
  - incomplete/dynamic → resolved cwd plus known `paths` (and the existing
    `resolve_lock_paths` `$`/unresolved fallback to exclusive reach).

`test_the_working_directory_is_part_of_the_reach` keeps passing for `ls`
with `working_dir=/tmp` because `ls` with no operand implicitly touches
cwd, and the analyzer reports `/tmp` as a concrete path.  A complete
`rm /workspace/file` with `working_dir=/tmp` returns only
`/workspace/file` and classifies `WORKSPACE`.  An incomplete command such
as `python /workspace/script.py` with `working_dir=/tmp` gets `/tmp` as a
fallback and classifies `EXTERNAL`.

Add `BaseTool.get_lock_paths(**kwargs) -> list[Path] | None`, defaulting
to `get_scope_paths`, and switch `ToolManager._lock_paths_for` to call it.
`Shell` overrides it from `ShellAnalysis`.  The current lock table already
handles directory/subtree overlap and exclusive fallback; no lock-table
redesign is needed.

Approval and mutation are modeled as three shell tiers:

- **`SHELL_SAFE`** — read-only/introspection commands; auto-approved in
  both modes.
- **`SHELL_MUTATING`** — recognized bounded writes (redirections,
  `touch`, `mkdir`, `tee`, `sed -i`, etc.); asks in `MANUAL`, auto-approves
  workspace calls in `AUTO`, and still asks externally / denies restricted.
- **`SHELL_DANGEROUS`** — destructive, privileged, opaque, unmodeled, or
  malformed commands; always asks.

The analyzer accumulates two flags — `dangerous` (any unsafe/unparseable/
unknown segment) and `mutating` (writes from handlers or write
redirections).  Permission is `SHELL_DANGEROUS` if dangerous, else
`SHELL_MUTATING` if mutating, else `SHELL_SAFE`.  `Permission.is_mutating`
includes `SHELL_MUTATING`, so checkpoint and lock ordering follow the tier
without a separate mutation override hook.

### 6. Caching

Parser output depends only on the command string; path resolution depends
on `working_dir`.  If parsing cost matters, cache the structural analysis
keyed by command string (and only resolve concrete paths per call).
Glob matching and filesystem-dependent results must not be cached across
different working directories.

## Phases

### Phase 1 — Parser adapter and AST foundation ✅

- Add/pin `tree-sitter` and `tree-sitter-bash`; install into `.venv`.
- Create the analysis module with language/parser setup and a minimal
  `parse_shell(command)` wrapper.
- Add AST helper functions to walk `program`, `command`,
  `redirected_statement`, `list`, `pipeline`, redirects, arguments, and
  expansions.
- Add parser tests for representative commands and error recovery.
- Do not change `shell.py` behavior yet.

### Phase 2 — AST classification and path analysis ✅

- Replace `_split_segments` / `_scan_command` / `_segment_operands` /
  `_token_paths` internals with AST traversal, preserving the public
  `classify_command` and `Shell` API.
- Implement literal vs dynamic word classification, quote awareness,
  redirection extraction, and canonical path resolution.
- Add the command semantics table for initial bounded commands and the
  conservative incomplete fallback.
- Port existing permission classification rules and existing tests; add
  tests for quoted text, globs/expansions, substitutions, heredocs,
  pipelines, and malformed commands.
- Validate complete absolute paths under an external cwd classify by those
  paths, default-cwd commands still reach cwd, incomplete commands get cwd
  as a guard, and restricted paths are still found.

### Phase 3 — Completeness-aware scope and lock integration ✅

- Add `BaseTool.get_lock_paths` and switch `ToolManager._lock_paths_for`
  to it.
- Implement `Shell.get_lock_paths` from `ShellAnalysis`: complete → resolved
  target paths; incomplete → resolved cwd plus known paths.
- Apply the same completeness rule to `Shell.get_scope_paths` for
  permission as described above.
- Add integration tests:
  - `touch newfile` / `rm a b` resolve against cwd and lock only concrete
    paths;
  - two mutating shell calls with disjoint explicit targets overlap;
  - glob/interpreters/unknown commands stay incomplete and fall back to
    cwd/exclusive behavior;
  - symlink aliases resolve to one lock key;
  - permission restrictions remain; complete absolute paths with an
    external cwd classify by those paths, while incomplete commands and
    default-cwd commands still include cwd;
  - existing background/lock tests still pass.
- Update the shell/lock plan and risks documentation.

### Phase 4 — Three-tier shell permissions ✅

- Added `Permission.SHELL_MUTATING`; `Permission.is_mutating` includes it,
  and `PermissionManager.decide` auto-approves workspace `SHELL_MUTATING`
  calls in `AUTO` while asking in `MANUAL` / externally and denying
  restricted paths.
- Reworked analyzer permission output: read-only → `SHELL_SAFE`, bounded
  writes → `SHELL_MUTATING`, risky/opaque/malformed → `SHELL_DANGEROUS`.
- Removed the separate mutation override hook so checkpoint and lock
  ordering follow the permission tier directly.
- Added tests for the three-tier decision matrix, mutating shell writes,
  and checkpointing of `SHELL_MUTATING` calls in `AUTO`.

## Test matrix

New `tests/test_shell_analysis.py`:

- Canonical resolution: relative paths, `..`, `~`, symlinks, cwd
  integration, nonexistent write targets (`touch newfile`).
- Complete bounded commands: `rm`, `touch`, `cp`/`mv`, `tee`, redirection
  targets, mutating `git` subcommands.
- Incomplete commands: globs in write positions, `$VAR` expansions,
  command substitution, `python script.py`, `make`, wrappers, `cd`,
  assignments, heredoc scripts, malformed syntax.
- Permission classification parity: existing safe/dangerous matrix,
  command substitution, git mutation checks, python/node script checks.
- Reach/path separation: complete paths exclude cwd; incomplete paths
  include resolved cwd; restricted/external paths still classified.
  Explicit cases: `rm /workspace/file` with cwd `/tmp` → `WORKSPACE`;
  `rm relative` with cwd `/tmp` → `EXTERNAL`; `ls` with cwd `/tmp` →
  `EXTERNAL` via implicit cwd path; `python /workspace/script.py` with cwd
  `/tmp` → `EXTERNAL` via incomplete cwd guard.

Update `tests/test_shell_scope.py` and `tests/test_shell_classification.py`
for any intentional syntax-aware behavior changes, and update
`tests/test_tool_locks.py` / `tests/test_background_tool_calls.py` for
lock-path integration.

## Risks

- **Native parser dependency**: tree-sitter wheels must match Python and
  platform; pin the tested pair and verify fresh `.venv` install.
- **Bash grammar vs `/bin/sh` execution**: parse errors or unsupported
  constructs must be conservative; never assume parse success means the
  executed shell accepts it.
- **Completeness mistakes**: a false `complete=True` can skip a required
  lock or permission check.  Use a small allowlist, reject unknown flags,
  and default to incomplete for every unmodeled command/form.
- **Hidden I/O**: commands like `awk`, `sed` scripts with `w`, `tar`
  extraction, `find -exec`, hooks, and build tools can write outside their
  obvious operands; keep them opaque initially.
- **Glob/expansion timing**: shell expands globs at execution time, so
  glob analysis is permission-only and never proof of a complete lock set.
- **Permission policy drift**: the rule intentionally changes complete
  commands with an external cwd; pin complete, implicit-cwd, and
  incomplete examples plus restricted-path tests, and document that
  `working_dir=/tmp` alone is no longer unconditional `EXTERNAL`.
- **Performance**: parsing every command multiple times through
  `get_permission`/`get_scope_paths`/`get_lock_paths` is avoidable by
  caching structural analysis; measure before adding cache complexity.
- **Residual shell-tier effects**: `SHELL_MUTATING` is auto-approved in
  `AUTO`, so only commands classified as bounded writes belong there;
  unmodeled/opaque commands must stay `SHELL_DANGEROUS` or incomplete with
  conservative cwd/exclusive locking.

## Verification

After installing the new dependencies:

```
.venv/bin/python -m ruff check toddler tests
.venv/bin/python -m pytest \
  tests/test_shell_analysis.py \
  tests/test_shell_classification.py \
  tests/test_shell_scope.py \
  tests/test_tool_locks.py \
  tests/test_background_tool_calls.py \
  tests/test_agent_loop.py tests/test_web_ws.py -q
```

Then run the full suite:

```
.venv/bin/python -m pytest -q
```
