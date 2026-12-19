.pragma library

// What Doji's two control panels share: the shell's (QML) and the web page's, which gets this file
// without its first line. `words` has t(key) and tn(key, count). Times are in seconds since 1970.

// The sections in their order, and what they are called.
var SECTIONS = { ask: "panel.ask", activity: "panel.activity", automations: "panel.automations", skills: "panel.skills", settings: "panel.settings" }

function fill(text, first, second) {
  return String(text).replace("%1", function() { return first }).replace("%2", function() { return second })
}

// A request can have several lines; a list shows it on one.
function line(text) {
  return String(text || "").replace(/\s+/g, " ").trim()
}

function sentence(text) {
  return String(text || "").charAt(0).toUpperCase() + String(text || "").slice(1)
}

function counted(words, key, count) {
  return fill(words.tn(key, count), count)
}

// "Step 3: Reading the page..." -> "Reading the page"
function plainLabel(label) {
  return String(label || "").replace(/^step \d+(\/\d+)?: */i, "").replace(/[.…]+$/, "").trim()
}

// ---- Settings (settings.json) ----

function shown(row, settings) {
  if (row.kind === "model" && !agents(settings).length) return false
  for (var key in row.when || {}) {
    var now = key === "canTalk" ? !!(settings.sttStatus && settings.sttStatus.ready)
      : key === "canSpeak" ? !!(settings.ttsStatus && settings.ttsStatus.ready) : settings[key]
    if (row.when[key].indexOf(now) < 0) return false
  }
  return true
}

function valueOf(row, settings) {
  if (row.kind === "model") return model(row, settings)
  return row.kind === "voice" ? voice(settings) : settings[row.key]
}

// Which agent and which of its models does one kind of work: two settings, but one choice, "claude/opus".
// "claude/" is Claude's default and "" leaves it to the other rows.
var WORK = { codingAgentModel: "codingAgent", quickModel: "quickAgent", screenModel: "screenAgent" }

function model(row, settings) {
  if (row.key === "screenModel" && settings.screenEngine === "fast") {
    return agents(settings).some(function(a) { return a.value === "codex" }) ? "codex/" + settings.fastModel : ""
  }
  var agent = settings[WORK[row.key]]
  return agent ? agent + "/" + (settings[row.key] || "") : ""
}

// The models of every agent on this computer, and the saved one if it is in no list: the user wrote that down themselves.
function models(row, settings, words) {
  var onScreen = row.key === "screenModel", saved = model(row, settings), there = agents(settings), found = []
  if (onScreen) found.push({ value: "", label: words.t("agent.bySize") })
  if (row.key === "quickModel") found.push({ value: "", label: words.t("agent.same") })
  // For the screen Codex goes first. It is always a model there: the conversation that stays open needs to know which.
  if (onScreen) there = there.filter(function(a) { return a.value === "codex" }).concat(there.filter(function(a) { return a.value !== "codex" }))
  there.forEach(function(a) {
    if (!onScreen || a.value !== "codex") found.push({ value: a.value + "/", label: fill(words.t("agent.itsDefault"), a.label) })
    ;((settings.models || {})[a.value] || []).forEach(function(m) { found.push({ value: a.value + "/" + m.value, label: a.label + ": " + m.label }) })
    if (saved.indexOf(a.value + "/") === 0 && !found.some(function(o) { return o.value === saved })) {
      found.push({ value: saved, label: a.label + ": " + saved.slice(a.value.length + 1) })
    }
  })
  return found
}

// [{ value, label }], values with the type the daemon wants.
function optionsFor(row, settings, words) {
  if (row.kind === "voice") return voices(settings, words)
  if (row.kind === "model") return models(row, settings, words)
  if (row.options === "apps") {
    return [{ value: "", label: words.t("safety.everything") }].concat((settings.openApps || []).map(function(a) {
      return { value: a.value, label: fill(words.t("safety.only"), a.label) }
    }))
  }
  return row.options.map(function(o) { return { value: o[0], label: words.t(o[1]) } })
}

// The name of the one app the agent sees in private mode, or "".
function onlyApp(settings) {
  if (!settings.privateApp) return ""
  var app = (settings.openApps || []).filter(function(a) { return a.value === settings.privateApp })[0]
  return app ? app.label : settings.privateApp
}

function agents(settings) {
  return (settings.detectedCodingAgents || []).filter(function(a) { return a.available }).map(function(a) { return { value: a.id, label: a.name } })
}

// The line under its name: what it needs first, if its check in the setup fails.
function help(row, setup, words) {
  var need = row.check ? missing(setup).filter(function(c) { return c.id === row.check })[0] : null
  if (need) return need.detail + (need.fix ? " " + fill(words.t("setup.run"), need.fix) : "")
  return row.help ? words.t(row.help) : ""
}

// What has to be saved when the user picks `value`.
function change(row, value) {
  var patch = {}
  if (row.kind === "voice") {
    var parts = String(value).split("/")
    patch.ttsEngine = parts[0]
    patch.ttsVoice = parts.slice(1).join("/") || "auto"
  } else if (row.kind === "model") {
    var at = value.indexOf("/"), agent = value.slice(0, Math.max(at, 0)), name = value.slice(at + 1)
    if (row.key === "screenModel") patch.screenEngine = agent === "codex" ? "fast" : "agent"
    if (patch.screenEngine === "fast") patch.fastModel = name
    else {
      patch[WORK[row.key]] = agent
      patch[row.key] = name
    }
  } else {
    patch[row.key] = value
    if (row.key === "backend") patch.apiEnabled = value === "api"
  }
  return patch
}

