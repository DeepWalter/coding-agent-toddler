// Headless repro against the mock server:
//  phase 1 — console scrolled to the middle → a tool gate pops → the
//            console must pin to the bottom (the ask wins over atBottom)
//  phase 1.5 — the gate's rows rove with ↑/↓ (wrapping both ways), and
//            Enter resolves the gate keyboard-only
//  phase 2 — after the gate resolves, console scrolled to the middle again
//            → sending a plain message must pin to the bottom too
//  phase 3 — console chrome: no "turn finished" line after a plain turn,
//            a cancelled turn folds (and returns to idle), and the fold
//            replays after reload
//  phase 4 — context pill: disabled hover text explains headroom below 50%
//            usage; past 50% the pill turns into a live /compact button
//            (two-line hover copy) whose click lands the server's hello
//            replay + notice
//  phase 5 — thought blocks: the seeded reasoning replays collapsed and
//            expands to a markdown body in the muted tier — no quote rule,
//            its fenced and inline code rendered and highlighted; a live
//            `think:` turn
//            adds a second block above its bubble, counting tokens while it
//            streams and reading "Thought for …" once agent_finished lands
//            — and a reload replays the same block, body byte-identical
//            but with the live-only readings gone
//  phase 7 — console header: the conversation's title sits on the same row
//            as the explorer's, and follows the live conversation through
//            /clear (fresh, untitled) and the auto-title its first turn gets
//  phase 8 — renaming it in place: hovering lights the title block and its
//            pen, the click opens a selected box sized to the text on the
//            same row, Enter commits (and keeps the transcript), Escape and
//            an empty commit both revert, and the new title survives a reload
//  phase 9 — reloaded file tabs: the tab list a reload restores sits on the
//            same pane-header row as the explorer and console headers and
//            closes cleanly — the tab to the right takes over when the
//            active one goes, and closing the last one empties the pane
//            (header, doc and the stored active tab all go with it)
//  phase 10 — the console's top float: the last input box the fold has
//            reached is echoed over the pane's top edge and follows the
//            scroll, from the moment the box's *top* crosses the fold until
//            the next input reaches the echo's own bottom edge, and stands
//            down at the top of the transcript where there is nothing above
//            to echo.  It holds at the live tail too, which is where a long
//            stream needs it.  An echo taller than three lines is cut there
//            and faded, with a chip that opens the rest of the input and
//            closes it again
//  phase 11 — the model + effort pill: it reads "spec tier", opens onto the
//            three slots (the row the conversation was picked by is the one
//            selected, even when another row names the same model) and the
//            effort row, switches the model on a row click, cycles on the
//            effort label, takes a drag on the rail that tracks live and
//            reaches the wire exactly once, shows the tier it commits before
//            the server echoes it back, obeys the busy gate, follows
//            another tab's switch into an open menu, replays the pill and
//            the picked row from the server after a reload, stops claiming a
//            conversation whose slot was retargeted, and excludes the mode
//            popup from the keyboard
//  phase 13 — the search card: grep and glob read as a tool card too — a
//            title over the pattern the call was given and an OUT row under
//            it, with the same three-line clip and the same click-through to
//            the editor, nothing to copy, and a row that fits staying plain
//            text
//  phase 14 — the git card: a git call reads as its result alone — the title
//            and one OUT row, no row for what it was passed — openable in
//            the editor under the card's own name
//  phase 15 — the file card: a read is its title alone, naming the file rather
//            than describing the call, and that name is a control exactly where
//            there is a file behind it — a write that failed and a read of a
//            path with nothing there both read as plain text, hovering the path
//            instead.  Which is also why a write over a file that is already
//            there opens it while its gate still holds the call.  A write and
//            an edit print their own half under the title: the content written
//            as additions, or the change as a compact diff — kinds tinted,
//            enough context to place them — and a body past the row cap says
//            how much is left and opens whole in the editor with the diff
//            grammar.  A file outside the served root opens too — under its
//            absolute path, read-only, wearing the external marker — and its
//            card says all of that before the gate on the call has been
//            answered: the start frame resolves the file, not the result.
//            The titles name the
//            basename and the hover the whole path the server resolved, and
//            both survive a reload.  A file left open and active takes the
//            agent's write in place, without a tab switch
//  phase 16 — the plan: `propose_plan` is a visible tool card that reads as
//            "Plan" beside the plan's title, a link that opens the document
//            (the proposal auto-opens it in the editor; one tab per card,
//            never persisted).  The ordinary gate asks without the document.
//            Approving runs the call and streams the todo trail; denying
//            and cancelling settle the card, and a reload replays all three
//            from the transcript
//  phase 17 — the gate's card: a title every call is asked about, the call's
//            own content where it has any — a shell command, whole — and the
//            model's line about the call under it.  The content is boxed and
//            capped at six lines, drawing a one-line box for a one-line
//            command and scrolling a script, with the dock reporting each
//            height it grew to.  The card also remembers which row it would
//            answer with: clicking elsewhere (the theme toggle) leaves that
//            mark where it was and gives ↑/↓ to what was clicked, and a
//            click on the card takes them back — with the dock's edge
//            saying which of the two owns them
//  phase 18 — an edit's title: a click opens the file on the text the call is
//            about — old_string while the call is still at its gate, then
//            new_string once approval has let it land — with the editor
//            focused both times
//  phase 19 — open editor tabs follow the disk: a write tool's end frame
//            refreshes the file it names (a tab left open and active updates
//            where it stands), and a turn end re-reads every open tab, which
//            is how a shell-side change reaches the buffer
//  phase 20 — copy buttons: a settled reply or thought offers its raw source
//            under the text, left-aligned with the text rather than the
//            status gutter, invisible until hovered or focused, and absent
//            until the stream settles (phase 5 pins the raw-markdown case);
//            every rendered code block also carries its own copy action,
//            revealed on hover and copying the fenced source, in both a
//            reply and a thought
//  phase 21 — code folding: the editor marks syntax blocks for tree grammars
//            (Python) and indented blocks for stream grammars and plain text
//            (YAML), a gutter click hides the block behind a click-to-unfold
//            placeholder, and a fold survives a tab switch because it lives
//            in the tab's stored EditorState
//  phase 22 — import folding: a leading run of top-level imports (Python and
//            JS/TS) folds as one block from the first import's line end —
//            through comments and blank lines, ending at the first other
//            statement — while a function-local import stays out of it
//  phase 23 — bracket folding: a bracket pair whose closer is on a later line
//            folds to `call(…)` — Python's call arguments and a shell brace
//            body — while a same-line pair and brackets inside strings stay
//            unfoldable
//  phase 26 — the editor's SCM decorations: a modification, a deletion, and
//            an addition against HEAD read as a blue bar, red triangle, and
//            green bar in the left gutter, with matching ticks in the
//            overview ruler; typing reruns the diff against HEAD on a
//            debounce, so the marks move before a save
// Prints PASS/FAIL plus diagnostics; exits 1 on any failure.
import { chromium } from 'playwright'
import WebSocket from 'ws'

const BASE = process.env.BASE_URL ?? 'http://127.0.0.1:5199/'
const WS_BASE = `${BASE.replace(/^http/, 'ws')}ws`

// PW_CHANNEL (e.g. chrome) lets the harness drive a system browser where
// the bundled Playwright build for this OS is unavailable.
const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {})
const page = await browser.newPage({ viewport: { width: 1280, height: 700 } })
page.on('pageerror', (e) => console.log('[pageerror]', e.message))

await page.goto(BASE)

// Wait for the seeded console content to be tall enough to scroll.
await page.waitForFunction(() => {
  const el = document.querySelector('.console-pane')
  return el && el.scrollHeight - el.clientHeight > 800
}, { timeout: 15000 })
await page.waitForTimeout(400)

const nearBottom = () =>
  page.evaluate(() => {
    const el = document.querySelector('.console-pane')
    return el.scrollTop + el.clientHeight >= el.scrollHeight - 5
  })
const waitPinned = () =>
  page.waitForFunction(() => {
    const el = document.querySelector('.console-pane')
    return el && el.scrollTop + el.clientHeight >= el.scrollHeight - 5
  }, { timeout: 8000 })
// A second mock connection scripts session state into the page: the mock
// broadcasts session_info (and acks the control socket), so the harness can
// step context_usage_pct across the pill's clickability gate.
function sendControl(cmd, payload = {}) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(WS_BASE)
    const timer = setTimeout(() => {
      ws.close()
      reject(new Error(`no ack for ${cmd} within 8s`))
    }, 8000)
    ws.on('error', (e) => {
      clearTimeout(timer)
      reject(e)
    })
    ws.on('message', (raw) => {
      const frame = JSON.parse(String(raw))
      if (frame.type === 'ack' && frame.cmd === cmd) {
        clearTimeout(timer)
        ws.close()
        // The whole ack, so a caller can read what the backdoor returned
        // (get_mutations) — callers that only await the round trip ignore it.
        resolve(frame)
      }
    })
    ws.on('open', () => ws.send(JSON.stringify({ cmd, ...payload })))
  })
}

const scrollMid = async (label) => {
  const at = await page.evaluate(() => {
    const el = document.querySelector('.console-pane')
    el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) / 2)
    return { scrollTop: el.scrollTop, scrollHeight: el.scrollHeight, clientHeight: el.clientHeight }
  })
  await page.waitForTimeout(300)
  console.log(`${label} scrolled to middle:`, JSON.stringify(at))
  return at
}

let fails = 0

// --- Phase 1: tool gate pops while scrolled to the middle → pinned ---
const m1 = await scrollMid('phase1')
await page.fill('textarea.input-bar-textarea', 'gate: list files')
await page.click('button:has-text("Send")')
await page.waitForSelector('.pause-prompt', { timeout: 15000 })
await waitPinned()
const ok1 = await nearBottom()
console.log(`phase1 gate -> pinned to bottom ${ok1 ? 'PASS' : 'FAIL'}`)
if (!ok1) fails++

// --- Phase 1.5: gate rows rove with ↑/↓ (wrap both ways) ---
// Focus lands on Approve when the card mounts; every move is a real
// keydown on the focused row, and Enter resolves the gate keyboard-only.
// The feedback row is an input, so it names itself by its placeholder.
const FEEDBACK_ROW = 'Tell Toddler what to do instead'
const rowText = () => page.evaluate(() => {
  const el = document.activeElement
  if (el instanceof HTMLInputElement) return el.placeholder
  return el?.textContent?.trim() ?? ''
})
const step = async (key, want) => {
  await page.keyboard.press(key)
  const got = await rowText()
  const ok = got === want
  console.log(`phase1.5 ${key} on gate -> ${JSON.stringify(got)} ${ok ? 'PASS' : `FAIL (want ${JSON.stringify(want)})`}`)
  if (!ok) fails++
}
{
  const got = await rowText()
  const ok = got === 'Approve'
  console.log(`phase1.5 gate focus -> ${JSON.stringify(got)} ${ok ? 'PASS' : 'FAIL (want "Approve")'}`)
  if (!ok) fails++
  await step('ArrowDown', 'Deny')
  await step('ArrowDown', FEEDBACK_ROW)
  await step('ArrowDown', 'Approve') // wraps at the end
  await step('ArrowUp', FEEDBACK_ROW) // wraps at the start
  await step('ArrowUp', 'Deny')
  await step('ArrowUp', 'Approve')
  await page.keyboard.press('Enter')
}

// --- Phase 2: resolve the gate, then a plain send pins too ---
await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
await page.waitForSelector('button:has-text("Send")', { timeout: 8000 })
await page.waitForTimeout(300)

const m2 = await scrollMid('phase2')
const stuck = await nearBottom()
if (stuck) {
  console.log('phase2 FAIL: console would not stay scrolled away from the bottom after the gate resolved')
  fails++
} else {
  await page.fill('textarea.input-bar-textarea', 'plain message, no gate')
  await page.click('button:has-text("Send")')
  await waitPinned()
  await page.waitForTimeout(500) // stream finishes; must not yank back up
  const ok2 = await nearBottom()
  const tail = await page.evaluate(() => {
    const el = document.querySelector('.console-pane')
    return { scrollTop: el.scrollTop, scrollHeight: el.scrollHeight, clientHeight: el.clientHeight }
  })
  console.log(
    `phase2 send (mid=${m2.scrollTop}) -> pinned to ${tail.scrollTop}/${tail.scrollHeight} ${ok2 ? 'PASS' : 'FAIL'}`,
  )
  if (!ok2) fails++
}

// --- Phase 3: console chrome — no finished line, fold line on cancel ---
const paneText = () =>
  page.evaluate(() => document.querySelector('.console-pane')?.innerText ?? '')
const FOLD = '~~~The previous turn was cancelled by the user~~~'

