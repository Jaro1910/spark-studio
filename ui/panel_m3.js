(function () {
  const container = document.getElementById('panel-m3');
  const { el, field, select, saveButton, tag } = FilmUI;
  let episodeId = null;
  let job = null;

  function characterCard(c) {
    const card = makeCard(`${c.name} · ${c.id}`);
    const top = el('div', { className: 'btn-row' });
    top.style.alignItems = 'flex-start';
    if (c.has_portrait) {
      const img = el('img', { src: Api.filmFileUrl(episodeId, `portraits/${c.id}.png`, c.portrait_at || FilmUI.state.stamp), alt: '', loading: 'lazy' });
      img.style.cssText = 'height:300px;border-radius:4px;';
      top.appendChild(img);
    }
    const side = el('div');
    side.style.flex = '1';
    side.appendChild(el('div', { innerHTML:
      `${tag(`sceny: ${c.scene_count}`, 'ok')} `
      + (c.needs_portrait ? (c.has_portrait ? tag(c.portrait_own ? 'własne zdjęcie' : 'portret gotowy', 'ok') : tag('potrzebny portret', 'warn'))
        : tag('epizod — bez portretu, opis idzie do promptu klatki', 'ok'))
      + ` ${c.has_voice ? tag('próbka głosu', 'ok') : ''}`
      + (c.aliases && c.aliases.length ? ` <span class="field-hint">także: ${escapeHtml(c.aliases.join(', '))}</span>` : '') }));
    const name = field('Imię', c.name);
    const role = select('Rola', c.role, [['main', 'główna'], ['supporting', 'drugoplanowa'], ['minor', 'epizodyczna']]);
    const desc = field('Opis wizualny', c.description, { textarea: true, rows: 3 });
    const prompt = field('Prompt portretu (FLUX, po angielsku)', c.portrait_prompt, { textarea: true, rows: 4 });
    const voice = field('Opis głosu (VoxCPM, po angielsku)', c.voice_description,
      { hint: 'np. „an elderly man, deep weathered hoarse voice, speaks slowly and gravely”' });
    side.append(name.wrap, role.wrap, desc.wrap, prompt.wrap, voice.wrap);
    top.appendChild(side);
    card.appendChild(top);
    const save = () => Api.filmCharacterEdit(episodeId, c.id, { name: name.input.value, role: role.input.value,
      description: desc.input.value, portrait_prompt: prompt.input.value, voice_description: voice.input.value });
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Zapisz', async () => { await save(); toast(`${c.name}: zapisano.`, 'ok'); load(); }));
    const gen = el('button', { className: 'btn', textContent: c.has_portrait ? 'Generuj portret ponownie' : 'Generuj portret' });
    gen.addEventListener('click', async () => {
      try { await save(); } catch (err) { toastError(err); return; }
      job.run(() => Api.filmRun(episodeId, 'M3', { only: [c.id] }));
    });
    const ownIn = el('input', { type: 'file', accept: 'image/*' });
    ownIn.style.display = 'none';
    const own = el('button', { className: 'btn', textContent: 'Wgraj własne zdjęcie' });
    own.addEventListener('click', () => ownIn.click());
    ownIn.addEventListener('change', async () => {
      if (!ownIn.files.length) return;
      try { await Api.filmPortraitUpload(episodeId, c.id, ownIn.files[0]); toast(`${c.name}: zdjęcie zapisane.`, 'ok'); load(); }
      catch (err) { toastError(err); }
    });
    row.append(gen, own, ownIn);
    if (c.has_voice) row.appendChild(FilmUI.audio(episodeId, `voices/${c.id}.wav`));
    card.appendChild(row);
    return card;
  }

  async function load() {
    if (!FilmUI.need(container, episodeId)) return;
    let data;
    try { data = await Api.filmCharacters(episodeId); } catch (err) { toastError(err); return; }
    FilmUI.state.stamp = Date.now();
    container.innerHTML = '';
    job = FilmUI.job({
      episodeId, phase: 'M3', title: 'Portrety postaci',
      help: 'FLUX.2 klein (film_flux): portret dla każdej postaci głównej i powracającej, która go nie ma. '
        + 'Po zmianie portretu wygeneruj ponownie klatki z tą postacią (karta 5).',
      buttons: [{ label: 'Generuj brakujące portrety', primary: true, start: () => Api.filmRun(episodeId, 'M3') }],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    const order = { main: 0, supporting: 1, minor: 2 };
    data.characters.slice().sort((a, b) => (order[a.role] - order[b.role]) || (b.scene_count - a.scene_count))
      .forEach(c => container.appendChild(characterCard(c)));
    if (!data.characters.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Brak postaci — najpierw karta 1 (Analiza).' }));
  }

  registerPanel('m3', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
