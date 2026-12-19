"use strict"

// Doji's control panel in a browser: the same sections and words as the one in the shell. Both read
// qml/i18n/en.json and qml/settings.json, and share qml/panel.js, which is `Panel` here too.
// Whatever Doji says goes in as text, never as HTML.

const words = {
  list: {},
  t(key) { return this.form(key, "other") },
  tn(key, count) { return this.form(key, count === 1 ? "one" : "other") },
  form(key, which) {
    const found = this.list[key]
    return found && typeof found === "object" ? found[which] : found || key
  },
}
const t = (key) => words.t(key)

// What Doji told us last.
const doji = { groups: [], settings: {}, setup: {}, runs: [], actions: [], automations: {}, skills: [], usage: {} }
// What it is doing.
const now = { state: "idle", task: "", progress: "", question: null, plan: null, answer: null, offline: false, locked: false }
// The rows that are open, by key.
const open = new Set()
const byId = (id) => document.getElementById(id)
let listening = false

// ---- Talking to Doji ----

function post(body) {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
}

async function call(path, body) {
  try {
    const response = await fetch(path, body && post(body))
    if (response.status === 401 && path !== "/v1/auth/session") {
      now.locked = true
      now.offline = false
      draw()
      return { ok: false, status: 401, summary: t("auth.required") }
    }
    const reply = await response.json()
    return { ...reply, ok: response.ok && reply.ok !== false, summary: String(reply.summary || reply.message || "") }
  } catch {
    return { ok: false, summary: t("error.offline") }
  }
}

// Something the user did: says how it went, and gets what it changed.
async function act(path, body, quiet = false) {
  const reply = await call(path, body)
  if (!reply.ok || !quiet) tell(reply.ok, reply.summary || (reply.ok ? "" : t("error.notDone")))
  if (!reply.ok) drawn.clear()   // a switch has moved already, so put it back
  await refresh()
  return reply
}

async function refresh() {
  const [settings, sessions, actions, automations, skills, usage] = await Promise.all(
    ["settings", "sessions", "actions", "automations", "skills", "usage"].map((name) => call("/v1/agent/" + name)))
  if (settings.ok) doji.settings = settings
  if (sessions.ok) doji.runs = (sessions.recentRuns || []).slice().reverse()
  if (actions.ok) doji.actions = actions.groups || []
  if (automations.ok) doji.automations = automations
  if (skills.ok) doji.skills = (skills.skills || []).slice().sort((a, b) => b.pinned - a.pinned || b.lastUsedAt - a.lastUsedAt)
  if (usage.ok) doji.usage = usage
  draw()
}

async function checkSetup() {
  doji.checking = true
  draw()
  const setup = await call("/v1/setup")
  doji.checking = false
  if (setup.ok) doji.setup = setup
  draw()
}

// The user uses the same plans, so ask them again. Takes a few seconds.
async function refreshPlans() {
  const usage = await call("/v1/agent/usage/refresh", {})
  if (usage.ok) doji.usage = usage
  draw()
}

async function refreshSettings() {
  const settings = await call("/v1/agent/settings")
  if (settings.ok !== false) doji.settings = settings
  draw()
}

async function save(patch) {
  const reply = await call("/v1/agent/settings", patch)
  if (reply.ok) {
    doji.settings = reply
    checkSetup()   // it may need something else now
  } else {
    tell(false, reply.summary || t("error.notDone"))
    drawn.clear()
    draw()
  }
}

