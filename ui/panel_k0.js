(function () {
  const container = document.getElementById('panel-k0');

  let episodeId = null;
  let meta = null;
  let form = null;
  let brandColors = [];

  const TAG_LABELS = { '': '— bez tagu —', packshot: 'packshot (czyste tło)',
                       in_use: 'w użyciu', detail_label: 'detal / etykieta' };
  const AD_TYPE_LABELS = { auto: 'auto (agent wybiera)', broll: 'sam B-roll produktu',
                           presenter: 'prezenter', hybrid: 'hybryda' };
  const PRESENTER_LABELS = { none: 'brak', generate: 'wygeneruj', upload: 'wgraj portret' };

  function el(tag, attrs = {}, html = '') {
    const node = document.createElement(tag);
    Object.assign(node, attrs);
    if (html) node.innerHTML = html;
    return node;
  }

  function hint(text) { return el('div', { className: 'field-hint', textContent: text }); }

  function webTag(field) {
    return form.provenance && form.provenance[field] === 'web'
      ? ' <span class="tag tag--warn">ze strony</span>' : '';
  }

  function textField(id, label, value, { area = false, field = null, help = '' } = {}) {
    const wrap = el('div', { className: 'field' });
    const control = area
      ? `<textarea id="${id}">${escapeHtml(value || '')}</textarea>`
      : `<input type="text" id="${id}" value="${escapeHtml(value || '')}">`;
    wrap.innerHTML = `<label for="${id}">${escapeHtml(label)}${field ? webTag(field) : ''}</label>${control}`
      + (help ? `<span class="field-hint">${escapeHtml(help)}</span>` : '');
    return wrap;
  }

  function val(id) { const n = document.getElementById(id); return n ? n.value : ''; }
  function checked(id) { const n = document.getElementById(id); return !!(n && n.checked); }


  function collectForm() {
    const f = JSON.parse(JSON.stringify(form));
    f.sources = {
      url: checked('k0-src-url'), photos: checked('k0-src-photos'),
      documents: checked('k0-src-docs'), examples: checked('k0-src-examples'),
      footage: checked('k0-src-footage'),
    };
    f.product_url = val('k0-url').trim();
    const lines = (id) => val(id).split('\n').map(s => s.trim()).filter(Boolean);
    Object.assign(f.product, {
      name: val('k0-name'), category: val('k0-category'), usp: val('k0-usp'),
      price: val('k0-price'), offer: val('k0-offer'), dimensions: val('k0-dimensions'),
      claims_required: lines('k0-claims'), disclaimers: lines('k0-disclaimers'),
      forbidden_words: lines('k0-forbidden'),
    });
    f.provenance = f.provenance || {};
    for (const key of ['name', 'category', 'price']) {
      const dotted = `product.${key}`;
      if (f.provenance[dotted] === 'web' && f.product[key] !== form.product[key]) delete f.provenance[dotted];
    }
    f.price_confirmed = checked('k0-price-confirmed') || f.provenance['product.price'] !== 'web';
    Object.assign(f.brand, {
      name: val('k0-brand-name'), website: val('k0-website'), website_spoken: val('k0-website-spoken'),
      pronunciation: lines('k0-pronunciation'),
      tone: val('k0-tone'), colors: brandColors.join(', '), font: val('k0-font'),
    });
    f.market = {
      languages: [...container.querySelectorAll('input[name="k0-lang"]:checked')].map(n => n.value),
      platforms: [...container.querySelectorAll('input[name="k0-platform"]:checked')].map(n => n.value),
      format: val('k0-format'),
      duration_s: Number(val('k0-duration')),
    };
    const kind = (container.querySelector('input[name="k0-voice-kind"]:checked') || {}).value || 'builtin';
    f.voice = { kind, builtin: val('k0-voice-builtin'), clone_file: val('k0-voice-clone'),
                consent: checked('k0-voice-consent') };
    f.presenter = { mode: val('k0-presenter-mode'), portrait_file: val('k0-presenter-file') };
    f.ad_type = val('k0-ad-type');
    f.variants = { hooks: Number(val('k0-hooks')), angles: Number(val('k0-angles')) };
    for (const sel of container.querySelectorAll('select[data-photo]')) {
      const photo = f.photos.find(p => p.file === sel.dataset.photo);
      if (photo) {
        if (photo.tag !== sel.value) photo.tag_source = sel.value ? 'client' : '';
        photo.tag = sel.value;
      }
    }
    return f;
  }

  async function saveForm(silent = false) {
    if (!episodeId || !form) return;
    form = await Api.adsFormSet(episodeId, collectForm());
    if (!silent) toast('Formularz zapisany.', 'ok');
  }


  function uploadCard(kind, title, help, accept, multiple = true) {
    const card = makeCard(title);
    if (help) card.appendChild(hint(help));
    const row = el('div', { className: 'btn-row' });
    const input = el('input', { type: 'file', accept, multiple });
    const button = el('button', { className: 'btn', textContent: 'Wgraj' });
    row.append(input, button);
    card.appendChild(row);
    const list = el('div', { className: 'file-list' });
    card.appendChild(list);
    button.addEventListener('click', async () => {
      const files = [...(input.files || [])];
      if (!files.length) { toast('Wybierz plik(i).', 'warn'); return; }
      setBusy(button, true, 'Wgrywanie…');
      try {
        await saveForm(true);
        for (const file of files) await Api.adsInputUpload(episodeId, kind, file);
        toast(`Wgrano: ${files.length}`, 'ok');
        await render();
      } catch (err) { toastError(err); } finally { setBusy(button, false); }
    });
    return { card, list };
  }

  function fileRow(rel, extra = '') {
    const row = el('div', { className: 'file-row' });
    row.innerHTML = `<span class="file-row__name">${escapeHtml(rel.split('/').pop())}</span>${extra}`;
    const del = el('button', { className: 'btn btn--icon', title: 'Usuń plik', textContent: '✕' });
    del.addEventListener('click', async () => {
      if (!confirm(`Usunąć ${rel}?`)) return;
      try {
        await saveForm(true);
        await Api.adsInputDelete(episodeId, rel);
        await render();
      } catch (err) { toastError(err); }
    });
    row.appendChild(del);
    return row;
  }

  function photoGrid(list) {
    const grid = el('div', { className: 'slot-grid' });
    for (const photo of form.photos) {
      const card = el('div', { className: 'slot-card' });
      const opts = ['', ...meta.photo_tags].map(t =>
        `<option value="${t}" ${photo.tag === t ? 'selected' : ''}>${escapeHtml(TAG_LABELS[t] || t)}</option>`).join('');
      card.innerHTML = `
        <img src="${Api.adsInputUrl(episodeId, photo.file)}" alt="" loading="lazy"
             style="width:100%;height:180px;object-fit:contain;background:#fff;">
        <div class="slot-card__key">${escapeHtml(photo.file.split('/').pop())}
          ${photo.from_web ? '<span class="tag tag--warn">ze strony</span>' : ''}</div>
        <select data-photo="${escapeHtml(photo.file)}">${opts}</select>`;
      card.appendChild(fileRow(photo.file));
      grid.appendChild(card);
    }
    list.appendChild(grid);
  }


  function renderScrape(box, data) {
    if (!data) { box.innerHTML = ''; return; }
    const fields = Object.entries(data.fields || {}).map(([k, v]) =>
      `<li><strong>${escapeHtml(k)}</strong>: ${escapeHtml(String(v.value).slice(0, 200))}
        <span class="field-hint">(${escapeHtml(v.method)})</span></li>`).join('');
    const errs = (data.errors || []).map(e => `<li>${escapeHtml(e)}</li>`).join('');
    box.innerHTML = `
      <div class="field-hint">Pobrano ${escapeHtml(data.fetched_at)} z ${escapeHtml(data.final_url)}
        — metody: ${escapeHtml((data.methods || []).join(', '))}</div>
      <ul>${fields || '<li>Nie znaleziono pól produktu.</li>'}</ul>
      <div class="field-hint">Zdjęcia: ${(data.images || []).length}, opinie: ${(data.reviews || []).length},
        tekst strony: ${(data.page_text || '').length} znaków</div>
      ${errs ? `<details><summary>Uwagi (${(data.errors || []).length})</summary><ul>${errs}</ul></details>` : ''}`;
  }

  function scrapeCard() {
    const card = makeCard('Źródło: URL produktu');
    card.appendChild(hint('Wklej adres strony produktu. KS pobierze nazwę, cenę, opis, opinie i zdjęcia '
      + '(JSON-LD, API sklepu, OpenGraph, treść strony, a gdy trzeba — przeglądarka). '
      + 'Dane ze strony trafiają do pustych pól dopiero po kliknięciu „Uzupełnij puste pola”.'));
    card.appendChild(textField('k0-url', 'URL produktu', form.product_url));
    const row = el('div', { className: 'btn-row' });
    row.innerHTML = `
      <button class="btn btn--primary" id="k0-ks-run">Pobierz dane ze strony (KS)</button>
      <button class="btn" id="k0-ks-apply">Uzupełnij puste pola formularza</button>
      <span id="k0-ks-status"></span>`;
    card.appendChild(row);
    const log = makeLogBox('k0-ks-log');
    card.appendChild(log);
    const box = el('div');
    card.appendChild(box);

    Api.adsScrape(episodeId).then(d => renderScrape(box, d)).catch(() => {});

    const runBtn = row.querySelector('#k0-ks-run');
    const status = row.querySelector('#k0-ks-status');
    const onUpdate = (j) => { status.innerHTML = statusTag(j.status); updateLogBox(log, j); };
    const done = async (job) => {
      if (job.status === 'done') {
        toast('KS zakończone.', 'ok');
        await render();
      } else {
        toastError(new Error(job.error || 'KS zakończone błędem — zobacz log.'));
      }
    };

    (async () => {
      setBusy(runBtn, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('KS', episodeId, onUpdate);
      setBusy(runBtn, false);
      if (resumed) await done(resumed);
    })();

    runBtn.addEventListener('click', async () => {
      if (!val('k0-url').trim()) { toast('Podaj URL produktu.', 'warn'); return; }
      setBusy(runBtn, true, 'W toku…');
      try {
        await saveForm(true);
        const job = await Api.adsRunKS(episodeId);
        onUpdate(job);
        const finished = job.status !== 'running' ? job : await pollJobUntilDone(job.job_id, onUpdate);
        await done(finished);
      } catch (err) { toastError(err); } finally { setBusy(runBtn, false); }
    });

    row.querySelector('#k0-ks-apply').addEventListener('click', async (e) => {
      setBusy(e.target, true, 'Zapis…');
      try {
        await saveForm(true);
        const result = await Api.adsScrapeApply(episodeId);
        toast(result.filled.length ? `Uzupełniono: ${result.filled.join(', ')}` : 'Nie było pustych pól do uzupełnienia.', 'ok');
        await render();
      } catch (err) { toastError(err); } finally { setBusy(e.target, false); }
    });
    return card;
  }


  function createCard() {
    const card = makeCard('Nowa reklama');
    card.appendChild(textField('k0-new-title', 'Tytuł roboczy', ''));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Utwórz odcinek' });
    row.appendChild(btn);
    card.appendChild(row);
    btn.addEventListener('click', async () => {
      const title = val('k0-new-title').trim();
      if (!title) { toast('Podaj tytuł.', 'warn'); return; }
      setBusy(btn, true, 'Tworzenie…');
      try {
        const res = await Api.adsCreate(title);
        toast(`Utworzono: ${res.episode_id}`, 'ok');
        await selectNewPodcast(res.episode_id);
      } catch (err) { toastError(err); } finally { setBusy(btn, false); }
    });
    return card;
  }

  function colorsField() {
    const max = meta.max_brand_colors || 8;
    const wrap = el('div', { className: 'field' });
    wrap.innerHTML = `<label>Kolory marki (max ${max})</label>`;
    const row = el('div', { className: 'btn-row' });
    const hintNode = el('span', { className: 'field-hint',
      textContent: '1. kolor = tło planszy CTA, 2. = akcent (cena/oferta). Kolejne to paleta marki.' });
    const draw = () => {
      row.innerHTML = '';
      brandColors.forEach((c, i) => {
        const item = el('span', { style: 'display:inline-flex;align-items:center;gap:4px;margin-right:10px;' });
        const pick = el('input', { type: 'color', value: c.toLowerCase(), title: c });
        const code = el('span', { className: 'field-hint', textContent: c });
        pick.addEventListener('input', () => { brandColors[i] = pick.value.toUpperCase(); code.textContent = brandColors[i]; });
        const del = el('button', { className: 'btn btn--icon', title: 'Usuń kolor', textContent: '✕' });
        del.addEventListener('click', () => { brandColors.splice(i, 1); draw(); });
        item.append(pick, code, del);
        row.appendChild(item);
      });
      if (brandColors.length < max) {
        const add = el('button', { className: 'btn', textContent: '+ kolor' });
        add.addEventListener('click', () => { brandColors.push('#888888'); draw(); });
        row.appendChild(add);
      }
    };
    draw();
    wrap.append(row, hintNode);
    return wrap;
  }

  function checkboxList(name, items, selected) {
    return items.map(it => `
      <label class="checkbox-row" style="display:inline-flex;margin-right:1em;">
        <input type="checkbox" name="${name}" value="${escapeHtml(it.id)}" ${selected.includes(it.id) ? 'checked' : ''}>
        ${escapeHtml(it.label)}
      </label>`).join('');
  }

  async function render() {
    container.innerHTML = '';
    container.appendChild(createCard());
    if (!episodeId) {
      container.appendChild(el('div', { className: 'panel-empty',
        textContent: 'Wybierz odcinek reklamy w pickerze u góry albo utwórz nowy.' }));
      return;
    }
    try {
      [meta, form] = await Promise.all([meta ? meta : Api.adsMeta(), Api.adsFormGet(episodeId)]);
    } catch (err) {
      container.appendChild(el('div', { className: 'panel-empty', textContent: err.message }));
      return;
    }
    const inputs = await Api.adsInputs(episodeId).catch(() => ({}));
    brandColors = (String(form.brand.colors || '').match(/#[0-9a-fA-F]{6}\b/g) || []).map(c => c.toUpperCase());

    const sources = makeCard('Źródła materiałów');
    sources.appendChild(hint('Każde źródło można wyłączyć — wyłączone nie trafia do K1 i dalszych faz.'));
    const s = form.sources;
    sources.appendChild(el('div', {}, [
      ['k0-src-url', 'URL produktu', s.url], ['k0-src-photos', 'Zdjęcia produktu', s.photos],
      ['k0-src-docs', 'Dokumenty', s.documents], ['k0-src-footage', 'Nagrania produktu (wideo)', s.footage],
      ['k0-src-examples', 'Przykładowe reklamy (wzór stylu)', s.examples],
    ].map(([id, label, on]) => `
      <label class="checkbox-row" style="display:inline-flex;margin-right:1.2em;">
        <input type="checkbox" id="${id}" ${on ? 'checked' : ''}> ${escapeHtml(label)}
      </label>`).join('')));
    container.appendChild(sources);

    container.appendChild(scrapeCard());

    const photos = uploadCard('photos', 'Zdjęcia produktu',
      '3-8 zdjęć: różne kąty, packshot bez tła, produkt w użyciu, detal etykiety. Tag przy każdym '
      + 'zdjęciu mówi, do czego się nadaje (pusty = K1 zaproponuje tag przez VLM).',
      '.jpg,.jpeg,.png,.webp');
    photoGrid(photos.list);
    container.appendChild(photos.card);

    const footage = uploadCard('footage', 'Nagrania produktu (wideo)',
      'Twoje prawdziwe nagrania produktu w użyciu (produkt w działaniu). KV podzieli je na fragmenty '
      + 'i opisze; fragmenty mogą trafić do reklamy jako prawdziwe ujęcia demonstracji. Duże pliki wgrywają się dłużej.',
      '.mp4,.mov,.webm,.mkv,.m4v');
    (inputs.footage || []).forEach(f => footage.list.appendChild(fileRow(f.file, ` <span class="file-row__meta">${formatBytes(f.size)}</span>`)));
    container.appendChild(footage.card);

    const docs = uploadCard('docs', 'Dokumenty o produkcie',
      'Opis, karta produktu, opinie (.docx/.md/.txt). K1 wyciąga z nich fakty tylko z dosłownym cytatem.',
      '.docx,.md,.txt');
    (inputs.docs || []).forEach(f => docs.list.appendChild(fileRow(f.file, ` <span class="file-row__meta">${formatBytes(f.size)}</span>`)));
    container.appendChild(docs.card);

    const examples = uploadCard('examples', 'Przykładowe reklamy (wzór stylu)',
      'Wideo lub kadry reklam, które Ci się podobają. Posłużą jako wzór tempa, długości ujęć i struktury '
      + 'hooka — bez kopiowania treści.', '.mp4,.mov,.webm,.jpg,.jpeg,.png,.webp');
    (inputs.examples || []).forEach(f => examples.list.appendChild(fileRow(f.file, ` <span class="file-row__meta">${formatBytes(f.size)}</span>`)));
    container.appendChild(examples.card);

    const p = form.product;
    const prod = makeCard('Produkt (fakty — tylko to trafi do nakładek i twierdzeń)');
    prod.append(
      textField('k0-name', 'Nazwa', p.name, { field: 'product.name' }),
      textField('k0-category', 'Kategoria', p.category, { field: 'product.category',
        help: 'Puste = K1 rozpozna kategorię i rodzaj produktu z wprowadzonych danych (profil produktu).' }),
      textField('k0-usp', 'USP — co wyróżnia produkt', p.usp, { area: true }),
      textField('k0-price', 'Cena', p.price, { field: 'product.price' }),
    );
    if ((form.provenance || {})['product.price'] === 'web') {
      prod.appendChild(el('div', { className: 'checkbox-row' }, `
        <input type="checkbox" id="k0-price-confirmed" ${form.price_confirmed ? 'checked' : ''}>
        <label for="k0-price-confirmed">Potwierdzam cenę ze strony (bez tego K1 zgłosi brak blokujący)</label>`));
    }
    prod.append(
      textField('k0-offer', 'Oferta (np. rabat, darmowa dostawa)', p.offer),
      textField('k0-dimensions', 'Rzeczywiste wymiary', p.dimensions),
      textField('k0-claims', 'Twierdzenia obowiązkowe (jedno w linii)', (p.claims_required || []).join('\n'), { area: true }),
      textField('k0-disclaimers', 'Disclaimery (jeden w linii)', (p.disclaimers || []).join('\n'), { area: true }),
      textField('k0-forbidden', 'Słowa zakazane (jedno w linii)', (p.forbidden_words || []).join('\n'), { area: true }),
    );
    container.appendChild(prod);

    const brand = makeCard('Marka (dane tej reklamy)');
    brand.append(
      textField('k0-brand-name', 'Nazwa marki', form.brand.name),
      textField('k0-website', 'Strona w CTA (np. www.twojsklep.pl)', form.brand.website,
        { help: 'Adres, który może paść w wezwaniu do działania. Puste = CTA bez strony.' }),
      textField('k0-website-spoken', 'Jak lektor czyta stronę', form.brand.website_spoken,
        { help: 'Np. „Twój Sklep”. Puste = nazwa marki, a bez niej rdzeń domeny.' }),
      textField('k0-pronunciation', 'Wymowa lektora (jedno w linii: słowo = wymowa)',
        (form.brand.pronunciation || []).join('\n'), { area: true,
          help: 'Zmienia tylko tekst czytany przez XTTS — skrypt i napisy bez zmian.' }),
      textField('k0-tone', 'Ton marki', form.brand.tone, { area: true }),
      colorsField(),
      textField('k0-font', 'Font', form.brand.font),
    );
    const logo = uploadCard('logo', 'Logo', 'Najlepiej wektor (SVG) albo PNG z przezroczystością.', '.svg,.png,.webp,.jpg,.jpeg');
    (inputs.logo || []).forEach(f => logo.list.appendChild(fileRow(f.file)));
    brand.appendChild(logo.card);
    container.appendChild(brand);

    const m = form.market;
    const market = makeCard('Rynek i format');
    market.appendChild(el('div', { className: 'field' },
      `<label>Języki (domyślnie angielski)</label><div>${checkboxList('k0-lang', meta.languages, m.languages)}</div>`));
    market.appendChild(el('div', { className: 'field' },
      `<label>Platformy</label><div>${checkboxList('k0-platform', meta.platforms, m.platforms)}</div>`));
    market.appendChild(el('div', { className: 'field' }, `
      <label for="k0-format">Format</label>
      <select id="k0-format">${meta.formats.map(x => `<option ${m.format === x ? 'selected' : ''}>${x}</option>`).join('')}</select>`));
    const dur = el('div', { className: 'field' }, `
      <label for="k0-duration">Długość: <strong id="k0-duration-label">${m.duration_s}</strong> s</label>
      <input type="range" id="k0-duration" min="${meta.duration.min}" max="${meta.duration.max}" step="1" value="${m.duration_s}">
      <div class="btn-row">${[6, 15, 30].map(v => `<button class="btn" data-preset="${v}">${v} s</button>`).join('')}</div>`);
    market.appendChild(dur);
    container.appendChild(market);
    const durInput = dur.querySelector('#k0-duration');
    const durLabel = dur.querySelector('#k0-duration-label');
    durInput.addEventListener('input', () => { durLabel.textContent = durInput.value; });
    dur.querySelectorAll('button[data-preset]').forEach(b => b.addEventListener('click', () => {
      durInput.value = b.dataset.preset; durLabel.textContent = b.dataset.preset;
    }));

    const v = form.voice;
    const voice = makeCard('Głos lektora (VoxCPM2)');
    voice.appendChild(el('div', {}, `
      <label class="checkbox-row" style="display:inline-flex;margin-right:1em;">
        <input type="radio" name="k0-voice-kind" value="builtin" ${v.kind === 'builtin' ? 'checked' : ''}> głos z opisu</label>
      <label class="checkbox-row" style="display:inline-flex;">
        <input type="radio" name="k0-voice-kind" value="clone" ${v.kind === 'clone' ? 'checked' : ''}> klon głosu</label>`));
    voice.appendChild(el('div', { className: 'field' },
      '<label for="k0-voice-builtin">Opis głosu</label>'
      + `<input type="text" id="k0-voice-builtin" value="${escapeHtml(v.builtin)}">`
      + '<span class="field-hint">Po angielsku, np. „a middle-aged man, deep calm voice”. VoxCPM2 sam tworzy głos z opisu i trzyma go w kolejnych wypowiedziach.</span>'));
    voice.appendChild(el('div', { className: 'field' },
      '<label for="k0-voice-clone">Próbka do klonu (katalog głosów backendu)</label><select id="k0-voice-clone">'
      + `<option value="${escapeHtml(v.clone_file)}" selected>${escapeHtml(v.clone_file || '— brak —')}</option></select>`
      + '<span class="field-hint">Próbki dodajesz w zakładce TTS (Dialog) — czyste nagranie, min. kilkanaście sekund.</span>'));
    voice.appendChild(el('div', { className: 'checkbox-row' }, `
      <input type="checkbox" id="k0-voice-consent" ${v.consent ? 'checked' : ''}>
      <label for="k0-voice-consent">Właściciel głosu wyraził zgodę na klonowanie</label>`));
    container.appendChild(voice);
    Api.voices().catch(() => []).then((clones) => {
      document.getElementById('k0-voice-clone').innerHTML = '<option value="">— brak —</option>'
        + clones.map(c => {
          const value = `src/voices/${c.filename}`;
          return `<option value="${escapeHtml(value)}" ${value === v.clone_file ? 'selected' : ''}>${escapeHtml(c.filename)}</option>`;
        }).join('');
    });

    const pr = form.presenter;
    const presenter = makeCard('Prezenter');
    presenter.appendChild(el('div', { className: 'field' }, `
      <label for="k0-presenter-mode">Prezenter</label>
      <select id="k0-presenter-mode">${meta.presenter_modes.map(x =>
        `<option value="${x}" ${pr.mode === x ? 'selected' : ''}>${escapeHtml(PRESENTER_LABELS[x] || x)}</option>`).join('')}</select>`));
    const portraits = inputs.presenter || [];
    presenter.appendChild(el('div', { className: 'field' }, `
      <label for="k0-presenter-file">Portret (dla „wgraj portret”)</label>
      <select id="k0-presenter-file"><option value="">— brak —</option>${portraits.map(f =>
        `<option value="${escapeHtml(f.file)}" ${pr.portrait_file === f.file ? 'selected' : ''}>${escapeHtml(f.name)}</option>`).join('')}</select>`));
    const portraitUpload = uploadCard('presenter', 'Wgraj portret prezentera', 'Twarz na wprost, dobre światło.', '.jpg,.jpeg,.png,.webp', false);
    portraits.forEach(f => portraitUpload.list.appendChild(fileRow(f.file)));
    presenter.appendChild(portraitUpload.card);
    container.appendChild(presenter);

    const type = makeCard('Typ reklamy i warianty');
    type.appendChild(el('div', { className: 'field' }, `
      <label for="k0-ad-type">Typ reklamy</label>
      <select id="k0-ad-type">${meta.ad_types.map(x =>
        `<option value="${x}" ${form.ad_type === x ? 'selected' : ''}>${escapeHtml(AD_TYPE_LABELS[x] || x)}</option>`).join('')}</select>`));
    type.appendChild(el('div', { className: 'field' }, `
      <label for="k0-hooks">Warianty hooka (1-5)</label>
      <input type="number" id="k0-hooks" min="1" max="5" value="${form.variants.hooks}">`));
    type.appendChild(el('div', { className: 'field' }, `
      <label for="k0-angles">Kąty / myśli przewodnie (1-3)</label>
      <input type="number" id="k0-angles" min="1" max="3" value="${form.variants.angles}">`));
    container.appendChild(type);

    const saveCard = makeCard('Zapis');
    const saveRow = el('div', { className: 'btn-row' });
    const saveBtn = el('button', { className: 'btn btn--primary', textContent: 'Zapisz formularz' });
    saveRow.appendChild(saveBtn);
    saveCard.appendChild(saveRow);
    container.appendChild(saveCard);
    saveBtn.addEventListener('click', async () => {
      setBusy(saveBtn, true, 'Zapis…');
      try { await saveForm(); } catch (err) { toastError(err); } finally { setBusy(saveBtn, false); }
    });
  }

  registerPanel('k0', {
    onShow: (id) => { episodeId = id || null; render(); },
    onPodcastChange: (id) => {
      episodeId = id || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();
