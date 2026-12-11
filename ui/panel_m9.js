(function () {
  const container = document.getElementById('panel-m9');
  const { el, select, tag, secs } = FilmUI;
  let episodeId = null;
  const PHASES = [['M1', 'M1 · analiza'], ['M2', 'M2 · ujęcia'], ['M3', 'M3 · portrety'], ['M4', 'M4 · głosy'], ['M5', 'M5 · klatki'],
    ['M6', 'M6 · opis ruchu'], ['M7', 'M7 · wideo'], ['M8', 'M8 · efekty i muzyka'], ['M9', 'M9 · montaż']];

  function video(path, height) {
    const v = el('video', { controls: true, preload: 'none', src: Api.filmFileUrl(episodeId, path, Date.now()) });
    v.style.cssText = `height:${height}px;max-width:100%;border-radius:4px;background:#000;`;
    return v;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    let over;
    try { over = await Api.filmScenes(episodeId); } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const job = FilmUI.job({
      episodeId, phase: 'M9', title: 'Upscale i montaż',
      help: 'Ujęcia -> rozdzielczość finalna (film_assembly; przy SeedVR2 ComfyUI musi działać), sceny z miksem dźwięku, na końcu film. '
        + 'Ponownie robione jest tylko to, czego wejście się zmieniło.',
      buttons: [
        { label: 'Montuj film', primary: true, start: () => Api.filmRun(episodeId, 'M9') },
        { label: 'Film z gotowych scen (podgląd)', start: () => Api.filmRun(episodeId, 'M9', { partial: true }) },
        { label: 'Tylko sceny, bez filmu', start: () => Api.filmRun(episodeId, 'M9', { scenes_only: true, partial: true }) },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);

    const first = select('Od fazy', 'M1', PHASES);
    const last = select('Do fazy', 'M9', PHASES);
    const all = FilmUI.job({
      episodeId, phase: 'MALL', title: 'Wszystko po kolei',
      help: 'Fazy jedna po drugiej, każda dokańcza tylko to, czego brakuje. Bez zatrzymania na poprawki — portrety, kwestie i klatki '
        + 'warto obejrzeć w kartach 3–5, zanim ruszy wideo (ustaw wtedy „Do fazy”).',
      buttons: [{ label: 'Uruchom fazy', primary: true, start: () => Api.filmRun(episodeId, 'MALL', { first: first.input.value, last: last.input.value }) }],
      onDone: () => load(),
    });
    const grid = el('div', { className: 'field-grid' });
    grid.append(first.wrap, last.wrap);
    all.card.insertBefore(grid, all.card.children[2]);
    container.appendChild(all.card);

    const fin = makeCard('Film');
    const t = over.totals;
    fin.appendChild(el('div', { innerHTML:
      `${tag(`scen: ${over.scenes.length}`, 'ok')} ${FilmUI.done(t.frames, t.shots, 'klatki')} ${FilmUI.done(t.videos, t.shots, 'wideo')} `
      + `${FilmUI.done(t.upscaled, t.shots, 'upscale')} ${FilmUI.done(over.scenes.filter(s => s.has_segment).length, over.scenes.filter(s => s.shots).length, 'sceny zmontowane')} `
      + `${tag(secs(t.duration_s), 'ok')}` }));
    if (over.has_final) fin.appendChild(video('final/film.mp4', 420));
    else fin.appendChild(el('div', { className: 'field-hint', textContent: 'Film nie jest jeszcze zmontowany.' }));
    container.appendChild(fin);

    const list = makeCard('Sceny');
    for (const s of over.scenes) {
      const row = el('div', { className: 'btn-row' });
      row.appendChild(el('span', { innerHTML: `<b>${escapeHtml(s.id)}</b> ${escapeHtml(s.title)} <span class="field-hint">${secs(s.shots_duration_s || s.duration_s)}</span> `
        + `${FilmUI.done(s.videos, s.shots, 'wideo')} ${s.has_music ? tag('muzyka', 'ok') : tag('bez muzyki', 'warn')} `
        + `${s.has_segment ? tag('zmontowana', 'ok') : tag('niezmontowana', 'warn')}` }));
      if (s.has_segment) {
        const show = el('button', { className: 'btn', textContent: 'Podgląd' });
        show.addEventListener('click', () => { show.replaceWith(video(`segments/${s.id}.mp4`, 240)); });
        row.appendChild(show);
      }
      const redo = el('button', { className: 'btn', textContent: 'Montuj tę scenę' });
      redo.addEventListener('click', () => job.run(() => Api.filmRun(episodeId, 'M9', { scenes: [s.id] })));
      row.appendChild(redo);
      list.appendChild(row);
    }
    container.appendChild(list);
  }

  registerPanel('m9', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
