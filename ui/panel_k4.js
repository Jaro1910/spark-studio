(function () {
  const container = document.getElementById('panel-k4');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const PART_LABELS = {
    title: 'Tytuł roboczy', hook: 'Hook (słowa na początku, w języku reklamy)', hook_visual: 'Co widać na początku',
    idea: 'Pomysł', flow: 'Przebieg', cast: 'Kto występuje', cta: 'CTA (w języku reklamy)', why: 'Dlaczego zadziała',
    video: 'Fragmenty wideo', facts: 'Fakty',
  };

  function textarea(value, rows = 2) {
    const ta = el('textarea', { rows, value: value || '' });
    ta.style.fontFamily = 'inherit';
    return ta;
  }

  function hooksCard(hooks) {
    const card = makeCard('Przykłady hooków — jedna lista dla wszystkich reklam');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Jeden hook w linii. Model dostaje je jako wzory uniwersalnych, psychologicznych hooków i dopasowuje do produktu.' }));
    const ta = textarea(hooks.join('\n'), Math.max(6, hooks.length + 1));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn', textContent: 'Zapisz listę hooków' });
    btn.addEventListener('click', async () => {
      try {
        const res = await Api.reklamyHooksSave(ta.value.split('\n'));
        ta.value = res.hooks.join('\n');
        toast('Lista hooków zapisana.', 'ok');
      } catch (err) { toastError(err); }
    });
    row.appendChild(btn);
    const f = el('div', { className: 'field' });
    f.appendChild(ta);
    card.append(f, row);
    return card;
  }

  function checkList(options, selected) {
    const box = el('div');
    const inputs = options.map(o => {
      const row = el('label', { className: 'checkbox-row' });
      const cb = el('input', { type: 'checkbox', checked: selected.includes(o.id) });
      cb.dataset.id = o.id;
      row.append(cb, el('span', { innerHTML: ` <code>${escapeHtml(o.id)}</code> ${escapeHtml(o.text)}` }));
      box.appendChild(row);
      return cb;
    });
    if (!options.length) box.appendChild(el('div', { className: 'field-hint', textContent: '—' }));
    return { node: box, get: () => inputs.filter(i => i.checked).map(i => i.dataset.id) };
  }

  function reviewBlock(concept, onRevise) {
    const box = el('div', { className: 'card' });
    box.style.marginTop = '8px';
    const rv = concept.review;
    if (!rv) {
      box.appendChild(el('div', { className: 'field-hint', textContent: 'Bez oceny krytyka — „Oceń krytykiem”.' }));
    } else {
      const stale = rv.stale || rv.version !== concept.version;
      const tag = (s) => `<span class="tag ${s == null ? '' : s >= 7 ? 'tag--ok' : s >= 5 ? 'tag--warn' : 'tag--error'}">${s ?? '?'}/10</span>`;
      box.insertAdjacentHTML('beforeend', `<div class="card__title"><span>Krytyk — ${escapeHtml(rv.model)}</span>
        ${stale ? '<span class="tag tag--warn">ocena nieaktualna — koncepcja zmieniona</span>' : ''}</div>
        <div class="field"><label>Chwytliwość ${tag(rv.catchiness.score)}</label><div>${escapeHtml(rv.catchiness.comment)}</div></div>
        <div class="field"><label>Spójność informacji ${tag(rv.consistency.score)}</label><div>${escapeHtml(rv.consistency.comment)}</div></div>`);
    }
    const remarks = (rv && rv.remarks) || [];
    const boxes = remarks.map((r, i) => {
      const row = el('label', { className: 'checkbox-row' });
      const cb = el('input', { type: 'checkbox' });
      cb.dataset.i = i;
      row.append(cb, el('span', { innerHTML: ` <span class="tag">${escapeHtml(PART_LABELS[r.part] || r.part)}</span>
        ${escapeHtml(r.problem)} <span class="field-hint">→ ${escapeHtml(r.suggestion)}</span>` }));
      box.appendChild(row);
      return cb;
    });
    const f = el('div', { className: 'field' }, '<label>Twoje wytyczne do poprawki (opcjonalnie)</label>');
    const guide = textarea('', 2);
    f.appendChild(guide);
    box.appendChild(f);
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Popraw zaznaczone' });
    btn.addEventListener('click', () => onRevise(boxes.filter(b => b.checked).map(b => +b.dataset.i), guide.value.trim()));
    row.appendChild(btn);
    box.appendChild(row);
    return box;
  }

  function conceptCard(concept, chosen, factOptions, videoOptions) {
    const isChosen = chosen === concept.id;
    const card = makeCard(`${concept.id} · ${concept.title || 'bez tytułu'} · wersja ${concept.version}`);
    if (isChosen) card.style.borderColor = 'var(--ok, #3fb950)';
    const top = el('div', { className: 'btn-row' });
    top.style.marginTop = '0';
    const chooseBtn = el('button', { className: `btn ${isChosen ? '' : 'btn--primary'}`,
      textContent: isChosen ? 'Wybrana — odznacz' : 'Wybierz tę koncepcję' });
    chooseBtn.addEventListener('click', async () => {
      try { await Api.reklamyConceptChoose(episodeId, isChosen ? null : concept.id); load(); } catch (err) { toastError(err); }
    });
    top.appendChild(chooseBtn);
    if (isChosen) top.insertAdjacentHTML('beforeend', '<span class="tag tag--ok">wybrana</span>');
    card.appendChild(top);
    (concept.problems || []).forEach(p => card.appendChild(el('div', { className: 'field-hint',
      innerHTML: `<span class="tag tag--warn">kod</span> ${escapeHtml(p)}` })));

    const inputs = {};
    for (const key of ['title', 'hook', 'hook_visual', 'idea', 'flow', 'cast', 'cta', 'why']) {
      const f = el('div', { className: 'field' }, `<label>${PART_LABELS[key]}</label>`);
      inputs[key] = textarea(concept[key], key === 'title' ? 1 : key === 'flow' ? 4 : 2);
      f.appendChild(inputs[key]);
      card.appendChild(f);
    }
    const lists = {};
    for (const [key, options] of [['video', videoOptions], ['facts', factOptions]]) {
      const f = el('div', { className: 'field' }, `<label>${PART_LABELS[key]}</label>`);
      lists[key] = checkList(options, concept[key] || []);
      f.appendChild(lists[key].node);
      card.appendChild(f);
    }
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz edycję' });
    save.addEventListener('click', async () => {
      const fields = Object.fromEntries(Object.entries(inputs).map(([k, ta]) => [k, ta.value]));
      fields.video = lists.video.get();
      fields.facts = lists.facts.get();
      try { await Api.reklamyConceptEdit(episodeId, concept.id, fields); toast('Koncepcja zapisana.', 'ok'); load(); }
      catch (err) { toastError(err); }
    });
    const del = el('button', { className: 'btn', textContent: 'Usuń koncepcję' });
    del.addEventListener('click', async () => {
      if (!confirm(`Usunąć ${concept.id}?`)) return;
      try { await Api.reklamyConceptDelete(episodeId, concept.id); load(); } catch (err) { toastError(err); }
    });
    row.append(save, del);
    card.appendChild(row);
    card.appendChild(reviewBlock(concept, (remarks, guidelines) => {
      if (!remarks.length && !guidelines) { toast('Zaznacz uwagi albo wpisz wytyczne.', 'error'); return; }
      job.run(() => Api.reklamyRunK4(episodeId, { mode: 'revise', concept: concept.id, remarks, guidelines }));
    }));
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data, hooks, und;
    try {
      [episode, data, hooks, und] = await Promise.all([Api.reklamyEpisode(episodeId), Api.reklamyConcepts(episodeId),
        Api.reklamyHooks(), Api.reklamyUnderstanding(episodeId)]);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    if (!episode.approvals.k3) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 3 (Zrozumienie).' }));
      return;
    }
    const result = und.result || {};
    const factOptions = (result.facts || []).map((f, i) => ({ id: `F${i + 1}`, text: f.fact }));
    const videoOptions = (result.sources || []).filter(s => s.id.startsWith('video:')).map(s => ({ id: s.id, text: s.label }));

    const models = makeCard('Modele');
    models.append(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Generator koncepcji (LLM)'),
      await ReklamyUI.modelSelect(episodeId, episode, 'critic', 'Krytyk — osobny model'));

    const guideField = el('div', { className: 'field' }, '<label>Wytyczne do generowania (opcjonalnie)</label>');
    const guide = textarea('', 2);
    guideField.appendChild(guide);
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K4', title: 'Koncepcje',
      help: 'Generator proponuje koncepcje (liczbę ustala sam) na podstawie zatwierdzonego zrozumienia, fragmentów wideo '
        + 'i listy hooków. Krytyk od razu ocenia chwytliwość i spójność informacji.',
      buttons: [
        { label: data.concepts.length ? 'Nowe koncepcje (zastąp obecne)' : 'Wygeneruj koncepcje', primary: true,
          start: () => {
            if (data.concepts.length && !confirm('Obecne koncepcje zostaną zastąpione nowymi. Kontynuować?')) {
              return Promise.reject(new Error('Anulowano.'));
            }
            return Api.reklamyRunK4(episodeId, { mode: 'new', guidelines: guide.value.trim() });
          } },
        { label: 'Wygeneruj więcej', start: () => Api.reklamyRunK4(episodeId, { mode: 'more', guidelines: guide.value.trim() }) },
        { label: 'Oceń krytykiem (bez aktualnej oceny)', start: () => Api.reklamyRunK4(episodeId, { mode: 'critic' }) },
      ],
      onDone: () => load(),
    });
    job.card.insertBefore(guideField, job.card.querySelector('.btn-row'));
    container.append(models, hooksCard(hooks.hooks), job.card);

    if (data.concepts.length && data.k3_rev !== (episode.revisions || {}).k3) {
      container.appendChild(el('div', { className: 'panel-empty',
        innerHTML: '<span class="tag tag--warn">nieaktualne</span> Zrozumienie (karta 3) zmieniło się — wygeneruj koncepcje od nowa.' }));
    }
    data.concepts.forEach(c => container.appendChild(conceptCard(c, data.chosen, factOptions, videoOptions)));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k4', approvedAt: episode.approvals.k4,
      hint: 'Wybierz jedną koncepcję i zatwierdź. Karta 5 (Scenariusz) pisze scenariusz z wybranej koncepcji.',
      onChange: load,
    }));
  }

  registerPanel('k4', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
