(function () {
  const container = document.getElementById('panel-ads6');
  const { el } = AdsUI;
  let episodeId = null;

  function checkTags(c) {
    const r = c.check;
    if (!r) return '<span class="tag">bez kontroli</span>';
    const tag = r.pass ? '<span class="tag tag--ok">kontrola OK</span>' : '<span class="tag tag--warn">uwagi</span>';
    const notes = [r.notes, r.defects].filter(Boolean).map(escapeHtml).join(' · ');
    return `${tag}${notes ? `<div class="field-hint">${notes}</div>` : ''}`;
  }

  function personCard(p, task, job) {
    const card = makeCard(`${p.id} · ${p.role} (${p.concept_id})`);
    card.appendChild(el('div', { className: 'field-hint', textContent: `Sceny: ${(p.appears_in || []).join(', ') || '—'}` }));
    const f1 = el('div', { className: 'field' }, '<label>Wygląd w tej reklamie</label>');
    const desc = el('textarea', { rows: 3, value: p.description || '' });
    desc.style.fontFamily = 'inherit';
    f1.appendChild(desc);
    const f2 = el('div', { className: 'field' }, '<label>Prompt portretu (Qwen)</label>');
    const prompt = el('textarea', { rows: 3, value: p.portrait_prompt || '' });
    f2.appendChild(prompt);
    const more = el('button', { className: 'btn', textContent: 'Kolejne portrety z tym promptem' });
    more.addEventListener('click', () => job.run(() => Api.adsRunCasting(episodeId,
      { mode: 'portrait', person_id: p.id, prompt: prompt.value })));
    const r1 = el('div', { className: 'btn-row' });
    r1.appendChild(more);
    card.append(f1, f2, r1);

    const chosenFile = (p.chosen || {}).file || null;
    const chosenMat = (p.chosen || {}).material_id || '';
    const grid = el('div', { className: 'btn-row' });
    grid.style.alignItems = 'flex-start';
    const radios = [];
    for (const c of p.candidates || []) {
      const cell = el('label', {});
      cell.style.cssText = 'display:flex;flex-direction:column;gap:4px;width:220px;';
      const radio = el('input', { type: 'radio', name: `pick-${p.id}`, checked: c.file === chosenFile });
      radio.dataset.file = c.file;
      radios.push(radio);
      cell.innerHTML = `<a href="${Api.adsFileUrl(episodeId, c.file)}" target="_blank" rel="noopener">
        <img src="${Api.adsFileUrl(episodeId, c.file)}" alt="" loading="lazy" style="width:220px;height:220px;object-fit:cover;background:#000;"></a>`;
      const row = el('div', { className: 'checkbox-row' });
      row.append(radio, document.createTextNode('wybierz'));
      cell.appendChild(row);
      cell.insertAdjacentHTML('beforeend', checkTags(c));
      grid.appendChild(cell);
    }
    card.appendChild(grid);

    const images = task.materials.filter(m => m.kind === 'image');
    const fm = el('div', { className: 'field' }, '<label>Albo prawdziwa osoba ze zdjęcia z materiałów</label>');
    const matSel = el('select');
    matSel.innerHTML = '<option value="">— nie —</option>' + images.map(m =>
      `<option value="${m.id}">${escapeHtml(m.id)} · ${escapeHtml(m.original_name || '')}</option>`).join('');
    matSel.value = chosenMat;
    fm.appendChild(matSel);
    card.appendChild(fm);

    return {
      card,
      collect: () => {
        const picked = radios.find(r => r.checked);
        const chosen = matSel.value ? { material_id: matSel.value } : (picked ? { file: picked.dataset.file } : null);
        return { ...p, description: desc.value, portrait_prompt: prompt.value, chosen };
      },
    };
  }

  function voiceCard(v, task, options) {
    const card = makeCard(`${v.id} · ${v.speaker} (${(v.concept_ids || []).join(', ')})`);
    if (v.description) card.appendChild(el('div', { className: 'field-hint', textContent: v.description }));
    const grid = el('div', { className: 'field-grid' });
    const fTone = el('div', { className: 'field' }, '<label>Ton</label>');
    const tone = el('select');
    tone.innerHTML = options.tones.map(t => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join('');
    tone.value = v.tone;
    fTone.appendChild(tone);

    const src = v.source || {};
    const fType = el('div', { className: 'field' }, '<label>Źródło głosu</label>');
    const type = el('select');
    type.innerHTML = `<option value="">— wybierz —</option><option value="builtin">głos z opisu (VoxCPM2)</option>
      <option value="material">próbka z materiałów (klon)</option><option value="library">biblioteka src/voices (klon)</option>`;
    type.value = src.type || '';
    fType.appendChild(type);
    const fVal = el('div', { className: 'field' }, '<label>Głos</label>');
    const val = el('select');
    const desc = el('input', { type: 'text', placeholder: 'opis głosu po angielsku, np. a middle-aged man, deep calm voice' });
    desc.value = src.type === 'builtin' ? (src.name || '') : '';
    fVal.append(val, desc);
    const audios = task.materials.filter(m => m.kind === 'audio' || m.kind === 'video');
    const fill = () => {
      const t = type.value;
      val.style.display = t === 'builtin' ? 'none' : '';
      desc.style.display = t === 'builtin' ? '' : 'none';
      const opts = t === 'material' ? audios.map(m => [m.id, `${m.id} · ${m.original_name || ''}`])
        : t === 'library' ? options.library.map(x => [x, x]) : [];
      val.innerHTML = opts.map(([k, l]) => `<option value="${escapeHtml(k)}">${escapeHtml(l)}</option>`).join('');
      const cur = src.type === t ? (src.name || src.material_id || src.file) : '';
      if (cur) val.value = cur;
    };
    type.addEventListener('change', fill);
    fill();
    grid.append(fTone, fType, fVal);
    card.appendChild(grid);

    for (const [lang, prev] of Object.entries(v.previews || {})) {
      const box = el('div', { className: 'field' }, `<label>Próbka ${escapeHtml(lang)} (${prev.duration} s)</label>`);
      box.insertAdjacentHTML('beforeend', `<audio controls preload="none" src="${Api.adsFileUrl(episodeId, prev.file)}&t=${Date.now()}"></audio>
        <div class="field-hint">„${escapeHtml(prev.text)}”</div>`);
      card.appendChild(box);
    }
    return {
      card,
      collect: () => {
        const t = type.value;
        const source = !t ? {} : t === 'builtin' ? { type: t, name: desc.value.trim() }
          : t === 'material' ? { type: t, material_id: val.value } : { type: t, file: val.value };
        return { ...v, tone: tone.value, source };
      },
    };
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task, art, options;
    try {
      task = await Api.adsTask(episodeId);
      art = await Api.adsArtifact(episodeId, 'casting');
      options = await Api.adsVoices();
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const data = art.data;

    const models = makeCard('Modele dla tego odcinka');
    const grid = el('div', { className: 'field-grid' });
    grid.append(await AdsUI.modelField(episodeId, task, 'llm', 'Model tekstowy (plan obsady)'),
      await AdsUI.modelField(episodeId, task, 'vlm', 'Model wizyjny (kontrola portretów)'));
    models.appendChild(grid);
    const job = AdsUI.jobCard({
      episodeId, phase: 'AD6', title: 'Obsada i głos',
      help: 'Model ustala, kto jest na ekranie i jak wygląda w tej reklamie, pisze prompty portretów (referencja '
        + 'twarzy dla wszystkich scen tej osoby) i kto mówi. Portrety: Qwen, losowe seedy, kontrola VLM. '
        + 'Próbki głosów: VoxCPM2, dla głosów z wybranym źródłem (po zmianie źródła uruchom ponownie).',
      buttons: [
        { label: data ? 'Uzupełnij portrety i próbki głosów' : 'Obsada i głos', primary: true,
          start: () => Api.adsRunCasting(episodeId) },
        { label: 'Plan od nowa', start: () => Api.adsRunCasting(episodeId, { mode: 'replan' }) },
        { label: 'Próbki głosów od nowa', start: () => Api.adsRunCasting(episodeId, { mode: 'previews' }) },
      ],
      onDone: () => load(),
    });
    if (!task.approvals.scripts) job.card.insertAdjacentHTML('beforeend', '<div class="field-hint">Najpierw zatwierdź scenariusze (karta 5).</div>');
    container.append(models, job.card, await AdsUI.approvalCard({
      episodeId, stage: 'casting', approvedAt: art.approved,
      ready: !!data && !(data.problems || []).length && data.people.every(p => p.chosen)
        && data.voices.every(v => (v.source || {}).type),
      hint: 'Wybierz portret każdej osoby i źródło każdego głosu, zapisz, odsłuchaj próbki, zatwierdź.',
      onChange: load,
    }));
    if (!data) return;
    if ((data.problems || []).length) {
      const pre = el('pre', { className: 'log-box', textContent: 'Problemy planu:\n' + data.problems.join('\n') });
      pre.style.display = 'block';
      container.appendChild(pre);
    }
    container.appendChild(el('div', { className: 'field-hint', textContent:
      `Kody języków XTTS: ${Object.entries(data.language_codes || {}).map(([k, v]) => `${k} → ${v}`).join(', ')}` }));
    const people = data.people.map(p => personCard(p, task, job));
    const voices = data.voices.map(v => voiceCard(v, task, options));
    if (people.length) container.appendChild(el('div', { className: 'card__title', textContent: 'Osoby na ekranie' }));
    people.forEach(x => container.appendChild(x.card));
    container.appendChild(el('div', { className: 'card__title', textContent: 'Głosy' }));
    voices.forEach(x => container.appendChild(x.card));
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz wybór' });
    row.appendChild(save);
    container.appendChild(row);
    save.addEventListener('click', async () => {
      setBusy(save, true, 'Zapis…');
      try {
        await Api.adsArtifactSave(episodeId, 'casting',
          { ...data, people: people.map(x => x.collect()), voices: voices.map(x => x.collect()) });
        toast('Zapisano. Po zmianie głosu uruchom „Uzupełnij portrety i próbki głosów”.', 'ok');
        await load();
      } catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
  }

  registerPanel('ads6', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
