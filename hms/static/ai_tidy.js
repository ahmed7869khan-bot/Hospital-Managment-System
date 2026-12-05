/* "Tidy with AI" for clinical note boxes (doctors and nurses, only when the AI assistant is on).
   Sends the rough / dictated text (names and phone numbers removed on the server) and shows the tidied note
   BELOW the box. Nothing changes until the user clicks "Use this"; they must still read it before saving. */
(function () {
  var tok = document.querySelector('input[name=csrf]');
  if (!tok) return;
  document.querySelectorAll('textarea[data-ai-tidy]').forEach(function (box) {
    if (box.disabled || box.readOnly) return;
    var btn = document.createElement('button');
    btn.type = 'button'; btn.className = 'btn small sec'; btn.textContent = '✨ Tidy with AI';
    btn.title = 'Rewrite this rough or dictated note clearly (keeps every fact; you check it before saving)';
    var out = document.createElement('div');
    out.style.cssText = 'display:none;border:1px dashed #8aa;padding:8px 10px;margin:6px 0;white-space:pre-wrap;background:#f7fbfc;';
    box.parentNode.insertBefore(btn, box.nextSibling);
    btn.parentNode.insertBefore(out, btn.nextSibling);
    btn.onclick = function () {
      if (box.value.trim().length < 10) { alert('Write or dictate the note first.'); return; }
      btn.disabled = true; btn.textContent = 'Tidying…';
      var fd = new FormData(); fd.append('csrf', tok.value); fd.append('text', box.value); fd.append('target', box.dataset.aiTidy);
      fetch('/ai/tidy', {method: 'POST', body: fd, credentials: 'same-origin'})
        .then(function (r) { return r.json(); })
        .then(function (d) {
          out.style.display = 'block'; out.textContent = '';
          if (d.error) { out.textContent = d.error; return; }
          var t = document.createElement('div'); t.textContent = d.note; out.appendChild(t);
          if (d.unclear && d.unclear.length) {
            var u = document.createElement('div'); u.style.cssText = 'color:#a15c00;margin-top:6px';
            u.textContent = 'Check: ' + d.unclear.join('; '); out.appendChild(u);
          }
          var use = document.createElement('button'); use.type = 'button'; use.className = 'btn small'; use.textContent = 'Use this';
          use.style.marginTop = '6px';
          use.onclick = function () { box.value = d.note; box.dispatchEvent(new Event('input')); out.style.display = 'none'; };
          var no = document.createElement('button'); no.type = 'button'; no.className = 'btn small sec'; no.textContent = 'Keep mine';
          no.style.cssText = 'margin:6px 0 0 6px';
          no.onclick = function () { out.style.display = 'none'; };
          out.appendChild(document.createElement('br')); out.appendChild(use); out.appendChild(no);
        })
        .catch(function () { out.style.display = 'block'; out.textContent = 'Could not reach the server. Try again.'; })
        .finally(function () { btn.disabled = false; btn.textContent = '✨ Tidy with AI'; });
    };
  });
})();
