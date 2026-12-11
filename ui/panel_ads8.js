(function () {
  const container = document.getElementById('panel-ads8');
  const { el } = AdsUI;
  let episodeId = null;

  const SOURCE_LABEL = { product_in_scene: 'prawdziwy produkt w scenie', generated: 'scena generowana',
    talking_person: 'osoba mówi do kamery' };

  function checkTags(c) {
    const r = c.check;
    if (!r) return '<span class="tag">bez kontroli</span>';
    const t = (ok, yes, no) => (ok === null || ok === undefined ? ''
      : `<span class="tag tag--${ok ? 'ok' : 'error'}">${ok ? yes : no}</span>`);
    return `<div class="btn-row" style="margin-top:4px;">${t(r.matches_scene, 'scena OK', 'scena inna')}
      ${t(r.reference_faithful, 'referencja wierna', 'referencja zmieniona')}
      ${t(r.text_ok, 'napis zgodny', 'napis NIEZGODNY')}</div>
      ${r.text_read ? `<div class="field-hint">odczytany napis: „${escapeHtml(r.text_read)}”</div>` : ''}
      ${[r.scene_notes, r.reference_notes, r.defects].filter(Boolean).map(x => `<div class="field-hint">${escapeHtml(x)}</div>`).join('')}`;
  }

  function referenceThumb(ref, task, casting) {
    if (!ref || ref.kind === 'none') return '<span class="field-hint">bez referencji</span>';
    let file = null;
    let label = '';
    if (ref.kind === 'person') {
      const p = (casting.people || []).find(x => x.id === ref.person_id) || {};
      const ch = p.chosen || {};
      file = ch.file || (ch.material_id ? (task.materials.find(m => m.id === ch.material_id) || {}).file : null);
      label = `osoba ${ref.person_id} (${p.role || '?'})`;
    } else {
      const m = task.materials.find(x => x.id === ref.material_id) || {};
      file = m.file;
      label = `${ref.kind === 'product' ? 'produkt' : 'materiał'} ${ref.material_id}`;
    }
    return `<div class="field-hint">referencja: ${escapeHtml(label)}</div>`
      + (file ? `<img src="${Api.adsFileUrl(episodeId, file)}" alt="" style="height:110px;object-fit:contain;background:#000;">` : '');
  }

  async function load() {
    if (!episodeId) { AdsUI.empty(container, 'Wybierz albo utwórz odcinek reklamy (karta 1).'); return; }
    let task, art, scriptsArt, castingArt;
    try {
      task = await Api.adsTask(episodeId);
      art = await Api.adsArtifact(episodeId, 'frames');
      scriptsArt = await Api.adsArtifact(episodeId, 'scripts');
      castingArt = await Api.adsArtifact(episodeId, 'casting');
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const data = art.data;
    const scripts = Object.fromEntries((((scriptsArt.data || {}).scripts) || []).map(s => [s.id, s]));
    const casting = castingArt.data || {};

    const models = makeCard('Modele dla tego odcinka');
    const grid = el('div', { className: 'field-grid' });
    grid.append(await AdsUI.modelField(episodeId, task, 'llm', 'Model tekstowy (plan klatek)'),
      await AdsUI.modelField(episodeId, task, 'vlm', 'Model wizyjny (kontrola klatek)'));
    models.appendChild(grid);
    const job = AdsUI.jobCard({
      episodeId, phase: 'AD8', title: 'Klatki',
      help: 'Model pisze prompt pierwszej klatki każdej sceny (poza fragmentami nagrań) i wybiera jedną referencję: '
        + 'prawdziwy produkt, portret osoby albo inny materiał (np. logo). Napis sceny (np. CTA) może być wygenerowany '
        + 'w obrazie — wtedy klatka powstaje dla każdego języka, a kontrola porównuje odczytany napis z planowanym.',
      buttons: [
        { label: data ? 'Wygeneruj brakujące klatki' : 'Plan i klatki', primary: true, start: () => Api.adsRunFrames(episodeId) },
        { label: 'Plan klatek od nowa', start: () => Api.adsRunFrames(episodeId, { mode: 'replan' }) },
      ],
      onDone: () => load(),
    });
    if (!task.approvals.casting) job.card.insertAdjacentHTML('beforeend', '<div class="field-hint">Najpierw zatwierdź obsadę i głosy (karta 6).</div>');
    const allChosen = !!data && Object.values(data.scripts || {}).every(s => Object.values(s.scenes)
      .every(sc => Object.values(sc.variants).every(v => v.chosen)));
    container.append(models, job.card, await AdsUI.approvalCard({
      episodeId, stage: 'frames', approvedAt: art.approved, ready: allChosen && !(data.problems || []).length,
      hint: 'Wybierz klatkę każdej sceny w każdym wariancie, zapisz, zatwierdź.', onChange: load,
    }));
    if (!data) return;
    container.appendChild(el('div', { className: 'field-hint', textContent: `Proporcje: ${(data.ratios || []).join(', ')}` }));
    if ((data.problems || []).length) {
      const pre = el('pre', { className: 'log-box', textContent: 'Problemy planu:\n' + data.problems.join('\n') });
      pre.style.display = 'block';
      container.appendChild(pre);
    }

    const collectors = [];
    for (const [sid, sdata] of Object.entries(data.scripts || {})) {
      const script = scripts[sid] || { scenes: [], languages: [] };
      container.appendChild(el('div', { className: 'card__title', textContent: `${sid} · ${script.title || ''}` }));
      for (const [scid, fp] of Object.entries(sdata.scenes)) {
        const scene = script.scenes.find(x => x.id === scid) || {};
        const src = scene.source || {};
        const card = makeCard(`${sid} · ${scid} · ${SOURCE_LABEL[src.type] || src.type || ''}${scene.is_cta ? ' · CTA' : ''}`);
        card.appendChild(el('div', {}, `${escapeHtml(scene.picture || '')}`));
        card.insertAdjacentHTML('beforeend', referenceThumb(fp.reference, task, casting));
        const f1 = el('div', { className: 'field' }, '<label>Prompt klatki ({TEXT} = dokładny napis danego języka)</label>');
        const prompt = el('textarea', { rows: 4, value: fp.prompt || '' });
        f1.appendChild(prompt);
        const f2 = el('div', { className: 'field' }, '<label>Negatyw sceny</label>');
        const neg = el('input', { type: 'text', value: fp.negative || '' });
        f2.appendChild(neg);
        const tiRow = el('label', { className: 'checkbox-row' });
        const ti = el('input', { type: 'checkbox', checked: !!fp.text_in_image });
        tiRow.append(ti, document.createTextNode('napis sceny generowany w obrazie'));
        card.append(f1, f2, tiRow);

        const picks = {};
        for (const [key, variant] of Object.entries(fp.variants || {})) {
          const [ratio, lang] = key.split('|');
          const planned = lang !== '*' ? (((scene.text || {})[lang] || {}).on_screen || '') : '';
          card.appendChild(el('div', { className: 'field-hint', textContent:
            `Wariant ${ratio}${lang !== '*' ? ` · ${lang} · napis: „${planned}”` : ''} — kandydatów: ${variant.candidates.length}` }));
          const row = el('div', { className: 'btn-row' });
          row.style.alignItems = 'flex-start';
          const radios = [];
          for (const c of variant.candidates) {
            const cell = el('label', {});
            cell.style.cssText = 'display:flex;flex-direction:column;gap:4px;width:230px;';
            cell.innerHTML = `<a href="${Api.adsFileUrl(episodeId, c.file)}" target="_blank" rel="noopener">
              <img src="${Api.adsFileUrl(episodeId, c.file)}" alt="" loading="lazy" style="width:230px;height:230px;object-fit:contain;background:#000;"></a>`;
            const radio = el('input', { type: 'radio', name: `pick-${sid}-${scid}-${key}`, checked: variant.chosen === c.file });
            radio.dataset.file = c.file;
            radios.push(radio);
            const r = el('div', { className: 'checkbox-row' });
            r.append(radio, document.createTextNode('wybierz'));
            cell.appendChild(r);
            cell.insertAdjacentHTML('beforeend', checkTags(c));
            row.appendChild(cell);
          }
          picks[key] = radios;
          card.appendChild(row);
        }
        const btns = el('div', { className: 'btn-row' });
        const more = el('button', { className: 'btn', textContent: 'Zapisz i wygeneruj kolejnych kandydatów tej sceny' });
        more.addEventListener('click', async () => {
          try { await saveAll(); } catch (err) { toastError(err); return; }
          job.run(() => Api.adsRunFrames(episodeId, { mode: 'scene', scene: `${sid}:${scid}`, more: true }));
        });
        btns.appendChild(more);
        card.appendChild(btns);
        container.appendChild(card);
        collectors.push(() => {
          fp.prompt = prompt.value;
          fp.negative = neg.value;
          fp.text_in_image = ti.checked;
          for (const [key, radios] of Object.entries(picks)) {
            const r = radios.find(x => x.checked);
            fp.variants[key].chosen = r ? r.dataset.file : null;
          }
        });
      }
    }

    async function saveAll() {
      collectors.forEach(fn => fn());
      return Api.adsArtifactSave(episodeId, 'frames', data);
    }
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz wybór i poprawki' });
    row.appendChild(save);
    container.appendChild(row);
    save.addEventListener('click', async () => {
      setBusy(save, true, 'Zapis…');
      try { await saveAll(); toast('Zapisano.', 'ok'); await load(); }
      catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
  }

  registerPanel('ads8', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
