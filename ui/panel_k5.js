(function () {
  const container = document.getElementById('panel-k5');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const KIND_LABELS = { client_video: 'Twój fragment wideo (cały, bez dźwięku)', i2v: 'Obraz animowany (WAN I2V)',
    s2v: 'Postać mówi do kamery (S2V)' };

  function textarea(value, rows = 2) {
    const ta = el('textarea', { rows, value: value || '' });
    ta.style.fontFamily = 'inherit';
    return ta;
  }

  function field(label, node, hint) {
    const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
    f.appendChild(node);
    if (hint) f.appendChild(el('div', { className: 'field-hint', textContent: hint }));
    return f;
  }

  function select(options, value) {
    const s = el('select');
    s.innerHTML = options.map(([v, t]) => `<option value="${escapeHtml(v)}">${escapeHtml(t)}</option>`).join('');
    s.value = value || '';
    return s;
  }


  function charactersEditor(list, actorPhoto) {
    const box = el('div');
    const rows = [];
    const add = (c) => {
      const row = el('div', { className: 'card' });
      row.style.margin = '6px 0';
      const id = el('input', { type: 'text', value: c.id || `p${rows.length + 1}` });
      id.style.width = '70px';
      const name = el('input', { type: 'text', value: c.name || '', placeholder: 'imię' });
      const role = el('input', { type: 'text', value: c.role || '', placeholder: 'rola w reklamie' });
      const desc = textarea(c.description, 2);
      const refRow = el('label', { className: 'checkbox-row' });
      const ref = el('input', { type: 'checkbox', checked: !!c.is_reference_actor, disabled: !actorPhoto });
      refRow.append(ref, document.createTextNode(actorPhoto ? ' twarz ze zdjęcia aktora (karta 1)'
        : ' twarz ze zdjęcia aktora — brak zdjęcia w karcie 1'));
      const del = el('button', { className: 'btn', textContent: 'Usuń postać' });
      const r = { row, get: () => ({ id: id.value.trim(), name: name.value, role: role.value, description: desc.value,
        is_reference_actor: ref.checked }) };
      del.addEventListener('click', () => { row.remove(); rows.splice(rows.indexOf(r), 1); });
      const line = el('div', { className: 'btn-row' });
      line.style.marginTop = '0';
      line.append(id, name, role, del);
      row.append(line, field('Wygląd, wiek, ubiór, sposób bycia', desc), refRow);
      box.appendChild(row);
      rows.push(r);
    };
    list.forEach(add);
    const addBtn = el('button', { className: 'btn', textContent: '+ Dodaj postać' });
    addBtn.addEventListener('click', () => { add({}); box.appendChild(addBtn); });
    box.appendChild(addBtn);
    return { node: box, get: () => rows.map(r => r.get()) };
  }


  function sceneEditor(scene, ctx, list) {
    const card = el('div', { className: 'card' });
    card.style.margin = '8px 0';
    const title = el('div', { className: 'card__title' });
    const kind = select(Object.entries(KIND_LABELS), scene.kind);
    const video = select([['', '— fragment —'], ...Object.entries(ctx.fragments)
      .map(([id, f]) => [id, `${id} · ${f.name} ${f.start}–${f.end} s (${f.duration} s)`])], scene.video);
    const dur = el('input', { type: 'number', min: 0, step: 0.1, value: scene.duration_s || '' });
    dur.style.width = '90px';
    const visual = textarea(scene.visual, 2);
    const action = textarea(scene.action, 2);
    const chars = el('input', { type: 'text', value: (scene.characters || []).join(', '), placeholder: 'p1, p2' });
    const narration = textarea(scene.narration, 2);
    const speaker = el('input', { type: 'text', value: scene.speaker || '', placeholder: 'id postaci, np. p1' });
    const speech = textarea(scene.speech, 2);
    const slogan = el('input', { type: 'text', value: scene.slogan || '' });
    const wps = ctx.limits.wps;
    const est = el('span', { className: 'field-hint' });
    const fVideo = field('Fragment (zawsze cały, dźwięk wyciszony)', video);
    const fDur = field('Czas sceny [s]', dur, `WAN: odcinki po ${ctx.limits.i2v_segment_s} s, do ${ctx.limits.i2v_max_s} s na scenę`);
    const fNarr = field('Lektor (język reklamy)', narration);
    const fSpeaker = field('Mówca', speaker);
    const fSpeech = field(`Kwestia do kamery (język reklamy, maks. ~${ctx.limits.s2v_max_s} s)`, speech);
    const words = (t) => (t.trim() ? t.trim().split(/\s+/).length : 0);
    const refresh = () => {
      const k = kind.value;
      fVideo.style.display = k === 'client_video' ? '' : 'none';
      fDur.style.display = k === 'i2v' ? '' : 'none';
      fNarr.style.display = k === 's2v' ? 'none' : '';
      fSpeaker.style.display = fSpeech.style.display = k === 's2v' ? '' : 'none';
      const n = (words(narration.value) / wps).toFixed(1);
      const sp = (words(speech.value) / wps).toFixed(1);
      const len = k === 'client_video' ? ((ctx.fragments[video.value] || {}).duration ?? '?') : k === 's2v' ? sp : dur.value || n;
      est.textContent = k === 's2v' ? `kwestia ~${sp} s` : `scena ${len} s · lektor ~${n} s`;
    };
    [kind, video, dur, narration, speech].forEach(x => x.addEventListener('input', refresh));
    const up = el('button', { className: 'btn', textContent: '↑' });
    const down = el('button', { className: 'btn', textContent: '↓' });
    const del = el('button', { className: 'btn', textContent: 'Usuń scenę' });
    const item = {
      card,
      setNumber: (i) => { title.innerHTML = `<span>Scena ${i + 1}</span>`; },
      get: () => ({ kind: kind.value, video: video.value, duration_s: parseFloat(dur.value) || 0, visual: visual.value,
        action: action.value, characters: chars.value.split(',').map(x => x.trim()).filter(Boolean),
        narration: narration.value, speaker: speaker.value.trim(), speech: speech.value, slogan: slogan.value }),
    };
    up.addEventListener('click', () => list.move(item, -1));
    down.addEventListener('click', () => list.move(item, 1));
    del.addEventListener('click', () => list.remove(item));
    const top = el('div', { className: 'btn-row' });
    top.style.marginTop = '0';
    top.append(kind, up, down, del, est);
    card.append(title, top, fVideo, fDur, field('Co widać', visual), field('Co się dzieje (ruch, akcja)', action),
      field('Postacie w scenie (id)', chars), fNarr, fSpeaker, fSpeech, field('Krótkie hasło na ekranie (opcjonalnie)', slogan));
    refresh();
    return item;
  }

  function scenesEditor(scenes, ctx) {
    const box = el('div');
    const items = [];
    const addBtn = el('button', { className: 'btn', textContent: '+ Dodaj scenę' });
    const render = () => {
      items.forEach((it, i) => { it.setNumber(i); box.appendChild(it.card); });
      box.appendChild(addBtn);
    };
    const list = {
      move(it, d) {
        const i = items.indexOf(it), j = i + d;
        if (j < 0 || j >= items.length) return;
        [items[i], items[j]] = [items[j], items[i]];
        render();
      },
      remove(it) { items.splice(items.indexOf(it), 1); it.card.remove(); render(); },
    };
    scenes.forEach(s => items.push(sceneEditor(s, ctx, list)));
    addBtn.addEventListener('click', () => { items.push(sceneEditor({ kind: 'i2v' }, ctx, list)); render(); });
    render();
    return { node: box, get: () => items.map(it => it.get()) };
  }


  function reviewBlock(script, onRevise) {
    const box = el('div', { className: 'card' });
    box.style.marginTop = '8px';
    const rv = script.review;
    if (!rv) {
      box.appendChild(el('div', { className: 'field-hint', textContent: 'Bez oceny krytyka — „Oceń krytykiem”.' }));
    } else {
      const stale = rv.stale || rv.version !== script.version;
      const tag = (s) => `<span class="tag ${s == null ? '' : s >= 7 ? 'tag--ok' : s >= 5 ? 'tag--warn' : 'tag--error'}">${s ?? '?'}/10</span>`;
      box.insertAdjacentHTML('beforeend', `<div class="card__title"><span>Krytyk — ${escapeHtml(rv.model)}</span>
        ${stale ? '<span class="tag tag--warn">ocena nieaktualna — scenariusz zmieniony</span>' : ''}</div>
        <div class="field"><label>Chwytliwość ${tag(rv.catchiness.score)}</label><div>${escapeHtml(rv.catchiness.comment)}</div></div>
        <div class="field"><label>Spójność ${tag(rv.consistency.score)}</label><div>${escapeHtml(rv.consistency.comment)}</div></div>`);
    }
    const boxes = ((rv && rv.remarks) || []).map((r, i) => {
      const row = el('label', { className: 'checkbox-row' });
      const cb = el('input', { type: 'checkbox' });
      cb.dataset.i = i;
      row.append(cb, el('span', { innerHTML: ` <span class="tag">${escapeHtml(r.part)}</span>
        ${escapeHtml(r.problem)} <span class="field-hint">→ ${escapeHtml(r.suggestion)}</span>` }));
      box.appendChild(row);
      return cb;
    });
    const guide = textarea('', 2);
    box.appendChild(field('Twoje wytyczne do poprawki (opcjonalnie)', guide));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Popraw zaznaczone' });
    btn.addEventListener('click', () => onRevise(boxes.filter(b => b.checked).map(b => +b.dataset.i), guide.value.trim()));
    row.appendChild(btn);
    box.appendChild(row);
    return box;
  }


  function scriptCard(script, data) {
    const isChosen = data.chosen === script.id;
    const errors = (script.problems || []).filter(p => p.level === 'error').length;
    const rv = script.review;
    const wrap = el('details', { className: 'card', open: isChosen || data.scripts.length === 1 });
    if (isChosen) wrap.style.borderColor = 'var(--ok, #3fb950)';
    wrap.innerHTML = `<summary class="card__title" style="cursor:pointer;"><span>${escapeHtml(script.id)} · ${escapeHtml(script.title || 'bez tytułu')}
      · wersja ${script.version} · ${script.scenes.length} scen · ~${script.total_s} s</span>
      ${isChosen ? '<span class="tag tag--ok">wybrana</span>' : ''}
      ${errors ? `<span class="tag tag--error">błędy: ${errors}</span>` : ''}
      ${rv ? `<span class="tag">chwytliwość ${rv.catchiness.score ?? '?'} · spójność ${rv.consistency.score ?? '?'}</span>` : ''}</summary>`;
    const top = el('div', { className: 'btn-row' });
    const chooseBtn = el('button', { className: `btn ${isChosen ? '' : 'btn--primary'}`,
      textContent: isChosen ? 'Wybrana — odznacz' : 'Wybierz tę wersję' });
    chooseBtn.addEventListener('click', async () => {
      try { await Api.reklamyScriptChoose(episodeId, isChosen ? null : script.id); load(); } catch (err) { toastError(err); }
    });
    top.appendChild(chooseBtn);
    wrap.appendChild(top);
    (script.problems || []).forEach(p => wrap.appendChild(el('div', { className: 'field-hint', innerHTML:
      `<span class="tag ${p.level === 'error' ? 'tag--error' : 'tag--warn'}">${p.level === 'error' ? 'błąd' : 'uwaga'}</span> ${escapeHtml(p.text)}` })));

    const title = el('input', { type: 'text', value: script.title || '' });
    const music = textarea(script.music, 2);
    const chars = charactersEditor(script.characters || [], data.actor_photo);
    const scenes = scenesEditor(script.scenes || [], { fragments: data.fragments, limits: data.limits });
    wrap.append(field('Tytuł roboczy', title), field('Muzyka — nastrój i styl (dla karty 7)', music),
      field('Postacie (dla karty 6)', chars.node), field('Sceny', scenes.node));
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz edycję' });
    save.addEventListener('click', async () => {
      const body = { title: title.value, music: music.value, characters: chars.get(), scenes: scenes.get() };
      try { await Api.reklamyScriptEdit(episodeId, script.id, body); toast('Scenariusz zapisany.', 'ok'); load(); }
      catch (err) { toastError(err); }
    });
    const del = el('button', { className: 'btn', textContent: 'Usuń wersję' });
    del.addEventListener('click', async () => {
      if (!confirm(`Usunąć ${script.id}?`)) return;
      try { await Api.reklamyScriptDelete(episodeId, script.id); load(); } catch (err) { toastError(err); }
    });
    row.append(save, del);
    wrap.appendChild(row);
    wrap.appendChild(reviewBlock(script, (remarks, guidelines) => {
      if (!remarks.length && !guidelines) { toast('Zaznacz uwagi albo wpisz wytyczne.', 'error'); return; }
      job.run(() => Api.reklamyRunK5(episodeId, { mode: 'revise', script: script.id, remarks, guidelines }));
    }));
    return wrap;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data, concepts;
    try {
      [episode, data, concepts] = await Promise.all([Api.reklamyEpisode(episodeId), Api.reklamyScripts(episodeId),
        Api.reklamyConcepts(episodeId)]);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    if (!episode.approvals.k4) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 4 (Koncepcje).' }));
      return;
    }
    const models = makeCard('Modele (wspólne z kartą 4)');
    models.append(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Generator (LLM)'),
      await ReklamyUI.modelSelect(episodeId, episode, 'critic', 'Krytyk — osobny model'));
    const concept = concepts.concepts.find(c => c.id === concepts.chosen) || {};
    const cCard = makeCard(`Wybrana koncepcja — ${concept.id || '?'} · ${concept.title || ''}`);
    cCard.appendChild(el('div', { innerHTML: `<b>Hook:</b> ${escapeHtml(concept.hook || '')}<br><b>Pomysł:</b> ${escapeHtml(concept.idea || '')}
      <br><b>Przebieg:</b> ${escapeHtml(concept.flow || '')}<br><b>CTA:</b> ${escapeHtml(concept.cta || '')}` }));

    const guide = textarea('', 2);
    const L = data.limits;
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K5', title: 'Scenariusz',
      help: `Generator pisze kilka wersji (liczbę ustala sam) z wybranej koncepcji; krytyk od razu je ocenia. Granice narzędzi: `
        + `lektor ~${L.wps} słowa/s, S2V maks. ${L.s2v_max_s} s, WAN I2V odcinki ${L.i2v_segment_s} s (do ${L.i2v_max_s} s na scenę), `
        + 'fragmenty wideo w całości bez dźwięku.',
      buttons: [
        { label: data.scripts.length ? 'Nowe wersje (zastąp obecne)' : 'Wygeneruj wersje scenariusza', primary: true,
          start: () => {
            if (data.scripts.length && !confirm('Obecne wersje zostaną zastąpione nowymi. Kontynuować?')) {
              return Promise.reject(new Error('Anulowano.'));
            }
            return Api.reklamyRunK5(episodeId, { mode: 'new', guidelines: guide.value.trim() });
          } },
        { label: 'Wygeneruj więcej wersji', start: () => Api.reklamyRunK5(episodeId, { mode: 'more', guidelines: guide.value.trim() }) },
        { label: 'Oceń krytykiem (bez aktualnej oceny)', start: () => Api.reklamyRunK5(episodeId, { mode: 'critic' }) },
      ],
      onDone: () => load(),
    });
    job.card.insertBefore(field('Wytyczne do generowania (opcjonalnie)', guide), job.card.querySelector('.btn-row'));
    container.append(models, cCard, job.card);
    if (data.scripts.length && data.k4_rev !== (episode.revisions || {}).k4) {
      container.appendChild(el('div', { className: 'panel-empty',
        innerHTML: '<span class="tag tag--warn">nieaktualne</span> Koncepcja (karta 4) zmieniła się — wygeneruj scenariusz od nowa.' }));
    }
    data.scripts.forEach(s => container.appendChild(scriptCard(s, data)));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k5', approvedAt: episode.approvals.k5,
      hint: 'Wybierz jedną wersję bez błędów i zatwierdź. Karta 6 (Obsada) bierze postacie z wybranego scenariusza.',
      onChange: load,
    }));
  }

  registerPanel('k5', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
