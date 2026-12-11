(function () {
  const container = document.getElementById('panel-m8');
  const { el, field, saveButton, tag } = FilmUI;
  let episodeId = null;
  let job = null;

  function sceneBody(scene, body) {
    const card = makeCard(`Muzyka — ${scene.id} · ${scene.title}`);
    const music = field('Opis muzyki (ACE-Step, po angielsku, bez wokalu)', scene.music_prompt, { textarea: true, rows: 2 });
    card.appendChild(music.wrap);
    const row = el('div', { className: 'btn-row' });
    const save = () => Api.filmSceneEdit(episodeId, scene.id, { music_prompt: music.input.value });
    row.appendChild(saveButton('Zapisz opis', async () => { await save(); toast('Opis muzyki zapisany.', 'ok'); }));
    const gen = el('button', { className: 'btn', textContent: scene.has_music ? 'Muzyka tej sceny od nowa' : 'Generuj muzykę tej sceny' });
    gen.addEventListener('click', async () => {
      try { await save(); } catch (err) { toastError(err); return; }
      job.run(() => Api.filmRun(episodeId, 'M8', { scenes: [scene.id], what: 'music', force: true }));
    });
    row.appendChild(gen);
    if (scene.has_music) row.appendChild(FilmUI.audio(episodeId, `music/${scene.id}.wav`));
    else row.insertAdjacentHTML('beforeend', tag('brak muzyki', 'warn'));
    card.appendChild(row);
    body.appendChild(card);

    const fxCard = makeCard('Efekty dźwiękowe ujęć');
    const redo = el('button', { className: 'btn', textContent: 'Efekty tej sceny od nowa' });
    redo.addEventListener('click', () => job.run(() => Api.filmRun(episodeId, 'M8', { scenes: [scene.id], what: 'fx', force: true })));
    const top = el('div', { className: 'btn-row' });
    top.appendChild(redo);
    fxCard.appendChild(top);
    let count = 0;
    for (const sh of scene.shots) {
      for (const f of (sh.fx || [])) {
        count += 1;
        const r = el('div', { className: 'btn-row' });
        r.appendChild(el('span', { innerHTML: `<b>${escapeHtml(sh.id)}</b> <span class="field-hint">od ${f.start_s} s, ${f.duration_s} s</span> ${escapeHtml(f.prompt)}` }));
        if (f.has) r.appendChild(FilmUI.audio(episodeId, `fx/${f.id}.wav`));
        else r.insertAdjacentHTML('beforeend', tag('brak', 'warn'));
        fxCard.appendChild(r);
      }
    }
    if (!count) fxCard.appendChild(el('div', { className: 'field-hint', textContent: 'Ujęcia tej sceny nie mają efektów (dodasz je w karcie 2).' }));
    body.appendChild(fxCard);
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    container.innerHTML = '';
    job = FilmUI.job({
      episodeId, phase: 'M8', title: 'Efekty i muzyka',
      help: 'Najpierw brakujące efekty (Stable Audio 3 Medium), potem brakująca muzyka scen (ACE-Step — serwer uruchamia się sam '
        + 'i po pracy jest zamykany). Poziomy głośności w montażu: sekcja film_audio w configu.',
      buttons: [
        { label: 'Generuj brakujące (cały film)', primary: true, start: () => Api.filmRun(episodeId, 'M8') },
        { label: 'Tylko efekty', start: () => Api.filmRun(episodeId, 'M8', { what: 'fx' }) },
        { label: 'Tylko muzyka', start: () => Api.filmRun(episodeId, 'M8', { what: 'music' }) },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    try {
      await FilmUI.scenePicker(container, episodeId, sceneBody, s => (s.has_music ? 'muzyka ✓' : 'bez muzyki'));
    } catch (err) { toastError(err); }
  }

  registerPanel('m8', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
