import type {
  Block,
  EditSelection,
  Question,
  TabEntry,
  ToolResult,
} from './types'
import { basename } from './utils'
import { editDiff, editDiffText, type EditDiffRow } from './diff'

type ToolBlock = Extract<Block, { kind: 'tool' }>

interface CardSpec {
  /** What the reader calls the tool — the backend's `shell` is `Bash`. */
  name: string
  /** The path this call is about: named in the title in place of the
   *  description — by its basename, since the heading is a glance and the
   *  directory is usually the same one the call beside it names — and
   *  opening in the editor on a click.  The click is offered where there
   *  is a file to open, whatever the tool: the frames say so, and no call
   *  is special-cased here. */
  path?: { param: string }
  /** No box at all: a call that has said everything it has to say in its
   *  title.  A read is one — its result is the file, which the title already
   *  opens. */
  titleOnly?: boolean
  /** What this call was told to do, and how its row reads it: the parameter
   *  holding it, the label over it, the language its editor tab opens in,
   *  and whether the value is worth a copy button.  Absent for a call whose
   *  instruction needs no row of its own — a git call says what it did in
   *  its description, and nothing it was passed is worth reading back. */
  input?: {
    param: string
    label: string
    language: string | null
    copy?: boolean
  }
  /** The call's body is the change it makes: the line diff of these two
   *  parameters, printed in place of a result row.  A failed call keeps the
   *  diff — it is what the call tried to do — and adds its reason as the one
   *  OUT row a reader gets. */
  diff?: {
    oldParam: string
    newParam: string
  }
  /** The call's body is the content it writes: every line drawn as an
   *  addition, in place of a result row.  A failed call keeps the content it
   *  tried and adds its reason as the one OUT row a reader gets. */
  content?: {
    param: string
  }
  /** The call carries a markdown document — a plan — that is read in the
   *  editor rather than in the card: the heading's title opens it, and the
   *  success ack is not worth an OUT row.  `param` names the argument. */
  document?: {
    param: string
  }
  /** The parameter carrying the call's own title, where it has one.  The
   *  heading shows it in place of the description parameter. */
  titleParam?: string
  /** The call is a set of single-choice questions: the box is the
   *  questions layout, and the chosen answers come from the result
   *  metadata.  No success OUT row — the chosen rows are the result. */
  questions?: boolean
}

/** The tools whose call reads as a tool card, and what each of them shows.
 *  This map is the whole of the per-tool presentation switch: the name, and
 *  the shape of the box under it.  A tool missing from it still gets a card
 *  — the backend's own name over its result — just not one shaped for it. */