// Several steps, or steps that can't be undone, come back as a plan to run or cancel.
async function ask(body, name) {
  const mine = { text: "" }   // where the answer goes, until a later request has its own
  now.plan = null
  now.answer = mine
  now.task = name
  draw()
  let tier = "", result = null
  try {
    const reader = (await fetch("/v1/agent/ask", post({ preview: true, ...body }))).body.pipeThrough(new TextDecoderStream()).getReader()
    let rest = ""
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      const lines = (rest + part.value).split("\n")
      rest = lines.pop()
      for (const line of lines.filter((one) => one.startsWith("data:"))) {
        const event = JSON.parse(line.slice(5))
        if (event.type === "start") tier = event.tier
        if (event.type === "done") result = event.result
        // Only a plain answer is worth reading while it comes in.
        if (event.type === "delta" && tier === "answer") {
          mine.text = event.text
          draw()
        }
      }
    }
  } catch { /* The connection is gone, so there is no result. */ }
  if (now.answer !== mine) return
  now.answer = null
  if (!result) {
    now.answer = { text: t("error.connection"), failed: true }
  } else if (result.status === "needs_confirmation" && result.plan) {
    openPlan(result.plan)
  } else if (result.status === "stopped" || result.status === "cancelled") {
    tell(true, result.summary)
  } else {
    now.answer = {
      text: result.summary, aside: result.note || "", failed: !result.ok, undo: result.undoable > 0 ? result.actionGroupId : "",
      moves: (result.suggestedActions || []).filter((move) => move.title && move.title !== "Undo").slice(0, 3),
    }
  }
  refresh()
}

function openPlan(plan) {
  now.plan = plan
  setTimeout(() => {
    if (now.plan !== plan) return
    now.plan = null
    tell(false, t("plan.expired"))
    draw()
  }, Math.max(1000, plan.expiresAt * 1000 - Date.now()))
}

function hear(event) {
  if (event.type === "snapshot" || event.type === "run_state") {
    const run = event.type === "snapshot" ? event.run || {} : event
    now.state = run.state || "idle"
    now.question = now.state === "asking" ? run.question : null
    if (run.prompt) now.task = run.prompt
    if (now.state === "idle" || now.state === "stopped") now.progress = ""
    draw()
  } else if (event.type === "thinking" || event.type === "status_label") {
    now.progress = Panel.plainLabel(event.label)
    draw()
  } else if (event.type === "settings" || event.type === "finish_run") {
    refresh()
  }
}

function listen() {
  if (listening || now.locked) return
  listening = true
  const events = new EventSource("/v1/cursor/events")
  events.onopen = () => {
    now.offline = false
    refresh()
  }
  events.onmessage = (message) => hear(JSON.parse(message.data))
  events.onerror = () => {
    if (now.locked) {
      events.close()
      listening = false
      return
    }
    now.offline = true
    draw()
    if (events.readyState === EventSource.CLOSED) {
      listening = false
      setTimeout(listen, 3000)   // else the browser tries again itself
    }
  }
}

let quietAgain
function tell(ok, text) {
  byId("said").className = ok ? "" : "failed"
  byId("said").textContent = text
  clearTimeout(quietAgain)
  quietAgain = setTimeout(() => { byId("said").textContent = "" }, 4000 + 60 * text.length)
}

// ---- Drawing ----

// The page in parts. `shows` is everything a part depends on: it is drawn again only when that is
// something else, so a refresh doesn't close a list that is open elsewhere.
const parts = []
const drawn = new Map()
function part(shows, make) { parts.push({ shows, make }) }

const minute = () => Math.floor(Date.now() / 60000)   // for "5 minutes ago"
const rows = (list, kind, id = "id") => (list || []).filter((one) => open.has(kind + one[id])).length && [...open]

let drawing = null, pressed = 0
function draw() {
  drawing ||= new Promise((done) => setTimeout(async () => {
    while (Date.now() - pressed < 1000) await new Promise((later) => setTimeout(later, 30))
    drawing = null
    for (const one of parts) {
      const shown = JSON.stringify(one.shows()) || ""
      if (drawn.get(one) === shown) continue
      drawn.set(one, shown)
      one.make()
    }
    done()
  }))
  return drawing
}

// Not between the press and the release of a button: the click would land on a button that is gone.
// The release can go missing, into the list of a select for one, so a press counts for a second at most.
for (const kind of ["pointerdown", "keydown"]) addEventListener(kind, () => { pressed = Date.now() }, true)
for (const kind of ["pointerup", "pointercancel", "keyup"]) addEventListener(kind, () => setTimeout(() => { pressed = 0 }), true)

