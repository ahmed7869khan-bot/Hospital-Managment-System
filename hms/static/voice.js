/* Voice dictation for staff text boxes (switched on by the admin in Settings).
   Uses the browser's own speech recognition (Chrome / Edge): the audio is processed by Google / Microsoft online.
   Adds a microphone button to every text box on the page; click to start, click again to stop. */
(function () {
  var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  var cfg = document.getElementById('voice-config');
  if (!Rec || !cfg) return;
  var langs = [['en-IN', 'English'], ['hi-IN', 'हिंदी'], ['ur-IN', 'اردو']];
  var current = null;
  function stop() { if (current) { current.rec.stop(); } }
  function attach(box) {
    if (box.dataset.voice || box.disabled || box.readOnly || box.dataset.nodictate !== undefined) return;
    box.dataset.voice = '1';
    var wrap = document.createElement('span');
    wrap.style.cssText = 'display:inline-flex;gap:4px;align-items:center;margin:4px 0;';
    var btn = document.createElement('button');
    btn.type = 'button'; btn.className = 'btn small sec'; btn.textContent = '🎤 Dictate'; btn.title = 'Speak instead of typing';
    var sel = document.createElement('select');
    sel.style.cssText = 'width:auto;padding:3px 6px;font-size:12px;';
    langs.forEach(function (l) { var o = document.createElement('option'); o.value = l[0]; o.textContent = l[1]; sel.appendChild(o); });
    sel.value = localStorage.getItem('hms-voice-lang') || cfg.dataset.lang || 'en-IN';
    sel.onchange = function () { localStorage.setItem('hms-voice-lang', sel.value); };
    wrap.appendChild(btn); wrap.appendChild(sel);
    box.parentNode.insertBefore(wrap, box.nextSibling);
    btn.onclick = function () {
      if (current && current.box === box) { stop(); return; }
      stop();
      var rec = new Rec(); rec.lang = sel.value; rec.continuous = true; rec.interimResults = false;
      var base = box.value;
      rec.onresult = function (e) {
        for (var i = e.resultIndex; i < e.results.length; i++) {
          if (e.results[i].isFinal) {
            var t = e.results[i][0].transcript.trim();
            base = (base && !/\s$/.test(base) ? base + ' ' : base) + t;
            box.value = base; box.dispatchEvent(new Event('input'));
          }
        }
      };
      rec.onend = function () { btn.textContent = '🎤 Dictate'; btn.classList.remove('red'); current = null; };
      rec.onerror = function (e) { if (e.error === 'not-allowed') alert('Allow the microphone for this site (lock icon in the address bar).'); };
      rec.start(); current = {rec: rec, box: box};
      btn.textContent = '■ Stop'; btn.classList.add('red');
    };
  }
  if (cfg.dataset.dictate) document.querySelectorAll('.content textarea').forEach(attach);

  // ---- speak to search: a mic on every search box ("q"); numbers spoken with spaces are joined
  function lang() { return localStorage.getItem('hms-voice-lang') || cfg.dataset.lang || 'en-IN'; }
  function cleanSearch(t) {
    t = t.trim().replace(/[.,]$/, '');
    if (/^[\d\s+-]+$/.test(t)) return t.replace(/[^\d]/g, '');           // "98 11 11 11 11" -> mobile
    var m = t.match(/^u\.?\s*h\.?\s*([\d\s]+)$/i);                          // "U H 12" -> UH12
    return m ? 'UH' + m[1].replace(/\s/g, '') : t;
  }
  document.querySelectorAll('.content input[name=q]').forEach(function (box) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'btn small sec'; b.textContent = '🎤'; b.title = 'Speak to search';
    box.parentNode.insertBefore(b, box.nextSibling);
    b.onclick = function () {
      stop();
      var rec = new Rec(); rec.lang = lang(); rec.interimResults = false; rec.maxAlternatives = 1;
      b.textContent = '…'; b.classList.add('red');
      rec.onresult = function (e) {
        box.value = cleanSearch(e.results[0][0].transcript);
        if (box.form) box.form.submit();
      };
      rec.onerror = function (e) { if (e.error === 'not-allowed') alert('Allow the microphone for this site (lock icon in the address bar).'); };
      rec.onend = function () { b.textContent = '🎤'; b.classList.remove('red'); };
      rec.start();
    };
  });

  // ---- voice command (top bar): the HMS works out which page to open (nothing is sent to an AI service)
  var cmd = document.getElementById('voice-cmd'), say = document.getElementById('voice-say');
  var tok = document.querySelector('input[name=csrf]');
  if (cmd && tok) {
    cmd.hidden = false;
    cmd.onclick = function () {
      stop();
      var rec = new Rec(); rec.lang = lang(); rec.interimResults = false;
      cmd.textContent = '● Listening…'; cmd.classList.add('red'); say.textContent = '';
      rec.onresult = function (e) {
        var heard = e.results[0][0].transcript;
        say.textContent = '"' + heard + '"';
        var fd = new FormData(); fd.append('csrf', tok.value); fd.append('text', heard);
        fetch('/voice/command', {method: 'POST', body: fd, credentials: 'same-origin'})
          .then(function (r) { return r.json(); })
          .then(function (d) {
            say.textContent = '"' + heard + '" - ' + (d.say || '');
            if (d.url) setTimeout(function () { window.location = d.url; }, 600);
          })
          .catch(function () { say.textContent = 'Could not reach the server.'; });
      };
      rec.onerror = function (e) {
        if (e.error === 'not-allowed') alert('Allow the microphone for this site (lock icon in the address bar).');
        else if (e.error === 'no-speech') say.textContent = 'I did not hear anything. Try again.';
      };
      rec.onend = function () { cmd.textContent = '🎤 Voice command'; cmd.classList.remove('red'); };
      rec.start();
    };
  }
})();
