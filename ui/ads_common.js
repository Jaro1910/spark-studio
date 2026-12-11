(function () {
  const enc = encodeURIComponent;
  const ep = (id) => `/ads/episodes/${enc(id)}`;

  Object.assign(Api, {
    adsEpisodes() { return this.get('/ads/episodes'); },
    adsMeta() { return this.get('/ads/meta'); },
    adsCreate(name) { return this.post('/ads/episodes', { body: { name } }); },
    adsTask(id) { return this.get(ep(id)); },
    adsTaskSave(id, body) { return this.post(`${ep(id)}/task`, { body }); },
    adsUpload(id, files, note) {
      const fd = new FormData();
      for (const f of files) fd.append('files', f);
      fd.append('note', note || '');
      return this.postForm(`${ep(id)}/materials`, fd);
    },
    adsAddUrl(id, url, note) { return this.post(`${ep(id)}/materials/url`, { body: { url, note } }); },
    adsNote(id, mid, note) { return this.post(`${ep(id)}/materials/${enc(mid)}`, { body: { note } }); },
    adsDeleteMaterial(id, mid) { return this.del(`${ep(id)}/materials/${enc(mid)}`); },
    adsFileUrl(id, path) { return `${apiBaseUrl()}${ep(id)}/file?path=${enc(path)}`; },
    adsTextUrl(id, mid) { return `${apiBaseUrl()}${ep(id)}/text/${enc(mid)}`; },
    adsRecognition(id) { return this.get(`${ep(id)}/recognition`); },
    adsRecognitionSave(id, mid, result) {
      return this.post(`${ep(id)}/recognition/${enc(mid)}`, { body: { result } });
    },
    adsApprove(id, stage, approved) { return this.post(`${ep(id)}/approve/${enc(stage)}`, { body: { approved } }); },
    adsRunRecognize(id, { only = [], force = false } = {}) {
      return this.post(`${ep(id)}/run/recognize`, { query: { only, force } });
    },
    adsArtifact(id, name) { return this.get(`${ep(id)}/artifact/${enc(name)}`); },
    adsArtifactSave(id, name, data) { return this.post(`${ep(id)}/artifact/${enc(name)}`, { body: { data } }); },
    adsRunUnderstand(id, { research = false } = {}) {
      return this.post(`${ep(id)}/run/understand`, { query: { research } });
    },
    adsRunConcepts(id, { mode = 'new', concept_id = null, direction = '' } = {}) {
      return this.post(`${ep(id)}/run/concepts`, { body: { mode, concept_id, direction } });
    },
    adsRunScripts(id, { script_id = null, direction = '' } = {}) {
      return this.post(`${ep(id)}/run/scripts`, { body: { script_id, direction } });
    },
    adsVoices() { return this.get('/ads/voices'); },
    adsRunCasting(id, { mode = 'default', person_id = null, prompt = '' } = {}) {
      return this.post(`${ep(id)}/run/casting`, { body: { mode, person_id, prompt } });
    },
    adsRunFrames(id, { mode = 'default', scene = null, more = false } = {}) {
      return this.post(`${ep(id)}/run/frames`, { body: { mode, scene, more } });
    },
  });

  function el(tag, props = {}, html) {
    const node = Object.assign(document.createElement(tag), props);
    if (html !== undefined) node.innerHTML = html;
    return node;
  }

  function empty(container, text) {
    container.innerHTML = '';
    container.appendChild(el('div', { className: 'panel-empty', textContent: text }));
  }

  function jobCard({ episodeId, phase, title, help, buttons, onDone }) {
    const card = makeCard(title);
    if (help) card.appendChild(el('div', { className: 'field-hint', textContent: help }));
    const row = el('div', { className: 'btn-row' });
    const status = el('span');
    const log = makeLogBox(`log-${phase}`);
    const btns = [];

    const onUpdate = (job) => { status.innerHTML = statusTag(job.status); updateLogBox(log, job); };
    const finish = (job) => {
      btns.forEach(b => { b.disabled = false; });
      if (job.status === 'done') toast(`${title}: gotowe.`, 'ok');
      else toast(`${title}: zakończone z błędami — sprawdź log.`, 'error');
      if (onDone) onDone(job);
    };
    const launch = async (start) => {
      btns.forEach(x => { x.disabled = true; });
      try {
        const job = await start();
        if (!job) { btns.forEach(x => { x.disabled = false; }); return; }
        onUpdate(job);
        finish(job.status === 'running' ? await pollJobUntilDone(job.job_id, onUpdate) : job);
      } catch (err) {
        btns.forEach(x => { x.disabled = false; });
        toastError(err);
      }
    };
    for (const spec of buttons) {
      const b = el('button', { className: `btn ${spec.primary ? 'btn--primary' : ''}`, textContent: spec.label });
      b.addEventListener('click', () => launch(spec.start));
      btns.push(b);
      row.appendChild(b);
    }
    row.appendChild(status);
    card.append(row, log);

    resumeRunningPhaseJob(phase, episodeId, onUpdate).then((job) => {
      if (job) finish(job);
    });
    return { card, run: (start) => { card.scrollIntoView({ behavior: 'smooth' }); return launch(start); } };
  }

  async function modelField(episodeId, task, slot, label) {
    const wrap = el('div', { className: 'field' });
    wrap.appendChild(el('label', { textContent: label }));
    const select = el('select');
    let models = [];
    try { models = await Api.llmModels(); } catch {  }
    const current = (task.models || {})[slot] || '';
    select.innerHTML = '<option value="">(model z configu)</option>'
      + models.map(m => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join('');
    if (current && !models.includes(current)) {
      select.insertAdjacentHTML('beforeend', `<option value="${escapeHtml(current)}">${escapeHtml(current)}</option>`);
    }
    select.value = current;
    select.addEventListener('change', async () => {
      try {
        await Api.adsTaskSave(episodeId, { models: { [slot]: select.value || null } });
        toast('Model zapisany dla tego odcinka.', 'ok');
      } catch (err) { toastError(err); }
    });
    wrap.appendChild(select);
    return wrap;
  }

  function objectEditor(value, opts = {}) {
    const labels = opts.labels || {};
    const hidden = new Set(opts.hidden || []);
    const label = (k) => labels[k] || String(k).replace(/_/g, ' ');

    function build(v, key) {
      if (typeof v === 'boolean') {
        const row = el('label', { className: 'checkbox-row' });
        const cb = el('input', { type: 'checkbox', checked: v });
        row.append(cb, document.createTextNode(label(key)));
        return { node: row, get: () => cb.checked };
      }
      if (typeof v === 'number') {
        const f = el('div', { className: 'field' }, `<label>${escapeHtml(label(key))}</label>`);
        const inp = el('input', { type: 'number', step: 'any', value: v });
        f.appendChild(inp);
        return { node: f, get: () => Number(inp.value) };
      }
      if (Array.isArray(v) && !v.length) {
        return { node: el('div', { className: 'field-hint', textContent: `${label(key)}: (brak)` }), get: () => [] };
      }
      if (Array.isArray(v) && v.every(x => x === null || typeof x !== 'object')) {
        const f = el('div', { className: 'field' }, `<label>${escapeHtml(label(key))} — jedna pozycja w linii</label>`);
        const ta = el('textarea', { rows: Math.min(8, Math.max(2, v.length + 1)), value: v.join('\n') });
        ta.style.fontFamily = 'inherit';
        f.appendChild(ta);
        return { node: f, get: () => ta.value.split('\n').map(x => x.trim()).filter(Boolean) };
      }
      if (Array.isArray(v)) {
        const box = el('div', { className: 'field' }, `<label>${escapeHtml(label(key))}</label>`);
        const items = v.map((item) => {
          const card = el('div', { className: 'card' });
          card.style.marginBottom = '8px';
          const inner = build(item, key);
          const rm = el('label', { className: 'checkbox-row' });
          const del = el('input', { type: 'checkbox' });
          rm.append(del, document.createTextNode('usuń'));
          card.append(inner.node, rm);
          box.appendChild(card);
          return { get: inner.get, del };
        });
        return { node: box, get: () => items.filter(i => !i.del.checked).map(i => i.get()) };
      }
      if (v && typeof v === 'object') {
        const box = el('div');
        const legend = key !== null ? el('div', { className: 'card__title', textContent: label(key) }) : null;
        if (legend) { legend.style.margin = '12px 0 6px'; box.appendChild(legend); }
        const parts = [];
        for (const [k, val] of Object.entries(v)) {
          if (hidden.has(k)) continue;
          const part = build(val, k);
          box.appendChild(part.node);
          parts.push([k, part]);
        }
        return { node: box, get: () => {
          const out = { ...v };
          for (const [k, part] of parts) out[k] = part.get();
          return out;
        } };
      }
      const text = v === null || v === undefined ? '' : String(v);
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(label(key))}</label>`);
      const ta = el('textarea', { rows: Math.min(10, Math.max(2, Math.ceil(text.length / 110))), value: text });
      ta.style.fontFamily = 'inherit';
      f.appendChild(ta);
      return { node: f, get: () => ta.value };
    }

    const root = build(value, null);
    return { node: root.node, collect: root.get };
  }

  const CHECK_TAG = {
    text_ok: '<span class="tag tag--ok">dowód jest w materiale</span>',
    text_missing: '<span class="tag tag--error">dowodu nie ma w materiale</span>',
    visual: '<span class="tag tag--warn">z obrazu — sprawdź sam</span>',
  };

  async function approvalCard({ episodeId, stage, approvedAt, ready, hint, onChange }) {
    const card = makeCard('Zatwierdzenie');
    card.appendChild(el('div', { className: 'field-hint', textContent: approvedAt
      ? `Zatwierdzone ${approvedAt}. Zmiana tej karty albo wcześniejszych cofa zatwierdzenie.` : hint }));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: `btn ${approvedAt ? '' : 'btn--primary'}`,
      textContent: approvedAt ? 'Cofnij zatwierdzenie' : 'Zatwierdź' });
    btn.disabled = !approvedAt && !ready;
    btn.addEventListener('click', async () => {
      try { await Api.adsApprove(episodeId, stage, !approvedAt); onChange(); } catch (err) { toastError(err); }
    });
    row.appendChild(btn);
    if (approvedAt) row.insertAdjacentHTML('beforeend', '<span class="tag tag--ok">zatwierdzone</span>');
    card.appendChild(row);
    return card;
  }

  window.AdsUI = { el, empty, jobCard, modelField, objectEditor, approvalCard, CHECK_TAG };
})();
