(function () {
  const container = document.getElementById('panel-m0');
  const { el, field, select, saveButton, tag, secs } = FilmUI;
  let episodeId = null;
  const ROLES = [['prose', 'proza (powieść) — do adaptacji'], ['screenplay', 'scenariusz — sceny i kwestie dosłownie'],
    ['shots', 'lista ujęć do scen'], ['sound', 'dźwięk i muzyka do scen'], ['design', 'scenografia / założenia obrazu'],
    ['sound_design', 'założenia dźwięku i muzyki'], ['outline', 'konspekt — nieużywany'], ['characters', 'karty postaci']];

  function addPickers(f) {
    const row = el('div', { className: 'btn-row' });
    const pick = (label, directory) => {
      const b = el('button', { className: 'btn', type: 'button', textContent: label });
      b.addEventListener('click', async () => {
        b.disabled = true;
        try {
          const res = await Api.filmPick(directory, f.input.value.trim());
          if (res.path) f.input.value = res.path;
        } catch (e) { toast(e.message, 'error'); } finally { b.disabled = false; }
      });
      return b;
    };
    row.append(pick('Wybierz katalog…', true), pick('Wybierz plik…', false));
    f.input.after(row);
  }

  function createCard() {
    const card = makeCard('Nowy film');
    const title = field('Tytuł', '');
    const src = field('Scenariusz / powieść', '', {
      hint: 'Plik albo katalog (z podkatalogami). Czytane są .docx, .pdf, .txt i .md, w kolejności: prolog, części i rozdziały wg numerów, epilog. '
        + 'Może to być powieść (program zrobi adaptację) albo gotowy pakiet: scenariusz, listy ujęć, dźwięk, scenografia (program wykona go bez zmian).' });
    const chr = field('Karty postaci (opcjonalnie)', '', {
      hint: 'Plik albo katalog z opisami postaci — mają pierwszeństwo przy wyglądzie i głosie bohaterów.' });
    addPickers(src);
    addPickers(chr);
    const minutes = field('Docelowa długość filmu (min)', '100', { type: 'number', width: '260px' });
    card.append(title.wrap, src.wrap, chr.wrap, minutes.wrap);
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Utwórz film', async () => {
      const epi = await Api.filmCreate({ title: title.input.value, source_path: src.input.value.trim(),
        characters_path: chr.input.value.trim(), settings: { target_minutes: Number(minutes.input.value) || null } });
      toast(`Utworzono film ${epi.episode_id}.`, 'ok');
      await selectNewPodcast(epi.episode_id);
    }, true));
    card.appendChild(row);
    return card;
  }

  function settingsCard(epi) {
    const s = epi.settings;
    const card = makeCard(`Ustawienia — ${epi.title}`);
    const st = epi.stats;
    card.appendChild(el('div', { innerHTML:
      `${tag(`części źródła: ${st.units}`, st.units ? 'ok' : 'warn')} ${tag(`postacie: ${st.characters}`, st.characters ? 'ok' : 'warn')} `
      + `${tag(`sceny: ${st.scenes}`, st.scenes ? 'ok' : 'warn')} ${tag(`ujęcia: ${st.shots}`, st.shots ? 'ok' : 'warn')} `
      + `${tag(`czas: ${secs(st.duration_s)} (cel ${secs(epi.target_s)})`, 'ok')} ${st.has_final ? tag('film zmontowany', 'ok') : ''}` }));
    card.appendChild(el('div', { className: 'field-hint', textContent: epi.screenplay
      ? 'Film według scenariusza: sceny, ich kolejność i kwestie są brane dosłownie z pliku scenariusza; ujęcia z listy ujęć, '
        + 'efekty i muzyka z dokumentów dźwięku (jeśli są wśród plików). Długość filmu wynika ze scenariusza.'
      : 'Adaptacja prozy: program sam dzieli tekst na sceny i pisze kwestie na podstawie tekstu.' }));
    const minutes = field('Docelowa długość filmu (min)', s.target_minutes ?? Math.round(epi.target_s / 60), { type: 'number', width: '260px',
      hint: epi.screenplay ? 'Nieużywane przy filmie według scenariusza.'
        : 'Czas dzielony na części źródła proporcjonalnie do długości tekstu. Zmiana działa na sceny liczone po niej (karta 1).' });
    const lang = select('Język dialogów', s.language, Object.entries(epi.languages).map(([k, v]) => [k, `${k} — ${v}`]));
    lang.wrap.style.maxWidth = '260px';
    const narrator = el('div', { className: 'checkbox-row' });
    const nb = el('input', { type: 'checkbox', id: 'film-narrator', checked: !!s.narrator });
    narrator.append(nb, el('label', { htmlFor: 'film-narrator', textContent: 'Lektor z offu (narracja nad ujęciami bez dialogu)' }));
    const nvoice = field('Opis głosu lektora (po angielsku)', s.narrator_voice, {
      hint: 'VoxCPM tworzy głos z opisu, np. „a middle-aged man, deep warm calm storyteller voice, slow pace”.' });
    const style = field('Styl obrazu — dopisek do każdej klatki (po angielsku)', s.visual_style, { textarea: true, rows: 2,
      hint: 'Puste = domyślny z configu (film_flux.frame_suffix): fotorealistyczny kadr filmowy.' });
    card.append(minutes.wrap, lang.wrap, narrator, nvoice.wrap, style.wrap);
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Zapisz ustawienia', async () => {
      await Api.filmSettings(episodeId, { target_minutes: Number(minutes.input.value) || null, language: lang.input.value,
        narrator: nb.checked, narrator_voice: nvoice.input.value.trim(), visual_style: style.input.value.trim() });
      toast('Ustawienia zapisane.', 'ok');
      load();
    }, true));
    card.appendChild(row);
    card.appendChild(el('div', { className: 'field-hint',
      textContent: 'Włączenie albo wyłączenie lektora działa na ujęcia rozpisywane po zmianie (karta 2).' }));
    return card;
  }

  function sourcesCard(epi) {
    const card = makeCard('Pliki źródłowe');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Zaznaczone pliki wchodzą do filmu w tej kolejności, każdy w swojej roli (rodzaj rozpoznany z treści i nazwy — popraw, jeśli się myli). '
      + 'Gdy choć jeden plik jest scenariuszem, film powstaje według niego, bez pisania scen od nowa; listy ujęć i dźwięk są przypinane '
      + 'do scen po części filmu (Prologue / Act N / Ending) i numerze sceny. Zmiana wyboru, kolejności albo rodzaju plików fabuły '
      + 'powoduje analizę od nowa (karta 1).' }));
    let items = epi.sources.map(s => ({ ...s }));
    const list = el('div', { className: 'file-list' });
    const draw = () => {
      list.innerHTML = '';
      items.forEach((s, i) => {
        const row = el('div', { className: 'file-row' });
        const cb = el('input', { type: 'checkbox', checked: s.use });
        cb.addEventListener('change', () => { s.use = cb.checked; });
        const up = el('button', { className: 'btn btn--icon', textContent: '▲', title: 'wyżej' });
        const down = el('button', { className: 'btn btn--icon', textContent: '▼', title: 'niżej' });
        up.addEventListener('click', () => { if (i) { [items[i - 1], items[i]] = [items[i], items[i - 1]]; draw(); } });
        down.addEventListener('click', () => { if (i < items.length - 1) { [items[i + 1], items[i]] = [items[i], items[i + 1]]; draw(); } });
        const name = el('span', { className: 'file-row__name', textContent: s.name });
        const role = el('select');
        role.innerHTML = ROLES.map(([k, l]) => `<option value="${k}">${escapeHtml(l)}</option>`).join('');
        role.value = s.role;
        role.style.maxWidth = '280px';
        role.addEventListener('change', () => { s.role = role.value; });
        const meta = el('span', { className: 'file-row__meta', textContent: `${s.chars} zn.${s.note ? ' · ' + s.note : ''}` });
        row.append(cb, up, down, name, role, meta);
        list.appendChild(row);
      });
    };
    draw();
    card.appendChild(list);
    const row = el('div', { className: 'btn-row' });
    row.appendChild(saveButton('Zapisz wybór, kolejność i rodzaje', async () => {
      await Api.filmSources(episodeId, items.map(s => ({ id: s.id, use: s.use, role: s.role })));
      toast('Pliki źródłowe zapisane.', 'ok');
      load();
    }, true));
    card.appendChild(row);
    return card;
  }

  async function load() {
    container.innerHTML = '';
    if (episodeId) {
      try {
        const epi = await Api.filmEpisode(episodeId);
        container.append(settingsCard(epi), sourcesCard(epi));
      } catch (err) { toastError(err); }
    }
    container.appendChild(createCard());
  }

  registerPanel('m0', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
