// Minimal toddler-protocol mock for headless UI tests: serves website/dist
// statically and speaks enough of the /ws protocol to drive a tool gate
// (hello → turn → stream → agent_paused).  Port 8100 — never collides with
// the real `tod serve` (:8000) or the vite dev server (:5173).
import { createServer } from 'node:http'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { WebSocketServer } from 'ws'

const DIST = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist')
const PORT = 8100

// Context usage % the mock reports.  MOCK_CONTEXT_PCT lets a run start past
// the context pill's clickability gate; set_context and /compact move the
// number mid-run (the real server broadcasts session_info on every state
// change, and a fresh hello after a conversation-changing slash command).
const COMPACT_TO_PCT = Number(process.env.MOCK_COMPACT_TO_PCT ?? 34)

// The shell card's fixture: a command and an output both longer than the
// card's three-line clip, so the fade, the copy button and the click-through
// to the editor all have something to act on.  The tool is `shell` (what the
// backend calls it); the card renders it as `Bash`.
const SHELL_DESCRIPTION = 'count the Python files per directory'
const SHELL_COMMAND = [
  'for dir in toddler tests; do',
  '  echo "== $dir"',
  "  find \"$dir\" -name '*.py' -type f | wc -l",
  'done',
].join('\n')
const SHELL_OUTPUT = Array.from(
  { length: 10 },
  (_, i) => `line ${i + 1} of the listing`,
).join('\n') + '\n'

// The search card's fixture: a search call has no IN row — the pattern is a
// parameter, and the matches are the whole of the output — so the card is a
// title and one OUT row.  Twelve matches is past the card's three-line clip,
// which is what the fade, the clamped cursor and the click-through to the
// editor all key on.  The tool is `grep` (what the backend calls it); the card
// renders it as `Grep`.
const GREP_DESCRIPTION = 'find every place the search root is resolved'
const GREP_PATTERN = 'search_path'
const GREP_OUTPUT = Array.from(
  { length: 12 },
  (_, i) => `toddler/tools/search.py:${87 + i}:    search_path = Path(path).expanduser().resolve()`,
).join('\n') + '\n'
const GREP_MATCH_COUNT = 12

// A glob call whose result fits its three lines — the row that stays plain
// text: no fade, no cursor, nothing to open.  Two entries, and no trailing
// newline, so what the row measures is exactly what it shows.
const GLOB_DESCRIPTION = 'list the search tools'
const GLOB_PATTERN = 'tools/*.py'
const GLOB_OUTPUT = ['tools/base.py', 'tools/executor.py'].join('\n')

// The git cards' fixture: a git call reads as one OUT row under its title,
// with no row for what it was passed.  The status is past the three-line clip
// (the fade, the clamped cursor and the click-through all need that) and the
// log sits inside it, which is the other reading a row can have.  The tools
// are `git_status` and `git_log`; the cards name them `Git status` and
// `Git log`.
const GIT_STATUS_DESCRIPTION = 'check the working tree before committing'
const GIT_STATUS_OUTPUT = [
  ' M toddler/tools/git.py',
  ' M toddler/tools/search.py',
  ' M website/src/toolCard.ts',
  ' M website/src/components/ConsolePane.vue',
  ' M website/scripts/mock-server.mjs',
  '?? website/src/components/ConsolePaneToolCard.vue',
  '?? website/src/components/ConsolePaneToolRow.vue',
  '?? website/src/assets/styles/components/console-pane-tool-card.css',
].join('\n') + '\n'
const GIT_LOG_DESCRIPTION = 'list the last few commits'
// One line per commit and short ones at that: a row that fits its three lines
// is the other reading the card has to make, and the default long format
// wraps past the clip even in two entries.
const GIT_LOG_OUTPUT = [
  '62847ce fix(tools): cap git output',
  '3aa5c7c fix(tools): cap grep results',
].join('\n')

// The file cards' fixture: a read or a write is its title alone — the path,
// which opens that file in the editor — while an edit adds the diff of what
// it changed.  The run covers all three names, two paths that are there to
// open (the seeded files the editor phase already serves), and one write that
// failed, whose path therefore has nothing behind it.  The paths are absolute
// because the tools' schema asks for absolute ones.
const READ_PATH = '/tmp/mock-a.md'
const READ_DESCRIPTION = 'read the seeded file'
// The edit card's fixture: a block rewritten line for line, inside the
// heading and the closing line that give the diff its context.  Nineteen
// rows in all — past the card's cap — so the clipped footer and the
// open-the-whole-diff path are both exercised.
const MOCK_A_LINES = [
  '# mock A',
  '',
  'alpha one',
  'alpha two',
  'alpha three',
  'alpha four',
  'alpha five',
  'alpha six',
  'alpha seven',
  'alpha eight',
  'first seeded file',
]
const READ_OUTPUT = MOCK_A_LINES.map((line, i) => `${i + 1}\t${line}`).join('\n')
const EDIT_DESCRIPTION = 'rewrite the seeded block'
const EDIT_OLD = MOCK_A_LINES.join('\n')
const EDIT_NEW = MOCK_A_LINES.map((line) => line.replace('alpha', 'beta')).join('\n')
// The gated edit's file: small, and edited in place, so the card's title
// can be clicked before approval (old text selected) and after (new text).
// The replacement already occurs near the top of the file: a text search
// would select that decoy, so the call's recorded line_start (5) is what
// proves the card reveals the occurrence the edit actually made.
const EDIT_D_PATH = '/tmp/mock-d.md'
const EDIT_D_DESCRIPTION = 'edit the gated file'
const EDIT_D_OLD = 'alpha one\nalpha two'
const EDIT_D_NEW = 'omega one\nomega two'
const MOCK_D_LINE_START = 5
const MOCK_D_LINES = [
  '# mock D',
  'omega one',
  'omega two',
  'one',
  'alpha one',
  'alpha two',
  'tail',
]
const MOCK_D_POST = MOCK_D_LINES.join('\n').replace(EDIT_D_OLD, EDIT_D_NEW) + '\n'
const WRITE_PATH = '/tmp/mock-b.md'
const WRITE_DESCRIPTION = 'write the second seeded file'
const FAILED_WRITE_PATH = '/tmp/read-only/mock-c.md'
const FAILED_WRITE_DESCRIPTION = 'write a file that cannot be written'
const OVERWRITE_DESCRIPTION = 'rewrite the second seeded file'
const OVERWRITE_CONTENT = '# mock B\n\nsecond seeded file, rewritten\n'
// A change made by a shell command rather than a file tool: the editor has
// no per-write signal for it, only the turn-end sweep.
const SEDITED_CONTENT = '# mock B\n\nsecond seeded file, sed-edited\n'
// A path no file stands at, for the call whose title has nothing to open —
// the rule read from the side that is not a write.
const MISSING_PATH = '/tmp/mock-gone.md'
const MISSING_DESCRIPTION = 'read a file that is not there'
// A link standing in front of it, which is what macOS has: `/home` is a
// symlink to `/System/Volumes/Data/home`, so a call naming the short
// spelling and the file it opens are two different strings for one file.
// The fixtures reach the outside file through this one, so the card has to
// show the name the call used while the editor opens the file it resolved
// to.
const MOCK_HOME_LINK = '/tmp/mock-home'
function unlinked(path) {
  return path.startsWith(`${MOCK_HOME_LINK}/`)
    ? `${MOCK_HOME}/${path.slice(MOCK_HOME_LINK.length + 1)}`
    : path
}

// A file the repository does not hold, reached through the link above.  The
// tools take the model's `~` paths literally, so this is the shape a call
// names whenever it reaches outside the project — and the editor opens it
// read-only, under the absolute path the card resolves it to, while the card
// itself shows the name the call used.
const OUTSIDE_PATH = `${MOCK_HOME_LINK}/.toddler/notes.md`
const OUTSIDE_DESCRIPTION = 'read a file outside the repository'

// The gate's card: each tool's own title over the call it is asking about,
// and — for a shell call — the command as its own content block, long
// enough that a script overflows the six lines the card shows before
// scrolling.  The two file gates carry no content: their call is a file,
// and the card's file line is the whole of what there is to read.
const GATE_TITLES = {
  shell: 'Allow this bash command?',
  read_file: 'Allow read this file?',
  write_file: 'Allow write this file?',
}
const SCRIPT_COMMAND = [
  'set -e',
  'for dir in toddler tests website; do',
  '  echo "== $dir"',
  '  find "$dir" -name "*.py" -type f \\',
  '    | while read -r f; do',
  '        echo "  $f"',
  '      done',
  'done',
  "echo '---'",
  'wc -l toddler/tools/base.py',
  'wc -l toddler/agent/loop.py',
  'wc -l website/src/types.ts',
].join('\n')
const SCRIPT_DESCRIPTION = 'count the lines of the gate and its neighbours'

