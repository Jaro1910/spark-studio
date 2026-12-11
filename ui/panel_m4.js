(function () {
  const container = document.getElementById('panel-m4');
  const { el, tag } = FilmUI;
  let episodeId = null;
  let job = null;

  function voicesCard(chars) {
    const card = makeCard('Głosy postaci');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Opis głosu zmienisz w karcie 3 (postacie) i w karcie 0 (lektor). „Nowa próbka” tworzy głos od nowa z opisu '
      + 'i usuwa dotychczasowe nagrania tej postaci — nagraj je potem przyciskiem u góry.' }));
    const voices = [...chars.characters.filter(c => c.has_voice).map(c => ({ id: c.id, name: c.name, text: c.voice_description }))];
    if (chars.narrator_has_voice) voices.unshift({ id: 'narrator', name: 'Lektor', text: '' });
    for (const v of voices) {
      const row = el('div', { className: 'btn-row' });
      row.appendChild(el('span', { innerHTML: `<b>${escapeHtml(v.name)}</b> <span class="field-hint">${escapeHtml(v.text)}</span>` }));
      row.appendChild(FilmUI.audio(episodeId, `voices/${v.id}.wav`));
      const redo = el('button', { className: 'btn', textContent: 'Nowa próbka' });
      redo.addEventListener('click', () => {
        if (!confirm(`${v.name}: nowy głos z opisu; dotychczasowe nagrania tej postaci zostaną usunięte. Kontynuować?`)) return;
        job.run(() => Api.filmRun(episodeId, 'M4', { voices: [v.id], voices_only: true }));
      });
      row.appendChild(redo);
      card.appendChild(row);
    }
    if (!voices.length) card.appendChild(el('div', { className: 'field-hint', textContent: 'Próbki głosu powstaną przy pierwszym nagrywaniu.' }));
    return card;
  }

  function shotRow(sh, names) {
    const card = makeCard(`${sh.id} · ${sh.duration_s} s`);
    for (const [key, has, file, who] of [
      ['line', sh.has_line, `audio/${sh.id}_line.wav`, names[sh.speaker] || (sh.speaker ? sh.speaker : 'BRAK POSTACI — ustaw w karcie 2')],
      ['narration', sh.has_narration, `audio/${sh.id}_nar.wav`, 'Lektor']]) {
      if (!sh[key]) continue;
      const row = el('div', { className: 'btn-row' });
      row.appendChild(el('span', { innerHTML: `<b>${escapeHtml(who)}</b>${key === 'line' && sh.emotion ? ` <span class="field-hint">(${escapeHtml(sh.emotion)})</span>` : ''}: ${escapeHtml(sh[key])}` }));
      if (has) row.appendChild(FilmUI.audio(episodeId, file));
      else row.insertAdjacentHTML('beforeend', tag('brak nagrania', 'warn'));
      card.appendChild(row);
    }
    const act = el('div', { className: 'btn-row' });
    const redo = el('button', { className: 'btn', textContent: 'Nagraj ponownie' });
    redo.addEventListener('click', () => job.run(() => Api.filmRun(episodeId, 'M4', { only: [sh.id] })));
    act.appendChild(redo);
    card.appendChild(act);
    return card;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    let chars;
    try { chars = await Api.filmCharacters(episodeId); } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    let picker = null;
    job = FilmUI.job({
      episodeId, phase: 'M4', title: 'Głosy i kwestie',
      help: 'VoxCPM2 (tts_voxcpm): brakujące próbki głosu, potem brakujące kwestie i narracja. Czas ujęcia z kwestią = '
        + 'nagranie + krótka cisza przed i po; nagranie dłuższe niż ok. 9 s dzieli ujęcie na dwa.',
      buttons: [
        { label: 'Nagraj brakujące (cały film)', primary: true, start: () => Api.filmRun(episodeId, 'M4') },
        { label: 'Nagraj brakujące w wybranej scenie', start: () => Api.filmRun(episodeId, 'M4', { scenes: [picker.sceneId()] }) },
      ],
      onDone: () => load(),
    });
    container.append(job.card, voicesCard(chars));
    const names = Object.fromEntries(chars.characters.map(c => [c.id, c.name]));
    try {
      picker = await FilmUI.scenePicker(container, episodeId, (scene, body) => {
        const spoken = scene.shots.filter(sh => sh.line || sh.narration);
        spoken.forEach(sh => body.appendChild(shotRow(sh, names)));
        if (!spoken.length) body.appendChild(el('div', { className: 'panel-empty', textContent: 'W tej scenie nikt nie mówi.' }));
      }, s => `nagrania ${s.lines_ready}/${s.lines}`);
    } catch (err) { toastError(err); }
  }

  registerPanel('m4', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
