(() => {
  const P = window.DOJI_DOCS
  const A = P.author
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
  const inline = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
  const slugify = (s) => s.toLowerCase().replace(/[’']/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
  const site = A.label || A.url.replace(/^https?:\/\//, '')
  const V = window.VISUALS || {}
  const store = {
    get: (k) => { try { return localStorage.getItem(k) } catch (e) { return null } },
    set: (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v) } catch (e) {} },
  }

  const arr = (x) => (x == null ? [] : Array.isArray(x) ? x : [x])
  document.addEventListener('scroll', (e) => {
    const t = e.target
    if (t.classList && t.classList.contains('fig-scroll')) t.parentElement.classList.add('scrolled')
  }, true)

  const checklist = (title, items, key, big) => `
    <div class="checklist${big ? ' big' : ''}" data-key="${esc(key)}">
      <div class="checklist-head"><h3>${esc(title)}</h3><span class="count" aria-live="polite"></span></div>
      <ul>${items.map((t, i) => `<li><label><input type="checkbox" data-i="${i}"><span class="box" aria-hidden="true"></span><span>${inline(t)}</span></label></li>`).join('')}</ul>
    </div>`

  const wire = (root) => {
    root.querySelectorAll('.checklist').forEach((list) => {
      const boxes = [...list.querySelectorAll('input')]
      const sync = () => { list.querySelector('.count').textContent = `${boxes.filter((b) => b.checked).length} of ${boxes.length} done` }
      boxes.forEach((b) => {
        const k = `doji-check:${list.dataset.key}:${b.dataset.i}`
        b.checked = store.get(k) === '1'
        b.addEventListener('change', () => { store.set(k, b.checked ? '1' : null); sync() })
      })
      sync()
    })

    root.querySelectorAll('.template').forEach((t) => {
      const btn = t.querySelector('.copy'), text = t.querySelector('pre').textContent
      btn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(text)
          btn.textContent = 'Copied'
        } catch (e) {
          const r = document.createRange()
          r.selectNodeContents(t.querySelector('pre'))
          const sel = getSelection()
          sel.removeAllRanges()
          sel.addRange(r)
          btn.textContent = 'Selected'
        }
        setTimeout(() => { btn.textContent = 'Copy' }, 1800)
      })
    })
  }

  document.querySelectorAll('[data-title]').forEach((el) => { el.textContent = P.title })
  document.querySelectorAll('[data-year]').forEach((el) => { el.textContent = new Date().getFullYear() })
  document.querySelectorAll('[data-author-name]').forEach((el) => { el.textContent = A.name })
  document.querySelectorAll('[data-author-link]').forEach((el) => { el.href = A.url; el.textContent = A.name })
  document.querySelectorAll('[data-author-site]').forEach((el) => { el.href = A.url; el.textContent = site })
  document.querySelectorAll('[data-cover]').forEach((el) => { el.innerHTML = inline(P.cover || '') })

  // 3D book tilt on home page
  const stage = document.getElementById('book')
  if (stage && !(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) {
    const book = stage.querySelector('.book')
    stage.addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch') return
      const r = stage.getBoundingClientRect()
      const dx = (e.clientX - r.left) / r.width - 0.5
      const dy = (e.clientY - r.top) / r.height - 0.5
      book.style.setProperty('--ry', `${(7 + dx * 16).toFixed(1)}deg`)
      book.style.setProperty('--rx', `${(4 + dy * 5).toFixed(1)}deg`)
      book.style.setProperty('--lift', '-12px')
      stage.style.setProperty('--gx', `${(50 + dx * 30).toFixed(1)}%`)
      stage.style.setProperty('--gy', `${(50 + dy * 30).toFixed(1)}%`)
      stage.classList.add('touched')
    })
  }

  const REPLY_ICONS = {
    book: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 5.2C8.4 3.9 6 3.5 3 3.8v11.4c3-.3 5.4.1 7 1.4 1.6-1.3 4-1.7 7-1.4V3.8c-3-.3-5.4.1-7 1.4zM10 5.2v11.4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
    slides: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><rect x="2" y="3.5" width="16" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8.5 6.8v4.4l3.8-2.2z" fill="currentColor"/><path d="M7 17.5h6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
    arch: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><rect x="3" y="3" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="12" y="3" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="7.5" y="12" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M5.5 8v2h9V8M10 10v2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
  }

  // iMessage-style welcome thread on home page
  const thanks = document.getElementById('thanks')
  if (thanks && P.thanks) {
    const msgs = P.thanks.messages
    const replies = P.thanks.replies || []
    thanks.setAttribute('role', 'group')
    thanks.setAttribute('aria-label', `Message from ${A.name}`)
    thanks.innerHTML = `
      <p class="imsg-name">${esc(A.name)}</p>
      <div class="imsg-group">
        <a class="imsg-avatar" href="${esc(A.url)}" target="_blank" rel="noopener" aria-label="${esc(A.name)}"><img src="${esc(A.photo)}" alt="" width="52" height="52"></a>
        <div class="imsg-bubbles">${msgs.map((m, k) => `<p class="b in${k === msgs.length - 1 ? ' tail' : ''}">${inline(m)}</p>`).join('')}</div>
      </div>
      ${replies.length ? `<div class="imsg-replies" role="group" aria-label="Choose a chapter">${replies.map((r, k) => `<a class="b out${k === replies.length - 1 ? ' tail' : ''}" href="${esc(r.href)}">${REPLY_ICONS[r.icon] || ''}${esc(r.text)}</a>`).join('')}<p class="imsg-hint"><svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true"><path d="M8.2 9.5V4.2a1.3 1.3 0 0 1 2.6 0v4.6l3.6.6a1.9 1.9 0 0 1 1.6 2.2l-.6 3.6a2.4 2.4 0 0 1-2.4 2H10a2.4 2.4 0 0 1-1.9-.9l-3-3.8a1.2 1.2 0 0 1 1.8-1.6l1.3 1.3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M5.6 4.6a3.9 3.9 0 0 1 7.8 0" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity=".55"/></svg>Pick a starting point</p></div>` : ''}`
  }

  const B = {
    fig: (f) => V[f.visual] ? `<figure class="fig"><div class="fig-scroll">${V[f.visual]()}</div><p class="fig-hint" aria-hidden="true">Swipe to see the rest</p>${f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : ''}</figure>` : '',
    steps: (title, items, start = 0) => `<div class="steps">${title ? `<h3>${esc(title)}</h3>` : ''}<ol style="counter-reset: step ${start}">${items.map((x) => `<li><b>${inline(x.t)}</b><span>${inline(x.d)}</span></li>`).join('')}</ol></div>`,
    timeline: (t) => `<ol class="timeline${t.length === 4 ? ' cols-2' : ''}">${t.map((x) => `<li><h3>${esc(x.when)}</h3><ul>${x.items.map((i) => `<li>${inline(i)}</li>`).join('')}</ul></li>`).join('')}</ol>`,
    compare: (cmp) => `<div class="compare">${[cmp.left, cmp.right].map((x, k) => `<div class="${k ? 'alt' : ''}"><h3>${esc(x.label)}</h3><ul>${x.items.map((t) => `<li>${inline(t)}</li>`).join('')}</ul></div>`).join('')}</div>`,
    list: (title, items) => `<div class="rows"><h3>${esc(title)}</h3><ul>${items.map((t) => `<li>${inline(t)}</li>`).join('')}</ul></div>`,
    links: (l) => `<div class="links"><h3>${esc(l.title || 'Related docs')}</h3><ul>${l.items.map((x) => `<li><a href="${esc(x.url)}"${x.url.startsWith('http') ? ' target="_blank" rel="noopener"' : ''}><b>${esc(x.name)}</b><span>${inline(x.d)}</span><small>${esc(x.url.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, ''))}</small></a></li>`).join('')}</ul></div>`,
    evidence: (ev, items = ev.items) => `<div class="evidence"><div class="evidence-head"><h3>${esc(ev.title || 'Measured numbers')}</h3>${ev.note ? `<p>${inline(ev.note)}</p>` : ''}</div><ul>${items.map((x) => `<li><b class="ev-stat">${esc(x.stat)}</b><span>${inline(x.text)}</span>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.source)}</a>` : `<small style="margin-top:auto;padding-top:6px;font-size:13px;color:var(--ink-2)">${esc(x.source)}</small>`}</li>`).join('')}</ul></div>`,
    template: (t) => `<div class="template"><div class="template-head"><h3>${esc(t.title)}</h3><button type="button" class="copy">Copy</button></div><pre>${String(t.text).split('\n').map((l) => `<span class="tl">${esc(l).replace(/(\S)( {2,})(?=\S)/g, '$1<span class="tg">$2</span>')}</span>`).join('\n')}</pre></div>`,
  }

  const ckey = (c, s, k) => `${c.slug}:${slugify(s.title)}${k ? `:${k}` : ''}`
  const chunk = (list, n) => { const out = []; for (let k = 0; k < list.length; k += n) out.push(list.slice(k, k + n)); return out }

  const slidesFor = (ci) => {
    const c = P.chapters[ci], out = []
    const kick = (t) => `<p class="slide-kick">${esc(t)}</p>`
    out.push({ kind: 'cover', html: `<p class="slide-kick">Chapter ${ci + 1}</p><h1>${esc(c.title)}</h1><p class="slide-lede">${esc(c.summary)}</p><ol class="slide-toc">${c.sections.map((s) => `<li>${esc(s.title)}</li>`).join('')}</ol>` })
    c.sections.forEach((s, si) => {
      const body = s.body || []
      const parts = body.length > 3 ? [body.slice(0, 2), body.slice(2)] : [body]
      parts.forEach((ps, k) => out.push({ kind: 'intro', html: `${kick(`${c.title} · ${si + 1} of ${c.sections.length}`)}<h2>${esc(s.title)}</h2>${ps.map((p) => `<p>${inline(p)}</p>`).join('')}`, cont: k > 0 }))
      const sub = kick(s.title)
      ;(s.figures || []).forEach((f) => out.push({ kind: 'figure', html: sub + B.fig(f) }))
      arr(s.steps).forEach((st) => chunk(st.items, 3).forEach((items, k) => out.push({ kind: 'block', html: sub + B.steps(st.title, items, k * 3) })))
      if (s.timeline) out.push({ kind: 'block', html: sub + B.timeline(s.timeline) })
      if (s.compare) out.push({ kind: 'block', html: sub + B.compare(s.compare) })
      arr(s.list).forEach((l) => chunk(l.items, 6).forEach((items) => out.push({ kind: 'block', html: sub + B.list(l.title, items) })))
      arr(s.checklist).forEach((cl, k) => out.push({ kind: 'block', html: sub + checklist(cl.title, cl.items, ckey(c, s, k)) }))
      arr(s.template).forEach((t) => out.push({ kind: 'block', html: sub + B.template(t) }))
      if (s.evidence) chunk(s.evidence.items, 4).forEach((items) => out.push({ kind: 'block', html: sub + B.evidence(s.evidence, items) }))
      if (s.links) out.push({ kind: 'block', html: sub + B.links(s.links) })
      if (s.takeaway) out.push({ kind: 'takeaway', html: `${sub}<blockquote>${inline(s.takeaway)}</blockquote>` })
    })
    if (c.actions) out.push({ kind: 'block', html: checklist('Do this next', c.actions, `${c.slug}:actions`, true) })
    const nx = P.chapters[ci + 1]
    out.push({ kind: 'end', html: nx
      ? `<p class="slide-kick">End of chapter ${ci + 1}</p><h2>Up next: ${esc(nx.title)}</h2><p class="slide-lede">${esc(nx.summary)}</p><div class="slide-actions"><a class="btn fill" href="chapter.html?c=${nx.slug}&present=1">Next chapter</a><button type="button" class="btn line" data-close>Back to reading</button></div>`
      : `<p class="slide-kick">That’s the handbook</p><h2>Ready to run Doji.</h2><p class="slide-lede">Start in a scratch window and keep Escape twice within reach.</p><div class="slide-actions"><a class="btn fill" href="index.html">Back to cover</a><button type="button" class="btn line" data-close>Back to reading</button></div>` })
    return out
  }

  const present = (ci, startAt = 0) => {
    const c = P.chapters[ci], slides = slidesFor(ci), nx = P.chapters[ci + 1]
    const opener = document.activeElement
    const deck = document.createElement('div')
    deck.className = 'deck'
    deck.setAttribute('role', 'dialog')
    deck.setAttribute('aria-modal', 'true')
    deck.setAttribute('aria-label', `Slideshow: ${c.title}`)
    deck.tabIndex = -1
    deck.innerHTML = `
      <div class="deck-bar">
        <b>${ci + 1}. ${esc(c.title)}</b>
        <span class="deck-count" aria-live="polite"></span>
        <button type="button" class="deck-btn" data-full aria-label="Full screen" title="Full screen (F)"><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M3 8V3h5M12 3h5v5M17 12v5h-5M8 17H3v-5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
        <button type="button" class="deck-btn" data-close aria-label="Close slideshow" title="Close (Esc)"><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
      </div>
      <div class="deck-stage">${slides.map((s, k) => `<section class="slide slide-${s.kind}" aria-roledescription="slide" aria-label="${k + 1} of ${slides.length}" hidden><div class="slide-in">${s.html}</div></section>`).join('')}</div>
      <button type="button" class="deck-nav prev" aria-label="Previous slide"><svg viewBox="0 0 20 20" width="22" height="22" aria-hidden="true"><path d="M12.5 4L6.5 10l6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      <button type="button" class="deck-nav next" aria-label="Next slide"><svg viewBox="0 0 20 20" width="22" height="22" aria-hidden="true"><path d="M7.5 4l6 6l-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      <div class="deck-progress"><i></i></div>
      <p class="deck-hint">Use ← → to move, Esc to exit</p>`
    document.body.appendChild(deck)
    document.documentElement.classList.add('presenting')
    wire(deck)
    const els = [...deck.querySelectorAll('.slide')]
    let at = -1
    const setUrl = (k) => {
      const u = new URL(location.href)
      if (k == null) { u.searchParams.delete('present'); u.searchParams.delete('s') } else { u.searchParams.set('present', '1'); u.searchParams.set('s', String(k + 1)) }
      history.replaceState(null, '', u)
    }
    const go = (k, dir) => {
      if (k >= els.length) { if (nx) location.href = `chapter.html?c=${nx.slug}&present=1`; return }
      k = Math.max(0, k)
      if (k === at) return
      if (at >= 0) els[at].hidden = true
      const el = els[k]
      el.hidden = false
      el.classList.remove('from-left', 'from-right')
      void el.offsetWidth
      if (dir) el.classList.add(dir > 0 ? 'from-right' : 'from-left')
      el.scrollTop = 0
      at = k
      deck.querySelector('.deck-count').textContent = `${k + 1} / ${els.length}`
      deck.querySelector('.deck-progress i').style.width = `${((k + 1) / els.length) * 100}%`
      deck.querySelector('.deck-nav.prev').disabled = k === 0
      deck.querySelector('.deck-nav.next').disabled = k === els.length - 1 && !nx
      setUrl(k)
    }
    const close = () => {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
      document.removeEventListener('keydown', onKey)
      deck.remove()
      document.documentElement.classList.remove('presenting')
      setUrl(null)
      if (opener && opener.focus) opener.focus()
    }
    const full = () => {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
      else if (deck.requestFullscreen) deck.requestFullscreen().catch(() => {})
    }
    const typing = (t) => t && (t.closest('input, textarea, select') || t.isContentEditable)
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === 'Escape' && !document.fullscreenElement) { e.preventDefault(); close(); return }
      if (typing(e.target)) return
      if (['ArrowRight', 'PageDown', ' ', 'Enter'].includes(e.key) && !(e.key === 'Enter' && e.target.closest('button, a'))) { e.preventDefault(); go(at + 1, 1) }
      else if (['ArrowLeft', 'PageUp'].includes(e.key)) { e.preventDefault(); go(at - 1, -1) }
      else if (e.key === 'Home') { e.preventDefault(); go(0, -1) }
      else if (e.key === 'End') { e.preventDefault(); go(els.length - 1, 1) }
      else if (e.key === 'f' || e.key === 'F') { e.preventDefault(); full() }
    }
    document.addEventListener('keydown', onKey)
    deck.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', close))
    deck.querySelector('[data-full]').addEventListener('click', full)
    if (!deck.requestFullscreen) deck.querySelector('[data-full]').hidden = true
    deck.querySelector('.deck-nav.prev').addEventListener('click', () => go(at - 1, -1))
    deck.querySelector('.deck-nav.next').addEventListener('click', () => go(at + 1, 1))
    let sx = null, sy = 0
    deck.addEventListener('touchstart', (e) => { if (typing(e.target) || e.target.closest('.fig-scroll')) { sx = null; return } sx = e.touches[0].clientX; sy = e.touches[0].clientY }, { passive: true })
    deck.addEventListener('touchend', (e) => {
      if (sx == null) return
      const dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) go(at + (dx < 0 ? 1 : -1), dx < 0 ? 1 : -1)
      sx = null
    })
    go(Math.min(Math.max(0, startAt), els.length - 1))
    deck.focus()
  }

  const page = document.getElementById('chapter')
  if (page) {
    const slug = new URLSearchParams(location.search).get('c')
    const i = Math.max(0, P.chapters.findIndex((c) => c.slug === slug))
    const c = P.chapters[i]
    const prev = P.chapters[i - 1], next = P.chapters[i + 1]
    document.title = `${c.title} | ${P.title}`
    document.getElementById('sub-title').textContent = c.title
    const pick = document.getElementById('pick')
    pick.innerHTML = P.chapters.map((x, j) => `<option value="${x.slug}" ${j === i ? 'selected' : ''}>${j + 1}. ${esc(x.title)}</option>`).join('')
    pick.addEventListener('change', () => { location.href = `chapter.html?c=${pick.value}` })

    document.getElementById('side').innerHTML = `
      <nav aria-label="Chapters">
        <p class="side-head">Chapters</p>
        <ol class="side-list">
          ${P.chapters.map((x, j) => `
            <li>
              <a class="side-ch" href="chapter.html?c=${x.slug}" ${j === i ? 'aria-current="page"' : ''}><span>${j + 1}</span>${esc(x.title)}</a>
              ${j === i ? `<ul class="side-secs">${x.sections.map((s) => `<li><a href="#${slugify(s.title)}">${esc(s.title)}</a></li>`).join('')}${x.actions ? '<li><a href="#do-this-next">Do this next</a></li>' : ''}</ul>` : ''}
            </li>`).join('')}
        </ol>
        <a class="side-author" href="${esc(A.url)}" target="_blank" rel="noopener"><img src="${esc(A.photo)}" alt="" width="32" height="32"><span><span><b>${esc(A.name)}</b></span><small>${esc(site)}</small></span></a>
      </nav>`

    page.innerHTML = `
      <header class="ch-hero">
        <div class="num" aria-hidden="true">Chapter ${i + 1}</div>
        <h1><span class="visually-hidden">Chapter ${i + 1}: </span>${esc(c.title)}</h1>
        <p>${esc(c.summary)}</p>
        <button type="button" class="present-btn" data-present><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><rect x="2" y="3.5" width="16" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8.5 6.8v4.4l3.8-2.2z" fill="currentColor"/><path d="M7 17.5h6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>Present as slides</button>
        <ul class="toc">${c.sections.map((s) => `<li><a href="#${slugify(s.title)}">${esc(s.title)}</a></li>`).join('')}</ul>
      </header>
      ${c.sections.map((s) => `
        <section class="tip reveal" id="${slugify(s.title)}">
          <h2>${esc(s.title)}</h2>
          ${(s.body || []).map((p) => `<p>${inline(p)}</p>`).join('')}
          ${(s.figures || []).map(B.fig).join('')}
          ${arr(s.steps).map((st) => B.steps(st.title, st.items)).join('')}
          ${s.timeline ? B.timeline(s.timeline) : ''}
          ${s.compare ? B.compare(s.compare) : ''}
          ${arr(s.list).map((l) => B.list(l.title, l.items)).join('')}
          ${arr(s.checklist).map((cl, k) => checklist(cl.title, cl.items, ckey(c, s, k))).join('')}
          ${arr(s.template).map(B.template).join('')}
          ${s.evidence ? B.evidence(s.evidence) : ''}
          ${s.links ? B.links(s.links) : ''}
          ${s.takeaway ? `<p class="takeaway">${inline(s.takeaway)}</p>` : ''}
        </section>`).join('')}
      ${c.actions ? `<section class="do-next reveal" id="do-this-next">${checklist('Do this next', c.actions, `${c.slug}:actions`, true)}</section>` : ''}
      <nav class="pager" aria-label="Previous and next chapter">
        ${prev ? `<a class="prev" href="chapter.html?c=${prev.slug}"><span>Previous</span><b>${esc(prev.title)}</b></a>` : ''}
        ${next ? `<a class="next" href="chapter.html?c=${next.slug}"><span>Next</span><b>${esc(next.title)}</b></a>` : `<a class="next" href="index.html"><span>End of handbook</span><b>Back to cover</b></a>`}
      </nav>`

    wire(page)

    document.querySelectorAll('[data-present]').forEach((b) => b.addEventListener('click', () => present(i, 0)))
    const qp = new URLSearchParams(location.search)
    if (qp.get('present') === '1') present(i, (parseInt(qp.get('s'), 10) || 1) - 1)

    const toggle = document.getElementById('side-toggle')
    const root = document.documentElement
    const sync = () => {
      const off = root.classList.contains('side-off')
      const label = off ? 'Show sidebar' : 'Hide sidebar'
      toggle.setAttribute('aria-expanded', String(!off))
      toggle.setAttribute('aria-label', label)
      toggle.title = label
    }
    toggle.addEventListener('click', () => {
      const off = root.classList.toggle('side-off')
      try { localStorage.setItem('doji-docs-side', off ? 'off' : 'on') } catch (e) {}
      sync()
    })
    sync()

    if ('IntersectionObserver' in window) {
      const links = new Map([...document.querySelectorAll('.side-secs a')].map((a) => [a.hash.slice(1), a]))
      const seen = new Set()
      const spy = new IntersectionObserver((es) => {
        es.forEach((e) => e.isIntersecting ? seen.add(e.target.id) : seen.delete(e.target.id))
        const first = [...page.querySelectorAll('.tip, .do-next')].find((t) => seen.has(t.id))
        if (first) links.forEach((a, id) => a.classList.toggle('on', id === first.id))
      }, { rootMargin: '-80px 0px -55% 0px' })
      page.querySelectorAll('.tip, .do-next').forEach((t) => spy.observe(t))
    }
  }

  const io = 'IntersectionObserver' in window ? new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target) } }), { rootMargin: '0px 0px -8% 0px' }) : null
  document.querySelectorAll('.reveal').forEach((el) => io ? io.observe(el) : el.classList.add('in'))
})()