// ---- Building blocks ----

// el("button.main", { onclick: run }, "Run")
function el(what, set = {}, ...inside) {
  const [tag, ...looks] = what.split(".")
  const node = document.createElement(tag)
  node.className = looks.join(" ")
  for (const [name, value] of Object.entries(set)) {
    if (value === undefined) continue
    if (name in node) node[name] = value
    else node.setAttribute(name, value)
  }
  node.append(...inside.flat(Infinity).filter(Boolean))
  return node
}

// New contents for `box`: what `make` returns. What had the keyboard keeps it: the same control, else its
// row, else the section. `make` may use nodes that are in the box already, so that is looked up first.
function put(box, make) {
  const had = box.contains(document.activeElement) ? document.activeElement.dataset.key || "" : null
  box.replaceChildren(...[make()].flat(Infinity).filter(Boolean))
  if (had === null) return
  const keyed = [...box.querySelectorAll("[data-key]")]
  const next = [had, had.split("/")[0]].map((key) => keyed.find((node) => node.dataset.key === key)).find(Boolean)
  ;(next || box.closest("section")?.querySelector("textarea, input, button"))?.focus()
}

function button(text, onclick, { key = text, look = "", label } = {}) {
  return el("button" + (look && "." + look), { type: "button", onclick, "data-key": key, "aria-label": label }, text)
}

// For what can't be undone: it asks once more on the same spot.
function sure(text, onclick, set) {
  let asking = 0
  const node = button(text, () => {
    clearTimeout(asking)
    if (node.textContent !== text) return onclick()
    node.textContent = t("button.sure")
    asking = setTimeout(() => { node.textContent = text }, 4000)
  }, set)
  return node
}

function copy(text, key) {
  const node = button(t("button.copy"), async () => {
    await navigator.clipboard.writeText(text)
    node.textContent = t("button.copied")
    setTimeout(() => { node.textContent = t("button.copy") }, 2000)
  }, { key })
  return node
}

function toggle(name, checked, onchange, key) {
  return el("input", { type: "checkbox", role: "switch", "aria-label": name, checked, "data-key": key, onchange: (event) => onchange(event.target.checked) })
}

function command(text, after) {
  return el("div.stack", {}, el("div.command", {}, el("code", {}, text), copy(text, "copy/" + text)), after && el("p.quiet", {}, after))
}

function setting(name, help, ...control) {
  return el("div.setting", {}, el("div.name", {}, el("div", {}, name), help && el("div.quiet", {}, help)), control)
}

// Something in a list: its name and one quiet line. A click shows the rest.
function item(key, title, detail, tools, rest) {
  const shown = open.has(key)
  return el("div.item", {},
    el("div.line", {},
      el("button.head", {
        type: "button", "data-key": key, "aria-expanded": String(shown),
        onclick: () => {
          if (shown) open.delete(key)
          else open.add(key)
          draw()
        },
      }, el("span.title", {}, title), detail && el("span.quiet", {}, detail)),
      tools),
    shown && el("div.rest", {}, rest()))
}

const details = (...parts) => parts.filter(Boolean).join("  ·  ")

function onEnter(go) {
  return (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return
    event.preventDefault()
    go()
  }
}

// ---- Doji at work, a question, a plan ----

