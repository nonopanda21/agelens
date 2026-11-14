(function () {
  'use strict';
  var b = document.getElementById('prep-open');
  if (!b) return;
  b.addEventListener('click', function () {
    var w = window.open('', 'agelens'), msg = document.getElementById('prep-msg');
    if (!w) { msg.textContent = '浏览器拦截了新窗口，请允许本页弹出窗口后重试。'; msg.className = 'msg bad'; return; }
    try { if (w.location.href === 'about:blank') w.location.href = b.getAttribute('data-url'); } catch (e) { /* already open */ }
    msg.textContent = '已打开 AgeLens 窗口。可以把它放在屏幕一侧，正式题目开始前不会显示任何题目材料。';
    msg.className = 'msg good';
    fetch(b.getAttribute('data-log'), { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_time: new Date().toISOString() }) }).catch(function () {});
  });
})();
