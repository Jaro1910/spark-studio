(function () {
  const container = document.getElementById('panel-k8');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const textarea = (value, rows = 2) => {
    const ta = el('textarea', { rows, value: value || '' });
    ta.style.fontFamily = 'inherit';
    return ta;
  };
  const tags = (issues) => issues.map(i =>
    `<span class="tag ${i.level === 'error' ? 'tag--error' : 'tag--warn'}">${escapeHtml(i.text)}</span>`).join(' ');

  function sceneCard(sc, data) {
    const card = makeCard(`${sc.id} · ${sc.kind === 's2v' ? `mówi do kamery — ${sc.speaker}` : 'obraz animowany (I2V)'} · ~${sc.length_s.toFixed(1)} s`);
    card.appendChild(el('div', { className: 'field-hint', innerHTML: `<b>Co widać:</b> ${escapeHtml(sc.visual)}<br>
      <b>Co się dzieje:</b> ${escapeHtml(sc.action)}${sc.characters.length ? `<br><b>Postacie:</b> ${escapeHtml(sc.characters.join(', '))}` : ''}
      ${sc.narration ? `<br><b>${sc.kind === 's2v' ? 'Kwestia' : 'Lektor'}:</b> ${escapeHtml(sc.narration)}` : ''}` }));

    const refRow = el('div', { className: 'btn-row' });
    const ref = el('select');
    ref.innerHTML = '<option value="none">bez referencji (generacja)</option>' + Object.entries(data.references)
      .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`).join('');
    ref.value = sc.reference || 'none';
    const thumb = el('img', { alt: '' });
    thumb.style.cssText = 'height:70px;border-radius:4px;';
    const showThumb = () => {
      const r = data.references[ref.value];
      thumb.style.display = r ? '' : 'none';
      if (r) thumb.src = Api.reklamyFileUrl(episodeId, r.file);
    };
    ref.addEventListener('change', showThumb);
    showThumb();
    const count = el('input', { type: 'number', min: 1, step: 1, value: sc.count });
    count.style.width = '70px';
    refRow.append(el('span', { textContent: 'Referencja:' }), ref, thumb, el('span', { textContent: 'Kandydatów:' }), count);
    card.appendChild(refRow);
    if (sc.why) card.appendChild(el('div', { className: 'field-hint', textContent: `LLM: ${sc.why}` }));
    const pf = el('div', { className: 'field' }, `<label>${ref.value === 'none' ? 'Prompt klatki' : 'Prompt / instrukcja edycji referencji'} (EN, bez napisów)</label>`);
    const prompt = textarea(sc.prompt, 4);
    pf.appendChild(prompt);
    card.appendChild(pf);
    const saveNow = () => Api.reklamyFrameScene(episodeId, { scene: sc.id, reference: ref.value, prompt: prompt.value, count: +count.value });
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz' });
    save.addEventListener('click', async () => { try { await saveNow(); toast('Zapisano.', 'ok'); load(); } catch (err) { toastError(err); } });
    const regen = el('button', { className: 'btn btn--primary', textContent: sc.candidates.length ? 'Podmień: nowe kandydaty' : 'Generuj kandydatów' });
    regen.addEventListener('click', () => job.run(async () => { await saveNow(); return Api.reklamyRunK8(episodeId, { mode: 'frames', scenes: [sc.id] }); }));
    const replan = el('button', { className: 'btn', textContent: 'Prompt od nowa (LLM)' });
    replan.addEventListener('click', () => job.run(() => Api.reklamyRunK8(episodeId, { mode: 'plan', scenes: [sc.id] })));
    const ownIn = el('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp' });
    ownIn.style.display = 'none';
    const own = el('button', { className: 'btn', textContent: 'Wgraj własną klatkę…', title: 'Twoje zdjęcie z dysku jako kandydat — obok klatek z Qwen' });
    own.addEventListener('click', () => ownIn.click());
    ownIn.addEventListener('change', async () => {
      if (!ownIn.files.length) return;
      try { await Api.reklamyFrameOwn(episodeId, sc.id, ownIn.files[0]); toast('Dodano własną klatkę.', 'ok'); load(); } catch (err) { toastError(err); }
      ownIn.value = '';
    });
    row.append(save, regen, replan, own, ownIn);
    card.appendChild(row);

    const gallery = el('div', { className: 'btn-row' });
    gallery.style.alignItems = 'flex-start';
    sc.candidates.slice().reverse().forEach(c => {
      const chosen = c.file === sc.chosen;
      const box = el('div');
      box.style.textAlign = 'center';
      const img = el('img', { src: Api.reklamyFileUrl(episodeId, c.file), alt: '', loading: 'lazy', title: 'kliknij, żeby wybrać' });
      const color = chosen ? (sc.approved ? 'var(--ok, #3fb950)' : '#d29922') : 'transparent';
      img.style.cssText = `height:240px;cursor:pointer;border-radius:4px;border:3px solid ${color};`;
      img.addEventListener('click', async () => {
        try { await Api.reklamyFrameChoose(episodeId, sc.id, chosen ? null : c.file); load(); } catch (err) { toastError(err); }
      });
      const src = c.source === 'own' ? `własna · ${escapeHtml(c.name || '')}` : c.source === 'edit_of' ? 'edycja' : c.source === 'edit' ? `ref ${c.reference}` : 'generacja';
      const meta = el('div', { className: 'field-hint', innerHTML: `${src}${c.seed != null ? ` · seed ${c.seed}` : ''}${chosen ? (sc.approved ? ' · <b>zatwierdzona</b>' : ' · <b>wybrana</b>') : ''}
        · <a href="${Api.reklamyFileUrl(episodeId, c.file)}" target="_blank" rel="noopener">pełny</a>` });
      const del = el('button', { className: 'btn', textContent: 'Usuń' });
      del.addEventListener('click', async () => {
        if (!confirm('Usunąć tego kandydata?')) return;
        try { await Api.reklamyFrameDelete(episodeId, sc.id, c.file); load(); } catch (err) { toastError(err); }
      });
      box.append(img, meta, del);
      if (c.source === 'own') {
        const cr = el('div');
        cr.style.cssText = 'display:flex;gap:4px;align-items:center;justify-content:center;margin-top:4px;';
        const nx = el('input', { type: 'number', min: -1, max: 1, step: 0.1, value: c.x ?? 0, title: 'X: -1 lewo … 1 prawo' });
        const ny = el('input', { type: 'number', min: -1, max: 1, step: 0.1, value: c.y ?? 0, title: 'Y: -1 góra … 1 dół' });
        nx.style.width = ny.style.width = '60px';
        const rc = el('button', { className: 'btn', textContent: 'Kadruj' });
        rc.addEventListener('click', async () => {
          try { await Api.reklamyFrameRecrop(episodeId, sc.id, c.file, +nx.value, +ny.value); load(); } catch (err) { toastError(err); }
        });
        cr.append(el('span', { className: 'field-hint', textContent: 'X' }), nx, el('span', { className: 'field-hint', textContent: 'Y' }), ny, rc);
        box.appendChild(cr);
      }
      gallery.appendChild(box);
    });
    if (!sc.candidates.length) gallery.appendChild(el('div', { className: 'field-hint', textContent: 'Brak kandydatów.' }));
    card.appendChild(gallery);

    if (sc.chosen) {
      const act = el('div', { className: 'btn-row' });
      const ok = el('button', { className: `btn ${sc.approved ? '' : 'btn--primary'}`, textContent: sc.approved ? 'Cofnij zatwierdzenie klatki' : 'Zatwierdź klatkę' });
      ok.addEventListener('click', async () => {
        try { await Api.reklamyFrameApprove(episodeId, sc.id, !sc.approved); load(); } catch (err) { toastError(err); }
      });
      act.appendChild(ok);
      card.appendChild(act);
      const ef = el('div', { className: 'field' }, '<label>Wyślij do edycji — instrukcja dla Qwen (EN), wynik to nowy kandydat</label>');
      const instr = textarea('', 2);
      ef.appendChild(instr);
      const eb = el('button', { className: 'btn', textContent: 'Wyślij wybraną klatkę do edycji' });
      eb.addEventListener('click', () => {
        if (!instr.value.trim()) { toast('Wpisz instrukcję edycji.', 'error'); return; }
        job.run(() => Api.reklamyRunK8(episodeId, { mode: 'edit', scene: sc.id, file: sc.chosen, instruction: instr.value }));
      });
      const er = el('div', { className: 'btn-row' });
      er.appendChild(eb);
      ef.appendChild(er);
      card.appendChild(ef);
    }
    if (sc.approved) {
      const mf = el('div', { className: 'field' }, `<label>Opis ruchu dla WAN ${sc.kind === 's2v' ? 'S2V (bez ust — ruch ust z audio)' : 'I2V'}${sc.motion && sc.motion.model ? ` — ${escapeHtml(sc.motion.model)}` : ''}</label>`);
      const mt = textarea(sc.motion ? sc.motion.prompt : '', 4);
      mf.appendChild(mt);
      const mr = el('div', { className: 'btn-row' });
      const ms = el('button', { className: 'btn', textContent: 'Zapisz opis ruchu' });
      ms.addEventListener('click', async () => { try { await Api.reklamyFrameMotion(episodeId, sc.id, mt.value); toast('Zapisano.', 'ok'); load(); } catch (err) { toastError(err); } });
      const mg = el('button', { className: 'btn btn--primary', textContent: 'Opisz ruch (VLM)' });
      mg.addEventListener('click', () => job.run(() => Api.reklamyRunK8(episodeId, { mode: 'motion', scenes: [sc.id] })));
      mr.append(ms, mg);
      mf.appendChild(mr);
      card.appendChild(mf);
    }
    if (sc.issues.length) card.appendChild(el('div', { innerHTML: tags(sc.issues) }));
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      episode = await Api.reklamyEpisode(episodeId);
      if (!episode.approvals.k7) {
        container.innerHTML = '';
        container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 7 (Audio).' }));
        return;
      }
      data = await Api.reklamyFrames(episodeId);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const models = makeCard(`Klatki — scenariusz ${data.script.id} · ${data.script.title} · ${data.size[0]}×${data.size[1]}`);
    models.append(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Model LLM (prompty klatek, referencje)'),
      await ReklamyUI.modelSelect(episodeId, episode, 'vlm', 'Model wizyjny VLM (opis ruchu dla WAN)'));
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K8', title: 'Klatki',
      help: 'Qwen-Image 2.1 (przed nim zwalniana Ollama). Usługa Qwen trzyma GPU do 10 min bezczynności — '
        + 'opis ruchu (VLM) najlepiej po wygenerowaniu i zatwierdzeniu wszystkich klatek.',
      buttons: [
        { label: 'Zaplanuj klatki (LLM) — wszystkie', start: () => Api.reklamyRunK8(episodeId, { mode: 'plan' }) },
        { label: 'Generuj kandydatów dla scen bez kandydatów', primary: true, start: () => Api.reklamyRunK8(episodeId, { mode: 'frames', only_missing: true }) },
        { label: 'Opisz ruch (VLM) — zatwierdzone bez opisu', start: () => Api.reklamyRunK8(episodeId, { mode: 'motion', only_missing: true }) },
      ],
      onDone: () => load(),
    });
    container.append(models, job.card);
    data.scenes.forEach(sc => container.appendChild(sceneCard(sc, data)));
    if (!data.scenes.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Scenariusz nie ma scen generowanych (tylko Twoje wideo).' }));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k8', approvedAt: episode.approvals.k8,
      hint: 'Zatwierdź, gdy każda scena ma zatwierdzoną klatkę i opis ruchu. Karta 9 (Wideo) animuje te klatki.',
      onChange: load,
    }));
  }

  registerPanel('k8', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