// P3a: a completed turn leaves no "turn finished" line — that notice was
// live-only, so reloaded transcripts never had it (parity drove its removal).
{
  const text = await paneText()
  const ok = !text.includes('turn finished')
  console.log(`phase3 no "turn finished" after plain turn ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P3b: cancelling a gated turn (the ask's ✕ — the input bar is swapped for
// the ask while paused) shows the fold line and returns to idle.
await page.fill('textarea.input-bar-textarea', 'gate: list files')
await page.click('button:has-text("Send")')
await page.waitForSelector('.pause-prompt', { timeout: 15000 })
await page.click('.ask-close')
await page.waitForFunction(
  (fold) => document.querySelector('.console-pane')?.innerText.includes(fold),
  FOLD,
  { timeout: 8000 },
)
{
  // The raw marker text must not surface — it renders as the fold, not as a
  // boxed user message the human never typed.
  const text = await paneText()
  const ok = !text.includes('[The previous turn was cancelled by the user.]')
  console.log(`phase3 cancel fold hides raw marker ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
  await page.fill('textarea.input-bar-textarea', 'x')
  const sendable = await page.locator('button:has-text("Send")').isEnabled()
  console.log(`phase3 cancel returns to idle ${sendable ? 'PASS' : 'FAIL'}`)
  if (!sendable) fails++
}

// P3c: reload — the marker replays from the mock's store as one fold line,
// still not a user box.
await page.reload()
await page.waitForFunction(
  (fold) => document.querySelector('.console-pane')?.innerText.includes(fold),
  FOLD,
  { timeout: 15000 },
)
{
  const info = await page.evaluate(() => {
    const folds = [...document.querySelectorAll('.stream-line.fold')]
    return {
      count: folds.length,
      boxed: folds.some((el) => !!el.closest('.message')),
    }
  })
  const ok = info.count === 1 && !info.boxed
  console.log(`phase3 reload replays one unboxed fold ${ok ? 'PASS' : `FAIL (${JSON.stringify(info)})`}`)
  if (!ok) fails++
}

// --- Phase 4: context pill — hover copy + clickable /compact ---
const pill = page.locator('.input-bar-context')
const pillWrap = page.locator('.input-bar-context-wrap')
const tooltip = page.locator('.context-tooltip')

// P4a: low usage (12%) → pill disabled, but hover still explains the
// headroom — a native title on a disabled button would not show in
// Chromium; the custom tooltip must.
{
  await pill.waitFor({ timeout: 15000 })
  const disabled = await pill.isDisabled()
  // textContent (not innerText): the ratio number sits absolutely centered
  // over its ring gauge, and Chromium's innerText inserts a line break
  // around out-of-flow text.  textContent holds the label's raw form —
  // the template keeps it on one physical line — so normalize and compare.
  const label = (await pill.textContent()).replace(/\s+/g, ' ').trim()
  const ok = disabled && label === 'context 12%'
  console.log(`phase4 low usage pill disabled (${JSON.stringify(label)}) ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await pillWrap.hover()
  await tooltip.waitFor({ state: 'visible', timeout: 5000 })
  const tip = (await tooltip.innerText()).trim()
  const ok2 = tip === '68% of context remaining\nuntil auto-compact'
  console.log(`phase4 low usage hover copy ${JSON.stringify(tip)} ${ok2 ? 'PASS' : 'FAIL'}`)
  if (!ok2) fails++
  await page.mouse.move(0, 0)
}

// P4b: usage past half the window → the pill turns into a live button and
// the hover copy gains the second-line click hint.
{
  await sendControl('set_context', { pct: 62 })
  await page.waitForFunction(() => {
    const el = document.querySelector('.input-bar-context')
    return el && !el.disabled && el.textContent?.includes('context 62%')
  }, { timeout: 8000 })
  const enabled = await pill.isEnabled()
  console.log(`phase4 past-half pill clickable ${enabled ? 'PASS' : 'FAIL'}`)
  if (!enabled) fails++
  await pillWrap.hover()
  await tooltip.waitFor({ state: 'visible', timeout: 5000 })
  const lines = (await tooltip.innerText())
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean)
  const ok =
    lines.length === 3 &&
    lines[0] === '18% of context remaining' &&
    lines[1] === 'until auto-compact' &&
    lines[2] === 'Click to compact now'
  console.log(`phase4 past-half hover copy ${JSON.stringify(lines)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  const sizes = await page.evaluate(() => {
    const hint = document.querySelector('.context-tip-hint')
    const copy = document.querySelector('.context-tip-copy')
    if (!hint || !copy) return null
    return {
      hint: parseFloat(getComputedStyle(hint).fontSize),
      copy: parseFloat(getComputedStyle(copy).fontSize),
    }
  })
  const okSize = sizes !== null && sizes.hint < sizes.copy
  console.log(`phase4 hint smaller than headroom ${JSON.stringify(sizes)} ${okSize ? 'PASS' : 'FAIL'}`)
  if (!okSize) fails++
  await page.mouse.move(0, 0)
}

// P4c: clicking the pill sends /compact → the mock answers with the real
// server's slash contract: a hello replay at the new usage + a notice.
// The pill lands back below the gate and its copy drops the click hint.
{
  await pill.click()
  await page.waitForFunction(() => {
    const el = document.querySelector('.input-bar-context')
    const pane = document.querySelector('.console-pane')
    return (
      el?.textContent?.includes('context 34%') &&
      pane?.innerText.includes('Compacted context: 14 → 2 messages (62% → 34% of context window).')
    )
  }, { timeout: 8000 })
  const state = await page.evaluate(() => ({
    label: document.querySelector('.input-bar-context')?.textContent?.trim(),
    disabled: document.querySelector('.input-bar-context')?.disabled,
  }))
  const ok = state.label === 'context 34%' && state.disabled === true
  console.log(`phase4 compact click → ${JSON.stringify(state)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await pillWrap.hover()
  await tooltip.waitFor({ state: 'visible', timeout: 5000 })
  const tip = (await tooltip.innerText()).trim()
  const ok2 = tip === '46% of context remaining\nuntil auto-compact'
  console.log(`phase4 post-compact hover copy ${JSON.stringify(tip)} ${ok2 ? 'PASS' : 'FAIL'}`)
  if (!ok2) fails++
}

// P4d: the click must not pin the tooltip.  A compact that lands above the
// 50% gate leaves the pill enabled and focused — its mouse-click focus used
// to keep :focus-within true, so the tooltip stayed on the page after the
// pointer left.  Mouse focus must not qualify; only hover does.
{
  await sendControl('set_context', { pct: 62, compact_to: 55 })
  await page.waitForFunction(() => {
    const el = document.querySelector('.input-bar-context')
    return el && !el.disabled && el.textContent?.includes('context 62%')
  }, { timeout: 8000 })
  await pillWrap.hover()
  await tooltip.waitFor({ state: 'visible', timeout: 5000 })
  await pill.click()
  await page.waitForFunction(() => {
    const el = document.querySelector('.input-bar-context')
    return el && !el.disabled && el.textContent?.includes('context 55%')
  }, { timeout: 8000 })
  await page.mouse.move(0, 0)
  let stuck = true
  try {
    await tooltip.waitFor({ state: 'hidden', timeout: 1500 })
    stuck = false
  } catch {
    // still visible — timeout is the failure signal
  }
  console.log(`phase4 click-then-leave hides tooltip ${stuck ? 'FAIL (tooltip still visible)' : 'PASS'}`)
  if (stuck) fails++
}

// --- Phase 5: thought blocks — collapsed, verbatim, replayable ---
// The mock seeds one reasoning-bearing transcript entry (SEED_REASONING in
// mock-server.mjs) and streams a second on a `think:` turn.
const SEED_REASONING =
  'seed thought: check `scrollable` before answering\n' +
  '```python\n' +
  'def fits(pane):\n' +
  '    return pane.scrollHeight > pane.clientHeight\n' +
  '```\n' +
  'second line — prose stays verbatim, fences do not'

// What the block renders that seed as: the prose lines survive character
// for character, the code is lifted into its own element, and the fence
// lines and backticks are consumed rather than shown.
const SEED_PROSE = [
  'seed thought: check scrollable before answering',
  'second line — prose stays verbatim, fences do not',
]
const SEED_CODE = 'def fits(pane):\n    return pane.scrollHeight > pane.clientHeight'
const SEED_CHIP = 'scrollable'

// The live thought's raw source — mirrors mock-server.mjs THINK_FRAGMENTS,
// fenced code block last.  Phase 20's copy assertion compares the clipboard
// to it byte for byte.
const THINK_REASONING =
  'live thought: stream the reasoning ' +
  'before the answer — accumulated ' +
  'fragment by fragment, kept verbatim' +
  '\n```python\n' +
  `${SEED_CODE}\n` +
  '```\n'

// Label shapes — the counts are the point, so these match a pattern rather
// than pinning the mock's fragment count and stream duration (which lands in
// the sub-second branch on a fast run, "1 second" on a slow one).
const THINKING_LIVE = /^Thinking… · \d+(\.\d+[KM])? tokens?$/
const THOUGHT_DONE =
  /^Thought for (\d+ seconds?|\d+ minutes?( \d+ seconds?)?|less than a second)$/

// Document positions of the newest thought block and newest assistant
// bubble — the block must sit above the bubble its answer lands in.
// Compared in document order, not by pane-child index: every block now
// renders inside a .stream-row (the status gutter), so the pane's children
// are rows, not blocks.
const thoughtAboveBubble = () =>
  page.evaluate(() => {
    const thoughts = document.querySelectorAll('.console-pane .thinking')
    const bubbles = document.querySelectorAll('.console-pane .message.assistant')
    const thought = thoughts[thoughts.length - 1]
    const bubble = bubbles[bubbles.length - 1]
    const ok =
      !!thought &&
      !!bubble &&
      (thought.compareDocumentPosition(bubble) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0
    return { thoughts: thoughts.length, bubbles: bubbles.length, ok }
  })

// P5a: the replayed block starts collapsed — "Thought" + ▸, no body, and no
// count: a block that never streamed in this page has no reading to show.
{
  const block = page.locator('.thinking').first()
  await block.waitFor({ timeout: 15000 })
  const info = {
    label: (await block.locator('.thinking-label').textContent()).trim(),
    chevron: (await block.locator('.thinking-chevron').textContent()).trim(),
    bodies: await block.locator('.thinking-content').count(),
    details: await block.locator('.thinking-detail').count(),
  }
  const ok =
    info.label === 'Thought' && info.chevron === '▸' && info.bodies === 0 && info.details === 0
  console.log(`phase5 seeded block collapsed ${JSON.stringify(info)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P5b: click expands to the reasoning as markdown in the muted tier — no
// quote rule — with the prose rendered and the code it carries highlighted.
// A second click collapses it.
{
  const block = page.locator('.thinking').first()
  await block.locator('.thinking-toggle').click()
  const revealed = await block.locator('.thinking-content').evaluate((el) => {
    // Resolve the theme's muted token to the rgb() a computed style reports.
    const probe = document.createElement('span')
    probe.style.color = getComputedStyle(document.documentElement)
      .getPropertyValue('--text-muted')
      .trim()
    document.body.appendChild(probe)
    const muted = getComputedStyle(probe).color
    probe.remove()
    return {
      text: el.textContent ?? '',
      muted: getComputedStyle(el).color === muted,
      border: getComputedStyle(el).borderLeftWidth,
      code: el.querySelector('pre code')?.textContent ?? null,
      chip: el.querySelector('p code')?.textContent ?? null,
      tokens: el.querySelectorAll('pre code span').length,
    }
  })
  const ok =
    revealed.muted &&
    revealed.border === '0px' &&
    SEED_PROSE.every((line) => revealed.text.includes(line)) &&
    // The syntax the block renders away must not leak into the text.
    !revealed.text.includes('`') &&
    // markdown-it hands fenced content to the highlighter with its closing
    // line ending still attached, so the rendered block ends with it too.
    revealed.code === `${SEED_CODE}\n` &&
    revealed.chip === SEED_CHIP &&
    // Coloured, not just boxed: the grammar produced token spans.
    revealed.tokens > 0
  console.log(
    `phase5 expand shows muted markdown with its code highlighted ${ok ? 'PASS' : `FAIL (${JSON.stringify(revealed)})`}`,
  )
  if (!ok) fails++

  // The copy action belongs to the expanded body and writes the raw source,
  // not the rendered reading: the fences the renderer consumed are back in
  // the clipboard, so a copy of the DOM text would fail this equality.
  await page.evaluate(() => {
    window.__copied = null
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: {
        writeText: (text) => {
          window.__copied = text
          return Promise.resolve()
        },
      },
    })
  })
  await block.locator('.thinking-content').hover()
  await block.locator('.thinking-copy').click()
  await page.waitForTimeout(150)
  const copiedReasoning = await page.evaluate(() => window.__copied)
  const rawCopied = copiedReasoning === SEED_REASONING
  console.log(
    `phase5 the thought's copy writes the raw reasoning ${JSON.stringify({ chars: copiedReasoning?.length, raw: rawCopied })} ${rawCopied ? 'PASS' : 'FAIL'}`,
  )
  if (!rawCopied) fails++

  await block.locator('.thinking-toggle').click()
  const collapsed = (await block.locator('.thinking-content').count()) === 0
  const actionGone = (await block.locator('.thinking-copy').count()) === 0
  const okCollapsed = collapsed && actionGone
  console.log(
    `phase5 second click collapses and takes the copy action with it ${okCollapsed ? 'PASS' : 'FAIL'}`,
  )
  if (!okCollapsed) fails++
}

// P5c: a live think turn adds one more block, counting tokens while the
// reasoning streams (the mock holds before the answer for this window).  It
// stays collapsed — revealing reasoning is always the user's click, live or
// replayed alike.
// Counts are relative: the mock's turnLog grows across runs, so asserting
// a literal block count would only hold for a freshly started mock.
const thoughtCount = () => page.locator('.thinking').count()
const thoughtsBefore = await thoughtCount()
{
  await page.fill('textarea.input-bar-textarea', 'think: about it')
  await page.click('button:has-text("Send")')
  let sawOpen = true
  try {
    await page.waitForFunction(
      // The phrase and the count are separate spans (the count rides at a
      // lighter weight), so the label a user reads is both of them.
      ([want, pattern]) => {
        const blocks = [...document.querySelectorAll('.thinking')]
        const last = blocks[blocks.length - 1]
        const label = `${last?.querySelector('.thinking-label')?.textContent ?? ''} ${
          last?.querySelector('.thinking-detail')?.textContent ?? ''
        }`.trim()
        return (
          blocks.length === want &&
          new RegExp(pattern).test(label) &&
          last?.querySelector('.thinking-content') === null
        )
      },
      [thoughtsBefore + 1, THINKING_LIVE.source],
      { timeout: 15000 },
    )
  } catch {
    sawOpen = false
  }
  console.log(`phase5 live block counts tokens while streaming ${sawOpen ? 'PASS' : 'FAIL'}`)
  if (!sawOpen) fails++
}

// P5d: after agent_finished it reports its duration and sits above its bubble.
{
  let closed = true
  try {
    await page.waitForFunction(
      ([want, pattern]) => {
        const blocks = [...document.querySelectorAll('.thinking')]
        const last = blocks[blocks.length - 1]
        const label = `${last?.querySelector('.thinking-label')?.textContent ?? ''} ${
          last?.querySelector('.thinking-detail')?.textContent ?? ''
        }`.trim()
        return (
          blocks.length === want &&
          new RegExp(pattern).test(label) &&
          last?.querySelector('.thinking-detail') === null
        )
      },
      [thoughtsBefore + 1, THOUGHT_DONE.source],
      { timeout: 15000 },
    )
  } catch {
    closed = false
  }
  console.log(`phase5 live block reports its duration ${closed ? 'PASS' : 'FAIL'}`)
  if (!closed) fails++

  const order = await thoughtAboveBubble()
  console.log(`phase5 live block above its bubble ${JSON.stringify(order)} ${order.ok ? 'PASS' : 'FAIL'}`)
  if (!order.ok) fails++
}

// P5e: reload replays the same blocks; the live block's body is byte-identical
// to the replayed one, still above its bubble — but the duration, being a
// reading of the live stream, is not replayed with it.
{
  const live = page.locator('.thinking').last()
  await live.locator('.thinking-toggle').click()
  const liveBody = await live.locator('.thinking-content').textContent()
  const okLive = liveBody.startsWith('live thought:')
  console.log(`phase5 live block body is the streamed reasoning ${okLive ? 'PASS' : `FAIL (${JSON.stringify(liveBody)})`}`)
  if (!okLive) fails++

  await page.reload()
  let replayed = null
  let replayedLabel = null
  let count = -1
  try {
    await page.waitForFunction(
      (want) => document.querySelectorAll('.thinking').length === want,
      thoughtsBefore + 1,
      { timeout: 15000 },
    )
    const block = page.locator('.thinking').last()
    replayedLabel = (await block.locator('.thinking-label').textContent()).trim()
    await block.locator('.thinking-toggle').click()
    replayed = await block.locator('.thinking-content').textContent()
  } catch {
    // replayed stays null — the mismatch below reports it
  }
  count = await thoughtCount()
  const ok = count === thoughtsBefore + 1 && replayed === liveBody
  console.log(
    `phase5 reload replays the block byte-identically (count=${count}) ${ok ? 'PASS' : `FAIL (${JSON.stringify(replayed)})`}`,
  )
  if (!ok) fails++

  const bare = replayedLabel === 'Thought'
  console.log(
    `phase5 reload drops the live-only duration ${bare ? 'PASS' : `FAIL (${JSON.stringify(replayedLabel)})`}`,
  )
  if (!bare) fails++

  const order = await thoughtAboveBubble()
  console.log(`phase5 replayed block above its bubble ${JSON.stringify(order)} ${order.ok ? 'PASS' : 'FAIL'}`)
  if (!order.ok) fails++
}

// --- Phase 6: the status gutter — every output block indents behind one
// status mark; user input is the one row that stays flush left, unmarked ---
const GLYPH = { running: '', ok: '✓', error: '✗', cancelled: '·' }

// P6a: a plain turn settles the whole transcript, so the gutter contract —
// indent, one outdented mark per output block, none on user input — can be
// read in one pass.  Widths are measured, never hard-coded: the pane's own
// 14px inset and the gutter are compared as edges, so retuning either cannot
// silently fail this.
await page.fill('textarea.input-bar-textarea', 'plain message, no gate')
await page.click('button:has-text("Send")')
await waitPinned()
await page.waitForTimeout(700)
{
  const info = await page.evaluate(() => {
    const pane = document.querySelector('.console-pane')
    const rows = [...pane.querySelectorAll(':scope > .stream-row')]
    const mark = (r) => r.querySelector(':scope > .status-mark')
    const block = (r) => r.querySelector(':scope > :not(.status-mark)')
    const box = (el) => el.getBoundingClientRect()
    const users = rows.filter((r) => r.dataset.kind === 'user')
    // The mark-less kinds stay out: user input, and a todo list — its own
    // boxes carry the statuses (phase 16 asserts that).
    const output = rows.filter(
      (r) => r.dataset.kind !== 'user' && r.dataset.kind !== 'todo',
    )
    return {
      rows: rows.length,
      output: output.length,
      // the doc's contract: exactly one mark per marked output row, none on
      // a user row, and every mark left of the block it belongs to
      stray: output.filter((r) => r.querySelectorAll(':scope > .status-mark').length !== 1).length,
      userMarked: users.filter((r) => mark(r)).length,
      outdented: output.filter((r) => box(mark(r)).right <= box(block(r)).left + 1).length,
      // the indent: the user's text sits at the pane's content edge, the
      // output blocks one gutter to its right
      contentLeft: Math.round(box(pane).left) + 14,
      userTextLeft: Math.round(box(block(users[0])).left),
      outputTextLeft: Math.round(box(block(output[0])).left),
    }
  })
  const ok =
    info.output > 0 &&
    info.stray === 0 &&
    info.userMarked === 0 &&
    info.outdented === info.output &&
    info.userTextLeft === info.contentLeft &&
    info.outputTextLeft > info.userTextLeft
  console.log(
    `phase6 output blocks indented behind one outdented mark, user flush left ${JSON.stringify(info)} ${ok ? 'PASS' : 'FAIL'}`,
  )
  if (!ok) fails++
}

// P6a2: the settled transcript reads as one vocabulary — spinner iff
// running, the right glyph otherwise, and nothing still turning.
{
  const marks = await page.evaluate(() =>
    [...document.querySelectorAll('.console-pane .status-mark')].map((el) => ({
      state: ['running', 'ok', 'error', 'cancelled'].find((s) => el.classList.contains(s)) ?? '(none)',
      kind: el.closest('.stream-row')?.dataset.kind ?? '?',
      text: el.textContent.trim(),
      spinner: el.querySelector('.spinner') !== null,
    })),
  )
  const uniform = marks.every(
    (m) => m.spinner === (m.state === 'running') && m.text === (GLYPH[m.state] ?? null),
  )
  const live = marks.filter((m) => m.state === 'running').length
  const ok = uniform && live === 0
  console.log(
    `phase6 settled transcript carries one vocabulary (${marks.length} marks, ${live} live) ${ok ? 'PASS' : `FAIL (${JSON.stringify(marks.slice(0, 4))})`}`,
  )
  if (!ok) fails++
}

// P6b: the gate is a wait state — the tool's mark is the only live one, and
// the answer that asked for it has already settled.  Before the reducer
// closed the answer block on tool_call_start, this row span forever.  The
// card is a wait state too: it holds what the call was told to do, and no
// result row until there is a result to read.
await page.fill('textarea.input-bar-textarea', 'gate: list files')
await page.click('button:has-text("Send")')
await page.waitForSelector('.pause-prompt', { timeout: 15000 })
{
  const live = await page.evaluate(() => {
    const rows = [...document.querySelectorAll('.console-pane > .stream-row')]
    const has = (r, sel) => r?.querySelector(`:scope > ${sel}`) !== null
    const last = rows[rows.length - 1]
    return {
      live: rows.filter((r) => has(r, '.status-mark.running')).length,
      lastKind: last?.dataset.kind ?? '?',
      toolLive: has(last, '.status-mark.running'),
      answerSettled: has(rows[rows.length - 2], '.status-mark.ok'),
      // the mark lives in the gutter: nothing renders one inside a card
      inline: document.querySelectorAll('.tool-card .status-mark').length,
      // the command is on screen, "waiting for result…" is not: no result
      // row until one lands
      inRows: last?.querySelectorAll('.tool-card-row[data-row="in"]').length ?? -1,
      outRows: last?.querySelectorAll('.tool-card-row[data-row="out"]').length ?? -1,
    }
  })
  const ok =
    live.live === 1 &&
    live.lastKind === 'tool' &&
    live.toolLive &&
    live.answerSettled &&
    live.inline === 0 &&
    live.inRows === 1 &&
    live.outRows === 0
  console.log(`phase6 gate holds one live mark, its answer settled ${JSON.stringify(live)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
await page.click('.ask-close')
await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })

// P6c: a call the cancelled turn abandoned settles as ✗ — not a spinner
// that never stops, and not the neutral · the turn-cancel fold line wears:
// nothing came back, so the call failed with the turn.
{
  const mark = await page.evaluate(() => {
    const rows = [...document.querySelectorAll('.stream-row[data-kind="tool"]')]
    const row = rows[rows.length - 1]
    const el = row?.querySelector(':scope > .status-mark')
    return { state: el?.className ?? null, glyph: el?.textContent.trim() ?? null }
  })
  const ok = !!mark.state?.includes('error') && mark.glyph === '✗'
  console.log(`phase6 cancelled call reads ✗ ${JSON.stringify(mark)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P6d: a failed call also reads ✗ — the two unhappy endings share the
// glyph, and the fold line above says which one it was.
await page.fill('textarea.input-bar-textarea', 'fail: run it')
await page.click('button:has-text("Send")')
{
  let seen = null
  try {
    await page.waitForFunction(
      () => {
        const rows = [...document.querySelectorAll('.stream-row[data-kind="tool"]')]
        const row = rows[rows.length - 1]
        return row?.querySelector(':scope > .status-mark.error')?.textContent.trim() === '✗'
      },
      { timeout: 15000 },
    )
    seen = '✗'
  } catch {
    // Left null — the mismatch below reports it.
  }
  console.log(`phase6 failed call reads ✗ ${JSON.stringify(seen)} ${seen === '✗' ? 'PASS' : 'FAIL'}`)
  if (seen !== '✗') fails++
}

// --- Phase 7: the console header — the pane's title line, on the same row
// as the explorer's, following the live conversation ---

// Longer than the server's 80-char title limit, so the auto-title's
// truncation is exercised rather than assumed.
const FIRST_TURN_MESSAGE =
  'auto-title this conversation from its first user input, which the server truncates at eighty chars'
const AUTO_TITLE = FIRST_TURN_MESSAGE.slice(0, 80)
const RENAMED_TITLE = 'renamed by the test'

// Reads the two header rows and the console's title in one pass.  The
// boxes are compared as measured geometry, so retuning the padding cannot
// silently drift the rows apart.
const headerInfo = () =>
  page.evaluate(() => {
    const rect = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { top: Math.round(r.top), height: Math.round(r.height) }
    }
    const title = document.querySelector('.console-title')
    const explorerTitle = document.querySelector('.explorer-title')
    return {
      console: rect('.console-header'),
      explorer: rect('.explorer-header'),
      text: title?.textContent.trim() ?? null,
      weight: title ? getComputedStyle(title).fontWeight : null,
      explorerWeight: explorerTitle ? getComputedStyle(explorerTitle).fontWeight : null,
    }
  })

// P7a: one row across the split, naming the conversation the hello payload
// carried — and weighting the title like the explorer's next to it.
{
  const info = await headerInfo()
  const ok =
    info.console !== null &&
    info.explorer !== null &&
    info.console.top === info.explorer.top &&
    info.console.height === info.explorer.height &&
    info.text === 'seed conversation' &&
    info.weight === info.explorerWeight
  console.log(`phase7 console header names the conversation on the explorer's row ${JSON.stringify(info)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P7b: /clear starts a fresh conversation — the header drops to its empty
// state live, off the hello replay the server broadcasts, no reload.
await page.fill('textarea.input-bar-textarea', '/clear')
await page.click('button:has-text("Send")')
{
  let text = null
  try {
    await page.waitForFunction(
      () => document.querySelector('.console-title')?.textContent.trim() === 'New conversation',
      { timeout: 8000 },
    )
    text = 'New conversation'
  } catch {
    // Left null — the mismatch below reports it.
  }
  console.log(`phase7 /clear leaves the header on a fresh conversation ${JSON.stringify(text)} ${text === 'New conversation' ? 'PASS' : 'FAIL'}`)
  if (text !== 'New conversation') fails++
}

// P7c: the first turn titles the conversation (server-side, truncated at
// 80 chars) and the header follows — still on the one row the explorer's
// header holds, however long the title runs.
{
  await page.fill('textarea.input-bar-textarea', FIRST_TURN_MESSAGE)
  await page.click('button:has-text("Send")')
  let info = null
  try {
    await page.waitForFunction(
      (want) => document.querySelector('.console-title')?.textContent.trim() === want,
      AUTO_TITLE,
      { timeout: 8000 },
    )
    info = await headerInfo()
  } catch {
    info = await headerInfo()
  }
  const ok =
    info.text === AUTO_TITLE &&
    info.console.height === info.explorer.height &&
    info.console.top === info.explorer.top
  console.log(`phase7 first turn titles the header (${info.text?.length} chars) on the same row ${JSON.stringify(info.console)}/${JSON.stringify(info.explorer)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 8: renaming the title in place ---
const titleText = () =>
  page.evaluate(() => document.querySelector('.console-title')?.textContent.trim() ?? null)
// The title box, or null when the header is showing the title itself.
// `sizer` is the invisible span the box takes its width from, so
// input === sizer is what "the box fits the title" means.
const boxInfo = () =>
  page.evaluate(() => {
    const input = document.querySelector('.console-title-input')
    if (!input) return null
    const header = document.querySelector('.console-header')
    const explorer = document.querySelector('.explorer-header')
    const sizer = document.querySelector('.console-title-sizer')
    const hcs = getComputedStyle(header)
    return {
      value: input.value,
      focused: document.activeElement === input,
      selected: input.selectionStart === 0 && input.selectionEnd === input.value.length,
      width: Math.round(input.getBoundingClientRect().width),
      sizer: Math.round(sizer.getBoundingClientRect().width),
      // the room the box is clamped to: the header's content box, not its
      // border box — the 10px side paddings are not available to it
      avail: Math.round(
        header.clientWidth - parseFloat(hcs.paddingLeft) - parseFloat(hcs.paddingRight),
      ),
      height: Math.round(header.getBoundingClientRect().height),
      explorerHeight: Math.round(explorer.getBoundingClientRect().height),
      top: Math.round(header.getBoundingClientRect().top),
      explorerTop: Math.round(explorer.getBoundingClientRect().top),
    }
  })

// What the title offers before it is clicked: the hover block and the pen.
// `block` is the button's own width — it hugs the title, it is not the row.
const titleAffordance = () =>
  page.evaluate(() => {
    const btn = document.querySelector('.console-title')
    const pen = document.querySelector('.console-title-pen')
    return {
      pen: Number(getComputedStyle(pen).opacity),
      background: getComputedStyle(btn).backgroundColor,
      block: Math.round(btn.getBoundingClientRect().width),
      row: Math.round(document.querySelector('.console-header').getBoundingClientRect().width),
    }
  })

// Let the auto-titling turn settle first: the row count below is the
// baseline for "renaming did not replay the transcript", and a turn still
// streaming would add to it on its own.
await page.waitForSelector('button:has-text("Send")', { timeout: 15000 })

// P8a0: hovering the title lights the block and fades the pen in — at
// rest neither shows, so the affordance is what says "editable".
await page.mouse.move(10, 400) // park the pointer clear of the header
{
  const resting = await titleAffordance()
  await page.hover('.console-title')
  const hovered = await titleAffordance()
  const ok =
    resting.pen === 0 &&
    resting.background === 'rgba(0, 0, 0, 0)' &&
    hovered.pen === 1 &&
    hovered.background !== resting.background
  console.log(`phase8 hover lights the title block and its pen ${JSON.stringify({ resting, hovered })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P8a: clicking the title opens a box holding it, focused and selected, on
// the same row — and no wider than the text in it, which is the whole point
// of replacing the full-width box.
{
  const rows = await page.evaluate(
    () => document.querySelectorAll('.console-pane .stream-row').length,
  )
  await page.click('.console-title')
  const info = await boxInfo()
  const ok =
    info !== null &&
    info.value === AUTO_TITLE &&
    info.focused &&
    info.selected &&
    info.height === info.explorerHeight &&
    info.top === info.explorerTop &&
    // The box is the text's width, capped by the row: this 80-char title is
    // wider than the pane, so here it clamps — the short-title rename below
    // is where hugging is read on its own.
    Math.abs(info.width - Math.min(info.sizer, info.avail)) <= 1
  console.log(`phase8 click opens a focused, selected title box on the same row, sized to the text ${JSON.stringify(info)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // P8b: Enter commits — the header takes the new title, and the transcript
  // it labeled is still there (a rename is metadata, not a replay).
  await page.fill('.console-title-input', RENAMED_TITLE)
  await page.keyboard.press('Enter')
  let text = null
  try {
    await page.waitForFunction(
      (want) => document.querySelector('.console-title')?.textContent.trim() === want,
      RENAMED_TITLE,
      { timeout: 8000 },
    )
    text = RENAMED_TITLE
  } catch {
    text = await titleText()
  }
  const after = await page.evaluate(
    () => document.querySelectorAll('.console-pane .stream-row').length,
  )
  // With a short title the resting block is unmistakably not the row —
  // which is what the hover highlight draws around.
  const block = await titleAffordance()
  const ok2 =
    text === RENAMED_TITLE &&
    after === rows &&
    block.block < block.row / 2
  console.log(`phase8 Enter commits the title and keeps the transcript (${rows} rows) ${JSON.stringify(text)} ${ok2 ? 'PASS' : 'FAIL'}`)
  if (!ok2) fails++
}

// P8c: Escape discards the edit — the stored title comes back.
await page.click('.console-title')
await page.fill('.console-title-input', 'discard me')
await page.keyboard.press('Escape')
await page.waitForTimeout(200)
{
  const text = await titleText()
  const box = await boxInfo()
  const ok = text === RENAMED_TITLE && box === null
  console.log(`phase8 Escape discards the edit ${JSON.stringify(text)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P8d: an empty box is not a title — it reverts instead of clearing, since
// a cleared title would be re-derived from the next turn's first words.
await page.click('.console-title')
await page.fill('.console-title-input', '   ')
await page.keyboard.press('Enter')
await page.waitForTimeout(200)
{
  const text = await titleText()
  const ok = text === RENAMED_TITLE
  console.log(`phase8 an empty commit reverts ${JSON.stringify(text)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P8e: the rename reached the server, not just the header — a reload
// replays the stored title through hello, and the discarded edits are gone.
await page.reload()
await page.waitForSelector('.console-pane')
{
  let text = null
  try {
    await page.waitForFunction(
      (want) => document.querySelector('.console-title')?.textContent.trim() === want,
      RENAMED_TITLE,
      { timeout: 8000 },
    )
    text = RENAMED_TITLE
  } catch {
    text = await titleText()
  }
  console.log(`phase8 the rename survives a reload ${JSON.stringify(text)} ${text === RENAMED_TITLE ? 'PASS' : 'FAIL'}`)
  if (text !== RENAMED_TITLE) fails++
}

// --- Phase 9: the tab list a reload restores closes cleanly ---

// The regression: open a file, reload, close its tab — the strip emptied
// while the pane kept the file, header and all.  The restored active tab was
// a second literal for the path rather than the open list's own entry, so
// closeTab's match missed it and activeTab was never cleared.  The restore
// reads localStorage (root must match the session cwd, /tmp), which is
// exactly the state a reload rebuilds from.
const editorState = () =>
  page.evaluate(() => {
    const active = document.querySelector('.editor-tab.active .editor-tab-name')
    const stored = JSON.parse(localStorage.getItem('tod.tabs') ?? 'null')
    return {
      tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
      active: active?.textContent.trim() ?? null,
      header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
      doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
      stored,
    }
  })

await page.evaluate(() => {
  localStorage.setItem('tod.tabs', JSON.stringify({
    open: ['mock-a.md', 'mock-b.md'],
    active: 'mock-b.md',
    root: '/tmp',
  }))
})
await page.reload()
await page.waitForSelector('.editor-tab')
{
  // Both tabs come back with their own content — the restore is what the
  // close below is matched against, so assert it rather than assume it.
  let st = { tabs: [], active: null, doc: '', header: null, stored: null }
  try {
    await page.waitForFunction(
      () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('mock B'),
      { timeout: 8000 },
    )
    st = await editorState()
  } catch {
    st = await editorState()
  }
  const ok = st.tabs.join(',') === 'mock-a.md,mock-b.md' &&
    st.active === 'mock-b.md' && st.doc.includes('mock B')
  console.log(`phase9 a reload restores the tabs and the active file's content ${JSON.stringify(st.tabs)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P9a.5: the strip is the editor's pane-header row — the same top edge and
// height as the explorer's and the console's, as measured, so retuning one
// row cannot silently drift the split.
{
  const rows = await page.evaluate(() => {
    const rect = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { top: Math.round(r.top), height: Math.round(r.height) }
    }
    return {
      tabs: rect('.editor-tabs'),
      explorer: rect('.explorer-header'),
      console: rect('.console-header'),
    }
  })
  const ok = rows.tabs !== null && rows.explorer !== null && rows.console !== null &&
    rows.tabs.top === rows.explorer.top && rows.tabs.top === rows.console.top &&
    rows.tabs.height === rows.explorer.height && rows.tabs.height === rows.console.height
  console.log(`phase9 the tab strip holds the pane-header row ${JSON.stringify(rows)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P9b: closing the active tab hands the pane to its neighbour — with the
// neighbour's doc, not the closed file's.
await page.click('.editor-tab.active .editor-tab-close')
await page.waitForTimeout(400)
{
  const st = await editorState()
  const ok = st.tabs.join(',') === 'mock-a.md' &&
    st.active === 'mock-a.md' && st.header === 'mock-a.md' &&
    st.doc.includes('mock A') && !st.doc.includes('mock B')
  console.log(`phase9 closing the active tab shows its neighbour ${JSON.stringify(st.doc.slice(0, 20))} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P9c: the last tab leaves nothing behind — the pane returns to its empty
// state and the stored active tab is cleared, so the next reload does not
// resurrect a tab that is no longer open.
await page.click('.editor-tab .editor-tab-close')
await page.waitForTimeout(400)
{
  const st = await editorState()
  const ok = st.tabs.length === 0 && st.active === null &&
    st.header === 'no file selected' && st.doc.trim() === '' &&
    st.stored?.open.length === 0 && st.stored?.active === null
  console.log(`phase9 closing the last tab empties the pane ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 10: the console's top float — the last input box the fold has
// scrolled past, echoed over the pane's top edge.  A plain turn streams 26
// lines, which is the room the fold needs to sit between two boxes. ---
const FLOAT_A = 'float A — the input box the fold scrolls past first'
// Four short lines.  Short is the point: joined by spaces the text would fit
// on one line, so the echo showing more than one can only be the breaks being
// kept — and four of them is one past the three-line clamp.
const FLOAT_B = ['fix login bug', 'on expiry', 'not on retry', 'in prod'].join('\n')
// A third turn: room below B for the folds above, and — being a `long:` turn,
// so its answer runs well past a screenful — the state the float exists for
// while a reply streams, with its own prompt a long way off the top.
const FLOAT_C = 'long: float C — the turn whose answer runs past a screenful'

// The transcript is rebuilt by this phase rather than seeded: phase 7's
// /clear emptied the mock's store, and the float's DOM is the same for
// replayed and live rows.
for (const text of [FLOAT_A, FLOAT_B, FLOAT_C]) {
  await page.waitForSelector('button:has-text("Send")', { timeout: 8000 })
  await page.fill('textarea.input-bar-textarea', text)
  await page.click('button:has-text("Send")')
  await waitPinned()
  await page.waitForTimeout(400)
}

// One transcript line (13px/1.55), and the phase's threshold: the same three
// lines ConsolePane's FLOAT_LINES counts.
const LINE = await page.evaluate(() => {
  const el = document.querySelector('.console-pane .message-content')
  return Number.parseFloat(getComputedStyle(el).lineHeight)
})
const T = 3 * LINE

// The last `count` user rows in *content* coordinates: the pane's scrollTop
// shares that origin, so a row sits `scrollTop - bottom` px above the fold
// and a target fold is a plain scrollTop.  Positions in content space do not
// move when the pane scrolls, so these stay good for the whole phase.
const lastInputs = (count) =>
  page.evaluate((n) => {
    const pane = document.querySelector('.console-pane')
    const paneTop = pane.getBoundingClientRect().top
    const scrollTop = pane.scrollTop
    return [...document.querySelectorAll('.console-pane > .stream-row[data-kind="user"]')]
      .slice(-n)
      .map((el) => {
        const box = el.getBoundingClientRect()
        const top = box.top - paneTop + scrollTop
        return { top, height: box.height, bottom: box.bottom - paneTop + scrollTop }
      })
  }, count)

// Put the fold `gap` px above a row's bottom edge — a gap smaller than the
// row's height lands inside it, and a negative one leaves it hanging into
// view.  The read-back is what the assertions compare, so a pane that ran out
// of scroll cannot pass silently.
const foldAt = async (row, gap) => {
  const at = await page.evaluate(
    ({ bottom, by }) => {
      const pane = document.querySelector('.console-pane')
      pane.scrollTop = bottom + by
      return {
        fold: Math.round(pane.scrollTop),
        want: Math.round(bottom + by),
        max: Math.round(pane.scrollHeight - pane.clientHeight),
      }
    },
    { bottom: row.bottom, by: gap },
  )
  await page.waitForTimeout(150)
  return at
}

// Everything the float's contract is read from.  `hit` is what the point at
// the box's own center resolves to and `chipHit` the point at the chip's:
// null when nothing is there, false when something underneath is, true when
// the float itself is.
const floatState = () =>
  page.evaluate(() => {
    const el = document.querySelector('.console-top-float')
    // The box is in the document whenever there is anything above the fold to
    // echo, shown or not — the pane measures it either way.  Not shown is what
    // visibility says.
    if (!el || getComputedStyle(el).visibility === 'hidden') return null
    const box = el.getBoundingClientRect()
    const paneEl = document.querySelector('.console-pane')
    const pane = paneEl.getBoundingClientRect()
    // The row the echo copies, for the alignment the box owes it — the float's
    // own inset is a look, the row's edges are what it lines up with.
    const row = paneEl.querySelector(':scope > .stream-row[data-kind="user"]')?.getBoundingClientRect()
    const content = el.querySelector('.message-content')
    const chip = el.querySelector('.message-toggle')
    const chipBox = chip?.getBoundingClientRect()
    const text = [...(content?.childNodes ?? [])]
      .filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent)
      .join('')
    const style = getComputedStyle(content)
    const at = (x, y) => {
      const found = document.elementFromPoint(x, y)
      return found ? el.contains(found) : null
    }
    return {
      text,
      top: Math.round(box.top),
      bottom: Math.round(box.bottom),
      left: Math.round(box.left),
      right: Math.round(box.right),
      paneTop: Math.round(pane.top),
      paneLeft: Math.round(pane.left),
      paneRight: Math.round(pane.right),
      paneBottom: Math.round(pane.bottom),
      rowLeft: row ? Math.round(row.left) : null,
      rowRight: row ? Math.round(row.right) : null,
      height: Math.round(box.height),
      line: Number.parseFloat(style.lineHeight),
      pointerEvents: getComputedStyle(el).pointerEvents,
      buttons: el.querySelectorAll('button').length,
      whiteSpace: style.whiteSpace,
      // The box is boxes not lines: scrollHeight carries the whole text, so
      // content taller than the box is what the clamp cut away.
      overflowY: content ? content.scrollHeight - content.clientHeight : 0,
      // The box's own three readings, plus the fade it paints with — the
      // gradient is the whole visual difference between a cut box and one
      // that ends where its text ends.
      clamped: content ? content.hasAttribute('data-clamped') : false,
      expanded: content ? !content.classList.contains('collapsed') : false,
      chip: chip !== null,
      fade: content ? getComputedStyle(content, '::before').backgroundImage : '',
      chipText: chip?.textContent?.trim() ?? null,
      hit: at(box.left + box.width / 2, box.top + box.height / 2),
      chipHit: chipBox ? at(chipBox.left + chipBox.width / 2, chipBox.top + chipBox.height / 2) : null,
    }
  })

const [A, B] = await lastInputs(3)

// P10a: three lines past A, inside B's answer — the float echoes A, word for
// word (the copy is the string, not a truncation of it).
const foldA = await foldAt(A, T + 12)
const shownA = await floatState()
{
  const ok = shownA !== null && shownA.text === FLOAT_A && foldA.fold === foldA.want
  console.log(
    `phase10 a box past the fold is echoed with its own text ${JSON.stringify({ fold: foldA, text: shownA?.text })} ${ok ? 'PASS' : 'FAIL'}`,
  )
  if (!ok) fails++
}

// P10b: A is one line, so the box is one line — no clamp, no fade, no chip —
// spanning exactly the row it copies and sitting inside the pane, out of the
// pointer's way (so the wheel still reaches the scroller and a click lands on
// what is underneath).  The 18 is the bubble's own 8px padding and 1px border.
{
  const f = shownA
  const ok =
    f !== null &&
    Math.abs(f.left - f.rowLeft) <= 1 &&
    Math.abs(f.right - f.rowRight) <= 1 &&
    f.top >= f.paneTop &&
    f.top + f.height <= f.paneBottom &&
    Math.abs(f.height - (f.line + 18)) <= 1 &&
    f.overflowY === 0 &&
    !f.clamped &&
    !f.chip &&
    f.buttons === 0 &&
    f.pointerEvents === 'none' &&
    // Never the float itself — the point under it belongs to the transcript.
    f.hit !== true
  console.log(`phase10 a one-line input is echoed whole, with nothing to open ${JSON.stringify(f)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10c: past B, the echo follows.
await foldAt(B, T + 12)
const shownB = await floatState()
{
  const ok = shownB !== null && shownB.text === FLOAT_B
  console.log(`phase10 the echo follows the last box above the fold ${JSON.stringify(shownB?.text?.slice(0, 24))} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P10d: the echo keeps the four lines B was typed as and stands three of them
// up, the fourth going under a fade — with a chip, because there is more of B
// than the box shows.  Its transcript row is the same text with the same
// `more ▾`, so the chip is the transcript's control, read at the fold.
{
  const f = shownB
  const rowToggles = await page.evaluate(
    () => document.querySelectorAll('.console-pane .stream-row[data-kind="user"] .message-toggle').length,
  )
  const ok =
    f !== null &&
    f.whiteSpace === 'pre-wrap' &&
    Math.abs(f.height - (3 * f.line + 18)) <= 1 &&
    // A whole line's worth of text is past the cut — which only the breaks
    // being kept can produce, since B on one line would not fill three.
    f.overflowY >= f.line &&
    f.clamped &&
    !f.expanded &&
    f.chip &&
    f.fade.includes('linear-gradient') &&
    f.chipText === 'more ▾' &&
    // The chip is the one thing here that takes the pointer.
    f.chipHit === true &&
    rowToggles > 0
  console.log(`phase10 a multi-line input keeps its breaks, fades at three lines, and offers the rest ${JSON.stringify({ whiteSpace: f?.whiteSpace, height: f?.height, line: f?.line, past: f?.overflowY, clamped: f?.clamped, fade: f?.fade?.slice(0, 21), chip: f?.chipText, chipHit: f?.chipHit, transcriptToggles: rowToggles })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10e: the chip opens the whole input, and closes it again — and the fade
// goes with the clamp, since a box showing everything has nothing to point at.
await page.click('.console-top-float .message-toggle')
await page.waitForTimeout(200)
{
  const open = await floatState()
  const okOpen =
    open !== null &&
    open.expanded &&
    !open.clamped &&
    open.chipText === 'less ▴' &&
    open.height > 3 * open.line + 18 &&
    open.fade === 'none'
  console.log(`phase10 the chip opens the whole input ${JSON.stringify({ expanded: open?.expanded, height: open?.height, chip: open?.chipText, fade: open?.fade })} ${okOpen ? 'PASS' : 'FAIL'}`)
  if (!okOpen) fails++

  await page.click('.console-top-float .message-toggle')
  await page.waitForTimeout(200)
  const shut = await floatState()
  const okShut =
    shut !== null &&
    !shut.expanded &&
    shut.clamped &&
    Math.abs(shut.height - (3 * shut.line + 18)) <= 1 &&
    shut.chipText === 'more ▾'
  console.log(`phase10 the chip closes it back to three lines ${JSON.stringify({ expanded: shut?.expanded, height: shut?.height, chip: shut?.chipText })} ${okShut ? 'PASS' : 'FAIL'}`)
  if (!okShut) fails++
}

// P10f: a box the fold has just cleared is echoed at once.  There is no grace
// band — 20px of it is enough, where the three-line threshold this replaced
// would have withheld the echo for another 40.
const foldJust = await foldAt(A, 20)
{
  const f = await floatState()
  const ok =
    f !== null && f.text === FLOAT_A && foldJust.fold === foldJust.want
  console.log(`phase10 a box 20px past the fold is echoed at once ${JSON.stringify({ fold: foldJust, text: f?.text?.slice(0, 16) })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10g: and what ends it is the echo's own room, not a number of lines.  The
// boundary is its bottom edge, measured off the box that is up: B's top four
// pixels below that edge and the echo stands, four pixels above it and the
// echo is gone.
const edge = (shown) => (shown ? shown.bottom - shown.paneTop : 0)
{
  const up = await floatState()
  const px = edge(up)
  await foldAt(B, -(B.height + px + 4))
  const under = await floatState()
  await foldAt(B, -(B.height + px - 4))
  const over = await floatState()
  const ok =
    up !== null && px > 0 &&
    under !== null && under.text === FLOAT_A &&
    over === null
  console.log(`phase10 the echo ends where the next input reaches its bottom edge ${JSON.stringify({ edge: px, below: under?.text?.slice(0, 16), above: over })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10h: eight pixels into A's own box — the fold has only just reached its
// top, and the echo is already up naming it.  That is the handover: the echo is
// the same text at the same width under the same clamp, so it covers what is
// still showing rather than sitting beside it.  The row's bottom ends up no
// lower than the echo's, which is what "covers" means here.
await foldAt(A, 8 - A.height)
{
  const f = await floatState()
  const uncovered = await page.evaluate(() => {
    const rows = [...document.querySelectorAll('.console-pane > .stream-row[data-kind="user"]')]
    const box = document.querySelector('.console-top-float')?.getBoundingClientRect()
    if (!box) return null
    return Math.round(rows[rows.length - 3].getBoundingClientRect().bottom - box.bottom)
  })
  const ok = f !== null && f.text === FLOAT_A && uncovered !== null && uncovered <= 1
  console.log(`phase10 the echo takes over the moment the box's top reaches the fold ${JSON.stringify({ text: f?.text?.slice(0, 16), uncovered })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10i: at the very top there is nothing above the fold to echo.
await page.evaluate(() => {
  document.querySelector('.console-pane').scrollTop = 0
})
await page.waitForTimeout(150)
{
  const f = await floatState()
  const ok = f === null
  console.log(`phase10 nothing above the fold at the top of the transcript ${JSON.stringify(f)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10j: pinned to the live tail — the far end of C's answer — the echo names
// C, the turn being answered.  This is the reading the float exists for while
// a reply streams: the prompt that asked for it is a screen or more off the
// top, and the answer on screen cannot say which turn it belongs to.
await page.evaluate(() => {
  const el = document.querySelector('.console-pane')
  el.scrollTop = el.scrollHeight
})
await page.waitForTimeout(150)
{
  const f = await floatState()
  const ok = f !== null && f.text === FLOAT_C
  console.log(`phase10 at the live tail the echo names the turn being answered ${JSON.stringify(f?.text?.slice(0, 24))} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10k: the transcript's own box — the one the float is a copy of — is read
// the same way, which is the point of the echo: one box, one reading, whether
// it sits in a row or over the top edge.  A (one line) is cut nowhere and
// offers nothing; B (four short lines) is the same three lines and a chip the
// float showed, in the row this time.
const rowState = (fromEnd) =>
  page.evaluate((n) => {
    const rows = [...document.querySelectorAll('.console-pane > .stream-row[data-kind="user"]')]
    const content = rows[rows.length - n]?.querySelector('.message-content')
    if (!content) return null
    return {
      height: Math.round(content.getBoundingClientRect().height),
      line: Number.parseFloat(getComputedStyle(content).lineHeight),
      whiteSpace: getComputedStyle(content).whiteSpace,
      past: content.scrollHeight - content.clientHeight,
      collapsed: content.classList.contains('collapsed'),
      clamped: content.hasAttribute('data-clamped'),
      chip: content.querySelector('.message-toggle')?.textContent?.trim() ?? null,
      fade: getComputedStyle(content, '::before').backgroundImage,
    }
  }, fromEnd)

{
  const short = await rowState(3)
  const long = await rowState(2)
  const ok =
    short !== null &&
    short.whiteSpace === 'pre-wrap' &&
    short.collapsed &&
    !short.clamped &&
    short.chip === null &&
    long !== null &&
    long.whiteSpace === 'pre-wrap' &&
    long.collapsed &&
    long.clamped &&
    Math.abs(long.height - (3 * long.line + 18)) <= 1 &&
    long.past >= long.line &&
    long.chip === 'more ▾' &&
    long.fade.includes('linear-gradient')
  console.log(`phase10 the transcript's own boxes read exactly as the echo does ${JSON.stringify({ short: { height: short?.height, clamped: short?.clamped, chip: short?.chip }, long: { height: long?.height, line: long?.line, past: long?.past, clamped: long?.clamped, chip: long?.chip } })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10l: a box is read twice — its row in the transcript, and the echo over the
// fold — and it is one message, so opening it in either place opens it in both.
// This is the direction the reader meets first: they open a message in the
// transcript, scroll on, and the echo that takes it over comes up already open.
{
  // B's row in view with the echo still naming A above it, so the chip about to
  // be clicked is the transcript's own and nothing is covering it.
  const [, parked] = await lastInputs(3)
  await foldAt(parked, -(parked.height + 60))
  await page
    .locator('.console-pane .stream-row[data-kind="user"]', { hasText: 'not on retry' })
    .locator('.message-toggle')
    .click()
  const opened = await rowState(2)
  // Then B's top crosses the fold: the echo takes it over, and it is open.
  const [, moved] = await lastInputs(3)
  await foldAt(moved, 20 - moved.height)
  const f = await floatState()
  const ok =
    opened !== null && opened.collapsed === false &&
    f !== null && f.expanded && f.chipText === 'less ▴' &&
    f.height > 3 * f.line + 18
  console.log(`phase10 opening a message in the transcript opens the echo that takes it over ${JSON.stringify({ rowCollapsed: opened?.collapsed, floatExpanded: f?.expanded, height: f?.height, line: f?.line })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P10m: two inputs can read the same, and the echo's state follows the box it
// *names*, not the one it used to.  The twin is the same text as B and has
// never been touched, so the two differ in exactly one way — which block is
// behind them — and nothing in the echo's content can tell them apart.  What
// each echo should read is taken from its own row, so the assertion holds
// whichever way the two stand.
await page.waitForSelector('button:has-text("Send")', { timeout: 8000 })
await page.fill('textarea.input-bar-textarea', FLOAT_B)
await page.click('button:has-text("Send")')
await waitPinned()
await page.waitForTimeout(400)
{
  const rows4 = await lastInputs(4) // A, B, C, and B again
  const openAt = (n) =>
    page.evaluate(
      (i) =>
        ![...document.querySelectorAll('.console-pane > .stream-row[data-kind="user"]')][i]
          .querySelector('.message-content')
          .classList.contains('collapsed'),
      n,
    )
  const open = [await openAt(1), await openAt(3)]
  await foldAt(rows4[1], 6 - rows4[1].height)
  const overB = await floatState()
  await foldAt(rows4[3], 6 - rows4[3].height)
  const overTwin = await floatState()
  const ok =
    open[0] !== open[1] &&
    overB !== null && overB.expanded === open[0] &&
    overTwin !== null && overTwin.expanded === open[1]
  console.log(`phase10 an echo over a second box with the same text reads that box's state ${JSON.stringify({ open, overB: overB && { expanded: overB.expanded, h: overB.height }, overTwin: overTwin && { expanded: overTwin.expanded, h: overTwin.height } })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 11: the model + effort pill ---
//
// The pill shows the live spec and tier together ("mock-model high"), and
// its menu is four rows: the three slots, then the effort control.  A slot
// click switches the model; the effort row cycles on its label and takes a
// drag on its rail.  The mock ships two slots on the live spec and one on a
// `[1m]` spec, so the several-rows-selected case and the window column are
// both live.

// P11a: the closed pill reads "spec tier" as one line, and it is the tier
// the server holds (the mock's session starts at "high").
const pillText = async () =>
  (await page.locator('.model-toggle').textContent())?.replace(/\s+/g, ' ').trim()
const effortRow = async () => ({
  value: (await page.locator('.effort-value').textContent())?.trim(),
  now: await page.locator('.effort-rail').getAttribute('aria-valuenow'),
  text: await page.locator('.effort-rail').getAttribute('aria-valuetext'),
  checked: await page.locator('.model-menu-item[aria-checked="true"]').count(),
  open: await page.locator('.model-menu').count(),
})
const waitPill = (want) =>
  page.waitForFunction(
    (w) =>
      document.querySelector('.model-toggle')?.textContent?.replace(/\s+/g, ' ').trim() === w,
    want,
    { timeout: 8000 },
  )
{
  await waitPill('mock-model high')
  const ok = (await pillText()) === 'mock-model high'
  console.log(`phase11 the pill reads "spec tier" (${JSON.stringify(await pillText())}) ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11b: four rows.  The three slots carry the spec they name and that
// spec's window; the fourth is the effort control, parked at the stop the
// stored tier collapses onto.  Exactly ONE slot row reads selected — the
// one the conversation was picked by — even though `flash` names the same
// model as `default`: the highlight follows the slot, not the spec.
// The checked rows' slot names.  Read the name element, not the row's text:
// the row is a flex line, so its textContent runs the three parts together.
const selectedRow = async () =>
  (await page.locator('.model-menu-item[aria-checked="true"] .model-menu-name').allTextContents())
    .map((t) => t.trim())
await page.locator('.model-toggle').click()
await page.waitForSelector('.model-menu')
{
  const rows = await page.locator('.model-menu-item').allTextContents()
  const state = await effortRow()
  const picked = await selectedRow()
  const ok =
    rows.length === 3 &&
    rows[0].includes('default') && rows[0].includes('mock-model') && rows[0].includes('200.0K') &&
    rows[1].includes('pro') && rows[1].includes('mock-model[1m]') && rows[1].includes('1.0M') &&
    rows[2].includes('flash') &&
    picked.join() === 'default' &&
    state.value === 'high' && state.now === '4'
  console.log(`phase11 menu shows three slots and the effort row, one of them selected ${JSON.stringify({ rows, picked, ...state })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11c: the row the conversation holds is highlighted even when another row
// names the same model — and picking that other row moves the highlight
// while changing nothing else about the model.  This is the case the spec
// alone cannot express, and the reason the slot is stored at all.
{
  const before = await selectedRow()
  await page.locator('.model-menu-item', { hasText: 'flash' }).click()
  await page.waitForFunction(
    () =>
      document.querySelector('.model-menu-item[aria-checked="true"]')
        ?.textContent?.trim().startsWith('flash') === true,
    null,
    { timeout: 8000 },
  )
  const picked = await selectedRow()
  const text = await pillText()
  const state = await effortRow()
  const ok =
    before.join() === 'default' && picked.join() === 'flash' &&
    text === 'mock-model high' && state.open === 1
  console.log(`phase11 a pick between two slots naming the SAME model moves the highlight only ${JSON.stringify({ before, picked, text, open: state.open })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11d: a pick that DOES change the model — pro names a `[1m]` spec — moves
// both the spec in the pill and the highlighted row.  The menu stays open
// (a picker you compare within).
{
  await page.locator('.model-menu-item', { hasText: 'pro' }).click()
  await waitPill('mock-model[1m] high')
  const state = await effortRow()
  const picked = await selectedRow()
  const ok = picked.join() === 'pro' && state.open === 1
  console.log(`phase11 a pick that changes the spec moves the pill and the highlight ${JSON.stringify({ picked, open: state.open })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11e: the label click cycles one tier at a time — high → xhigh — and the
// menu stays open, so a trip across the scale is one open, not one per step.
{
  await page.locator('.effort-label').click()
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'xhigh',
    null,
    { timeout: 8000 },
  )
  const state = await effortRow()
  const ok = state.value === 'xhigh' && state.now === '5' && state.text === 'xhigh' && state.open === 1
  console.log(`phase11 the effort label cycles one tier to xhigh ${JSON.stringify(state)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11f: the drag.  The knob follows the pointer, the row names the stop it
// would commit — and the wire is untouched until release, however many
// stops the pointer crosses.  Then exactly one set_effort lands, on the
// stop nearest where the pointer stopped.
{
  const rail = await page.locator('.effort-rail').boundingBox()
  const cy = rail.y + rail.height / 2
  const before = (await sendControl('get_mutations')).mutations.length
  // Inset by a couple of px at both ends: the end stops sit ON the rail's
  // edges, and a press exactly on the boundary lands outside the box (no
  // capture, no drag).  The inset is far inside the ~1/7-width rounding
  // tolerance, so each point still resolves to the stop it names.
  const LAST = 7 // the eighth stop; EFFORT_STOPS has no client-side export here
  const atStop = (i) => rail.x + 2 + ((rail.width - 4) * i) / LAST

  await page.mouse.move(atStop(LAST), cy)
  await page.mouse.down()
  await page.mouse.move(atStop(2), cy, { steps: 3 })
  const mid = await effortRow()
  const midMutations = (await sendControl('get_mutations')).mutations.length
  await page.mouse.move(atStop(0), cy, { steps: 5 })
  await page.mouse.up()
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'none',
    null,
    { timeout: 8000 },
  )
  const after = (await sendControl('get_mutations')).mutations
  const landed = after[after.length - 1]
  const ok =
    mid.value === 'low' && mid.now === '2' &&
    midMutations === before &&
    after.length === before + 1 &&
    landed.cmd === 'set_effort' && landed.tier === 'none'
  console.log(`phase11 a drag tracks live and commits once ${JSON.stringify({ mid, midMutations, before, after: after.length, landed })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11g: the arrows clamp at the ends — a slider is a scale, and stepping
// off the top onto `none` would turn thinking off behind the user's back.
{
  await page.locator('.effort-rail').press('ArrowRight') // none → minimal
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'minimal',
    null,
    { timeout: 8000 },
  )
  await page.locator('.effort-rail').press('ArrowLeft') // back to none
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'none',
    null,
    { timeout: 8000 },
  )
  await page.locator('.effort-rail').press('ArrowLeft') // still none — clamped
  await page.waitForTimeout(200)
  const state = await effortRow()
  const ok = state.value === 'none' && state.now === '0'
  console.log(`phase11 the rail's arrows step and clamp ${JSON.stringify(state)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11h: the tier the pointer picks is on screen the moment it is released,
// not one round trip later.  The rail renders its in-flight stop only while
// the pointer is down, so a readout that waits for the server's echo falls
// back to the tier the server is still holding on release — the old one —
// and blinks the picked one back when the echo finally lands.  The mock
// parks that echo, so while it is held the tier on screen can only be the
// client's own; releasing it then confirms rather than moves.
{
  await sendControl('hold_effort_echo', { hold: true })
  const rail = await page.locator('.effort-rail').boundingBox()
  const cy = rail.y + rail.height / 2
  const before = (await sendControl('get_mutations')).mutations.length
  const LAST = 7 // the eighth stop; EFFORT_STOPS has no client-side export here
  const atStop = (i) => rail.x + 2 + ((rail.width - 4) * i) / LAST

  // A click, not a drag: down and up land on the same stop, so the commit
  // is the whole gesture — the case where the flash is the only feedback.
  await page.mouse.move(atStop(6), cy)
  await page.mouse.down()
  await page.mouse.up()
  const state = await effortRow()
  const pill = await pillText()
  const after = (await sendControl('get_mutations')).mutations
  const landed = after[after.length - 1]
  const ok =
    state.value === 'max' && state.now === '6' && state.text === 'max' &&
    pill === 'mock-model[1m] max' &&
    after.length === before + 1 &&
    landed.cmd === 'set_effort' && landed.tier === 'max'
  console.log(`phase11 a click shows the picked tier before the server's echo ${JSON.stringify({ state, pill, landed })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // And the echo agrees with it — the optimistic value is not a second,
  // different answer that the server has to walk back.
  await sendControl('hold_effort_echo', { hold: false })
  await page.waitForTimeout(250)
  const settled = await effortRow()
  const ok2 = settled.value === 'max' && settled.now === '6' && settled.text === 'max'
  console.log(`phase11 the parked echo confirms the optimistic tier ${JSON.stringify(settled)} ${ok2 ? 'PASS' : 'FAIL'}`)
  if (!ok2) fails++
}

// P11i: the busy gate.  A turn starting anywhere takes the picker's gate
// away, so the open menu closes rather than offering switches the server
// would reject — and it comes back when the turn ends.
{
  await sendControl('set_busy', { busy: true })
  await page.waitForFunction(
    () => document.querySelector('.model-toggle')?.disabled === true,
    null,
    { timeout: 8000 },
  )
  const closed = (await page.locator('.model-menu').count()) === 0
  await page.locator('.model-toggle').click({ force: true })
  await page.waitForTimeout(150)
  const stillClosed = (await page.locator('.model-menu').count()) === 0
  await sendControl('set_busy', { busy: false })
  await page.waitForFunction(
    () => document.querySelector('.model-toggle')?.disabled === false,
    null,
    { timeout: 8000 },
  )
  const ok = closed && stillClosed
  console.log(`phase11 a turn closes the menu and disables the pill ${JSON.stringify({ closed, stillClosed })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11j: another tab's switch.  The broadcast updates the pill AND the menu
// it has open — a session_info is not a reason to close a popup.
{
  await page.locator('.model-toggle').click()
  await page.waitForSelector('.model-menu')
  await sendControl('set_effort', { tier: 'xhigh' })
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'xhigh',
    null,
    { timeout: 8000 },
  )
  const state = await effortRow()
  const ok = state.open === 1 && state.now === '5' && state.text === 'xhigh'
  console.log(`phase11 another tab's tier moves the open menu ${JSON.stringify(state)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11k: this tab's own two switches ride the same session_info, so the pill
// follows the server rather than a local guess — including across a reload,
// which replays them from the mock's session.
{
  await sendControl('set_model', { slot: 'flash' })
  await waitPill('mock-model xhigh')
  await page.keyboard.press('Escape')
  await page.waitForFunction(
    () => document.querySelector('.model-menu') === null,
    null,
    { timeout: 8000 },
  )
  await page.reload()
  await page.waitForSelector('.model-toggle', { timeout: 15000 })
  await page.locator('.model-toggle').click()
  await page.waitForSelector('.model-menu')
  const picked = await selectedRow()
  const text = await pillText()
  const ok = text === 'mock-model xhigh' && picked.join() === 'flash'
  console.log(`phase11 the pill and the picked row replay from the server after a reload ${JSON.stringify({ text, picked })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P11l: a slot retargeted underneath a live conversation.  The conversation
// still runs the model it was created with — the spec is what runs — so the
// stored slot no longer names it, and highlighting that row would claim a
// model this conversation has never asked for.  The highlight falls back to
// whatever row DOES name the running model.
{
  await sendControl('retarget_slot', { slot: 'flash', spec: 'other-model' })
  await page.waitForFunction(
    () =>
      document.querySelector('.model-menu-item[aria-checked="true"]')
        ?.textContent?.trim().startsWith('default') === true,
    null,
    { timeout: 8000 },
  )
  const picked = await selectedRow()
  const text = await pillText()
  const ok = picked.join() === 'default' && text === 'mock-model xhigh'
  console.log(`phase11 a retargeted slot stops claiming the conversation ${JSON.stringify({ picked, text })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await page.keyboard.press('Escape')
  await page.waitForFunction(
    () => document.querySelector('.model-menu') === null,
    null,
    { timeout: 8000 },
  )
}

// P11m: a tier the scale does not hold.  `TODDLER_EFFORT_LEVEL` is never
// validated, so an unrecognized one reaches a conversation row and the
// picker has to show it: the knob parks at `max` — where the endpoint's own
// coercion sends the request — while the row still names the tier the
// server holds.
{
  await page.locator('.model-toggle').click()
  await page.waitForSelector('.model-menu')
  await sendControl('force_effort', { tier: 'ludicrous' })
  await page.waitForFunction(
    () => document.querySelector('.effort-value')?.textContent?.trim() === 'ludicrous',
    null,
    { timeout: 8000 },
  )
  const state = await effortRow()
  const ok = state.now === '6' && state.text === 'ludicrous' && state.open === 1
  console.log(`phase11 an unknown tier parks at max and keeps its name ${JSON.stringify(state)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await page.keyboard.press('Escape')
  await page.waitForFunction(
    () => document.querySelector('.model-menu') === null,
    null,
    { timeout: 8000 },
  )
}

// P11n: the two popups exclude each other on the keyboard path as well.
// Tabbing out of the open mode menu reaches the model pill; Enter there
// must leave exactly one menu on screen.  Two independent `open` refs would
// leave both up — a few dozen pixels apart and overlapping — because the
// pointer path (one trigger is always outside the other) has no keyboard
// equivalent.
{
  await page.locator('.mode-toggle').focus()
  await page.keyboard.press('Enter')
  const opened = await page.locator('.mode-menu').count()
  for (let i = 0; i < 4; i++) await page.keyboard.press('Tab')
  const landed = await page.evaluate(() => document.activeElement?.className)
  await page.keyboard.press('Enter')
  await page.waitForTimeout(200)
  const mode = await page.locator('.mode-menu').count()
  const model = await page.locator('.model-menu').count()
  const ok = opened === 1 && landed === 'model-toggle' && mode === 0 && model === 1
  console.log(`phase11 the two popups exclude each other from the keyboard too ${JSON.stringify({ opened, landed, mode, model })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
  await page.keyboard.press('Escape')
}

// --- Phase 12: a shell call reads as a Bash card ---

// The card shows the command and its output outright: a title carrying the
// call's own description, then IN and OUT rows clipped to three lines.  A
// clipped row is the control — it copies (IN) and opens its whole content in
// the editor pane, which is the first thing the editor shows that no path
// backs onto.
await page.fill('textarea.input-bar-textarea', 'shell: count the python files')
await page.click('button:has-text("Send")')
await page.waitForSelector('.tool-card', { timeout: 8000 })
let shellCard = null
{
  await page.waitForTimeout(300)
  shellCard = await page.locator('.tool-call').last().evaluate((el) => {
    const card = el.querySelector('.tool-card')
    const row = (side) => {
      const box = card.querySelector(`.tool-card-row[data-row="${side}"]`)
      const label = box.querySelector('.tool-card-section-title')
      const text = box.querySelector('.tool-card-text')
      const line = parseFloat(getComputedStyle(text).lineHeight)
      return {
        label: label.textContent.trim(),
        // The label column is sized to its own label, so a label has to sit
        // wholly left of the text it labels rather than run into it.
        labelFits: label.getBoundingClientRect().right <= text.getBoundingClientRect().left,
        clamped: box.hasAttribute('data-clamped'),
        role: box.getAttribute('role'),
        lines: Math.round(text.clientHeight / line),
        text: text.textContent,
        faded: getComputedStyle(box, '::before').backgroundImage.includes('linear-gradient'),
      }
    }
    return {
      name: el.querySelector('.tool-call-name')?.textContent.trim() ?? null,
      desc: el.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
      nameSize: parseFloat(getComputedStyle(el.querySelector('.tool-call-name')).fontSize),
      bodySize: parseFloat(getComputedStyle(document.body).fontSize),
      // The title is read as ordinary output — the box holds only the rows,
      // and the heading is above it.
      titleInCard: card.querySelectorAll('.tool-call-heading').length,
      copy: card.querySelectorAll('.tool-card-copy').length,
      in: row('in'),
      out: row('out'),
    }
  })
  const ok =
    shellCard.name === 'Bash' &&
    shellCard.desc === 'count the Python files per directory' &&
    // The heading is a step above the body type — the shared rule's whole
    // point, and the reason it lives in shared/ for the next tool to use.
    shellCard.nameSize > shellCard.bodySize &&
    shellCard.titleInCard === 0 &&
    shellCard.copy === 1 &&
    // The pair a command reads as, and both labels clear of their text.
    shellCard.in.label === 'IN' &&
    shellCard.out.label === 'OUT' &&
    shellCard.in.labelFits &&
    shellCard.out.labelFits &&
    // Three lines each, and both cut — the fade and the control follow the
    // clip rather than the text.
    shellCard.in.clamped &&
    shellCard.in.lines === 3 &&
    shellCard.in.faded &&
    shellCard.in.role === 'button' &&
    shellCard.out.clamped &&
    shellCard.out.lines === 3
  console.log(`phase12 a shell call reads as a Bash card ${JSON.stringify({ name: shellCard.name, desc: shellCard.desc, nameSize: shellCard.nameSize, bodySize: shellCard.bodySize, titleInCard: shellCard.titleInCard, legacyHeader: shellCard.legacyHeader, copy: shellCard.copy, inLabel: shellCard.in.label, outLabel: shellCard.out.label, inLines: shellCard.in.lines, outLines: shellCard.out.lines })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P12b: the gutter mark lines up with the title, not with the box — the
// shell row's first line is the title, so it takes the default inset where
// every other tool's mark sits inside its card's header.
{
  const marks = await page.locator('.stream-row[data-kind="tool"][data-tool="shell"]').last().evaluate((row) => {
    const mark = row.querySelector('.status-mark')
    const title = row.querySelector('.tool-call-heading')
    const box = row.querySelector('.tool-card')
    const mid = (el) => el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2
    return {
      markMid: mark ? mid(mark) : null,
      titleMid: title ? mid(title) : null,
      boxTop: box ? box.getBoundingClientRect().top : null,
      titleTop: title ? title.getBoundingClientRect().top : null,
      tool: row.getAttribute('data-tool'),
    }
  })
  const ok =
    marks.tool === 'shell' &&
    marks.markMid !== null &&
    // Centerd on the title's line, which itself starts at the row's top —
    // and so, unlike the in-card case, above the box.
    Math.abs(marks.markMid - marks.titleMid) <= 3 &&
    marks.titleTop < marks.boxTop
  console.log(`phase12 the gutter mark aligns with the title, above the box ${JSON.stringify({ markMid: marks.markMid, titleMid: marks.titleMid, titleTop: marks.titleTop, boxTop: marks.boxTop })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P12c: the copy button writes the command, and copying is not opening —
// the click must not reach the row's own handler.
{
  await page.evaluate(() => {
    window.__copied = null
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: {
        writeText: (text) => {
          window.__copied = text
          return Promise.resolve()
        },
      },
    })
  })
  await page.locator('.tool-card').last().locator('.tool-card-copy').click()
  await page.waitForTimeout(150)
  const state = await page.evaluate(() => ({
    copied: window.__copied,
    tabs: document.querySelectorAll('.editor-tab').length,
    icon: document.querySelector('.tool-card-copy')?.classList.contains('copied') ?? false,
  }))
  const ok =
    state.copied === shellCard.in.text && state.tabs === 0 && state.icon === true
  console.log(`phase12 the IN row copies the command without opening it ${JSON.stringify({ chars: state.copied?.length, tabs: state.tabs, icon: state.icon })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P12d: a clipped row opens its whole content in the editor, read-only — and
// clicking it again focuses that tab rather than opening a second one.
{
  const title = 'Bash — count the Python files per directory'
  const outTitle = 'Bash output — count the Python files per directory'
  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="in"]').click()
  await page.waitForTimeout(300)
  const opened = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
    status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
  }))
  // The doc is the whole command, not the three lines the card showed.
  const ok =
    opened.tabs.length === 1 &&
    opened.active === title &&
    opened.header === title &&
    opened.doc.includes('done') &&
    opened.status?.startsWith('read-only') === true
  console.log(`phase12 the IN row opens the whole command in the editor ${JSON.stringify({ tabs: opened.tabs, active: opened.active, status: opened.status, docLines: opened.doc.split('\n').length })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // Read-only: typing into the buffer must not change it.
  const before = opened.doc
  await page.locator('.editor-cm .cm-content').click()
  await page.keyboard.type('zzz')
  await page.waitForTimeout(150)
  const after = await page.evaluate(() => document.querySelector('.editor-cm .cm-content')?.textContent ?? '')
  const okRo = after === before
  console.log(`phase12 the text tab refuses edits ${JSON.stringify({ changed: after !== before })} ${okRo ? 'PASS' : 'FAIL'}`)
  if (!okRo) fails++

  // The OUT row is its own tab; the command's tab stays one tab.
  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="out"]').click()
  await page.waitForTimeout(300)
  const out = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  }))
  const okOut =
    out.tabs.length === 2 &&
    // The output tab names its side — two tabs called the same thing would
    // be indistinguishable in the strip.
    out.tabs.includes(outTitle) &&
    out.active === outTitle &&
    out.doc.includes('line 10 of the listing')
  console.log(`phase12 the OUT row opens the output as its own tab ${JSON.stringify({ tabs: out.tabs, docLines: out.doc.split('\n').length })} ${okOut ? 'PASS' : 'FAIL'}`)
  if (!okOut) fails++

  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="in"]').click()
  await page.waitForTimeout(250)
  const again = await page.evaluate(() => ({
    tabs: document.querySelectorAll('.editor-tab').length,
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
  }))
  const okAgain = again.tabs === 2 && again.active === title
  console.log(`phase12 a second click focuses the tab it already opened ${JSON.stringify(again)} ${okAgain ? 'PASS' : 'FAIL'}`)
  if (!okAgain) fails++
}
// P12e: a call that fits its three lines is plain text — no fade, no cursor,
// no tab.  The failure fixture is also the card's error reading.
{
  await page.fill('textarea.input-bar-textarea', 'fail: run it')
  await page.click('button:has-text("Send")')
  await page.waitForTimeout(400)
  const short = await page.locator('.tool-card').last().evaluate((el) => {
    const box = el.querySelector('.tool-card-row[data-row="in"]')
    return {
      clamped: box.hasAttribute('data-clamped'),
      role: box.getAttribute('role'),
      error: el.classList.contains('error'),
      outError: el.querySelector('.tool-card-row[data-row="out"] .tool-card-text')?.classList.contains('error') ?? false,
      out: el.querySelector('.tool-card-row[data-row="out"] .tool-card-text')?.textContent ?? '',
    }
  })
  const tabsBefore = await page.locator('.editor-tab').count()
  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="in"]').click()
  await page.waitForTimeout(250)
  const tabsAfter = await page.locator('.editor-tab').count()
  const ok =
    short.clamped === false &&
    short.role === null &&
    short.error &&
    short.outError &&
    short.out === 'exit status 1' &&
    tabsAfter === tabsBefore
  console.log(`phase12 a row that fits stays plain text, and a failed call reads as one ${JSON.stringify({ clamped: short.clamped, role: short.role, error: short.error, out: short.out, tabsAfter })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 13: a search call reads as a Grep card ---

// A search is the second reader of the tool card: the same title and the
// same clipped rows.  What it was told to do is a pattern rather than a
// command, so its IN row carries that and its OUT row the matches — and with
// two rows, each tab names its side, exactly as the Bash card's do.
const GREP_DESC = 'find every place the search root is resolved'
await page.fill('textarea.input-bar-textarea', 'grep: find the search root')
await page.click('button:has-text("Send")')
// Waiting on `.tool-card` would pass at once — the Bash card's box is still
// in the DOM — so wait on the new card's own title instead.
await page.waitForFunction(
  () => [...document.querySelectorAll('.tool-call-name')].some((el) => el.textContent.trim() === 'Grep'),
  { timeout: 8000 },
)
let grepCard = null
{
  await page.waitForTimeout(300)
  grepCard = await page.locator('.tool-call').last().evaluate((el) => {
    const card = el.querySelector('.tool-card')
    const row = (side) => {
      const box = card.querySelector(`.tool-card-row[data-row="${side}"]`)
      const label = box.querySelector('.tool-card-section-title')
      const text = box.querySelector('.tool-card-text')
      const line = parseFloat(getComputedStyle(text).lineHeight)
      return {
        label: label.textContent.trim(),
        // The label column sizes to its own label, and the label must not
        // run into the text it labels.
        labelFits: label.getBoundingClientRect().right <= text.getBoundingClientRect().left,
        text: text.textContent,
        clamped: box.hasAttribute('data-clamped'),
        role: box.getAttribute('role'),
        lines: Math.round(text.clientHeight / line),
        faded: getComputedStyle(box, '::before').backgroundImage.includes('linear-gradient'),
      }
    }
    return {
      name: el.querySelector('.tool-call-name')?.textContent.trim() ?? null,
      desc: el.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
      nameSize: parseFloat(getComputedStyle(el.querySelector('.tool-call-name')).fontSize),
      bodySize: parseFloat(getComputedStyle(document.body).fontSize),
      // The heading lives above the box rather than inside it.
      rows: card.querySelectorAll('.tool-card-row').length,
      // Output is not a thing to paste anywhere: the copy button is the
      // command's alone, and a search has no command.
      copy: card.querySelectorAll('.tool-card-copy').length,
      in: row('in'),
      out: row('out'),
    }
  })
  const ok =
    grepCard.name === 'Grep' &&
    grepCard.desc === GREP_DESC &&
    grepCard.nameSize > grepCard.bodySize &&
    // Two rows: the pattern the call was given, and what it found.
    grepCard.rows === 2 &&
    grepCard.copy === 0 &&
    // A search's first row is named for what it holds rather than for its
    // place in the pair, and the label column has to make room for the word.
    grepCard.in.label === 'PAT' &&
    grepCard.in.labelFits &&
    grepCard.out.label === 'OUT' &&
    // The pattern fits its three lines, so its row is not a control — the
    // clip is the affordance, and nothing here is past it.
    grepCard.in.text === 'search_path' &&
    grepCard.in.clamped === false &&
    grepCard.in.role === null &&
    grepCard.out.clamped &&
    grepCard.out.role === 'button' &&
    grepCard.out.lines === 3 &&
    grepCard.out.faded
  console.log(`phase13 a search call reads as a Grep card ${JSON.stringify({ name: grepCard.name, desc: grepCard.desc, rows: grepCard.rows, copy: grepCard.copy, inLabel: grepCard.in.label, inFits: grepCard.in.labelFits, inText: grepCard.in.text, inClamped: grepCard.in.clamped, outLabel: grepCard.out.label, outLines: grepCard.out.lines, outRole: grepCard.out.role, faded: grepCard.out.faded })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P13b: a search's first line is its title too, so its mark takes the same
// inset the Bash card's does — the alignment follows the card, not the tool.
{
  const marks = await page.locator('.stream-row[data-kind="tool"][data-tool="grep"]').last().evaluate((row) => {
    const mark = row.querySelector('.status-mark')
    const title = row.querySelector('.tool-call-heading')
    const box = row.querySelector('.tool-card')
    const mid = (el) => el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2
    return {
      markMid: mark ? mid(mark) : null,
      titleMid: title ? mid(title) : null,
      titleTop: title ? title.getBoundingClientRect().top : null,
      boxTop: box ? box.getBoundingClientRect().top : null,
    }
  })
  const ok =
    marks.markMid !== null &&
    Math.abs(marks.markMid - marks.titleMid) <= 3 &&
    marks.titleTop < marks.boxTop
  console.log(`phase13 the gutter mark aligns with the title, above the box ${JSON.stringify(marks)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P13c: the result row opens the whole match list, read-only, while the
// pattern row — which fits — stays plain text and opens nothing.  The tab
// counts are relative: earlier phases leave tabs of their own open.
{
  const title = `Grep output — ${GREP_DESC}`
  const tabsBefore = await page.locator('.editor-tab').count()
  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="in"]').click()
  await page.waitForTimeout(250)
  const tabsAfterPattern = await page.locator('.editor-tab').count()
  const okPattern = tabsAfterPattern === tabsBefore
  console.log(`phase13 the pattern row is plain text, with nothing to open ${JSON.stringify({ tabsBefore, tabsAfterPattern })} ${okPattern ? 'PASS' : 'FAIL'}`)
  if (!okPattern) fails++

  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="out"]').click()
  await page.waitForTimeout(300)
  const opened = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
    status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
  }))
  // The twelfth match is one the three-line clip never showed, and the tab
  // names its side — a two-row search card has two tabs to tell apart.
  const ok =
    opened.tabs.length === tabsBefore + 1 &&
    opened.active === title &&
    opened.header === title &&
    opened.doc.includes('search.py:98:') &&
    opened.status?.startsWith('read-only') === true
  console.log(`phase13 the OUT row opens the whole result in the editor ${JSON.stringify({ tabs: opened.tabs.length, active: opened.active, status: opened.status, docLines: opened.doc.split('\n').length })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="out"]').click()
  await page.waitForTimeout(250)
  const again = await page.evaluate(() => ({
    tabs: document.querySelectorAll('.editor-tab').length,
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
  }))
  const okAgain = again.tabs === tabsBefore + 1 && again.active === title
  console.log(`phase13 a second click focuses the tab it already opened ${JSON.stringify(again)} ${okAgain ? 'PASS' : 'FAIL'}`)
  if (!okAgain) fails++
}
// P13d: the other search tool reads under its own name, and a result that
// fits its three lines stays plain text — no control, and nothing to open.
{
  await page.fill('textarea.input-bar-textarea', 'glob: list the search tools')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    () => [...document.querySelectorAll('.tool-call-name')].some((el) => el.textContent.trim() === 'Glob'),
    { timeout: 8000 },
  )
  await page.waitForTimeout(300)
  const tabsBefore = await page.locator('.editor-tab').count()
  const globCard = await page.locator('.tool-call').last().evaluate((el) => {
    const card = el.querySelector('.tool-card')
    const box = card.querySelector('.tool-card-row[data-row="out"]')
    return {
      name: el.querySelector('.tool-call-name')?.textContent.trim() ?? null,
      desc: el.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
      rows: card.querySelectorAll('.tool-card-row').length,
      pattern: card.querySelector('.tool-card-row[data-row="in"] .tool-card-text')?.textContent ?? '',
      patternLabel: card.querySelector('.tool-card-row[data-row="in"] .tool-card-section-title')?.textContent.trim() ?? '',
      clamped: box.hasAttribute('data-clamped'),
      role: box.getAttribute('role'),
      text: box.querySelector('.tool-card-text')?.textContent ?? '',
    }
  })
  await page.locator('.tool-card').last().locator('.tool-card-row[data-row="out"]').click()
  await page.waitForTimeout(250)
  const tabsAfter = await page.locator('.editor-tab').count()
  const ok =
    globCard.name === 'Glob' &&
    globCard.desc === 'list the search tools' &&
    globCard.rows === 2 &&
    globCard.pattern === 'tools/*.py' &&
    globCard.patternLabel === 'PAT' &&
    globCard.clamped === false &&
    globCard.role === null &&
    globCard.text.includes('tools/executor.py') &&
    tabsAfter === tabsBefore
  console.log(`phase13 the second search tool reads as Glob, and a row that fits stays plain text ${JSON.stringify({ name: globCard.name, rows: globCard.rows, pattern: globCard.pattern, patternLabel: globCard.patternLabel, clamped: globCard.clamped, role: globCard.role, tabsAfter })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 14: a git call reads as a Git status card ---

// A git call is the plainest reader of the tool card: the title, and one
// OUT row holding what came back — nothing the call was passed gets a row
// of its own.  The turn runs two of them, so the name table is read twice and
// both readings of a single row, the clipped one and the one that fits, are
// covered.
const GIT_STATUS_DESC = 'check the working tree before committing'
await page.fill('textarea.input-bar-textarea', 'git: check the working tree')
await page.click('button:has-text("Send")')
await page.waitForFunction(
  () => [...document.querySelectorAll('.tool-call-name')].some((el) => el.textContent.trim() === 'Git log'),
  { timeout: 8000 },
)
await page.waitForTimeout(300)
{
  const read = (tool) =>
    page.locator(`.stream-row[data-tool="${tool}"]`).last().evaluate((row) => {
      const card = row.querySelector('.tool-card')
      const box = card.querySelector('.tool-card-row[data-row="out"]')
      const text = box.querySelector('.tool-card-text')
      const line = parseFloat(getComputedStyle(text).lineHeight)
      return {
        name: row.querySelector('.tool-call-name')?.textContent.trim() ?? null,
        desc: row.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
        rows: card.querySelectorAll('.tool-card-row').length,
        label: box.querySelector('.tool-card-section-title').textContent.trim(),
        // Nothing the call was passed gets a row: the box is its result.
        inputRows: card.querySelectorAll('.tool-card-row[data-row="in"]').length,
        copy: card.querySelectorAll('.tool-card-copy').length,
        clamped: box.hasAttribute('data-clamped'),
        role: box.getAttribute('role'),
        lines: Math.round(text.clientHeight / line),
        faded: getComputedStyle(box, '::before').backgroundImage.includes('linear-gradient'),
        text: text.textContent,
      }
    })
  const status = await read('git_status')
  const log = await read('git_log')
  const ok =
    status.name === 'Git status' &&
    status.desc === GIT_STATUS_DESC &&
    status.rows === 1 &&
    status.label === 'OUT' &&
    status.inputRows === 0 &&
    status.copy === 0 &&
    status.clamped &&
    status.role === 'button' &&
    status.lines === 3 &&
    status.faded &&
    // The other name off the table, and a result that fits its three lines:
    // plain text, with nothing to open.
    log.name === 'Git log' &&
    log.rows === 1 &&
    log.label === 'OUT' &&
    log.clamped === false &&
    log.role === null &&
    log.text.includes('3aa5c7c')
  console.log(`phase14 a git call reads as its result alone ${JSON.stringify({ status: { name: status.name, rows: status.rows, label: status.label, inputRows: status.inputRows, copy: status.copy, lines: status.lines, role: status.role }, log: { name: log.name, rows: log.rows, label: log.label, clamped: log.clamped, role: log.role } })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}
// P14b: the single row opens the whole result in a tab named for the card
// alone — a card with one row has no side to name.
{
  const title = `Git status — ${GIT_STATUS_DESC}`
  const tabsBefore = await page.locator('.editor-tab').count()
  await page.locator('.stream-row[data-tool="git_status"] .tool-card-row[data-row="out"]').last().click()
  await page.waitForTimeout(300)
  const opened = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
    status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
  }))
  // The untracked entry is one the three-line clip never showed.
  const ok =
    opened.tabs.length === tabsBefore + 1 &&
    opened.active === title &&
    opened.doc.includes('console-pane-tool-card.css') &&
    opened.status?.startsWith('read-only') === true
  console.log(`phase14 the OUT row opens the whole result in the editor ${JSON.stringify({ tabs: opened.tabs.length, active: opened.active, status: opened.status })} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.stream-row[data-tool="git_status"] .tool-card-row[data-row="out"]').last().click()
  await page.waitForTimeout(250)
  const again = await page.evaluate(() => ({
    tabs: document.querySelectorAll('.editor-tab').length,
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
  }))
  const okAgain = again.tabs === tabsBefore + 1 && again.active === title
  console.log(`phase14 a second click focuses the tab it already opened ${JSON.stringify(again)} ${okAgain ? 'PASS' : 'FAIL'}`)
  if (!okAgain) fails++
}

// --- Phase 15: a file call reads as its title alone ---

// A file call draws no box: the path in the title is the whole of it, and a
// click opens that file in the editor — which is where a file is read, rather
// than in a row of copied content.  The title prints the basename of the file
// the *server* resolved for the call, the hover names where it actually is,
// and the click hands the editor the root-relative path a tab holds — or, for
// a call whose file lies outside the root, the absolute path, opened
// read-only and marked external.  That resolution arrives with the call's
// start frame, so a card names its file — and its marker — while the call is
// still waiting at a gate.  Whether that name is a control is the frame's
// answer too, and it is about the file rather than the tool: a path with
// nothing behind it reads as plain text — a write that failed, a read of a
// file that is not there — still saying on hover where the file would be.
const READ_PATH = 'mock-a.md'
const READ_PATH_ABS = '/tmp/mock-a.md'
const WRITE_PATH = 'mock-b.md'
const WRITE_PATH_ABS = '/tmp/mock-b.md'
// The gated edit fixture's file, used by phase 18.
const EDIT_D_PATH = 'mock-d.md'
// A path with no file behind it at all, for the call the mock answers with a
// failure: its title is text, whatever tool named it.
const GONE_PATH_ABS = '/tmp/mock-gone.md'
// The mock's home sits behind a link, the way macOS has /home behind one:
// what the call names and where the file actually is are two strings for one
// file.  The card shows the name the call used, the editor opens the file it
// resolved to.
const OUTSIDE_PATH = '/tmp/mock-home/.toddler/notes.md'
const OUTSIDE_PATH_ABS = '/home/mock/.toddler/notes.md'
await page.fill('textarea.input-bar-textarea', 'files: read and write')
await page.click('button:has-text("Send")')
await page.waitForFunction(
  () => [...document.querySelectorAll('.tool-call-name')].some((el) => el.textContent.trim() === 'Write'),
  { timeout: 8000 },
)
await page.waitForTimeout(300)

// The file turn's last call — the outside read — holds at a gate: the card
// must be complete (basename, external marker, a real click) before the
// call is allowed to run.  Everything up to the approval below judges a
// call that has not executed: the start frame resolves the file, not the
// result.
await page.waitForSelector('.pause-prompt', { timeout: 8000 })
{
  const gated = await page.evaluate(() => {
    const row = [...document.querySelectorAll('.stream-row[data-tool="read_file"]')].at(-1)
    return {
      paused: !!document.querySelector('.pause-prompt'),
      // The card asks about the file the tool would read, not about the
      // call in general: each tool names its own question.
      title: document.querySelector('.pause-prompt-title')?.textContent.trim() ?? null,
      running: row?.querySelector('.status-mark')?.className.includes('running') ?? false,
      label: row?.querySelector('.tool-call-path')?.textContent.trim() ?? null,
      external: row?.querySelector('.external-tag')?.textContent.trim() ?? null,
      symlink: row?.querySelector('.symlink-tag')?.textContent.trim() ?? null,
      tag: row?.querySelector('.tool-call-path')?.tagName ?? null,
    }
  })
  const ok =
    gated.paused && gated.running &&
    gated.title === 'Allow read this file?' &&
    gated.label === 'notes.md' && gated.external === 'external' &&
    gated.symlink === 'symlink' &&
    gated.tag === 'BUTTON'
  console.log(`phase15 the outside card is complete before the gate resolves ${JSON.stringify(gated)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

/** The last five file cards, read the way the phase judges them. */
const readFileCards = () =>
  page.locator('.tool-call').evaluateAll((els) =>
    els.slice(-5).map((el) => {
      const link = el.querySelector('.tool-call-path')
      return {
        name: el.querySelector('.tool-call-name')?.textContent.trim() ?? null,
        // The description gives way to the path in these titles: the path is
        // the half a reader can act on.
        desc: el.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
        // The heading prints the basename; the whole path it stands for is
        // the hover.
        label: link?.textContent.trim() ?? null,
        title: link?.getAttribute('title') ?? null,
        // A path is a control only where there is a file to open: a button
        // where there is one, plain text where there is not.
        tag: link?.tagName ?? null,
        static: link?.classList.contains('static') ?? null,
        // The markers ride beside the button, not inside it, and in
        // document order: the symlink one explains the path, the external
        // one says how the file behind it is reached.
        external: el.querySelector('.external-tag')?.textContent.trim() ?? null,
        symlink: el.querySelector('.symlink-tag')?.textContent.trim() ?? null,
        markers: [...el.querySelectorAll('.symlink-tag, .external-tag')]
          .map((tag) => tag.className),
        symlinkHover: el.querySelector('.symlink-tag')?.getAttribute('title') ?? null,
        // One path slot per title: the button/static pair is a chain, and a
        // marker wedged into it once made every card name its file twice.
        paths: el.querySelectorAll('.tool-call-path').length,
        boxes: el.querySelectorAll('.tool-card').length,
        rows: el.querySelectorAll('.tool-card-row').length,
        // An edit's body is its change, printed as its own rows rather than
        // as an IN/OUT pair.  The fixture is past the cap, so the visible
        // count is the cap itself and the footer carries the rest.
        diff: el.querySelectorAll('.tool-card-diff-row').length,
        dels: el.querySelectorAll('.tool-card-diff-row.del').length,
        adds: el.querySelectorAll('.tool-card-diff-row.add').length,
        ctx: el.querySelectorAll('.tool-card-diff-row.ctx').length,
        diffText: [...el.querySelectorAll('.tool-card-diff-text')]
          .map((text) => text.textContent)
          .join('\n'),
        diffClamped: !!el.querySelector('.tool-card-diff[data-clamped]'),
        diffMore: el.querySelector('.tool-card-diff-more')?.textContent.trim() ?? null,
      }
    }),
  )

/** Phase 15's five cards: [read, edit, write, failed write, outside read]. */
function checkFileCards(cards) {
  const [read, edit, write, failed, outside] = cards
  return (
    read.name === 'Read' &&
    read.label === 'mock-a.md' &&
    read.title === `Open ${READ_PATH_ABS}` &&
    read.tag === 'BUTTON' &&
    edit.name === 'Edit' &&
    edit.label === 'mock-a.md' &&
    edit.title === `Open ${READ_PATH_ABS}` &&
    edit.tag === 'BUTTON' &&
    write.name === 'Write' &&
    write.label === 'mock-b.md' &&
    write.title === 'Open /tmp/mock-b.md' &&
    write.tag === 'BUTTON' &&
    // The write that failed names a path all the same — it just has nothing
    // behind it, so it reads as text.
    failed.name === 'Write' &&
    failed.label === 'mock-c.md' &&
    failed.title === '/tmp/read-only/mock-c.md' &&
    failed.tag === 'SPAN' &&
    failed.static === true &&
    // The read that reached outside the root ran and returned content, and
    // the absolute path it resolved to is what a tab opens it by — a real
    // click, wearing the external marker.
    outside.name === 'Read' &&
    outside.label === 'notes.md' &&
    outside.title === `Open ${OUTSIDE_PATH}` &&
    outside.tag === 'BUTTON' &&
    outside.static === false &&
    outside.external === 'external' &&
    // Its file sits behind a link, so the name the card shows and the path
    // a click opens are two spellings of one file — said out loud, or read
    // as a mistake.  The marker comes first and its hover names the file,
    // which is the one thing left to say once the title names the other
    // spelling.
    outside.symlink === 'symlink' &&
    outside.markers.join() === 'symlink-tag,external-tag' &&
    outside.symlinkHover === `named through a symbolic link — the file is at ${OUTSIDE_PATH_ABS}` &&
    // The markers ride only on the outside file, which is both outside the
    // root and named through a link; the in-root four carry neither.
    read.external === null && read.symlink === null && read.markers.length === 0 &&
    edit.external === null && edit.symlink === null && edit.markers.length === 0 &&
    write.external === null && write.symlink === null && write.markers.length === 0 &&
    failed.external === null && failed.symlink === null && failed.markers.length === 0 &&
    // An edit is the one card with a body: the eight replaced lines and the
    // new ones, cut at the twelve-row cap after the two context lines and
    // the whole deletion run.  The closing context line and the remaining
    // additions are behind the footer, which counts them.
    edit.boxes === 1 &&
    edit.rows === 0 &&
    edit.diff === 12 &&
    edit.dels === 8 &&
    edit.adds === 2 &&
    edit.ctx === 2 &&
    edit.diffText.includes('alpha one') &&
    edit.diffText.includes('beta one') &&
    edit.diffClamped === true &&
    edit.diffMore === '⋯ 7 more lines — open full diff' &&
    // A write is the content it wrote, drawn as additions — three lines,
    // under the cap, so no footer.  The one that failed keeps its content
    // and adds the error row.
    write.boxes === 1 &&
    write.rows === 0 &&
    write.diff === 3 &&
    write.dels === 0 &&
    write.adds === 3 &&
    write.ctx === 0 &&
    write.diffText.includes('second seeded file') &&
    write.diffClamped === false &&
    write.diffMore === null &&
    failed.boxes === 1 &&
    failed.rows === 1 &&
    failed.diff === 1 &&
    failed.adds === 1 &&
    failed.diffText.includes('# mock C') &&
    // A read is still its title alone — no box, no rows, no body.
    read.boxes === 0 && read.rows === 0 && read.diff === 0 &&
    outside.boxes === 0 && outside.rows === 0 && outside.diff === 0 &&
    cards.every((c) => c.desc === null && c.paths === 1)
  )
}

{
  // Still gated — the read has not run, and all five cards already read as
  // they will after it does.  The edit's diff is there already too: its
  // input arrived in the start frame, before any gate.
  const cards = await readFileCards()
  const ok = checkFileCards(cards)
  console.log(`phase15 a read is its title, and a write or an edit adds its body ${JSON.stringify(cards)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P15a2: a diff past the card's cap is a control — the whole change opens in
// the editor as a read-only tab, colored by the diff grammar.
{
  await page.locator('.stream-row[data-tool="edit_file"] .tool-card-diff[data-clamped]').click()
  await page.waitForTimeout(400)
  const opened = await page.evaluate(() => ({
    active: [...document.querySelectorAll('.editor-tab')]
      .find((el) => el.classList.contains('active'))
      ?.querySelector('.editor-tab-name')?.textContent.trim() ?? null,
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
    status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
  }))
  const ok =
    opened.active === 'Edit diff — mock-a.md' &&
    opened.header === 'Edit diff — mock-a.md' &&
    opened.doc.includes('-alpha one') &&
    opened.doc.includes('+beta one') &&
    opened.doc.includes('first seeded file') &&
    opened.status === 'read-only · 19 lines'
  console.log(`phase15 a clipped diff opens whole in the editor ${JSON.stringify(opened)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// P15a3: the title is a way into the change, not just the file.  The edit has
// landed, so the click opens the file on the text it wrote — selected whole,
// with the editor focused.  The heading itself is unchanged.
{
  await page.locator('.stream-row[data-tool="edit_file"] .tool-call-path:not(.static)').click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('beta one'),
    { timeout: 8000 },
  )
  await page.waitForTimeout(300)
  const st = await page.evaluate(() => ({
    path: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    label: [...document.querySelectorAll('.stream-row[data-tool="edit_file"] .tool-call-path')]
      .at(-1)?.textContent.trim() ?? null,
    focused: document.activeElement?.classList.contains('cm-content') ?? false,
    selection: window.getSelection()?.toString() ?? '',
  }))
  const ok =
    st.path === READ_PATH &&
    st.label === 'mock-a.md' &&
    st.focused &&
    st.selection.includes('beta one') &&
    st.selection.includes('first seeded file') &&
    !st.selection.includes('alpha one')
  console.log(`phase15 an edit's title selects the text it wrote ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// Approve the outside read so it may run — the tab opened below needs its
// content, and the turn has to finish before the phase's reload.
{
  await page.click('.pause-prompt button:has-text("Approve")')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
  await page.waitForTimeout(250)
}
// P15b: the path opens the file in the editor — the in-root read is the
// first read_file path — and a write that failed opens nothing.  (Two
// read_file paths are buttons now, hence the .first()/.last() pins.)
{
  await page.locator('.stream-row[data-tool="read_file"] .tool-call-path:not(.static)').first().click()
  await page.waitForTimeout(400)
  const opened = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  }))
  const ok =
    opened.tabs.includes(READ_PATH) &&
    opened.header === READ_PATH &&
    opened.doc.includes('first seeded file')
  console.log(`phase15 the path opens that file in the editor ${JSON.stringify(opened)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  const tabsBefore = await page.locator('.editor-tab').count()
  await page.locator('.stream-row[data-tool="write_file"] .tool-call-path.static').last().click()
  await page.waitForTimeout(250)
  const tabsAfter = await page.locator('.editor-tab').count()
  const okStatic = tabsAfter === tabsBefore
  console.log(`phase15 a path with no file behind it opens nothing ${JSON.stringify({ tabsBefore, tabsAfter })} ${okStatic ? 'PASS' : 'FAIL'}`)
  if (!okStatic) fails++
}

// P15c: the file outside the root opens too — under its absolute path, in a
// tab that says "external" and refuses every way of writing back.
{
  await page.locator('.stream-row[data-tool="read_file"] .tool-call-path:not(.static)').last().click()
  await page.waitForTimeout(400)
  const opened = await page.evaluate(() => {
    const tabs = [...document.querySelectorAll('.editor-tab')].map((el) => ({
      name: el.querySelector('.editor-tab-name')?.textContent.trim() ?? null,
      title: el.getAttribute('title'),
      external: el.querySelector('.external-tag')?.textContent.trim() ?? null,
      dirty: !!el.querySelector('.editor-tab-dirty'),
    }))
    return {
      tabs,
      header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
      headerExternal: !!document.querySelector('.editor-header .external-tag'),
      doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
      status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
    }
  })
  const external = opened.tabs.find((t) => t.external === 'external')
  const ok =
    external?.name === 'notes.md' &&
    external.title === OUTSIDE_PATH_ABS &&
    external.dirty === false &&
    opened.tabs.filter((t) => t.external !== null).length === 1 &&
    opened.header === OUTSIDE_PATH_ABS &&
    opened.headerExternal &&
    opened.doc.includes('outside the repo') &&
    opened.status === 'read-only · 2 lines'
  console.log(`phase15 the outside file opens read-only under its absolute path ${JSON.stringify(opened)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // Read-only for real: typing must not move the doc, and Ctrl+S must never
  // reach the write endpoint — the mock records every PUT on the mutations
  // backdoor, so an attempt could not hide.
  const before = opened.doc
  await page.locator('.editor-cm .cm-content').click()
  await page.keyboard.type('zzz')
  await page.keyboard.press('Control+s')
  await page.waitForTimeout(150)
  const after = await page.evaluate(() =>
    document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  )
  const writes = (await sendControl('get_mutations')).mutations
    .filter((m) => m.cmd === 'file_write').length
  const okRo = after === before && writes === 0
  console.log(`phase15 the external tab refuses edits and saves ${JSON.stringify({ changed: after !== before, writes })} ${okRo ? 'PASS' : 'FAIL'}`)
  if (!okRo) fails++
}
// P15d: a reload rebuilds the same cards from the transcript, which stores no
// resolved path — the server recomputes one, so a replayed card opens what a
// live one did — and the external tab comes back from localStorage, still
// read-only and still marked.
{
  await page.reload()
  await page.waitForFunction(
    () => [...document.querySelectorAll('.tool-call-name')].some((el) => el.textContent.trim() === 'Write'),
    { timeout: 8000 },
  )
  await page.waitForTimeout(400)
  const cards = await readFileCards()
  const ok = checkFileCards(cards)
  console.log(`phase15 a reload replays the same cards ${JSON.stringify(cards)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  const restored = await page.evaluate(() => {
    const tab = [...document.querySelectorAll('.editor-tab')]
      .find((el) => el.querySelector('.external-tag'))
    return {
      name: tab?.querySelector('.editor-tab-name')?.textContent.trim() ?? null,
      title: tab?.getAttribute('title') ?? null,
      active: tab?.classList.contains('active') ?? false,
      header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
      doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
      status: document.querySelector('.editor-status')?.textContent.trim() ?? null,
    }
  })
  const okRestored =
    restored.name === 'notes.md' &&
    restored.title === OUTSIDE_PATH_ABS &&
    restored.active &&
    restored.header === OUTSIDE_PATH_ABS &&
    restored.doc.includes('outside the repo') &&
    restored.status === 'read-only · 2 lines'
  console.log(`phase15 the external tab survives a reload ${JSON.stringify(restored)} ${okRestored ? 'PASS' : 'FAIL'}`)
  if (!okRestored) fails++
}

// P15e: the rule is about the file behind the name, not about the tool.  A
// read of a path with nothing there reads as plain text — the same reading a
// write that failed gets — and a write over a file that IS there turns its
// basename into a control from the moment the call is named, before the gate
// has let it run: the file it is about to replace is exactly what a reader
// wants in front of them while deciding whether to let it.
{
  await page.fill('textarea.input-bar-textarea', 'overwrite it')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.pause-prompt', { timeout: 8000 })
  await page.waitForTimeout(300)
  const titles = await page.evaluate(() => {
    const last = (tool) =>
      [...document.querySelectorAll(`.stream-row[data-tool="${tool}"]`)].at(-1)
    const gone = last('read_file')?.querySelector('.tool-call-path')
    const write = last('write_file')?.querySelector('.tool-call-path')
    return {
      paused: !!document.querySelector('.pause-prompt'),
      gone: {
        label: gone?.textContent.trim() ?? null,
        tag: gone?.tagName ?? null,
        static: gone?.classList.contains('static') ?? null,
        // A path with nothing to open still says where the file would be.
        hover: gone?.getAttribute('title') ?? null,
      },
      write: {
        label: write?.textContent.trim() ?? null,
        tag: write?.tagName ?? null,
        hover: write?.getAttribute('title') ?? null,
      },
    }
  })
  const okTitles =
    titles.paused &&
    titles.gone.label === 'mock-gone.md' &&
    titles.gone.tag === 'SPAN' &&
    titles.gone.static === true &&
    titles.gone.hover === GONE_PATH_ABS &&
    titles.write.label === 'mock-b.md' &&
    titles.write.tag === 'BUTTON' &&
    titles.write.hover === `Open ${WRITE_PATH_ABS}`
  console.log(`phase15 a title is a control where a file is, and plain text where none is ${JSON.stringify(titles)} ${okTitles ? 'PASS' : 'FAIL'}`)
  if (!okTitles) fails++

  // The click is a real one, and it lands while the gate is still up — on
  // the file the write has not replaced yet, which is the point of offering
  // it this early.
  await page.locator('.stream-row[data-tool="write_file"] .tool-call-path').last().click()
  await page.waitForTimeout(400)
  const opened = await page.evaluate(() => ({
    tabs: [...document.querySelectorAll('.editor-tab-name')].map((el) => el.textContent.trim()),
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  }))
  const okOpened =
    opened.tabs.includes(WRITE_PATH) &&
    opened.header === WRITE_PATH &&
    opened.doc.includes('second seeded file')
  console.log(`phase15 the title of a pending write opens the file it would replace ${JSON.stringify(opened)} ${okOpened ? 'PASS' : 'FAIL'}`)
  if (!okOpened) fails++

  // Approving settles the call, and the title stays a control: what the end
  // frame reports is the disk after the write, not a card that went back to
  // guessing.
  await page.click('.pause-prompt button:has-text("Approve")')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
  await page.waitForTimeout(300)
  const landed = await page.evaluate(() => {
    const write = [...document.querySelectorAll('.stream-row[data-tool="write_file"]')].at(-1)
    const link = write?.querySelector('.tool-call-path')
    return {
      tag: link?.tagName ?? null,
      running: write?.querySelector('.status-mark')?.className.includes('running') ?? false,
    }
  })
  const okLanded = landed.tag === 'BUTTON' && !landed.running
  console.log(`phase15 the title opens the file it wrote, once it has written it ${JSON.stringify(landed)} ${okLanded ? 'PASS' : 'FAIL'}`)
  if (!okLanded) fails++

  // The tab was open and active before the write; the end frame refreshes it
  // in place, so the reader sees the agent's bytes without touching a tab.
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent
      .includes('second seeded file, rewritten'),
    { timeout: 8000 },
  )
  const refreshed = await page.evaluate(() => ({
    tabs: document.querySelectorAll('.editor-tab').length,
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    dirty: !!document.querySelector('.editor-tab.active .editor-tab-dirty'),
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  }))
  const okRefreshed =
    refreshed.active === WRITE_PATH &&
    refreshed.header === WRITE_PATH &&
    refreshed.dirty === false &&
    refreshed.doc.includes('second seeded file, rewritten')
  console.log(`phase15 an open file follows the agent's write ${JSON.stringify(refreshed)} ${okRefreshed ? 'PASS' : 'FAIL'}`)
  if (!okRefreshed) fails++
}

// --- Phase 16: the plan tool card and its ordinary gate ---

// `propose_plan` is a visible tool call, but the document is too long for
// the console: the card reads as its title, the proposal opens the document
// in the editor, and the shared gate asks without it.  Approving runs the
// call and streams the todo trail; denying and cancelling settle the card
// like any other call.  Because the call is visible, a reload replays the
// title and its document from the transcript.
const PLAN_TITLE = 'Split the search root out of the tool'
const PLAN_STEP_DESCRIPTIONS = [
  'Read search.py and find the resolver',
  'Move the resolver into its own module',
]
/** One printed checklist, flattened for comparison: "mark|description" per
 *  item, one per line, in plan order. */
const planTodo = (marks) =>
  marks.map((mark, i) => `${mark}|${PLAN_STEP_DESCRIPTIONS[i]}`).join('\n')
const planRow = '.stream-row[data-kind="tool"][data-tool="propose_plan"]'
{
  const tabsBeforePlan = await page.locator('.editor-tab').count()
  await page.fill('textarea.input-bar-textarea', 'plan the refactor')
  await page.click('button:has-text("Send")')
  await page.waitForSelector(planRow, { timeout: 8000 })
  await page.waitForSelector('.pause-prompt', { timeout: 8000 })
  await page.waitForTimeout(250)

  // P16a: the console keeps the plan as a title-only card — "Plan" beside
  // the plan's title, the title a clickable link — never the document
  // itself.  The approval ack is not drawn as an OUT row, so there is no
  // box at all.
  const card = await page.$eval(planRow, (el) => {
    const link = el.querySelector('.tool-call-path')
    return {
      name: el.querySelector('.tool-call-name')?.textContent.trim() ?? null,
      link: link?.textContent.trim() ?? null,
      tag: link?.tagName ?? null,
      desc: el.querySelector('.tool-call-desc')?.textContent.trim() ?? null,
      boxes: el.querySelectorAll('.tool-card').length,
      rows: el.querySelectorAll('.tool-card-row').length,
      mark: el.querySelector('.status-mark')?.className ?? '',
      spinner: !!el.querySelector('.status-mark .spinner'),
    }
  })
  const okCard =
    card.name === 'Plan' &&
    card.link === PLAN_TITLE &&
    card.tag === 'BUTTON' &&
    card.desc === null &&
    card.boxes === 0 &&
    card.rows === 0 &&
    card.mark.includes('running') &&
    card.spinner
  console.log(`phase16 the plan reads as a title-only card ${JSON.stringify(card)} ${okCard ? 'PASS' : 'FAIL'}`)
  if (!okCard) fails++

  // P16b: the gate is the ordinary single-choice card — the title and its
  // caption, without the document (too long for the dock; it is open in the
  // editor) — and the three shared rows.
  const gate = await page.$eval('.pause-prompt', (el) => ({
    title: el.querySelector('.pause-prompt-title')?.textContent.trim() ?? null,
    desc: el.querySelector('.pause-prompt-description')?.textContent.trim() ?? null,
    content: !!el.querySelector('.pause-prompt-content'),
    levels: [...el.querySelectorAll('.pause-prompt-actions [data-level]')]
      .map((row) => row.dataset.level),
    buttons: [...el.querySelectorAll('.pause-prompt-actions button')]
      .map((b) => b.textContent.trim()),
  }))
  const okGate =
    gate.title === 'Approve this plan?' &&
    gate.desc === PLAN_TITLE &&
    !gate.content &&
    gate.levels.join() === 'approve,deny,feedback' &&
    gate.buttons.join() === 'Approve,Deny'
  console.log(`phase16 the gate asks without the document ${JSON.stringify(gate)} ${okGate ? 'PASS' : 'FAIL'}`)
  if (!okGate) fails++

  // P16c: the proposal opens the plan in the editor by itself — the console
  // keeps only the card — and the card's title is the way back to that same
  // tab, never a copy.
  await page.waitForSelector('.editor-doc', { timeout: 8000 })
  const doc = await page.evaluate(() => {
    const el = document.querySelector('.editor-doc')
    return {
      h2: el?.querySelector('h2')?.textContent.trim() ?? null,
      steps: [...(el?.querySelectorAll('ol > li') ?? [])].map((li) => li.textContent.trim()),
      rationale: el?.textContent.includes('Rationale') ?? false,
      risks: el?.textContent.includes('Risks') ?? false,
      header: document.querySelector('.doc-view .editor-path')?.textContent.trim() ?? null,
      status: document.querySelector('.doc-view .editor-status')?.textContent.trim() ?? null,
      bodyHidden: document.querySelector('.editor-body')?.classList.contains('hidden') ?? false,
      tabs: document.querySelectorAll('.editor-tab').length,
      active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
      raw: el?.textContent.includes('## Plan:') ?? false,
    }
  })
  const okDoc =
    doc.h2 === `Plan: ${PLAN_TITLE}` &&
    doc.steps[0].startsWith(PLAN_STEP_DESCRIPTIONS[0]) &&
    doc.steps[1].startsWith(PLAN_STEP_DESCRIPTIONS[1]) &&
    doc.rationale &&
    doc.risks &&
    doc.header === PLAN_TITLE &&
    doc.status === 'read-only · rendered markdown' &&
    doc.bodyHidden &&
    doc.tabs === tabsBeforePlan + 1 &&
    doc.active === PLAN_TITLE &&
    !doc.raw // rendered, not the source
  console.log(`phase16 the card opens the plan as a rendered document ${JSON.stringify(doc)} ${okDoc ? 'PASS' : 'FAIL'}`)
  if (!okDoc) fails++

  await page.click(`${planRow} .tool-call-path`)
  await page.waitForTimeout(250)
  const tabsAgain = await page.locator('.editor-tab').count()
  const okTabs = tabsAgain === tabsBeforePlan + 1
  console.log(`phase16 the title reuses the tab it opened ${JSON.stringify({ tabsBeforePlan, tabsAgain })} ${okTabs ? 'PASS' : 'FAIL'}`)
  if (!okTabs) fails++

  // P16d: approving runs the call — the card settles ✓ at once — and the
  // beats stream the checklist beside it: one at each step's start, then
  // one for the finished plan, while the document stays as proposed.
  const frozen = await page.$eval('.editor-doc', (el) => el.textContent)
  await page.click('.pause-prompt-actions [data-level="approve"]')
  await page.waitForFunction(
    (sel) => document.querySelector(sel)
      ?.querySelector('.status-mark')?.classList.contains('ok'),
    planRow,
    { timeout: 8000 },
  )
  const decided = await page.$eval(`${planRow} .status-mark`, (el) => ({
    cls: el.className,
    glyph: el.textContent.trim(),
    spinner: !!el.querySelector('.spinner'),
  }))
  const okDecided = decided.cls.includes('ok') && decided.glyph === '✓' && !decided.spinner
  console.log(`phase16 approving settles the mark at once ${JSON.stringify(decided)} ${okDecided ? 'PASS' : 'FAIL'}`)
  if (!okDecided) fails++
  // Mid-turn, with only the first beats in: the prose each reported step
  // carried is already settled — plan_update is hidden on the wire, so the
  // trail frame is the only thing that can close it, and without that a
  // step's row would spin until the turn ended.
  await page.waitForFunction(
    () => document.querySelectorAll('.stream-row[data-kind="todo"]').length >= 2,
    { timeout: 8000 },
  )
  const liveProse = await page.$$eval(
    '.stream-row[data-kind="assistant"] .status-mark.running',
    (els) => els.length,
  )
  const okSettled = liveProse === 0
  console.log(`phase16 a reported step's prose stops spinning ${JSON.stringify({ liveProse })} ${okSettled ? 'PASS' : 'FAIL'}`)
  if (!okSettled) fails++

  await page.waitForFunction(
    () => document.querySelectorAll('.stream-row[data-kind="todo"]').length >= 3,
    { timeout: 8000 },
  )
  await page.waitForTimeout(250)
  const trail = await page.$$eval('.stream-row[data-kind="todo"]', (rows) =>
    rows.map((row) =>
      [...row.querySelectorAll('.todo-item')]
        .map((item) => {
          const mark = item.querySelector('.todo-box')?.textContent.trim() ?? ''
          const text = item.querySelector('.todo-text')?.textContent.trim() ?? ''
          return `${mark}|${text}`
        })
        .join('\n'),
    ),
  )
  // Three prints for four plan_update calls: a list at each step's start
  // and one for the finished plan — the step-1 completion moves a single
  // box and is folded (the next start's list shows it).
  const okTrail =
    trail.length === 3 &&
    trail[0] === planTodo(['*', '']) &&
    trail[1] === planTodo(['✓', '*']) &&
    trail[2] === planTodo(['✓', '✓'])
  console.log(`phase16 a step start or the finished plan prints the list ${JSON.stringify(trail)} ${okTrail ? 'PASS' : 'FAIL'}`)
  if (!okTrail) fails++

  // A todo row draws no gutter mark: the boxes inside it carry each step's
  // status, so a mark beside them would be a second reading — one that
  // contradicts them, since the block itself is a settled print.  The row
  // keeps the indent, so the checklist lines up with the prose above.
  const todoRow = await page.$eval('.stream-row[data-kind="todo"]', (row) => {
    const list = row.querySelector('.todo-list').getBoundingClientRect()
    // A marked output row to measure the indent against — the plan card
    // above sits at the same gutter.
    const heading = document
      .querySelector('.stream-row[data-kind="tool"][data-tool="propose_plan"] .tool-call-heading')
      .getBoundingClientRect()
    return {
      marks: row.querySelectorAll(':scope > .status-mark').length,
      left: Math.round(list.left),
      outputLeft: Math.round(heading.left),
    }
  })
  const okTodoMark = todoRow.marks === 0 && todoRow.left === todoRow.outputLeft
  console.log(`phase16 the todo row draws no mark, keeps the indent ${JSON.stringify(todoRow)} ${okTodoMark ? 'PASS' : 'FAIL'}`)
  if (!okTodoMark) fails++

  const docAfter = await page.$eval('.editor-doc', (el) => el.textContent)
  const okFrozen = docAfter === frozen
  console.log(`phase16 the document stays as proposed ${okFrozen ? 'PASS' : 'FAIL'}`)
  if (!okFrozen) fails++

  // A document tab holds frame content, never a disk copy — it must not
  // come back from the tab store.
  const stored = await page.evaluate(() => localStorage.getItem('tod.tabs') ?? '')
  const okStored = !stored.includes(PLAN_TITLE)
  console.log(`phase16 a document tab never persists ${JSON.stringify(stored)} ${okStored ? 'PASS' : 'FAIL'}`)
  if (!okStored) fails++

  // P16e: denying from the gate settles the second card ✗; the approved
  // card keeps its ✓.
  await page.fill('textarea.input-bar-textarea', 'plan the refactor again')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    (sel) => document.querySelectorAll(sel).length >= 2,
    planRow,
    { timeout: 8000 },
  )
  await page.waitForSelector('.pause-prompt', { timeout: 8000 })
  await page.click('.pause-prompt-actions [data-level="deny"]')
  await page.waitForTimeout(300)
  const marks = await page.$$eval(`${planRow} .status-mark`, (els) =>
    els.map((el) => ({ cls: el.className, glyph: el.textContent.trim() })),
  )
  const okDenied =
    marks.length === 2 &&
    marks[0].cls.includes('ok') &&
    marks[0].glyph === '✓' &&
    marks[1].cls.includes('error') &&
    marks[1].glyph === '✗'
  console.log(`phase16 denying settles the mark as failed ${JSON.stringify(marks)} ${okDenied ? 'PASS' : 'FAIL'}`)
  if (!okDenied) fails++

  // P16f: cancelling a turn while the plan waits settles its card as failed
  // — the ask is gone and the call never ran — while the earlier cards keep
  // their own readings.
  await page.fill('textarea.input-bar-textarea', 'plan one more time')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    (sel) => document.querySelectorAll(sel).length >= 3,
    planRow,
    { timeout: 8000 },
  )
  await page.waitForSelector('.pause-prompt', { timeout: 8000 })
  // While a gate is up the input bar (and its Cancel) is not mounted: the
  // card's own ✕ is the turn's cancel control.
  await page.click('.pause-prompt .ask-close')
  await page.waitForTimeout(400)
  const cancelled = await page.$$eval(
    `${planRow} .status-mark`,
    (els) => els.map((el) => ({ cls: el.className, glyph: el.textContent.trim() })),
  )
  const okCancelledPlan =
    cancelled.length === 3 &&
    cancelled[2].cls.includes('error') &&
    cancelled[2].glyph === '✗' &&
    cancelled.every((m) => !m.cls.includes('running'))
  console.log(`phase16 cancelling settles the plan as failed ${JSON.stringify(cancelled)} ${okCancelledPlan ? 'PASS' : 'FAIL'}`)
  if (!okCancelledPlan) fails++

  // P16g: the plan is a visible call, so a reload replays the cards from the
  // transcript — the approved, the denied, and the cancelled one the repair
  // answered — each with a clickable title.  The ack-only success adds no
  // OUT row; both failures do.
  await page.reload()
  await page.waitForSelector('textarea.input-bar-textarea', { timeout: 8000 })
  await page.waitForTimeout(500)
  const replayed = await page.$$eval(planRow, (els) => els.map((el) => {
    const link = el.querySelector('.tool-call-path')
    return {
      link: link?.textContent.trim() ?? null,
      tag: link?.tagName ?? null,
      rows: el.querySelectorAll('.tool-card-row').length,
    }
  }))
  const okReplayed =
    replayed.length === 3 &&
    replayed.every((card) =>
      card.link === PLAN_TITLE && card.tag === 'BUTTON') &&
    replayed[0].rows === 0 &&
    replayed[1].rows >= 1 &&
    replayed[2].rows >= 1
  console.log(`phase16 a reload replays the plan cards ${JSON.stringify(replayed)} ${okReplayed ? 'PASS' : 'FAIL'}`)
  if (!okReplayed) fails++

  // The replayed card still carries the document: its title opens it.
  await page.click(`${planRow} .tool-call-path`)
  await page.waitForSelector('.editor-doc', { timeout: 8000 })
  const replayedDoc = await page.$eval(
    '.editor-doc',
    (el) => el.querySelector('h2')?.textContent.trim() ?? null,
  )
  const okReplayedDoc = replayedDoc === `Plan: ${PLAN_TITLE}`
  console.log(`phase16 a replayed title opens its document ${JSON.stringify(replayedDoc)} ${okReplayedDoc ? 'PASS' : 'FAIL'}`)
  if (!okReplayedDoc) fails++
}


// --- Phase 17: the gate's card — a title, the call's content, its line ---
// The dock's prompt is a record now rather than a sentence: a title every
// call is asked about, the call's own content where it has any (a shell
// command, whole and untruncated) and the model's line about the call under
// it.  The content is boxed and scrolls past six lines — the one reading of
// the card a one-line command can never show, and the reason the block is
// capped rather than clipped.
{
  // Both measurements read the same two things: what the content block drew,
  // and the height the dock reported to the console under it.
  const measure = () => page.evaluate(() => {
    const card = document.querySelector('.pause-prompt')
    const content = card.querySelector('.pause-prompt-content')
    const desc = card.querySelector('.pause-prompt-description')
    const style = getComputedStyle(content)
    const pane = document.querySelector('.pane-console')
    return {
      title: card.querySelector('.pause-prompt-title')?.textContent.trim() ?? null,
      content: content.textContent,
      desc: desc?.textContent.trim() ?? null,
      lineHeight: parseFloat(style.lineHeight),
      clientHeight: content.clientHeight,
      scrollHeight: content.scrollHeight,
      overflowY: style.overflowY,
      lines: content.textContent.split('\n').length,
      contentBeforeDesc: !!(desc &&
        (content.compareDocumentPosition(desc) & Node.DOCUMENT_POSITION_FOLLOWING)),
      barHeight: parseInt(getComputedStyle(pane).getPropertyValue('--bar-h'), 10),
    }
  })

  // Phase 16 left a cancelled plan whose beats keep arriving — the mock
  // streams them to the end, where a real server stops at the cancel — and
  // the agent_finished that closes them would clear a gate that beat it
  // here.  So the last of that stream is waited out before asking for one.
  await page.waitForTimeout(1000)

  await page.fill('textarea.input-bar-textarea', 'gate: list files')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.pause-prompt', { timeout: 15000 })
  await page.waitForTimeout(300)
  const short = await measure()

  // One line, so the block drew one line: a max-height, not a height — the
  // cap only ever bites on a command that overflows it.
  const okShort =
    short.title === 'Allow this bash command?' &&
    short.content === 'ls -la' &&
    short.desc === 'list the files' &&
    short.contentBeforeDesc &&
    short.overflowY === 'auto' &&
    short.lines === 1 &&
    Math.abs(short.clientHeight - (short.lineHeight + 16)) <= 1.5 &&
    short.scrollHeight === short.clientHeight
  console.log(`phase17 a one-line command draws one line ${JSON.stringify(short)} ${okShort ? 'PASS' : 'FAIL'}`)
  if (!okShort) fails++

  // The selection outlives the focus, and the arrows follow the click: with
  // the gate up, clicking the theme toggle must leave the card's own mark
  // where it was — a gate never reads as unanswered, or unanswerable,
  // because the pointer was moved — while ↑/↓ belong to whatever was
  // clicked; clicking back on the card is what takes them back.
  await page.keyboard.press('ArrowDown') // selection to Deny
  await page.waitForTimeout(100)
  await page.click('.theme-toggle')
  await page.waitForTimeout(150)
  const clicked = await page.evaluate(() => {
    const rows = [...document.querySelectorAll('.pause-prompt-actions button')]
    return {
      // The toggle shares the topbar's icon-button class with the terminal
      // button, so name it by membership rather than the whole className.
      focus: document.activeElement?.classList.contains('theme-toggle')
        ? 'theme-toggle'
        : (document.activeElement?.className ?? ''),
      marked: rows.filter((row) => row.classList.contains('is-selected')).map((row) => row.textContent.trim()),
      tinted: rows.filter((row) => getComputedStyle(row).backgroundColor !== 'rgba(0, 0, 0, 0)').length,
    }
  })
  await page.keyboard.press('ArrowDown')
  await page.waitForTimeout(100)
  const elsewhere = await page.evaluate(() => ({
    focus: document.activeElement?.classList.contains('theme-toggle')
      ? 'theme-toggle'
      : (document.activeElement?.className ?? ''),
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  const okSticky =
    clicked.focus === 'theme-toggle' &&
    clicked.marked.join() === 'Deny' && clicked.tinted === 1 &&
    elsewhere.focus === 'theme-toggle' && elsewhere.marked.join() === 'Deny'
  console.log(`phase17 the selection outlives the focus ${JSON.stringify({ clicked, elsewhere })} ${okSticky ? 'PASS' : 'FAIL'}`)
  if (!okSticky) fails++

  // And the dock's edge says where the next keypress lands: the dim border
  // while the toggle has it, the accent while the card does.
  const edge = () => page.evaluate(() => {
    const probe = document.createElement('span')
    const resolve = (name) => {
      probe.style.color = `var(${name})`
      document.body.append(probe)
      const value = getComputedStyle(probe).color
      probe.remove()
      return value
    }
    return {
      border: getComputedStyle(document.querySelector('.console-dock')).borderTopColor,
      accent: resolve('--accent-hover'),
      dim: resolve('--editor-border'),
    }
  })
  const edgeLost = await edge()

  // No frame may take the keyboard back either.  The console's reducer
  // clones the whole state on every action, so `paused` is a new object
  // after any frame at all — the heartbeat's pong included — and a card
  // that re-focused on that object would take the keyboard out of whatever
  // is being read.  That is the bug this pins: it was found by holding an
  // arrow key long enough for a pong to land mid-scroll.  `set_busy` is
  // here only because it makes the mock emit a frame on demand.
  await page.click('.tool-card-copy')
  await page.waitForTimeout(150)
  const beforeFrame = await page.evaluate(() => ({
    focus: document.activeElement?.className ?? '',
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  await sendControl('set_busy', { busy: true })
  await sendControl('set_busy', { busy: false })
  await page.waitForTimeout(250)
  const afterFrame = await page.evaluate(() => ({
    focus: document.activeElement?.className ?? '',
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  const okQuiet =
    beforeFrame.focus.includes('tool-card-copy') &&
    afterFrame.focus.includes('tool-card-copy') &&
    afterFrame.marked.join() === beforeFrame.marked.join() &&
    afterFrame.marked.length === 1
  console.log(`phase17 a frame does not take the keyboard back ${JSON.stringify({ beforeFrame, afterFrame })} ${okQuiet ? 'PASS' : 'FAIL'}`)
  if (!okQuiet) fails++

  // A click on the card's own body takes the arrows back, and they carry on
  // from the row it marked: ↑ from Deny reaches Approve, where starting
  // over at the ends would have left the selection on Deny (the last row).
  await page.click('.pause-prompt-title')
  await page.waitForTimeout(100)
  const back = await page.evaluate(() => ({
    focus: document.activeElement?.className ?? '',
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  await page.keyboard.press('ArrowUp')
  await page.waitForTimeout(100)
  const rearmed = await page.evaluate(() => ({
    focus: document.activeElement?.textContent?.trim() ?? '',
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  const okRearmed =
    back.focus === 'pause-prompt' && back.marked.join() === 'Deny' &&
    rearmed.focus === 'Approve' && rearmed.marked.join() === 'Approve'
  console.log(`phase17 clicking the card takes the arrows back ${JSON.stringify({ back, rearmed })} ${okRearmed ? 'PASS' : 'FAIL'}`)
  if (!okRearmed) fails++

  const edgeBack = await edge()
  const okEdge = edgeLost.border === edgeLost.dim && edgeBack.border === edgeBack.accent
  console.log(`phase17 the dock's edge follows the keyboard ${JSON.stringify({ edgeLost, edgeBack })} ${okEdge ? 'PASS' : 'FAIL'}`)
  if (!okEdge) fails++

  // Enter answers the row the card has marked, wherever the focus is in it:
  // the card's own body is focusable (a click lands there), and the edge it
  // lights says the keys are its own.  Deny is marked first so the answer is
  // readable — the mock denies what it is told to deny.
  await page.keyboard.press('ArrowDown') // selection to Deny
  await page.click('.pause-prompt-title') // focus the card's body, mark stays
  await page.waitForTimeout(150)
  const beforeEnter = await page.evaluate(() => ({
    focus: document.activeElement?.className ?? '',
    marked: [...document.querySelectorAll('.pause-prompt-actions button.is-selected')]
      .map((row) => row.textContent.trim()),
  }))
  await page.keyboard.press('Enter')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
  const denied = await page.evaluate(() => document.querySelector('.console-pane').innerText.includes('denied'))
  const okEnter = beforeEnter.focus === 'pause-prompt' && beforeEnter.marked.join() === 'Deny' && denied
  console.log(`phase17 Enter on the card answers the marked row ${JSON.stringify({ beforeEnter, denied })} ${okEnter ? 'PASS' : 'FAIL'}`)
  if (!okEnter) fails++

  await page.click('.theme-toggle') // leave the run in the theme it started in

  await page.fill('textarea.input-bar-textarea', 'script: count the lines')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.pause-prompt .pause-prompt-content', { timeout: 15000 })
  await page.waitForTimeout(300)
  const long = await measure()
  // The cap is six lines plus the box's own padding; clientHeight measures
  // the content box and its padding, not the border, so the two agree at
  // 6lh + 16px.
  const capped = Math.abs(long.clientHeight - (6 * long.lineHeight + 16)) <= 1.5
  const overflows = long.scrollHeight > long.clientHeight + 1
  const okLong =
    long.lines === 12 &&
    long.overflowY === 'auto' &&
    capped &&
    overflows
  console.log(`phase17 a long command is capped and overflows ${JSON.stringify(long)} ${okLong ? 'PASS' : 'FAIL'}`)
  if (!okLong) fails++

  // The rest of the command is reachable, not hidden: the block is a
  // scroller, so the tail is a scroll away.
  const tail = await page.evaluate(() => {
    const content = document.querySelector('.pause-prompt .pause-prompt-content')
    content.scrollTop = content.scrollHeight
    return {
      scrollTop: content.scrollTop,
      bottomReached: content.scrollTop + content.clientHeight >= content.scrollHeight - 1,
    }
  })
  const okTail = tail.scrollTop > 0 && tail.bottomReached
  console.log(`phase17 the tail of the command scrolls into view ${JSON.stringify(tail)} ${okTail ? 'PASS' : 'FAIL'}`)
  if (!okTail) fails++

  // The card grew, and the console heard about it: --bar-h is the dock's own
  // ResizeObserver handshake, and a taller gate must move the pinned tail up
  // with it or the last line of the transcript sits under the card.
  const okBar = long.barHeight > short.barHeight
  console.log(`phase17 the dock reports its new height ${short.barHeight} → ${long.barHeight} ${okBar ? 'PASS' : 'FAIL'}`)
  if (!okBar) fails++

  await page.click('.ask-close')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
}

// --- Phase 18: an edit's title follows the call's two halves ---

// Before approval the file is still the old one, so the title selects
// old_string; after approval the mock's served file holds the replacement,
// so the same click selects new_string.  The first click drives loadTab, the
// second a refresh of the tab already on screen.
{
  await page.fill('textarea.input-bar-textarea', 'editwait: edit the gated file')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.pause-prompt', { timeout: 8000 })
  await page.waitForTimeout(300)

  const clickTitle = async () => {
    await page
      .locator('.stream-row[data-tool="edit_file"] .tool-call-path:not(.static)')
      .last()
      .click()
    await page.waitForFunction(
      (path) => document.querySelector('.editor-path')?.textContent.trim() === path,
      EDIT_D_PATH,
      { timeout: 8000 },
    )
    await page.waitForTimeout(500)
    return page.evaluate(() => {
      const selection = window.getSelection()
      const range = selection?.rangeCount ? selection.getRangeAt(0) : null
      const first = document.querySelector('.editor-cm .cm-line')
      return {
        focused: document.activeElement?.classList.contains('cm-content') ?? false,
        selection: selection?.toString() ?? '',
        // The selected span's distance from the first line, in pixels: the
        // fixture's replacement also occurs near the top, so this is what
        // tells the edited occurrence (line 5) from the decoy (line 2).
        top: range && first
          ? range.getBoundingClientRect().top - first.getBoundingClientRect().top
          : null,
      }
    })
  }

  const before = await clickTitle()
  const okBefore =
    before.focused &&
    before.selection.includes('alpha one') &&
    before.selection.includes('alpha two') &&
    before.top !== null && before.top > 40
  console.log(`phase18 an unrun edit's title selects its old text ${JSON.stringify(before)} ${okBefore ? 'PASS' : 'FAIL'}`)
  if (!okBefore) fails++

  await page.click('.pause-prompt button:has-text("Approve")')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })
  await page.waitForTimeout(300)

  const after = await clickTitle()
  const okAfter =
    after.focused &&
    after.selection.includes('omega one') &&
    after.selection.includes('omega two') &&
    after.top !== null && after.top > 40
  console.log(`phase18 a landed edit's title selects its new text ${JSON.stringify(after)} ${okAfter ? 'PASS' : 'FAIL'}`)
  if (!okAfter) fails++

  // The recorded position is result metadata, which replay used to drop.
  // It must survive the reload: the decoy near the top still loses to the
  // line the stored result names.
  await page.reload()
  await page.waitForFunction(
    () => [...document.querySelectorAll('.stream-row[data-tool="edit_file"]')].length >= 2,
    { timeout: 8000 },
  )
  await page.waitForTimeout(400)
  const replayed = await clickTitle()
  const okReplayed =
    replayed.focused &&
    replayed.selection.includes('omega one') &&
    replayed.top !== null && replayed.top > 40
  console.log(`phase18 the recorded position survives a reload ${JSON.stringify(replayed)} ${okReplayed ? 'PASS' : 'FAIL'}`)
  if (!okReplayed) fails++
}

// --- Phase 19: open tabs follow the disk at turn end ---

// A shell command can change a file without any write-tool frame.  The turn
// end re-reads every open tab, so the active buffer picks that up too.
{
  // Focus the file the earlier write landed in — the last write card.
  await page.locator('.stream-row[data-tool="write_file"] .tool-call-path').last().click()
  await page.waitForFunction(
    (path) => document.querySelector('.editor-path')?.textContent.trim() === path,
    WRITE_PATH,
    { timeout: 8000 },
  )
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('rewritten'),
    { timeout: 8000 },
  )

  await page.fill('textarea.input-bar-textarea', 'sedit: rewrite it')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('sed-edited'),
    { timeout: 8000 },
  )
  const st = await page.evaluate(() => ({
    active: document.querySelector('.editor-tab.active .editor-tab-name')?.textContent.trim() ?? null,
    header: document.querySelector('.editor-path')?.textContent.trim() ?? null,
    doc: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
  }))
  const ok =
    st.active === WRITE_PATH &&
    st.header === WRITE_PATH &&
    st.doc.includes('second seeded file, sed-edited')
  console.log(`phase19 open tabs follow a shell-side change at turn end ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++
}

// --- Phase 20: copy buttons on settled assistant content and reasoning ---

// The action row is in flow below the text, so its left edge is the text's
// edge inside the gutter — not the status mark's.  It exists only for a
// settled block, hides until the block is hovered (or its button focused),
// and writes the raw source behind the rendered reading.
{
  // A known replay state, plus a clipboard stub earlier reloads wiped.  Park
  // the pointer and drop focus first: either would reveal the row through
  // :hover / :focus-within and make the "hidden" reading meaningless.
  await page.reload()
  await page.waitForFunction(
    () => document.querySelectorAll('.message.assistant').length > 0,
    { timeout: 15000 },
  )
  await page.evaluate(() => {
    window.__copied = null
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: {
        writeText: (text) => {
          window.__copied = text
          return Promise.resolve()
        },
      },
    })
    document.activeElement?.blur?.()
  })
  await page.mouse.move(0, 0)
  await page.waitForTimeout(100)

  // The persisted post-/clear transcript is only the prefixed turns; the
  // last reply is the sedit turn's one line.  Its DOM text carries a trailing
  // newline the raw source does not, so exact equality with the source is
  // what proves the button read `block.content`, not the rendered reading.
  const REPLAY_SOURCE = 'editing with sed'
  const bubble = page
    .locator('.message.assistant')
    .filter({ hasText: REPLAY_SOURCE })
    .last()

  const actionOpacity = () =>
    bubble.locator('.message-actions').evaluate((el) => getComputedStyle(el).opacity)

  const hidden = await actionOpacity()
  await bubble.locator('.message-content').hover()
  const hovered = await actionOpacity()
  await page.mouse.move(0, 0)
  const unhovered = await actionOpacity()
  await bubble.locator('.message-copy').focus()
  const focused = await actionOpacity()
  await page.evaluate(() => document.activeElement?.blur?.())
  const okReveal =
    hidden === '0' && hovered === '1' && unhovered === '0' && focused === '1'
  console.log(
    `phase20 the copy action hides until hovered or focused ${JSON.stringify({ hidden, hovered, unhovered, focused })} ${okReveal ? 'PASS' : 'FAIL'}`,
  )
  if (!okReveal) fails++

  // Edges are compared, never a hard-coded 22: the gutter is read from the
  // row and the button must sit exactly that far right of the status mark.
  const geometry = await bubble.evaluate((el) => {
    const content = el.querySelector('.message-content')
    const action = el.querySelector('.message-copy')
    const row = el.closest('.stream-row')
    const mark = row?.querySelector('.status-mark')
    const c = content.getBoundingClientRect()
    const a = action.getBoundingClientRect()
    const m = mark?.getBoundingClientRect()
    return {
      contentLeft: c.left,
      actionLeft: a.left,
      markLeft: m?.left ?? null,
      gutter: row ? parseFloat(getComputedStyle(row).paddingLeft) : 0,
      contentBottom: c.bottom,
      actionTop: a.top,
    }
  })
  const okPlace =
    Math.abs(geometry.actionLeft - geometry.contentLeft) <= 1 &&
    geometry.markLeft !== null &&
    Math.abs((geometry.actionLeft - geometry.markLeft) - geometry.gutter) <= 1 &&
    geometry.actionTop >= geometry.contentBottom - 0.5
  console.log(
    `phase20 the copy action aligns with the text, not the status mark ${JSON.stringify(geometry)} ${okPlace ? 'PASS' : 'FAIL'}`,
  )
  if (!okPlace) fails++

  const tabsBefore = await page.locator('.editor-tab').count()
  await bubble.locator('.message-content').hover()
  await bubble.locator('.message-copy').click()
  await page.waitForTimeout(150)
  const copiedMessage = await page.evaluate(() => window.__copied)
  const checkShown = await bubble
    .locator('.message-copy')
    .evaluate((el) => el.classList.contains('copied'))
  const copyGlyph = await bubble.locator('.message-copy svg').count()
  const tabsAfter = await page.locator('.editor-tab').count()
  const okCopy =
    copiedMessage === REPLAY_SOURCE &&
    checkShown &&
    copyGlyph === 1 &&
    tabsAfter === tabsBefore
  console.log(
    `phase20 the message copy writes the raw source ${JSON.stringify({ chars: copiedMessage?.length, raw: copiedMessage === REPLAY_SOURCE, check: checkShown, glyph: copyGlyph, tabsBefore, tabsAfter })} ${okCopy ? 'PASS' : 'FAIL'}`,
  )
  if (!okCopy) fails++

  // Code blocks carry their own copy action, rendered inside the markdown
  // string rather than as a Vue child.  The mock's `code:` turn answers with
  // one fenced block, and the button copies exactly the fenced source —
  // trailing newline included — without opening anything.
  await page.fill('textarea.input-bar-textarea', 'code: show me')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    () => {
      const rows = [...document.querySelectorAll('.stream-row[data-kind="assistant"]')]
      const row = rows[rows.length - 1]
      return (
        !!row &&
        !row.querySelector('.status-mark.running') &&
        !!row.querySelector('.code-block')
      )
    },
    { timeout: 15000 },
  )
  const codeReply = page.locator('.stream-row[data-kind="assistant"]').last()
  const codeBlock = codeReply.locator('.code-block')
  const codeOpacity = () =>
    codeBlock.locator('.code-copy').evaluate((el) => getComputedStyle(el).opacity)
  const codeHidden = await codeOpacity()
  await codeBlock.hover()
  const codeHovered = await codeOpacity()
  await page.mouse.move(0, 0)
  const codeUnhovered = await codeOpacity()
  const okCodeReveal =
    codeHidden === '0' && codeHovered === '1' && codeUnhovered === '0'
  console.log(
    `phase20 a code block's copy action hides until hovered ${JSON.stringify({ hidden: codeHidden, hovered: codeHovered, unhovered: codeUnhovered })} ${okCodeReveal ? 'PASS' : 'FAIL'}`,
  )
  if (!okCodeReveal) fails++

  const tabsBeforeCode = await page.locator('.editor-tab').count()
  await page.evaluate(() => {
    window.__copied = null
  })
  await codeBlock.hover()
  await codeBlock.locator('.code-copy').click()
  await page.waitForTimeout(150)
  const copiedCode = await page.evaluate(() => window.__copied)
  const codeFeedback = await codeBlock.locator('.code-copy').evaluate((el) => ({
    copied: el.classList.contains('copied'),
    glyph: getComputedStyle(el.querySelector('.code-copy-glyph')).display,
    check: getComputedStyle(el.querySelector('.code-copy-check')).display,
  }))
  const tabsAfterCode = await page.locator('.editor-tab').count()
  const okCodeCopy =
    copiedCode === `${SEED_CODE}\n` &&
    codeFeedback.copied &&
    codeFeedback.glyph === 'none' &&
    codeFeedback.check === 'block' &&
    tabsAfterCode === tabsBeforeCode
  console.log(
    `phase20 a reply's code block copies its source ${JSON.stringify({ chars: copiedCode?.length, raw: copiedCode === `${SEED_CODE}\n`, ...codeFeedback, tabsBeforeCode, tabsAfterCode })} ${okCodeCopy ? 'PASS' : 'FAIL'}`,
  )
  if (!okCodeCopy) fails++

  // Live assistant text: the mock's `slow:` turn spaces its chunks so the
  // running block is observable.  No action row while it streams; one once
  // agent_finished closes it.
  await page.fill('textarea.input-bar-textarea', 'slow: a slow answer')
  await page.click('button:has-text("Send")')
  let streamingActions = null
  try {
    await page.waitForFunction(
      () => {
        const rows = [...document.querySelectorAll('.stream-row[data-kind="assistant"]')]
        return !!rows[rows.length - 1]?.querySelector('.status-mark.running')
      },
      { timeout: 8000 },
    )
    streamingActions = await page.evaluate(() => {
      const rows = [...document.querySelectorAll('.stream-row[data-kind="assistant"]')]
      const row = rows[rows.length - 1]
      return {
        text: row.querySelector('.message-content')?.textContent?.slice(0, 32) ?? '',
        actions: row.querySelectorAll('.message-actions').length,
      }
    })
  } catch {
    // streamingActions stays null — the assertion below reports it
  }
  await page.waitForFunction(
    () => {
      const rows = [...document.querySelectorAll('.stream-row[data-kind="assistant"]')]
      const row = rows[rows.length - 1]
      return !!row && !row.querySelector('.status-mark.running')
        && !!row.querySelector('.message-actions')
    },
    { timeout: 15000 },
  )
  const settledActions = await page.evaluate(() => {
    const rows = [...document.querySelectorAll('.stream-row[data-kind="assistant"]')]
    return rows[rows.length - 1].querySelectorAll('.message-actions').length
  })
  const okStreaming =
    streamingActions !== null &&
    streamingActions.actions === 0 &&
    streamingActions.text.startsWith('more streaming output chunk') &&
    settledActions === 1
  console.log(
    `phase20 a streaming answer has no copy action until it settles ${JSON.stringify({ streaming: streamingActions, settled: settledActions })} ${okStreaming ? 'PASS' : 'FAIL'}`,
  )
  if (!okStreaming) fails++

  // The live answer's source keeps every newline the rendered reading
  // collapses, so exact equality is the proof here.
  const GENERIC_ANSWER = Array.from(
    { length: 26 },
    (_, i) => `more streaming output chunk ${i}\n`,
  ).join('')
  const liveRow = page.locator('.stream-row[data-kind="assistant"]').last()
  await page.evaluate(() => {
    window.__copied = null
  })
  await liveRow.locator('.message-content').hover()
  await liveRow.locator('.message-copy').click()
  await page.waitForTimeout(150)
  const copiedLive = await page.evaluate(() => window.__copied)
  const okLiveCopy = copiedLive === GENERIC_ANSWER
  console.log(
    `phase20 the live answer's copy keeps the source's newlines ${JSON.stringify({ chars: copiedLive?.length, raw: okLiveCopy })} ${okLiveCopy ? 'PASS' : 'FAIL'}`,
  )
  if (!okLiveCopy) fails++

  // Live reasoning: "think slow:" holds the thought open long enough to
  // expand it and inspect it.  There is no copy action while open; once the
  // answer starts the thought settles and the action appears with the raw
  // reasoning behind it.
  await page.fill('textarea.input-bar-textarea', 'think slow: about it')
  await page.click('button:has-text("Send")')
  await page.waitForFunction(
    () => {
      const blocks = [...document.querySelectorAll('.thinking')]
      return !!blocks[blocks.length - 1]?.querySelector('.thinking-detail')
    },
    { timeout: 8000 },
  )
  const liveThought = page.locator('.thinking').last()
  await liveThought.locator('.thinking-toggle').click()
  const openActions = await liveThought.locator('.thinking-copy').count()
  await page.waitForFunction(
    () => {
      const blocks = [...document.querySelectorAll('.thinking')]
      const last = blocks[blocks.length - 1]
      return !!last && !last.querySelector('.thinking-detail')
        && !!last.querySelector('.thinking-copy')
    },
    { timeout: 15000 },
  )
  await page.evaluate(() => {
    window.__copied = null
  })
  await liveThought.locator('.thinking-content').hover()
  await liveThought.locator('.thinking-copy').click()
  await page.waitForTimeout(150)
  const copiedThink = await page.evaluate(() => window.__copied)
  const okThink = openActions === 0 && copiedThink === THINK_REASONING
  console.log(
    `phase20 a streaming thought has no copy action, and the settled one copies the raw reasoning ${JSON.stringify({ openActions, chars: copiedThink?.length, raw: copiedThink === THINK_REASONING })} ${okThink ? 'PASS' : 'FAIL'}`,
  )
  if (!okThink) fails++

  // The reasoning body renders through the same code-copy mode, so its
  // fenced block offers the action too.
  const thoughtCode = liveThought.locator('.thinking-content .code-block')
  await page.evaluate(() => {
    window.__copied = null
  })
  await thoughtCode.hover()
  await thoughtCode.locator('.code-copy').click()
  await page.waitForTimeout(150)
  const copiedThoughtCode = await page.evaluate(() => window.__copied)
  const thoughtCheck = await thoughtCode
    .locator('.code-copy')
    .evaluate((el) => el.classList.contains('copied'))
  const okThoughtCode = copiedThoughtCode === `${SEED_CODE}\n` && thoughtCheck
  console.log(
    `phase20 a thought's code block copies its source ${JSON.stringify({ chars: copiedThoughtCode?.length, raw: copiedThoughtCode === `${SEED_CODE}\n`, check: thoughtCheck })} ${okThoughtCode ? 'PASS' : 'FAIL'}`,
  )
  if (!okThoughtCode) fails++
}

// The fold-gutter readings shared by phases 21 and 22.  The gutter's width
// spacer is a hidden .cm-gutterElement whose marker carries the same
// "Unfold line" title as a real closed fold — filter it out by computed
// visibility.  Markers are named by title, not glyph.
const folding = () =>
  page.evaluate(() => {
    const shown = (el) => getComputedStyle(el.closest('.cm-gutterElement')).visibility !== 'hidden'
    return {
      gutter: !!document.querySelector('.cm-foldGutter'),
      foldable: [...document.querySelectorAll('.cm-foldGutter span[title="Fold line"]')].filter(shown).length,
      folded: [...document.querySelectorAll('.cm-foldGutter span[title="Unfold line"]')].filter(shown).length,
      placeholders: [...document.querySelectorAll('.cm-foldPlaceholder')].map((el) => el.textContent),
      text: document.querySelector('.editor-cm .cm-content')?.textContent ?? '',
    }
  })
const waitFoldable = (count) =>
  page.waitForFunction(
    (n) => document.querySelectorAll('.cm-foldGutter span[title="Fold line"]').length >= n,
    count,
    { timeout: 8000 },
  )

// --- Phase 21: code folding — tree and indentation folds ---

// Python folds through its lezer grammar (foldNodeProp on Body); YAML is a
// legacy StreamLanguage with no foldNodeProp, so it exercises the indentation
// fallback.  Both fixtures sit inside the viewport — the fold gutter only
// builds markers for viewport lines.
{
  await page.evaluate(() => {
    localStorage.setItem('tod.tabs', JSON.stringify({
      open: ['mock-fold.py', 'mock-fold.yaml'],
      active: 'mock-fold.py',
      root: '/tmp',
    }))
  })
  await page.reload()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('def outer'),
    { timeout: 8000 },
  )

  // 1. Python: both def lines fold, and folding the first hides its body
  // without touching the sibling def below it.
  await waitFoldable(2)
  let st = await folding()
  let ok = st.gutter && st.foldable === 2 && st.folded === 0
    && st.placeholders.length === 0 && st.text.includes('first = 1')
  console.log(`phase21 python offers a fold per def line ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1 && st.placeholders[0] === '…'
    && !st.text.includes('first = 1') && !st.text.includes('return first + second')
    && st.text.includes('def outer():') && st.text.includes('def other():')
  console.log(`phase21 a gutter click hides the body, not the sibling def ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // 2. The placeholder is the unfold control.
  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )
  st = await folding()
  ok = st.placeholders.length === 0 && st.text.includes('first = 1') && st.foldable === 2
  console.log(`phase21 the placeholder unfolds the body ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // 3. YAML has no grammar folds: the indentation fallback marks root: and
  // nested:, and the equal-indent `other:` closes the top-level block.
  await page.locator('.editor-tab-name', { hasText: 'mock-fold.yaml' }).click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('root:'),
    { timeout: 8000 },
  )
  await waitFoldable(2)
  st = await folding()
  ok = st.foldable === 2 && st.text.includes('gamma: 3')
  console.log(`phase21 yaml offers indentation folds ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1
    && !st.text.includes('alpha: 1') && !st.text.includes('gamma: 3')
    && st.text.includes('other: 4')
  console.log(`phase21 an indentation fold stops at the equal-indent line ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // 4. Folds live in the tab's stored EditorState: switching away and back
  // (the activation refresh finds the disk unchanged and returns early)
  // leaves the YAML block closed.  Python's tab, left unfolded, comes back
  // unfolded — the same state round trip read the other way.
  await page.locator('.editor-tab-name', { hasText: 'mock-fold.py' }).click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('def outer'),
    { timeout: 8000 },
  )
  await waitFoldable(2)
  await page.waitForTimeout(400)
  st = await folding()
  ok = st.folded === 0 && st.placeholders.length === 0 && st.text.includes('first = 1')
  console.log(`phase21 python's unfolded state survives the round trip ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.editor-tab-name', { hasText: 'mock-fold.yaml' }).click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('root:'),
    { timeout: 8000 },
  )
  // No waitFoldable here: the restored state is already folded, so the only
  // marker on screen is the "Unfold line" one — there is no foldable line
  // left to wait for.
  await page.waitForTimeout(400)
  st = await folding()
  ok = st.placeholders.length === 1 && !st.text.includes('alpha: 1')
  console.log(`phase21 yaml's fold survives the round trip ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // Leave the pane unfolded for the phases after this one.
  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )
}

// --- Phase 22: import folding — one leading run, grammar-node based ---

// Python and JS/TS grammars mark top-level imports (ImportStatement /
// ImportDeclaration); the fold service collects the leading run and folds
// it from the first import's line end.  Comments and blank lines inside the
// run fold with it; an import inside a function does not join it.
{
  await page.evaluate(() => {
    localStorage.setItem('tod.tabs', JSON.stringify({
      open: ['mock-fold-imports.py', 'mock-fold-imports.ts'],
      active: 'mock-fold-imports.py',
      root: '/tmp',
    }))
  })
  await page.reload()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('import os'),
    { timeout: 8000 },
  )
  // The def body folds on its own too; the import marker is the first one
  // (the docstring line above it has nothing to fold).
  await waitFoldable(2)
  let st = await folding()
  let ok = st.text.includes('import shutil') && st.text.includes('OrderedDict')
  console.log(`phase22 python offers the import fold above the def body ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1 && st.placeholders[0] === '…'
    && st.text.includes('"""Import folding fixture."""') && st.text.includes('import os')
    && !st.text.includes('import sys') && !st.text.includes('from pathlib')
    && !st.text.includes('grouped below') && !st.text.includes('OrderedDict')
    && st.text.includes('import shutil')
  console.log(`phase22 the import fold keeps the docstring and first import ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )
  st = await folding()
  ok = st.text.includes('OrderedDict') && st.text.includes('import sys')
  console.log(`phase22 the import fold unfolds ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // TS imports use ImportDeclaration; the same leading-run rule applies,
  // and the export after the run stays visible.
  await page.locator('.editor-tab-name', { hasText: 'mock-fold-imports.ts' }).click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('readFile'),
    { timeout: 8000 },
  )
  await waitFoldable(1)
  st = await folding()
  ok = st.text.includes('./helper')
  console.log(`phase22 typescript offers the import fold ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1
    && st.text.includes("import { readFile } from 'node:fs/promises'")
    && !st.text.includes('node:path') && !st.text.includes('local helper')
    && !st.text.includes('./helper') && st.text.includes('export const x')
  console.log(`phase22 the typescript fold hides the rest of the run ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  // Leave the pane unfolded for anything after this phase.
  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )
}

// --- Phase 23: bracket folding — multi-line pairs, code only ---

// No grammar fold covers Python's call argument list or a shell brace body;
// the bracket service folds from the opener to the closer (both stay
// visible).  Same-line pairs and brackets inside strings must not fold.
{
  await page.evaluate(() => {
    localStorage.setItem('tod.tabs', JSON.stringify({
      open: ['mock-fold-brackets.py', 'mock-fold-brackets.sh'],
      active: 'mock-fold-brackets.py',
      root: '/tmp',
    }))
  })
  await page.reload()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('result = compute'),
    { timeout: 8000 },
  )
  await waitFoldable(1)
  let st = await folding()
  let ok = st.foldable === 1
    && st.text.includes('label = "("') && st.text.includes('same = call(a, b)')
  console.log(`phase23 python offers a fold for the multi-line call only ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1
    && st.text.includes('result = compute(…)')
    && !st.text.includes('first') && !st.text.includes('second')
    && st.text.includes('label = "("') && st.text.includes('other = ")"')
  console.log(`phase23 the call folds between its brackets ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )

  // Shell is a stream grammar: the same-line () pair is skipped, the brace
  // pair folds, and the bracket fold wins over the indentation fold that
  // would also mark this line.
  await page.locator('.editor-tab-name', { hasText: 'mock-fold-brackets.sh' }).click()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('run() {'),
    { timeout: 8000 },
  )
  await waitFoldable(1)
  await page.locator('.cm-foldGutter span[title="Fold line"]').first().click()
  await page.waitForSelector('.cm-foldPlaceholder')
  st = await folding()
  ok = st.placeholders.length === 1
    && st.text.includes('run() {…}') && st.text.includes('echo done')
    && !st.text.includes('echo hi')
  console.log(`phase23 a shell brace pair folds across lines ${JSON.stringify(st)} ${ok ? 'PASS' : 'FAIL'}`)
  if (!ok) fails++

  await page.locator('.cm-foldPlaceholder').click()
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-foldPlaceholder').length === 0,
    { timeout: 8000 },
  )
}

// --- Phase 24: the ask_user card — tabs, auto-advance, manual submit ---
{
  await page.fill('textarea.input-bar-textarea', 'ask me something')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.question-card', { timeout: 15000 })
  // The dock is the live ask: the transcript holds only the call's heading
  // until the card is dismissed, when the record appears with its answers.
  const duringAsk = await page.locator('.tool-card-questions').count()
  const okDuringAsk = duringAsk === 0
  console.log(`phase24 no record while asking -> ${duringAsk} ${okDuringAsk ? 'PASS' : 'FAIL'}`)
  if (!okDuringAsk) fails++

  const tabs = await page.locator('.question-tab').allTextContents()
  const okTabs = tabs.length === 3
  console.log(`phase24 ask card tabs -> ${JSON.stringify(tabs)} ${okTabs ? 'PASS' : 'FAIL'}`)
  if (!okTabs) fails++

  const activeTitle = () =>
    page.evaluate(
      () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() ?? '',
    )
  const first = await activeTitle()
  const okFirst = first === 'Storage'
  console.log(`phase24 first tab active -> ${JSON.stringify(first)} ${okFirst ? 'PASS' : 'FAIL'}`)
  if (!okFirst) fails++

  const recommended = await page.locator('.question-choices .question-recommended').count()
  const okRecommended = recommended === 1
  console.log(`phase24 recommended badge -> ${recommended} ${okRecommended ? 'PASS' : 'FAIL'}`)
  if (!okRecommended) fails++

  const submitDisabled = await page.locator('.question-submit').isDisabled()
  console.log(`phase24 submit disabled until answered -> ${submitDisabled} ${submitDisabled ? 'PASS' : 'FAIL'}`)
  if (!submitDisabled) fails++

  // Answer Q1 (the non-recommended choice) → auto-advance to Q2.
  await page.locator('.question-choice').nth(1).click()
  await page.waitForFunction(
    () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() === 'Auth',
    { timeout: 5000 },
  )
  const advanced = await activeTitle()
  const okAdvance = advanced === 'Auth'
  console.log(`phase24 answer advances -> ${JSON.stringify(advanced)} ${okAdvance ? 'PASS' : 'FAIL'}`)
  if (!okAdvance) fails++

  // Q2 and Q3; the third answer completes the set.
  await page.locator('.question-choice').first().click()
  await page.waitForFunction(
    () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() === 'Testing',
    { timeout: 5000 },
  )
  await page.locator('.question-choice').first().click()
  await page.waitForFunction(
    () => !document.querySelector('.question-submit')?.disabled,
    { timeout: 5000 },
  )
  const answeredTabs = await page.locator('.question-tab.answered').count()
  const submitEnabled = !(await page.locator('.question-submit').isDisabled())
  const okAll = answeredTabs === 3 && submitEnabled
  console.log(
    `phase24 all answered -> ${answeredTabs} tabs, submit ${submitEnabled ? 'enabled' : 'disabled'} ${okAll ? 'PASS' : 'FAIL'}`,
  )
  if (!okAll) fails++

  // Manual submit: the dock card goes, and the tool card settles with the
  // chosen answers marked.
  await page.locator('.question-submit').click()
  await page.waitForSelector('.question-card', { state: 'detached', timeout: 8000 })
  await page.waitForFunction(
    () => document.querySelectorAll('.tool-card-choice.is-chosen').length === 3,
    { timeout: 8000 },
  )
  const record = await page.locator('.tool-call').last().evaluate((el) => ({
    name: el.querySelector('.tool-call-name')?.textContent?.trim() ?? '',
    questions: el.querySelectorAll('.tool-card-question').length,
    rows: el.querySelectorAll('.tool-card-choice').length,
    chosen: [...el.querySelectorAll('.tool-card-choice.is-chosen')]
      .map((row) => row.textContent.trim()),
    text: el.querySelector('.tool-card-questions')?.innerText ?? '',
  }))
  // No answer here is the Other box, so the record leaves those rows out:
  // two, three, and two choices remain of the ten the ask offered.
  const okRecord =
    record.name === 'Questions' &&
    record.questions === 3 &&
    record.rows === 7 &&
    !record.text.includes('Other') &&
    record.chosen.length === 3 &&
    record.text.includes('Where should sessions live?') &&
    record.chosen[0].includes('Redis')
  console.log(`phase24 Q&A record -> ${JSON.stringify(record.chosen)} ${okRecord ? 'PASS' : 'FAIL'}`)
  if (!okRecord) fails++

  // Reload: the dock card is gone; the tool card replays with its marks.
  await page.reload()
  await page.waitForSelector('.tool-card-questions', { timeout: 15000 })
  const replayed = await page.locator('.tool-call').last().evaluate((el) => ({
    questions: el.querySelectorAll('.tool-card-question').length,
    chosen: [...el.querySelectorAll('.tool-card-choice.is-chosen')]
      .map((row) => row.textContent.trim()),
  }))
  const okReplay =
    replayed.questions === 3 &&
    replayed.chosen.length === 3 &&
    replayed.chosen[0].includes('Redis')
  console.log(`phase24 record replays after reload -> ${JSON.stringify(replayed.chosen)} ${okReplay ? 'PASS' : 'FAIL'}`)
  if (!okReplay) fails++
  await page.waitForTimeout(300)
}

// --- Phase 24b: the Other row is a box, not a button ---
// Every question ends with an Other row.  It focuses without advancing,
// typing marks the question answered without moving the tab, and Enter
// commits the words.  Until there are words the question stays unanswered;
// the typed answer is what the durable record and its replay show.
{
  const activeTitle = () =>
    page.evaluate(
      () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() ?? '',
    )

  await page.fill('textarea.input-bar-textarea', 'ask me something')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.question-card', { timeout: 15000 })

  // Arrow down from the last model choice lands in the Other box.
  await page.locator('.question-choices .question-choice').first().focus()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  const focusedOther = await page.evaluate(
    () => document.activeElement?.classList.contains('question-other-input') ?? false,
  )
  console.log(`phase24b arrows reach the other box -> ${focusedOther ? 'PASS' : 'FAIL'}`)
  if (!focusedOther) fails++

  const activeOnFocus = await activeTitle()
  const submitOnFocus = await page.locator('.question-submit').isDisabled()
  const okFocus = activeOnFocus === 'Storage' && submitOnFocus
  console.log(
    `phase24b other focuses without advancing -> ${JSON.stringify(activeOnFocus)} submit ${submitOnFocus ? 'disabled' : 'enabled'} ${okFocus ? 'PASS' : 'FAIL'}`,
  )
  if (!okFocus) fails++

  // Typing answers the question but does not advance the tab.
  await page.fill('.question-other-input', 'DuckDB')
  const activeAfterType = await activeTitle()
  const answeredAfterType = await page.locator('.question-tab.answered').count()
  const submitAfterType = await page.locator('.question-submit').isDisabled()
  const okType =
    activeAfterType === 'Storage' &&
    answeredAfterType === 1 &&
    submitAfterType
  console.log(
    `phase24b typing answers without advancing -> ${JSON.stringify(activeAfterType)} ${answeredAfterType} answered submit ${submitAfterType ? 'disabled' : 'enabled'} ${okType ? 'PASS' : 'FAIL'}`,
  )
  if (!okType) fails++

  // Enter commits the answer and advances to the next question.
  await page.keyboard.press('Enter')
  await page.waitForFunction(
    () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() === 'Auth',
    { timeout: 5000 },
  )
  const advanced = await activeTitle()
  const okAdvance = advanced === 'Auth'
  console.log(`phase24b enter advances -> ${JSON.stringify(advanced)} ${okAdvance ? 'PASS' : 'FAIL'}`)
  if (!okAdvance) fails++

  // Finish the set and submit; the record carries the typed words.
  await page.locator('.question-choice').first().click()
  await page.waitForFunction(
    () => document.querySelector('.question-tab.active .question-tab-title')?.textContent?.trim() === 'Testing',
    { timeout: 5000 },
  )
  await page.locator('.question-choice').first().click()
  await page.waitForFunction(
    () => !document.querySelector('.question-submit')?.disabled,
    { timeout: 5000 },
  )
  await page.locator('.question-submit').click()
  await page.waitForSelector('.question-card', { state: 'detached', timeout: 8000 })
  await page.waitForFunction(
    () => {
      const calls = document.querySelectorAll('.tool-call')
      const last = calls[calls.length - 1]
      return last?.querySelectorAll('.tool-card-choice.is-chosen').length === 3
    },
    { timeout: 8000 },
  )
  const record = await page.locator('.tool-call').last().evaluate((el) => ({
    chosen: [...el.querySelectorAll('.tool-card-choice.is-chosen')]
      .map((row) => row.textContent.trim()),
    text: el.querySelector('.tool-card-questions')?.innerText ?? '',
    otherRows: [...el.querySelectorAll('.tool-card-choice')]
      .filter((row) => row.querySelector('.tool-card-choice-title')?.textContent?.includes('Other'))
      .length,
  }))
  // Only the chosen Other row is part of the record; the two unchosen ones
  // the ask offered stay out of it.
  const okRecord =
    record.chosen.length === 3 &&
    record.otherRows === 1 &&
    record.chosen[0].includes('Other') &&
    record.chosen[0].includes('DuckDB') &&
    record.text.includes('DuckDB')
  console.log(`phase24b other answer reaches the record -> ${JSON.stringify(record.chosen[0])} ${okRecord ? 'PASS' : 'FAIL'}`)
  if (!okRecord) fails++

  // Reload: the typed answer is part of the durable record.
  await page.reload()
  await page.waitForSelector('.tool-card-questions', { timeout: 15000 })
  const replayed = await page.locator('.tool-call').last().evaluate((el) => ({
    chosen: [...el.querySelectorAll('.tool-card-choice.is-chosen')]
      .map((row) => row.textContent.trim()),
  }))
  const okReplay =
    replayed.chosen.length === 3 && replayed.chosen[0].includes('DuckDB')
  console.log(`phase24b other answer replays -> ${JSON.stringify(replayed.chosen[0])} ${okReplay ? 'PASS' : 'FAIL'}`)
  if (!okReplay) fails++
  await page.waitForTimeout(300)
}

// --- Phase 25: the gate's feedback row is a box, not a button ---
// The default gate carries a feedback row; in the card it renders as a
// text input whose placeholder is the row's own title.  Typing a correction
// and pressing Enter answers with it, and the refusal reaches the tool card
// with the user's words.
{
  await page.fill('textarea.input-bar-textarea', 'gate: feedback box')
  await page.click('button:has-text("Send")')
  await page.waitForSelector('.pause-prompt-feedback-input', { timeout: 15000 })

  const box = await page.locator('.pause-prompt-feedback-input').evaluate((el) => ({
    tag: el.tagName,
    placeholder: el.getAttribute('placeholder'),
    disabled: el.disabled,
    buttons: [...el.closest('.pause-prompt-actions').querySelectorAll('button')]
      .map((button) => button.textContent.trim()),
  }))
  const okBox =
    box.tag === 'INPUT' &&
    box.placeholder === 'Tell Toddler what to do instead' &&
    !box.disabled &&
    box.buttons.length === 2 &&
    box.buttons[0] === 'Approve' &&
    box.buttons[1] === 'Deny'
  console.log(`phase25 feedback row is a box -> ${JSON.stringify(box)} ${okBox ? 'PASS' : 'FAIL'}`)
  if (!okBox) fails++

  await page.fill('.pause-prompt-feedback-input', 'use the other file')
  await page.keyboard.press('Enter')
  await page.waitForSelector('.pause-prompt', { state: 'detached', timeout: 8000 })

  const out = await page.locator('.tool-call').last().evaluate((el) => el.innerText)
  const okOut = out.includes('use the other file')
  console.log(`phase25 feedback reaches the result ${okOut ? 'PASS' : 'FAIL'}`)
  if (!okOut) fails++
  await page.waitForTimeout(300)
}

// --- Phase 26: the editor's SCM gutter and overview ruler ---
// The fixture's HEAD baseline has three widely separated changes: line 2
// modified, line 10 deleted, and a line appended after line 19.  The
// gutter must mark exactly those lines, aligned with the line numbers,
// and the overview ruler must mirror the kinds in document order.  Typing
// on line 5 and appending a line then rerun the diff against HEAD without
// a save.
{
  await page.evaluate(() => {
    localStorage.setItem('tod.tabs', JSON.stringify({
      open: ['mock-scm.ts'],
      active: 'mock-scm.ts',
      root: '/tmp',
    }))
  })
  await page.reload()
  await page.waitForFunction(
    () => document.querySelector('.editor-cm .cm-content')?.textContent.includes('line 2 modified'),
    { timeout: 8000 },
  )
  await page.waitForFunction(
    () => {
      const count = (sel) => document.querySelectorAll(sel).length
      return count('.cm-scmGutter .cm-gutterElement.cm-scm-add') === 1
        && count('.cm-scmGutter .cm-gutterElement.cm-scm-mod') === 1
        && count('.cm-scmGutter .cm-gutterElement.cm-scm-del') === 1
        && count('.cm-scmRuler .cm-scmTick.add') === 1
        && count('.cm-scmRuler .cm-scmTick.mod') === 1
        && count('.cm-scmRuler .cm-scmTick.del') === 1
    },
    { timeout: 8000 },
  )

  const scm = await page.evaluate(() => {
    const numberTop = (n) => {
      const el = [...document.querySelectorAll('.cm-lineNumbers .cm-gutterElement')]
        .find((e) => e.textContent.trim() === String(n))
      return el ? el.getBoundingClientRect().top : null
    }
    const markerTops = (kind) =>
      [...document.querySelectorAll(`.cm-scmGutter .cm-gutterElement.cm-scm-${kind}`)]
        .map((el) => el.getBoundingClientRect().top)
    const tickTops = (kind) =>
      [...document.querySelectorAll(`.cm-scmRuler .cm-scmTick.${kind}`)]
        .map((el) => el.getBoundingClientRect().top)
    return {
      gutter: !!document.querySelector('.cm-scmGutter'),
      ruler: !!document.querySelector('.cm-scmRuler'),
      order: [...document.querySelectorAll('.cm-gutters-before > .cm-gutter')]
        .map((el) => el.className),
      add: markerTops('add'),
      mod: markerTops('mod'),
      del: markerTops('del'),
      addTick: tickTops('add'),
      modTick: tickTops('mod'),
      delTick: tickTops('del'),
      line2: numberTop(2),
      line10: numberTop(10),
      line20: numberTop(20),
    }
  })
  const near = (a, b) =>
    typeof a === 'number' && typeof b === 'number' && Math.abs(a - b) < 2
  const idx = (name) => scm.order.findIndex((cls) => cls.includes(name))
  const okInitial =
    scm.gutter && scm.ruler
    && idx('cm-lineNumbers') < idx('cm-scmGutter')
    && idx('cm-scmGutter') < idx('cm-foldGutter')
    && scm.add.length === 1 && scm.mod.length === 1 && scm.del.length === 1
    && near(scm.mod[0], scm.line2)
    && near(scm.del[0], scm.line10)
    && near(scm.add[0], scm.line20)
    && scm.addTick.length === 1 && scm.modTick.length === 1
    && scm.delTick.length === 1
    && scm.modTick[0] < scm.delTick[0] && scm.delTick[0] < scm.addTick[0]
  console.log(`phase26 the gutter and ruler mirror head -> ${JSON.stringify(scm)} ${okInitial ? 'PASS' : 'FAIL'}`)
  if (!okInitial) fails++

  // Live diff: a fresh modification on line 5, far from the existing hunks.
  await page.locator('.editor-cm .cm-line').nth(4).click()
  await page.keyboard.press('End')
  await page.keyboard.type('!')
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-scmGutter .cm-gutterElement.cm-scm-mod').length >= 2,
    { timeout: 5000 },
  )
  const liveMod = await page.evaluate(() => ({
    markers: document.querySelectorAll('.cm-scmGutter .cm-gutterElement.cm-scm-mod').length,
    ticks: document.querySelectorAll('.cm-scmRuler .cm-scmTick.mod').length,
  }))
  const okLiveMod = liveMod.markers === 2 && liveMod.ticks === 2
  console.log(`phase26 typing live-diffs line 5 -> ${JSON.stringify(liveMod)} ${okLiveMod ? 'PASS' : 'FAIL'}`)
  if (!okLiveMod) fails++

  // Live addition: a new line after the fixture's added line joins its
  // green range, so two gutter elements carry one (now taller) add tick.
  // Target the "new line" text explicitly — `.last()` is the empty final
  // line a trailing newline creates, and typing there turns the edit into a
  // modification of the added range instead of an extension of it.
  await page.locator('.editor-cm .cm-line').filter({ hasText: 'new line' }).click()
  await page.keyboard.press('End')
  await page.keyboard.press('Enter')
  await page.keyboard.type('tail')
  await page.waitForFunction(
    () => document.querySelectorAll('.cm-scmGutter .cm-gutterElement.cm-scm-add').length >= 2,
    { timeout: 5000 },
  )
  const liveAdd = await page.evaluate(() => ({
    markers: document.querySelectorAll('.cm-scmGutter .cm-gutterElement.cm-scm-add').length,
    ticks: document.querySelectorAll('.cm-scmRuler .cm-scmTick.add').length,
  }))
  const okLiveAdd = liveAdd.markers === 2 && liveAdd.ticks === 1
  console.log(`phase26 a new line is added live -> ${JSON.stringify(liveAdd)} ${okLiveAdd ? 'PASS' : 'FAIL'}`)
  if (!okLiveAdd) fails++
  await page.waitForTimeout(300)
}

// --- Phase 27: the terminal panel — toggle, 1/3 default, drag, reload ---
{
  // Phase 26 left its fixture dirty; save so the reload below is not held
  // by the editor's unsaved-changes dialog.
  await page.locator('.editor-cm .cm-line').first().click()
  await page.keyboard.press('Control+s')
  await page.waitForTimeout(400)

  const paneHeight = () =>
    page.evaluate(
      () => document.querySelector('.pane-editor')?.getBoundingClientRect().height ?? 0,
    )
  const panelHeight = () =>
    page.evaluate(
      () => document.querySelector('.terminal-panel')?.getBoundingClientRect().height ?? 0,
    )

  const toggle = page.locator('.terminal-toggle')
  const hasToggle = (await toggle.count()) === 1
  console.log(`phase27 the topbar offers a terminal toggle ${hasToggle ? 'PASS' : 'FAIL'}`)
  if (!hasToggle) fails++

  await toggle.click()
  await page.waitForSelector('.terminal-panel', { state: 'visible', timeout: 8000 })
  await page.waitForSelector('.terminal-host .xterm', { timeout: 8000 })

  const pane = await paneHeight()
  const panel = await panelHeight()
  const pct = pane > 0 ? (panel / pane) * 100 : 0
  const okThird = Math.abs(pct - 33) <= 3
  console.log(`phase27 the panel opens at ~1/3 of the editor ${pct.toFixed(1)}% ${okThird ? 'PASS' : 'FAIL'}`)
  if (!okThird) fails++

  // Header: the title and the two actions, with maximize/restore around
  // the stored height.
  const header = await page.evaluate(() => ({
    title: document.querySelector('.terminal-title')?.textContent?.trim() ?? '',
    actions: [...document.querySelectorAll('.terminal-action')]
      .map((el) => el.getAttribute('aria-label') ?? ''),
  }))
  const okHeader =
    header.title === 'Terminal' &&
    header.actions.join('|') ===
      'Add Terminal|Delete Terminal|Maximize Panel|Hide Panel'
  console.log(`phase27 the header names the panel and its icon actions ${JSON.stringify(header)} ${okHeader ? 'PASS' : 'FAIL'}`)
  if (!okHeader) fails++

  await page.click('.terminal-action[aria-label="Maximize Panel"]')
  await page.waitForTimeout(250)
  const maxPct = ((await panelHeight()) / (await paneHeight())) * 100
  const restoreAction =
    (await page.locator('.terminal-action[aria-label="Restore Panel"]').count()) === 1
  const okMax = Math.abs(maxPct - 100) <= 1 && restoreAction
  console.log(`phase27 maximize fills the editor ${maxPct.toFixed(1)}% ${okMax ? 'PASS' : 'FAIL'}`)
  if (!okMax) fails++

  await page.click('.terminal-action[aria-label="Restore Panel"]')
  await page.waitForTimeout(250)
  const restorePct = ((await panelHeight()) / (await paneHeight())) * 100
  const okRestore = Math.abs(restorePct - pct) <= 2
  console.log(`phase27 restore returns to the stored height ${restorePct.toFixed(1)}% ${okRestore ? 'PASS' : 'FAIL'}`)
  if (!okRestore) fails++

  const activeRows = () =>
    page.evaluate(
      () => document.querySelector('.terminal-slot.active .xterm-rows')?.textContent ?? '',
    )
  const tabLabels = () => page.locator('.terminal-tab').allTextContents()
  const waitActive = (needle) =>
    page.waitForFunction(
      (text) =>
        (document.querySelector('.terminal-slot.active .xterm-rows')?.textContent ?? '')
          .includes(text),
      needle,
      { timeout: 8000 },
    )

  const initialTabs = await tabLabels()
  const okInitialTab = initialTabs.join() === '1'
  console.log(`phase27 opening starts with one terminal tab ${JSON.stringify(initialTabs)} ${okInitialTab ? 'PASS' : 'FAIL'}`)
  if (!okInitialTab) fails++

  await waitActive('mock terminal ready')
  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('echo one')
  await page.keyboard.press('Enter')
  await waitActive('echo one')
  const typed = await activeRows()
  const okTyped = typed.includes('echo one')
  console.log(`phase27 typing reaches the shell ${JSON.stringify(typed.slice(-60))} ${okTyped ? 'PASS' : 'FAIL'}`)
  if (!okTyped) fails++

  // A second terminal gets its own tab, socket, and screen.
  await page.click('.terminal-action[aria-label="Add Terminal"]')
  await page.waitForFunction(
    () => document.querySelectorAll('.terminal-tab').length === 2,
    { timeout: 8000 },
  )
  const twoTabs = await tabLabels()
  await waitActive('mock terminal ready')
  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('echo two')
  await page.keyboard.press('Enter')
  await waitActive('echo two')
  const okAdded =
    twoTabs.join() === '1,2' && (await activeRows()).includes('echo two')
  console.log(`phase27 the add action opens a second terminal ${JSON.stringify(twoTabs)} ${okAdded ? 'PASS' : 'FAIL'}`)
  if (!okAdded) fails++

  // Switching tabs leaves each session's screen intact.
  await page.locator('.terminal-tab').first().click()
  await waitActive('echo one')
  const firstBack = await activeRows()
  const okFirst = firstBack.includes('echo one') && !firstBack.includes('echo two')
  console.log(`phase27 the first tab keeps its own screen ${okFirst ? 'PASS' : 'FAIL'}`)
  if (!okFirst) fails++

  await page.locator('.terminal-tab').nth(1).click()
  await waitActive('echo two')
  const secondBack = await activeRows()
  const okSecond = secondBack.includes('echo two') && !secondBack.includes('echo one')
  console.log(`phase27 the second tab keeps its own screen ${okSecond ? 'PASS' : 'FAIL'}`)
  if (!okSecond) fails++

  // Deleting the active terminal closes just its tab; its neighbour takes
  // over.
  await page.click('.terminal-action[aria-label="Delete Terminal"]')
  await page.waitForFunction(
    () => document.querySelectorAll('.terminal-tab').length === 1,
    { timeout: 8000 },
  )
  const afterDeleteTabs = await tabLabels()
  const afterDelete = await activeRows()
  const okDeleted =
    afterDeleteTabs.join() === '1' && afterDelete.includes('echo one')
  console.log(`phase27 the delete action closes the active tab ${JSON.stringify(afterDeleteTabs)} ${okDeleted ? 'PASS' : 'FAIL'}`)
  if (!okDeleted) fails++

  // Hide Panel and re-show: the socket and shell stay alive.
  await page.click('.terminal-action[aria-label="Hide Panel"]')
  await page.waitForSelector('.terminal-panel', { state: 'hidden', timeout: 8000 })
  await toggle.click()
  await page.waitForSelector('.terminal-panel', { state: 'visible', timeout: 8000 })
  const kept = await page.evaluate(
    () =>
      document
        .querySelector('.terminal-slot.active .xterm-rows')
        ?.textContent?.includes('echo one') ?? false,
  )
  console.log(`phase27 hiding preserves the shell ${kept ? 'PASS' : 'FAIL'}`)
  if (!kept) fails++

  // Drag the top edge up: the panel grows, and the height is stored.
  const handleBox = await page.locator('.terminal-resize-handle').boundingBox()
  await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y + handleBox.height / 2)
  await page.mouse.down()
  await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y - 90, { steps: 5 })
  await page.mouse.up()
  await page.waitForTimeout(250)
  const draggedPct = ((await panelHeight()) / (await paneHeight())) * 100
  const okDrag = draggedPct > pct + 5
  console.log(`phase27 dragging the top edge resizes ${draggedPct.toFixed(1)}% ${okDrag ? 'PASS' : 'FAIL'}`)
  if (!okDrag) fails++

  // Dragging the top edge to the pane's top maximizes; pulling it back
  // down leaves the state and follows the pointer again.
  const paneRect = await page.evaluate(
    () => document.querySelector('.pane-editor').getBoundingClientRect().toJSON(),
  )
  const dragTo = async (y) => {
    const handle = await page.locator('.terminal-resize-handle').boundingBox()
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2)
    await page.mouse.down()
    await page.mouse.move(handle.x + handle.width / 2, y, { steps: 6 })
    await page.mouse.up()
    await page.waitForTimeout(250)
  }

  await dragTo(paneRect.top - 5)
  const dragMaxPct = ((await panelHeight()) / (await paneHeight())) * 100
  const dragMaxRestore =
    (await page.locator('.terminal-action[aria-label="Restore Panel"]').count()) === 1
  const okDragMax = Math.abs(dragMaxPct - 100) <= 1 && dragMaxRestore
  console.log(`phase27 dragging to the top maximizes ${dragMaxPct.toFixed(1)}% ${okDragMax ? 'PASS' : 'FAIL'}`)
  if (!okDragMax) fails++

  await dragTo(paneRect.top + paneRect.height * 0.4)
  const dragBackPct = ((await panelHeight()) / (await paneHeight())) * 100
  const dragBackMax =
    (await page.locator('.terminal-action[aria-label="Maximize Panel"]').count()) === 1
  const okDragBack = dragBackPct > 33 && dragBackPct < 99 && dragBackMax
  console.log(`phase27 dragging back down restores ${dragBackPct.toFixed(1)}% ${okDragBack ? 'PASS' : 'FAIL'}`)
  if (!okDragBack) fails++

  // The xterm palette follows the app theme while the panel is open.
  // xterm paints the theme background onto the scrollable element inside
  // the viewport; the viewport itself must match, or the strip below the
  // last fitted row stays the package stylesheet's black.
  const xtermBg = () =>
    page.evaluate(() => ({
      scrollable: getComputedStyle(
        document.querySelector('.terminal-slot.active .xterm-scrollable-element'),
      ).backgroundColor,
      viewport: getComputedStyle(
        document.querySelector('.terminal-slot.active .xterm-viewport'),
      ).backgroundColor,
    }))
  const darkBg = await xtermBg()
  await page.click('.theme-toggle')
  await page.waitForTimeout(200)
  const lightBg = await xtermBg()
  const okTheme =
    darkBg.scrollable !== lightBg.scrollable &&
    lightBg.scrollable === 'rgb(255, 255, 255)' &&
    lightBg.viewport === lightBg.scrollable
  console.log(`phase27 the palette follows the theme ${JSON.stringify(darkBg)} -> ${JSON.stringify(lightBg)} ${okTheme ? 'PASS' : 'FAIL'}`)
  if (!okTheme) fails++
  await page.click('.theme-toggle') // leave the run in the theme it started in

  // Clearing the screen keeps the output: ED2 scrolls the erased viewport
  // into the scrollback, so a wheel-up reaches lines that were on screen.
  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('lines')
  await page.keyboard.press('Enter')
  await page.waitForFunction(
    () =>
      document
        .querySelector('.terminal-slot.active .xterm-rows')
        ?.textContent?.includes('scroll line 30'),
    { timeout: 8000 },
  )

  // The terminal's scrollbar is xterm's own DOM scrollbar, styled to match
  // the editor's: an 8px rounded --editor-border thumb.
  const scrollbar = await page.evaluate(() => {
    const bar = document.querySelector(
      '.terminal-slot.active .xterm-scrollable-element > .scrollbar.vertical',
    )
    const slider = bar?.querySelector('.slider')
    if (!bar || !slider) return null
    const probe = document.createElement('span')
    probe.style.color = 'var(--editor-border)'
    document.body.append(probe)
    const border = getComputedStyle(probe).color
    probe.remove()
    const style = getComputedStyle(slider)
    return {
      bar: getComputedStyle(bar).width,
      width: style.width,
      radius: style.borderRadius,
      background: style.backgroundColor,
      border,
    }
  })
  const okScrollbar =
    scrollbar !== null &&
    scrollbar.bar === '8px' &&
    scrollbar.width === '8px' &&
    scrollbar.radius === '4px' &&
    scrollbar.background === scrollbar.border
  console.log(`phase27 the scrollbar matches the editor ${JSON.stringify(scrollbar)} ${okScrollbar ? 'PASS' : 'FAIL'}`)
  if (!okScrollbar) fails++

  await page.keyboard.type('clear')
  await page.keyboard.press('Enter')
  await page.waitForFunction(
    () =>
      !(
        document.querySelector('.terminal-slot.active .xterm-rows')?.textContent ?? ''
      ).includes('scroll line'),
    { timeout: 8000 },
  )
  const clearBox = await page
    .locator('.terminal-slot.active .terminal-host')
    .boundingBox()
  await page.mouse.move(
    clearBox.x + clearBox.width / 2,
    clearBox.y + clearBox.height / 2,
  )
  await page.mouse.wheel(0, -1500)
  await page.waitForFunction(
    () =>
      (
        document.querySelector('.terminal-slot.active .xterm-rows')?.textContent ?? ''
      ).includes('scroll line'),
    { timeout: 8000 },
  )
  const scrolledBack = await page.evaluate(
    () =>
      (
        document.querySelector('.terminal-slot.active .xterm-rows')?.textContent ?? ''
      ).slice(0, 60),
  )
  const okScrollback = scrolledBack.includes('scroll line')
  console.log(`phase27 clearing keeps the scrollback ${JSON.stringify(scrolledBack)} ${okScrollback ? 'PASS' : 'FAIL'}`)
  if (!okScrollback) fails++

  // Reload: closed by default, the dragged height comes back on reopen.
  await page.reload()
  await page.waitForSelector('.terminal-toggle', { timeout: 15000 })
  const closed = await page.locator('.terminal-panel').isVisible().catch(() => false)
  console.log(`phase27 a reload starts with the panel closed ${closed ? 'FAIL' : 'PASS'}`)
  if (closed) fails++

  await page.click('.terminal-toggle')
  await page.waitForSelector('.terminal-panel', { state: 'visible', timeout: 8000 })
  // The panel is visible before the fresh component has connected and
  // focused its textarea; wait for the shell's first paint before typing.
  await waitActive('mock terminal ready')
  const reloadedTabs = await tabLabels()
  const restoredPct = ((await panelHeight()) / (await paneHeight())) * 100
  const okRestored =
    Math.abs(restoredPct - dragBackPct) <= 2 && reloadedTabs.join() === '1'
  console.log(`phase27 the dragged height persists and tabs reset ${restoredPct.toFixed(1)}% ${okRestored ? 'PASS' : 'FAIL'}`)
  if (!okRestored) fails++

  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('echo solo')
  await page.keyboard.press('Enter')
  await waitActive('echo solo')

  // With two terminals open, exiting one closes only its tab.
  await page.click('.terminal-action[aria-label="Add Terminal"]')
  await page.waitForFunction(
    () => document.querySelectorAll('.terminal-tab').length === 2,
    { timeout: 8000 },
  )
  await waitActive('mock terminal ready')
  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('exit')
  await page.keyboard.press('Enter')
  await page.waitForFunction(
    () => document.querySelectorAll('.terminal-tab').length === 1,
    { timeout: 8000 },
  )
  const panelStillOpen = await page.locator('.terminal-panel').isVisible()
  const loneTab = await tabLabels()
  const okOneExit = panelStillOpen && loneTab.join() === '1'
  console.log(`phase27 exiting one terminal closes only its tab ${JSON.stringify(loneTab)} ${okOneExit ? 'PASS' : 'FAIL'}`)
  if (!okOneExit) fails++

  // Exiting the last one closes the panel; reopening starts a fresh
  // session with a single tab.
  await waitActive('mock terminal ready')
  await page.locator('.terminal-slot.active .terminal-host').click()
  await page.keyboard.type('exit')
  await page.keyboard.press('Enter')
  await page.waitForSelector('.terminal-panel', { state: 'hidden', timeout: 8000 })
  const autoClosed = !(await page.locator('.terminal-panel').isVisible())
  console.log(`phase27 exiting the last shell closes the panel ${autoClosed ? 'PASS' : 'FAIL'}`)
  if (!autoClosed) fails++

  await page.click('.terminal-toggle')
  await page.waitForSelector('.terminal-panel', { state: 'visible', timeout: 8000 })
  await waitActive('mock terminal ready')
  const freshTabs = await tabLabels()
  const leftover = (await activeRows()).includes('echo solo')
  const okFresh = freshTabs.join() === '1' && !leftover
  console.log(`phase27 reopening after exit starts a fresh shell ${JSON.stringify(freshTabs)} ${okFresh ? 'PASS' : 'FAIL'}`)
  if (!okFresh) fails++
}

// --- Phase 28: editor scroll chrome while the terminal panel is open ---
{
  const scrollState = () =>
    page.evaluate(() => {
      const scroller = document.querySelector('.cm-scroller')
      return {
        scrollTop: scroller.scrollTop,
        maxScroll: scroller.scrollHeight - scroller.clientHeight,
        scrollbarWidth: getComputedStyle(scroller).scrollbarWidth,
      }
    })

  const layout = await page.evaluate(() => {
    const bar = document.querySelector('.editor-scrollbar')
    const panel = document.querySelector('.terminal-panel')
    const ruler = document.querySelector('.cm-scmRuler')
    if (!bar || !panel) return null
    const b = bar.getBoundingClientRect()
    const p = panel.getBoundingClientRect()
    const r = ruler?.getBoundingClientRect()
    const ticks = [...document.querySelectorAll('.cm-scmRuler .cm-scmTick')]
    const lastTick = ticks[ticks.length - 1]?.getBoundingClientRect()
    const firstTick = ticks[0]?.getBoundingClientRect()
    // A point on the bar between the change ticks (the ticks themselves
    // are pointer-interactive).
    const hit = document.elementFromPoint(
      b.left + b.width / 2,
      b.top + b.height * 0.45,
    )
    return {
      barBottom: Math.round(b.bottom),
      barHeight: Math.round(b.height),
      barLeft: Math.round(b.left * 10) / 10,
      barRight: Math.round(b.right * 10) / 10,
      panelTop: Math.round(p.top),
      rulerBottom: r ? Math.round(r.bottom) : 0,
      rulerHeight: r ? Math.round(r.height) : 0,
      rulerTop: r ? Math.round(r.top) : 0,
      rulerLeft: r ? Math.round(r.left * 10) / 10 : 0,
      rulerRight: r ? Math.round(r.right * 10) / 10 : 0,
      tickLeft: firstTick ? Math.round(firstTick.left * 10) / 10 : 0,
      tickRight: firstTick ? Math.round(firstTick.right * 10) / 10 : 0,
      lastTickBottom: lastTick ? Math.round(lastTick.bottom) : 0,
      hitBar: hit?.closest('.editor-scrollbar') !== null,
      nativeWidth: getComputedStyle(
        document.querySelector('.cm-scroller'),
      ).scrollbarWidth,
    }
  })
  const okLayout =
    layout !== null &&
    Math.abs(layout.barBottom - layout.panelTop) <= 1 &&
    Math.abs(layout.rulerBottom - layout.panelTop) <= 1 &&
    Math.abs(layout.rulerHeight - layout.barHeight) <= 1 &&
    Math.abs(layout.rulerLeft - layout.barLeft) <= 1 &&
    Math.abs(layout.rulerRight - layout.barRight) <= 1 &&
    Math.abs(
      (layout.tickLeft + layout.tickRight) / 2 -
        (layout.barLeft + layout.barRight) / 2,
    ) <= 1 &&
    layout.lastTickBottom > 0 &&
    layout.barHeight > 0 &&
    layout.hitBar &&
    layout.nativeWidth === 'none'
  console.log(`phase28 the scrollbar and ruler stop above the panel ${JSON.stringify(layout)} ${okLayout ? 'PASS' : 'FAIL'}`)
  if (!okLayout) fails++

  // Every line can reach the top, so the last one clears the panel.
  await page.evaluate(() => {
    const scroller = document.querySelector('.cm-scroller')
    scroller.scrollTop = scroller.scrollHeight
  })
  await page.waitForTimeout(300)
  const end = await page.evaluate(() => {
    const scroller = document.querySelector('.cm-scroller')
    const s = scroller.getBoundingClientRect()
    const panel = document.querySelector('.terminal-panel').getBoundingClientRect()
    const lines = [...document.querySelectorAll('.cm-line')]
    const last = lines[lines.length - 1]?.getBoundingClientRect()
    return {
      scrollTop: Math.round(scroller.scrollTop),
      maxScroll: Math.round(scroller.scrollHeight - scroller.clientHeight),
      scrollerTop: Math.round(s.top),
      panelTop: Math.round(panel.top),
      lastTop: last ? Math.round(last.top) : -1,
      lastBottom: last ? Math.round(last.bottom) : -1,
    }
  })
  const okEnd =
    Math.abs(end.scrollTop - end.maxScroll) <= 1 &&
    end.lastTop >= end.scrollerTop - 1 &&
    end.lastTop - end.scrollerTop < 20 &&
    end.lastBottom < end.panelTop
  console.log(`phase28 the last line scrolls above the panel ${JSON.stringify(end)} ${okEnd ? 'PASS' : 'FAIL'}`)
  if (!okEnd) fails++

  // The bar drives the scroller: drag the thumb down from the top.
  await page.evaluate(() => {
    document.querySelector('.cm-scroller').scrollTop = 0
  })
  await page.waitForTimeout(200)
  const thumb = await page.locator('.editor-scrollbar-thumb').boundingBox()
  await page.mouse.move(thumb.x + thumb.width / 2, thumb.y + thumb.height / 2)
  await page.mouse.down()
  await page.mouse.move(
    thumb.x + thumb.width / 2,
    thumb.y + thumb.height / 2 + 90,
    { steps: 5 },
  )
  await page.mouse.up()
  await page.waitForTimeout(200)
  const dragged = await scrollState()
  const okBarDrag = dragged.scrollTop > 0
  console.log(`phase28 dragging the overlay bar scrolls the editor ${JSON.stringify(dragged)} ${okBarDrag ? 'PASS' : 'FAIL'}`)
  if (!okBarDrag) fails++

  // A tick centers its change: the thumb's center lands on the tick and
  // the change sits in the middle of the visible editor.  No selection is
  // made — the gutter already marks it.
  await page.locator('.cm-line').first().click() // an empty cursor, so the selection check is meaningful
  await page.evaluate(() => {
    document.querySelector('.cm-scroller').scrollTop = 0
  })
  await page.waitForTimeout(200)
  const selectionBefore = await page.evaluate(
    () => document.querySelectorAll('.cm-selectionBackground').length,
  )
  const addTick = await page.locator('.cm-scmTick.add').boundingBox()
  await page.mouse.click(
    addTick.x + addTick.width / 2,
    addTick.y + addTick.height / 2,
  )
  await page.waitForTimeout(400)
  const centered = await page.evaluate(() => {
    const scroller = document.querySelector('.cm-scroller')
    const s = scroller.getBoundingClientRect()
    const panel = document.querySelector('.terminal-panel').getBoundingClientRect()
    const thumb = document
      .querySelector('.editor-scrollbar-thumb')
      .getBoundingClientRect()
    const tick = document.querySelector('.cm-scmTick.add').getBoundingClientRect()
    const line = [...document.querySelectorAll('.cm-line')].find((el) =>
      el.textContent?.includes('new line'),
    )
    const rect = line?.getBoundingClientRect()
    return {
      scrollTop: Math.round(scroller.scrollTop),
      visibleTop: Math.round(s.top),
      visibleBottom: Math.round(panel.top),
      thumbCenter: Math.round((thumb.top + thumb.bottom) / 2),
      tickCenter: Math.round((tick.top + tick.bottom) / 2),
      lineCenter: rect ? Math.round((rect.top + rect.bottom) / 2) : -1,
      selection: document.querySelectorAll('.cm-selectionBackground').length,
    }
  })
  const visibleMiddle = (centered.visibleTop + centered.visibleBottom) / 2
  const okCentered =
    centered.scrollTop > 0 &&
    Math.abs(centered.thumbCenter - centered.tickCenter) <= 2 &&
    Math.abs(centered.lineCenter - visibleMiddle) <= 3 &&
    // The click scrolls only: whatever selection the editor had stays put.
    centered.selection === selectionBefore
  console.log(`phase28 a tick centers its change on the thumb ${JSON.stringify(centered)} ${okCentered ? 'PASS' : 'FAIL'}`)
  if (!okCentered) fails++

  // Hiding the panel restores the native scrollbar — with the ruler still
  // on that scrollbar's column, not offset beside it.
  await page.click('.terminal-action[aria-label="Hide Panel"]')
  await page.waitForSelector('.terminal-panel', { state: 'hidden', timeout: 8000 })
  const restored = await page.evaluate(() => {
    const scroller = document.querySelector('.cm-scroller')
    const ruler = document.querySelector('.cm-scmRuler')
    const s = scroller.getBoundingClientRect()
    const r = ruler?.getBoundingClientRect()
    return {
      bar: document.querySelectorAll('.editor-scrollbar').length,
      width: getComputedStyle(scroller).scrollbarWidth,
      scrollerRight: Math.round(s.right),
      rulerRight: r ? Math.round(r.right) : 0,
    }
  })
  const okRestored =
    restored.bar === 0 &&
    restored.width !== 'none' &&
    Math.abs(restored.rulerRight - restored.scrollerRight) <= 1
  console.log(`phase28 hiding the panel restores the native scrollbar in the same column ${JSON.stringify(restored)} ${okRestored ? 'PASS' : 'FAIL'}`)
  if (!okRestored) fails++
}

// The browser connection is an open handle: without closing it the process
// outlives the last check and a run never returns.
await browser.close()
process.exit(fails ? 1 : 0)
