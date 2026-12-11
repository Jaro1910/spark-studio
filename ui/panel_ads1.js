(function () {
  const container = document.getElementById('panel-ads1');
  const { el } = AdsUI;
  let episodeId = null;
  let task = null;
  let meta = null;

  function newEpisodeCard() {
    const card = makeCard('Nowy odcinek reklamy');
    const field = el('div', { className: 'field' }, '<label>Nazwa odcinka (dla Ciebie)</label>');
    const input = el('input', { type: 'text' });
    field.appendChild(input);
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Utwórz odcinek' });
    row.appendChild(btn);
    card.append(field, row);
    btn.addEventListener('click', async () => {
      setBusy(btn, true, 'Tworzę…');
      try {
        const created = await Api.adsCreate(input.value);
        toast('Odcinek utworzony.', 'ok');
        await selectNewPodcast(created.id);
      } catch (err) { toastError(err); } finally { setBusy(btn, false); }
    });
    return card;
  }

  function taskCard() {
    const card = makeCard('Zadanie');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Opisz własnymi słowami, jakiej reklamy potrzebujesz. Wszystko, co ważne — także długość, platformy, '
      + 'języki czy format — tylko jeśli mają być konkretne. Resztę model ustali sam.' }));
    const area = el('textarea', { rows: 8, value: task.task || '' });
    area.style.fontFamily = 'inherit';
    area.style.fontSize = '14px';
    const field = el('div', { className: 'field' });
    field.appendChild(area);
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz zadanie' });
    row.appendChild(save);
    card.append(field, row);
    save.addEventListener('click', async () => {
      setBusy(save, true, 'Zapis…');
      try { task = await Api.adsTaskSave(episodeId, { task: area.value }); toast('Zadanie zapisane.', 'ok'); }
      catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
    return card;
  }

  function colorsCard() {
    const max = meta.max_brand_colors || 8;
    const card = makeCard(`Kolory marki (opcjonalnie, max ${max})`);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Puste = model odczyta kolory z materiałów (logo, zdjęcia, strona).' }));
    let colors = [...(task.colors || [])];
    const row = el('div', { className: 'btn-row' });
    const draw = () => {
      row.innerHTML = '';
      colors.forEach((c, i) => {
        const item = el('span', {});
        item.style.cssText = 'display:inline-flex;align-items:center;gap:4px;margin-right:10px;';
        const pick = el('input', { type: 'color', value: c.toLowerCase() });
        const code = el('span', { className: 'field-hint', textContent: c });
        pick.addEventListener('input', () => { colors[i] = pick.value.toUpperCase(); code.textContent = colors[i]; });
        const del = el('button', { className: 'btn btn--icon', title: 'Usuń kolor', textContent: '✕' });
        del.addEventListener('click', () => { colors.splice(i, 1); draw(); });
        item.append(pick, code, del);
        row.appendChild(item);
      });
      if (colors.length < max) {
        const add = el('button', { className: 'btn', textContent: '+ kolor' });
        add.addEventListener('click', () => { colors.push('#888888'); draw(); });
        row.appendChild(add);
      }
      const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz kolory' });
      save.addEventListener('click', async () => {
        try { task = await Api.adsTaskSave(episodeId, { colors }); colors = [...task.colors]; toast('Kolory zapisane.', 'ok'); draw(); }
        catch (err) { toastError(err); }
      });
      row.appendChild(save);
    };
    draw();
    card.appendChild(row);
    return card;
  }

  function addCard() {
    const card = makeCard('Dodaj materiały');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Zdjęcia, nagrania, dokumenty, logo, próbka głosu, zdjęcie osoby, muzyka — cokolwiek masz. '
      + `Obsługiwane pliki: ${meta.extensions.join(' ')}. Notatka jest opcjonalna (np. „tego głosu użyj”).` }));
    const fileInput = el('input', { type: 'file', multiple: true });
    const note = el('input', { type: 'text', placeholder: 'Notatka do dodawanych plików (opcjonalnie)' });
    const upload = el('button', { className: 'btn btn--primary', textContent: 'Dodaj pliki' });
    const r1 = el('div', { className: 'btn-row' });
    r1.append(fileInput, note, upload);
    note.style.flex = '1';

    const url = el('input', { type: 'text', placeholder: 'https://…' });
    const urlNote = el('input', { type: 'text', placeholder: 'Notatka do strony (opcjonalnie)' });
    const addUrl = el('button', { className: 'btn', textContent: 'Dodaj stronę' });
    url.style.flex = '1';
    urlNote.style.flex = '1';
    const r2 = el('div', { className: 'btn-row' });
    r2.append(url, urlNote, addUrl);
    card.append(r1, r2);

    upload.addEventListener('click', async () => {
      if (!fileInput.files.length) { toast('Wybierz pliki.', 'warn'); return; }
      setBusy(upload, true, 'Wysyłam…');
      try {
        const res = await Api.adsUpload(episodeId, fileInput.files, note.value);
        toast(`Dodano: ${res.added.length}.`, 'ok');
        res.errors.forEach(e => toast(e, 'error'));
        await load();
      } catch (err) { toastError(err); } finally { setBusy(upload, false); }
    });
    addUrl.addEventListener('click', async () => {
      setBusy(addUrl, true, 'Dodaję…');
      try { await Api.adsAddUrl(episodeId, url.value, urlNote.value); toast('Strona dodana.', 'ok'); await load(); }
      catch (err) { toastError(err); } finally { setBusy(addUrl, false); }
    });
    return card;
  }

  const KIND_LABEL = { image: 'zdjęcie', video: 'nagranie', audio: 'dźwięk', document: 'dokument', url: 'strona www' };

  function preview(m) {
    const src = m.file ? Api.adsFileUrl(episodeId, m.file) : '';
    if (m.kind === 'image') return `<img src="${src}" alt="" style="max-width:220px;max-height:160px;object-fit:contain;background:#000;">`;
    if (m.kind === 'video') return `<video src="${src}" controls preload="metadata" style="max-width:280px;max-height:180px;background:#000;"></video>`;
    if (m.kind === 'audio') return `<audio src="${src}" controls preload="none"></audio>`;
    if (m.kind === 'url') return `<a href="${escapeHtml(m.url)}" target="_blank" rel="noopener">${escapeHtml(m.url)}</a>`;
    return `<a href="${src}" target="_blank" rel="noopener">otwórz plik</a>`;
  }

  function materialRow(m) {
    const card = el('div', { className: 'card' });
    card.innerHTML = `
      <div class="btn-row" style="margin-top:0;"><strong>${escapeHtml(m.id)}</strong>
        <span class="tag">${escapeHtml(KIND_LABEL[m.kind] || m.kind)}</span>
        <span>${escapeHtml(m.original_name || m.url || '')}</span>
        ${m.size ? `<span class="field-hint">${formatBytes(m.size)}</span>` : ''}</div>
      <div style="margin:8px 0;">${preview(m)}</div>`;
    const field = el('div', { className: 'field' }, '<label>Notatka</label>');
    const note = el('textarea', { rows: 2, value: m.note || '' });
    field.appendChild(note);
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz notatkę' });
    const del = el('button', { className: 'btn', textContent: 'Usuń materiał' });
    row.append(save, del);
    card.append(field, row);
    save.addEventListener('click', async () => {
      try { await Api.adsNote(episodeId, m.id, note.value); toast('Notatka zapisana.', 'ok'); await load(); }
      catch (err) { toastError(err); }
    });
    del.addEventListener('click', async () => {
      if (!confirm(`Usunąć ${m.id} (${m.original_name || m.url}) razem z jego rozpoznaniem?`)) return;
      try { await Api.adsDeleteMaterial(episodeId, m.id); toast('Usunięto.', 'ok'); await load(); }
      catch (err) { toastError(err); }
    });
    return card;
  }

  function materialsCard() {
    const card = makeCard(`Materiały (${task.materials.length})`);
    if (!task.materials.length) {
      card.appendChild(el('div', { className: 'field-hint', textContent: 'Brak materiałów.' }));
    }
    task.materials.forEach(m => card.appendChild(materialRow(m)));
    return card;
  }

  async function load() {
    container.innerHTML = '';
    container.appendChild(newEpisodeCard());
    if (!episodeId) return;
    try {
      meta = meta || await Api.adsMeta();
      task = await Api.adsTask(episodeId);
    } catch (err) { toastError(err); return; }
    container.append(taskCard(), colorsCard(), addCard(), materialsCard());
  }

  registerPanel('ads1', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
