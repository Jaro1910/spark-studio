(function () {
  const container = document.getElementById('panel-ads5');
  const { el } = AdsUI;
  let episodeId = null;

  const SOURCE_LABEL = {
    footage: 'fragment nagrania', product_in_scene: 'prawdziwy produkt w scenie',
    generated: 'scena generowana', talking_person: 'osoba mówi do kamery',
  };
  const LABELS = {
    scenes: 'Sceny', notes: 'Uwagi dla produkcji', purpose: 'Po co ta scena', picture: 'Co widać',
    action: 'Co się dzieje w kadrze', camera: 'Kamera', source: 'Źródło obrazu',
    type: 'Rodzaj (footage | product_in_scene | generated | talking_person)', material_id: 'Materiał (id)',
    from: 'Od (s)', to: 'Do (s)', cast_role: 'Rola z obsady', brand_elements: 'Elementy marki',
    element: 'Element', text: 'Teksty (per język)', claims: 'Twierdzenia (id)', sound: 'Dźwięki',
    music: 'Muzyka', transition_in: 'Wejście sceny', duration_s: 'Czas (s, szacunek)', is_cta: 'to jest CTA',
    voice: 'Głos', speaker: 'Kto mówi', line: 'Kwestia', on_screen: 'Tekst na ekranie',
  };

  const fmt = (x) => `${Number(x || 0).toFixed(1)} s`;

  function reviewBlock(r) {
    if (!r) return el('div', { className: 'field-hint', textContent: 'Brak recenzji krytyka.' });
    const line = (label, text) => (text ? `<div class="field-hint"><b>${label}:</b> ${escapeHtml(text)}</div>` : '');
    const hook = r.hook || {};
    const box = el('div', { className: 'card' });
    box.innerHTML = `<div class="btn-row" style="margin-top:0;">
        ${r.verdict === 'ok' ? '<span class="tag tag--ok">krytyk: OK</span>' : '<span class="tag tag--warn">krytyk: do poprawy</span>'}
        ${hook.pass ? '<span class="tag tag--ok">hook OK</span>' : '<span class="tag tag--error">hook odrzucony</span>'}</div>
      ${line('Hook', hook.reason)}${line('Historia', r.story)}${line('Fakty', r.facts)}
      ${line('Wykonalność', r.feasibility)}${line('CTA', r.cta)}${line('Język', r.language)}
      ${(r.scenes || []).filter(x => x.problem).map(x => `<div class="field-hint">• <b>${escapeHtml(x.scene_id)}</b>: ${escapeHtml(x.problem)}</div>`).join('')}
      ${(r.notes || []).filter(Boolean).map(n => `<div class="field-hint">• ${escapeHtml(n)}</div>`).join('')}`;
    return box;
  }

  function scenePreview(sc, script, media) {
    const src = sc.source || {};
    const box = el('div', { className: 'card' });
    let pics = '';
    if (src.type === 'footage' && media.frames[src.material_id]) {
      const { frames, times } = media.frames[src.material_id];
      const near = (t) => times.reduce((b, x) => (Math.abs(x - t) < Math.abs(b - t) ? x : b), times[0]);
      const img = (t) => `<img src="${Api.adsFileUrl(episodeId, `recognition/${src.material_id}/${frames[near(t).toFixed(2)]}`)}"
        alt="" loading="lazy" style="width:24%;height:100px;object-fit:cover;background:#000;">`;
      pics = `<div style="display:flex;gap:1%;">${img(Number(src.from))}${img((Number(src.from) + Number(src.to)) / 2)}${img(Number(src.to))}</div>`;
    } else if (src.type === 'product_in_scene' && media.images[src.material_id]) {
      pics = `<img src="${Api.adsFileUrl(episodeId, media.images[src.material_id])}" alt="" style="height:100px;object-fit:contain;background:#000;">`;
    }
    const where = src.type === 'footage' ? ` ${escapeHtml(src.material_id)} ${fmt(src.from)}–${fmt(src.to)}`
      : src.type === 'product_in_scene' ? ` ${escapeHtml(src.material_id)}`
      : src.type === 'talking_person' ? ` ${escapeHtml(src.cast_role || src.material_id || '')}` : '';
    const texts = script.languages.map((lang) => {
      const t = (sc.text || {})[lang] || {};
      const voice = (t.voice || []).map(v => `<div><i>${escapeHtml(v.speaker || '')}:</i> ${escapeHtml(v.line || '')}</div>`).join('');
      return `<div class="field-hint" style="margin-top:6px;"><b>${escapeHtml(lang)}</b>${voice}
        ${t.on_screen ? `<div>na ekranie: „${escapeHtml(t.on_screen)}”</div>` : ''}</div>`;
    }).join('');
    box.innerHTML = `<div class="btn-row" style="margin-top:0;"><strong>${escapeHtml(sc.id)}</strong>
        <span class="tag">${escapeHtml(SOURCE_LABEL[src.type] || src.type || '?')}${where}</span>
        <span class="field-hint">~${fmt(sc.duration_s)}</span>
        ${sc.is_cta ? '<span class="tag tag--ok">CTA</span>' : ''}</div>
      ${pics}
      <div style="margin-top:6px;">${escapeHtml(sc.picture || '')}</div>
      <div class="field-hint">${escapeHtml(sc.action || '')}${sc.camera ? ` · kamera: ${escapeHtml(sc.camera)}` : ''}</div>
      ${texts}`;
    return box;
  }

  async function mediaIndex() {
    const rec = await Api.adsRecognition(episodeId);
    const frames = {}; const images = {};
    for (const item of rec.items) {
      const m = item.material;
      const f = ((item.recognition || {}).facts || {}).frames;
      if (m.kind === 'video' && f) frames[m.id] = { frames: f, times: Object.keys(f).map(Number).sort((a, b) => a - b) };
      if (m.kind === 'image' && m.file) images[m.id] = m.file;
    }
    return { frames, images };
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task, art, media;
    try {
      task = await Api.adsTask(episodeId);
      art = await Api.adsArtifact(episodeId, 'scripts');
      media = await mediaIndex();
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const data = art.data;
    const scripts = (data && data.scripts) || [];

    const models = makeCard('Modele dla tego odcinka');
    const grid = el('div', { className: 'field-grid' });
    grid.append(await AdsUI.modelField(episodeId, task, 'llm', 'Twórca (scenariusze)'),
      await AdsUI.modelField(episodeId, task, 'critic', 'Krytyk'));
    models.appendChild(grid);

    const job = AdsUI.jobCard({
      episodeId, phase: 'AD5', title: 'Scenariusze',
      help: 'Jeden scenariusz na wybraną koncepcję. Liczbę i długość scen ustala model; sceny są wspólne dla '
        + 'wszystkich języków, teksty są w każdym języku osobno. Kod sprawdza tylko wykonalność (materiały, zakresy '
        + 'nagrań, obsada, twierdzenia); krytyk ocenia hook, historię, fakty, CTA i język.',
      buttons: [{ label: scripts.length ? 'Napisz od nowa (wszystkie)' : 'Napisz scenariusze', primary: !scripts.length,
        start: () => {
          if (scripts.length && !confirm('Zastąpić wszystkie scenariusze nowymi?')) return Promise.resolve(null);
          return Api.adsRunScripts(episodeId, {});
        } }],
      onDone: () => load(),
    });
    if (!task.approvals.concepts) {
      job.card.insertAdjacentHTML('beforeend', '<div class="field-hint">Najpierw zatwierdź wybór koncepcji (karta 4).</div>');
    }
    container.append(models, job.card, await AdsUI.approvalCard({
      episodeId, stage: 'scripts', approvedAt: art.approved,
      ready: scripts.length && scripts.every(s => !(s.problems || []).length),
      hint: 'Sprawdź sceny i teksty, popraw albo przepisz z kierunkiem, potem zatwierdź. Scenariusz z problemami '
        + 'technicznymi (czerwone) nie może być zatwierdzony.',
      onChange: load,
    }));

    for (const s of scripts) {
      const total = (s.scenes || []).reduce((a, x) => a + Number(x.duration_s || 0), 0);
      const card = makeCard(`${s.id} · ${s.title || ''} · ${s.languages.join(', ')} · scen ${s.scenes.length} · ~${fmt(total)}`);
      if ((s.problems || []).length) {
        const pre = el('pre', { className: 'log-box', textContent: 'Problemy techniczne:\n' + s.problems.join('\n') });
        pre.style.display = 'block';
        card.appendChild(pre);
      }
      card.appendChild(reviewBlock(s.review));
      s.scenes.forEach(sc => card.appendChild(scenePreview(sc, s, media)));
      if (s.notes) card.appendChild(el('div', { className: 'field-hint', textContent: `Uwagi: ${s.notes}` }));

      const det = el('details');
      det.innerHTML = '<summary class="field-hint">Edytuj scenariusz</summary>';
      const editor = AdsUI.objectEditor({ scenes: s.scenes, notes: s.notes || '' }, { labels: LABELS, hidden: ['id'] });
      det.appendChild(editor.node);
      const saveRow = el('div', { className: 'btn-row' });
      const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz scenariusz' });
      saveRow.appendChild(save);
      det.appendChild(saveRow);
      save.addEventListener('click', async () => {
        setBusy(save, true, 'Zapis…');
        try {
          const edited = editor.collect();
          const updated = scripts.map(x => (x.id === s.id ? { ...x, scenes: edited.scenes, notes: edited.notes } : x));
          const saved = await Api.adsArtifactSave(episodeId, 'scripts', { ...data, scripts: updated });
          const mine = saved.scripts.find(x => x.id === s.id);
          toast((mine.problems || []).length ? 'Zapisano — są problemy techniczne do poprawy.' : 'Zapisano.',
            (mine.problems || []).length ? 'error' : 'ok');
          await load();
        } catch (err) { toastError(err); } finally { setBusy(save, false); }
      });
      card.appendChild(det);

      const redoField = el('div', { className: 'field' }, '<label>Kierunek przepisania (opcjonalnie) — np. „dodaj scenę z…”, „krótsze CTA”</label>');
      const redoDir = el('input', { type: 'text' });
      redoField.appendChild(redoDir);
      const row = el('div', { className: 'btn-row' });
      const redo = el('button', { className: 'btn', textContent: 'Przepisz ten scenariusz' });
      redo.addEventListener('click', () => job.run(() => Api.adsRunScripts(episodeId,
        { script_id: s.id, direction: redoDir.value })));
      row.appendChild(redo);
      card.append(redoField, row);
      container.appendChild(card);
    }
    if (data) {
      container.appendChild(el('div', { className: 'field-hint', textContent:
        `Twórca: ${data.model} · krytyk: ${data.critic_model} · ${data.generated_at}${data.edited_at ? ` · poprawione ręcznie ${data.edited_at}` : ''}` }));
    }
  }

  registerPanel('ads5', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