function whatIsUp() {
  if (now.locked) {
    const input = el("input", { type: "password", placeholder: t("auth.placeholder"), "aria-label": t("auth.placeholder") })
    const unlock = async () => {
      const token = input.value.trim()
      if (!token) return
      const reply = await call("/v1/auth/session", { token })
      if (!reply.ok) {
        tell(false, reply.summary || t("auth.required"))
        return
      }
      input.value = ""
      now.locked = false
      drawn.clear()
      await refresh()
      arrive()
      listen()
    }
    input.onkeydown = onEnter(unlock)
    return el("div.card.stack", {},
      el("h2", {}, t("auth.title")),
      el("p.quiet", {}, t("auth.help")),
      el("div.beside", {}, input, button(t("auth.unlock"), unlock, { key: "unlock", look: "main" })))
  }
  if (now.offline) return el("div.card.failed", {}, t("error.offline"))
  if (now.question) {
    const { id, text, detail, yes } = now.question
    const answer = (said) => act("/v1/agent/answer", { id, yes: said }, true)
    // "Send" goes with "Cancel", a plain "Yes" with "No".
    return el("div.card.stack", {},
      el("h2", {}, text), detail && el("p.exact", {}, detail),
      el("div.tools", {}, button(yes || "Yes", () => answer(true), { key: "yes" }),
        button(t(!yes || yes === "Yes" ? "button.no" : "button.cancel"), () => answer(false), { key: "no", look: "main" })))
  }
  if (now.plan) {
    const { id, steps, prompt } = now.plan
    const oneWay = steps.some((step) => step.undoable === false)
    return el("div.card.stack", {},
      el("h2", {}, Panel.counted(words, "plan.title", steps.length)),
      el("ol", {}, steps.map((step) => el("li", {}, Panel.sentence(step.text) + (step.undoable === false ? `  (${t("plan.cantUndo")})` : "")))),
      el("div.tools", {},
        button(t("button.run"), () => ask({ planId: id }, prompt), { key: "run", look: oneWay ? "" : "main" }),
        button(t("button.cancel"), () => {
          now.plan = null
          act("/v1/agent/plans/cancel", { planId: id })
        }, { key: "cancel", look: oneWay ? "main" : "" })))
  }
  if (!["working", "waiting", "paused"].includes(now.state)) return null
  const paused = now.state === "paused"
  return el("div.card.ends", {},
    el("div", {}, el("div", {}, paused ? t("pill.paused") : now.state === "waiting" ? t("pill.waiting") : Panel.line(now.task) || t("pill.working")), !paused && now.progress && el("div.quiet", {}, now.progress)),
    el("div.tools", {}, paused && button(t("button.resume"), () => act("/v1/agent/resume", {}, true), { look: "main" }),
      button(t("button.stop"), () => act("/v1/agent/cancel", {}))))
}

// ---- Ask ----

function buildAsk(box) {
  const answer = el("div"), earlier = el("div.stack")
  const send = (prompt) => {
    if (!prompt.trim()) return
    field.value = ""
    ask({ prompt: prompt.trim() }, prompt.trim())
  }
  const field = el("textarea", {
    rows: 2, placeholder: t("field.placeholder"), "aria-label": t("field.name"),
    onkeydown: onEnter(() => send(field.value)),
  })
  const afresh = button(t("ask.newConversation"), () => act("/v1/agent/sessions/reset", {}), { look: "plain" })
  box.append(field, el("div.ends", {}, afresh, button(t("button.run"), () => send(field.value), { look: "main" })), answer, earlier)

  part(() => now.answer, () => {
    const { text, aside, failed, undo, moves = [] } = now.answer || {}
    put(answer, () => text && el("div.card.stack" + (failed ? ".failed" : ""), {}, el("p", {}, text), aside && el("p.quiet", {}, aside),
      (undo || moves.length > 0) && el("div.tools", {},
        undo && button(t("button.undo"), async () => {
          now.answer = null
          await act("/v1/agent/actions/undo", { groupId: undo })
        }),
        moves.map((move) => button(move.title, () => send(move.prompt))))))
  })
  part(() => [doji.runs, rows(doji.runs, "run", "timestamp"), minute()], () => {
    afresh.style.visibility = doji.runs.length ? "" : "hidden"   // "Run" keeps its place
    put(earlier, () => [doji.runs.length ? el("h2", {}, t("ask.earlier")) : el("p.quiet", {}, t("ask.none")),
      el("div", {}, doji.runs.map((run) => {
        const key = "run" + run.timestamp
        return item(key, Panel.line(run.prompt), details(Panel.ago(run.timestamp, words), Panel.line(run.summary)), null, () => [
          el("p", {}, run.summary || ""),
          el("div.tools", {}, button(t("ask.again"), () => send(run.prompt), { key: key + "/again" }), copy(run.summary || "", key + "/copy")),
        ])
      }))])
  })
}

