(function () {
  const KINDS = [
    { kind: 'text', title: 'Tekst i czytanie obrazów',
      local: 'lokalnie — Ollama, a w trybie Film Strata',
      api: 'przez API — dowolny serwer w stylu OpenAI',
      hint: 'Dotyczy wszystkich trybów: scenariusze, analizy, opisy ruchu z klatek. Przy API model wybrany tutaj zastępuje '
        + 'modele lokalne wpisane w konfiguracji i wybierane w kartach.',
      fields: [
        ['base_url', 'Adres serwera', 'np. https://openrouter.ai/api/v1 albo https://api.openai.com/v1'],
        ['api_key', 'Klucz API', ''],
        ['model', 'Model tekstowy', 'nazwa modelu u dostawcy'],
        ['vision_model', 'Model czytający obrazy (opcjonalnie)', 'puste = ten sam co tekstowy; musi przyjmować obrazy'],
        ['embed_model', 'Model embeddingów (opcjonalnie)', 'potrzebny tylko dla pamięci odcinka w Reklamach'],
      ],
      test: '/backends/test/text' },
    { kind: 'media', title: 'Pośrednik fal.ai — klucz',
      hint: 'Jeden klucz dla obrazów, wideo i dźwięku przez API (fal.ai → Dashboard → Keys). Płaci się za każde wykonane zadanie.',
      fields: [['api_key', 'Klucz fal.ai', '']] },
    { kind: 'image', title: 'Obrazy',
      local: 'lokalnie — FLUX.2 klein / Qwen-Image na karcie graficznej',
      api: 'przez API — fal.ai',
      hint: 'Dotyczy trybów Film, Reklamy, Dialog i Rolki (narracja). W Reklamach, Dialogu i Narracji zastępuje lokalny Qwen-Image '
        + '(prompt negatywny jest wtedy pomijany). Rolki FB i Rolki Wan Audio robią obrazy przez Gemini — bez zmian.',
      fields: [
        ['model', 'Model: obraz z tekstu', ''],
        ['edit_model', 'Model: obraz z portretami-referencjami', ''],
      ] },
    { kind: 'video', title: 'Wideo ujęć (WAN 2.2)',
      local: 'lokalnie — WAN 2.2 na karcie (ujęcia z mową przez ComfyUI)',
      api: 'przez API — fal.ai',
      hint: 'Dotyczy wszystkich trybów. Każde ujęcie to płatne zadanie — film ma ich setki. Ujęcie dłuższe niż limit modelu '
        + '(10 s z klatki, 7,5 s z mową) powstaje w częściach łączonych ostatnią klatką, czyli jako kilka zadań.',
      fields: [
        ['i2v_model', 'Model: ujęcie z klatki', ''],
        ['s2v_model', 'Model: mówiąca twarz z klatki i nagrania', ''],
      ] },
    { kind: 'audio', title: 'Efekty dźwiękowe i muzyka',
      local: 'lokalnie — Stable Audio 3 i serwer ACE-Step',
      api: 'przez API — fal.ai',
      hint: 'Efekty: tryb Film (karta 8). Muzyka: Film i Reklamy.',
      fields: [
        ['sfx_model', 'Model efektów', ''],
        ['music_model', 'Model muzyki', ''],
      ] },
    { kind: 'tts', title: 'Głos (VoxCPM2)',
      local: 'lokalnie — VoxCPM2 na karcie graficznej',
      api: 'przez API — fal.ai',
      hint: 'Dotyczy wszystkich trybów. Model przez API musi, jak VoxCPM, tworzyć głos z opisu i klonować próbkę; '
        + 'to inny model, więc te same opisy dadzą inne głosy niż lokalnie.',
      fields: [['model', 'Model głosu', '']] },
  ];

  const el = (tag, props = {}, html) => {
    const node = Object.assign(document.createElement(tag), props);
    if (html !== undefined) node.innerHTML = html;
    return node;
  };

  const dialog = el('dialog', { className: 'dialog' });
  document.body.appendChild(dialog);

  function section(def, values) {
    const card = makeCard(def.title);
    card.appendChild(el('div', { className: 'field-hint', textContent: def.hint }));
    const sel = el('select');
    if (def.local) {
      const mode = el('div', { className: 'field' });
      sel.innerHTML = `<option value="local">${escapeHtml(def.local)}</option><option value="api">${escapeHtml(def.api)}</option>`;
      sel.value = values.mode;
      mode.append(el('label', { textContent: 'Gdzie działa' }), sel);
      card.appendChild(mode);
    }
    const apiBox = el('div');
    const inputs = {};
    def.fields.forEach(([key, label, hint]) => {
      const f = el('div', { className: 'field' });
      const secret = key === 'api_key';
      const input = el('input', { type: secret ? 'password' : 'text', spellcheck: false, autocomplete: 'off' });
      input.value = secret ? '' : (values[key] || '');
      if (secret) input.placeholder = values.has_key ? 'zapisany — wpisz nowy, żeby zmienić' : 'brak';
      f.append(el('label', { textContent: label }), input);
      if (hint) f.appendChild(el('span', { className: 'field-hint', textContent: hint }));
      inputs[key] = input;
      apiBox.appendChild(f);
    });
    card.appendChild(apiBox);
    const show = () => { apiBox.style.display = !def.local || sel.value === 'api' ? '' : 'none'; };
    sel.addEventListener('change', show);
    show();
    const collect = () => {
      const out = def.local ? { mode: sel.value } : {};
      Object.entries(inputs).forEach(([key, input]) => { out[key] = input.value.trim(); });
      return out;
    };
    const save = async () => { await Api.post('/backends', { body: { changes: { [def.kind]: collect() } } }); };
    const row = el('div', { className: 'btn-row' });
    const saveBtn = el('button', { className: 'btn btn--primary', textContent: 'Zapisz' });
    saveBtn.addEventListener('click', async () => {
      setBusy(saveBtn, true);
      try { await save(); toast(`${def.title}: zapisane.`, 'ok'); await open(); } catch (err) { toastError(err); }
      finally { setBusy(saveBtn, false); }
    });
    row.appendChild(saveBtn);
    if (def.test) {
      const testBtn = el('button', { className: 'btn', textContent: 'Zapisz i sprawdź połączenie' });
      testBtn.addEventListener('click', async () => {
        setBusy(testBtn, true, 'Sprawdzam…');
        try {
          await save();
          if (sel.value !== 'api') { toast('Tryb lokalny — nie ma czego sprawdzać.', 'info'); return; }
          const res = await Api.post(def.test);
          toast(`Serwer API odpowiada (${res.model}): ${res.reply || '(pusta odpowiedź)'}`, 'ok');
        } catch (err) { toastError(err); } finally { setBusy(testBtn, false); }
      });
      row.appendChild(testBtn);
    }
    card.appendChild(row);
    return card;
  }

  async function open() {
    let values;
    try { values = await Api.get('/backends'); } catch (err) { toastError(err); return; }
    dialog.innerHTML = '';
    const head = el('div', { className: 'dialog__head' });
    const close = el('button', { className: 'btn btn--icon', textContent: '✕', title: 'Zamknij' });
    close.addEventListener('click', () => dialog.close());
    head.append(el('strong', { textContent: 'Modele — lokalnie albo przez API' }), close);
    dialog.appendChild(head);
    KINDS.forEach(def => dialog.appendChild(section(def, values[def.kind])));
    if (!dialog.open) dialog.showModal();
  }

  document.getElementById('backends-open').addEventListener('click', open);
})();
