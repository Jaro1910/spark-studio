(function () {
  const enc = encodeURIComponent;
  const ep = (id) => `/film/episodes/${enc(id)}`;
  const { el } = ReklamyUI;

  Object.assign(Api, {
    filmEpisodes() { return this.get('/film/episodes'); },
    filmCreate(body) { return this.post('/film/episodes', { body }); },
    filmPick(directory, start) { return this.post('/film/pick', { body: { directory, start } }); },
    filmEpisode(id) { return this.get(ep(id)); },
    filmSettings(id, fields) { return this.post(`${ep(id)}/settings`, { body: { fields } }); },
    filmSources(id, sources) { return this.post(`${ep(id)}/sources`, { body: { sources } }); },
    filmCharacters(id) { return this.get(`${ep(id)}/characters`); },
    filmCharacterEdit(id, cid, fields) { return this.post(`${ep(id)}/characters/${enc(cid)}`, { body: { fields } }); },
    filmPortraitUpload(id, cid, file) {
      const fd = new FormData();
      fd.append('file', file);
      return this.postForm(`${ep(id)}/characters/${enc(cid)}/portrait`, fd);
    },
    filmScenes(id) { return this.get(`${ep(id)}/scenes`); },
    filmScene(id, sid) { return this.get(`${ep(id)}/scenes/${enc(sid)}`); },
    filmSceneEdit(id, sid, fields) { return this.post(`${ep(id)}/scenes/${enc(sid)}`, { body: { fields } }); },
    filmShotEdit(id, shot, fields) { return this.post(`${ep(id)}/shots/${enc(shot)}`, { body: { fields } }); },
    filmFileUrl(id, path, v) { return `${apiBaseUrl()}${ep(id)}/file?path=${enc(path)}${v ? `&v=${enc(v)}` : ''}`; },
    filmRun(id, phase, body = {}) { return this.post(`${ep(id)}/run/${enc(phase)}`, { body }); },
  });

  const state = { sceneId: null, stamp: Date.now() };

  function field(label, value, { textarea = false, rows = 3, type = 'text', hint = '', width = '' } = {}) {
    const wrap = el('div', { className: 'field' });
    if (width) wrap.style.maxWidth = width;
    wrap.appendChild(el('label', { textContent: label }));
    const input = textarea ? el('textarea', { rows }) : el('input', { type });
    input.value = value ?? '';
    if (textarea) input.style.minHeight = `${rows * 1.5}em`;
    wrap.appendChild(input);
    if (hint) wrap.appendChild(el('span', { className: 'field-hint', textContent: hint }));
    return { wrap, input };
  }

  function select(label, value, options) {
    const wrap = el('div', { className: 'field' });
    wrap.appendChild(el('label', { textContent: label }));
    const input = el('select');
    input.innerHTML = options.map(o => `<option value="${escapeHtml(o[0])}">${escapeHtml(o[1])}</option>`).join('');
    input.value = value ?? '';
    wrap.appendChild(input);
    return { wrap, input };
  }

  const tag = (text, kind) => `<span class="tag tag--${kind}">${escapeHtml(text)}</span>`;
  const done = (ready, all, label) => tag(`${label} ${ready}/${all}`, all && ready >= all ? 'ok' : 'warn');
  const secs = (s) => { const m = Math.floor(s / 60); return m ? `${m} min ${Math.round(s - m * 60)} s` : `${Math.round(s)} s`; };

  async function scenePicker(container, episodeId, onPick, describe) {
    const over = await Api.filmScenes(episodeId);
    const card = makeCard('Scena');
    if (!over.scenes.length) {
      card.appendChild(el('div', { className: 'field-hint', textContent: 'Brak scen — najpierw karta 1 (Analiza).' }));
      container.appendChild(card);
      return { over, sceneId: () => null, reload: () => {} };
    }
    const sel = el('select');
    sel.innerHTML = over.scenes.map(s =>
      `<option value="${escapeHtml(s.id)}">${escapeHtml(`${s.id} · ${s.title} · ${s.shots} ujęć${describe ? ' · ' + describe(s) : ''}`)}</option>`).join('');
    if (!over.scenes.some(s => s.id === state.sceneId)) state.sceneId = over.scenes[0].id;
    sel.value = state.sceneId;
    const row = el('div', { className: 'btn-row' });
    const prev = el('button', { className: 'btn', textContent: '◀' });
    const next = el('button', { className: 'btn', textContent: '▶' });
    const body = el('div');
    const show = async () => {
      state.sceneId = sel.value;
      body.innerHTML = '';
      try {
        const scene = await Api.filmScene(episodeId, sel.value);
        state.stamp = Date.now();
        onPick(scene, body, over);
      } catch (err) { toastError(err); }
    };
    const step = (d) => { const i = sel.selectedIndex + d; if (i >= 0 && i < sel.options.length) { sel.selectedIndex = i; show(); } };
    prev.addEventListener('click', () => step(-1));
    next.addEventListener('click', () => step(1));
    sel.addEventListener('change', show);
    row.append(prev, sel, next);
    card.appendChild(row);
    container.append(card, body);
    await show();
    return { over, sceneId: () => sel.value, reload: show };
  }

  function saveButton(label, action, primary = false) {
    const b = el('button', { className: `btn ${primary ? 'btn--primary' : ''}`, textContent: label });
    b.addEventListener('click', async () => {
      setBusy(b, true);
      try { await action(); } catch (err) { toastError(err); } finally { setBusy(b, false); }
    });
    return b;
  }

  function audio(episodeId, path) {
    const a = el('audio', { controls: true, preload: 'none', src: Api.filmFileUrl(episodeId, path, state.stamp) });
    a.style.height = '32px';
    return a;
  }

  function need(container, episodeId) {
    if (episodeId) return true;
    ReklamyUI.empty(container, 'Wybierz film z listy u góry albo utwórz nowy w karcie 0 (Scenariusz).');
    return false;
  }

  window.FilmUI = { el, field, select, tag, done, secs, scenePicker, saveButton, audio, need, state,
    job: ReklamyUI.jobCard, empty: ReklamyUI.empty };
})();