// ---- Activity ----

function buildActivity(box) {
  const from = { skill: "activity.skill", automation: "activity.automation" }
  part(() => [doji.actions, rows(doji.actions, "group"), minute()], () => put(box, () => [
    doji.actions.length === 0 && el("p.quiet", {}, t("activity.none")),
    el("div", {}, doji.actions.map((group) => {
      const key = "group" + group.id
      return item(key, Panel.line(group.label),
        details(Panel.ago(group.startedAt, words), from[group.source] && t(from[group.source]), group.entries.map((entry) => entry.description).join(", ")),
        group.undoable > 0 && button(t("button.undo"), () => act("/v1/agent/actions/undo", { groupId: group.id }), { key: key + "/undo" }),
        () => group.entries.map((entry) => {
          const note = entry.undone ? t("activity.undone") : entry.undoError || (entry.reversible ? "" : entry.irreversibleReason || t("plan.cantUndo"))
          return el("p", {}, entry.description + (note ? `  (${note})` : ""))
        }))
    })),
    doji.actions.length > 0 && el("div", {}, sure(t("activity.clear"), () => act("/v1/agent/actions/clear", {}, true), { look: "plain" })),
  ]))
}

// ---- Automations ----

function buildAutomations(box) {
  const list = el("div.stack")
  const add = async () => {
    if (!field.value.trim()) return
    const reply = await act("/v1/agent/automations/create", { text: field.value.trim(), budget: agent.checked ? "allow_llm" : "local_only" })
    if (reply.ok) field.value = ""
  }
  const field = el("input", { type: "text", placeholder: t("automation.placeholder"), "aria-label": t("automation.name"), onkeydown: onEnter(() => add()) })
  const agent = toggle(t("automation.agent"), false, () => {}, "agent")
  box.append(el("div.beside", {}, field, button(t("automation.add"), add, { look: "main" })), setting(t("automation.agent"), t("automation.agentHelp"), agent), list)

  part(() => [doji.automations, rows(doji.automations.automations, "auto"), minute()], () => {
    const all = doji.automations.automations || []
    const change = (what, body) => act("/v1/agent/automations/" + what, body, true)
    put(list, () => [
      doji.automations.paused && el("strong", {}, t("automation.paused")),
      all.length === 0 && [
        el("p.quiet", {}, t("automation.none")),
        ["automation.exampleDay", "automation.exampleFile", "automation.exampleBack"].map((key) => el("div", {}, button(t(key), () => {
          field.value = t(key)
          field.focus()
        }))),
      ],
      el("div", {}, all.map((one) => {
        const key = "auto" + one.id
        return item(key, Panel.sentence(Panel.line(one.prompt)), Panel.sentence(one.triggerSummary),
          toggle(t("automation.on"), one.enabled, (enabled) => change("toggle", { id: one.id, enabled }), key + "/on"),
          () => [
            el("p", {}, !one.lastRunAt ? t("automation.never")
              : Panel.fill(t(one.lastOk === false ? "automation.failed" : "automation.last"), Panel.ago(one.lastRunAt, words), one.lastResult || "")),
            setting(t("automation.agent"), "", toggle(t("automation.agent"), one.budget === "allow_llm",
              (allowed) => act("/v1/agent/automations/agent", { id: one.id, allowed }), key + "/agent")),
            el("div.tools", {},
              button(t("automation.runNow"), () => act("/v1/agent/automations/run", { id: one.id }), { key: key + "/run" }),
              sure(t("button.delete"), () => act("/v1/agent/automations/delete", { id: one.id }), { key: key + "/delete" })),
          ])
      })),
      all.length > 0 && el("div", {}, button(t(doji.automations.paused ? "automation.resume" : "automation.pause"), () => change("pause", {}), { key: "pause", look: "plain" })),
    ])
  })
}

