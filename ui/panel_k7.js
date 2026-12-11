(function () {
  const container = document.getElementById('panel-k7');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const textarea = (value, rows = 2) => {
    const ta = el('textarea', { rows, value: value || '' });
    ta.style.fontFamily = 'inherit';
    return ta;
  };
  const issueTags = (issues) => issues.map(i =>
    `<span class="tag ${i.level === 'error' ? 'tag--error' : 'tag--warn'}">${escapeHtml(i.text)}</span>`).join(' ');

  async function voicesCard(data) {
    const card = makeCard('Głosy — lektor i postacie mówiące do kamery');
    let samples = [];
    try { samples = await Api.voices(); } catch (err) { toastError(err); }
    data.speakers.forEach(sp => {
      const cur = data.voices[sp.id];
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(sp.name)}${sp.id !== 'narrator' ? ` (${escapeHtml(sp.id)})` : ''}</label>`);
      const sel = el('select');
      sel.innerHTML = '<option value="">— wybierz głos —</option>'
        + `<optgroup label="Klon z próbki (src/voices)">${samples.map(s =>
          `<option value="clone:${escapeHtml(s.filename)}">${escapeHtml(s.filename)}</option>`).join('')}</optgroup>`
        + '<option value="builtin">Głos z opisu (wpisz niżej)</option>';
      const desc = el('input', { type: 'text', placeholder: 'opis głosu po angielsku, np. a middle-aged man, deep calm voice' });
      const fromDesc = cur && cur.type === 'builtin';
      sel.value = !cur ? '' : fromDesc ? 'builtin' : `clone:${cur.name}`;
      desc.value = fromDesc ? cur.name : '';
      desc.style.display = sel.value === 'builtin' ? '' : 'none';
      const saveVoice = async (type, name) => {
        try { await Api.reklamyAudioVoice(episodeId, sp.id, type, name); toast('Głos zapisany.', 'ok'); load(); }
        catch (err) { toastError(err); }
      };
      sel.addEventListener('change', () => {
        desc.style.display = sel.value === 'builtin' ? '' : 'none';
        if (sel.value === 'builtin') { if (desc.value.trim()) saveVoice('builtin', desc.value.trim()); else desc.focus(); return; }
        const [type, ...rest] = sel.value.split(':');
        saveVoice(type || 'builtin', rest.join(':'));
      });
      desc.addEventListener('change', () => saveVoice('builtin', desc.value.trim()));
      f.append(sel, desc);
      card.appendChild(f);
    });
    if (!data.speakers.length) card.appendChild(el('div', { className: 'field-hint', textContent: 'W scenariuszu nikt nie mówi.' }));
    const row = el('div', { className: 'btn-row' });
    const input = el('input', { type: 'file', accept: '.wav,.mp3,.flac,.ogg,.m4a' });
    const up = el('button', { className: 'btn', textContent: 'Wgraj próbkę do klonowania' });
    up.addEventListener('click', async () => {
      if (!input.files.length) { toast('Wybierz plik próbki.', 'error'); return; }
      const fd = new FormData();
      fd.append('file', input.files[0]);
      try { await Api.uploadVoice(fd); toast('Próbka wgrana — wybierz ją z listy.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    row.append(input, up);
    card.appendChild(row);
    return card;
  }

  function namesCard(data) {
    const card = makeCard('Adresy www — co mówi lektor (tylko nazwa)');
    const urls = Object.keys(data.spoken_names);
    if (!urls.length) {
      card.appendChild(el('div', { className: 'field-hint', textContent: 'W tekstach mówionych i na ekranie nie ma adresów.' }));
      return card;
    }
    const inputs = {};
    urls.forEach(u => {
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(u)}</label>`);
      inputs[u] = el('input', { type: 'text', value: data.spoken_names[u] || '', placeholder: 'np. Example' });
      f.appendChild(inputs[u]);
      card.appendChild(f);
    });
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz nazwy (przelicza teksty XTTS)' });
    save.addEventListener('click', async () => {
      const names = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value]));
      try { await Api.reklamyAudioNames(episodeId, names); toast('Zapisano.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    row.appendChild(save);
    card.appendChild(row);
    return card;
  }

  function sceneCard(sc, data) {
    const card = makeCard(`${sc.id} · ${sc.kind === 's2v' ? 'mówi do kamery' : 'lektor'} — ${sc.who_name}`);
    card.appendChild(el('div', { className: 'field-hint', textContent: `Tekst ze scenariusza (napisy): ${sc.text}` }));
    const tone = el('select');
    tone.innerHTML = '<option value="">— ton —</option>' + Object.keys(data.presets)
      .map(t => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join('');
    tone.value = sc.tone || '';
    const params = el('span', { className: 'field-hint' });
    const showParams = () => {
      const p = data.presets[tone.value];
      params.textContent = p ? Object.entries(p).map(([k, v]) => `${k} ${v}`).join(' · ') : '';
    };
    tone.addEventListener('change', showParams);
    showParams();
    const top = el('div', { className: 'btn-row' });
    top.style.marginTop = '0';
    top.append(tone, params);
    card.appendChild(top);
    if (sc.tone_why) card.appendChild(el('div', { className: 'field-hint', textContent: `LLM: ${sc.tone_why}` }));
    const f = el('div', { className: 'field' }, '<label>Tekst dla XTTS (adres → nazwa, liczby słownie po polsku)</label>');
    const ta = textarea(sc.tts_text, 3);
    f.appendChild(ta);
    card.appendChild(f);
    if (sc.audio) {
      const a = el('div', { className: 'btn-row' });
      a.innerHTML = `<audio controls preload="none" src="${Api.reklamyFileUrl(episodeId, sc.audio.file)}&v=${encodeURIComponent(sc.audio.created_at)}"></audio>
        <span class="field-hint">${sc.audio.duration_s} s · ton ${escapeHtml(sc.audio.tone)} · ${escapeHtml(sc.audio.voice)}</span>`;
      card.appendChild(a);
    }
    if (sc.issues.length) card.appendChild(el('div', { innerHTML: issueTags(sc.issues) }));
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz ton i tekst' });
    const saveNow = () => Api.reklamyAudioScene(episodeId, sc.id, tone.value, ta.value);
    save.addEventListener('click', async () => {
      try { await saveNow(); toast('Zapisano.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    const gen = el('button', { className: 'btn btn--primary', textContent: 'Nagraj tę scenę' });
    gen.addEventListener('click', () => job.run(async () => {
      await saveNow();
      return Api.reklamyRunK7(episodeId, { mode: 'tts', scenes: [sc.id] });
    }));
    row.append(save, gen);
    card.appendChild(row);
    return card;
  }

  function musicCard(data) {
    const card = makeCard('Muzyka');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      `Nastrój ze scenariusza: ${data.script.music || '—'}. Długość reklamy teraz: ~${data.ad_length_s} s.` }));
    const f = el('div', { className: 'field' }, '<label>Prompt muzyki dla ACE-Step (po angielsku, bez wokalu)</label>');
    const ta = textarea(data.music_prompt, 2);
    f.appendChild(ta);
    card.appendChild(f);
    if (data.music) {
      const m = el('div', { className: 'btn-row' });
      m.innerHTML = `<audio controls preload="none" src="${Api.reklamyFileUrl(episodeId, data.music.file)}"></audio>
        <span class="tag tag--ok">${data.music.source === 'ace' ? `ACE-Step · seed ${data.music.seed}` : `Twój plik · ${escapeHtml(data.music.name || '')}`}</span>`;
      card.appendChild(m);
    }
    const row = el('div', { className: 'btn-row' });
    const gen = el('button', { className: 'btn btn--primary', textContent: 'Generuj muzykę (ACE-Step)' });
    gen.addEventListener('click', () => job.run(async () => {
      await Api.reklamyAudioMusicPrompt(episodeId, ta.value);
      return Api.reklamyRunK7(episodeId, { mode: 'music' });
    }));
    const input = el('input', { type: 'file', accept: '.mp3,.wav,.flac,.ogg,.m4a' });
    const up = el('button', { className: 'btn', textContent: 'Użyj własnego pliku' });
    up.addEventListener('click', async () => {
      if (!input.files.length) { toast('Wybierz plik muzyki.', 'error'); return; }
      try { await Api.reklamyAudioMusicFile(episodeId, input.files[0]); toast('Muzyka ustawiona.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    row.append(gen, input, up);
    card.appendChild(row);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'ACE-Step musi działać (port 8001). Poziomy: stała głośność muzyki, lektor głośniej — w montażu.' }));
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      episode = await Api.reklamyEpisode(episodeId);
      if (!episode.approvals.k6) {
        container.innerHTML = '';
        container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 6 (Obsada).' }));
        return;
      }
      data = await Api.reklamyAudio(episodeId);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    const models = makeCard(`Audio — scenariusz ${data.script.id} · ${data.script.title} · język ${data.language}`);
    models.appendChild(await ReklamyUI.modelSelect(episodeId, episode, 'llm', 'Model LLM (tony, nazwy adresów, prompt muzyki)'));
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K7', title: 'Audio',
      help: 'VoxCPM2 (silnik F3), ton sceny = styl z tts_voxcpm.tone_styles; przed TTS i ACE-Step zwalniana jest Ollama.',
      buttons: [
        { label: 'Przygotuj: tony, nazwy adresów, prompt muzyki (LLM)', start: () => Api.reklamyRunK7(episodeId, { mode: 'prepare' }) },
        { label: 'Nagraj brakujące / nieaktualne', primary: true, start: () => Api.reklamyRunK7(episodeId, { mode: 'tts', only_stale: true }) },
        { label: 'Nagraj wszystkie od nowa', start: () => Api.reklamyRunK7(episodeId, { mode: 'tts' }) },
      ],
      onDone: () => load(),
    });
    container.append(models, await voicesCard(data), namesCard(data), job.card);
    data.scenes.forEach(sc => container.appendChild(sceneCard(sc, data)));
    if (!data.scenes.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Scenariusz nie ma tekstu mówionego.' }));
    container.appendChild(musicCard(data));
    const errors = data.problems.filter(p => p.level === 'error');
    if (errors.length) {
      const pc = makeCard('Do zrobienia przed zatwierdzeniem');
      pc.appendChild(el('div', { innerHTML: issueTags(errors) }));
      container.appendChild(pc);
    }
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k7', approvedAt: episode.approvals.k7,
      hint: 'Zatwierdź, gdy każda scena ma aktualne nagranie, głosy są wybrane i jest muzyka.',
      onChange: load,
    }));
  }

  registerPanel('k7', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
