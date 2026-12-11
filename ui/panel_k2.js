(function () {
  const container = document.getElementById('panel-k2');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const fmt = (t) => {
    const s = Math.max(0, Number(t) || 0);
    return `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`;
  };

  function dualRange(max, start, end, onInput) {
    const wrap = el('div', { className: 'dual-range' });
    const track = el('div', { className: 'dual-range__fill' });
    const a = el('input', { type: 'range', min: 0, max, step: 0.1, value: start });
    const b = el('input', { type: 'range', min: 0, max, step: 0.1, value: end });
    wrap.append(track, a, b);
    const paint = () => {
      const lo = Math.min(+a.value, +b.value), hi = Math.max(+a.value, +b.value);
      track.style.left = `${(lo / max) * 100}%`;
      track.style.width = `${((hi - lo) / max) * 100}%`;
    };
    a.addEventListener('input', () => { if (+a.value > +b.value - 0.1) a.value = +b.value - 0.1; paint(); onInput('start', +a.value); });
    b.addEventListener('input', () => { if (+b.value < +a.value + 0.1) b.value = +a.value + 0.1; paint(); onInput('end', +b.value); });
    paint();
    return { node: wrap, set(s, e) { a.value = s; b.value = e; paint(); }, get: () => [+a.value, +b.value] };
  }

  function analysisBlock(video, frag, onSaved) {
    const an = frag.analysis;
    const box = el('div', { className: 'card' });
    box.style.marginTop = '8px';
    if (!an) {
      box.appendChild(el('div', { className: 'field-hint', textContent: 'Bez analizy — uruchom analizę fragmentów.' }));
      return box;
    }
    box.insertAdjacentHTML('beforeend', '<div class="btn-row" style="margin-top:0;">' + (an.sheets || []).map(s =>
      `<a href="${Api.reklamyFileUrl(episodeId, s.file)}" target="_blank" rel="noopener" title="arkusz widziany przez model">
        <img src="${Api.reklamyFileUrl(episodeId, s.file)}" alt="" loading="lazy" style="height:90px;background:#000;"></a>
        <span class="field-hint">${fmt(s.start)}–${fmt(s.end)}</span>`).join('') + '</div>');
    const fields = {};
    const text = (key, label, rows = 2) => {
      const f = el('div', { className: 'field' }, `<label>${label}</label>`);
      const ta = el('textarea', { rows, value: an[key] || '' });
      ta.style.fontFamily = 'inherit';
      f.appendChild(ta);
      fields[key] = ta;
      box.appendChild(f);
    };
    text('summary', 'Co pokazuje fragment', 3);
    const evBox = el('div', { className: 'field' }, '<label>Zdarzenia (od s, do s, co się dzieje)</label>');
    const evRows = (an.events || []).map((e) => {
      const r = el('div', { className: 'btn-row' });
      r.style.marginTop = '4px';
      const s = el('input', { type: 'number', step: 0.1, value: e.start }); s.style.width = '80px';
      const t = el('input', { type: 'number', step: 0.1, value: e.end }); t.style.width = '80px';
      const w = el('input', { type: 'text', value: e.what_happens || '' }); w.style.flex = '1';
      r.append(s, t, w);
      evBox.appendChild(r);
      return { s, t, w };
    });
    box.appendChild(evBox);
    const pvRow = el('label', { className: 'checkbox-row' });
    const pv = el('input', { type: 'checkbox', checked: !!an.product_visible });
    pvRow.append(pv, document.createTextNode('widać produkt'));
    box.appendChild(pvRow);
    text('people', 'Osoby');
    text('setting', 'Miejsce, światło');
    text('camera', 'Kadr i ruch kamery');
    text('quality', 'Jakość');
    text('notes', 'Uwagi');
    if (frag.transcript && (frag.transcript.segments || []).length) {
      const lines = frag.transcript.segments.map(s => `${fmt(s.start)}–${fmt(s.end)}: ${s.text}`).join('\n');
      const pre = el('pre', { className: 'log-box', textContent: lines });
      pre.style.display = 'block';
      box.append(el('div', { className: 'field-hint', textContent: `Transkrypcja (${frag.transcript.language || '?'})` }), pre);
    } else if (frag.transcript && frag.transcript.note) {
      box.appendChild(el('div', { className: 'field-hint', textContent: frag.transcript.note }));
    }
    box.appendChild(el('div', { className: 'field-hint', textContent:
      `Model: ${an.model} · ${an.generated_at}${an.edited_at ? ` · poprawione ręcznie ${an.edited_at}` : ''}` }));
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz poprawki analizy' });
    save.addEventListener('click', async () => {
      const out = { ...an, product_visible: pv.checked,
        events: evRows.map(r => ({ start: +r.s.value, end: +r.t.value, what_happens: r.w.value })) };
      for (const [k, ta] of Object.entries(fields)) out[k] = ta.value;
      try { await Api.reklamyAnalysisSave(episodeId, video.file, frag.id, out); toast('Zapisano.', 'ok'); onSaved(); }
      catch (err) { toastError(err); }
    });
    row.appendChild(save);
    box.appendChild(row);
    return box;
  }

  function videoCard(video) {
    const card = makeCard(`${video.name} · ${fmt(video.duration)}`);
    const player = el('video', { src: Api.reklamyFileUrl(episodeId, video.file), controls: true, preload: 'metadata' });
    player.style.cssText = 'width:100%;max-width:560px;max-height:360px;background:#000;display:block;';
    const whRow = el('label', { className: 'checkbox-row' });
    const wh = el('input', { type: 'checkbox', checked: !!video.whisper });
    whRow.append(wh, document.createTextNode('Transkrypcja mowy (Whisper) dla tego nagrania'));
    card.append(player, whRow);

    let fragments = video.fragments.map(f => ({ ...f }));
    let editing = null;
    const editor = makeCard('Fragment');
    const range = dualRange(video.duration, 0, Math.min(video.duration, 5), (which, t) => {
      player.currentTime = t;
      (which === 'start' ? inA : inB).value = t.toFixed(1);
    });
    const inA = el('input', { type: 'number', step: 0.1, min: 0, max: video.duration, value: 0 });
    const inB = el('input', { type: 'number', step: 0.1, min: 0, max: video.duration, value: Math.min(video.duration, 5).toFixed(1) });
    inA.style.width = inB.style.width = '90px';
    const syncFromInputs = () => { range.set(+inA.value, +inB.value); };
    inA.addEventListener('change', syncFromInputs);
    inB.addEventListener('change', syncFromInputs);
    const setA = el('button', { className: 'btn', textContent: 'Początek = klatka z podglądu' });
    const setB = el('button', { className: 'btn', textContent: 'Koniec = klatka z podglądu' });
    setA.addEventListener('click', () => { inA.value = player.currentTime.toFixed(1); syncFromInputs(); });
    setB.addEventListener('click', () => { inB.value = player.currentTime.toFixed(1); syncFromInputs(); });
    const play = el('button', { className: 'btn', textContent: '▶ Odtwórz zakres' });
    let stopAt = null;
    player.addEventListener('timeupdate', () => { if (stopAt !== null && player.currentTime >= stopAt) { player.pause(); stopAt = null; } });
    const playRange = (a, b) => { player.currentTime = a; stopAt = b; player.play(); };
    play.addEventListener('click', () => { const [a, b] = range.get(); playRange(a, b); });
    const r1 = el('div', { className: 'btn-row' });
    r1.append(document.createTextNode('od'), inA, document.createTextNode('do'), inB, setA, setB, play);
    const saveBtn = el('button', { className: 'btn btn--primary', textContent: 'Zapisz fragment' });
    const addBtn = el('button', { className: 'btn', textContent: '+ Dodaj kolejny fragment' });
    const state = el('span', { className: 'field-hint' });
    const r2 = el('div', { className: 'btn-row' });
    r2.append(saveBtn, addBtn, state);
    editor.append(range.node, r1, r2);
    card.appendChild(editor);

    const setEditor = (frag) => {
      editing = frag ? frag.id : null;
      const a = frag ? frag.start : 0;
      const b = frag ? frag.end : Math.min(video.duration, 5);
      inA.value = a.toFixed(1); inB.value = b.toFixed(1); range.set(a, b);
      state.textContent = frag ? `edytujesz ${frag.id}` : 'nowy fragment';
      if (frag) player.currentTime = a;
    };
    setEditor(null);

    const persist = async (list) => {
      await Api.reklamyCutsSave(episodeId, video.file, wh.checked,
        list.map(f => ({ id: f.id, start: f.start, end: f.end })));
      await load();
    };
    saveBtn.addEventListener('click', async () => {
      const [a, b] = range.get();
      const list = editing ? fragments.map(f => (f.id === editing ? { ...f, start: a, end: b } : f))
        : [...fragments, { start: a, end: b }];
      try { await persist(list); toast('Fragment zapisany.', 'ok'); } catch (err) { toastError(err); }
    });
    addBtn.addEventListener('click', () => setEditor(null));
    wh.addEventListener('change', async () => {
      try { await persist(fragments); toast('Zapisano. Zmiana Whispera wymaga ponownej analizy fragmentów.', 'ok'); }
      catch (err) { toastError(err); }
    });

    const list = el('div');
    fragments.forEach((f) => {
      const box = el('div', { className: 'card' });
      box.innerHTML = `<div class="btn-row" style="margin-top:0;"><strong>${f.id}</strong>
        <span>${fmt(f.start)} – ${fmt(f.end)} (${(f.end - f.start).toFixed(1)} s)</span>
        ${f.analysis ? '<span class="tag tag--ok">przeanalizowany</span>' : '<span class="tag">bez analizy</span>'}</div>`;
      const row = el('div', { className: 'btn-row' });
      const bEdit = el('button', { className: 'btn', textContent: 'Edytuj zakres' });
      const bPlay = el('button', { className: 'btn', textContent: '▶ Odtwórz' });
      const bRedo = el('button', { className: 'btn', textContent: f.analysis ? 'Analizuj ponownie' : 'Analizuj' });
      const bDel = el('button', { className: 'btn', textContent: 'Usuń' });
      bEdit.addEventListener('click', () => { setEditor(f); editor.scrollIntoView({ behavior: 'smooth' }); });
      bPlay.addEventListener('click', () => { player.scrollIntoView({ behavior: 'smooth' }); playRange(f.start, f.end); });
      bRedo.addEventListener('click', () => job.run(() => Api.reklamyRunK2(episodeId, { only: [`${video.file}:${f.id}`] })));
      bDel.addEventListener('click', async () => {
        if (!confirm(`Usunąć fragment ${f.id}?`)) return;
        try { await persist(fragments.filter(x => x.id !== f.id)); } catch (err) { toastError(err); }
      });
      row.append(bEdit, bPlay, bRedo, bDel);
      box.append(row, analysisBlock(video, f, load));
      list.appendChild(box);
    });
    if (!fragments.length) list.appendChild(el('div', { className: 'field-hint', textContent: 'Brak zapisanych fragmentów.' }));
    card.appendChild(list);
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      [episode, data] = await Promise.all([Api.reklamyEpisode(episodeId), Api.reklamyCuts(episodeId)]);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    if (!episode.approvals.k1) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 1 (Materiały).' }));
      return;
    }
    const models = makeCard('Model wizyjny (VLM) dla tego odcinka');
    models.appendChild(await ReklamyUI.modelSelect(episodeId, episode, 'vlm', 'Model VLM — musi obsługiwać obrazy'));
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K2', title: 'Analiza fragmentów',
      help: 'Analizowane są tylko zapisane fragmenty: klatki z całego fragmentu, arkusze z czasem, wszystkie arkusze '
        + 'w jednym zapytaniu do VLM. Whisper tylko dla nagrań z włączonym przełącznikiem.',
      buttons: [
        { label: 'Analizuj fragmenty bez analizy', primary: true, start: () => Api.reklamyRunK2(episodeId) },
        { label: 'Analizuj wszystkie od nowa', start: () => Api.reklamyRunK2(episodeId, { force: true }) },
      ],
      onDone: () => load(),
    });
    container.append(models, job.card);
    if (!data.videos.length) {
      container.appendChild(el('div', { className: 'panel-empty',
        textContent: 'Brak nagrań zaznaczonych jako źródło w karcie 1 — ta karta może zostać pusta.' }));
    }
    data.videos.forEach(v => container.appendChild(videoCard(v)));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k2', approvedAt: episode.approvals.k2,
      hint: 'Zatwierdź, gdy wszystkie fragmenty mają analizę. Karta 3 (Zrozumienie) korzysta z zatwierdzonej wersji.',
      onChange: load,
    }));
  }

  registerPanel('k2', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