// ---- Skills ----

// The words that start a skill, and its steps.
function skillEditor(trigger, steps, saved, cancelled) {
  const say = el("input", { type: "text", value: trigger, "aria-label": t("skill.say"), "data-key": "say" })
  const doing = el("textarea", { rows: 3, value: steps.join("\n"), placeholder: t("skill.doExample"), "aria-label": t("skill.do"), "data-key": "do" })
  return el("div.stack", {}, el("div", {}, t("skill.say")), say, el("div", {}, t("skill.do")), doing, el("div.tools", {},
    button(t("button.save"), () => saved(say.value.trim(), doing.value.split("\n").map((line) => line.trim()).filter(Boolean)), { look: "main" }),
    button(t("button.cancel"), cancelled)))
}

function buildSkills(box) {
  const editors = new Map()   // open editors stay the same nodes, so a refresh never takes the words away
  const tools = el("div.tools"), top = el("div.stack"), list = el("div.stack")
  let held = [], importing = false
  const close = (id) => {
    editors.delete(id)
    draw()
  }
  const edit = async (id, trigger, steps, path) => {
    editors.set(id, skillEditor(trigger, steps, async (said, done) => {
      const reply = await act("/v1/agent/skills/" + path, { id, trigger: said, steps: done })
      if (reply.ok) close(id)
    }, () => close(id)))
    await draw()
    editors.get(id).querySelector("input").focus()
  }
  const bringIn = async (allowRisky) => {
    const reply = await act("/v1/agent/skills/import", { path: file.value.trim(), allowRisky })
    held = reply.held || []
    if (reply.ok && held.length === 0) importing = false
    draw()
  }
  const file = el("input", { type: "text", placeholder: t("skill.filePlaceholder"), "aria-label": t("skill.file"), "data-key": "file", onkeydown: onEnter(() => bringIn(false)) })
  box.append(tools, top, list)

  part(() => [doji.skills.length > 0, editors.has(""), importing, held], () => {
    put(tools, () => [
      button(t("skill.new"), () => editors.has("") ? close("") : edit("", "", [], "create"), { look: editors.has("") ? "main" : "" }),
      button(t("skill.import"), async () => {
        importing = !importing
        await draw()
        if (importing) file.focus()
      }, { look: importing ? "main" : "" }),
      doji.skills.length > 0 && button(t("skill.export"), () => act("/v1/agent/skills/export", {})),
    ])
    put(top, () => [editors.get(""), importing && [
      el("div.beside", {}, file, button(t("skill.import"), () => bringIn(false), { key: "bring" })),
      held.length > 0 && [
        el("strong", {}, t("skill.held")),
        held.map((skill) => el("div", {}, skill.trigger, el("ol", {}, skill.steps.map((step) => el("li", {}, step))))),
        el("div", {}, button(t("skill.importHeld"), () => bringIn(true))),
      ],
    ]])
  })
  part(() => [doji.skills, rows(doji.skills, "skill"), [...editors.keys()]], () => {
    put(list, () => [doji.skills.length === 0 && el("p.quiet", {}, t("skill.none")), el("div", {}, doji.skills.map((skill) => {
      const key = "skill" + skill.id
      const update = (change) => act("/v1/agent/skills/update", { id: skill.id, ...change })
      return item(key, Panel.skillName(skill), details(skill.pinned ? t("skill.pinned") : !skill.used && t("skill.unused"), skill.does.join(", ")),
        button(t("button.run"), () => runSkill(skill.id), { key: key + "/run" }),
        () => editors.get(skill.id) || [
          el("ol", {}, skill.does.map((step) => el("li", {}, step))),
          skill.hitCount > 0 && el("p.quiet", {}, Panel.counted(words, "skill.used", skill.hitCount)),
          !skill.used && el("p.quiet", {}, t("skill.whyUnused")),
          el("div.tools", {},
            button(t("button.edit"), () => edit(skill.id, skill.examplePrompt, skill.steps, "update"), { key: key + "/edit" }),
            button(t(skill.pinned ? "skill.unpin" : "skill.pin"), () => update({ pinned: !skill.pinned }), { key: key + "/pin" }),
            sure(t("button.delete"), () => act("/v1/agent/skills/delete", { id: skill.id }), { key: key + "/delete" })),
        ])
    }))])
  })
}

