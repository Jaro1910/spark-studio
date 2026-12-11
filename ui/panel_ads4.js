(function () {
  const container = document.getElementById('panel-ads4');
  const { el } = AdsUI;
  let episodeId = null;

  const LABELS = {
    title: 'Tytuł', idea: 'Pomysł', why_it_works: 'Dlaczego zadziała', story: 'Przebieg reklamy',
    visual_world: 'Świat wizualny', places: 'Miejsca', set_design: 'Scenografia', time_of_day: 'Pora dnia',
    light: 'Światło', palette: 'Paleta', image_style: 'Styl obrazu', cast: 'Obsada', role: 'Rola',
    description: 'Wygląd i sposób bycia', voice: 'Głos', music_and_sound: 'Muzyka i dźwięk', cta: 'CTA',
    brand_elements: 'Elementy marki', claims_used: 'Twierdzenia (id z karty 3)',
    uses_materials: 'Użyte materiały (id)', length_and_formats: 'Długość i formaty', hooks: 'Hooki',
    language: 'Język', spoken: 'Słyszymy', on_screen: 'Na ekranie', visual: 'Widzimy', why: 'Dlaczego działa',
  };
  const HIDDEN = ['id', 'selected', 'review', 'problems', 'history'];

  function reviewBlock(c) {
    const r = c.review;
    if (!r) return el('div', { className: 'field-hint', textContent: 'Brak recenzji krytyka.' });
    const hooks = c.hooks || [];
    const box = el('div', { className: 'card' });
    const verdict = r.verdict === 'ok' ? '<span class="tag tag--ok">krytyk: OK</span>'
      : '<span class="tag tag--warn">krytyk: do poprawy</span>';
    const hookRows = (r.hooks || []).map((h) => {
      const hook = hooks[(Number(h.index) || 0) - 1] || {};
      return `<div class="field-hint">${h.pass ? '<span class="tag tag--ok">hook OK</span>' : '<span class="tag tag--error">hook odrzucony</span>'}
        „${escapeHtml(hook.spoken || hook.on_screen || `#${h.index}`)}” — ${escapeHtml(h.reason || '')}</div>`;
    }).join('');
    const line = (label, text) => (text ? `<div class="field-hint"><b>${label}:</b> ${escapeHtml(text)}</div>` : '');
    box.innerHTML = `<div class="btn-row" style="margin-top:0;">${verdict}</div>${hookRows}
      ${line('Fakty', r.facts)}${line('Wykonalność', r.feasibility)}${line('Różnorodność', r.distinct)}
      ${(r.notes || []).filter(Boolean).map(n => `<div class="field-hint">• ${escapeHtml(n)}</div>`).join('')}`;
    return box;
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task, art;
    try {
      task = await Api.adsTask(episodeId);
      art = await Api.adsArtifact(episodeId, 'concepts');
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const data = art.data;
    const concepts = (data && data.concepts) || [];

    const models = makeCard('Modele dla tego odcinka');
    const grid = el('div', { className: 'field-grid' });
    grid.append(await AdsUI.modelField(episodeId, task, 'llm', 'Twórca (koncepcje)'),
      await AdsUI.modelField(episodeId, task, 'critic', 'Krytyk'));
    models.appendChild(grid);

    const dirField = el('div', { className: 'field' }, '<label>Kierunek (opcjonalnie) — np. co ma być inne w kolejnych koncepcjach</label>');
    const direction = el('textarea', { rows: 2 });
    direction.style.fontFamily = 'inherit';
    dirField.appendChild(direction);
    const job = AdsUI.jobCard({
      episodeId, phase: 'AD4', title: 'Koncepcje',
      help: 'Model proponuje tyle koncepcji, ile uważa za naprawdę różne. Krytyk sprawdza hooki (czy widz od razu '
        + 'rozumie, o co chodzi), fakty, wykonalność i różnorodność; autor poprawia, krytyk pisze końcową recenzję.',
      buttons: [
        { label: concepts.length ? 'Nowe koncepcje (zastąp obecne)' : 'Zaproponuj koncepcje', primary: !concepts.length,
          start: () => {
            if (concepts.length && !confirm('Zastąpić wszystkie obecne koncepcje nowymi?')) return Promise.resolve(null);
            return Api.adsRunConcepts(episodeId, { mode: 'new', direction: direction.value });
          } },
        { label: 'Więcej koncepcji', primary: !!concepts.length,
          start: () => Api.adsRunConcepts(episodeId, { mode: 'more', direction: direction.value }) },
      ],
      onDone: () => load(),
    });
    job.card.insertBefore(dirField, job.card.querySelector('.btn-row'));
    if (!task.approvals.understanding) {
      job.card.insertAdjacentHTML('beforeend', '<div class="field-hint">Najpierw zatwierdź kartę 3 (Zrozumienie).</div>');
    }
    container.append(models, job.card, await AdsUI.approvalCard({
      episodeId, stage: 'concepts', approvedAt: art.approved, ready: concepts.some(c => c.selected),
      hint: 'Zaznacz koncepcje do realizacji („realizujemy”), zapisz i zatwierdź. Scenariusze (karta 5) powstaną dla zatwierdzonych.',
      onChange: load,
    }));
    if (!concepts.length) return;

    const editors = [];
    const saveAll = async (button) => {
      setBusy(button, true, 'Zapis…');
      try {
        const updated = editors.map(e => ({ ...e.concept, ...e.editor.collect(), selected: e.pick.checked }));
        await Api.adsArtifactSave(episodeId, 'concepts', { ...data, concepts: updated });
        toast('Koncepcje zapisane.', 'ok');
        await load();
      } catch (err) { toastError(err); } finally { setBusy(button, false); }
    };

    for (const c of concepts) {
      const card = makeCard(`${c.id} · ${c.title || ''}`);
      const pickRow = el('label', { className: 'checkbox-row' });
      const pick = el('input', { type: 'checkbox', checked: !!c.selected });
      pickRow.append(pick, document.createTextNode('realizujemy tę koncepcję'));
      card.appendChild(pickRow);
      if ((c.problems || []).length) {
        const pre = el('pre', { className: 'log-box', textContent: c.problems.join('\n') });
        pre.style.display = 'block';
        card.appendChild(pre);
      }
      card.appendChild(reviewBlock(c));
      const editor = AdsUI.objectEditor(c, { labels: LABELS, hidden: HIDDEN });
      card.appendChild(editor.node);
      editors.push({ concept: c, editor, pick });

      const redoField = el('div', { className: 'field' }, '<label>Kierunek przepisania (opcjonalnie)</label>');
      const redoDir = el('input', { type: 'text' });
      redoField.appendChild(redoDir);
      const row = el('div', { className: 'btn-row' });
      const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz zmiany i wybór' });
      const redo = el('button', { className: 'btn', textContent: 'Przepisz tę koncepcję' });
      save.addEventListener('click', () => saveAll(save));
      redo.addEventListener('click', () => job.run(() => Api.adsRunConcepts(episodeId,
        { mode: 'redo', concept_id: c.id, direction: redoDir.value })));
      row.append(save, redo);
      card.append(redoField, row);
      container.appendChild(card);
    }
    container.appendChild(el('div', { className: 'field-hint', textContent:
      `Twórca: ${data.model} · krytyk: ${data.critic_model} · ${data.generated_at}${data.edited_at ? ` · poprawione ręcznie ${data.edited_at}` : ''}` }));
  }

  registerPanel('ads4', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