// The plan fixture: a `plan` turn calls `propose_plan` and holds at the
// ordinary tool gate; approving streams the execution beats as `todo_update`
// frames.  The call is a visible tool card, so the mock also records it in
// the transcript — a reload replays the plan document.
const PLAN_TITLE = 'Split the search root out of the tool'
const PLAN_SUMMARY = 'Move the resolver out of search.py so both tools share it.'
const PLAN_RATIONALE = 'Reading before moving keeps the diff small.'
const PLAN_RISKS = ['The import graph may move with it']
const PLAN_STEPS = [
  {
    id: 'step-1',
    description: 'Read search.py and find the resolver',
    tool_calls_expected: ['read_file'],
    files_affected: ['toddler/tools/search.py'],
  },
  {
    id: 'step-2',
    description: 'Move the resolver into its own module',
    tool_calls_expected: ['write_file'],
    files_affected: ['toddler/tools/paths.py'],
  },
]
const PLAN_MARKDOWN = [
  `## Plan: ${PLAN_TITLE}`,
  '',
  PLAN_SUMMARY,
  '',
  `**Rationale**: ${PLAN_RATIONALE}`,
  '',
  '**Risks**:',
  ...PLAN_RISKS.map((risk) => `- ${risk}`),
  '',
  `**Steps** (${PLAN_STEPS.length}):`,
  ...PLAN_STEPS.map(
    (step, i) => `${i + 1}. **${step.description}** [${step.files_affected.join(', ')}]`,
  ),
  '',
  'Estimated files touched: 2',
].join('\n')
// The gate every plan asks with — the tool declares no rows of its own.
const PLAN_CHOICES = {
  type: 'single',
  data: [
    { title: 'Approve', level: 'approve' },
    { title: 'Deny', level: 'deny' },
    { title: 'Tell Toddler what to do instead', level: 'feedback' },
  ],
}
// The model's call id is the plan's whole identity; the mock counts so a
// second proposal is its own card and its own pause.
let planSeq = 0

// The ask_user pause: three questions, so the tab strip and the "next
// unanswered" advance both have somewhere to go.  Every question puts its
// recommendation first, matching the tool's contract.  The questions ride
// on the ordinary agent_paused frame — the real server's unified pause —
// so a reload restores the card through hello.paused.
const QUESTION_TOOL_ID = 'call_ask'
// The free-text row the real server appends to every question.  Its
// content stays empty; the dock renders it as a box and the answer carries
// what the user types.
const OTHER_CHOICE = { title: 'Other', content: '', takes_input: true }
const QUESTION_PAUSE = {
  type: 'agent_paused',
  tool_id: QUESTION_TOOL_ID,
  prompt: {
    title: 'Answer these questions',
    content: null,
    description: null,
    choices: {
      type: 'question',
      data: [
        {
          title: 'Storage',
          content: 'Where should sessions live?',
          choices: [
            { title: 'SQLite', content: 'One file, no server to run.' },
            { title: 'Redis', content: 'Shared storage across processes.' },
            OTHER_CHOICE,
          ],
        },
        {
          title: 'Auth',
          content: 'How should the first sign-in be verified?',
          choices: [
            { title: 'Existing OAuth', content: 'Reuse the provider already wired in.' },
            { title: 'Local password', content: 'Add a password check of our own.' },
            { title: 'Magic link', content: 'Email a one-time link instead.' },
            OTHER_CHOICE,
          ],
        },
        {
          title: 'Testing',
          content: 'What should the new path be covered by?',
          choices: [
            { title: 'Unit tests', content: 'Fast, isolated, and close to the code.' },
            { title: 'End-to-end', content: 'Slower, but exercises the whole flow.' },
            OTHER_CHOICE,
          ],
        },
      ],
    },
  },
}

// The standard gate rows: the title a row shows and what picking it means.
// The feedback row renders as a text box in the card, so its title is the
// box's placeholder there.
const GATE_CHOICES = {
  type: 'single',
  data: [
    { title: 'Approve', level: 'approve' },
    { title: 'Deny', level: 'deny' },
    { title: 'Tell Toddler what to do instead', level: 'feedback' },
  ],
}
// Held while the card waits, so a reload's hello restores it.  Cleared by
// answer_tool and by cancel.
let pendingAsk = null
// A plan's pause is an ordinary tool gate: the same pending snapshot, a
// different call.  The input is kept so the end frame can answer the same
// tool id, and the harness can reload mid-decision.
let pendingPlan = null
let pendingPlanInput = null
// The file turn's last call — the outside read — holds at a gate, so a test
// can watch the card name the file, and wear the external marker, before
// the call is allowed to run.  The pending call waits here for the
// approve/deny handler to finish it.
const FILE_GATE_ID = 't12'
// The overwrite turn's write holds at a gate of its own, for the same
// reason from the other side: the card's title is a control over a file that
// is already there, and the only way to see it before the call has run is to
// stop the call.
const OVERWRITE_GATE_ID = 't14'
// The gated edit turn's call.  It lets the harness click a title while the
// edit has not run — old_string selected — then approve and click again for
// new_string.
const EDIT_GATE_ID = 't15'
let pendingFileCall = null
// The shell gate's call, kept for the same reason: approve/deny finishes
// whichever command the turn held, the plain one or the script.
let pendingShellCall = { description: 'list the files', command: 'ls -la' }
const TYPES = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.json': 'application/json',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.map': 'application/json',
}

// The repo the session runs against.  The agent's own file tools write
// absolute paths, so the fixture paths below are absolute too and the file
// handler resolves them against this root.
const REPO_ROOT = '/tmp'

const API = {
  '/api/meta': {
    repo_root: REPO_ROOT,
    model: 'mock-model',
    dev: false,
    terminal: true,
  },
  '/api/sessions': { sessions: [] },
  '/api/tree': { root: '/tmp', entries: [] },
  '/api/git/status': {
    branch: null,
    files: {},
    dirs: {},
    sections: { staged: {}, unstaged: {} },
  },
}

// The SCM phase's fixture: a 20-line HEAD baseline and a worktree with a
// modification near the top, a deletion in the middle, and an addition at
// the end.  The hunks are far enough apart that CodeMirror keeps them as
// three separate chunks.
const SCM_BASELINE = Array.from(
  { length: 20 },
  (_, i) => `line ${i + 1}`,
).join('\n') + '\n'
const SCM_WORKTREE = [
  'line 1', 'line 2 modified', 'line 3', 'line 4', 'line 5', 'line 6',
  'line 7', 'line 8', 'line 9', 'line 11', 'line 12', 'line 13',
  'line 14', 'line 15', 'line 16', 'line 17', 'line 18', 'line 19',
  'line 20', 'new line',
].join('\n') + '\n'

// HEAD content for GET /api/git/baseline, keyed the way /api/file keys
// paths.  A path absent from this map answers `available: false`, so the
// editor tabs in earlier phases gain no decorations.
const BASELINES = new Map([
  ['mock-scm.ts', SCM_BASELINE],
])