async function runSkill(id) {
  const reply = await call("/v1/agent/skills/run", { id, preview: true })
  if (reply.status === "needs_confirmation" && reply.plan) openPlan(reply.plan)
  else tell(reply.ok, reply.summary)
  refresh()
}

// ---- Settings ----

function buildSettings(box) {
  const setup = el("div.stack"), controls = el("div.stack"), usage = el("div.stack"), connections = el("div.stack")
  const fields = new Map()   // like the editors: the same nodes as long as the page is open
  let span = "week"
  box.append(setup, controls, usage, connections)

  const textField = (row) => {
    const saved = () => String(doji.settings[row.key] || "")
    if (!fields.has(row.key)) {
      const leave = () => field.value.trim() !== saved() && save(Panel.change(row, field.value.trim()))
      const field = el("input", {
        type: "text", "aria-label": t(row.name), placeholder: row.placeholder ? t(row.placeholder) : "", "data-key": row.key,
        onblur: () => field.isConnected && leave(), onkeydown: onEnter(leave),
      })
      fields.set(row.key, field)
    }
    const field = fields.get(row.key)
    if (document.activeElement !== field) field.value = saved()
    return field
  }

  const choice = (name, options, value, picked, key, asList = options.length > 3) => asList
    ? el("select", { "aria-label": name, "data-key": key, onchange: (event) => picked(options[event.target.selectedIndex].value) },
        options.map((one) => el("option", { selected: one.value === value }, one.label)))
    : el("div.choices", { role: "radiogroup", "aria-label": name }, options.map((one) => el("label", {},
        el("input", { type: "radio", name: key, checked: one.value === value, "data-key": key + "/" + one.value, onchange: () => picked(one.value) }), one.label)))

  const languages = (row) => {
    const options = doji.settings.languageNames || [], picked = doji.settings.sttStatus?.languages || []
    return el("details.pick", { open: open.has(row.key), ontoggle: (event) => event.target.open ? open.add(row.key) : open.delete(row.key) },
      el("summary", { "data-key": row.key, "aria-label": t(row.name) },
        options.filter((one) => picked.includes(one.value)).map((one) => one.label).join(", ") || t(row.placeholder)),
      el("div", {}, options.map((one) => el("label", {},
        el("input", {
          type: "checkbox", checked: picked.includes(one.value), "data-key": row.key + "/" + one.value,
          onchange: (event) => save(Panel.change(row, event.target.checked ? [...picked, one.value] : picked.filter((code) => code !== one.value))),
        }), one.label))))
  }

  const control = (row) => {
    if (row.kind === "text") return textField(row)
    if (row.kind === "switch") return toggle(t(row.name), doji.settings[row.key] === true, (on) => save(Panel.change(row, on)), row.key)
    if (row.kind === "languages") return languages(row)
    return [
      row.kind === "voice" && button(t("voice.hear"), async () => {
        const reply = await call("/v1/voice/test", {})
        if (!reply.ok) tell(false, reply.summary)
      }),
      choice(t(row.name), Panel.optionsFor(row, doji.settings, words), Panel.valueOf(row, doji.settings), (value) => save(Panel.change(row, value)), row.key,
        ["voice", "model"].includes(row.kind) || row.options === "apps" || undefined),
    ]
  }

  part(() => [doji.setup, doji.checking], () => {
    put(setup, () => [
      el("div.ends", {}, el("h2", {}, t("settings.setup")), button(t(doji.checking ? "setup.checking" : "setup.again"), checkSetup, { key: "again", look: "plain" })),
      el("p", {}, doji.setup.summary || t("setup.checking")),
      Panel.missing(doji.setup).map((check) => [el("p", {}, `${check.name}: ${check.detail}`), check.fix && command(check.fix, check.then)]),
    ])
  })
  part(() => [doji.settings, doji.setup], () => {
    put(controls, () => doji.groups.map((group) => [
      el("h2", {}, t(group.title)),
      group.rows.filter((row) => Panel.shown(row, doji.settings)).map((row) => setting(t(row.name), Panel.help(row, doji.setup, words), control(row))),
    ]))
  })
  part(() => [doji.usage, span, minute()], () => {
    const agents = Panel.usage(doji.usage, span)
    put(usage, () => [
      el("h2", {}, t("settings.usage")),
      Panel.plans(doji.usage, words).map((plan) => el("div", {},
        el("div.ends", {}, plan.name, el("span.quiet", {}, details(plan.used, plan.resets))),
        // Everything that is used, and over it in the full color what Doji used of it.
        el("div.meter" + (plan.part >= 0.9 ? ".high" : ""), {},
          el("progress", { max: 1, value: plan.part, "aria-label": plan.name }), el("progress", { max: 1, value: plan.doji, "aria-hidden": "true" })))),
      choice(t("settings.usage"), [["today", "usage.today"], ["week", "usage.sevenDays"], ["month", "usage.thirtyDays"], ["all", "usage.allTime"]].map(([value, key]) => ({ value, label: t(key) })),
        span, (value) => {
          span = value
          draw()
        }, "span", false),
      agents.map((agent) => el("div.ends", {}, agent.label,
        el("span", {}, details(Panel.counted(words, "usage.runs", agent.runs), Panel.fill(t("usage.tokens"), agent.tokens), agent.dollars)))),
      el("p.quiet", {}, t(agents.length ? "usage.note" : "usage.none")),
      el("div", {}, sure(t("usage.reset"), () => act("/v1/agent/usage/reset", {}, true), { look: "plain" })),
    ])
  })
  part(() => doji.setup.mcp, () => {
    put(connections, () => [el("h2", {}, t("settings.connections")), el("p", {}, t("connection.mcp")), doji.setup.mcp && command(doji.setup.mcp)])
  })
}

