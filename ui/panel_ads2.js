(function () {
  const container = document.getElementById('panel-ads2');
  const { el } = AdsUI;
  let episodeId = null;
  let data = null;

  const KIND_LABEL = { image: 'zdjęcie', video: 'nagranie', audio: 'dźwięk', document: 'dokument', url: 'strona www' };
  const LABELS = {
    what_it_shows: 'Co przedstawia', product: 'Produkt na zdjęciu', visible_text: 'Tekst widoczny na zdjęciu',
    people: 'Osoby', setting: 'Miejsce, tło, światło', quality: 'Jakość', role_for_ad: 'Do czego może posłużyć w reklamie',
    usable_as_product_reference: 'nadaje się na wierną referencję produktu', reference_notes: 'Uzasadnienie (referencja)',
    summary: 'Streszczenie', speech_summary: 'Co jest mówione', transcript: 'Transkrypcja (popraw, jeśli trzeba)',
    names: 'Nazwy (marka, produkt, firma) — jedna w linii', other_useful: 'Inne przydatne informacje',
  };

  const fmt = (s) => `${Number(s).toFixed(1)} s`;

  function resultEditor(rec) {
    const result = JSON.parse(JSON.stringify(rec.result || {}));
    const box = el('div');
    const collectors = [];

    for (const [key, value] of Object.entries(result)) {
      if (key === 'events' || key === 'claims') continue;
      const label = LABELS[key] || key;
      if (typeof value === 'boolean') {
        const row = el('label', { className: 'checkbox-row' });
        const cb = el('input', { type: 'checkbox', checked: value });
        row.append(cb, document.createTextNode(label));
        box.appendChild(row);
        collectors.push(() => { result[key] = cb.checked; });
      } else if (Array.isArray(value)) {
        const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
        const ta = el('textarea', { rows: Math.min(6, value.length + 1), value: value.join('\n') });
        f.appendChild(ta);
        box.appendChild(f);
        collectors.push(() => { result[key] = ta.value.split('\n').map(x => x.trim()).filter(Boolean); });
      } else if (value === null || typeof value !== 'object') {
        const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
        const text = value === null || value === undefined ? '' : String(value);
        const ta = el('textarea', { rows: Math.min(10, Math.max(2, Math.ceil(text.length / 110))), value: text });
        ta.style.fontFamily = 'inherit';
        f.appendChild(ta);
        box.appendChild(f);
        collectors.push(() => { result[key] = ta.value; });
      }
    }

    if (Array.isArray(result.events)) {
      box.appendChild(el('div', { className: 'card__title', textContent: `Zdarzenia (${result.events.length})` }));
      const frames = (rec.facts && rec.facts.frames) || {};
      const times = Object.keys(frames).map(Number).sort((a, b) => a - b);
      const nearest = (t) => times.reduce((best, x) => (Math.abs(x - t) < Math.abs(best - t) ? x : best), times[0]);
      result.events.forEach((ev) => {
        const row = el('div', { className: 'card' });
        const thumb = (t) => (times.length
          ? `<img src="${Api.adsFileUrl(episodeId, `recognition/${rec.material_id}/${frames[nearest(t).toFixed(2)]}`)}"
               alt="" loading="lazy" style="width:32%;height:110px;object-fit:cover;background:#000;">` : '');
        row.innerHTML = `<div style="display:flex;gap:2%;">${thumb(ev.start)}${thumb((ev.start + ev.end) / 2)}${thumb(ev.end)}</div>`;
        const grid = el('div', { className: 'btn-row' });
        const a = el('input', { type: 'number', step: '0.1', value: ev.start, title: 'początek (s)' });
        const b = el('input', { type: 'number', step: '0.1', value: ev.end, title: 'koniec (s)' });
        a.style.width = b.style.width = '90px';
        const pv = el('input', { type: 'checkbox', checked: !!ev.product_visible });
        const us = el('input', { type: 'checkbox', checked: !!ev.usable_for_ad });
        const l1 = el('label', { className: 'checkbox-row' }); l1.append(pv, document.createTextNode('widać produkt'));
        const l2 = el('label', { className: 'checkbox-row' }); l2.append(us, document.createTextNode('nadaje się do reklamy'));
        grid.append(document.createTextNode('od'), a, document.createTextNode('do'), b, l1, l2);
        const f1 = el('div', { className: 'field' }, '<label>Co się dzieje</label>');
        const what = el('textarea', { rows: 2, value: ev.what_happens || '' });
        f1.appendChild(what);
        const f2 = el('div', { className: 'field' }, '<label>Co pokazuje o produkcie</label>');
        const demo = el('input', { type: 'text', value: ev.what_it_demonstrates || '' });
        f2.appendChild(demo);
        const f3 = el('div', { className: 'field' }, '<label>Uwagi</label>');
        const notes = el('input', { type: 'text', value: ev.notes || '' });
        f3.appendChild(notes);
        row.append(grid, f1, f2, f3);
        box.appendChild(row);
        collectors.push(() => {
          Object.assign(ev, { start: Number(a.value), end: Number(b.value), product_visible: pv.checked,
            usable_for_ad: us.checked, what_happens: what.value, what_it_demonstrates: demo.value, notes: notes.value });
        });
      });
    }

    if (Array.isArray(result.claims)) {
      box.appendChild(el('div', { className: 'card__title', textContent: `Twierdzenia ze źródła (${result.claims.length})` }));
      result.claims.forEach((c) => {
        const row = el('div', { className: 'card' });
        const tag = c.quote_found
          ? '<span class="tag tag--ok">cytat jest w tekście</span>'
          : '<span class="tag tag--warn">cytatu nie ma w tekście — sprawdź</span>';
        row.innerHTML = `<div class="btn-row" style="margin-top:0;">${tag}</div>`;
        const f1 = el('div', { className: 'field' }, '<label>Twierdzenie</label>');
        const claim = el('input', { type: 'text', value: c.claim || '' });
        f1.appendChild(claim);
        const f2 = el('div', { className: 'field' }, '<label>Cytat ze źródła</label>');
        const quote = el('textarea', { rows: 2, value: c.quote || '' });
        f2.appendChild(quote);
        const rm = el('label', { className: 'checkbox-row' });
        const del = el('input', { type: 'checkbox' });
        rm.append(del, document.createTextNode('usuń to twierdzenie'));
        row.append(f1, f2, rm);
        box.appendChild(row);
        collectors.push(() => { c.claim = claim.value; c.quote = quote.value; c._delete = del.checked; });
      });
    }

    return {
      node: box,
      collect() {
        collectors.forEach(fn => fn());
        if (Array.isArray(result.claims)) {
          result.claims = result.claims.filter(c => !c._delete).map(({ _delete, ...rest }) => rest);
        }
        return result;
      },
    };
  }

  function factsBlock(item) {
    const rec = item.recognition;
    const facts = (rec && rec.facts) || {};
    const m = item.material;
    const parts = [];
    if (m.kind === 'image' && m.file) {
      parts.push(`<img src="${Api.adsFileUrl(episodeId, m.file)}" alt="" style="max-width:320px;max-height:240px;object-fit:contain;background:#000;">`);
      if (facts.width) parts.push(`<div class="field-hint">${facts.width}×${facts.height} px</div>`);
      if (facts.colors) {
        parts.push('<div class="btn-row">' + facts.colors.map(c =>
          `<span title="${c.hex} · ${(c.share * 100).toFixed(0)}%" style="display:inline-block;width:28px;height:18px;border:1px solid #555;background:${c.hex};"></span>`
        ).join('') + '<span class="field-hint">kolory dominujące</span></div>');
      }
    }
    if (m.kind === 'video' && facts.duration) {
      parts.push(`<div class="field-hint">${fmt(facts.duration)} · klatka co ${facts.sample_every_s} s · `
        + `${facts.has_audio ? 'z dźwiękiem' : 'bez dźwięku'}</div>`);
      parts.push('<div class="btn-row">' + (facts.sheets || []).map(s =>
        `<a href="${Api.adsFileUrl(episodeId, `recognition/${m.id}/${s.file}`)}" target="_blank" rel="noopener"
            title="arkusz widziany przez model">${escapeHtml(s.file)} (${fmt(s.start)}–${fmt(s.end)})</a>`).join(' ') + '</div>');
    }
    if ((m.kind === 'video' || m.kind === 'audio') && facts.transcript && facts.transcript.segments) {
      const lines = facts.transcript.segments.map(s => `${fmt(s.start)}–${fmt(s.end)}: ${s.text}`).join('\n');
      if (lines) parts.push(`<details><summary class="field-hint">Transkrypcja z czasami (${escapeHtml(facts.transcript.language || '?')})</summary><pre class="log-box" style="display:block;">${escapeHtml(lines)}</pre></details>`);
    }
    if (m.kind === 'audio' && facts.duration) parts.push(`<div class="field-hint">${fmt(facts.duration)}</div>`);
    if ((m.kind === 'document' || m.kind === 'url') && facts.text_chars) {
      parts.push(`<div class="field-hint">${escapeHtml(facts.title || '')} · ${facts.text_chars} znaków`
        + `${facts.chunks > 1 ? ` · czytane w ${facts.chunks} częściach` : ''} · `
        + `<a href="${Api.adsTextUrl(episodeId, m.id)}" target="_blank" rel="noopener">pełny tekst</a></div>`);
    }
    return el('div', {}, parts.join(''));
  }

  function statusBadge(item) {
    if (item.status === 'done' && item.stale) return '<span class="tag tag--warn">nieaktualne — zmieniona notatka</span>';
    if (item.status === 'done') return '<span class="tag tag--ok">rozpoznany</span>';
    if (item.status === 'error') return '<span class="tag tag--error">błąd</span>';
    return '<span class="tag">nie rozpoznany</span>';
  }

  function itemCard(item, job) {
    const m = item.material;
    const card = makeCard(`${m.id} · ${KIND_LABEL[m.kind] || m.kind} · ${m.original_name || m.url || ''}`);
    card.querySelector('.card__title').insertAdjacentHTML('beforeend', statusBadge(item));
    if (m.note) card.appendChild(el('div', { className: 'field-hint', textContent: `Notatka: ${m.note}` }));
    const rec = item.recognition;
    if (item.status === 'error') {
      const err = el('pre', { className: 'log-box', textContent: rec.error });
      err.style.display = 'block';
      card.appendChild(err);
    }
    card.appendChild(factsBlock(item));
    let editor = null;
    if (item.status === 'done') {
      editor = resultEditor(rec);
      card.appendChild(editor.node);
      if (rec.model) card.appendChild(el('div', { className: 'field-hint', textContent: `Model: ${rec.model} · ${rec.generated_at}${rec.edited_at ? ` · poprawione ręcznie ${rec.edited_at}` : ''}` }));
    }
    const row = el('div', { className: 'btn-row' });
    if (editor) {
      const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz poprawki' });
      save.addEventListener('click', async () => {
        setBusy(save, true, 'Zapis…');
        try { await Api.adsRecognitionSave(episodeId, m.id, editor.collect()); toast('Zapisano.', 'ok'); await load(); }
        catch (err) { toastError(err); } finally { setBusy(save, false); }
      });
      row.appendChild(save);
    }
    const redo = el('button', { className: 'btn', textContent: item.status === 'missing' ? 'Rozpoznaj ten materiał' : 'Rozpoznaj ponownie' });
    redo.addEventListener('click', () => job.run(() => Api.adsRunRecognize(episodeId, { only: [m.id] })));
    row.appendChild(redo);
    card.appendChild(row);
    return card;
  }

  function approvalCard() {
    const card = makeCard('Zatwierdzenie');
    const ready = data.items.length && data.items.every(i => i.status === 'done');
    card.appendChild(el('div', { className: 'field-hint', textContent: data.approved
      ? `Zatwierdzone ${data.approved}. Zmiana materiałów, notatek lub poprawka wyniku cofa zatwierdzenie.`
      : 'Sprawdź i popraw wyniki, potem zatwierdź. Kolejna karta (Zrozumienie) bierze wersję zatwierdzoną.' }));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: `btn ${data.approved ? '' : 'btn--primary'}`,
      textContent: data.approved ? 'Cofnij zatwierdzenie' : 'Zatwierdź rozpoznanie' });
    btn.disabled = !data.approved && !ready;
    btn.addEventListener('click', async () => {
      try { await Api.adsApprove(episodeId, 'recognition', !data.approved); await load(); }
      catch (err) { toastError(err); }
    });
    row.appendChild(btn);
    if (data.approved) row.insertAdjacentHTML('beforeend', '<span class="tag tag--ok">zatwierdzone</span>');
    card.appendChild(row);
    return card;
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task;
    try {
      task = await Api.adsTask(episodeId);
      data = await Api.adsRecognition(episodeId);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';

    const models = makeCard('Modele dla tego odcinka');
    const grid = el('div', { className: 'field-grid' });
    grid.append(await AdsUI.modelField(episodeId, task, 'vlm', 'Model wizyjny (zdjęcia, nagrania)'),
      await AdsUI.modelField(episodeId, task, 'llm', 'Model tekstowy (dokumenty, strony)'));
    models.appendChild(grid);

    const job = AdsUI.jobCard({
      episodeId, phase: 'AD2', title: 'Rozpoznanie materiałów',
      help: 'Każdy materiał analizowany osobno. Nagrania model ogląda w całości naraz (klatki z czasem z całej '
        + 'długości) i dostaje transkrypcję mowy. Z dokumentów i stron wyciąga twierdzenia razem z dosłownym cytatem.',
      buttons: [
        { label: 'Rozpoznaj nierozpoznane', primary: true, start: () => Api.adsRunRecognize(episodeId) },
        { label: 'Rozpoznaj wszystko od nowa', start: () => Api.adsRunRecognize(episodeId, { force: true }) },
      ],
      onDone: () => load(),
    });

    container.append(models, job.card, approvalCard());
    if (!data.items.length) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: 'Brak materiałów — dodaj je w karcie 1.' }));
    }
    data.items.forEach(item => container.appendChild(itemCard(item, job)));
  }

  registerPanel('ads2', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
