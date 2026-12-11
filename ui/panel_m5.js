(function () {
  const container = document.getElementById('panel-m5');
  const { el, field, saveButton, tag } = FilmUI;
  let episodeId = null;
  let job = null;

  function shotCard(sh, names) {
    const card = makeCard(`${sh.id} · ${sh.duration_s} s`);
    const row = el('div', { className: 'btn-row' });
    row.style.alignItems = 'flex-start';
    if (sh.has_frame) {
      const url = Api.filmFileUrl(episodeId, `frames/${sh.id}.png`, sh.frame_at || FilmUI.state.stamp);
      const a = el('a', { href: url, target: '_blank', rel: 'noopener' });
      const img = el('img', { src: url, alt: '', loading: 'lazy' });
      img.style.cssText = 'width:480px;max-width:100%;border-radius:4px;';
      a.appendChild(img);
      row.appendChild(a);
    } else row.insertAdjacentHTML('beforeend', tag('brak klatki', 'warn'));
    const side = el('div');
    side.style.flex = '1';
    side.appendChild(el('div', { textContent: sh.visual }));
    side.appendChild(el('div', { className: 'field-hint', textContent:
      `W kadrze: ${(sh.characters || []).map(c => names[c] || c).join(', ') || '—'}`
      + (sh.frame_refs ? ` · portrety-referencje: ${sh.frame_refs.map(c => names[c] || c).join(', ') || 'brak'}` : '')
      + (sh.frame_seed != null ? ` · seed ${sh.frame_seed}` : '') }));
    const prompt = field('Prompt klatki', sh.frame_prompt, { textarea: true, rows: 5 });
    side.appendChild(prompt.wrap);
    const act = el('div', { className: 'btn-row' });
    const save = () => Api.filmShotEdit(episodeId, sh.id, { frame_prompt: prompt.input.value });
    act.appendChild(saveButton('Zapisz prompt', async () => { await save(); toast(`${sh.id}: prompt zapisany.`, 'ok'); }));
    const gen = el('button', { className: 'btn', textContent: sh.has_frame ? 'Generuj ponownie' : 'Generuj klatkę' });
    gen.addEventListener('click', async () => {
      try { await save(); } catch (err) { toastError(err); return; }
      job.run(() => Api.filmRun(episodeId, 'M5', { only: [sh.id] }));
    });
    act.appendChild(gen);
    side.appendChild(act);
    row.appendChild(side);
    card.appendChild(row);
    return card;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    let chars;
    try { chars = (await Api.filmCharacters(episodeId)).characters; } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    let picker = null;
    job = FilmUI.job({
      episodeId, phase: 'M5', title: 'Klatki ujęć',
      help: 'FLUX.2 klein (film_flux): klatka dla każdego ujęcia, które jej nie ma. Postacie główne i powracające muszą mieć portret (karta 3). '
        + 'Nowa klatka usuwa dotychczasowe wideo i opis ruchu tego ujęcia.',
      buttons: [
        { label: 'Generuj brakujące (cały film)', primary: true, start: () => Api.filmRun(episodeId, 'M5') },
        { label: 'Generuj brakujące w wybranej scenie', start: () => Api.filmRun(episodeId, 'M5', { scenes: [picker.sceneId()] }) },
        { label: 'Wybrana scena od nowa', start: () => Api.filmRun(episodeId, 'M5', { scenes: [picker.sceneId()], force: true }) },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    const names = Object.fromEntries(chars.map(c => [c.id, c.name]));
    try {
      picker = await FilmUI.scenePicker(container, episodeId, (scene, body) => {
        scene.shots.forEach(sh => body.appendChild(shotCard(sh, names)));
        if (!scene.shots.length) body.appendChild(el('div', { className: 'panel-empty', textContent: 'Scena nie ma ujęć (karta 2).' }));
      }, s => `klatki ${s.frames}/${s.shots}`);
    } catch (err) { toastError(err); }
  }

  registerPanel('m5', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