// ---- The page ----

function arrive() {
  const here = location.hash.slice(1) in Panel.SECTIONS ? location.hash.slice(1) : "ask"
  byId("names").hidden = now.locked
  for (const id of Object.keys(Panel.SECTIONS)) byId("section-" + id).hidden = now.locked || id !== here
  for (const link of byId("names").children) {
    if (link.hash === "#" + here) link.setAttribute("aria-current", "page")
    else link.removeAttribute("aria-current")
  }
  scrollTo(0, 0)
  if (!now.locked && here === "settings") {
    checkSetup()
    refreshSettings()   // other apps may be open now
    refreshPlans()
  }
}

async function start() {
  [words.list, doji.groups] = await Promise.all(["words", "settings"].map(async (name) => (await fetch(`/assets/${name}.json`)).json()))
  byId("names").setAttribute("aria-label", t("panel.sections"))
  byId("names").append(...Object.entries(Panel.SECTIONS).map(([id, key]) => el("a", { href: "#" + id }, t(key))))
  part(() => now, () => {
    document.body.className = now.state === "working" || now.state === "paused" ? now.state : ""
    byId("names").hidden = now.locked
    if (now.locked) {
      for (const id of Object.keys(Panel.SECTIONS)) byId("section-" + id).hidden = true
    }
    put(byId("now"), whatIsUp)
  })
  buildAsk(byId("section-ask"))
  buildActivity(byId("section-activity"))
  buildAutomations(byId("section-automations"))
  buildSkills(byId("section-skills"))
  buildSettings(byId("section-settings"))
  await refresh()
  addEventListener("hashchange", arrive)
  arrive()
  if (!now.locked) {
    byId("section-ask").querySelector("textarea").focus()
    listen()
  }
  setInterval(draw, 60000)   // "just now" becomes "1 minute ago"
}

start()