const CARDS = new Map<string, CardSpec>([
  // A shell call's first row is the command itself: shell script, and the
  // one thing the reader is most likely to want to run again.  It is what
  // the call was handed, so it reads as IN beside OUT.
  ['shell', {
    name: 'Bash',
    input: { param: 'command', label: 'IN', language: 'bash', copy: true },
  }],
  // A search's first row is the pattern it was given — plain text, and
  // rarely past the clip, so its row is usually just something to read.
  // Named for what it holds rather than for its place in the pair: PAT says
  // what the row is, where IN would only say where it sits.
  ['grep', {
    name: 'Grep',
    input: { param: 'pattern', label: 'PAT', language: null },
  }],
  ['glob', {
    name: 'Glob',
    input: { param: 'pattern', label: 'PAT', language: null },
  }],
  // A git call reads as its result alone: one OUT row under the title.
  // None of its parameters is the story the way a command or a pattern is —
  // a status has no arguments at all, and a commit's message is already said
  // by the call's own description.
  ['git_status', { name: 'Git status' }],
  ['git_diff', { name: 'Git diff' }],
  ['git_log', { name: 'Git log' }],
  ['git_commit', { name: 'Git commit' }],
  ['git_branch', { name: 'Git branch' }],
  // A read is its title and nothing else: the path identifies it, and the
  // file itself opens in the editor on a click, so a row of content here
  // would only be a worse copy of the pane next door.  A write and an edit
  // show the call's own half of the story instead — the content it wrote,
  // or the change it made — rather than sending the reader to the file to
  // reconstruct it.
  ['read_file', { name: 'Read', titleOnly: true, path: { param: 'file_path' } }],
  ['write_file', {
    name: 'Write',
    path: { param: 'file_path' },
    content: { param: 'content' },
  }],
  ['edit_file', {
    name: 'Edit',
    path: { param: 'file_path' },
    diff: { oldParam: 'old_string', newParam: 'new_string' },
  }],
  // The model's own switch from executing into plan mode.  The call takes
  // no arguments; its ack — the research contract — is the one OUT row.
  ['enter_plan_mode', { name: 'EnterPlanMode' }],
  // A plan call is its own record: the body is the document the user was
  // asked to approve, and the heading names it by its title.  The ack that
  // says "execute it" is not user-facing, so a success adds no OUT row.
  ['propose_plan', {
    name: 'Plan',
    titleParam: 'title',
    document: { param: 'plan_markdown' },
  }],
  // A question call is its own record: the questions and the chosen
  // answers are read from the call's input and result metadata, not from
  // the generic IN/OUT rows.  The interactive ask is the dock card; this
  // is what stays in the transcript.
  ['ask_user', { name: 'Questions', questions: true }],
])

/** Which side of the card a row is, and the key its editor tab is filed
 *  under. */
export type ToolSide = 'in' | 'out'

/** One row of the box.  The card is a list of these, which is what lets one
 *  component draw a command and a pattern, a single row or a pair: the row
 *  carries its own label, so the box holds whatever its tool's spec asks
 *  for. */
export interface ToolCardRow {
  side: ToolSide
  /** The row's label, spelled by the shared section-title rule. */
  label: string
  text: string
  /** The language for this row's editor tab; null is plain text. */
  language: string | null
  /** Offer the copy button — the command, and nothing else. */
  copy?: boolean
  /** The text is a failure, which tints it. */
  error?: boolean
}

/** One question in an ask_user card: the tool's question plus the chosen
 *  choice index (null while the call waits, or after a failure) and what
 *  the user typed into the Other row, when that is the chosen one. */
export type ToolCardQuestion = Question & {
  answer: number | null
  answerText: string | null
}

export interface ToolCard {
  /** The reader's name for the tool. */
  name: string
  /** The call's own line about what it does; empty when it made none. */
  description: string
  /** The file this call is about, when it is about one: what the title
   *  prints in place of the description, and what it does.  `label` is the
   *  basename the title shows, `target` the name a click hands the editor
   *  (root-relative inside the root, absolute outside), and `abs` the path
   *  the title offers on hover — the file as the call named it, since that
   *  is the spelling whoever asked for it recognises.  `exists` is whether
   *  there is a file at the end of it to open: true is a title that opens,
   *  false a title that only reads, whatever the tool and whenever the
   *  frame that said so arrived.  `external` marks the outside case, whose
   *  tab opens read-only; `symlink` marks a name that reaches its file
   *  through a link, and wears `resolved` on its hover so the two spellings
   *  are not read as two files.  Null for a call that names no file. */
  path: {
    label: string
    target: string | null
    abs: string
    resolved: string
    external: boolean
    symlink: boolean
    exists: boolean
  } | null
  /** Top to bottom: what ran, then what came back — the OUT row joining
   *  the box only once it has. */
  rows: ToolCardRow[]
  /** The call's body, drawn above the rows: an edit's change or a write's
   *  content, as diff-shaped rows.  Null when there is nothing to draw. */
  body: EditDiffRow[] | null
  /** What the body is, so the footer and the opened tab can name it. */
  bodyKind: 'diff' | 'content' | null
  /** The call's markdown document, where it has one (a plan).  It is not
   *  drawn in the card — the heading's title opens it in the editor — but
   *  its presence suppresses the success OUT row. */
  document: string | null
  /** An ask_user call's questions, with the chosen answers once the call
   *  has landed.  Null for every other tool, and null while the call waits:
   *  the dock's card is the live ask, and this one is its record. */
  questions: ToolCardQuestion[] | null
}

