(function () {
  const container = document.getElementById('panel-ads3');
  const { el, CHECK_TAG } = AdsUI;
  let episodeId = null;

  const LABELS = {
    product: 'Produkt', what_it_is: 'Czym jest', brand: 'Marka', names: 'Nazwy', how_it_works: 'Jak działa',
    offer_and_price: 'Oferta i cena', audience: 'Dla kogo', problem_it_solves: 'Jaki problem rozwiązuje',
    visual_inventory: 'Co materiały dają reklamie wizualnie', material_id: 'Materiał',
    what_it_gives_the_ad: 'Co daje reklamie', not_shown: 'Czego materiały nie pokazują',
    task_reading: 'Jak model rozumie zadanie', goal: 'Cel', platforms: 'Platformy', formats: 'Formaty',
    languages: 'Języki', length: 'Długość', must_include: 'Musi się znaleźć', must_avoid: 'Unikać', other: 'Inne',
    tone: 'Ton marki', colors: 'Kolory marki', hex: 'Kolor (#RRGGBB)', source: 'Skąd', website: 'Strona www',
    contact: 'Kontakt',
  };

  function questionsCard(u) {
    const card = makeCard(`Pytania modelu (${u.questions.length})`);
    if (!u.questions.length) {
      card.appendChild(el('div', { className: 'field-hint', textContent: 'Model nie ma pytań.' }));
    } else {
      card.appendChild(el('div', { className: 'field-hint', textContent:
        'Odpowiedz, zapisz i uruchom kartę ponownie — model uwzględni odpowiedzi. Pytania oznaczone '
        + '„blokuje” są według modelu niezbędne do zrobienia reklamy.' }));
    }
    const inputs = u.questions.map((q) => {
      const box = el('div', { className: 'card' });
      box.innerHTML = `<div class="btn-row" style="margin-top:0;"><strong>${escapeHtml(q.question)}</strong>
        ${q.blocking ? '<span class="tag tag--error">blokuje</span>' : ''}</div>
        <div class="field-hint">${escapeHtml(q.why || '')}</div>`;
      const ta = el('textarea', { rows: 2, value: q.answer || '', placeholder: 'Twoja odpowiedź' });
      ta.style.fontFamily = 'inherit';
      const f = el('div', { className: 'field' });
      f.appendChild(ta);
      box.appendChild(f);
      card.appendChild(box);
      return ta;
    });
    if ((u.answered || []).length) {
      const det = el('details');
      det.innerHTML = `<summary class="field-hint">Wcześniejsze odpowiedzi (${u.answered.length})</summary>`
        + u.answered.map(a => `<div class="field-hint"><b>${escapeHtml(a.question)}</b> — ${escapeHtml(a.answer)}</div>`).join('');
      card.appendChild(det);
    }
    return { card, collect: () => u.questions.map((q, i) => ({ ...q, answer: inputs[i].value.trim() })) };
  }

  function claimsCard(u, task) {
    const names = Object.fromEntries(task.materials.map(m => [m.id, m.original_name || m.url || m.id]));
    const card = makeCard(`Twierdzenia o produkcie (${u.claims.length})`);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Tylko te twierdzenia mogą trafić do reklamy. Sprawdź dowody oznaczone na żółto i czerwono; usuń, co nieprawdziwe.' }));
    const rows = u.claims.map((c) => {
      const box = el('div', { className: 'card' });
      box.innerHTML = `<div class="btn-row" style="margin-top:0;"><strong>${escapeHtml(c.id)}</strong></div>`;
      const f = el('div', { className: 'field' });
      const inp = el('input', { type: 'text', value: c.claim });
      f.appendChild(inp);
      box.appendChild(f);
      box.insertAdjacentHTML('beforeend', (c.sources || []).map(s =>
        `<div class="field-hint" style="margin-top:6px;">${CHECK_TAG[s.check] || ''} <b>${escapeHtml(s.material_id)}</b>
         (${escapeHtml(names[s.material_id] || '')}): „${escapeHtml(s.evidence)}”</div>`).join(''));
      const rm = el('label', { className: 'checkbox-row' });
      const del = el('input', { type: 'checkbox' });
      rm.append(del, document.createTextNode('usuń to twierdzenie'));
      box.appendChild(rm);
      card.appendChild(box);
      return { c, inp, del };
    });
    return { card, collect: () => rows.filter(r => !r.del.checked).map(r => ({ ...r.c, claim: r.inp.value.trim() })) };
  }

  function researchCard(res) {
    const card = makeCard('Research w sieci (kontekst, nie fakty o produkcie)');
    if (!res || !res.needed) {
      card.appendChild(el('div', { className: 'field-hint', textContent:
        `Model uznał, że research nie jest potrzebny. ${res && res.purpose ? res.purpose : ''}` }));
      return card;
    }
    card.appendChild(el('div', { className: 'field-hint', textContent: `Cel: ${res.purpose}` }));
    const q = (res.queries || []).map(x => `<div class="field-hint"><b>${escapeHtml(x.query)}</b>: `
      + (x.results || []).map(r => `<a href="${escapeHtml(r.url)}" target="_blank" rel="noopener">${escapeHtml(r.title || r.url)}</a>`).join(' · ')
      + '</div>').join('');
    card.insertAdjacentHTML('beforeend', q);
    card.insertAdjacentHTML('beforeend', (res.findings || []).map(f =>
      `<div class="card" style="margin:8px 0;">${escapeHtml(f.finding)}<div class="field-hint">
        ${f.quote_found ? '<span class="tag tag--ok">cytat jest na stronie</span>' : '<span class="tag tag--warn">cytatu nie ma na stronie</span>'}
        <a href="${escapeHtml(f.url)}" target="_blank" rel="noopener">${escapeHtml(f.title || f.url)}</a></div></div>`).join(''));
    if ((res.errors || []).length) {
      const err = el('pre', { className: 'log-box', textContent: res.errors.join('\n') });
      err.style.display = 'block';
      card.appendChild(err);
    }
    return card;
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task, art;
    try {
      task = await Api.adsTask(episodeId);
      art = await Api.adsArtifact(episodeId, 'understanding');
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const u = art.data;

    const models = makeCard('Model dla tego odcinka');
    models.appendChild(await AdsUI.modelField(episodeId, task, 'llm', 'Model tekstowy (twórca)'));

    const job = AdsUI.jobCard({
      episodeId, phase: 'AD3', title: 'Zrozumienie',
      help: 'Model łączy rozpoznane materiały i zadanie w jeden dokument: czym jest produkt, dla kogo, jakie '
        + 'twierdzenia mają dowód w materiałach, jak rozumie zadanie. Sam decyduje, czy potrzebuje researchu w sieci. '
        + 'Ponowne uruchomienie bierze pod uwagę Twoje odpowiedzi na pytania.',
      buttons: [
        { label: u ? 'Uruchom ponownie (z odpowiedziami)' : 'Zbuduj zrozumienie', primary: true,
          start: () => Api.adsRunUnderstand(episodeId) },
        { label: 'Uruchom z nowym researchem', start: () => Api.adsRunUnderstand(episodeId, { research: true }) },
      ],
      onDone: () => load(),
    });
    if (!task.approvals.recognition) {
      job.card.insertAdjacentHTML('beforeend', '<div class="field-hint">Najpierw zatwierdź kartę 2 (Rozpoznanie).</div>');
    }
    container.append(models, job.card, await AdsUI.approvalCard({
      episodeId, stage: 'understanding', approvedAt: art.approved, ready: !!u,
      hint: 'Popraw dokument i odpowiedz na pytania, potem zatwierdź. Koncepcje (karta 4) powstają z wersji zatwierdzonej.',
      onChange: load,
    }));
    if (!u) return;

    if ((u.open_problems || []).length) {
      const warn = makeCard('Problemy, których model nie poprawił');
      const pre = el('pre', { className: 'log-box', textContent: u.open_problems.join('\n') });
      pre.style.display = 'block';
      warn.appendChild(pre);
      container.appendChild(warn);
    }
    const questions = questionsCard(u);
    const claims = claimsCard(u, task);
    const rest = { product: u.product, audience: u.audience, problem_it_solves: u.problem_it_solves,
      visual_inventory: u.visual_inventory, not_shown: u.not_shown, task_reading: u.task_reading, brand: u.brand };
    const editor = AdsUI.objectEditor(rest, { labels: LABELS });
    const doc = makeCard('Dokument');
    doc.appendChild(editor.node);
    const saveRow = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz odpowiedzi i poprawki' });
    saveRow.appendChild(save);
    save.addEventListener('click', async () => {
      setBusy(save, true, 'Zapis…');
      try {
        const data = { ...u, ...editor.collect(), claims: claims.collect(), questions: questions.collect() };
        await Api.adsArtifactSave(episodeId, 'understanding', data);
        toast('Zapisano. Odpowiedzi model uwzględni po ponownym uruchomieniu.', 'ok');
        await load();
      } catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
    container.append(questions.card, claims.card, doc, saveRow, researchCard(u.research));
    container.appendChild(el('div', { className: 'field-hint', textContent: `Model: ${u.model} · ${u.generated_at}`
      + (u.edited_at ? ` · poprawione ręcznie ${u.edited_at}` : '') }));
  }

  registerPanel('ads3', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