// Files the editor phase opens, served with the same payload (and 404) as
// toddler/web/files.read_file.  The tree stays empty: the phase restores its
// tabs from localStorage, so the explorer needs no entries to drive them.
const FILES = new Map([
  ['mock-a.md', `${MOCK_A_LINES.join('\n')}\n`],
  ['mock-b.md', '# mock B\n\nsecond seeded file\n'],
  ['mock-d.md', `${MOCK_D_LINES.join('\n')}\n`],
  // The folding phase's fixtures: Python's lezer grammar folds its bodies,
  // while YAML is a legacy stream grammar with no fold info — it exercises
  // the indentation fallback.  Both stay short: the gutter only builds
  // markers for lines in the viewport.
  ['mock-fold.py', 'def outer():\n    first = 1\n    second = 2\n    return first + second\n\n\ndef other():\n    return 3\n'],
  ['mock-fold.yaml', 'root:\n  alpha: 1\n  beta: 2\n  nested:\n    gamma: 3\nother: 4\n'],
  // The import-fold fixture: a docstring, a comment inside the run, and a
  // function-local import that must not join the leading block.
  ['mock-fold-imports.py', '"""Import folding fixture."""\n\nimport os\nimport sys\nfrom pathlib import Path\n\n# grouped below\nfrom collections import OrderedDict\n\n\ndef f():\n    import shutil\n    return shutil\n'],
  ['mock-fold-imports.ts', "import { readFile } from 'node:fs/promises'\nimport path from 'node:path'\n\n// local helper\nimport { helper } from './helper'\n\nexport const x = helper(path, readFile)\n"],
  // Bracket folds: a multi-line call (no grammar fold covers a Python
  // ArgList), a shell brace body (the stream grammar's coarse tokens), a
  // string whose brackets must stay unfoldable, and a one-line call.
  ['mock-fold-brackets.py', 'result = compute(\n    first,\n    second,\n)\n\nlabel = "("\nother = ")"\n\nsame = call(a, b)\n'],
  ['mock-fold-brackets.sh', 'run() {\n  echo hi\n}\necho done\n'],
  // The SCM phase's worktree: one modified line, one deleted line, and one
  // appended line against SCM_BASELINE above.
  ['mock-scm.ts', SCM_WORKTREE],
  // The external fixture: keyed by its resolved absolute path, which is what
  // the editor asks for once a card falls back to `path_abs`.
  ['/home/mock/.toddler/notes.md', '# notes\noutside the repo\n'],
])

// The home directory a `~` path expands against.  The real server asks the
// machine; the mock names one, so the fixture can show where a file outside
// the project actually lives.
const MOCK_HOME = '/home/mock'

// toddler/web/files.tool_path_abs: where a call's `file_path` actually is.
function absolutePath(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return null
  if (raw.startsWith('~/')) return `${MOCK_HOME}/${raw.slice(2)}`
  return unlinked(raw.startsWith('/') ? raw : `${REPO_ROOT}/${raw}`)
}

// toddler/web/files.tool_path_named: the same file under the name the call
// used — expanded and absolute, links left alone.
function namedPath(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return null
  if (raw.startsWith('~/')) return `${MOCK_HOME}/${raw.slice(2)}`
  return raw.startsWith('/') ? raw : `${REPO_ROOT}/${raw}`
}

// toddler/web/files.tool_path: the same file for a tab to hold — null when it
// lands outside the root, which is the case the outside fixture draws.
function rootRelative(raw) {
  const abs = absolutePath(raw)
  if (abs === null || !abs.startsWith(`${REPO_ROOT}/`)) return null
  return abs.slice(REPO_ROOT.length + 1)
}

// toddler/web/files.tool_path_is_file: whether there is a file behind the
// path a call named, which is what decides if the card's title is a control.
// Keyed the way /api/file keys FILES — repo-relative inside the root, the
// absolute spelling outside it — so the mock answers what the editor would.
function fileExists(raw) {
  const abs = absolutePath(raw)
  if (abs === null) return false
  const key = abs.startsWith(`${REPO_ROOT}/`) ? abs.slice(REPO_ROOT.length + 1) : abs
  return FILES.has(key)
}

// The file a call is about, in terms of everything a card's title reads it
// by.  One builder for the start frame, the end frame and the transcript
// entry, so the three can never drift.  A call naming no file gets the
// Nones (and the false) those resolvers answer for a non-string.
function cardPaths(raw) {
  return {
    path: rootRelative(raw),
    path_abs: absolutePath(raw),
    path_named: namedPath(raw),
    path_symlink: namedPath(raw) !== absolutePath(raw),
    path_is_file: fileExists(raw),
  }
}

function filePayload(rel, content) {
  // Same line count as read_file: newlines, plus one for a trailing line
  // that has no newline of its own.
  const newlines = (content.match(/\n/g) ?? []).length
  return { path: rel, content, total_lines: newlines + (content.endsWith('\n') ? 0 : 1) }
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', `http://${req.headers.host}`)
  if (url.pathname === '/api/file') {
    // toddler/web/files.read_file resolves any spelling — root-relative or
    // absolute, in or out of the root — so an in-root absolute path names the
    // same file as its relative form, and an external absolute path names the
    // outside fixture directly.
    const asked = url.searchParams.get('path') ?? ''
    const rel = asked.startsWith(`${REPO_ROOT}/`)
      ? asked.slice(REPO_ROOT.length + 1)
      : asked
    if (req.method === 'PUT') {
      // The write side stays root-scoped, exactly as the real endpoint does.
      // Every PUT is recorded on the mutations backdoor either way, so a test
      // can prove that a read-only tab never tried to save.
      mutations.push({ cmd: 'file_write', path: asked })
      req.resume() // drain the body — the mock has no use for it
      if (asked.startsWith('/') && !asked.startsWith(`${REPO_ROOT}/`)) {
        res.writeHead(400, { 'content-type': 'application/json' })
        res.end(JSON.stringify(
          { error: `path escapes the repository root: '${asked}'` },
        ))
        return
      }
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({
        ok: true,
        bytes: Number(req.headers['content-length'] ?? 0),
      }))
      return
    }
    const content = FILES.get(rel)
    const missing = content === undefined
    res.writeHead(missing ? 404 : 200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(
      missing ? { error: `file not found: '${rel}'` } : filePayload(rel, content),
    ))
    return
  }
  if (url.pathname === '/api/git/baseline') {
    const rel = url.searchParams.get('path') ?? ''
    const content = BASELINES.get(rel)
    const body = content === undefined
      ? {
          path: rel,
          available: false,
          exists: false,
          binary: false,
          unmerged: false,
          content: '',
        }
      : {
          path: rel,
          available: true,
          exists: true,
          binary: false,
          unmerged: false,
          content,
        }
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(body))
    return
  }
  if (url.pathname.startsWith('/api/')) {
    const body = API[url.pathname] ?? {}
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(body))
    return
  }
  let file = url.pathname === '/' ? '/index.html' : url.pathname
  const full = path.join(DIST, file)
  try {
    const body = await readFile(full)
    res.writeHead(200, { 'content-type': TYPES[path.extname(full)] ?? 'application/octet-stream' })
    res.end(body)
  } catch {
    res.writeHead(404)
    res.end('not found')
  }
})

const session = {
  id: 'mock',
  title: 'mock session',
  mode_label: 'manual',
  permission_mode: 'manual',
  gating_editable: true,
  context_usage_pct: Number(process.env.MOCK_CONTEXT_PCT ?? 12),
  model: 'mock-model',
  // The slot the conversation's model was picked by — the row the picker
  // highlights.  Distinct from `model`: `flash` names the same spec as
  // `default`, so only this tells the two rows apart.
  model_slot: 'default',
  effort: 'high',
  // The real server ships all three slots on the same id; this mock splits
  // them so the picker's window column is observable and so a pick between
  // `default` and `flash` is a pure slot change — same spec, different row.
  model_slots: [
    { name: 'default', spec: 'mock-model', context_tokens: 200000 },
    { name: 'pro', spec: 'mock-model[1m]', context_tokens: 1000000 },
    { name: 'flash', spec: 'mock-model', context_tokens: 200000 },
  ],
  cwd: '/tmp',
}

// What the picker has asked the server to change — read back over the
// socket so a test can assert that a drag commits exactly once, however
// many stops it crossed.  (The real server has no such read; this is the
// test-only backdoor shape set_context already uses.)
const mutations = []

// The session_info a `set_effort` would have broadcast, parked by the
// hold_effort_echo backdoor: the real server's round trip is short enough
// to hide a client that only shows the picked tier once its echo lands, so
// a test holds the echo to look at what the client shows on its own.
let holdingEffortEcho = false
let heldEffortEcho = null

// The tiers toddler/config/defaults.py accepts — mirrored so a bad tier
// fails here the way the real server fails it.
const EFFORT_TIERS = [
  'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra',
]

// The code a pair of fixtures carries — the `code:` reply below and the
// live thought's reasoning — so phase 20's code-copy assertions compare
// against one body.  Keep in sync with ui-test.mjs (SEED_CODE).
const CODE_SNIPPET = 'def fits(pane):\n    return pane.scrollHeight > pane.clientHeight'

// A "code" turn's answer: one fenced block, whole, so the console's
// per-block copy action has a reply to act on (phase 20).
const CODE_ANSWER = 'Here is the code:\n\n```python\n' + CODE_SNIPPET + '\n```\n'