/** Read a parameter the model wrote.  Parameters are `unknown` because they
 *  arrive as JSON, and a replayed call may carry none of them. */
function param(block: ToolBlock, key: string): string {
  const value = block.input[key]
  return typeof value === 'string' ? value : ''
}

/** What the OUT row reads, for a call that has a result.
 *
 *  There is no placeholder for the wait: the row is only built when
 *  something came back (below), so this never speaks for a call still
 *  running or one the turn abandoned.  A failure reads its reason where the
 *  tool left one, and says only that it failed when it left none. */
function outputText(result: ToolResult): string {
  if (!result.success) return result.error || result.output || 'tool failed'
  return result.output || '(no output)'
}

/** The card a call reads as: its title, and the rows under it. */
export function toolCard(block: ToolBlock): ToolCard {
  const spec = CARDS.get(block.tool_name)
  const questions = spec?.questions ? questionsFor(block) : null
  const rows: ToolCardRow[] = []
  // The first row is what the call was told to do, where the tool has one
  // worth a row; the second is what came back, where the call has anything
  // to say beyond its title.  A search's other parameters stay unsaid — the
  // call's own description is what names the path and the filter when they
  // matter, and the pattern is the part the reader came to check.
  if (spec?.input) {
    rows.push({
      side: 'in',
      label: spec.input.label,
      text: param(block, spec.input.param),
      language: spec.input.language,
      copy: spec.input.copy,
    })
  }
  // A write's body is the content it writes; an edit's is the change it
  // makes.  Both are drawn even while the call waits at the gate — the
  // input arrives complete in the start frame, and the body is what the
  // reader is being asked to approve.  A failed call keeps it too, with the
  // reason below.
  let body: EditDiffRow[] | null = null
  let bodyKind: ToolCard['bodyKind'] = null
  if (spec?.diff) {
    const oldText = param(block, spec.diff.oldParam)
    const newText = param(block, spec.diff.newParam)
    if (oldText || newText) body = editDiff(oldText, newText)
    if (body) bodyKind = 'diff'
  } else if (spec?.content) {
    const text = param(block, spec.content.param)
    // An empty old side makes every line of the content an addition.
    if (text) body = editDiff('', text)
    if (body) bodyKind = 'content'
  }
  const document = spec?.document
    ? param(block, spec.document.param) || null
    : null
  // The result row is the result, so it appears with one: a call still
  // running holds what it was told to do and nothing else — the gutter's
  // spinner is what says it is live — and a call the turn abandoned never
  // produced a result for a row to hold.  Its ✗ and the fold line above
  // already say how that ended.  A body tool's success is already the body,
  // so its OUT row is the failure reason alone.
  const result = block.result
  const hasBody = !!(spec?.diff || spec?.content || document)
  if (spec?.questions) {
    // The chosen choices are the result; only a failure needs a row.
    if (result && !result.success) {
      rows.push({
        side: 'out',
        label: 'OUT',
        text: outputText(result),
        language: null,
        error: true,
      })
    }
  } else if (hasBody) {
    if (result && !result.success) {
      rows.push({
        side: 'out',
        label: 'OUT',
        text: outputText(result),
        language: null,
        error: true,
      })
    }
  } else if (!spec?.titleOnly && result) {
    rows.push({
      side: 'out',
      label: 'OUT',
      text: outputText(result),
      language: null,
      error: !result.success,
    })
  }
  const named = spec?.path ? param(block, spec.path.param) : ''
  // The name a click hands the editor.  A file inside the root has a
  // root-relative name — the one every pane names a file by — and the
  // server resolves nothing else to one, so the absolute fallback fires
  // only outside the root, where it opens read-only.
  const target = block.path ?? block.path_abs
  return {
    name: spec?.name ?? block.tool_name,
    description: param(block, spec?.titleParam ?? 'description'),
    // A path the model left out is no path: the title falls back to the
    // call's own description rather than showing an empty link.
    //
    // The spellings come from the server, which is the only side that can
    // resolve what the call named: `~` needs the home directory, and a
    // relative path starts at its cwd.  `path_named` is the readable one —
    // the file under the name the call used, which is what the hover shows,
    // where a reader checks a file they may not be able to open — and
    // `path_abs` the resolved one, the fallback for a frame from a server
    // too old to send it.  The title prints the basename either way.  It
    // arrives with the execution `tool_call_start` frame, before the tool
    // runs and before any permission gate, so a card in flight already
    // names its file (and wears the external marker); the provider-phase
    // skeleton has no input at all yet, so its title is the bare tool name.
    //
    // Whether that name is a control is the server's answer too, and the
    // only question here it cannot be asked twice: there is a file at the
    // end of the path, or there is not.  A write creating one is the case
    // that moves — its own result frame is what makes the file exist — and
    // a frame from a server too old to say falls back to plain text, which
    // still hovers the path rather than opening a tab onto a 404.
    path: spec?.path && named
      ? {
        abs: block.path_named ?? block.path_abs ?? named,
        label: basename(block.path_named ?? block.path_abs ?? named),
        resolved: block.path_abs ?? named,
        target,
        external: block.path === null && block.path_abs !== null,
        symlink: block.path_symlink ?? false,
        exists: target !== null && block.path_is_file,
      }
      : null,
    rows,
    body,
    bodyKind,
    document,
    questions,
  }
}

