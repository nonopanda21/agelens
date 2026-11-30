/* Trial page: timing, copy, open AgeLens, answer and issue submission.
   Timing starts when both texts are on screen and stops at the Yes/No click.
   Switching windows does not pause it. A reload keeps the original start. */
(function () {
  'use strict';
  var D = JSON.parse(document.getElementById('trial-data').textContent);
  var base = D.api_base;
  var KEY = 'agelens-lab-pending-' + D.token + '-' + D.trial_order;
  var t0 = null;            // performance.now() when shown on this page load (monotonic)
  var startedEpoch = null;  // wall-clock ms of the first showing (kept across reloads by the server)
  var resumed = false;      // true when this page load is after the trial had already started
  var offlineSeen = !navigator.onLine;
  var locked = false;

  function pad(n, l) { n = String(Math.abs(n)); while (n.length < (l || 2)) n = '0' + n; return n; }
  function iso(ms) {
    var d = new Date(ms), off = -d.getTimezoneOffset();
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' +
      pad(d.getMinutes()) + ':' + pad(d.getSeconds()) + '.' + pad(d.getMilliseconds(), 3) +
      (off >= 0 ? '+' : '-') + pad(Math.floor(Math.abs(off) / 60)) + ':' + pad(Math.abs(off) % 60);
  }
  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'x' + Date.now().toString(36) + Math.random().toString(36).slice(2);
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function $(id) { return document.getElementById(id); }
  function say(id, text, bad) { var el = $(id); if (!el) return; el.textContent = text; el.className = 'msg' + (bad ? ' bad' : ' good'); }

  function post(path, body) {
    return fetch(base + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
      body: JSON.stringify(body), keepalive: true
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, j: j }; });
    });
  }
  function logEvent(ev, detail) {
    return post('/event', { trial_order: D.trial_order, event: ev, client_time: iso(Date.now()), detail: detail || null })
      .catch(function () { /* offline: the flag travels with the answer instead */ });
  }

  // ---------------------------------------------------------------- start
  function lock() {
    locked = true;
    Array.prototype.forEach.call(document.querySelectorAll('.answer, #ai-ambiguous, #report'), function (b) { b.disabled = true; });
  }

  async function startCall(nowMs) {
    for (var attempt = 0; attempt < 5; attempt++) {
      try {
        var r = await post('/start', { trial_order: D.trial_order, client_epoch_ms: nowMs, client_iso: iso(nowMs) });
        if (r.status === 409 && r.j.next) { location.replace(r.j.next); return; }
        if (r.j.ok) {
          if (r.j.resumed) { resumed = true; startedEpoch = r.j.started_epoch_ms; }
          return;
        }
      } catch (e) { /* retry */ }
      await sleep(1000 * (attempt + 1));
    }
    // never recorded: the answer will carry the start time and be flagged start_not_recorded
  }

  function markShown() {
    var pending = localStorage.getItem(KEY);
    if (pending) {   // clicked before a reload but the server never confirmed: resend the same submission
      lock();
      var p = JSON.parse(pending);
      p.body.retries = (p.body.retries || 0) + 1;
      say('save-msg', '正在保存上一次的提交…');
      send(p.kind, p.body);
      return;
    }
    t0 = performance.now();
    var now = Date.now();
    if (D.started_epoch_ms) { resumed = true; startedEpoch = D.started_epoch_ms; }
    else { startedEpoch = now; }
    startCall(now).then(function () { if (D.ai_embedded) runAI(); });
  }

  // ---------------------------------------------------------------- embedded AgeLens (website version)
  var aiReady = !D.ai_embedded;   // answers stay locked on an embedded-AI trial until the analysis is on screen
  var HEAD_ZH = { explicit: '广告明确写了什么', exceptions: '有哪些例外', relates: '与这位求职者的关系',
                  cannot: '目前无法确定的', ask: '可以进一步询问的' };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;   // AgeLens output is shown as text only, never as markup
    return e;
  }

  function renderAI(out) {
    var box = $('ai-out');
    box.textContent = '';
    if (out.summary && out.summary.length) {
      var s = el('div', 'ai-sum');
      s.appendChild(el('h3', null, '简要'));
      out.summary.forEach(function (line) { s.appendChild(el('p', null, line)); });
      box.appendChild(s);
    }
    (out.sections || []).forEach(function (sec) {
      if (!sec.items || !sec.items.length) return;
      var d = el('div', 'ai-sec');
      d.appendChild(el('h3', null, HEAD_ZH[sec.key] || sec.title || ''));
      var ul = el('ul');
      sec.items.forEach(function (it) { ul.appendChild(el('li', null, it)); });
      d.appendChild(ul);
      box.appendChild(d);
    });
    if (out.note) box.appendChild(el('p', 'hint', out.note));
    box.hidden = false;
  }

  function unlockAnswers() {
    aiReady = true;
    $('ai-panel').setAttribute('aria-busy', 'false');
    if (locked) return;
    Array.prototype.forEach.call(document.querySelectorAll('.answer'), function (b) { b.disabled = false; });
  }

  var aiRunning = false;
  async function runAI() {
    if (aiRunning) return;
    aiRunning = true;
    $('ai-fail').hidden = true;
    say('ai-status', 'AgeLens 正在分析，通常需要 10–30 秒。计时没有暂停，可以先阅读材料。');
    for (var attempt = 0; attempt < 80; attempt++) {
      var r = null;
      try { r = await post('/ai', { trial_order: D.trial_order }); } catch (e) { r = null; }
      if (r && r.j && r.j.ok) {
        renderAI(r.j.output || {});
        var after = Math.round(elapsed().sec * 1000) / 1000;
        say('ai-status', r.j.cached ? '已显示本题之前得到的分析。' : 'AgeLens 已完成分析（用时 ' + r.j.latency_seconds + ' 秒）。');
        logEvent('ai_shown', String(after));
        unlockAnswers();
        aiRunning = false;
        return;
      }
      if (r && r.j && r.j.pending) { await sleep(3000); continue; }          // another request for this trial is running
      if (r && r.status === 409) { await sleep(1000); continue; }           // start not recorded yet
      if (r && r.status >= 400 && r.status !== 502) break;
      if (r && r.status === 502) {
        say('ai-status', 'AgeLens 这次没有返回结果：' + (r.j.error || '未知原因') + '。可以重新分析，或记录为“AI 没有输出”。', true);
        logEvent('ai_shown', 'error');
        $('ai-fail').hidden = false;
        aiRunning = false;
        return;
      }
      await sleep(2000);                                                    // network trouble: try again
    }
    say('ai-status', '暂时无法连接 AgeLens。可以重新分析，或记录为“AI 没有输出”。', true);
    $('ai-fail').hidden = false;
    aiRunning = false;
  }

  if (D.ai_embedded) {
    $('ai-retry').addEventListener('click', function () { runAI(); });
    $('ai-giveup').addEventListener('click', function () {
      if (locked || t0 === null) return;
      finish('issue', { issue_type: 'ai_no_output', note: 'AgeLens 分析失败后由测试者跳过' });
    });
  }

  function whenVisibleAndPainted(fn) {
    var go = function () {
      requestAnimationFrame(function () { requestAnimationFrame(fn); });
    };
    var ready = (document.fonts && document.fonts.ready) ? document.fonts.ready : Promise.resolve();
    ready.then(function () {
      if (!document.hidden) { go(); return; }
      var h = function () { if (!document.hidden) { document.removeEventListener('visibilitychange', h); go(); } };
      document.addEventListener('visibilitychange', h);
    });
  }

  function elapsed() {
    var now = Date.now();
    if (resumed) return { sec: (now - startedEpoch) / 1000, method: 'wallclock_after_reload', end: now };
    return { sec: (performance.now() - t0) / 1000, method: 'monotonic', end: now };
  }

  // ---------------------------------------------------------------- submit
  async function send(kind, body) {
    var attempt = 0;
    for (;;) {
      try {
        var r = await post('/' + kind, body);
        if (r.j && r.j.ok) { localStorage.removeItem(KEY); location.replace(r.j.next); return; }
        if (r.status >= 400 && r.status < 500) {
          localStorage.removeItem(KEY);
          say('save-msg', '保存被拒绝（' + r.status + '）。请联系主持人，不要重复点击。', true);
          return;
        }
      } catch (e) { /* network: retry */ }
      attempt++;
      body.retries = (body.retries || 0) + 1;
      localStorage.setItem(KEY, JSON.stringify({ kind: kind, body: body }));
      say('save-msg', '本机服务暂时无响应，正在重试保存（第 ' + attempt + ' 次）。请不要关闭页面。', true);
      await sleep(Math.min(1000 * attempt, 5000));
    }
  }

  function finish(kind, extra) {
    if (locked || t0 === null) return;
    lock();
    var e = elapsed();
    var body = {
      trial_order: D.trial_order, submit_id: uuid(),
      answered_iso: iso(e.end), end_epoch_ms: e.end, duration_seconds: Math.round(e.sec * 1000) / 1000,
      timing_method: e.method, started_epoch_ms: startedEpoch, started_iso: iso(startedEpoch),
      reloaded: resumed, offline_seen: offlineSeen, retries: 0
    };
    for (var k in extra) body[k] = extra[k];
    localStorage.setItem(KEY, JSON.stringify({ kind: kind, body: body }));
    say('save-msg', '正在保存…');
    send(kind, body);
  }

  Array.prototype.forEach.call(document.querySelectorAll('.answer'), function (b) {
    b.addEventListener('click', function () {
      if (locked || t0 === null || !aiReady) return;
      var q = Number(b.getAttribute('data-q'));
      logEvent('answer_click', 'qualify=' + q);
      finish('answer', { qualify: q, ai_declared: !!D.ai });
    });
  });

  // ---------------------------------------------------------------- AI tools
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }
  var COPY_TEXT = {
    cv: function () { return D.cv_text; },
    ad: function () { return D.ad_text; },
    all: function () { return '【CV】\n' + D.cv_text + '\n\n【招聘广告】\n' + D.ad_text; }
  };
  var COPY_NAME = { cv: 'CV', ad: '广告', all: '本题全部材料（CV + 广告）' };
  Array.prototype.forEach.call(document.querySelectorAll('[data-copy]'), function (b) {
    b.addEventListener('click', async function () {
      var which = b.getAttribute('data-copy'), text = COPY_TEXT[which](), ok = false;
      try { await navigator.clipboard.writeText(text); ok = true; } catch (e) { ok = fallbackCopy(text); }
      if (ok) { say('copy-msg', '已复制' + COPY_NAME[which] + '，共 ' + text.length + ' 个字符。可以粘贴到 AgeLens。'); logEvent('copy_' + which); }
      else { say('copy-msg', '复制失败，请手动选中文字复制，或报告问题。', true); logEvent('copy_failed', which); }
    });
  });

  var openBtn = $('open-ai');
  if (openBtn) openBtn.addEventListener('click', function () {
    var w = window.open('', 'agelens');   // reuse the window opened earlier, if any
    if (!w) {
      say('copy-msg', '浏览器拦截了新窗口。请允许弹出窗口，或手动打开：' + D.ai_url, true);
      logEvent('open_ai_blocked');
      return;
    }
    var reused = true;
    try { if (w.location.href === 'about:blank') { w.location.href = D.ai_url; reused = false; } }
    catch (e) { /* already showing AgeLens (another site): reuse it as it is */ }
    try { w.focus(); } catch (e) { /* ignore */ }
    logEvent('open_ai', reused ? 'reused window' : 'new window');
    say('copy-msg', '已打开 AgeLens 窗口。本页计时不会暂停；完成后回到本页作答。');
  });

  var amb = $('ai-ambiguous');
  if (amb) amb.addEventListener('click', function () {
    if (locked || t0 === null) return;
    if (window.confirm('确认 AgeLens 没有给出明确的“匹配 / 不匹配”判断？\n本题将记录为“AI 未给出明确判断”，不作答，直接进入下一题。')) {
      finish('issue', { issue_type: 'ai_ambiguous', note: null });
    }
  });

  // ---------------------------------------------------------------- issue dialog
  var dlg = $('issue-dlg');
  $('report').addEventListener('click', function () { if (!locked && t0 !== null) dlg.showModal(); });
  $('issue-cancel').addEventListener('click', function () { dlg.close(); });
  $('issue-form').addEventListener('submit', function (ev) {
    var picked = document.querySelector('input[name="issue"]:checked');
    if (!picked) { ev.preventDefault(); return; }
    finish('issue', { issue_type: picked.value, note: $('issue-note').value || null });
  });

  // ---------------------------------------------------------------- environment events (logged, never pause timing)
  document.addEventListener('visibilitychange', function () { logEvent(document.hidden ? 'page_hidden' : 'page_visible'); });
  window.addEventListener('blur', function () { logEvent('window_blur'); });
  window.addEventListener('focus', function () { logEvent('window_focus'); });
  window.addEventListener('offline', function () { offlineSeen = true; logEvent('offline'); });
  window.addEventListener('online', function () { logEvent('online'); });

  whenVisibleAndPainted(markShown);
})();
