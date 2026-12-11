(function () {
  const container = document.getElementById('panel-k6');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  function characterCard(c, data) {
    const card = makeCard(`${c.id} · ${c.name || 'bez imienia'}${c.role ? ' — ' + c.role : ''}`);
    if (!c.needed) {
      card.appendChild(el('div', { className: 'field-hint',
        textContent: 'Nie występuje w scenach generowanych (tylko w Twoim wideo albo wcale) — portret niepotrzebny.' }));
      return card;
    }
    card.appendChild(el('div', { className: 'field-hint', textContent: `Sceny: ${c.scenes.join(', ')}. Wygląd ze scenariusza: ${c.description || '—'}` }));
    if (c.uses_photo) {
      const row = el('div', { className: 'btn-row' });
      row.style.marginTop = '0';
      row.innerHTML = `<img src="${Api.reklamyFileUrl(episodeId, data.actor_photo)}" alt="" style="height:90px;border-radius:4px;">
        <span class="tag tag--ok">twarz ze zdjęcia aktora — Qwen edytuje to zdjęcie</span>`;
      card.appendChild(row);
    }
    const f = el('div', { className: 'field' }, `<label>${c.uses_photo ? 'Instrukcja edycji zdjęcia (po angielsku)' : 'Prompt portretu (po angielsku)'}</label>`);
    const ta = el('textarea', { rows: 4, value: c.prompt || '' });
    ta.style.fontFamily = 'inherit';
    f.appendChild(ta);
    card.appendChild(f);
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz prompt' });
    save.addEventListener('click', async () => {
      try { await Api.reklamyCastPrompt(episodeId, c.id, ta.value); toast('Prompt zapisany.', 'ok'); } catch (err) { toastError(err); }
    });
    const gen = el('button', { className: 'btn btn--primary', textContent: `Generuj ${data.count} portrety` });
    gen.addEventListener('click', () => job.run(async () => {
      await Api.reklamyCastPrompt(episodeId, c.id, ta.value);
      return Api.reklamyRunK6(episodeId, { mode: 'portraits', characters: [c.id] });
    }));
    const rewrite = el('button', { className: 'btn', textContent: 'Napisz prompt od nowa (LLM)' });
    rewrite.addEventListener('click', () => job.run(() => Api.reklamyRunK6(episodeId, { mode: 'prompts', characters: [c.id] })));
    const ownIn = el('input', { type: 'file', multiple: true, accept: '.png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp' });
    ownIn.style.display = 'none';
    const own = el('button', { className: 'btn', textContent: 'Wgraj zdjęcia jako portrety…',
      title: 'Twoje zdjęcia z dysku (kilka naraz) — portret bez LLM i bez Qwen' });
    own.addEventListener('click', () => ownIn.click());
    ownIn.addEventListener('change', async () => {
      if (!ownIn.files.length) return;
      try { await Api.reklamyCastOwn(episodeId, c.id, ownIn.files); toast('Dodano zdjęcia.', 'ok'); load(); } catch (err) { toastError(err); }
      ownIn.value = '';
    });
    row.append(save, gen, rewrite, own, ownIn);
    if (data.actor_photo) {
      const ap = el('button', { className: 'btn', textContent: 'Użyj zdjęcia aktora (karta 1)',
        title: 'zdjęcie aktora z karty 1 wprost jako portret — bez Qwen' });
      ap.addEventListener('click', async () => {
        try { await Api.reklamyCastActorPhoto(episodeId, c.id); toast('Dodano zdjęcie aktora jako portret.', 'ok'); load(); } catch (err) { toastError(err); }
      });
      row.appendChild(ap);
    }
    if (c.chosen) row.insertAdjacentHTML('beforeend', '<span class="tag tag--ok">portret wybrany</span>');
    else row.insertAdjacentHTML('beforeend', '<span class="tag tag--warn">wybierz portret</span>');
    card.appendChild(row);

    const gallery = el('div', { className: 'btn-row' });
    gallery.style.alignItems = 'flex-start';
    c.portraits.slice().reverse().forEach(p => {
      const chosen = p.file === c.chosen;
      const box = el('div');
      box.style.textAlign = 'center';
      const own = p.source === 'own';
      const img = el('img', { src: Api.reklamyFileUrl(episodeId, p.file), alt: '', loading: 'lazy',
        title: `${own ? p.name : 'seed ' + p.seed} — kliknij, żeby wybrać` });
      img.style.cssText = `height:220px;cursor:pointer;border-radius:4px;border:3px solid ${chosen ? 'var(--ok, #3fb950)' : 'transparent'};`;
      img.addEventListener('click', async () => {
        try { await Api.reklamyCastChoose(episodeId, c.id, chosen ? null : p.file); load(); } catch (err) { toastError(err); }
      });
      const meta = el('div', { className: 'field-hint', innerHTML: `${own ? `własne · ${escapeHtml(p.name || '')}` : `seed ${p.seed}`}${chosen ? ' · <b>wybrany</b>' : ''}
        · <a href="${Api.reklamyFileUrl(episodeId, p.file)}" target="_blank" rel="noopener">pełny</a>` });
      const del = el('button', { className: 'btn', textContent: 'Usuń' });
      del.addEventListener('click', async () => {
        if (!confirm('Usunąć ten portret?')) return;
        try { await Api.reklamyCastDelete(episodeId, c.id, p.file); load(); } catch (err) { toastError(err); }
      });
      box.append(img, meta, del);
      if (own) {
        const cr = el('div');
        cr.style.cssText = 'display:flex;gap:4px;align-items:center;justify-content:center;margin-top:4px;';
        const nx = el('input', { type: 'number', min: -1, max: 1, step: 0.1, value: p.x ?? 0, title: 'X: -1 lewo … 1 prawo' });
        const ny = el('input', { type: 'number', min: -1, max: 1, step: 0.1, value: p.y ?? 0, title: 'Y: -1 góra … 1 dół' });
        nx.style.width = ny.style.width = '60px';
        const rc = el('button', { className: 'btn', textContent: 'Kadruj' });
        rc.addEventListener('click', async () => {
          try { await Api.reklamyCastRecrop(episodeId, c.id, p.file, +nx.value, +ny.value); load(); } catch (err) { toastError(err); }
        });
        cr.append(el('span', { className: 'field-hint', textContent: 'X' }), nx, el('span', { className: 'field-hint', textContent: 'Y' }), ny, rc);
        box.appendChild(cr);
      }
      gallery.appendChild(box);
    });
    if (!c.portraits.length) gallery.appendChild(el('div', { className: 'field-hint', textContent: 'Brak portretów.' }));
    card.appendChild(gallery);
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      episode = await Api.reklamyEpisode(episodeId);
      if (!episode.approvals.k5) {
        container.innerHTML = '';
        container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 5 (Scenariusz).' }));
        return;
      }
      data = await Api.reklamyCast(episodeId);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';

    const settings = makeCard(`Obsada — scenariusz ${data.script.id} · ${data.script.title}`);
    settings.appendChild(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Model LLM (pisze prompty portretów)'));
    const countRow = el('div', { className: 'btn-row' });
    const count = el('input', { type: 'number', min: 1, max: 32, step: 1, value: data.count });
    count.style.width = '80px';
    count.addEventListener('change', async () => {
      try { await Api.reklamyCastCount(episodeId, +count.value); toast('Zapisano.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    countRow.append(el('span', { textContent: 'Portretów na jedno kliknięcie:' }), count,
      el('span', { className: 'field-hint', textContent: `rozdzielczość ${data.size[0]}×${data.size[1]}, losowy seed za każdym razem` }));
    settings.appendChild(countRow);

    job = ReklamyUI.jobCard({
      episodeId, phase: 'K6', title: 'Portrety',
      help: 'Qwen-Image 2.1 (usługa w katalogu z configu, reklamy_cast.qwen_client_dir — startuje sama). Przed generowaniem zwalniana jest Ollama.',
      buttons: [
        { label: 'Napisz prompty (LLM) dla wszystkich', start: () => Api.reklamyRunK6(episodeId, { mode: 'prompts' }) },
        { label: 'Generuj portrety dla postaci bez portretów', primary: true,
          start: () => Api.reklamyRunK6(episodeId, { mode: 'portraits', only_missing: true }) },
      ],
      onDone: () => load(),
    });
    container.append(settings, job.card);
    if (data.k5_rev !== null && data.k5_rev !== (episode.revisions || {}).k5) {
      container.appendChild(el('div', { className: 'panel-empty',
        innerHTML: '<span class="tag tag--warn">nieaktualne</span> Scenariusz (karta 5) zmienił się — sprawdź obsadę.' }));
    }
    data.characters.forEach(c => container.appendChild(characterCard(c, data)));
    if (!data.characters.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Scenariusz nie ma postaci.' }));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k6', approvedAt: episode.approvals.k6,
      hint: 'Zatwierdź, gdy każda potrzebna postać ma wybrany portret. Karta 8 (Klatki) użyje ich jako referencji.',
      onChange: load,
    }));
  }

  registerPanel('k6', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
