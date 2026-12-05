/* Free-slot buttons under a booking form: <form data-slots="/appointments/slots"> with doctor_id, date and time fields.
   Clicking a button fills the time; reception can still type any other time (walk-ins, emergencies). */
(function () {
  document.querySelectorAll('form[data-slots]').forEach(function (fm) {
    var doc = fm.querySelector('[name=doctor_id]'), dt = fm.querySelector('[name=date]'), tm = fm.querySelector('[name=time]'),
        box = document.createElement('div');
    if (!doc || !dt || !tm) { return; }
    box.className = 'slots';
    fm.appendChild(box);
    function load() {
      box.textContent = '';
      if (!doc.value || !dt.value) { return; }
      var q = '?doctor_id=' + encodeURIComponent(doc.value) + '&date=' + encodeURIComponent(dt.value) + (fm.dataset.request ? '&request_id=' + fm.dataset.request : '');
      fetch(fm.dataset.slots + q, {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (j) {
        box.textContent = '';
        var head = document.createElement('span');
        head.className = 'tag';
        if (j.leave) { head.className = 'tag warn'; head.textContent = 'Doctor on leave this day: ' + j.leave; box.appendChild(head); return; }
        if (!j.scheduled) { head.textContent = 'No OPD schedule set for this doctor - type the time.'; box.appendChild(head); return; }
        head.textContent = j.slots.length ? 'Free:' : 'No free slot left this day.';
        box.appendChild(head);
        j.slots.forEach(function (s) {
          var b = document.createElement('button');
          b.type = 'button'; b.className = 'slot' + (s === tm.value ? ' on' : ''); b.textContent = s;
          b.addEventListener('click', function () {
            tm.value = s;
            box.querySelectorAll('.slot').forEach(function (x) { x.classList.toggle('on', x === b); });
          });
          box.appendChild(b);
        });
      }).catch(function () { box.textContent = ''; });
    }
    doc.addEventListener('change', load); dt.addEventListener('change', load); load();
  });
})();
