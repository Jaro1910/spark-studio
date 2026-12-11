(function () {
  const container = document.getElementById('panel-m7');
  const { el, field, saveButton, tag } = FilmUI;
  let episodeId = null;
  let motionJob = null;
  let videoJob = null;

  function shotCard(sh) {
    const s2v = sh.video_kind === 's2v';
    const card = makeCard(`${sh.id} · ${s2v ? 'twarz + audio kwestii (S2V)' : 'obraz animowany (I2V)'} · ${sh.duration_s} s`);
    const row = el('div', { className: 'btn-row' });
    row.style.alignItems = 'flex-start';
    if (sh.has_frame) {
      const img = el('img', { src: Api.filmFileUrl(episodeId, `frames/${sh.id}.png`, sh.frame_at || FilmUI.state.stamp), alt: '', loading: 'lazy' });
      img.style.cssText = 'height:200px;border-radius:4px;';
      row.appendChild(img);
    } else row.insertAdjacentHTML('beforeend', tag('brak klatki (karta 5)', 'warn'));
    if (sh.has_video) {
      const v = el('video', { controls: true, preload: 'none', src: Api.filmFileUrl(episodeId, `video/${sh.id}.mp4`, FilmUI.state.stamp) });
      v.style.cssText = 'height:200px;border-radius:4px;background:#000;';
      row.appendChild(v);
    } else row.insertAdjacentHTML('beforeend', tag('brak wideo', 'warn'));
    card.appendChild(row);
    card.appendChild(el('div', { className: 'field-hint',
      textContent: `${sh.visual}${sh.line ? ` · kwestia: ${sh.line}` : ''} · kamera: ${sh.camera || '—'}${sh.video_seed != null ? ` · seed ${sh.video_seed}` : ''}` }));
    if (s2v && !sh.has_line) card.appendChild(el('div', { innerHTML: tag('brak nagrania kwestii (karta 4)', 'error') }));
    const motion = field('Opis ruchu (po angielsku)', (sh.motion || {}).prompt || '', { textarea: true, rows: 4,
      hint: s2v ? 'Ujęcie z mówiącą twarzą: bez słów o ustach i mowie — ruch ust robi silnik z audio.' : '' });
    card.appendChild(motion.wrap);
    const save = () => Api.filmShotEdit(episodeId, sh.id, { motion_prompt: motion.input.value });
    const act = el('div', { className: 'btn-row' });
    act.appendChild(saveButton('Zapisz opis ruchu', async () => { await save(); toast(`${sh.id}: opis ruchu zapisany.`, 'ok'); }));
    const redoMotion = el('button', { className: 'btn', textContent: 'Opis ruchu od nowa (VLM)' });
    redoMotion.addEventListener('click', () => motionJob.run(() => Api.filmRun(episodeId, 'M6', { only: [sh.id] })));
    const redoVideo = el('button', { className: 'btn', textContent: sh.has_video ? 'Wideo ponownie (nowy seed)' : 'Generuj wideo' });
    redoVideo.addEventListener('click', async () => {
      try { await save(); } catch (err) { toastError(err); return; }
      videoJob.run(() => Api.filmRun(episodeId, 'M7', { only: [sh.id] }));
    });
    act.append(redoMotion, redoVideo);
    card.appendChild(act);
    return card;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    container.innerHTML = '';
    let picker = null;
    const scene = () => ({ scenes: [picker.sceneId()] });
    motionJob = FilmUI.job({
      episodeId, phase: 'M6', title: 'Opis ruchu (analiza klatek)',
      help: 'Qwen 4 przez Stratę (uruchamiana i zamykana sama; musi czytać obrazy): model ogląda klatkę i opisuje ruch postaci, otoczenia i kamery na czas ujęcia.',
      buttons: [
        { label: 'Opisz brakujące (cały film)', primary: true, start: () => Api.filmRun(episodeId, 'M6') },
        { label: 'Opisz brakujące w wybranej scenie', start: () => Api.filmRun(episodeId, 'M6', scene()) },
      ],
      onDone: () => load(),
    });
    videoJob = FilmUI.job({
      episodeId, phase: 'M7', title: 'Wideo ujęć',
      help: 'Najpierw wszystkie ujęcia I2V (WAN 2.2 w venv-wan; ujęcie dłuższe niż 5 s = dwa odcinki łączone ostatnią klatką), '
        + 'potem ujęcia S2V (ComfyUI — musi działać). Gotowe ujęcia są pomijane, fazę można przerwać i wznowić.',
      buttons: [
        { label: 'Generuj brakujące (cały film)', primary: true, start: () => Api.filmRun(episodeId, 'M7') },
        { label: 'Generuj brakujące w wybranej scenie', start: () => Api.filmRun(episodeId, 'M7', scene()) },
      ],
      onDone: () => load(),
    });
    container.append(motionJob.card, videoJob.card);
    try {
      picker = await FilmUI.scenePicker(container, episodeId, (sc, body) => {
        sc.shots.forEach(sh => body.appendChild(shotCard(sh)));
        if (!sc.shots.length) body.appendChild(el('div', { className: 'panel-empty', textContent: 'Scena nie ma ujęć (karta 2).' }));
      }, s => `ruch ${s.motions}/${s.shots}, wideo ${s.videos}/${s.shots}`);
    } catch (err) { toastError(err); }
  }

  registerPanel('m7', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