// Reasoning bodies the thought-block assertions compare against — keep in
// sync with ui-test.mjs (SEED_REASONING / THINK_REASONING).
const SEED_REASONING =
  'seed thought: check `scrollable` before answering\n' +
  '```python\n' +
  'def fits(pane):\n' +
  '    return pane.scrollHeight > pane.clientHeight\n' +
  '```\n' +
  'second line — prose stays verbatim, fences do not'
const THINK_FRAGMENTS = [
  'live thought: stream the reasoning ',
  'before the answer — accumulated ',
  'fragment by fragment, kept verbatim',
  // A fenced block at the end of the thought, so the per-block copy action
  // exists in the reasoning too.  The newline before the closing fence is
  // part of the source the clipboard comparison expects.
  '\n```python\n' + CODE_SNIPPET + '\n```\n',
]
const THINK_REASONING = THINK_FRAGMENTS.join('')

// How long a think turn holds between its reasoning and its answer, so the
// harness can observe the card mid-stream ("Thinking…", above its bubble).
const THINK_HOLD_MS = Number(process.env.MOCK_THINK_HOLD_MS ?? 600)

// Seed a tall console so the pane can scroll far before the gate pops.
// The first entry carries a reasoning block — the replayed thinking card.
function seedMessages() {
  const messages = []
  for (let i = 0; i < 14; i++) {
    const lines = []
    for (let j = 0; j < 22; j++) lines.push(`seed line ${i}.${j} — filler to make the console scrollable`)
    const entry = { role: 'assistant', content: lines.join('\n') }
    if (i === 0) entry.reasoning = SEED_REASONING
    messages.push(entry)
  }
  return messages
}

// The persisted transcript every hello replays: the seed history, plus what
// the live turns below append — assistant messages (a completed think turn,
// so a reload shows the same thinking card the live stream built) and the
// fold-tagged turn-cancelled repair markers serialize_transcript emits.
// Swapping conversations empties it, the way the real server replays a
// fresh conversation's transcript.
let transcript = seedMessages()

// The active conversation, mirrored into the hello / session_info payloads.
// The server auto-titles a conversation from the first user input of its
// first turn, and /clear starts a new, untitled one.
let conversation = { id: 'conv-1', sequence_num: 1, title: 'seed conversation' }

// The server's MAX_TITLE_LENGTH (toddler/session/models.py): the auto-title
// cuts a first user input to it, and a rename is clamped to it.
const MAX_TITLE_LENGTH = 80

// The real server broadcasts session_info, notices and post-slash hello
// replays to every subscribed client (only the connect-time hello is
// per-client) — the mock mirrors that so a second connection can script
// state (set_context) into the page under test.
const clients = new Set()

function helloFrame() {
  return {
    type: 'hello',
    session,
    conversation,
    busy: Boolean(pendingAsk || pendingPlan),
    paused: pendingAsk ?? pendingPlan,
    todos: [],
    messages: [...transcript],
  }
}

function sessionInfoFrame() {
  return { type: 'session_info', session: { ...session }, conversation }
}

// The terminal endpoint: protocol-shaped echo, not a PTY.  The real server
// streams raw bytes back and takes input/resize JSON; the mock echoes each
// input and redraws a prompt after a newline, which is all the UI phase
// needs to read the panel's output.
const terminalWss = new WebSocketServer({ noServer: true })
terminalWss.on('connection', (ws) => {
  let line = ''
  ws.send(Buffer.from('\r\nmock terminal ready\r\n$ '))
  ws.on('message', (raw) => {
    let msg
    try {
      msg = JSON.parse(String(raw))
    } catch {
      return
    }
    if (msg.type !== 'input' || typeof msg.data !== 'string') return
    ws.send(Buffer.from(msg.data))
    const end = msg.data.search(/[\r\n]/)
    if (end < 0) {
      line += msg.data
      return
    }
    line += msg.data.slice(0, end)
    const command = line.trim()
    line = ''
    // `exit` ends the session the way the real shell does: output, then
    // the exit frame, then the socket closes.
    if (command === 'exit') {
      ws.send(JSON.stringify({ type: 'exit', code: 0 }))
      ws.close()
      return
    }
    // A tall listing, for the scrollback case: it pushes the viewport past
    // its height so earlier lines live in the scrollback.
    if (command === 'lines') {
      const lines = Array.from(
        { length: 30 },
        (_, i) => `scroll line ${i + 1}`,
      ).join('\r\n')
      ws.send(Buffer.from(`\r\n${lines}\r\n$ `))
      return
    }
    // `clear` is ED2 (what /usr/bin/clear emits with TERM=xterm-256color).
    // The prompt is redrawn after the screen clears.
    if (command === 'clear') {
      ws.send(Buffer.from('\r\n\x1b[H\x1b[2J$ '))
      return
    }
    ws.send(Buffer.from('\r\n$ '))
  })
})

const wss = new WebSocketServer({ noServer: true })

// One upgrade router for both paths: a path-scoped WebSocketServer would
// abort an upgrade its own path does not match, stealing the other one.
server.on('upgrade', (req, socket, head) => {
  const { pathname } = new URL(req.url ?? '/', `http://${req.headers.host}`)
  const target = pathname === '/ws/terminal'
    ? terminalWss
    : pathname === '/ws'
      ? wss
      : null
  if (!target) {
    socket.destroy()
    return
  }
  target.handleUpgrade(req, socket, head, (ws) => target.emit('connection', ws, req))
})

