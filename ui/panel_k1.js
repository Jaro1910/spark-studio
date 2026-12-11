(function () {
  const container = document.getElementById('panel-k1');
  const { el } = ReklamyUI;
  let episodeId = null;
  let meta = null;
  let form = null;
  let colors = [];
  const textInputs = {};
  const fileUse = {};

  const TEXT_LABELS = {
    product_name: ['Nazwa produktu', 'input'],
    product_use: ['Zastosowanie produktu', 'textarea'],
    price: ['Cena produktu', 'input'],
    url: ['Adres URL (strona produktu — pobierana tylko, gdy zaznaczona jako źródło)', 'input'],
    style: ['Styl narracji i wideo (obowiązuje w całym pipeline)', 'textarea'],
    screen_url: ['Adres www wyświetlany na ekranie', 'input'],
  };
  const FILE_LABELS = {
    product_photos: 'Zdjęcia produktu (referencje dla Qwen-Image — nie trafiają do reklamy)',
    actor_photo: 'Zdjęcie reportera / aktora (jedno — referencja twarzy dla Qwen-Image)',
    videos: 'Wideo (fragmenty wybierasz w karcie 2)',
    product_cards: 'Treść karty produktu (DOCX, PDF, TXT)',
    logo: 'Logo (PNG)',
  };

  function useBox(checked) {
    const label = el('label', { className: 'checkbox-row' });
    const cb = el('input', { type: 'checkbox', checked });
    label.append(cb, document.createTextNode('użyj jako źródła'));
    return { label, cb };
  }

  function textField(key) {
    const [label, kind] = TEXT_LABELS[key];
    const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
    const item = form[key] || { value: '', use: true };
    const input = kind === 'textarea' ? el('textarea', { rows: 3, value: item.value }) : el('input', { type: 'text', value: item.value });
    if (kind === 'textarea') input.style.fontFamily = 'inherit';
    const use = useBox(item.use);
    f.append(input, use.label);
    textInputs[key] = { value: input, use: use.cb };
    return f;
  }

  function languageField() {
    const f = el('div', { className: 'field' }, '<label>Język reklamy (jeden na całą reklamę)</label>');
    const sel = el('select', { id: 'k1-language' });
    sel.innerHTML = '<option value="">— nie wybrano —</option>' + Object.entries(meta.languages)
      .map(([code, name]) => `<option value="${code}">${escapeHtml(name)} (${code})</option>`).join('');
    sel.value = form.language || '';
    f.appendChild(sel);
    return f;
  }

  function colorsField() {
    const max = meta.max_colors;
    const f = el('div', { className: 'field' }, `<label>Kolory do użycia (max ${max})</label>`);
    const row = el('div', { className: 'btn-row' });
    const draw = () => {
      row.innerHTML = '';
      colors.forEach((c, i) => {
        const item = el('span');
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
    };
    draw();
    f.appendChild(row);
    return f;
  }

  function preview(field, item) {
    const src = Api.reklamyFileUrl(episodeId, item.file);
    if (field === 'videos') {
      return `<video src="${src}" controls preload="metadata" style="max-width:320px;max-height:200px;background:#000;"></video>`;
    }
    if (field === 'product_cards') return `<a href="${src}" target="_blank" rel="noopener">otwórz</a>`;
    return `<img src="${src}" alt="" loading="lazy" style="max-width:200px;max-height:160px;object-fit:contain;background:#000;">`;
  }

  function fileField(field) {
    const spec = meta.file_fields[field];
    const card = makeCard(FILE_LABELS[field]);
    const items = spec.single ? (form[field] ? [form[field]] : []) : form[field];
    fileUse[field] = {};
    const list = el('div', { className: 'btn-row' });
    list.style.alignItems = 'flex-start';
    for (const item of items) {
      const box = el('div', { className: 'card' });
      box.style.margin = '0';
      box.innerHTML = `<div>${preview(field, item)}</div>
        <div class="field-hint">${escapeHtml(item.name)} · ${formatBytes(item.size)}</div>`;
      const use = useBox(item.use);
      fileUse[field][item.file] = use.cb;
      const del = el('button', { className: 'btn', textContent: 'Usuń' });
      del.addEventListener('click', async () => {
        if (!confirm(`Usunąć ${item.name}?`)) return;
        try {
          await saveAll(true);
          await Api.reklamyDeleteFile(episodeId, field, item.file);
          toast('Usunięto.', 'ok');
          await load();
        } catch (err) { toastError(err); }
      });
      box.append(use.label, del);
      list.appendChild(box);
    }
    if (!items.length) list.appendChild(el('div', { className: 'field-hint', textContent: 'Brak plików.' }));
    card.appendChild(list);

    const row = el('div', { className: 'btn-row' });
    const input = el('input', { type: 'file', multiple: !spec.single, accept: spec.ext.join(',') });
    const btn = el('button', { className: 'btn btn--primary',
      textContent: spec.single && items.length ? 'Zastąp plik' : 'Dodaj' });
    btn.addEventListener('click', async () => {
      if (!input.files.length) { toast('Wybierz plik.', 'warn'); return; }
      setBusy(btn, true, 'Wysyłam…');
      try {
        await saveAll(true);
        const res = await Api.reklamyUpload(episodeId, field, input.files);
        res.errors.forEach(e => toast(e, 'error'));
        toast(`Dodano: ${res.added.length}.`, 'ok');
        await load();
      } catch (err) { toastError(err); } finally { setBusy(btn, false); }
    });
    row.append(input, btn, el('span', { className: 'field-hint', textContent: `Formaty: ${spec.ext.join(' ')}` }));
    card.appendChild(row);
    return card;
  }

  function collect() {
    const data = { language: document.getElementById('k1-language').value, colors, file_use: {} };
    for (const [key, inp] of Object.entries(textInputs)) {
      data[key] = { value: inp.value.value, use: inp.use.checked };
    }
    for (const [field, boxes] of Object.entries(fileUse)) {
      data.file_use[field] = Object.fromEntries(Object.entries(boxes).map(([file, cb]) => [file, cb.checked]));
    }
    return data;
  }

  async function saveAll(silent) {
    form = await Api.reklamyFormSave(episodeId, collect());
    if (!silent) toast('Zapisano.', 'ok');
  }

  function newEpisodeCard() {
    const card = makeCard('Nowa reklama');
    const f = el('div', { className: 'field' }, '<label>Nazwa odcinka (dla Ciebie)</label>');
    const input = el('input', { type: 'text' });
    f.appendChild(input);
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Utwórz' });
    row.appendChild(btn);
    card.append(f, row);
    btn.addEventListener('click', async () => {
      setBusy(btn, true, 'Tworzę…');
      try {
        const created = await Api.reklamyCreate(input.value);
        await selectNewPodcast(created.id);
      } catch (err) { toastError(err); } finally { setBusy(btn, false); }
    });
    return card;
  }

  async function load() {
    container.innerHTML = '';
    container.appendChild(newEpisodeCard());
    if (!episodeId) return;
    let episode;
    try {
      meta = meta || await Api.reklamyMeta();
      [episode, form] = await Promise.all([Api.reklamyEpisode(episodeId), Api.reklamyForm(episodeId)]);
    } catch (err) { toastError(err); return; }
    colors = [...(form.colors || [])];
    for (const k of Object.keys(textInputs)) delete textInputs[k];

    const main = makeCard('Materiały — wszystkie pola opcjonalne');
    main.append(languageField(), textField('product_name'), textField('product_use'), textField('price'),
      textField('url'));
    container.appendChild(main);
    container.append(fileField('product_photos'), fileField('actor_photo'), fileField('videos'),
      fileField('product_cards'));
    const rest = makeCard('Styl, kolory, adres na ekranie');
    rest.append(textField('style'), colorsField(), textField('screen_url'));
    container.appendChild(rest);
    container.appendChild(fileField('logo'));

    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz' });
    save.addEventListener('click', async () => {
      setBusy(save, true, 'Zapis…');
      try { await saveAll(false); await load(); } catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
    row.appendChild(save);
    container.appendChild(row);
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k1', approvedAt: episode.approvals.k1,
      hint: 'Zatwierdź materiały (zapisuje też niezapisane zmiany) — karta 2 (Cięcie wideo) ruszy po zatwierdzeniu.',
      onChange: load, before: () => saveAll(true),
    }));
  }

  registerPanel('k1', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