// The engine and its voice are two settings, but one choice: "piper/en_US-amy-medium".
function voice(settings) {
  var engine = settings.ttsEngine || "auto", name = settings.ttsVoice || "auto"
  return name === "auto" ? engine : engine + "/" + name
}

function voices(settings, words) {
  var have = settings.ttsStatus || {}
  var list = [{ value: "auto", label: words.t("voice.automatic") }]
  function add(engine, names) {
    (names || []).forEach(function(name) { list.push({ value: engine + "/" + name, label: voiceName(name) }) })
  }
  if (have.piper) add("piper", have.piperVoices)
  if (have.kokoro) add("kokoro", have.kokoroVoices)
  if (have.system) {
    list.push({ value: "system", label: words.t("voice.mac") })
    add("system", have.systemVoices)
  }
  if (have.espeakNg) list.push({ value: "espeak-ng", label: words.t("voice.robot") })
  var now = voice(settings)
  if (!list.some(function(o) { return o.value === now })) list.push({ value: now, label: voiceName(now.split("/").pop()) })
  return list
}

// "en_US-amy-medium" -> "Amy (en_US)", "af_heart" -> "Heart"
function voiceName(name) {
  var piper = /^([a-z]{2,3}_[A-Z]{2})-(.+?)(-(x_low|low|medium|high))?$/.exec(String(name))
  var plain = piper ? piper[2] : String(name).replace(/^[a-z]{2}_/, "")
  return sentence(plain.replace(/_/g, " ")) + (piper ? " (" + piper[1] + ")" : "")
}

// ---- Setup ----

// What needs the user: first what Doji can't work without.
function missing(setup) {
  var checks = (setup && setup.checks || []).filter(function(c) { return !c.ok })
  return checks.filter(function(c) { return c.needed }).concat(checks.filter(function(c) { return !c.needed }))
}

// ---- Time ----

function seconds(time) {
  return typeof time === "number" ? time : Date.parse(time) / 1000
}

function ago(time, words) {
  var gone = Date.now() / 1000 - seconds(time)
  if (!(gone >= 60)) return words.t("time.now")
  if (gone < 3600) return counted(words, "time.minutesAgo", Math.floor(gone / 60))
  if (gone < 86400) return counted(words, "time.hoursAgo", Math.floor(gone / 3600))
  return counted(words, "time.daysAgo", Math.floor(gone / 86400))
}

function resets(time, words) {
  var left = seconds(time) - Date.now() / 1000
  if (left < 3600) return counted(words, "usage.resetsMinutes", Math.max(1, Math.ceil(left / 60)))
  if (left < 86400) return counted(words, "usage.resetsHours", Math.round(left / 3600))
  return counted(words, "usage.resetsDays", Math.round(left / 86400))
}

// ---- Usage ----

function tokens(count) {
  var sizes = [[1e9, "B"], [1e6, "M"], [1e3, "K"]]
  for (var i = 0; i < sizes.length; i++) {
    if (count >= sizes[i][0]) {
      var amount = count / sizes[i][0]
      return (amount >= 100 ? Math.round(amount) : Math.round(amount * 10) / 10) + sizes[i][1]
    }
  }
  return String(count || 0)
}

function dollars(amount) {
  return "$" + Number(amount || 0).toFixed(2)
}

// The agents that did something in this time: { label, runs, tokens, dollars }.
function usage(data, span) {
  return (data.agents || []).filter(function(a) { return a[span] && a[span].runs > 0 }).map(function(a) {
    return { label: a.label, runs: a[span].runs, tokens: tokens(a[span].totalTokens), dollars: a[span].costUSD > 0 ? dollars(a[span].costUSD) : "" }
  })
}

// How much of each plan is used up: { name, part (0 to 1), doji (its part of the plan, never more than `part`),
// used ("77% used, 27% by Doji"), resets }.
function plans(data, words) {
  var names = { five_hour: "usage.fiveHours", seven_day: "usage.week" }
  var list = []
  ;(data.agents || []).forEach(function(agent) {
    var windows = ((data.limits || {})[agent.id] || {}).windows || {}
    for (var key in names) {
      var one = windows[key]
      if (!one || typeof one.utilization !== "number") continue
      var over = one.resetsAt && seconds(one.resetsAt) <= Date.now() / 1000   // a new window has started since
      var part = over ? 0 : Math.max(0, Math.min(1, one.utilization))
      var doji = Math.max(0, Math.min(part, one.dojiUtilization || 0))
      list.push({
        name: fill(words.t(names[key]), agent.label), part: part, doji: doji, used: usedBy(Math.round(part * 100), Math.round(doji * 100), words),
        resets: one.resetsAt && !over ? resets(one.resetsAt, words) : ""
      })
    }
  })
  return list
}

function usedBy(all, doji, words) {
  if (!all) return fill(words.t("usage.used"), all)
  return fill(words.t(doji ? "usage.usedByDoji" : "usage.usedLittleByDoji"), all, doji)
}

// ---- Skills ----

// "open {arg0}" -> "open …"
function skillName(skill) {
  return String(skill.templatePattern || skill.examplePrompt || "").replace(/\{\w+\}/g, "…")
}