/** The questions an ask_user call asked, with its chosen answers.
 *
 *  The record is drawn only once the call has landed: while the dock is
 *  asking, that card is the live ask and a second copy in the transcript
 *  would only echo it.  The end frame's metadata carries the normalized
 *  questions and the answer indexes; a settled call without them — a turn
 *  cancelled while waiting — still records what was asked from the input.
 *  A malformed frame yields null rather than a half-drawn card. */
function questionsFor(block: ToolBlock): ToolCardQuestion[] | null {
  if (!block.result) return null
  const metadata = block.result.metadata
  const metaQuestions = metadata && Array.isArray(metadata.questions)
    ? metadata.questions
    : null
  const raw = metaQuestions ?? block.input.questions
  if (!Array.isArray(raw) || raw.length === 0) return null

  const answers = metadata && Array.isArray(metadata.answers)
    ? metadata.answers
    : []
  return raw
    .filter(
      (item): item is Record<string, unknown> =>
        typeof item === 'object' && item !== null,
    )
    .map((item, index) => {
      const choices = Array.isArray(item.choices)
        ? item.choices.filter(
          (choice): choice is Record<string, unknown> =>
            typeof choice === 'object' && choice !== null,
        )
        : []
      const answer = answers[index]
      // A stored answer is {choice, content?}; sessions written before
      // that shape hold a bare index, and still replay.
      const stored = answer && typeof answer === 'object' && 'choice' in answer
        ? (answer as { choice?: unknown; content?: unknown })
        : null
      const picked = stored ? stored.choice : answer
      return {
        title: typeof item.title === 'string' ? item.title : '',
        content: typeof item.content === 'string' ? item.content : '',
        choices: choices.map((choice) => ({
          title: typeof choice.title === 'string' ? choice.title : '',
          content: typeof choice.content === 'string' ? choice.content : '',
          takes_input: choice.takes_input === true,
        })),
        answer: typeof picked === 'number' && Number.isInteger(picked)
          ? picked
          : null,
        answerText: stored && typeof stored.content === 'string'
          ? stored.content.trim() || null
          : null,
      }
    })
}

