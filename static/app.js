(function () {
  // ---- main page: search by number / name / project
  const q = document.getElementById('q');
  if (q) {
    const cards = [...document.querySelectorAll('.card[data-num]')];
    const groups = [...document.querySelectorAll('section.group')];
    const none = document.getElementById('noresults');
    const run = () => {
      const raw = q.value.trim().toLowerCase().replace(/^#/, '');
      const isNum = /^\d+$/.test(raw);
      let shown = 0;
      cards.forEach(c => {
        const ok = !raw || (isNum ? c.dataset.num === String(parseInt(raw, 10)) : c.dataset.text.includes(raw));
        c.hidden = !ok;
        if (ok) shown++;
      });
      groups.forEach(g => { g.hidden = !!raw && !g.querySelector('.card:not([hidden])'); });
      none.hidden = !raw || shown > 0;
    };
    q.addEventListener('input', run);

    // reload when the TA switches the presenting group or opens/closes voting
    const st = document.getElementById('state');
    setInterval(async () => {
      if (q.value || document.hidden) return;
      try {
        const s = await (await fetch(st.dataset.url, { cache: 'no-store' })).json();
        if (String(s.current_group) !== st.dataset.group || String(+s.voting_open) !== st.dataset.open ||
            String(+s.results_public) !== st.dataset.results) location.reload();
      } catch (e) { /* offline: ignore */ }
    }, 15000);
  }

  // ---- admin: search the student list (to look up a login code)
  const aq = document.getElementById('adminq');
  if (aq) {
    const rows = [...document.querySelectorAll('tr[data-num]')];
    aq.addEventListener('input', () => {
      const raw = aq.value.trim().toLowerCase().replace(/^#/, '');
      const isNum = /^\d+$/.test(raw);
      rows.forEach(r => {
        r.hidden = !!raw && !(isNum ? r.dataset.num === String(parseInt(raw, 10)) : r.dataset.text.includes(raw));
      });
    });
  }

  // ---- form: word counters (project name, cover comment)
  document.querySelectorAll('[data-max-words]').forEach(el => {
    const out = document.querySelector(`[data-counter-for="${el.id}"]`);
    const max = +el.dataset.maxWords;
    const upd = () => {
      const n = el.value.trim() ? el.value.trim().split(/\s+/).length : 0;
      out.textContent = `${n} / ${max} words`;
      out.classList.toggle('bad', n > max);
      el.setCustomValidity(n > max ? `Please use ${max} words or fewer.` : '');
    };
    el.addEventListener('input', upd);
    upd();
  });

  // ---- form: check video file size before uploading
  const video = document.getElementById('video');
  if (video) {
    const msg = document.getElementById('videomsg');
    const base = msg.textContent;
    const maxMb = +video.dataset.maxMb;
    video.addEventListener('change', () => {
      video.setCustomValidity('');
      msg.textContent = base; msg.className = 'hint';
      const f = video.files[0];
      if (!f) return;
      const mb = f.size / (1024 * 1024);
      if (mb > maxMb) {
        video.setCustomValidity(`Video must be ${maxMb} MB or smaller.`);
        msg.textContent = `This video is ${mb.toFixed(0)} MB. The limit is ${maxMb} MB; please compress it.`;
        msg.className = 'hint bad';
        video.reportValidity();
      } else {
        msg.textContent = `${mb.toFixed(1)} MB ✓`;
        msg.className = 'hint ok';
      }
    });
  }

  // ---- form: cover preview + crop to the card shape (16:10)
  const coverInput = document.getElementById('cover');
  const cropper = document.getElementById('cropper');
  if (coverInput && cropper) {
    const frame = document.getElementById('cropframe');
    const img = document.getElementById('cropimg');
    const zoomEl = document.getElementById('cropzoom');
    const current = document.getElementById('cropcurrent');
    const OUT_W = 1600, OUT_H = 1000;
    let st = null;          // {w, h, zoom, cx, cy}: natural size, zoom, crop centre in image px
    let dirty = false, timer = null, original = null;

    const geom = () => {
      const W = frame.clientWidth, H = frame.clientHeight;
      const scale = Math.max(W / st.w, H / st.h) * st.zoom;
      // keep the frame fully covered by the image
      const hw = W / (2 * scale), hh = H / (2 * scale);
      st.cx = Math.min(Math.max(st.cx, hw), st.w - hw);
      st.cy = Math.min(Math.max(st.cy, hh), st.h - hh);
      return { W, H, scale, x: W / 2 - st.cx * scale, y: H / 2 - st.cy * scale };
    };
    const layout = () => {
      if (!st) return;
      const g = geom();
      img.style.width = st.w * g.scale + 'px';
      img.style.transform = `translate(${g.x}px, ${g.y}px)`;
    };
    const exportCrop = () => new Promise(resolve => {
      const g = geom(), k = OUT_W / g.W;
      const c = document.createElement('canvas');
      c.width = OUT_W; c.height = OUT_H;
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, OUT_W, OUT_H);
      ctx.drawImage(img, g.x * k, g.y * k, st.w * g.scale * k, st.h * g.scale * k);
      c.toBlob(blob => {
        try {
          const dt = new DataTransfer();
          dt.items.add(new File([blob], 'cover.jpg', { type: 'image/jpeg' }));
          coverInput.files = dt.files;   // the cropped image is what gets uploaded
        } catch (e) { /* very old browser: the original file is uploaded */ }
        dirty = false;
        resolve();
      }, 'image/jpeg', 0.88);
    });
    const changed = () => { dirty = true; clearTimeout(timer); timer = setTimeout(exportCrop, 300); };

    coverInput.addEventListener('change', () => {
      const f = coverInput.files[0];
      if (!f || f === original) return;      // ignore our own replacement of the file
      if (!f.type.startsWith('image/')) return;
      original = f;
      const url = URL.createObjectURL(f);
      img.onload = () => {
        st = { w: img.naturalWidth, h: img.naturalHeight, zoom: 1, cx: img.naturalWidth / 2, cy: img.naturalHeight / 2 };
        zoomEl.value = 1;
        cropper.hidden = false;
        if (current) current.hidden = true;
        layout();
        changed();
      };
      img.src = url;
    });

    // drag to move (mouse + touch)
    let drag = null;
    frame.addEventListener('pointerdown', e => {
      if (!st) return;
      drag = { x: e.clientX, y: e.clientY };
      frame.setPointerCapture(e.pointerId);
      frame.classList.add('dragging');
    });
    frame.addEventListener('pointermove', e => {
      if (!drag) return;
      const s = geom().scale;
      st.cx -= (e.clientX - drag.x) / s;
      st.cy -= (e.clientY - drag.y) / s;
      drag = { x: e.clientX, y: e.clientY };
      layout();
    });
    const endDrag = () => { if (drag) { drag = null; frame.classList.remove('dragging'); changed(); } };
    frame.addEventListener('pointerup', endDrag);
    frame.addEventListener('pointercancel', endDrag);

    // zoom (slider, or mouse wheel over the frame)
    const setZoom = z => { st.zoom = Math.min(4, Math.max(1, z)); zoomEl.value = st.zoom; layout(); changed(); };
    zoomEl.addEventListener('input', () => st && setZoom(+zoomEl.value));
    frame.addEventListener('wheel', e => { if (!st) return; e.preventDefault(); setZoom(st.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08)); }, { passive: false });
    window.addEventListener('resize', layout);

    // make sure the latest crop is in the input before the form is sent
    coverInput.form.addEventListener('submit', e => {
      if (!dirty) return;
      e.preventDefault();
      clearTimeout(timer);
      exportCrop().then(() => coverInput.form.requestSubmit());
    });
  }

  // ---- fireworks after a confirmed vote
  function fireworks() {
    const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const c = document.createElement('canvas');
    c.className = 'fx';
    document.body.appendChild(c);
    const ctx = c.getContext('2d');
    const dpr = window.devicePixelRatio || 1;
    const W = innerWidth, H = innerHeight;
    c.width = W * dpr; c.height = H * dpr;
    ctx.scale(dpr, dpr);
    const colors = ['#ff4d4d', '#ffb020', '#33d17a', '#3d8bff', '#b36bff', '#ff5fb7', '#ffe14d', '#2ee6d6'];
    const parts = [];
    const burst = (x, y) => {
      const col = colors[(Math.random() * colors.length) | 0];
      const n = reduce ? 24 : 70;
      for (let i = 0; i < n; i++) {
        const a = (Math.PI * 2 * i) / n + Math.random() * 0.2;
        const sp = 1.5 + Math.random() * 4.5;
        parts.push({ x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: 1,
                     col: Math.random() < 0.25 ? '#ffffff' : col, r: 1.6 + Math.random() * 1.6 });
      }
    };
    const shots = reduce ? 1 : 7;
    let fired = 0;
    for (let i = 0; i < shots; i++) {
      setTimeout(() => {
        burst(W * (0.15 + Math.random() * 0.7), H * (0.12 + Math.random() * 0.45));
        fired++;
      }, i * 260);
    }
    const tick = () => {
      ctx.clearRect(0, 0, W, H);
      for (let i = parts.length - 1; i >= 0; i--) {
        const p = parts[i];
        p.vx *= 0.985; p.vy = p.vy * 0.985 + 0.06;
        p.x += p.vx; p.y += p.vy; p.life -= 0.011;
        if (p.life <= 0) { parts.splice(i, 1); continue; }
        ctx.globalAlpha = Math.min(1, p.life * 1.4);
        ctx.fillStyle = p.col;
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
      }
      if (fired < shots || parts.length) requestAnimationFrame(tick);
      else c.remove();
    };
    requestAnimationFrame(tick);
  }
  if (document.querySelector('[data-celebrate]')) fireworks();

  // ---- results page: reveal 3rd, then 2nd, then (after a pause) 1st with fireworks; then grow the bars
  const podium = document.getElementById('podium');
  const ranking = document.getElementById('ranking');
  if (ranking && ranking.querySelector('.bar')) {
    const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timers = [];
    const at = (ms, fn) => timers.push(setTimeout(fn, ms));
    const play = () => {
      timers.splice(0).forEach(clearTimeout);
      if (reduce) { if (podium) fireworks(); return; }
      ranking.classList.add('pre');
      let t = 400;
      if (podium) {
        podium.classList.add('pre');
        const places = [...podium.querySelectorAll('.place')];
        places.forEach(p => p.classList.remove('shown', 'waiting'));
        const byRank = r => places.find(p => p.dataset.rank === String(r));
        [3, 2].forEach(r => {
          const p = byRank(r);
          if (p) { at(t, () => p.classList.add('shown')); t += 1600; }
        });
        const first = byRank(1);
        if (first) {
          at(t, () => first.classList.add('waiting'));
          t += 2200;
          at(t, () => { first.classList.remove('waiting'); first.classList.add('shown'); fireworks(); });
          t += 1400;
        }
      }
      at(t, () => ranking.classList.remove('pre'));
    };
    play();
    const replay = document.getElementById('replay');
    if (replay) replay.addEventListener('click', () => { window.scrollTo({ top: 0, behavior: 'smooth' }); play(); });
  }

  // a page restored from the back/forward cache may show old vote marks: refresh it
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });

  // ---- forms: confirmation + "uploading…" state
  document.querySelectorAll('form').forEach(f => {
    f.addEventListener('submit', e => {
      if (e.defaultPrevented) return;
      const ask = (e.submitter && e.submitter.dataset.confirm) || f.dataset.confirm;
      if (ask && !confirm(ask)) { e.preventDefault(); return; }
      if (f.dataset.busy) {
        const b = f.querySelector('button[type=submit]');
        if (b) { b.disabled = true; b.textContent = f.dataset.busy; }
      }
    });
  });
})();
