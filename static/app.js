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

  // ---- form: check file sizes (poster, video) before uploading
  document.querySelectorAll('input[type=file][data-max-mb]').forEach(input => {
    const msg = document.getElementById(input.id + 'msg');
    const base = msg ? msg.textContent : '';
    const maxMb = +input.dataset.maxMb;
    const what = input.id === 'poster' ? 'Poster' : 'Video';
    input.addEventListener('change', () => {
      input.setCustomValidity('');
      if (msg) { msg.textContent = base; msg.classList.remove('bad', 'ok'); }
      const f = input.files[0];
      if (!f) return;
      const mb = f.size / (1024 * 1024);
      if (mb > maxMb) {
        input.setCustomValidity(`${what} must be ${maxMb} MB or smaller.`);
        if (msg) { msg.textContent = `This file is ${mb.toFixed(0)} MB. The limit is ${maxMb} MB; please make it smaller.`; msg.classList.add('bad'); }
        input.reportValidity();
      } else if (msg && what === 'Video') {
        msg.textContent = `${mb.toFixed(1)} MB ✓`; msg.classList.add('ok');
      }
    });
  });

  // ---- form: poster upload + crop of it for the card on the main page (16:10)
  const posterInput = document.getElementById('poster');
  const coverOut = document.getElementById('cover');   // hidden input that carries the card crop
  const cropper = document.getElementById('cropper');
  if (posterInput && coverOut && cropper) {
    const frame = document.getElementById('cropframe');
    const img = document.getElementById('cropimg');
    const zoomEl = document.getElementById('cropzoom');
    const current = document.getElementById('cropcurrent');
    const drop = document.getElementById('posterdrop');
    const nameEl = document.getElementById('postername');
    const OUT_W = 1600, OUT_H = 1000;
    let st = null;          // {w, h, zoom, cx, cy}: natural size, zoom, crop centre in image px
    let dirty = false, timer = null;

    const fitBtns = [...document.querySelectorAll('[data-fit]')];
    // zoom 1 = the image fills the card; the smallest zoom shows the whole image (blank bars at the sides)
    const minZoom = () => Math.min(OUT_W / st.w, OUT_H / st.h) / Math.max(OUT_W / st.w, OUT_H / st.h);
    const geom = () => {
      const W = frame.clientWidth, H = frame.clientHeight;
      const scale = Math.max(W / st.w, H / st.h) * st.zoom;
      // keep the frame covered by the image; centre it along an axis where it is smaller than the frame
      const hw = W / (2 * scale), hh = H / (2 * scale);
      st.cx = 2 * hw >= st.w ? st.w / 2 : Math.min(Math.max(st.cx, hw), st.w - hw);
      st.cy = 2 * hh >= st.h ? st.h / 2 : Math.min(Math.max(st.cy, hh), st.h - hh);
      return { W, H, scale, x: W / 2 - st.cx * scale, y: H / 2 - st.cy * scale };
    };
    const markFit = () => fitBtns.forEach(b => b.classList.toggle('on',
      b.dataset.fit === 'whole' ? st.zoom <= minZoom() + 0.005 : Math.abs(st.zoom - 1) < 0.005));
    const layout = () => {
      if (!st) return;
      const g = geom();
      img.style.width = st.w * g.scale + 'px';
      img.style.transform = `translate(${g.x}px, ${g.y}px)`;
      markFit();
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
          coverOut.files = dt.files;   // the crop goes up as the card picture
        } catch (e) { /* very old browser: the server uses the poster itself */ }
        dirty = false;
        resolve();
      }, 'image/jpeg', 0.88);
    });
    const changed = () => { dirty = true; clearTimeout(timer); timer = setTimeout(exportCrop, 300); };

    const pmsg = document.getElementById('postermsg');
    const pmsgBase = pmsg ? pmsg.textContent : '';
    const say = t => { if (pmsg && !pmsg.classList.contains('bad')) pmsg.textContent = t; };

    // load an image (poster, PDF page 1, or the current poster) into the card cropper
    const startCrop = url => new Promise(resolve => {
      img.onload = () => {
        const w = img.naturalWidth, h = img.naturalHeight;
        // tall posters: start at the top, where the title usually is
        st = { w, h, zoom: 1, cx: w / 2, cy: h / w > OUT_H / OUT_W ? 0 : h / 2 };
        zoomEl.min = minZoom().toFixed(3);
        zoomEl.value = 1;
        cropper.hidden = false;
        if (current) current.hidden = true;
        layout();
        changed();
        resolve(true);
      };
      img.onerror = () => resolve(false);
      img.src = url;
    });

    // render page 1 of a PDF in the browser (pdf.js, loaded only when needed)
    const PDFJS = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/';
    const loadPdfJs = () => window.pdfjsLib ? Promise.resolve(window.pdfjsLib) : new Promise((res, rej) => {
      const sc = document.createElement('script');
      sc.src = PDFJS + 'pdf.min.js';
      sc.onload = () => { window.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS + 'pdf.worker.min.js'; res(window.pdfjsLib); };
      sc.onerror = rej;
      document.head.appendChild(sc);
    });
    const pdfPage1 = async file => {
      const lib = await loadPdfJs();
      const doc = await lib.getDocument({ data: await file.arrayBuffer() }).promise;
      const page = await doc.getPage(1);
      const v1 = page.getViewport({ scale: 1 });
      const vp = page.getViewport({ scale: Math.min(4, 2000 / Math.max(v1.width, v1.height)) });
      const c = document.createElement('canvas');
      c.width = Math.round(vp.width); c.height = Math.round(vp.height);
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
      await page.render({ canvasContext: ctx, viewport: vp }).promise;
      return new Promise(r => c.toBlob(b => r(URL.createObjectURL(b)), 'image/png'));
    };

    posterInput.addEventListener('change', async () => {
      const f = posterInput.files[0];
      try { coverOut.value = ''; } catch (e) { /* ignore */ }
      st = null; dirty = false; clearTimeout(timer);
      say(pmsgBase);
      if (!f) return;
      if (nameEl) nameEl.textContent = f.name;
      if (drop) drop.classList.add('has-file');
      if (f.type === 'application/pdf' || /\.pdf$/i.test(f.name)) {
        cropper.hidden = true;
        say('PDF ✓ Making a preview of page 1…');
        try {
          const url = await pdfPage1(f);
          if (posterInput.files[0] !== f) return;   // another file was chosen meanwhile
          await startCrop(url);
          say('PDF ✓');
        } catch (e) {
          // pdf.js unavailable: the server makes the card from the top of page 1
          say('PDF ✓ Your card will show the top of page 1.');
        }
        return;
      }
      if (f.type.startsWith('image/')) startCrop(URL.createObjectURL(f));
    });

    // edit page: adjust the card from the poster already uploaded
    const adjust = document.getElementById('adjustcard');
    if (adjust) adjust.addEventListener('click', () => startCrop(adjust.dataset.src));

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
    const setZoom = z => { st.zoom = Math.min(4, Math.max(minZoom(), z)); zoomEl.value = st.zoom; layout(); changed(); };
    fitBtns.forEach(b => b.addEventListener('click', () => st && setZoom(b.dataset.fit === 'whole' ? 0 : 1)));
    zoomEl.addEventListener('input', () => st && setZoom(+zoomEl.value));
    frame.addEventListener('wheel', e => { if (!st) return; e.preventDefault(); setZoom(st.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08)); }, { passive: false });
    window.addEventListener('resize', layout);

    // make sure the latest crop is in the input before the form is sent
    posterInput.form.addEventListener('submit', e => {
      if (!dirty) return;
      e.preventDefault();
      clearTimeout(timer);
      exportCrop().then(() => posterInput.form.requestSubmit());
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
  const picks = [...document.querySelectorAll('.picks')];
  if (ranking && ranking.querySelector('.bar')) {
    const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timers = [];
    const at = (ms, fn) => timers.push(setTimeout(fn, ms));
    const play = () => {
      timers.splice(0).forEach(clearTimeout);
      if (reduce) { if (podium) fireworks(); return; }
      ranking.classList.add('pre');
      picks.forEach(p => p.classList.add('pre'));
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
      at(t, () => { ranking.classList.remove('pre'); picks.forEach(p => p.classList.remove('pre')); });
    };
    play();
    const replay = document.getElementById('replay');
    if (replay) replay.addEventListener('click', () => { window.scrollTo({ top: 0, behavior: 'smooth' }); play(); });
  }

  // ---- tutorial sheet on the main page
  const helpBtn = document.getElementById('helpbtn');
  const sheet = document.getElementById('helpsheet');
  if (helpBtn && sheet) {
    const open = () => { sheet.hidden = false; requestAnimationFrame(() => sheet.classList.add('in')); };
    const close = () => { sheet.classList.remove('in'); setTimeout(() => { sheet.hidden = true; }, 300); };
    helpBtn.addEventListener('click', open);
    sheet.querySelectorAll('[data-close]').forEach(el => el.addEventListener('click', close));
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && !sheet.hidden) close(); });
  }

  // ---- guided tours. ?tour=<guide>.<step>  (after registering: ?tour=1 = full tour with a welcome)
  //   full: login code -> edit -> back to all -> open a poster -> vote     vote: open a poster -> vote
  //   edit: the Edit button      code: the login code
  const tourEl = document.getElementById('tour');
  if (tourEl) {
    const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const home = tourEl.dataset.home || '/';
    const raw = tourEl.dataset.step || '';
    history.replaceState(null, '', location.pathname + location.hash);  // a refresh won't restart it
    const go = url => { document.body.classList.add('tour-leaving'); setTimeout(() => { location.href = url; }, reduce ? 0 : 220); };
    const SEQ = { full: ['code', 'edit', 'back', 'card', 'vote'], vote: ['card', 'vote'], edit: ['edit'], code: ['code'] };

    if (raw === 'done') {
      const t = document.createElement('div');
      t.className = 'tour-toast'; t.textContent = "You're all set ✨";
      document.body.appendChild(t);
      requestAnimationFrame(() => t.classList.add('in'));
      setTimeout(() => { t.classList.remove('in'); setTimeout(() => t.remove(), 500); }, 2400);
    } else {
      const welcome = /^\d+$/.test(raw) && raw === '1';
      let [guide, idx] = /^\d+$/.test(raw) ? ['full', raw] : raw.split('.');
      if (!SEQ[guide]) guide = 'full';
      const seq = SEQ[guide];
      const vb = document.querySelector('[data-tour=vote]');
      const card = document.querySelector('.card[data-num]:not([data-mine]):not([data-judge])') || document.querySelector('.card[data-num]:not([data-judge])');
      const mine = tourEl.dataset.mine === '1';
      let voteText = '';
      if (vb) {
        const left = +vb.dataset.left, total = +vb.dataset.total, pts = +vb.dataset.points;
        const worth = pts > 1 ? `, each worth ${pts} points` : '';
        voteText = vb.dataset.open === '1'
          ? `Scroll down on any project to find Vote. You have <b>${left} of ${total} votes</b> left${worth}; these bars count them.` + (guide === 'full' ? ' No need to vote now.' : ' Votes are final, so choose carefully.')
          : `Scroll down on any project to find Vote. It opens in class, and you'll have <b>${total} votes</b>${worth}. These bars count them.`;
      }
      const at = k => `?tour=${guide}.${k}`;
      const DEF = {
        code: () => mine && { el: document.querySelector('[data-tour=code]'), kicker: welcome ? 'Welcome aboard 🎉' : '', title: 'Your login code',
          body: `Yours is <b class="tour-code">${tourEl.dataset.code}</b>. On a new phone or laptop, log in with your email and this code. It always lives here, on your page.` },
        edit: () => mine && { el: document.querySelector('[data-tour=edit]'), title: 'Change anything, anytime',
          body: guide === 'edit' ? 'Tap <b>Edit my project</b> to update your poster, comment, intro or video. Then tap Save.'
                                 : 'Update your poster, intro or video whenever you like.' },
        back: (k) => ({ el: document.querySelector('[data-tour=back]'), title: 'See every poster', fixed: true,
          body: 'Tap here anytime to go back to all projects.', next: () => go(home + at(k + 1)) }),
        card: (k) => card && { el: card, title: 'Open a poster', body: 'Tap any card to see the whole project.',
          next: () => go(card.getAttribute('href') + at(k + 1)) },
        vote: () => vb && { el: vb, title: 'Vote at the bottom', body: voteText },
      };
      const stepAt = k => {
        const name = seq[k - 1];
        const s = name && DEF[name](k);
        if (!s || !s.el) return null;
        if (k === seq.length) { s.last = true; if (guide === 'full') s.next = () => go(home + '?tour=done'); }
        return s;
      };
      let n = parseInt(idx, 10) || 1;
      if (stepAt(n)) {
        const block = document.createElement('div'); block.className = 'tour-block';
        const hole = document.createElement('div'); hole.className = 'tour-hole';
        const box = document.createElement('div'); box.className = 'tour-card';
        box.setAttribute('role', 'dialog'); box.setAttribute('aria-live', 'polite');
        box.innerHTML = `<div class="tour-dots"${seq.length < 2 ? ' hidden' : ''}>${'<i></i>'.repeat(seq.length)}</div>
          <div class="tour-content"><p class="tour-kicker"></p><h3 class="tour-title"></h3><p class="tour-body"></p></div>
          <div class="tour-actions"><button type="button" class="tour-skip">${seq.length < 2 ? 'Close' : 'Skip'}</button><button type="button" class="tour-next">Next</button></div>`;
        document.body.append(block, hole, box);
        const $ = sel => box.querySelector(sel);
        let target = null, active = true, cur = null;

        const place = () => {
          if (!active || !target) return;
          const r = target.getBoundingClientRect(), pad = 8;
          hole.style.transform = `translate(${r.left - pad}px, ${r.top - pad}px)`;
          hole.style.width = r.width + 2 * pad + 'px';
          hole.style.height = r.height + 2 * pad + 'px';
          // keep the card clear of the highlighted spot
          box.classList.toggle('top', r.bottom > innerHeight - box.offsetHeight - 40 && r.top > box.offsetHeight + 90);
          requestAnimationFrame(place);
        };
        const end = () => {
          active = false;
          [block, hole, box].forEach(e => e.classList.add('out'));
          setTimeout(() => [block, hole, box].forEach(e => e.remove()), 350);
        };
        const show = k => {
          const s = stepAt(k);
          if (!s) { end(); return; }
          n = k; cur = s; target = s.el;
          box.classList.add('swap');
          setTimeout(() => {
            $('.tour-kicker').textContent = s.kicker || '';
            $('.tour-kicker').hidden = !s.kicker;
            $('.tour-title').textContent = s.title;
            $('.tour-body').innerHTML = s.body;
            $('.tour-next').textContent = s.last ? 'Got it' : 'Next';
            box.querySelectorAll('.tour-dots i').forEach((d, i) => { d.className = i + 1 < k ? 'past' : i + 1 === k ? 'on' : ''; });
            box.classList.remove('swap');
          }, box.classList.contains('in') && !reduce ? 160 : 0);
          if (!s.fixed) target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' });
        };
        const next = () => { if (cur.next) cur.next(); else if (cur.last) end(); else show(n + 1); };
        $('.tour-next').addEventListener('click', next);
        $('.tour-skip').addEventListener('click', end);
        document.addEventListener('keydown', e => {
          if (!active) return;
          if (e.key === 'Escape') end();
          else if (e.key === 'Enter' || e.key === 'ArrowRight') { e.preventDefault(); next(); }
        });
        // a short pause so the page settles (and you see it scroll to the spot)
        setTimeout(() => {
          show(n);
          requestAnimationFrame(() => { hole.classList.add('in'); box.classList.add('in'); block.classList.add('in'); place(); });
        }, seq[n - 1] === 'vote' || seq[n - 1] === 'card' ? 450 : 250);
      }
    }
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