/** A recorded 1-based line or 0-based column, when the tool sent one. */
function recordedPosition(value: unknown, min: number): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= min
    ? value
    : null
}

/** The text a click on the card's file title should reveal: the replacement
 *  once the call has landed, and the text it replaced while the call is
 *  pending, denied, or failed — the file is still the old one then.  Null for
 *  a tool with no diff body, and for an empty replacement (a deletion leaves
 *  no new text to select).
 *
 *  A successful edit's result also records where the replacement starts.
 *  That position is what picks the edited occurrence when new_string already
 *  appears elsewhere in the file; without it the editor falls back to the
 *  first text match. */
export function editSelection(block: ToolBlock): EditSelection | null {
  const spec = CARDS.get(block.tool_name)
  if (!spec?.diff) return null
  const succeeded = block.result?.success === true
  const param = succeeded ? spec.diff.newParam : spec.diff.oldParam
  const value = block.input[param]
  if (typeof value !== 'string' || value.length === 0) return null
  const meta = succeeded ? block.result?.metadata : null
  const line = recordedPosition(meta?.line_start, 1)
  const column = recordedPosition(meta?.column_start, 0)
  const recorded = line !== null && column !== null
  return {
    needle: value,
    line: recorded ? line : null,
    column: recorded ? column : null,
  }
}

/** The editor tab that shows a row in full.
 *
 *  Keyed by the block's id — monotonic per page load, so two clicks on the
 *  same row land on one tab and two different calls never collide. */
export function toolTab(
  block: ToolBlock,
  card: ToolCard,
  row: ToolCardRow,
): Extract<TabEntry, { kind: 'text' }> {
  // A tab names its side only when the card has two of them: `Bash` and
  // `Bash output` — `Grep` and `Grep output` — have to tell each other apart
  // in the strip, where a card with a single row has nothing to be confused
  // with.
  const name =
    card.rows.length > 1
      ? `${card.name}${row.side === 'out' ? ' output' : ''}`
      : card.name
  return {
    kind: 'text',
    id: `tool:${block.id}:${row.side}`,
    title: card.description ? `${name} — ${card.description}` : name,
    language: row.language,
    content: row.text,
  }
}

/** The editor tab a clipped body opens: the whole change an edit made, or the
 *  whole content a write wrote, read by the editor's diff grammar (`-`/`+` at
 *  the line head), which is what colors it.  Keyed by the block's id and a
 *  side no row uses, so it never collides with the failure row's tab. */
export function toolBodyTab(
  block: ToolBlock,
  card: ToolCard,
): Extract<TabEntry, { kind: 'text' }> | null {
  if (!card.body || !card.bodyKind) return null
  const name = card.bodyKind === 'content' ? `${card.name} content` : 'Edit diff'
  return {
    kind: 'text',
    id: `tool:${block.id}:body`,
    title: card.path ? `${name} — ${card.path.label}` : name,
    language: 'diff',
    content: editDiffText(card.body),
  }
}

/** The editor tab a call's markdown document opens as — a plan, rendered
 *  rather than shown verbatim.  Keyed by the call id, so the auto-open on
 *  the start frame and the card's title click land on one tab. */
export function callDocTab(
  toolId: string,
  title: string,
  markdown: string,
): Extract<TabEntry, { kind: 'markdown' }> {
  return {
    kind: 'markdown',
    id: `tool:${toolId}:markdown`,
    title: title || 'Plan',
    content: markdown,
  }
}

/** The document tab a tool card's title opens, or null for a card without
 *  one. */
export function toolDocTab(
  block: ToolBlock,
  card: ToolCard,
): Extract<TabEntry, { kind: 'markdown' }> | null {
  if (!card.document) return null
  return callDocTab(
    block.tool_id, card.description || card.name, card.document,
  )
}
