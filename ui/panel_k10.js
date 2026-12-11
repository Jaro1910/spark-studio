(function () {
  const container = document.getElementById('panel-k10');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;
  let fonts = null;

  const LOOK = [
    ['enabled', 'pokaż tę sekcję', 'check'],
    ['font_path', 'czcionka', 'font'], ['font_size', 'rozmiar', 'num', 12, 160, 1],
    ['text_color', 'tekst', 'color'], ['outline_color', 'obwódka', 'color'], ['outline_width', 'grubość obwódki (0 = auto)', 'num', 0, 24, 1],
    ['glow', 'poświata', 'check'], ['glow_color', 'kolor poświaty', 'color'], ['glow_radius', 'promień poświaty (0 = auto)', 'num', 0, 60, 1],
    ['shadow', 'cień', 'check'], ['shadow_color', 'kolor cienia', 'color'], ['shadow_offset', 'przesunięcie cienia', 'num', -30, 30, 1],
    ['shadow_blur', 'rozmycie cienia', 'num', 0, 30, 1],
    ['position', 'pozycja', 'select', ['top', 'center', 'bottom']], ['y_offset_pct', 'korekta Y (% wys.)', 'num', -0.4, 0.4, 0.01],
    ['rotation', 'obrót °', 'num', -90, 90, 1],
  ];
  const ANIM = [
    ['style', 'animacja napisów', 'style'], ['words_per_group', 'słów w grupie', 'num', 1, 8, 1],
    ['line_gap', 'odstęp wierszy (dwa wiersze)', 'num', 20, 300, 1], ['pair_lead_s', 'opóźnienie dolnego wiersza [s]', 'num', 0, 2, 0.05],
    ['fade_s', 'przenikanie [s]', 'num', 0, 1, 0.05], ['build_max_groups', 'grup do wyczyszczenia', 'num', 1, 8, 1],
  ];
  const CTA = [['url_font_size', 'rozmiar adresu www', 'num', 12, 120, 1], ['url_bottom_pct', 'adres www — pozycja (% wys.)', 'num', 0, 0.95, 0.01]];

  function control(def, value, styles) {
    const [key, label, type, a, b, step] = def;
    const wrap = el('label');
    wrap.style.cssText = 'display:inline-flex;align-items:center;gap:6px;margin:4px 12px 4px 0;';
    let input;
    if (type === 'check') {
      input = el('input', { type: 'checkbox', checked: !!value });
    } else if (type === 'color') {
      input = el('input', { type: 'color', value: value || '#FFFFFF' });
      input.style.cssText = 'width:48px;padding:2px;';
    } else if (type === 'num') {
      input = el('input', { type: 'number', min: a, max: b, step, value: value ?? '' });
      input.style.width = '80px';
    } else if (type === 'select' || type === 'style' || type === 'map') {
      input = el('select');
      const opts = type === 'style' ? Object.entries(styles) : type === 'map' ? Object.entries(a) : a.map(x => [x, x]);
      input.innerHTML = opts.map(([v, t]) => `<option value="${escapeHtml(v)}" title="${escapeHtml(t)}">${escapeHtml(type === 'style' ? `${v} — ${t}` : type === 'map' ? t : v)}</option>`).join('');
      input.value = value ?? '';
    } else if (type === 'font') {
      input = el('select');
      input.innerHTML = '<option value="">(automatycznie)</option>' + (fonts || [])
        .map(f => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.name)}</option>`).join('');
      input.value = value || '';
    }
    wrap.append(document.createTextNode(label), input);
    const get = () => (type === 'check' ? input.checked : type === 'num' ? (input.value === '' ? null : +input.value) : input.value);
    return { wrap, input, key, get };
  }

  function sectionCard(name, data) {
    const st = data.sections[name];
    const card = makeCard(`Napisy — ${data.section_labels[name]}`);
    const defs = [...LOOK, ...ANIM, ...(name === 'cta' ? CTA : [])];
    const ctrls = defs.map(d => control(d, st[d[0]], data.styles));
    const box = el('div');
    ctrls.forEach(c => box.appendChild(c.wrap));
    card.appendChild(box);
    const img = el('img', { alt: 'podgląd' });
    img.style.cssText = 'display:block;margin:8px 0;max-width:300px;border-radius:6px;background:#000;';
    card.appendChild(img);
    const values = () => Object.fromEntries(ctrls.map(c => [c.key, c.get()]));
    let timer = null;
    const preview = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try { img.src = await Api.reklamyMontagePreview(episodeId, name, values()); } catch (err) { toastError(err); }
      }, 250);
    };
    ctrls.forEach(c => c.input.addEventListener('change', preview));
    preview();
    return { card, name, values };
  }

  const FRAME = [
    ['zoom', 'przybliżenie (1 = wypełnia ramkę)', 'num', 0.25, 4, 0.05],
    ['x', 'przesunięcie X (-1 lewo … 1 prawo)', 'num', -1, 1, 0.05],
    ['y', 'przesunięcie Y (-1 góra … 1 dół)', 'num', -1, 1, 0.05],
    ['rotation', 'obrót °', 'num', -180, 180, 1],
  ];

  function framingCard(data) {
    const card = makeCard('Kolejność i kadrowanie scen');
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'Strzałki przestawiają całą scenę (obraz + lektor + napisy); hook jest zawsze na pierwszej, CTA na ostatniej. ' +
      'Domyślnie klatka wypełnia całą ramkę, a nadmiar (np. boki panoramy) jest przycinany. Przesunięcie wybiera, który fragment zostaje.' }));
    const grid = el('div');
    grid.style.cssText = 'display:flex;flex-wrap:wrap;gap:16px;';
    const rows = data.scenes.map(sc => {
      const box = el('div');
      box.style.cssText = 'width:220px;';
      const head = el('div', { className: 'btn-row' });
      const nr = el('span', { className: 'tag' });
      const left = el('button', { className: 'btn', textContent: '←', title: 'wcześniej' });
      const right = el('button', { className: 'btn', textContent: '→', title: 'później' });
      head.append(nr, left, right, el('span', { className: 'field-hint', textContent: `${sc.id} · ${sc.kind} · ${sc.length_s} s` }));
      box.appendChild(head);
      const img = el('img', { alt: sc.id });
      img.style.cssText = 'display:block;width:200px;margin:4px 0;border-radius:6px;background:#000;';
      box.appendChild(img);
      const ctrls = FRAME.map(d => control(d, sc.framing[d[0]], {}));
      ctrls.forEach(c => box.appendChild(c.wrap));
      const values = () => Object.fromEntries(ctrls.map(c => [c.key, c.get()]));
      let timer = null;
      const preview = () => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          try { img.src = await Api.reklamyMontageFrame(episodeId, sc.id, values()); } catch (err) { toastError(err); }
        }, 250);
      };
      ctrls.forEach(c => c.input.addEventListener('change', preview));
      const reset = el('button', { className: 'btn', textContent: 'Domyślnie' });
      reset.addEventListener('click', () => {
        ctrls.forEach(c => { c.input.value = { zoom: 1, x: 0, y: 0, rotation: 0 }[c.key]; });
        preview();
      });
      const row = el('div', { className: 'btn-row' });
      row.appendChild(reset);
      box.appendChild(row);
      grid.appendChild(box);
      preview();
      const r = { id: sc.id, values, box, nr };
      left.addEventListener('click', () => move(r, -1));
      right.addEventListener('click', () => move(r, 1));
      return r;
    });
    function renumber() {
      rows.forEach((r, i) => {
        grid.appendChild(r.box);
        r.nr.textContent = `${i + 1}${i === 0 ? ' · hook' : ''}${i === rows.length - 1 ? ' · CTA' : ''}`;
      });
    }
    function move(r, d) {
      const i = rows.indexOf(r), j = i + d;
      if (j < 0 || j >= rows.length) return;
      [rows[i], rows[j]] = [rows[j], rows[i]];
      renumber();
    }
    renumber();
    card.appendChild(grid);
    const get = () => Object.fromEntries(rows.map(r => [r.id, r.values()]));
    const order = () => rows.map(r => r.id);
    return { card, get, order };
  }

  function textsCard(data) {
    const card = makeCard('Teksty na ekranie (napisy = oryginał ze scenariusza, nie tekst dla XTTS)');
    const t = data.texts;
    const mk = (label, value, rows = 1) => {
      const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
      const ta = el('textarea', { rows, value: value || '' });
      ta.style.fontFamily = 'inherit';
      f.appendChild(ta);
      card.appendChild(f);
      return ta;
    };
    const hook = mk('Hook (1. scena)', t.hook);
    const cta = mk('CTA (ostatnia scena)', t.cta);
    const url = mk('Adres www (ostatnia scena)', t.url);
    const scenes = {};
    data.scenes.forEach((sc, i) => {
      const v = t.scenes[sc.id] || {};
      const cta = i === data.scenes.length - 1 ? ' (niewyświetlane, gdy sekcja CTA jest włączona — scena CTA pokazuje tylko CTA + adres)' : '';
      scenes[sc.id] = {
        subtitle: mk(`${sc.id} — napisy narracji / kwestii${cta}`, v.subtitle, 2),
        popup: mk(`${sc.id} — pop-up (hasło)${cta}`, v.popup),
      };
    });
    const get = () => ({ hook: hook.value, cta: cta.value, url: url.value,
      scenes: Object.fromEntries(Object.entries(scenes).map(([k, v]) => [k, { subtitle: v.subtitle.value, popup: v.popup.value }])) });
    return { card, get };
  }

  function optionsCard(data) {
    const o = data.options;
    const card = makeCard('Opcje montażu');
    const defs = [
      ['seedvr2', 'SeedVR2 na scenach generowanych (WAN)', 'check'],
      ['black_transition', 'czarne przejście między scenami (wyłączone = twarde cięcie)', 'check'],
      ['voice_volume', 'głośność lektora', 'num', 0, 3, 0.05],
      ['music_volume', 'głośność muzyki (stała)', 'num', 0, 2, 0.01],
    ];
    const ctrls = defs.map(d => control(d, o[d[0]], {}));
    const box = el('div');
    ctrls.forEach(c => box.appendChild(c.wrap));
    card.appendChild(box);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      `Ramka ${data.resolution[0]}×${data.resolution[1]} (kadr wypełnia ramkę — nadmiar boków przycięty, bez czarnych pasów). Muzyka: ${data.music ? (data.music.source === 'ace' ? 'ACE-Step' : 'Twój plik') : 'brak'}.` }));
    const get = () => Object.fromEntries(ctrls.map(c => [c.key, c.get()]));
    return { card, get };
  }

  let assets = [];
  const assetSelects = new Set();
  function fillAssetSelect(sel, value, emptyLabel) {
    sel.innerHTML = `<option value="">${escapeHtml(emptyLabel)}</option>` +
      assets.map(a => `<option value="${escapeHtml(a.file)}">${escapeHtml(a.name)}</option>`).join('');
    sel.value = value || '';
  }
  function assetPicker(value, emptyLabel, onChange) {
    const sel = el('select');
    sel.dataset.empty = emptyLabel;
    fillAssetSelect(sel, value, emptyLabel);
    assetSelects.add(sel);
    const file = el('input', { type: 'file', accept: '.png,.webp,.jpg,.jpeg,image/png,image/webp,image/jpeg' });
    file.style.display = 'none';
    const up = el('button', { className: 'btn', textContent: 'Wgraj z dysku…' });
    up.addEventListener('click', () => file.click());
    file.addEventListener('change', async () => {
      if (!file.files.length) return;
      try {
        const item = await Api.reklamyMontageAsset(episodeId, file.files[0]);
        assets.push(item);
        assetSelects.forEach(s => fillAssetSelect(s, s.value, s.dataset.empty));
        sel.value = item.file;
        onChange();
        toast(`Wgrano: ${item.name}`, 'ok');
      } catch (err) { toastError(err); }
      file.value = '';
    });
    sel.addEventListener('change', onChange);
    const row = el('div', { className: 'btn-row' });
    row.append(sel, up, file);
    return { row, sel };
  }

  function watermarkCard(data) {
    const wm = data.options.watermark;
    const card = makeCard('Znak wodny');
    const img = el('img', { alt: 'podgląd znaku wodnego' });
    img.style.cssText = 'display:block;margin:8px 0;max-width:260px;border-radius:6px;background:#000;';
    let timer = null;
    const preview = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try { img.src = await Api.reklamyMontageWatermark(episodeId, get()); } catch (err) { toastError(err); }
      }, 250);
    };
    const defs = [
      ['enabled', 'pokaż znak wodny', 'check'],
      ['source', 'źródło', 'map', { logo: data.logo ? 'logo z karty 1' : 'logo z karty 1 (brak logo!)', file: 'własny plik' }],
      ['x', 'położenie X (0 lewo … 1 prawo)', 'num', 0, 1, 0.01], ['y', 'położenie Y (0 góra … 1 dół)', 'num', 0, 1, 0.01],
      ['width_pct', 'rozmiar (% szerokości kadru)', 'num', 0.03, 0.8, 0.01], ['opacity', 'krycie', 'num', 0.05, 1, 0.05],
    ];
    const ctrls = defs.map(d => control(d, wm[d[0]], {}));
    const box = el('div');
    ctrls.forEach(c => box.appendChild(c.wrap));
    card.appendChild(box);
    const pick = assetPicker(wm.file, '— własny plik —', preview);
    const src = ctrls.find(c => c.key === 'source');
    const toggle = () => { pick.row.style.display = src.input.value === 'file' ? '' : 'none'; };
    src.input.addEventListener('change', toggle);
    toggle();
    card.appendChild(pick.row);
    card.appendChild(img);
    ctrls.forEach(c => c.input.addEventListener('change', preview));
    function get() { return { ...Object.fromEntries(ctrls.map(c => [c.key, c.get()])), file: pick.sel.value || null }; }
    preview();
    return { card, get };
  }

  function stickersCard(data) {
    const card = makeCard(`Grafiki na scenach (do ${data.max_stickers} na scenę, pod napisami)`);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      'PNG z przezroczystością wygląda najlepiej. Położenie = środek grafiki (% kadru), skala = % szerokości kadru. ' +
      'Czas „do” pusty = do końca sceny. Podgląd pokazuje grafiki po animacji wejścia albo w wybranej chwili sceny.' }));
    const SDEF = [
      ['x', 'X (0…1)', 'num', -0.5, 1.5, 0.01], ['y', 'Y (0…1)', 'num', -0.5, 1.5, 0.01],
      ['scale', 'skala', 'num', 0.02, 2, 0.01], ['rotation', 'obrót °', 'num', -180, 180, 1],
      ['opacity', 'krycie', 'num', 0, 1, 0.05],
      ['start_s', 'od [s]', 'num', 0, 60, 0.1], ['end_s', 'do [s]', 'num', 0, 60, 0.1],
      ['anim_in', 'wejście', 'map', data.anim_in], ['anim_out', 'wyjście', 'map', data.anim_out],
      ['anim_s', 'czas animacji [s]', 'num', 0.05, 3, 0.05], ['loop', 'w pętli', 'map', data.loops],
    ];
    const DEF = { x: 0.5, y: 0.3, scale: 0.3, rotation: 0, opacity: 1, start_s: 0, end_s: null, anim_in: 'pop',
      anim_out: 'fade', anim_s: 0.4, loop: 'none' };
    const scenes = data.scenes.map(sc => {
      const box = el('div');
      box.style.cssText = 'border-top:1px solid var(--border,#30363d);padding:10px 0;display:flex;gap:16px;flex-wrap:wrap;';
      const left = el('div');
      left.style.cssText = 'width:220px;';
      left.appendChild(el('div', { className: 'field-hint', textContent: `${sc.id} · ${sc.kind} · ${sc.length_s} s` }));
      const img = el('img', { alt: sc.id });
      img.style.cssText = 'display:block;width:200px;margin:4px 0;border-radius:6px;background:#000;';
      left.appendChild(img);
      const tIn = control(['t', 'podgląd w chwili [s] (puste = po wejściu)', 'num', 0, 60, 0.1], null, {});
      left.appendChild(tIn.wrap);
      const right = el('div');
      right.style.cssText = 'flex:1;min-width:320px;';
      box.append(left, right);
      let timer = null;
      const slots = [];
      const values = () => slots.map(sl => (sl.pick.sel.value
        ? { file: sl.pick.sel.value, ...Object.fromEntries(sl.ctrls.map(c => [c.key, c.get()])) } : null));
      const preview = () => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          try { img.src = await Api.reklamyMontageSticker(episodeId, sc.id, values(), tIn.get()); } catch (err) { toastError(err); }
        }, 250);
      };
      tIn.input.addEventListener('change', preview);
      for (let k = 0; k < data.max_stickers; k++) {
        const st = sc.stickers[k] || {};
        const slot = el('div');
        slot.style.cssText = 'margin-bottom:8px;';
        slot.appendChild(el('div', { className: 'field-hint', textContent: `Grafika ${k + 1}` }));
        const pick = assetPicker(st.file, '— brak —', () => { toggle(); preview(); });
        slot.appendChild(pick.row);
        const params = el('div');
        const ctrls = SDEF.map(d => control(d, st.file ? st[d[0]] : DEF[d[0]], {}));
        ctrls.forEach(c => { params.appendChild(c.wrap); c.input.addEventListener('change', preview); });
        slot.appendChild(params);
        const toggle = () => { params.style.display = pick.sel.value ? '' : 'none'; };
        toggle();
        right.appendChild(slot);
        slots.push({ pick, ctrls });
      }
      card.appendChild(box);
      preview();
      return { id: sc.id, values };
    });
    const get = () => Object.fromEntries(scenes.map(s => [s.id, s.values()]));
    return { card, get };
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      episode = await Api.reklamyEpisode(episodeId);
      if (!episode.approvals.k9) {
        container.innerHTML = '';
        container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 9 (Wideo).' }));
        return;
      }
      data = await Api.reklamyMontage(episodeId);
      if (!fonts) { try { fonts = (await Api.wanAudioFonts()).fonts; } catch { fonts = []; } }
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    assets = data.assets || [];
    assetSelects.clear();
    const opts = optionsCard(data);
    const wmk = watermarkCard(data);
    const stks = stickersCard(data);
    const frm = framingCard(data);
    const txt = textsCard(data);
    const secs = ['hook', 'narration', 'popups', 'cta'].map(n => sectionCard(n, data));
    const saveAll = () => Api.reklamyMontageSave(episodeId, {
      options: { ...opts.get(), watermark: wmk.get() }, texts: txt.get(), framing: frm.get(), order: frm.order(),
      stickers: stks.get(), sections: Object.fromEntries(secs.map(s => [s.name, s.values()])),
    });
    const saveRow = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn', textContent: 'Zapisz ustawienia' });
    save.addEventListener('click', async () => { try { await saveAll(); toast('Zapisano.', 'ok'); } catch (err) { toastError(err); } });
    saveRow.appendChild(save);

    job = ReklamyUI.jobCard({
      episodeId, phase: 'K10', title: 'Montaż',
      help: 'Zapisuje ustawienia i składa reklamę. Sceny bez zmian nie są liczone ponownie. SeedVR2 idzie przez ComfyUI (musi działać).',
      buttons: [{ label: 'Zapisz i montuj', primary: true, start: async () => { await saveAll(); return Api.reklamyRunK10(episodeId); } }],
      onDone: () => load(),
    });
    const result = makeCard('Reklama');
    if (data.final) {
      const v = el('video', { controls: true, preload: 'metadata',
        src: `${Api.reklamyFileUrl(episodeId, data.final.file)}&v=${encodeURIComponent(data.final.created_at)}` });
      v.style.cssText = 'max-height:640px;border-radius:6px;background:#000;';
      result.appendChild(v);
      result.appendChild(el('div', { className: 'btn-row', innerHTML:
        `<a class="btn" href="${Api.reklamyFileUrl(episodeId, data.final.file)}" download>Pobierz MP4</a>
         <span class="field-hint">${data.final.duration_s} s · ${escapeHtml(data.final.created_at)}</span>
         ${data.final_current ? '<span class="tag tag--ok">aktualna</span>' : '<span class="tag tag--warn">ustawienia zmienione — zmontuj ponownie</span>'}` }));
    } else {
      result.appendChild(el('div', { className: 'field-hint', textContent: 'Jeszcze nie zmontowano.' }));
    }
    container.append(result, job.card, opts.card, wmk.card, frm.card, stks.card, txt.card, ...secs.map(s => s.card), saveRow);
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k10', approvedAt: episode.approvals.k10,
      hint: 'Zatwierdź gotową reklamę (aktualny montaż).',
      onChange: load,
    }));
  }

  registerPanel('k10', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
