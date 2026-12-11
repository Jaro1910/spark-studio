(function () {
  const container = document.getElementById('panel-m2');
  const { el, field, select, saveButton, tag, secs } = FilmUI;
  let episodeId = null;
  let job = null;

  const fxText = (fx) => (fx || []).map(f => `${f.start_s} | ${f.duration_s} | ${f.prompt}`).join('\n');
  const fxParse = (text) => text.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const p = l.split('|').map(x => x.trim());
    return p.length >= 3 ? { start_s: Number(p[0]) || 0, duration_s: Number(p[1]) || 0, prompt: p.slice(2).join(' | ') }
      : { start_s: 0, duration_s: 0, prompt: l };
  });

  function shotCard(sh, chars) {
    const card = makeCard(`${sh.id}${sh.source_shot ? ` · ujęcie ${sh.source_shot} z listy` : ''} · ${sh.kind === 'dialog' ? 'kwestia' : 'akcja'} · ${sh.duration_s} s`);
    if (sh.source_line) card.appendChild(el('div', { className: 'field-hint', textContent: 'Kwestia wzięta dosłownie ze scenariusza.' }));
    card.appendChild(el('div', { innerHTML:
      `${tag(sh.video_kind === 's2v' ? 'wideo z audio (S2V)' : 'wideo z klatki (I2V)', 'ok')} `
      + `${sh.has_frame ? tag('klatka', 'ok') : tag('brak klatki', 'warn')} ${sh.has_video ? tag('wideo', 'ok') : tag('brak wideo', 'warn')}` }));
    const grid = el('div', { className: 'field-grid' });
    const kind = select('Rodzaj', sh.kind, [['dialog', 'dialog — ktoś mówi'], ['action', 'akcja']]);
    const dur = field('Czas (s)', sh.duration_s, { type: 'number' });
    const speaker = select('Mówi', sh.speaker || '', [['', '—'], ...chars.map(c => [c.id, c.name])]);
    const people = field('Postacie w kadrze (id po przecinku)', (sh.characters || []).join(', '),
      { hint: chars.map(c => c.id).join(', ') });
    grid.append(kind.wrap, dur.wrap, speaker.wrap, people.wrap);
    const face = el('div', { className: 'checkbox-row' });
    const fb = el('input', { type: 'checkbox', id: `face-${sh.id}`, checked: !!sh.face_visible });
    face.append(fb, el('label', { htmlFor: `face-${sh.id}`, textContent: 'Twarz mówiącego w kadrze (ruch ust z audio kwestii)' }));
    const line = field('Kwestia', sh.line, { textarea: true, rows: 2 });
    const emotion = field('Sposób mówienia (po angielsku: emocja, tempo)', sh.emotion);
    const narration = field('Narracja lektora', sh.narration, { textarea: true, rows: 2 });
    const visual = field('Opis wizualny', sh.visual, { textarea: true, rows: 2 });
    const prompt = field('Prompt klatki (FLUX, po angielsku; postacie po imieniu)', sh.frame_prompt, { textarea: true, rows: 4 });
    const camera = field('Kamera', sh.camera);
    const fx = field('Efekty dźwiękowe (start | długość | opis)', fxText(sh.fx), { textarea: true, rows: 3 });
    card.append(grid, face, line.wrap, emotion.wrap, narration.wrap, visual.wrap, prompt.wrap, camera.wrap, fx.wrap);
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Zapisz ujęcie', async () => {
      await Api.filmShotEdit(episodeId, sh.id, {
        kind: kind.input.value, duration_s: Number(dur.input.value), speaker: speaker.input.value || null,
        characters: people.input.value.split(',').map(x => x.trim()).filter(Boolean), face_visible: fb.checked,
        line: line.input.value, emotion: emotion.input.value, narration: narration.input.value, visual: visual.input.value,
        frame_prompt: prompt.input.value, camera: camera.input.value, fx: fxParse(fx.input.value) });
      toast(`Ujęcie ${sh.id} zapisane.`, 'ok');
    }));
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
      episodeId, phase: 'M2', title: 'Ujęcia',
      help: 'Qwen 4 przez Stratę (uruchamiana i zamykana sama): każda scena -> ujęcia nie dłuższe niż 10 s. Sceny, które mają ujęcia, są pomijane. '
        + 'Po zmianie kwestii nagraj ją ponownie (karta 4), po zmianie promptu klatki — wygeneruj klatkę ponownie (karta 5).',
      buttons: [
        { label: 'Rozpisz sceny bez ujęć', primary: true, start: () => Api.filmRun(episodeId, 'M2') },
        { label: 'Rozpisz wybraną scenę od nowa', start: () => {
          const sid = picker && picker.sceneId();
          if (!sid) return Promise.reject(new Error('brak sceny'));
          if (!confirm(`Scena ${sid}: obecne ujęcia, ich nagrania, klatki i wideo zostaną usunięte. Kontynuować?`)) return Promise.reject(new Error('anulowano'));
          return Api.filmRun(episodeId, 'M2', { scenes: [sid] });
        } },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    try {
      picker = await FilmUI.scenePicker(container, episodeId, (scene, body) => {
        const info = makeCard(`${scene.id} · ${scene.title}`);
        info.appendChild(el('div', { className: 'field-hint',
          textContent: `${scene.location} · ${scene.time_of_day} · cel ${secs(scene.duration_s)}, ujęcia razem ${secs(scene.shots_duration_s)}` }));
        info.appendChild(el('div', { textContent: scene.summary }));
        body.appendChild(info);
        scene.shots.forEach(sh => body.appendChild(shotCard(sh, chars)));
        if (!scene.shots.length) body.appendChild(el('div', { className: 'panel-empty', textContent: 'Scena nie ma jeszcze ujęć.' }));
      }, s => secs(s.shots_duration_s || s.duration_s));
    } catch (err) { toastError(err); }
  }

  registerPanel('m2', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