wss.on('connection', (ws) => {
  clients.add(ws)
  ws.on('close', () => clients.delete(ws))
  // Direct replies (acks, this connection's hello) go only to this socket;
  // state that every tab must see goes through broadcast().
  const send = (frame) => ws.send(JSON.stringify(frame))
  const broadcast = (frame) => {
    const body = JSON.stringify(frame)
    for (const client of clients) {
      if (client.readyState === 1) client.send(body)
    }
  }
  send(helloFrame())

  ws.on('message', async (raw) => {
    let msg
    try {
      msg = JSON.parse(String(raw))
    } catch {
      return
    }
    switch (msg.cmd) {
      case 'turn': {
        // The real server announces each call twice: the provider phase
        // first — identity only, because no fragment of a JSON object
        // parses — then the execution phase with the input complete.
        const useStart = (id, name) =>
          send({ type: 'tool_use_start', tool_id: id, tool_name: name })
        // A slash-command turn never reaches the LLM: the real server
        // diverts /compact to the slash dispatcher, which answers with a
        // broadcast hello replay (folded transcript, fresh usage) followed
        // by a notice — the contract the context pill relies on.
        if (msg.input.trim() === '/compact') {
          const before = session.context_usage_pct
          // compact_to_pct is the set_context backdoor's knob for landing a
          // compact above the 50% gate (sticky-tooltip regression) — the
          // default lands below it, which disables the pill.
          session.context_usage_pct = session.compact_to_pct ?? COMPACT_TO_PCT
          broadcast(helloFrame())
          broadcast({
            type: 'notice',
            message: `Compacted context: 14 → 2 messages (${before}% → ${session.context_usage_pct}% of context window).`,
          })
          break
        }
        // /clear [title] swaps in a fresh conversation and broadcasts a full
        // hello replay whose transcript is empty.  The title names the
        // conversation being LEFT — the archived one, never the fresh one it
        // activates — so a new conversation always starts untitled.  An
        // empty conversation is renamed in place rather than archived.
        if (msg.input.trim() === '/clear' || msg.input.trim().startsWith('/clear ')) {
          const title = msg.input.trim().slice('/clear'.length).trim() || null
          if (title) conversation = { ...conversation, title }
          if (transcript.length) {
            conversation = {
              id: `conv-${conversation.sequence_num + 1}`,
              sequence_num: conversation.sequence_num + 1,
              title: null,
            }
            transcript = []
          }
          pendingAsk = null
          pendingPlan = null
          pendingPlanInput = null
          broadcast(helloFrame())
          broadcast({
            type: 'notice',
            message: 'Started new conversation. Your previous conversation was archived.',
          })
          break
        }
        // First turn gates on a Bash call; later turns stream and finish —
        // the harness needs a plain send (no ask) to test the send-pin alone.
        const gate = msg.input.startsWith('gate')
        // A "script" turn is the same shell gate holding a call whose content
        // block cannot fit the six lines the card shows — the cap, the
        // scrollbar under it, and the card's height change at the console's
        // bottom edge all need a command that overflows.
        const script = msg.input.startsWith('script')
        // A "think" turn streams reasoning before its answer, the way a
        // thinking-mode model does.  The hold keeps the card open long
        // enough for the harness to see "Thinking…" and its live position;
        // the finished entry is logged so a reload replays the same card.
        // "think slow:" holds longer, for the phase-20 copy check that has to
        // expand the card while it is still open.
        const think = msg.input.startsWith('think')
        const thinkHold = msg.input.startsWith('think slow') ? 2000 : THINK_HOLD_MS
        // A "fail" turn is the one producer of the gutter's ✗: a tool call
        // that ends with success:false.  The seed only ever succeeds, and
        // the gate path is always approved and always returns a result.
        const fail = msg.input.startsWith('fail')
        // A "long" turn streams past a screenful.  That is where the console's
        // top float earns its keep — the prompt that asked for the answer is
        // off the top while the answer is still arriving — and a plain turn's
        // 26 lines end just short of it, at the tail where the harness has to
        // see the difference.
        const long = msg.input.startsWith('long')
        // A "slow" turn spaces the generic answer's chunks, so the harness can
        // observe the assistant block while it is still streaming (the normal
        // burst lands in one synchronous loop with no window to inspect).
        const slow = msg.input.startsWith('slow')
        // A "code" turn answers with one fenced block, for the code block's
        // own copy action below the rendered answer.
        const code = msg.input.startsWith('code')
        // A "shell" turn runs one long shell call — the card's three-line
        // clip, its copy button and its open-in-editor path all need a call
        // that overflows the clip on both sides.
        const shell = msg.input.startsWith('shell')
        // A "grep" turn runs one long search call — the search card's clip,
        // its single OUT row and its open-in-editor path all need matches
        // that overflow the three lines the card shows.
        const grep = msg.input.startsWith('grep')
        // A "glob" turn is the same card with a result that fits: one OUT
        // row that stays plain text.  It also pins the second name mapping.
        const glob = msg.input.startsWith('glob')
        // A "git" turn runs two git calls back to back — a status that
        // overflows the clip and a log that fits — so one turn covers both
        // readings of a single OUT row, and two names off the table.
        const git = msg.input.startsWith('git')
        // A "files" turn runs the three file calls back to back — a read, an
        // edit, and a write that lands — plus a write that failed, whose
        // path has nothing behind it to open.
        const files = msg.input.startsWith('files')
        // An "overwrite" turn is the file rule read from the other side: a
        // write over a file that is already there, held at a gate so the
        // title can be seen opening it before the call has run, and a read
        // of a path with nothing behind it, which is plain text.
        const overwrite = msg.input.startsWith('overwrite')
        // An "editwait" turn holds an edit at a gate, so the card's title
        // can be clicked before the call runs (old_string selected) and
        // again after approval (new_string selected).
        const editwait = msg.input.startsWith('editwait')
        // A "sedit" turn changes mock-b through a shell call instead of a
        // file tool, so only the editor's turn-end sweep can refresh it.
        const sedit = msg.input.startsWith('sedit')
        // A "plan" turn calls propose_plan and holds at the ordinary tool
        // gate — the answer_tool handler below streams the execution beats.
        const planTurn = msg.input.startsWith('plan')
        // An "ask" turn opens the tabbed ask_user card and holds for the
        // answer — the real loop's ordinary agent_paused prompt, carrying
        // questions instead of an approve/deny choice.
        const ask = msg.input.startsWith('ask')
        // The real server auto-titles a conversation from the first user
        // input of its first turn, before the state change whose observer
        // re-broadcasts session_info — so a live header follows untitled →
        // titled without a reload.
        if (!conversation.title) {
          conversation = { ...conversation, title: msg.input.trim().slice(0, MAX_TITLE_LENGTH) }
          broadcast(sessionInfoFrame())
        }
        send({ type: 'turn_started' })
        if (ask) {
          send({ type: 'content_delta', text_delta: 'I need a decision first.\n' })
          const questions = QUESTION_PAUSE.prompt.choices.data
          useStart(QUESTION_TOOL_ID, 'ask_user')
          send({
            type: 'tool_call_start',
            tool_id: QUESTION_TOOL_ID,
            tool_name: 'ask_user',
            input: { questions },
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
          })
          pendingAsk = QUESTION_PAUSE
          send(pendingAsk)
          break // holds for answer_tool, like the tool gate
        }
        if (planTurn) {
          const planId = `plan-mock-${++planSeq}`
          const input = { title: PLAN_TITLE, plan_markdown: PLAN_MARKDOWN }
          send({ type: 'content_delta', text_delta: 'putting a plan together\n' })
          useStart(planId, 'propose_plan')
          send({
            type: 'tool_call_start',
            tool_id: planId,
            tool_name: 'propose_plan',
            input,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
          })
          pendingPlanInput = input
          pendingPlan = {
            type: 'agent_paused',
            tool_id: planId,
            prompt: {
              title: 'Approve this plan?',
              content: PLAN_MARKDOWN,
              description: PLAN_TITLE,
              choices: PLAN_CHOICES,
              content_format: 'markdown',
            },
          }
          send(pendingPlan)
          break // holds for answer_tool, like any tool gate
        }
        if (fail) {
          send({ type: 'content_delta', text_delta: 'running the failing call\n' })
          useStart('t2', 'shell')
          send({
            type: 'tool_call_start',
            tool_id: 't2',
            tool_name: 'shell',
            input: { description: 'run the failing command', command: 'false' },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't2',
            tool_name: 'shell',
            input: { description: 'run the failing command', command: 'false' },
            result: {
              success: false,
              output: null,
              error: 'exit status 1',
              checkpoint_id: null,
              metadata: null,
            },
          })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (shell) {
          send({ type: 'content_delta', text_delta: 'counting the Python files\n' })
          useStart('t3', 'shell')
          send({
            type: 'tool_call_start',
            tool_id: 't3',
            tool_name: 'shell',
            input: { description: SHELL_DESCRIPTION, command: SHELL_COMMAND },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't3',
            tool_name: 'shell',
            input: { description: SHELL_DESCRIPTION, command: SHELL_COMMAND },
            result: {
              success: true,
              output: SHELL_OUTPUT,
              error: null,
              checkpoint_id: null,
              metadata: { command: SHELL_COMMAND, returncode: 0, cwd: '/tmp' },
            },
          })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (grep) {
          send({ type: 'content_delta', text_delta: 'searching for the search root\n' })
          useStart('t4', 'grep')
          send({
            type: 'tool_call_start',
            tool_id: 't4',
            tool_name: 'grep',
            input: { description: GREP_DESCRIPTION, pattern: GREP_PATTERN },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't4',
            tool_name: 'grep',
            input: {
              description: GREP_DESCRIPTION,
              pattern: GREP_PATTERN,
              path: '.',
              max_results: 100,
              ignore_case: false,
            },
            result: {
              success: true,
              output: GREP_OUTPUT,
              error: null,
              checkpoint_id: null,
              // What the real Grep returns, capped and count in step: nothing
              // renders metadata today, but `truncated` has to agree with the
              // output, which carries no "more matches not shown" line.
              metadata: {
                match_count: GREP_MATCH_COUNT,
                pattern: GREP_PATTERN,
                path: '/tmp',
                truncated: false,
              },
            },
          })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (glob) {
          send({ type: 'content_delta', text_delta: 'listing the tools\n' })
          useStart('t5', 'glob')
          send({
            type: 'tool_call_start',
            tool_id: 't5',
            tool_name: 'glob',
            input: { description: GLOB_DESCRIPTION, pattern: GLOB_PATTERN },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't5',
            tool_name: 'glob',
            input: { description: GLOB_DESCRIPTION, pattern: GLOB_PATTERN, path: 'toddler' },
            result: {
              success: true,
              output: GLOB_OUTPUT,
              error: null,
              checkpoint_id: null,
              metadata: { match_count: 2, pattern: GLOB_PATTERN, path: '/tmp', truncated: false },
            },
          })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (git) {
          send({ type: 'content_delta', text_delta: 'checking the working tree\n' })
          useStart('t6', 'git_status')
          send({
            type: 'tool_call_start',
            tool_id: 't6',
            tool_name: 'git_status',
            input: { description: GIT_STATUS_DESCRIPTION },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't6',
            tool_name: 'git_status',
            input: { description: GIT_STATUS_DESCRIPTION },
            result: {
              success: true,
              output: GIT_STATUS_OUTPUT,
              error: null,
              checkpoint_id: null,
              metadata: { repo_path: '/tmp' },
            },
          })
          useStart('t7', 'git_log')
          send({
            type: 'tool_call_start',
            tool_id: 't7',
            tool_name: 'git_log',
            input: { description: GIT_LOG_DESCRIPTION, max_count: 20, oneline: true },
          })
          send({
            type: 'tool_call_end',
            tool_id: 't7',
            tool_name: 'git_log',
            input: { description: GIT_LOG_DESCRIPTION, max_count: 20, oneline: true },
            result: {
              success: true,
              output: GIT_LOG_OUTPUT,
              error: null,
              checkpoint_id: null,
              metadata: { repo_path: '/tmp', max_count: 20 },
            },
          })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (files) {
          send({ type: 'content_delta', text_delta: 'reading and writing\n' })
          // Five calls of one shape, so the frames are written once.  Each
          // lands in the transcript as well, which is where a reload's hello
          // replays them from — with the same resolved paths the live frame
          // carried, since the real server recomputes them rather than
          // storing them.
          const call = (id, name, input, result) => {
            const paths = cardPaths(input.file_path)
            useStart(id, name)
            send({
              type: 'tool_call_start',
              tool_id: id,
              tool_name: name,
              input,
              // The real server resolves the card's file on the execution
              // start frame too — the loop hands the call over with its
              // input already complete, before any gate — so the card names
              // the file (and marks it external) while it is still in flight.
              ...paths,
            })
            send({
              type: 'tool_call_end',
              tool_id: id,
              tool_name: name,
              input,
              ...paths,
              result,
            })
            transcript.push({
              role: 'tool',
              tool_id: id,
              tool_name: name,
              input,
              ...paths,
              result,
            })
          }
          transcript.push({ role: 'assistant', content: 'reading and writing' })
          call('t8', 'read_file',
            { description: READ_DESCRIPTION, file_path: READ_PATH },
            {
              success: true,
              output: READ_OUTPUT,
              error: null,
              checkpoint_id: null,
              metadata: { path: READ_PATH, total_lines: MOCK_A_LINES.length },
            })
          call('t9', 'edit_file',
            {
              description: EDIT_DESCRIPTION,
              file_path: READ_PATH,
              old_string: EDIT_OLD,
              new_string: EDIT_NEW,
            },
            {
              success: true,
              output: `Replaced 1 occurrence(s) in ${READ_PATH}.`,
              error: null,
              checkpoint_id: null,
              metadata: {
                path: READ_PATH,
                occurrences_replaced: 1,
                replace_all: false,
                line_start: 1,
                column_start: 0,
              },
            })
          // The mock holds no edit engine; make the served file reflect the
          // call it just claimed to have run, so a click on the card's title
          // finds new_string in the editor.
          FILES.set('mock-a.md', `${EDIT_NEW}\n`)
          call('t10', 'write_file',
            {
              description: WRITE_DESCRIPTION,
              file_path: WRITE_PATH,
              content: '# mock B\n\nsecond seeded file\n',
            },
            {
              success: true,
              output: `Wrote 29 bytes to ${WRITE_PATH}.`,
              error: null,
              checkpoint_id: null,
              metadata: { path: WRITE_PATH, bytes: 29 },
            })
          // The one write that did not land: its path is named, and there is
          // nothing behind it to open.
          call('t11', 'write_file',
            {
              description: FAILED_WRITE_DESCRIPTION,
              file_path: FAILED_WRITE_PATH,
              content: '# mock C\n',
            },
            {
              success: false,
              output: null,
              error: `Failed to write ${FAILED_WRITE_PATH}: read-only file system`,
              checkpoint_id: null,
              metadata: null,
            })
          // A read of a file the served root cannot hold: no relative path
          // reaches the card, so its title names the file by the absolute
          // path it resolved to — and opens it read-only.  This one holds at
          // a gate, so the harness can see the card say all that while the
          // call has not been allowed to run yet; answer_tool finishes it.
          pendingFileCall = {
            tool_id: FILE_GATE_ID,
            tool_name: 'read_file',
            input: { description: OUTSIDE_DESCRIPTION, file_path: OUTSIDE_PATH },
            paths: cardPaths(OUTSIDE_PATH),
            result: {
              success: true,
              output: '1\t# notes\n2\toutside the repo\n',
              error: null,
              checkpoint_id: null,
              metadata: { path: OUTSIDE_PATH, total_lines: 2 },
            },
          }
          useStart(FILE_GATE_ID, 'read_file')
          send({
            type: 'tool_call_start',
            tool_id: FILE_GATE_ID,
            tool_name: 'read_file',
            input: pendingFileCall.input,
            ...pendingFileCall.paths,
          })
          send({
            type: 'agent_paused',
            tool_id: FILE_GATE_ID,
            prompt: {
              title: GATE_TITLES.read_file,
              content: null,
              description: OUTSIDE_DESCRIPTION,
              choices: GATE_CHOICES,
            },
          })
          break
        }
        if (overwrite) {
          send({ type: 'content_delta', text_delta: 'rewriting it\n' })
          transcript.push({ role: 'assistant', content: 'rewriting it' })
          // The rule is about the file, not the tool: this read names a path
          // no file stands at, so its title is plain text with the path on
          // its hover — the same reading a write that failed gets, from a
          // call that never had anything to land on.
          const gone = {
            description: MISSING_DESCRIPTION,
            file_path: MISSING_PATH,
          }
          const gonePaths = cardPaths(MISSING_PATH)
          useStart('t13', 'read_file')
          send({
            type: 'tool_call_start',
            tool_id: 't13',
            tool_name: 'read_file',
            input: gone,
            ...gonePaths,
          })
          const goneResult = {
            success: false,
            output: null,
            error: `File not found: ${MISSING_PATH}`,
            checkpoint_id: null,
            metadata: null,
          }
          send({
            type: 'tool_call_end',
            tool_id: 't13',
            tool_name: 'read_file',
            input: gone,
            ...gonePaths,
            result: goneResult,
          })
          transcript.push({
            role: 'tool',
            tool_id: 't13',
            tool_name: 'read_file',
            input: gone,
            ...gonePaths,
            result: goneResult,
          })
          // …and the write over a file that IS there, held at its gate: the
          // title opens the very file this call is about to replace, which
          // is what a reader wants while deciding whether to let it.
          pendingFileCall = {
            tool_id: OVERWRITE_GATE_ID,
            tool_name: 'write_file',
            input: {
              description: OVERWRITE_DESCRIPTION,
              file_path: WRITE_PATH,
              content: OVERWRITE_CONTENT,
            },
            paths: cardPaths(WRITE_PATH),
            result: {
              success: true,
              output: `Wrote 41 bytes to ${WRITE_PATH}.`,
              error: null,
              checkpoint_id: null,
              metadata: { path: WRITE_PATH, bytes: 41 },
            },
            // Approving is the write: the served file now holds what the
            // card said it wrote, so an open editor tab must refresh.
            apply: () => FILES.set('mock-b.md', OVERWRITE_CONTENT),
          }
          useStart(OVERWRITE_GATE_ID, 'write_file')
          send({
            type: 'tool_call_start',
            tool_id: OVERWRITE_GATE_ID,
            tool_name: 'write_file',
            input: pendingFileCall.input,
            ...pendingFileCall.paths,
          })
          send({
            type: 'agent_paused',
            tool_id: OVERWRITE_GATE_ID,
            prompt: {
              title: GATE_TITLES.write_file,
              content: null,
              description: OVERWRITE_DESCRIPTION,
              choices: GATE_CHOICES,
            },
          })
          break
        }
        if (editwait) {
          send({ type: 'content_delta', text_delta: 'editing the gated file\n' })
          transcript.push({ role: 'assistant', content: 'editing the gated file' })
          const input = {
            description: EDIT_D_DESCRIPTION,
            file_path: EDIT_D_PATH,
            old_string: EDIT_D_OLD,
            new_string: EDIT_D_NEW,
          }
          const paths = cardPaths(EDIT_D_PATH)
          useStart(EDIT_GATE_ID, 'edit_file')
          send({
            type: 'tool_call_start',
            tool_id: EDIT_GATE_ID,
            tool_name: 'edit_file',
            input,
            ...paths,
          })
          pendingFileCall = {
            tool_id: EDIT_GATE_ID,
            tool_name: 'edit_file',
            input,
            paths,
            result: {
              success: true,
              output: `Replaced 1 occurrence(s) in ${EDIT_D_PATH}.`,
              error: null,
              checkpoint_id: null,
              metadata: {
                path: EDIT_D_PATH,
                occurrences_replaced: 1,
                replace_all: false,
                line_start: MOCK_D_LINE_START,
                column_start: 0,
              },
            },
            // Approval is the "edit": the file the editor reads on the next
            // click now holds the replacement.
            apply: () => FILES.set('mock-d.md', MOCK_D_POST),
          }
          send({
            type: 'agent_paused',
            tool_id: EDIT_GATE_ID,
            prompt: {
              title: 'Allow edit this file?',
              content: null,
              description: EDIT_D_PATH,
              choices: GATE_CHOICES,
            },
          })
          break
        }
        if (sedit) {
          send({ type: 'content_delta', text_delta: 'editing with sed\n' })
          transcript.push({ role: 'assistant', content: 'editing with sed' })
          const input = {
            description: 'rewrite the seeded file in place',
            command: `sed -i 's/rewritten/sed-edited/' ${WRITE_PATH}`,
          }
          useStart('t16', 'shell')
          send({
            type: 'tool_call_start',
            tool_id: 't16',
            tool_name: 'shell',
            input,
          })
          const result = {
            success: true,
            output: '',
            error: null,
            checkpoint_id: null,
            metadata: null,
          }
          send({
            type: 'tool_call_end',
            tool_id: 't16',
            tool_name: 'shell',
            input,
            result,
          })
          transcript.push({
            role: 'tool',
            tool_id: 't16',
            tool_name: 'shell',
            input,
            // A shell call names no file — the same empty path slots the
            // real transcript serializer fills.
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result,
          })
          // The shell command's effect, applied before the turn ends: no
          // write tool named this file, so only the sweep will see it.
          FILES.set('mock-b.md', SEDITED_CONTENT)
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        if (think) {
          for (const fragment of THINK_FRAGMENTS) {
            send({ type: 'reasoning_delta', text_delta: fragment })
          }
          await new Promise((resolve) => setTimeout(resolve, thinkHold))
        }
        let content = ''
        if (code) {
          content = CODE_ANSWER
          send({ type: 'content_delta', text_delta: content })
        } else {
          const chunks = long ? 60 : 26
          for (let i = 0; i < chunks; i++) {
            const chunk = `more streaming output chunk ${i}\n`
            content += chunk
            send({ type: 'content_delta', text_delta: chunk })
            if (slow) await new Promise((resolve) => setTimeout(resolve, 40))
          }
        }
        if (!gate && !script) {
          if (think) {
            transcript.push({ role: 'assistant', content, reasoning: THINK_REASONING })
          }
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        // One shell gate, two commands: the plain one whose content block is
        // a single line, and the script whose twelve lines are what the
        // card's six-line cap and its scrollbar exist for.  Both are held by
        // the same pending call, so either answer finishes the right one.
        pendingShellCall = script
          ? { description: SCRIPT_DESCRIPTION, command: SCRIPT_COMMAND }
          : { description: 'list the files', command: 'ls -la' }
        useStart('t1', 'shell')
        send({
          type: 'tool_call_start',
          tool_id: 't1',
          tool_name: 'shell',
          input: pendingShellCall,
        })
        send({
          type: 'agent_paused',
          tool_id: 't1',
          prompt: {
            title: GATE_TITLES.shell,
            content: pendingShellCall.command,
            description: pendingShellCall.description,
            choices: GATE_CHOICES,
          },
        })
        break
      }
      case 'answer_tool': {
        const answers = Array.isArray(msg.answers) ? msg.answers : null

        if (pendingAsk) {
          const questions = pendingAsk.prompt.choices.data
          const valid = answers
            && msg.tool_id === pendingAsk.tool_id
            && answers.length === questions.length
            && answers.every((answer, i) => {
              if (
                !Number.isInteger(answer?.choice)
                || answer.choice < 0
                || answer.choice >= questions[i].choices.length
                || (answer.content != null && typeof answer.content !== 'string')
              ) return false
              const row = questions[i].choices[answer.choice]
              const text = (answer.content ?? '').trim()
              // The Other row needs words; a plain row takes none.
              return row.takes_input ? text !== '' : text === ''
            })
          if (!valid) {
            send({ type: 'ack', cmd: 'answer_tool', accepted: false })
            break
          }
          const input = { questions }
          const result = {
            success: true,
            output: 'The user answered your questions.',
            error: null,
            checkpoint_id: null,
            metadata: { questions, answers },
          }
          pendingAsk = null
          send({ type: 'ack', cmd: 'answer_tool', accepted: true })
          broadcast({
            type: 'tool_call_end',
            tool_id: QUESTION_TOOL_ID,
            tool_name: 'ask_user',
            input,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result,
          })
          // The record a reload replays: the real server pairs the stored
          // tool use with its result metadata.
          transcript.push({
            role: 'tool',
            tool_id: QUESTION_TOOL_ID,
            tool_name: 'ask_user',
            input,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result,
          })
          send({ type: 'content_delta', text_delta: 'thanks — continuing\n' })
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }

        if (pendingPlan) {
          const rows = pendingPlan.prompt.choices.data
          const picked = answers && answers.length === 1 ? answers[0] : null
          const row = picked
            && Number.isInteger(picked.choice)
            && picked.choice >= 0
            && picked.choice < rows.length
            && (picked.content == null || typeof picked.content === 'string')
            ? rows[picked.choice]
            : null
          if (!row || msg.tool_id !== pendingPlan.tool_id) {
            send({ type: 'ack', cmd: 'answer_tool', accepted: false })
            break
          }
          const input = pendingPlanInput
          const toolId = pendingPlan.tool_id
          pendingPlan = null
          pendingPlanInput = null
          send({ type: 'ack', cmd: 'answer_tool', accepted: true })
          const approved = row.level === 'approve'
          const feedback = (picked.content ?? '').trim()
          const result = approved
            ? {
                success: true,
                output: `The user approved this plan: ${PLAN_TITLE}. Execute it now, in order.`,
                error: null,
                checkpoint_id: null,
                metadata: null,
              }
            : {
                success: false,
                output: null,
                error: row.level === 'feedback'
                  ? 'The user did not approve this call; it was not executed. '
                    + `They asked you to change it: ${feedback}`
                  : 'User denied permission to execute this tool.',
                checkpoint_id: null,
                metadata: null,
              }
          send({
            type: 'tool_call_end',
            tool_id: toolId,
            tool_name: 'propose_plan',
            input,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result,
          })
          transcript.push({
            role: 'tool',
            tool_id: toolId,
            tool_name: 'propose_plan',
            input,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result,
          })
          if (approved) {
            const beats = [
              {
                text: 'step 1: reading search.py\n',
                todos: [
                  { content: PLAN_STEPS[0].description, status: 'in_progress' },
                  { content: PLAN_STEPS[1].description, status: 'pending' },
                ],
              },
              {
                text: 'step 1 done; step 2: moving it\n',
                todos: [
                  { content: PLAN_STEPS[0].description, status: 'completed' },
                  { content: PLAN_STEPS[1].description, status: 'in_progress' },
                ],
              },
              {
                text: 'both steps done\n',
                todos: [
                  { content: PLAN_STEPS[0].description, status: 'completed' },
                  { content: PLAN_STEPS[1].description, status: 'completed' },
                ],
              },
            ]
            for (const beat of beats) {
              send({ type: 'content_delta', text_delta: beat.text })
              send({ type: 'todo_update', todos: beat.todos })
              await new Promise((resolve) => setTimeout(resolve, 120))
            }
          }
          send({
            type: 'agent_finished',
            reason: approved ? 'completed' : 'Plan rejected by user.',
            usage: null,
            stopped: !approved,
          })
          send({ type: 'state', busy: false })
          break
        }

        // A tool gate: exactly one answer, naming one of the gate's rows.
        const picked = answers && answers.length === 1 ? answers[0] : null
        const row = picked
          && Number.isInteger(picked.choice)
          && picked.choice >= 0
          && picked.choice < GATE_CHOICES.data.length
          && (picked.content == null || typeof picked.content === 'string')
          ? GATE_CHOICES.data[picked.choice]
          : null
        if (!row) {
          send({ type: 'ack', cmd: 'answer_tool', accepted: false })
          break
        }
        const denied = row.level !== 'approve'
        // The feedback row is a box in the card; what the user typed is
        // the refusal's reason, the way the real loop carries it back.
        const feedback = row.level === 'feedback'
          ? (picked.content ?? '').trim()
          : ''
        const deniedError = feedback
          ? `the user denied the call: ${feedback}`
          : 'the user denied the call'
        send({ type: 'ack', cmd: 'answer_tool', accepted: true })
        if (pendingFileCall && msg.tool_id === pendingFileCall.tool_id) {
          // A gated file call — the outside read, the write over a file
          // that is already there, or the gated edit: either answer settles
          // it and ends its turn, a deny with the result a refusal produces.
          // An approval first applies whatever the call's effect on the
          // served files is (the gated edit rewrites its fixture).
          if (!denied) pendingFileCall.apply?.()
          const result = denied
            ? {
                success: false,
                output: null,
                error: deniedError,
                checkpoint_id: null,
                metadata: null,
              }
            : pendingFileCall.result
          const call = {
            tool_id: pendingFileCall.tool_id,
            tool_name: pendingFileCall.tool_name,
            input: pendingFileCall.input,
            ...pendingFileCall.paths,
          }
          send({ type: 'tool_call_end', ...call, result })
          transcript.push({ role: 'tool', ...call, result })
          pendingFileCall = null
          send({ type: 'agent_finished', reason: 'completed', usage: null })
          send({ type: 'state', busy: false })
          break
        }
        // Either answer settles the shell gate: a denial reads as one, the
        // way the file gates' denials do, so a test can tell which row was
        // answered — and a feedback answer carries the typed correction.
        send({
          type: 'tool_call_end',
          tool_id: 't1',
          tool_name: 'shell',
          input: pendingShellCall,
          result: denied
            ? {
                success: false,
                output: null,
                error: deniedError,
                checkpoint_id: null,
                metadata: null,
              }
            : { success: true, output: 'ok\n', error: null, checkpoint_id: null, metadata: null },
        })
        send({ type: 'content_delta', text_delta: 'done.\n' })
        send({ type: 'agent_finished', reason: 'completed', usage: null })
        send({ type: 'state', busy: false })
        break
      }
      case 'cancel':
        send({ type: 'ack', cmd: 'cancel', accepted: true })
        // The real repair answers a dangling call with a cancelled result
        // before the turn ends, and persists it; the replay carries that.
        if (pendingPlan && pendingPlanInput) {
          transcript.push({
            role: 'tool',
            tool_id: pendingPlan.tool_id,
            tool_name: 'propose_plan',
            input: pendingPlanInput,
            path: null,
            path_abs: null,
            path_named: null,
            path_symlink: false,
            path_is_file: false,
            result: {
              success: false,
              output: null,
              error: 'The user cancelled this tool call. It was not executed.',
              checkpoint_id: null,
              metadata: null,
            },
          })
        }
        pendingAsk = null
        pendingPlan = null
        pendingPlanInput = null
        send({ type: 'turn_cancelled' })
        // Mirrors the real contract: cancel_turn() persists the repair
        // marker, then the runner's finally broadcasts busy:false.
        transcript.push({
          role: 'user',
          content: '[The previous turn was cancelled by the user.]',
          fold: 'cancelled',
        })
        send({ type: 'state', busy: false })
        break
      case 'ping':
        send({ type: 'pong' })
        break
      case 'rename_conversation': {
        // Mirrors the real command: strip and clamp like the auto-title,
        // refuse an empty one, ack the caller, then broadcast the metadata
        // so every tab relabels its header without a hello replay.
        const title = typeof msg.title === 'string' ? msg.title.trim().slice(0, MAX_TITLE_LENGTH) : ''
        if (!title) {
          send({
            type: 'error',
            code: 'invalid_title',
            message: 'A conversation title cannot be empty.',
          })
          break
        }
        conversation = { ...conversation, title }
        send({ type: 'ack', cmd: 'rename_conversation', accepted: true })
        broadcast(sessionInfoFrame())
        break
      }
      case 'set_mode':
        session.permission_mode = msg.mode
        broadcast(sessionInfoFrame())
        break
      // The picker's two commands.  Both validate, ack the caller and
      // broadcast session_info — the real handlers' shape (ws.py), so a
      // test can await the round trip on an ack before asserting.
      case 'set_model': {
        const slot = session.model_slots.find((s) => s.name === msg.slot)
        if (!slot) {
          send({
            type: 'error',
            code: 'invalid_slot',
            message: 'slot must be one of default, pro, flash.',
          })
          break
        }
        mutations.push({ cmd: 'set_model', slot: msg.slot })
        session.model = slot.spec
        // The slot is stamped even when the spec does not move — that is
        // the whole point of storing it.
        session.model_slot = slot.name
        send({ type: 'ack', cmd: 'set_model', accepted: true })
        broadcast(sessionInfoFrame())
        break
      }
      case 'set_effort': {
        if (!EFFORT_TIERS.includes(msg.tier)) {
          send({
            type: 'error',
            code: 'invalid_effort',
            message: `unknown effort tier: ${msg.tier}`,
          })
          break
        }
        mutations.push({ cmd: 'set_effort', tier: msg.tier })
        session.effort = msg.tier
        send({ type: 'ack', cmd: 'set_effort', accepted: true })
        // The ack still goes out: only the broadcast every tab follows is
        // held, and only when a test asked for it (see hold_effort_echo).
        if (holdingEffortEcho) heldEffortEcho = sessionInfoFrame()
        else broadcast(sessionInfoFrame())
        break
      }
      case 'hold_effort_echo': {
        // Test-only backdoor: park the next set_effort session_info behind
        // an explicit release.  With it parked, the tier on screen can only
        // be the client's own — the server has not said anything yet — and
        // releasing replays exactly what it would have broadcast.
        holdingEffortEcho = Boolean(msg.hold)
        if (!holdingEffortEcho && heldEffortEcho) {
          broadcast(heldEffortEcho)
          heldEffortEcho = null
        }
        send({ type: 'ack', cmd: 'hold_effort_echo', accepted: true })
        break
      }
      case 'set_busy': {
        // Test-only backdoor: hold the app busy without a turn in flight, so
        // the input bar stays mounted (a real turn's tool gate *replaces* the
        // bar, which is exactly the state the busy assertions cannot use).
        // The runner's own frame is `state {busy}`, which is what this sends.
        send({ type: 'ack', cmd: 'set_busy', accepted: true })
        broadcast({ type: 'state', busy: Boolean(msg.busy) })
        break
      }
      case 'retarget_slot': {
        // Test-only backdoor: point a slot at a different model, the way
        // restarting the server with a new TODDLER_<SLOT>_MODEL would.  The
        // conversation's own model and slot are deliberately untouched —
        // that divergence is what the picker has to survive.
        const slot = session.model_slots.find((s) => s.name === msg.slot)
        if (!slot) {
          send({ type: 'error', code: 'invalid_slot', message: 'unknown slot' })
          break
        }
        slot.spec = String(msg.spec)
        send({ type: 'ack', cmd: 'retarget_slot', accepted: true })
        broadcast(sessionInfoFrame())
        break
      }
      case 'force_effort': {
        // Test-only backdoor: write a tier straight into the session, the
        // way a bad TODDLER_EFFORT_LEVEL does.  Nothing validates that
        // setting, so an unrecognized tier really can reach a conversation
        // row — and the picker has to render it rather than fall over.
        session.effort = String(msg.tier)
        send({ type: 'ack', cmd: 'force_effort', accepted: true })
        broadcast(sessionInfoFrame())
        break
      }
      case 'get_mutations':
        send({
          type: 'ack',
          cmd: 'get_mutations',
          accepted: true,
          mutations: [...mutations],
        })
        break
      case 'set_context': {
        // Test-only backdoor: step context_usage_pct across the pill's 50%
        // clickability gate.  compact_to sets where the *next* /compact
        // lands, letting a test click that leaves the pill enabled and
        // focused.  The real server can't be told to lie, but it does
        // broadcast session_info on every state change — same shape.
        const pct = Number(msg.pct)
        const land = msg.compact_to === undefined ? undefined : Number(msg.compact_to)
        if (!Number.isFinite(pct) || (land !== undefined && !Number.isFinite(land))) break
        session.context_usage_pct = pct
        if (land !== undefined) session.compact_to_pct = land
        send({ type: 'ack', cmd: 'set_context', accepted: true })
        broadcast(sessionInfoFrame())
        break
      }
      default:
        break
    }
  })
})

server.listen(PORT, () => console.log(`mock server on :${PORT}`))
