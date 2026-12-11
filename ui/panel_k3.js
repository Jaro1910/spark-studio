(function () {
  const container = document.getElementById('panel-k3');
  const { el } = ReklamyUI;
  let episodeId = null;

  function list(items, render) {
    const ul = el('ul');
    ul.style.margin = '6px 0 0 18px';
    items.forEach(it => { const li = el('li'); li.style.marginBottom = '6px'; li.innerHTML = render(it); ul.appendChild(li); });
    return ul;
  }

  function resultCard(result, stale) {
    const card = makeCard(`Co model zrozumiał — ${result.model}, ${result.generated_at}`);
    if (stale) {
      card.appendChild(el('div', { className: 'field-hint',
        innerHTML: '<span class="tag tag--warn">nieaktualne</span> Materiały (karta 1 / 2) albo Twoje odpowiedzi zmieniły się po tym przeliczeniu — przelicz.' }));
    }
    const labels = Object.fromEntries((result.sources || []).map(s => [s.id, s.label]));
    const chip = (id) => `<span class="tag" title="${escapeHtml(labels[id] || id)}">${escapeHtml(labels[id] || id)}</span>`;
    const section = (title, node) => {
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(title)}</label>`);
      f.appendChild(node);
      card.appendChild(f);
    };
    section('Podsumowanie', el('div', { textContent: result.summary || '—' }));
    section(`Fakty o produkcie (${result.facts.length}) — każdy ze źródłem`, result.facts.length
      ? list(result.facts, f => `${escapeHtml(f.fact)} ${f.sources.map(chip).join(' ')}`)
      : el('div', { className: 'field-hint', textContent: 'Brak faktów — odpowiedz na pytania albo zaznacz więcej źródeł w karcie 1.' }));
    if (result.rejected_facts.length) {
      section(`Odrzucone przez kod (${result.rejected_facts.length}) — model podał bez prawidłowego źródła, NIE idą dalej`,
        list(result.rejected_facts, f => `<span class="tag tag--error">odrzucony</span> ${escapeHtml(f.fact)}
          <span class="field-hint">(${escapeHtml(f.reason)})</span>`));
    }
    section(`Założenia modelu (${result.assumptions.length}) — wnioski, nie fakty`, result.assumptions.length
      ? list(result.assumptions, a => `<span class="tag tag--warn">założenie</span> ${escapeHtml(a.assumption)}
          <div class="field-hint">${escapeHtml(a.basis)}</div>`)
      : el('div', { className: 'field-hint', textContent: '—' }));
    if (result.video_use) section('Nagrania w reklamie', el('div', { textContent: result.video_use }));
    const src = el('details');
    src.innerHTML = `<summary>Źródła użyte w tym przeliczeniu (${result.sources.length})</summary>`;
    src.appendChild(list(result.sources, s => `<code>${escapeHtml(s.id)}</code> ${escapeHtml(s.label)}
      <span class="field-hint">${s.chars} zn.</span>`));
    card.appendChild(src);
    if ((result.research_results || []).length) {
      const web = el('details');
      web.innerHTML = `<summary>Wyniki research (${result.research_results.length})</summary>`;
      web.appendChild(list(result.research_results, r => `<code>${escapeHtml(r.id)}</code>
        <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener">${escapeHtml(r.title || r.url)}</a>
        <div class="field-hint">„${escapeHtml(r.query)}” — ${escapeHtml(r.snippet)}</div>`));
      card.appendChild(web);
    }
    return card;
  }

  function answersCard(data) {
    const card = makeCard('Pytania modelu i Twoje odpowiedzi');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Odpowiedzi są źródłem faktów przy następnym przeliczeniu. Puste pole = bez odpowiedzi.' }));
    const rows = [];
    const answered = new Set(data.answers.map(a => a.question));
    const open = ((data.result || {}).questions || []).filter(q => !answered.has(q.question));
    open.forEach(q => {
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(q.question)}</label>`);
      if (q.why) f.appendChild(el('div', { className: 'field-hint', textContent: q.why }));
      const ta = el('textarea', { rows: 2 });
      ta.style.fontFamily = 'inherit';
      f.appendChild(ta);
      card.appendChild(f);
      rows.push({ question: q.question, ta });
    });
    if (!open.length) card.appendChild(el('div', { className: 'field-hint', textContent: data.result
      ? 'Brak nowych pytań.' : 'Pytania pojawią się po pierwszym przeliczeniu.' }));
    if (data.answers.length) {
      card.appendChild(el('div', { className: 'card__title', innerHTML: '<span>Twoje odpowiedzi (źródło answer:…)</span>' }));
      data.answers.forEach(a => {
        const f = el('div', { className: 'field' }, `<label><code>answer:${escapeHtml(a.id)}</code> ${escapeHtml(a.question)}</label>`);
        const ta = el('textarea', { rows: 2, value: a.answer });
        ta.style.fontFamily = 'inherit';
        const del = el('button', { className: 'btn', textContent: 'Usuń odpowiedź' });
        const row = { id: a.id, question: a.question, ta };
        del.addEventListener('click', () => { ta.value = ''; f.style.opacity = '0.4'; });
        const delRow = el('div', { className: 'btn-row' });
        delRow.appendChild(del);
        f.append(ta, delRow);
        card.appendChild(f);
        rows.push(row);
      });
    }
    const collect = () => [...rows.filter(r => r.id), ...rows.filter(r => !r.id)]
      .map(r => ({ id: r.id, question: r.question, answer: r.ta.value }));
    return { card, collect };
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      [episode, data] = await Promise.all([Api.reklamyEpisode(episodeId), Api.reklamyUnderstanding(episodeId)]);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    if (!episode.approvals.k2) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 2 (Cięcie wideo).' }));
      return;
    }
    const settings = makeCard('Model i research');
    settings.appendChild(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Model LLM (zrozumienie, koncepcje, scenariusz)'));
    const rRow = el('label', { className: 'checkbox-row' });
    const rBox = el('input', { type: 'checkbox', checked: !!data.research });
    rRow.append(rBox, document.createTextNode(' Research w sieci (SearXNG) — model układa zapytania, wyniki są źródłem web:…'));
    rBox.addEventListener('change', async () => {
      try { await Api.reklamyResearchSet(episodeId, rBox.checked); toast('Zapisano.', 'ok'); }
      catch (err) { rBox.checked = !rBox.checked; toastError(err); }
    });
    settings.appendChild(rRow);

    const answers = answersCard(data);
    const job = ReklamyUI.jobCard({
      episodeId, phase: 'K3', title: 'Zrozumienie materiałów',
      help: 'Model czyta wszystkie materiały zaznaczone jako źródło (pola i pliki karty 1, strona z URL, analizy '
        + 'fragmentów z karty 2, Twoje odpowiedzi) i pokazuje, co zrozumiał. Fakt bez prawidłowego źródła jest odrzucany.',
      buttons: [{
        label: data.result ? 'Zapisz odpowiedzi i przelicz' : 'Zrozum materiały', primary: true,
        start: async () => { await Api.reklamyAnswersSave(episodeId, answers.collect()); return Api.reklamyRunK3(episodeId); },
      }],
      onDone: () => load(),
    });
    container.append(settings, job.card);
    if (data.result) {
      const stale = data.result.k2_rev !== (episode.revisions || {}).k2 || data.result.answers_rev !== data.answers_rev;
      container.appendChild(resultCard(data.result, stale));
    }
    const saveRow = el('div', { className: 'btn-row' });
    const saveBtn = el('button', { className: 'btn', textContent: 'Zapisz odpowiedzi (bez przeliczania)' });
    saveBtn.addEventListener('click', async () => {
      try { await Api.reklamyAnswersSave(episodeId, answers.collect()); toast('Odpowiedzi zapisane.', 'ok'); load(); }
      catch (err) { toastError(err); }
    });
    saveRow.appendChild(saveBtn);
    answers.card.appendChild(saveRow);
    container.appendChild(answers.card);
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k3', approvedAt: episode.approvals.k3,
      hint: 'Zatwierdź, gdy fakty i założenia się zgadzają. Karta 4 (Koncepcje) opiera się tylko na zatwierdzonym zrozumieniu.',
      onChange: load,
    }));
  }

  registerPanel('k3', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
