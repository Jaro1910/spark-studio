(function () {
  const container = document.getElementById('panel-m1');
  const { el, field, saveButton, tag, secs } = FilmUI;
  let episodeId = null;
  let job = null;

  function sceneCard(s, names) {
    const card = makeCard(`${s.id} · ${s.title}`);
    card.appendChild(el('div', { innerHTML:
      `${tag(secs(s.shots ? s.shots_duration_s : s.duration_s), 'ok')} ${tag(`ujęć: ${s.shots}`, s.shots ? 'ok' : 'warn')} `
      + `<span class="field-hint">${escapeHtml(s.characters.map(c => names[c] || c).join(', ') || 'bez postaci z obsady')}</span>` }));
    const title = field('Tytuł', s.title);
    const loc = field('Miejsce', s.location);
    const time = field('Pora', s.time_of_day);
    const dur = field('Czas sceny (s)', s.duration_s, { type: 'number', width: '200px' });
    if (s.source) {
      card.appendChild(el('div', { innerHTML: `${tag('ze scenariusza — dosłownie', 'ok')} `
        + `${s.source.has_shots_doc ? tag('lista ujęć', 'ok') : tag('bez listy ujęć', 'warn')} `
        + `${s.source.has_sound_doc ? tag('dźwięk', 'ok') : tag('bez dokumentu dźwięku', 'warn')}` }));
    }
    const summary = field(s.source ? 'Tekst sceny ze scenariusza' : 'Przebieg', s.summary, { textarea: true, rows: s.source ? 10 : 5,
      hint: s.source ? 'Podgląd. Ujęcia i kwestie powstają z pliku scenariusza — żeby zmienić tekst, popraw plik i utwórz film ponownie.' : '' });
    if (s.source) summary.input.readOnly = true;
    const mood = field('Nastrój', s.mood);
    const music = field('Muzyka — opis dla ACE-Step (po angielsku, bez wokalu)', s.music_prompt, { textarea: true, rows: 2 });
    card.append(title.wrap, loc.wrap, time.wrap, dur.wrap, summary.wrap, mood.wrap, music.wrap);
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Zapisz scenę', async () => {
      await Api.filmSceneEdit(episodeId, s.id, { title: title.input.value, location: loc.input.value, time_of_day: time.input.value,
        duration_s: Number(dur.input.value), ...(s.source ? {} : { summary: summary.input.value }), mood: mood.input.value,
        music_prompt: music.input.value });
      toast(`Scena ${s.id} zapisana.`, 'ok');
    }));
    card.appendChild(row);
    card.appendChild(el('div', { className: 'field-hint',
      textContent: 'Zmiana przebiegu albo czasu działa na ujęcia po ponownym rozpisaniu sceny (karta 2).' }));
    return card;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    let data, chars;
    try {
      [data, chars] = await Promise.all([Api.filmScenes(episodeId), Api.filmCharacters(episodeId)]);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    job = FilmUI.job({
      episodeId, phase: 'M1', title: 'Analiza scenariusza',
      help: 'Qwen 4 przez Stratę (program sam ją uruchamia i zamyka; sekcja film_strata). Proza: streszczenie każdej części, lista postaci, potem sceny pisane na podstawie tekstu. '
        + 'Gotowy scenariusz: sceny i kwestie są czytane z pliku bez zmian, model opisuje tylko postacie (wygląd, głos) i skraca założenia '
        + 'scenografii i dźwięku. Gotowe części są pomijane — można przerwać i wznowić.',
      buttons: [
        { label: 'Analizuj (brakujące części)', primary: true, start: () => Api.filmRun(episodeId, 'M1') },
        { label: 'Wszystko od nowa', start: () => {
          if (!confirm('Analiza od nowa usuwa obecne postacie, sceny i ujęcia. Kontynuować?')) return Promise.reject(new Error('anulowano'));
          return Api.filmRun(episodeId, 'M1', { force: true });
        } },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    if (data.world && data.world.setting) {
      const w = makeCard('Świat filmu');
      w.appendChild(el('div', { textContent: data.world.setting }));
      w.appendChild(el('div', { className: 'field-hint', textContent: `W promptach obrazu: ${data.world.look || '—'}` }));
      container.appendChild(w);
    }
    const names = Object.fromEntries(chars.characters.map(c => [c.id, c.name]));
    for (const u of data.units) {
      const scenes = data.scenes.filter(s => s.unit === u.id);
      const head = makeCard(`Część ${u.id} · ${u.name}`);
      const row = el('div', { className: 'btn-row' });
      row.insertAdjacentHTML('beforeend', `${tag(`scen: ${scenes.length}`, scenes.length ? 'ok' : 'warn')} `
        + `${tag(secs(scenes.reduce((a, s) => a + (s.shots ? s.shots_duration_s : s.duration_s), 0)), 'ok')}`);
      const redo = el('button', { className: 'btn', textContent: 'Sceny tej części od nowa' });
      redo.addEventListener('click', () => {
        if (scenes.some(s => s.shots) && !confirm('Sceny tej części stracą ujęcia. Kontynuować?')) return;
        job.run(() => Api.filmRun(episodeId, 'M1', { unit: u.id }));
      });
      row.appendChild(redo);
      head.appendChild(row);
      container.appendChild(head);
      scenes.forEach(s => container.appendChild(sceneCard(s, names)));
    }
    if (!data.units.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Analiza jeszcze nie była uruchamiana.' }));
  }

  registerPanel('m1', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
